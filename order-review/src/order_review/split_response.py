"""监听混合拆分响应，并从回执定位本次生成的系统订单号。"""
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


def _check_inserted_ids(inserted, expected):
    expected_text = "、".join(expected)
    prefix = f"新增系统单号与结果清单不一致。按原单映射应新增 {len(expected)} 个（{expected_text}）"
    if not isinstance(inserted, list):
        raise SplitEvidenceError(f"{prefix}，insertSids 字段类型为 {type(inserted).__name__}，需要列表")
    if not inserted:
        # ERP 可在拆出结果单时返回空数组，后续用原单映射定位待审核列表中的结果单。
        return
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
        actual_text = "、".join(labels)
        raise SplitEvidenceError(f"{prefix}，insertSids 实际 {len(actual)} 项（{actual_text}）")


def read_split_result_ids(original_sid: str, package_count: int, payload: dict) -> tuple[str, ...]:
    if not isinstance(payload, dict) or type(payload.get("result")) is not int or payload["result"] != 1:
        raise SplitEvidenceError("ERP 未返回拆分成功标记")
    data = payload.get("data")
    split = data.get("splitResult") if isinstance(data, dict) else None
    mapping = split.get("sidSplitSidsMap") if isinstance(split, dict) else None
    if not isinstance(mapping, dict) or set(mapping) != {original_sid}:
        raise SplitEvidenceError("本次响应无法唯一关联当前原单")
    values = mapping[original_sid]
    if not isinstance(values, list):
        raise SplitEvidenceError("缺少结果系统订单号清单")
    ids = tuple(_identity(value, "结果系统订单号") for value in values)
    if len(set(ids)) != len(ids) or original_sid not in ids or len(ids) != package_count:
        raise SplitEvidenceError("结果系统单号重复、缺少保留号或包数与方案不符")
    if "insertSids" in split:
        _check_inserted_ids(split["insertSids"], [sid for sid in ids if sid != original_sid])
    return ids
