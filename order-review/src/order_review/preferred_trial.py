"""Read the first-choice plans actually presented by the sidebar and their outcomes."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from .case_repository import sidecar_directory
from .order_identity import same_order_signature_key
from .package_plan import PackagePlan, SourceSnapshot


RESULTS = {
    "direct": "直接采用", "modified": "修改后采用", "other": "另选方案",
    "manual": "无首选时人工处理", "unknown": "展示后结果未知",
}


def order_fields(source: SourceSnapshot) -> dict:
    signature = same_order_signature_key(source) or source.snapshot_id
    return {"orderKey": sha256(signature.encode()).hexdigest(), "systemOrderId": source.system_order_id,
            "platformOrderNumbers": list(source.platform_order_numbers)}


def package_contents(source: SourceSnapshot, plan: PackagePlan) -> list:
    """Ignore parcel order and row order, retaining the product and its child order."""
    products = source.product_by_id
    packages = []
    for package in plan.packages:
        totals = Counter()
        for item in package.items:
            product = products[item.source_product_id]
            ref = product.platform_order_number or product.source_group
            totals[(ref, product.merchant_code, product.platform_sku_id, product.display_name)] += item.quantity
        packages.append([list(key) + [quantity] for key, quantity in sorted(totals.items())])
    return sorted(packages)


def trial_report(path: Path, since: date | None = None) -> dict:
    chosen, shown = {}, {}
    bad_lines = []
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                try:
                    event = json.loads(line)
                    key = event["orderKey"]
                    kind = event["event"]
                    if (event["version"] != 1 or not isinstance(key, str) or not key
                            or not isinstance(event["systemOrderId"], str)
                            or not isinstance(event["platformOrderNumbers"], list)
                            or not all(isinstance(ref, str) for ref in event["platformOrderNumbers"])):
                        raise ValueError("invalid trial record")
                    if datetime.fromisoformat(event["occurredAt"]).tzinfo is None:
                        raise ValueError("timestamp without timezone")
                    if kind in {"shown", "decision"} and (
                        not isinstance(event["basis"], str) or
                        event["suggestedPackages"] is not None and not isinstance(event["suggestedPackages"], list)
                    ):
                        raise ValueError("invalid displayed suggestion")
                    if kind in {"decision", "revision"} and (
                        event["actualPackages"] is not None and not isinstance(event["actualPackages"], list)
                    ):
                        raise ValueError("invalid chosen plan")
                    if kind == "shown":
                        shown[key] = {**event, "result": "unknown"}
                    elif kind == "decision" and event["result"] in RESULTS:
                        chosen[key] = event
                    elif kind == "revision":
                        previous = chosen.get(key) or shown.get(key)
                        if previous is not None:
                            result = ("manual" if previous["suggestedPackages"] is None else
                                      "direct" if event["actualPackages"] == previous["suggestedPackages"]
                                      and previous["result"] == "direct" else "modified")
                            chosen[key] = {**previous, **event, "result": result}
                    else:
                        raise ValueError("invalid trial event")
                except (ValueError, KeyError, TypeError):
                    bad_lines.append(number)
    orders = sorted((shown | chosen).values(), key=lambda row: row["occurredAt"])
    if since is not None:
        zone = ZoneInfo("Asia/Shanghai")
        orders = [row for row in orders if datetime.fromisoformat(row["occurredAt"]).astimezone(zone).date() >= since]
    counts = Counter(row["result"] for row in orders)
    return {"orders": orders, "counts": {k: counts[k] for k in RESULTS}, "invalidLines": bad_lines}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="按订单查看浮窗首选试用结果")
    parser.add_argument("--path", type=Path, default=sidecar_directory() / "preferred-plan-trial.jsonl")
    parser.add_argument("--since", type=date.fromisoformat, help="按北京时间筛选最后一次选择或展示日期")
    parser.add_argument("--json", action="store_true", help="含原首选与实际逐包商品明细")
    args = parser.parse_args(argv)
    report = trial_report(args.path, args.since)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("首选试用 ·", "，".join(f"{RESULTS[k]} {n} 单" for k, n in report["counts"].items()))
        for row in report["orders"]:
            print(row["systemOrderId"], "/".join(row["platformOrderNumbers"]), RESULTS[row["result"]],
                  row.get("action", "展示"), row.get("basis", ""))
        if report["invalidLines"]:
            print("无法读取的日志行", report["invalidLines"])
    return int(bool(report["invalidLines"]))


if __name__ == "__main__":
    raise SystemExit(main())
