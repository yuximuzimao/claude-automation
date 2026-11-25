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
        group = groups.setdefault(product.platform_order_number or product.source_group, {})
        key = (product.platform_product_id, product.platform_sku_id)
        group.setdefault(key, Counter())[product.merchant_code] += product.quantity
    return {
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
    }, not shipping


def _draft_from_packages(source: SourceSnapshot, raw: object) -> PackageDraft:
    if not isinstance(raw, list) or not raw or any(
        not isinstance(package, dict) or not package
        or any(not isinstance(code, str) or type(qty) is not int or qty <= 0
               for code, qty in package.items())
        for package in raw
    ):
        raise PackagePlanValidationError("建议的包裹明细无效")

    lines = defaultdict(list)
    totals: Counter = Counter()
    for item in source.products:
        lines[item.merchant_code].append(item)
        totals[item.merchant_code] += item.quantity
    suggested: Counter = Counter()
    for package in raw:
        suggested.update(package)
    if totals != suggested:
        raise PackagePlanValidationError("建议的商品编码或数量与原单不符")
    for code, items in lines.items():
        identities = {
            (item.platform_order_number or item.source_group, item.platform_product_id, item.platform_sku_id)
            for item in items
        }
        if len(identities) > 1 and sum(code in package for package in raw) > 1:
            raise PackagePlanValidationError("同一编码来自多个订单或规格，需人工确认每包来源")

    remaining = {item.source_product_id: item.quantity for item in source.products}
    packages = []
    for index, package in enumerate(raw, start=1):
        allocations = []
        for code, quantity in package.items():
            for item in lines[code]:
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


def calculate(snapshot: OrderSnapshot, source: SourceSnapshot) -> ParcelPreview:
    try:
        request, parcel_unconfirmed = _request(snapshot, source)
    except ValueError as exc:
        return ParcelPreview("待人工判断", str(exc))
    if not installed_path().is_dir():
        return ParcelPreview("建议暂不可用", "本机尚未安装普通快递规则")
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
            caption = "建议拆分，待确认每包商品" if outcome.get("split") is True else "待人工判断"
            return ParcelPreview(caption, outcome.get("reason") or "缺少适用的包裹依据")
        draft = _draft_from_packages(source, outcome["packages"])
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
