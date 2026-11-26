"""Adapt an ERP snapshot to an ordinary-parcel preview and a validated local draft."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import os
import re
import subprocess
import sys

from .models import OrderSnapshot
from .package_plan import (
    Package,
    PackageDraft,
    PackageItem,
    PackagePlan,
    PackagePlanValidationError,
    SourceSnapshot,
)
from .parcel_preview_runtime import PROJECT, installed_path


_NOTE = re.compile(r"^(?:备注|留言|买家留言|卖家备注|订单商品备注|系统备注)[：:]\s*(\S.*)$")
_SHIPPING = re.compile(r"^(?:运输方式|发货方式)[：:]\s*(\S.*)$")


@dataclass(frozen=True)
class ParcelPreview:
    status: str
    detail: str
    draft: PackageDraft | None = None
    carton_names: tuple[str, ...] = ()
    parcel_unconfirmed: bool = False


def _request(snapshot: OrderSnapshot, source: SourceSnapshot) -> tuple[dict, bool]:
    if snapshot.has_suite_action or any(p.title.startswith("【套件】") for p in snapshot.products):
        raise ValueError("套件需要先转为实际发货明细")
    if snapshot.raw_attributes.get("source") == "sys":
        raise ValueError("系统来源订单需先核对业务类型")
    summary = snapshot.raw_lines
    if "收件人" in summary:
        summary = summary[:summary.index("收件人")]
    line_groups = [summary, *(group.raw_lines for group in snapshot.groups)]
    lines = [line for group in line_groups for line in group]
    shipping = {match[1] for line in lines if (match := _SHIPPING.fullmatch(line))}
    if shipping and not shipping <= {"普通快递", "快递"}:
        raise ValueError("当前发货方式需人工确认")
    if any(_NOTE.fullmatch(line) for line in lines):
        raise ValueError("原单有备注或留言，请先核对发货要求")

    groups: dict[str, dict[tuple[str, str], Counter]] = {}
    for product in source.products:
        if not product.merchant_code or product.quantity <= 0:
            raise ValueError("缺少商品编码或有效数量")
        group = groups.setdefault(_source_ref(product), {})
        key = (product.platform_product_id, product.platform_sku_id)
        group.setdefault(key, Counter())[product.merchant_code] += product.quantity
    request = {
        "sources": [
            {
                "source_ref": ref,
                "lines": [
                    {"spu": spu, "sku": sku, "items": dict(items)}
                    for (spu, sku), items in group.items()
                ],
            }
            for ref, group in groups.items()
        ],
    }
    if any(not product.platform_order_number.strip() for product in source.products):
        request["sourceAware"] = False
    return request, not shipping


def _source_ref(product) -> str:
    return product.platform_order_number.strip() or product.source_group.strip()


def plan_by_source(source: SourceSnapshot, plan: PackagePlan) -> list[dict[str, dict[str, int]]]:
    products = source.product_by_id
    result = []
    for package in plan.packages:
        allocations = defaultdict(Counter)
        for item in package.items:
            product = products[item.source_product_id]
            allocations[_source_ref(product)][product.merchant_code] += item.quantity
        result.append({ref: dict(items) for ref, items in allocations.items()})
    return result


def _draft_from_packages(source: SourceSnapshot, raw: object, *, source_owned=False) -> PackageDraft:
    if not isinstance(raw, list) or not raw:
        raise PackagePlanValidationError("建议的包裹明细无效")
    requested = []
    for package in raw:
        if not isinstance(package, dict) or not package:
            raise PackagePlanValidationError("建议的包裹明细无效")
        allocated = {}
        for ref, items in (package.items() if source_owned else (("", package),)):
            if not isinstance(ref, str) or (source_owned and not ref) or not isinstance(items, dict) or not items:
                raise PackagePlanValidationError("建议的包裹来源无效")
            for code, qty in items.items():
                if not isinstance(code, str) or type(qty) is not int or qty <= 0:
                    raise PackagePlanValidationError("建议的包裹明细无效")
                allocated[ref, code] = qty
        requested.append(allocated)

    lines = defaultdict(list)
    totals: Counter = Counter()
    for item in source.products:
        key = (_source_ref(item) if source_owned else "", item.merchant_code)
        lines[key].append(item)
        totals[key] += item.quantity
    suggested: Counter = Counter()
    for package in requested:
        suggested.update(package)
    if totals != suggested:
        raise PackagePlanValidationError("建议的商品来源、编码或数量与原单不符")
    for key, items in lines.items():
        identities = {
            (_source_ref(item), item.platform_product_id, item.platform_sku_id)
            for item in items
        }
        if len(identities) > 1 and sum(key in package for package in requested) > 1:
            raise PackagePlanValidationError("同一编码来自多个订单或规格，需人工确认每包来源")

    remaining = {item.source_product_id: item.quantity for item in source.products}
    packages = []
    for index, package in enumerate(requested, start=1):
        allocations = []
        for key, quantity in package.items():
            for item in lines[key]:
                available = remaining[item.source_product_id]
                count = min(quantity, available)
                if count:
                    allocations.append(PackageItem(item.source_product_id, item.display_name, count))
                    remaining[item.source_product_id] -= count
                    quantity -= count
                if not quantity:
                    break
        packages.append(Package(f"package-{index}", tuple(allocations)))
    draft = PackageDraft(source.snapshot_id, tuple(packages))
    draft.confirm(source)
    return draft


def calculate(snapshot: OrderSnapshot, source: SourceSnapshot, *, baseline: PackagePlan | None = None) -> ParcelPreview:
    try:
        request, parcel_unconfirmed = _request(snapshot, source)
    except ValueError as exc:
        return ParcelPreview("待人工判断", str(exc))
    if not installed_path().is_dir():
        return ParcelPreview("建议暂不可用", "本机尚未安装普通快递规则")
    if baseline is not None:
        request["historicalPackages"] = plan_by_source(source, baseline)
    try:
        child = subprocess.run(
            [sys.executable, "-B", "-m", "order_review.parcel_preview_runtime", "--predict"],
            env={**os.environ, "PYTHONPATH": str(PROJECT / "src")},
            input=json.dumps(request, ensure_ascii=False),
            encoding="utf-8",
            capture_output=True,
            check=True,
            timeout=4,
        )
        outcome = json.loads(child.stdout)
        status = outcome["status"]
        if status != "完整方案":
            if status == "验装参考":
                missing = set(outcome.get("missingCodes", ()))
                names = dict.fromkeys(p.display_name for p in source.products if p.merchant_code in missing)
                detail = outcome["reason"]
                if names:
                    detail += "。缺少包装尺寸：" + "、".join(names)
                return ParcelPreview(status, detail)
            caption = "建议拆分，待确认每包商品" if outcome.get("split") is True else "待人工判断"
            return ParcelPreview(caption, outcome.get("reason") or "缺少适用的包裹依据")
        source_owned = "sourcePackages" in outcome
        draft = _draft_from_packages(
            source, outcome["sourcePackages"] if source_owned else outcome["packages"],
            source_owned=source_owned,
        )
        proof = outcome.get("装箱依据")
        cartons = ()
        if isinstance(proof, list) and len(proof) == len(draft.packages):
            cartons = tuple(
                item.get("箱型", "") if isinstance(item, dict) else "" for item in proof
            )
        return ParcelPreview("完整方案", outcome["basis"], draft, cartons, parcel_unconfirmed)
    except PackagePlanValidationError as exc:
        return ParcelPreview("待人工判断", str(exc))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return ParcelPreview("建议暂不可用", "本单计算未完成，可继续手动处理")
