"""本次混合拆分响应与拆前方案的逐包核验。"""
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import base64
import json
import socket
import time
from urllib.parse import urlsplit

from . import cdp
from .case_backup import atomic_write_bytes
from .package_plan import PackagePlan, SourceSnapshot


class SplitEvidenceError(ValueError):
    """缺少核验证据，或响应与方案不一致。"""


@dataclass(frozen=True)
class SplitHttpResponse:
    status: int
    payload: Any


def save_split_response(path: Path, response: SplitHttpResponse, *, execution_id: str,
                        original_sid: str, received_at: str) -> None:
    """先留存同次响应中与拆分有关的 JSON 字段，再由独立的核验函数解释它们。"""
    body = response.payload if isinstance(response.payload, dict) else {}
    data = body.get("data")
    data = data if isinstance(data, dict) else {}
    split = data.get("splitResult")
    receipt = {
        "schemaVersion": 1, "executionId": execution_id, "receivedAt": received_at,
        "targetSystemOrderId": original_sid, "httpStatus": response.status,
    }
    if "result" in body:
        receipt["result"] = body["result"]
    if isinstance(split, dict):
        receipt["splitResult"] = {
            key: split[key] for key in ("sidSplitSidsMap", "insertSids") if key in split
        }
    elif "splitResult" in data:
        receipt["splitResultType"] = type(split).__name__

    trades = data.get("list")
    if isinstance(trades, list):
        rows = []
        indices_by_sid = {}
        for index, trade in enumerate(trades):
            row = {"listIndex": index}
            if isinstance(trade, dict):
                row.update({key: trade[key] for key in ("sid", "orderList", "orders") if key in trade})
                sid = trade.get("sid")
                if type(sid) in (str, int) and str(sid).strip():
                    indices_by_sid.setdefault(str(sid).strip(), []).append(index)
            else:
                row["rowType"] = type(trade).__name__
            rows.append(row)
        receipt["rows"] = rows
        receipt["duplicateSidIndexes"] = {sid: indexes for sid, indexes in indices_by_sid.items() if len(indexes) > 1}
    elif "list" in data:
        receipt["listType"] = type(trades).__name__
    atomic_write_bytes(path, json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8"))


@contextmanager
def observe_split_response(target_id: str, origin: str):
    """只监听当前标签页的新请求，关闭连接即结束观察。"""
    with socket.create_connection(("localhost", cdp.CHROME_PORT), timeout=5) as sock:
        cdp._websocket_handshake(sock, cdp.CHROME_PORT, f"/devtools/page/{target_id}")
        cdp._send_ws_json(sock, {"id": 1, "method": "Network.enable", "params": {"maxPostDataSize": 0}})
        deadline = time.monotonic() + 5
        while True:
            reply = _receive(sock, deadline)
            if reply.get("id") == 1:
                if "error" in reply:
                    raise SplitEvidenceError("无法监听本次拆分响应")
                break
        yield lambda: _read_response(sock, origin)


def _receive(sock, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SplitEvidenceError("等候本次拆分响应超时")
    sock.settimeout(remaining)
    try:
        return cdp._recv_ws_json(sock)
    except TimeoutError as exc:
        raise SplitEvidenceError("等候本次拆分响应超时") from exc


def _read_response(sock, origin):
    deadline = time.monotonic() + 15
    request_id = None
    http_status = None
    body_requested = False
    while True:
        event = _receive(sock, deadline)
        method = event.get("method")
        params = event.get("params", {})
        if method == "Network.requestWillBeSent":
            request = params["request"]
            url = urlsplit(request["url"])
            if (request["method"] == "POST" and f"{url.scheme}://{url.netloc}" == origin
                    and url.path.rstrip("/").endswith("/trade/split/mix")):
                if request_id is not None or params.get("redirectResponse"):
                    raise SplitEvidenceError("同一次确认出现多个拆分请求或重定向")
                request_id = params["requestId"]
            elif request_id is not None and request_id == params.get("requestId"):
                raise SplitEvidenceError("拆分请求发生重定向")
        elif body_requested and event.get("id") == 2:
            body = event.get("result", {}).get("body")
            if not isinstance(body, str):
                raise SplitEvidenceError("无法读取本次拆分响应正文")
            try:
                if event["result"].get("base64Encoded"):
                    body = base64.b64decode(body, validate=True)
                return SplitHttpResponse(http_status, json.loads(body))
            except (ValueError, UnicodeError) as exc:
                raise SplitEvidenceError("拆分响应正文格式无法识别") from exc
        elif request_id is not None and params.get("requestId") == request_id:
            if method == "Network.responseReceived":
                http_status = params["response"]["status"]
            elif method == "Network.loadingFailed":
                raise SplitEvidenceError("本次拆分请求未正常完成")
            elif method == "Network.loadingFinished" and http_status is not None and not body_requested:
                cdp._send_ws_json(sock, {"id": 2, "method": "Network.getResponseBody",
                                         "params": {"requestId": request_id}})
                body_requested = True


def _identity(value, field):
    if type(value) not in (str, int) or not str(value).strip():
        raise SplitEvidenceError(f"缺少有效的{field}")
    return str(value).strip()


def _key(tid, code, sku, label):
    return (_identity(tid, f"{label}来源子单号"), _identity(code, f"{label} ERP 商品编码"),
            _identity(sku, f"{label}平台 SKU"))


def _check_inserted_ids(inserted, expected):
    expected_text = "、".join(expected)
    prefix = f"新增系统单号与结果清单不一致。按原单映射应新增 {len(expected)} 个（{expected_text}）"
    if not isinstance(inserted, list):
        raise SplitEvidenceError(f"{prefix}，insertSids 字段类型为 {type(inserted).__name__}，需要列表")
    actual = []
    for index, value in enumerate(inserted, 1):
        if type(value) not in (str, int) or not str(value).strip():
            raise SplitEvidenceError(f"{prefix}，insertSids 共 {len(inserted)} 项，"
                                     f"第 {index} 项不是有效单号（{type(value).__name__}）")
        actual.append(str(value).strip())
    if Counter(actual) != Counter(expected):
        # 只记 ID 清单与重复次数，不把订单正文或嵌套对象写入执行回执。
        counts = Counter(actual)
        labels = []
        for sid, count in list(counts.items())[:12]:
            valid_id = sid.isascii() and len(sid) <= 64 and sid.replace("-", "").replace("_", "").isalnum()
            label = sid if valid_id else "格式异常的单号"
            labels.append(f"{label} ×{count}" if count > 1 else label)
        if len(counts) > 12:
            labels.append("…")
        actual_text = "、".join(labels) or "空清单"
        raise SplitEvidenceError(f"{prefix}，insertSids 实际 {len(actual)} 项（{actual_text}）")


def _detail_shape(row: dict, field: str) -> str:
    if field not in row:
        return "缺失"
    value = row[field]
    if isinstance(value, list):
        return f"有 {len(value)} 行"
    return "为 null" if value is None else f"类型为 {type(value).__name__}"


def _detail_counts(trade: dict, sid: str, field: str) -> Counter:
    lines = trade[field]
    if not isinstance(lines, list) or not lines:
        raise SplitEvidenceError(f"结果单 {sid} 的 {field} {_detail_shape(trade, field)}")
    counts = Counter()
    for index, line in enumerate(lines, 1):
        label = f"结果单 {sid} {field} 第 {index} 行"
        if not isinstance(line, dict):
            raise SplitEvidenceError(f"{label} 缺少商品明细")
        if line.get("sid") is not None and _identity(line["sid"], f"{label}系统单号") != sid:
            raise SplitEvidenceError(f"{label} 商品行所属系统单号与结果单不符")
        key = _key(line.get("tid"), line.get("sysOuterId"), line.get("skuId"), label)
        quantity = line.get("num")
        if type(quantity) not in (str, int) or not str(quantity).isascii() or not str(quantity).isdecimal() or int(quantity) < 1:
            raise SplitEvidenceError(f"{label} 件数无效")
        counts[key] += int(quantity)
    return counts


def _result_counts(trade: dict, sid: str) -> Counter:
    fields = [field for field in ("orderList", "orders") if field in trade]
    if not fields:
        raise SplitEvidenceError(f"结果单 {sid} 同时缺少 orderList 和 orders")
    counts = _detail_counts(trade, sid, fields[0])
    if len(fields) == 2:
        other = _detail_counts(trade, sid, fields[1])
        if counts != other:
            key = next(key for key in counts | other if counts[key] != other[key])
            raise SplitEvidenceError(f"结果单 {sid} 的两份明细不一致：子单 {key[0]} 商品 {key[1]} "
                                     f"SKU {key[2]} 在 orderList 中有 {counts[key]} 件，orders 中有 {other[key]} 件")
    return counts


def verify_split_response(source: SourceSnapshot, plan: PackagePlan, payload: dict) -> tuple[str, ...]:
    if not isinstance(payload, dict) or type(payload.get("result")) is not int or payload["result"] != 1:
        raise SplitEvidenceError("ERP 未返回拆分成功标记")
    data = payload.get("data")
    split = data.get("splitResult") if isinstance(data, dict) else None
    mapping = split.get("sidSplitSidsMap") if isinstance(split, dict) else None
    if not isinstance(mapping, dict) or set(mapping) != {source.system_order_id}:
        raise SplitEvidenceError("本次响应无法唯一关联当前原单")
    values = mapping[source.system_order_id]
    if not isinstance(values, list):
        raise SplitEvidenceError("缺少结果系统订单号清单")
    ids = tuple(_identity(value, "结果系统订单号") for value in values)
    if len(set(ids)) != len(ids) or source.system_order_id not in ids or len(ids) != len(plan.packages):
        raise SplitEvidenceError("结果系统单号重复、缺少保留号或包数与方案不符")
    if "insertSids" in split:
        _check_inserted_ids(split["insertSids"], [sid for sid in ids if sid != source.system_order_id])

    keys = {}
    original = Counter()
    for product in source.products:
        key = _key(product.platform_order_number, product.merchant_code, product.platform_sku_id, "拆前")
        keys[product.source_product_id] = key
        original[key] += product.quantity
    expected = []
    for package in plan.packages:
        counts = Counter()
        for item in package.items:
            counts[keys[item.source_product_id]] += item.quantity
        expected.append(counts)

    trades = data.get("list")
    if not isinstance(trades, list):
        raise SplitEvidenceError("拆分响应缺少结果订单列表")
    actual = {}
    for trade in trades:
        if not isinstance(trade, dict):
            raise SplitEvidenceError("结果订单列表格式无法识别")
        sid = _identity(trade.get("sid"), "结果行系统订单号")
        if sid not in ids:
            continue
        if sid in actual:
            raise SplitEvidenceError(f"拆分响应 data.list 重复出现结果单 {sid}")
        actual[sid] = _result_counts(trade, sid)
    missing = [sid for sid in ids if sid not in actual]
    if missing:
        raise SplitEvidenceError(f"缺少结果单明细：{'、'.join(missing)}")
    total = sum(actual.values(), Counter())
    if total != original:
        key = next(key for key in (original | total) if original[key] != total[key])
        raise SplitEvidenceError(f"子单 {key[0]} 商品 {key[1]} SKU {key[2]} 合计不符，"
                                 f"拆前 {original[key]} 件、拆后 {total[key]} 件")
    for sid, counts in actual.items():
        if counts not in expected:
            detail = "、".join(f"{tid}/{code}/{sku} ×{n}" for (tid, code, sku), n in counts.items())
            raise SplitEvidenceError(f"结果单 {sid} 的分包与方案不符（子单/编码/SKU）：{detail}")
        expected.remove(counts)
    return ids
