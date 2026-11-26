"""Install and run the local ordinary-parcel rules used by the sidebar."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import gzip
import hashlib
import json
from math import prod
from pathlib import Path
import sys
import tempfile
from time import monotonic
from zipfile import ZipFile

from .carton_packing import (
    PackingLine,
    assess_catalog_carton,
    layout_is_fully_supported,
    layout_is_valid,
    search_packing,
    units_from_catalog,
)
from .dimension_catalog import DimensionCatalog, InventoryStatus
from .source_packing import plan_quality, plan_sources


VERSION = 2026112601
ARCHIVE_VERSION = 20261124
ARCHIVE_SHA256 = "87a806aa6dbcaaa3499f4e160f10cb36ae0f7daafe30af84d658414a6105de11"
ARCHIVE_PREFIX = "_sandbox/order-review-research-20261124/"
RULES_PATH = Path("rules/parcel/普通快递审单")
PROJECT = Path(__file__).resolve().parents[2]
RULES_FILES = (
    "business_exceptions.py",
    "confirmed_activity.py",
    "coverage99.py",
    "coverage99_evidence.py",
    "coverage99_release.py",
    "cross_link.py",
    "flexible_packing.py",
    "plan_engine.py",
    "qualification.py",
    "release.py",
    "source_fields.py",
    "source_scope.py",
    "train.py",
    "丰瑞宁货盘.json",
    "业务异常.json",
    "审单规则库.json.gz",
    "96组验箱/实发复核/非平台来源索引.json",
    "覆盖率复验/完整运单单包.json.gz",
    "覆盖率复验/等体积规则.json.gz",
    "覆盖率复验/补充已核规则.json.gz",
    "覆盖率复验/独立旁证.json.gz",
)
STOCK_FILE = Path("sku-calculator/data/batches/2026-11-20-fengruining-hee/sku-components.json")


def installed_path() -> Path:
    return (
        Path.home() / "Library/Application Support/Order Review/parcel-preview"
        / f"{ARCHIVE_VERSION}-{ARCHIVE_SHA256[:12]}"
    )


def install(archive: Path, target: Path) -> None:
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("规则包归档校验失败")
    members = {
        ARCHIVE_PREFIX + "普通快递审单/" + name: RULES_PATH / name
        for name in RULES_FILES
    }
    members[ARCHIVE_PREFIX + "campaign-rules.json"] = RULES_PATH.parent / "campaign-rules.json"
    members[STOCK_FILE.as_posix()] = STOCK_FILE
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with ZipFile(archive) as bundle, tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        manifest = json.loads(bundle.read("SHA256.json"))
        staged = Path(tmp) / "runtime"
        staged.mkdir(mode=0o700)
        already_installed = target.exists()
        for member, destination in members.items():
            data = bundle.read(member)
            if hashlib.sha256(data).hexdigest() != manifest[member]:
                raise ValueError(f"规则包文件校验失败：{destination.name}")
            output = (target if already_installed else staged) / destination
            if not already_installed:
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(data)
            if output.read_bytes() != data:
                raise ValueError(f"已安装的规则包文件校验失败：{destination.name}")
        if not already_installed:
            staged.rename(target)


def _reference_keys(sources: list, model: dict, known_links: set) -> set[str]:
    from plan_engine import identities

    lines = [line for source in sources for line in source["lines"]]
    if not lines or not all(line["sku"] for line in lines):
        return set()
    source_variants = [sources]
    if len(lines) == 1:
        line = lines[0]
        for spu, sku in known_links:
            if sku == line["sku"] and spu != line["spu"]:
                source_variants.append([{"lines": [dict(line, spu=spu)]}])
    # 归档键含原历史记录的店铺和活动口径。遍历历史键空间，当前订单只用 SKU、链接和实物核对。
    return {
        identities({"shop": alias, "policy": policy, "sources": variant})["sku"]
        for alias in set(model["shop_ids"].values()) | set(model["campaign"]["shops"])
        for policy in ("常规", "悦希9月22日")
        for variant in source_variants
    }


def _reference_plan(keys: set[str], model: dict, supplemental: dict, goods: Counter) -> dict | None:
    from plan_engine import full, manual, normalize_plan, to_plans

    observed = set()
    verified = set()
    for key in keys:
        entry = model["keys"]["sku"].get(key)
        if entry:
            plans = {normalize_plan(to_plans(model["plans"][item])) for item in entry["counts"]}
            observed.update(plans)
            cert = model["certificates"].get(key, {})
            if (len(plans) == 1 and sum(entry["counts"].values()) >= 3
                    and len(entry["stages"]) >= 2 and cert.get("ok") and cert.get("passed")):
                verified.update(plans)
        if evidence := supplemental.get(key):
            verified.add(normalize_plan(evidence["packages"]))
    if len(observed | verified) > 1:
        return manual("同一 SKU 和实物明细有不同的已记录分法，请人工确认")
    if verified:
        return full(to_plans(next(iter(verified))), goods, "同 SKU 和实物明细的已核方案")
    return None


def _ordinary_geometry(goods: Counter, catalog: DimensionCatalog, sources=()) -> dict | None:
    if not goods:
        return None
    codes = sorted(goods, key=lambda code: (-goods[code], code))
    product = catalog.product(codes[0])
    if (product is None or product.brand_id != "kgos"
            or any(catalog.product(code) != product for code in codes)):
        return None

    orientations = product.dimensions.orientations(product.orientation_policy)
    maxima = {
        evidence.carton_id: evidence.capacity for evidence in catalog.confirmed_capacities
        if evidence.is_maximum and (
            evidence.product_spec_id == product.product_spec_id
            or any(code in evidence.allowed_merchant_codes for code in codes)
        )
    }
    candidates = []
    for carton in catalog.candidate_cartons_for_codes(codes):
        if carton.inventory_status != InventoryStatus.ACTIVE:
            continue
        inner = catalog.usable_carton_dimensions(carton)
        grid_sizes = [
            (inner.length // item.length, inner.width // item.width, inner.height // item.height)
            for item in orientations
        ]
        capacity = max(prod((x, y, z if product.stackable else min(z, 1))) for x, y, z in grid_sizes)
        capacity = min(capacity, maxima.get(carton.carton_id, capacity))
        if capacity:
            upper = inner.volume // product.dimensions.volume
            candidates.append((inner.volume, carton.carton_id, capacity, min(upper, maxima.get(carton.carton_id, upper))))
    if not candidates:
        return None

    def proof(package, *, search=False):
        count = sum(package.values())
        lines = [PackingLine(code, n) for code, n in package.items()]
        for _, carton_id, grid, upper in sorted(candidates):
            if count > (upper if search else grid):
                continue
            assessment = assess_catalog_carton(catalog, carton_id, lines)
            layout = assessment.geometry.placements
            inner = assessment.geometry.container
            if (Counter(item.merchant_code for item in layout) == package
                    and layout_is_valid(inner, layout) and layout_is_fully_supported(inner, layout)):
                return {"箱型": assessment.carton.display_name}
        return None

    def outcome(packages, cartons):
        return {
            "status": "完整方案", "split": len(packages) > 1,
            "basis": "按商品尺寸和纸箱内径验装，运输条件请人工核对",
            "packages": packages, "装箱依据": cartons,
        }

    # 用同向网格找一组可复核的均分方案，保留每箱实际使用的箱型。
    quantity = sum(goods.values())
    capacity = max(entry[2] for entry in candidates)
    package_count = (quantity + capacity - 1) // capacity
    if package_count > 1:
        if whole := proof(goods, search=True):
            return outcome([dict(goods)], [whole])
        # 同包裹数先保留平台子订单。跨来源重复的编码无法由汇总明细唯一还原。
        if len(sources) == 2 and all(source.get("source_ref") for source in sources):
            blocks = []
            for source in sources:
                block = Counter()
                for line in source["lines"]:
                    block.update(line["items"])
                blocks.append(dict(block))
            if blocks[0].keys().isdisjoint(blocks[1].keys()):
                cartons = [proof(block, search=True) for block in blocks]
                if all(cartons):
                    return outcome(blocks, cartons)
    size, remainder = divmod(quantity, package_count)
    quantities = [size + 1] * remainder + [size] * (package_count - remainder)
    remaining = dict(goods)
    packages = []
    cartons = []
    proofs = {}
    for count in quantities:
        package = {}
        needed = count
        for code in codes:
            take = min(remaining[code], needed)
            if take:
                package[code] = take
                remaining[code] -= take
                needed -= take
        signature = tuple(package.items())
        if signature not in proofs:
            box = proof(package)
            if box is None:
                return None
            proofs[signature] = box
        packages.append(package)
        cartons.append(proofs[signature])
    return outcome(packages, cartons)


def _source_aware_plan(sources, goods, rules, catalog):
    specs = {spec.product_spec_id if spec else None for code in goods
             for spec in (catalog.product(code),)}
    for rule in rules:
        if specs != {rule['productSpecId']}:
            continue
        links = rule.get('activityLinks')
        if links is not None and not all(
            line.get('sku') in links.get(line.get('spu'), ())
            for source in sources for line in source['lines']
        ):
            continue
        carton_id = rule.get('cartonId')
        if carton_id:
            carton = catalog.carton(carton_id)
            if carton.inventory_status != InventoryStatus.ACTIVE:
                return None
            capacity = next((e.capacity for e in catalog.confirmed_capacities
                             if e.carton_id == carton_id and e.is_maximum
                             and e.product_spec_id == rule['productSpecId']), 0)
        else:
            capacity = rule['maximumQuantity']
        if capacity <= 0:
            return None
        break
    else:
        return None

    groups = {}
    for source in sources:
        ref = source.get('source_ref')
        if not ref or ref in groups:
            return None
        groups[ref] = Counter()
        for line in source['lines']:
            groups[ref].update(line['items'])

    # A possible original carton plus a remainder needs its own business rule.
    for box in catalog.dedicated_original_cartons:
        if box.inventory_status != InventoryStatus.ACTIVE or not box.closed_shipping_unit:
            continue
        eligible = [goods[code] for code in box.allowed_merchant_codes]
        quantity = sum(eligible) if box.allow_mixed_eligible_products else max(eligible, default=0)
        if quantity >= box.minimum_shippable_quantity:
            return {'status': '转人工', 'reason': '可能需要原箱加余量，请核对实际分箱'}

    prefer_fewer_sources = rule.get('preferFewerSourcesPerParcel', False)
    packages = plan_sources(groups, capacity, prefer_fewer_sources=prefer_fewer_sources)
    if packages is None:
        return {'status': '转人工', 'reason': '已知活动箱规，当前子单组合超出分包搜索范围'}
    result = _source_outcome(packages, rule['displayName'], capacity)
    result['preferFewerSources'] = prefer_fewer_sources
    if prefer_fewer_sources and len(groups) > 1:
        result['basis'] += '，优先保留完整子单，再减少同一运单涉及的子单数'
    return result


def _source_outcome(packages, basis, capacity=None):
    totals = []
    for package in packages:
        goods = Counter()
        for items in package.values():
            goods.update(items)
        totals.append(dict(goods))
    return {'status': '完整方案', 'split': len(packages) > 1,
            'basis': basis, 'packages': totals, 'sourcePackages': packages,
            **({'ordinaryCapacity': capacity} if capacity is not None else {})}


def _source_allocations_from_totals(sources, packages):
    owners = defaultdict(Counter)
    for source in sources:
        for line in source['lines']:
            for code, quantity in line['items'].items():
                owners[code][source['source_ref']] += quantity
    if any(len(refs) > 1 and sum(code in package for package in packages) > 1
           for code, refs in owners.items()):
        return None
    result = []
    for package in packages:
        allocations = defaultdict(dict)
        for code, quantity in package.items():
            for ref in owners[code]:
                take = min(quantity, owners[code][ref])
                if take:
                    allocations[ref][code] = take
                    owners[code][ref] -= take
                    quantity -= take
            if quantity:
                return None
        result.append(dict(allocations))
    return result if all(not refs.total() for refs in owners.values()) else None


def _better_source_plan(candidate, baseline, reference, sources):
    if candidate is None or candidate['status'] != '完整方案':
        return False
    if baseline is None and reference is not None:
        baseline = _source_allocations_from_totals(sources, reference['packages'])
        if baseline is None:
            return len(candidate['packages']) <= len(reference['packages'])
    if baseline is None:
        return True
    capacity = candidate['ordinaryCapacity']
    if any(sum(sum(items.values()) for items in package.values()) > capacity for package in baseline):
        return True
    proposed = candidate['sourcePackages']
    quality, previous = plan_quality(proposed), plan_quality(baseline)
    if quality == previous and candidate.get('preferFewerSources'):
        return max(map(len, proposed)) < max(map(len, baseline))
    return quality < previous


def _purchase_plan(sources, goods, rules, catalog, fixed=None, baseline=None):
    """Match the actual sales variant and the complete contents of each purchase."""
    links = {(line.get('spu'), line.get('sku')) for source in sources for line in source['lines']}
    rule = next((r for r in rules if links == {(r['spu'], r['sku'])}), None)
    if rule is None:
        return None
    unit = rule['unitItems']
    first_code = next(iter(unit))
    portions = {}
    for source in sources:
        items = Counter()
        for line in source['lines']:
            items.update(line['items'])
        n = items[first_code] // unit[first_code]
        ref = source.get('source_ref')
        if not ref or ref in portions or not n or items != {code: q * n for code, q in unit.items()}:
            return None
        portions[ref] = n

    strategy = rule['strategy']
    if fixed is not None and not (strategy == 'balance_whole_units'
                                  and fixed.get('split') is True and fixed['status'] != '完整方案'):
        return None
    if strategy == 'single_confirmed_bundle':
        if sum(portions.values()) != 1:
            return None
        packages = [{next(iter(portions)): dict(unit)}]
    elif strategy == 'one_parcel_per_unit':
        packages = [{ref: dict(unit)} for ref, n in portions.items() for _ in range(n)]
    elif strategy == 'balance_whole_units':
        quantity_rule = next((r for r in catalog.confirmed_parcel_quantity_rules
                              if r.rule_id == rule['quantityRuleId'] and r.matches_scope(goods)), None)
        if quantity_rule is None or len(unit) != 1:
            return None
        maximum = quantity_rule.maximum_quantity
        size = unit[first_code]
        capacity = maximum // size
        total = goods.total()
        if total <= maximum or not capacity:
            return None
        for box in catalog.dedicated_original_cartons:
            if (box.inventory_status == InventoryStatus.ACTIVE and first_code in box.allowed_merchant_codes
                    and total >= box.minimum_shippable_quantity):
                return None
        # Whole portions are a preference within the ordinary minimum parcel count.
        n = sum(portions.values())
        if (n + capacity - 1) // capacity != (total + maximum - 1) // maximum:
            return None
        groups = {ref: Counter({first_code: count}) for ref, count in portions.items()}
        packages = plan_sources(groups, capacity, balance_loads=True)
        if packages is None:
            return None
        for package in packages:
            for items in package.values():
                items[first_code] *= size
        if baseline is not None:
            previous_sizes = sorted((sum(sum(items.values()) for items in p.values())
                                     for p in baseline), reverse=True)
            whole_portions = all(items[first_code] % size == 0 for p in baseline for items in p.values())
            proposed_sizes = [sum(items[first_code] for items in p.values()) for p in packages]
            if (whole_portions and max(previous_sizes) <= maximum and
                    (plan_quality(baseline), previous_sizes) <= (plan_quality(packages), proposed_sizes)):
                return {'status': '保留历史方案'}
    else:
        raise ValueError(f"未知活动包型规则 {strategy}")
    if baseline is not None and _same_allocations(packages, baseline):
        return {'status': '保留历史方案'}
    return _source_outcome(packages, rule['reason'])


def _same_allocations(first, second):
    def key(packages):
        return sorted(json.dumps(package, sort_keys=True) for package in packages)
    return key(first) == key(second)


def _mixed_carton_advice(goods, catalog):
    known = Counter({code: n for code, n in goods.items() if catalog.product(code)})
    missing = sorted(goods.keys() - known.keys())
    if len(goods) < 2 or not known or any(catalog.product(code).brand_id != 'kgos' for code in known):
        return None
    if not missing and len({catalog.product(code).product_spec_id for code in known}) == 1:
        return None
    cartons = sorted((box for box in catalog.candidate_cartons_for_codes(known)
                      if box.inventory_status == InventoryStatus.ACTIVE),
                     key=lambda box: catalog.usable_carton_dimensions(box).volume, reverse=True)
    volume = sum(catalog.product(code).dimensions.volume * n for code, n in known.items())
    estimated = any(catalog.product(code).dimension_source.value == 'estimated' for code in known)
    evidence = '（含估计尺寸）' if estimated else ''
    deadline = monotonic() + 1.6
    for carton in cartons:
        inner = catalog.usable_carton_dimensions(carton)
        if volume > inner.volume or monotonic() >= deadline:
            break
        units = units_from_catalog(catalog, [PackingLine(code, n) for code, n in known.items()])
        result = search_packing(inner, units, max_search_seconds=min(0.5, max(0.001, deadline - monotonic())),
                                require_full_support=True)
        if (Counter(p.merchant_code for p in result.placements) == known and
                layout_is_fully_supported(inner, result.placements)):
            reason = f'{known.total()} 件商品{evidence}在「{carton.display_name}」内有完整支撑的摆法'
            reason += '，整包仍需实物核对' if missing else '，可优先试单包，请核对重量与同寄要求'
            return {'status': '验装参考', 'reason': reason, 'missingCodes': missing}
    reason = f'当前未找到 {known.total()} 件已知尺寸商品的完整支撑摆法，请人工核对'
    return {'status': '验装参考', 'reason': reason, 'missingCodes': missing}


def predict(request: dict, target: Path) -> dict:
    rules = target / RULES_PATH
    sys.path.insert(0, str(rules))
    from business_exceptions import known_order
    from confirmed_activity import suggest as confirmed_suggestion
    import flexible_packing
    from plan_engine import business_rule, compare_constraints, hard_violation, total_goods
    from source_scope import known as known_non_platform

    with gzip.open(rules / "审单规则库.json.gz", "rt", encoding="utf-8") as stream:
        model = json.load(stream)
    catalog_path = PROJECT / "data/packing-dimensions.json"
    current_packing = json.loads(catalog_path.read_text())
    model["packing"] = {key: current_packing[key] for key in model["packing"]}

    sources = request["sources"]
    refs = [source.get("source_ref") for source in sources]
    for alias in set(model["shop_ids"].values()):
        if known_order(alias, refs):
            return {"status": "范围外", "reason": "退款自动解合单异常"}
        if reason := known_non_platform(alias, refs):
            return {"status": "范围外", "reason": reason}

    order = {"transport": "普通快递", "policy": "常规", "sources": sources}
    legacy_order = dict(order, shop="普通快递", date=date.min.isoformat())
    goods = total_goods(order)
    physical = business_rule(order, goods, model["packing"])
    baseline = request.get('historicalPackages')
    flexible_packing.PROJECT = PROJECT
    # 原规则只对已确认可以灵活拆分的 SKU 与实物明细生效。沿用其证据命名空间。
    flexible = flexible_packing.suggest(dict(legacy_order, shop="蓄力生长"))
    outcome = flexible
    known_links = {tuple(key.split("|", 2)[1:]) for key in model["campaign"]["bindings"]}
    november = json.loads((rules / "丰瑞宁货盘.json").read_text())
    known_links.update((recipe["spu"], recipe["sku"]) for recipe in november["recipes"])
    keys = _reference_keys(sources, model, known_links)
    if outcome is None and keys:
        with gzip.open(rules / "覆盖率复验" / "补充已核规则.json.gz", "rt", encoding="utf-8") as stream:
            outcome = _reference_plan(keys, model, json.load(stream), goods)
    if outcome is not None and outcome.get("status") == "完整方案":
        outcome = compare_constraints(outcome, goods, model["packing"], physical)
    fixed = confirmed_suggestion(legacy_order) or physical
    can_compare = flexible is None and (outcome is None or outcome['status'] == '完整方案')
    catalog = DimensionCatalog.load(catalog_path)
    if can_compare and request.get('sourceAware', True):
        purchase = _purchase_plan(sources, goods, current_packing.get('purchaseParcelPreferences', ()),
                                  catalog, fixed, baseline)
        if purchase is not None:
            return purchase
    confirmed_original = (
        fixed is physical and physical is not None and physical['status'] == '完整方案'
        and any(box.get('closedShippingUnit') and box.get('inventoryStatus') == 'active'
                and box['cartonId'] == physical['basis']
                for box in current_packing.get('dedicatedOriginalCartons', ()))
    )
    if baseline is not None and len(baseline) > 1 and can_compare and confirmed_original:
        outcome = physical
    elif can_compare and fixed is None and request.get('sourceAware', True):
        candidate = _source_aware_plan(sources, goods, current_packing.get('sourceAwareParcelRules', ()), catalog)
        if _better_source_plan(candidate, baseline, outcome, sources) or (
            outcome is None and baseline is None and candidate is not None
        ):
            outcome = candidate
        elif baseline is not None:
            if outcome is None and len(baseline) == 1 and any(not catalog.product(code) for code in goods):
                if not hard_violation([dict(goods)], model['packing']):
                    advice = _mixed_carton_advice(goods, catalog)
                    if advice is not None:
                        advice['reason'] = '已有历史单包。' + advice['reason']
                        return advice
            return {'status': '保留历史方案'}
    elif baseline is not None:
        return {'status': '保留历史方案'}
    if outcome is None:
        outcome = fixed or _ordinary_geometry(goods, catalog, sources)
    if outcome is None and not hard_violation([dict(goods)], model['packing']):
        outcome = _mixed_carton_advice(goods, catalog)
    if outcome is None:
        outcome = {"status": "转人工", "reason": "当前实物明细缺少可复用方案或适用箱规"}
    if outcome.get("status") == "完整方案" and outcome.get("basis", "").isascii():
        basis = outcome["basis"]
        names = {
            rule.get("cartonId") or rule.get("ruleId"): rule.get("displayName")
            for ruleset in model["packing"].values()
            for rule in ruleset
        }
        outcome["basis"] = names.get(basis) or "按已确认的包装规则"
    return {
        key: outcome[key]
        for key in ("status", "split", "basis", "reason", "packages", "sourcePackages", "装箱依据", "missingCodes")
        if key in outcome
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", type=Path, help="安装有固定校验值的本机研究归档")
    parser.add_argument("--predict", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    target = installed_path()
    if args.install:
        install(args.install, target)
        print(target)
    elif args.predict:
        print(json.dumps(predict(json.load(sys.stdin), target), ensure_ascii=False))
    else:
        parser.error("请指定 --install")


if __name__ == "__main__":
    main()
