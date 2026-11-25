"""Install and run the local ordinary-parcel rules used by the sidebar."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import gzip
import hashlib
import json
from math import prod
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile

from .carton_packing import (
    PackingLine,
    assess_catalog_carton,
    layout_is_fully_supported,
    layout_is_valid,
)
from .dimension_catalog import DimensionCatalog, InventoryStatus


VERSION = 20261125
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


def predict(request: dict, target: Path) -> dict:
    rules = target / RULES_PATH
    sys.path.insert(0, str(rules))
    from business_exceptions import known_order
    from confirmed_activity import suggest as confirmed_suggestion
    import flexible_packing
    from plan_engine import business_rule, compare_constraints, total_goods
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
    flexible_packing.PROJECT = PROJECT
    # 原规则只对已确认可以灵活拆分的 SKU 与实物明细生效。沿用其证据命名空间。
    outcome = flexible_packing.suggest(dict(legacy_order, shop="蓄力生长"))
    known_links = {tuple(key.split("|", 2)[1:]) for key in model["campaign"]["bindings"]}
    november = json.loads((rules / "丰瑞宁货盘.json").read_text())
    known_links.update((recipe["spu"], recipe["sku"]) for recipe in november["recipes"])
    keys = _reference_keys(sources, model, known_links)
    if outcome is None and keys:
        with gzip.open(rules / "覆盖率复验" / "补充已核规则.json.gz", "rt", encoding="utf-8") as stream:
            outcome = _reference_plan(keys, model, json.load(stream), goods)
    if outcome is None:
        # 已确认实物规则沿用归档函数。该函数验证旧输入形状，店铺和日期不来自待审订单。
        outcome = confirmed_suggestion(legacy_order) or physical
        if outcome is None:
            outcome = _ordinary_geometry(goods, DimensionCatalog.load(catalog_path), sources)
    elif outcome.get("status") == "完整方案":
        outcome = compare_constraints(outcome, goods, model["packing"], physical)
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
        for key in ("status", "split", "basis", "reason", "packages", "装箱依据")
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
