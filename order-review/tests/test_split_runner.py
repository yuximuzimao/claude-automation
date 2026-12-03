import json
from collections import Counter
from types import SimpleNamespace
from contextlib import contextmanager, nullcontext

import pytest

from order_review.split_audit import build_split_package_expectations, verify_split_result_contents
from order_review.split_response import SplitEvidenceError, SplitHttpResponse, read_split_result_ids, save_split_response

from order_review.audit_probe import AuditExecutionLogStore, AuditExecutionState
from order_review.models import OrderSnapshot, Product
from order_review.package_plan import (
    Package,
    PackageItem,
    PackagePlan,
    SourceSnapshot,
)
import order_review.split_runner as split_runner


def _source_and_plan():
    source = SourceSnapshot.from_order_snapshot(
        OrderSnapshot(
            is_expanded=True,
            system_order_id="SYSTEM-1",
            order_numbers=["T1", "T2"],
            products=[
                Product(
                    title="商品A",
                    standard_name="商品A",
                    short_name="A",
                    quantity=9,
                    merchant_code="A",
                    sku_id="SKU-A",
                    platform_order_number="T1",
                    detail_lines=("系统单号：", "SOURCE-A", "平台单号：", "T1"),
                    raw_attributes={"data-id": "ID-A"},
                ),
                Product(
                    title="商品B",
                    standard_name="商品B",
                    short_name="B",
                    quantity=2,
                    merchant_code="B",
                    sku_id="SKU-B",
                    platform_order_number="T2",
                    detail_lines=("系统单号：", "SOURCE-B", "平台单号：", "T2"),
                    raw_attributes={"data-id": "ID-B"},
                ),
                Product(
                    title="商品C",
                    standard_name="商品C",
                    short_name="C",
                    quantity=1,
                    merchant_code="C",
                    sku_id="SKU-C",
                    platform_order_number="T2",
                    detail_lines=("系统单号：", "SOURCE-B", "平台单号：", "T2"),
                    raw_attributes={
                        "data-id": "PARENT-ID-B",
                        "data-orderid": "ID-C",
                    },
                ),
            ],
            raw_payload={"split": True},
        )
    )
    products = source.products
    plan = PackagePlan(
        packages=(
            Package(
                "package-1",
                (PackageItem(products[0].source_product_id, "A", 3),),
            ),
            Package(
                "package-2",
                (PackageItem(products[0].source_product_id, "A", 6),),
            ),
            Package(
                "package-3",
                (
                    PackageItem(products[1].source_product_id, "B", 2),
                    PackageItem(products[2].source_product_id, "C", 1),
                ),
            ),
        )
    )
    return source, plan


def test_package_quantities_follow_source_row_order():
    source, plan = _source_and_plan()

    assert split_runner._package_quantities(source, plan) == [
        [3, 0, 0],
        [6, 0, 0],
        [0, 2, 1],
    ]
    assert split_runner._expected_dialog_rows(source)[2]["id"] == "ID-C"


def test_added_package_verification_uses_remaining_and_disabled_input_state():
    source, plan = _source_and_plan()
    expected_rows = split_runner._expected_dialog_rows(source)
    quantities = split_runner._package_quantities(source, plan)[0]
    remaining = [
        row["quantity"] - quantity
        for row, quantity in zip(expected_rows, quantities)
    ]

    script = split_runner.build_verify_added_package_js(
        "SYSTEM-1",
        77,
        expected_rows,
        remaining,
        [quantities],
    )

    assert "remaining[index] === 0 ? input.disabled" in script
    assert "String(input.value) === '0' && !input.disabled" in script


def test_next_package_accepts_rows_exhausted_by_previous_package():
    source, plan = _source_and_plan()
    expected_rows = split_runner._expected_dialog_rows(source)
    quantities = split_runner._package_quantities(source, plan)[2]
    remaining = [0, 2, 1]

    fill_script = split_runner.build_fill_split_package_js(
        "SYSTEM-1",
        77,
        expected_rows,
        quantities,
        remaining,
        [[6, 0, 0], [3, 0, 0]],
    )
    add_script = split_runner.build_prepare_add_split_package_js(
        "SYSTEM-1",
        77,
        expected_rows,
        quantities,
        remaining,
        [[6, 0, 0], [3, 0, 0]],
    )

    assert "Number(inputExpected[index] || 0) === 0 && input.disabled" in fill_script
    assert "quantities[index] === 0 && input.disabled" in add_script
    assert "remaining[index] === 0 ?" in fill_script
    assert "remaining[index] === 0 ?" in add_script
    assert "JSON.stringify(actual) !== JSON.stringify(quantities)" not in fill_script
    assert "JSON.stringify(actual) !== JSON.stringify(quantities)" not in add_script


def split_payload():
    def line(code, qty):
        return {"tid": "T1" if code == "A" else "T2", "sysOuterId": code,
                "skuId": "SKU-" + code, "num": qty}

    return {"result": 1, "data": {
        "splitResult": {"sidSplitSidsMap": {"SYSTEM-1": ["SYSTEM-1", "N2", "N3"]}, "insertSids": ["N2", "N3"]},
        "list": [{"sid": "N2", "orderList": [line("A", 6)]},
                 {"sid": "N3", "orderList": [line("A", 3)]},
                 {"sid": "SYSTEM-1", "orderList": [line("C", 1), line("B", 2)]}],
    }}


def result_page_packages():
    payload = split_payload()
    return {
        trade["sid"]: [
            {"sourceSid": "SOURCE-A" if line["tid"] == "T1" else "SOURCE-B",
             "tid": line["tid"], "code": line["sysOuterId"], "sku": line["skuId"], "num": str(line["num"])}
            for line in trade["orderList"]
        ]
        for trade in payload["data"]["list"]
    }


@pytest.mark.parametrize("scenario", ["success", "no_response", "http_error", "save_error", "no_receipt_details", "rewritten_source", "source_mismatch", "sku_missing", "wrong_package", "insert_conflict", "initial_selection", "selection", "scope", "lost_receipt", "still_pending"])
def test_split_then_audit_only_verified_orders(tmp_path, scenario, monkeypatch):
    source, plan = _source_and_plan()
    log_store = AuditExecutionLogStore(tmp_path / "audit-executions.jsonl")
    evaluations = []
    clicks = []
    moves = []
    sleeps = []
    audit_pause_starts = []

    stages = []
    payload = split_payload()
    receipt_dir = tmp_path / "split-responses"
    if scenario == "save_error":
        receipt_dir.touch()  # 不能创建预期的响应目录。
    if scenario == "no_receipt_details":
        del payload["data"]["list"]
    if scenario == "insert_conflict":
        payload["data"]["splitResult"]["insertSids"] = ["SYSTEM-1", "N2"]
    page = result_page_packages()
    if scenario == "rewritten_source":
        page["N2"][0]["sourceSid"] = "N2"
        page["N3"][0]["sourceSid"] = "N3"
    if scenario == "source_mismatch":
        page["N2"][0]["sourceSid"] = "SOURCE-B"
    if scenario == "sku_missing":
        del page["N2"][0]["sku"]
    if scenario == "wrong_package":
        page["N2"][0]["num"] = "5"
        page["N3"][0]["num"] = "4"

    http_status = 503 if scenario == "http_error" else 200
    validation_calls = []

    def read_ids_after_write(original_sid, package_count, body):
        validation_calls.append(True)
        path, = receipt_dir.glob("*.json")
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["splitResult"] == body["data"]["splitResult"]
        assert [r["sid"] for r in saved.get("rows", [])] == [r["sid"] for r in body["data"].get("list", [])]
        return read_split_result_ids(original_sid, package_count, body)

    monkeypatch.setattr(split_runner, "read_split_result_ids", read_ids_after_write)

    @contextmanager
    def observer(target_id, origin):
        assert target_id == "target-1" and origin == "https://erp.test"
        assert ("target-1", 50, 60) not in clicks
        def receive():
            assert clicks[-1] == ("target-1", 50, 60)
            if scenario == "no_response":
                raise SplitEvidenceError("等候本次拆分响应超时")
            return SplitHttpResponse(http_status, payload)
        yield receive

    def evaluator(_target_id, js):
        evaluations.append(js)
        if "ORDER_REVIEW_SPLIT_AUDIT:" in js:
            stage = js.split("ORDER_REVIEW_SPLIT_AUDIT:", 1)[1].split()[0]
            if stage == "menu":
                pause_start, = audit_pause_starts
                assert sleeps[pause_start:] == [0.2]
            stages.append(stage)
            if (scenario, stage) in {("selection", "menu"), ("scope", "confirm")}:
                return {"ok": False, "error": "范围不符"}
            if scenario == "lost_receipt" and stage == "confirm":
                raise RuntimeError("连接中断")
            if scenario == "still_pending" and stage == "result":
                return {"ok": False, "waiting": True, "error": "结果单仍在待审核"}
            if stage == "dialog":
                return {"ok": True, "x": 160, "y": 220}
            if stage == "confirm":
                assert moves[-1] == ("target-1", 160, 220)
            return {"ok": True, "x": 70, "y": 80, "unaffectedId": "OTHER"}
        if "ORDER_REVIEW_SPLIT_RESULT_DETAILS" in js:
            assert clicks[-1] == ("target-1", 50, 60)
            assert not stages
            if scenario == "initial_selection":
                return {"waiting": True, "error": "待审核列表尚未只勾选本次全部结果单"}
            sid = json.loads(js.split("const resultId = ", 1)[1].split(";", 1)[0])
            return {"ok": True, "resultId": sid, "products": page[sid]}
        assert ("target-1", 50.0, 60.0) not in clicks
        if "ORDER_REVIEW_ACTION:SELECT_TARGET" in js:
            return {
                "ok": True,
                "selectedRowCount": 1,
                "selectedSystemOrderIds": ["SYSTEM-1"],
                # 多包拆分只认真实复选框，不使用可能延迟的底部历史计数。
                "footerSelectedCounts": [99],
            }
        if "ORDER_REVIEW_ACTION:PREPARE_SPLIT_TRIGGER" in js:
            return {"ok": True, "x": 10, "y": 20}
        if "ORDER_REVIEW_ACTION:PREPARE_MIXED_SPLIT_ITEM" in js:
            return {"ok": True, "x": 20, "y": 30}
        if "DIALOG_NOT_READY" in js:
            return {"ok": True, "componentUid": 77}
        if "PACKAGE_QUANTITY_INVALID" in js:
            return {"ok": True}
        if "INPUT_DOM_MISMATCH" in js:
            return {"ok": True, "x": 30, "y": 40}
        if (
            "PACKAGE_CARD_COUNT_CHANGED" in js
            and "MAIN_CONFIRM_NOT_READY" not in js
        ):
            return {"ok": True}
        if "MAIN_CONFIRM_NOT_READY" in js:
            return {"ok": True, "x": 40, "y": 50}
        if "CONFIRM_TEXT_CHANGED" in js:
            return {"ok": True, "x": 50, "y": 60, "origin": "https://erp.test",
                    "pageUrl": "https://erp.test/#/trade/toaudit/test", "timeOrigin": 5}
        raise AssertionError("出现未预期的页面脚本")

    def report_progress(state, detail):
        if state == AuditExecutionState.RESULT_VERIFYING and "逐包核对一致" in detail:
            audit_pause_starts.append(len(sleeps))

    preflight = SimpleNamespace(preflight_ready=True, blockers=())

    report = split_runner.run_mixed_order_split(
        target_system_order_id="SYSTEM-1",
        expected_source=source,
        plan=plan,
        target_id="target-1",
        evaluator=evaluator,
        mouse_clicker=lambda target, x, y: clicks.append((target, x, y)),
        mouse_mover=lambda target, x, y: moves.append((target, x, y)),
        preflight_runner=lambda **_kwargs: preflight,
        log_store=log_store,
        sleeper=sleeps.append,
        progress_callback=report_progress,
        monotonic=lambda: sum(sleeps),
        response_observer=observer,
        target_finder=lambda: "target-1",
    )

    assert report.split_confirmation_clicked and report.split_confirmation_attempted
    assert bool(validation_calls) == (scenario not in ("no_response", "save_error", "http_error"))
    saved_path = receipt_dir / f"{report.execution_id}.json"
    if scenario not in ("no_response", "save_error"):
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        assert saved["executionId"] == report.execution_id and saved["targetSystemOrderId"] == source.system_order_id
        assert saved["httpStatus"] == http_status and saved["receivedAt"]
        assert any(saved_path.name in step.detail for step in report.steps)
    else:
        assert not saved_path.is_file()
    verified = scenario not in ("no_response", "http_error", "save_error", "source_mismatch", "sku_missing", "wrong_package", "insert_conflict", "initial_selection")
    assert report.split_completed == verified
    assert len(audit_pause_starts) == int(verified)
    if not verified:
        assert stages == []
        reason = {"http_error": "HTTP 状态为 503", "save_error": "响应记录写入失败",
                  "source_mismatch": "SOURCE-B", "no_response": "超时", "sku_missing": "实际商品明细",
                  "initial_selection": "尚未只勾选", "wrong_package": "分包与方案不符",
                  "insert_conflict": "实际 2 项（SYSTEM-1、N2）"}[scenario]
        assert reason in report.render_text()
    else:
        assert report.result_system_order_ids == ("SYSTEM-1", "N2", "N3")
    successful = scenario in ("success", "no_receipt_details", "rewritten_source")
    if successful:
        assert stages == ["menu", "item", "dialog", "confirm", "result", "result"]
        assert report.successful
    elif scenario == "selection":
        assert stages == ["menu"]
    elif scenario in ("scope", "lost_receipt"):
        assert stages == ["menu", "item", "dialog", "confirm"]
    elif scenario == "still_pending":
        assert stages.count("confirm") == 1
    assert report.audit_submission_attempted == (successful or scenario in ("still_pending", "lost_receipt"))
    assert report.state == (AuditExecutionState.SUCCESS if successful else
                            AuditExecutionState.STOPPED if scenario in ("selection", "scope") else AuditExecutionState.UNKNOWN)
    expected_moves = [("target-1", 10.0, 20.0)]
    if verified and scenario != "selection":
        expected_moves.extend([("target-1", 70, 80), ("target-1", 160, 220)])
    assert moves == expected_moves
    assert clicks[:4] == [
        ("target-1", 20.0, 30.0),
        ("target-1", 30.0, 40.0),
        ("target-1", 40.0, 50.0),
        ("target-1", 50.0, 60.0),
    ]
    assert sum("PACKAGE_QUANTITY_INVALID" in js for js in evaluations) == 2
    assert sum("INPUT_DOM_MISMATCH" in js for js in evaluations) == 1
    assert sum("FINAL_PACKAGE_MISMATCH" in js for js in evaluations) == 1
    fill_scripts = [
        js for js in evaluations if "PACKAGE_QUANTITY_INVALID" in js
    ]
    assert all("buttons[0].click()" not in js for js in fill_scripts)
    assert sleeps.count(split_runner.SPLIT_ACTION_PAUSE_SECONDS) == 8
    assert clicks.count(("target-1", 50, 60)) == 1
    receipt = json.loads(log_store.path.read_text(encoding="utf-8"))
    assert receipt == report.to_log_dict()
    assert receipt["splitConfirmationClicked"] is True
    assert receipt["splitCompleted"] == verified


def test_split_runner_marks_secondary_confirmation_click_error_unknown(tmp_path):
    source, plan = _source_and_plan()
    log_store = AuditExecutionLogStore(tmp_path / "audit-executions.jsonl")

    def evaluator(_target_id, js):
        if "ORDER_REVIEW_ACTION:SELECT_TARGET" in js:
            return {
                "ok": True,
                "selectedRowCount": 1,
                "selectedSystemOrderIds": ["SYSTEM-1"],
            }
        if "ORDER_REVIEW_ACTION:PREPARE_SPLIT_TRIGGER" in js:
            return {"ok": True, "x": 10, "y": 20}
        if "ORDER_REVIEW_ACTION:PREPARE_MIXED_SPLIT_ITEM" in js:
            return {"ok": True, "x": 20, "y": 30}
        if "DIALOG_NOT_READY" in js:
            return {"ok": True, "componentUid": 77}
        if "PACKAGE_QUANTITY_INVALID" in js:
            return {"ok": True}
        if "INPUT_DOM_MISMATCH" in js:
            return {"ok": True, "x": 30, "y": 40}
        if "PACKAGE_CARD_COUNT_CHANGED" in js and "MAIN_CONFIRM_NOT_READY" not in js:
            return {"ok": True}
        if "MAIN_CONFIRM_NOT_READY" in js:
            return {"ok": True, "x": 40, "y": 50}
        if "CONFIRM_TEXT_CHANGED" in js:
            return {"ok": True, "x": 50, "y": 60, "origin": "https://erp.test",
                    "pageUrl": "https://erp.test/#/trade/toaudit/test", "timeOrigin": 5}
        raise AssertionError("出现未预期的页面脚本")

    clicks = []

    def failing_clicker(target_id, x, y):
        clicks.append((target_id, x, y))
        if (x, y) == (50.0, 60.0):
            raise RuntimeError("click failed")

    report = split_runner.run_mixed_order_split(
        target_system_order_id="SYSTEM-1",
        expected_source=source,
        plan=plan,
        target_id="target-1",
        evaluator=evaluator,
        mouse_clicker=failing_clicker,
        response_observer=lambda *_: nullcontext(None),
        mouse_mover=lambda *_args: None,
        preflight_runner=lambda **_kwargs: SimpleNamespace(
            preflight_ready=True,
            blockers=(),
        ),
        log_store=log_store,
        sleeper=lambda _seconds: None,
    )

    assert report.state == AuditExecutionState.UNKNOWN
    assert report.split_confirmation_clicked is False
    assert report.split_confirmation_attempted
    assert clicks[-1] == ("target-1", 50.0, 60.0)
    assert clicks.count(("target-1", 50.0, 60.0)) == 1
    assert "二次确认点击过程返回异常" in report.render_text()
    assert json.loads(log_store.path.read_text(encoding="utf-8")) == report.to_log_dict()


@pytest.mark.parametrize("field", ["sourceSid", "tid", "code", "sku", "num"])
def test_cannot_audit_with_missing_page_product_fields(field):
    source, plan = _source_and_plan()
    page = result_page_packages()
    del page["N2"][0][field]
    with pytest.raises(SplitEvidenceError, match="缺少有效的实际商品明细"):
        verify_split_result_contents(
            *build_split_package_expectations(source, plan), page,
            original_sid=source.system_order_id, result_ids=tuple(page),
        )


@pytest.mark.parametrize("failure", ["other_source", "duplicate_id", "missing_retained", "unsuccessful"])
def test_cannot_audit_ambiguous_result_id_mapping(failure):
    source, plan = _source_and_plan()
    payload = split_payload()
    mapping = payload["data"]["splitResult"]["sidSplitSidsMap"]
    if failure == "other_source":
        mapping["OTHER"] = mapping.pop(source.system_order_id)
    elif failure == "duplicate_id":
        mapping[source.system_order_id][1] = "N3"
    elif failure == "missing_retained":
        mapping[source.system_order_id][0] = "OTHER"
    else:
        payload["result"] = 0
    with pytest.raises(SplitEvidenceError):
        read_split_result_ids(source.system_order_id, len(plan.packages), payload)


def test_identical_packages_are_matched_individually_and_order_is_irrelevant():
    from dataclasses import replace

    source, _ = _source_and_plan()
    a = replace(source.products[0], quantity=20)
    source = replace(source, products=(a,), platform_order_numbers=("T1",))
    plan = PackagePlan(tuple(Package(str(i), (PackageItem(a.source_product_id, "A", 4),)) for i in range(5)))
    ids = (source.system_order_id, "N1", "N2", "N3", "N4")
    line = {"sourceSid": "SOURCE-A", "tid": "T1", "code": "A", "sku": "SKU-A", "num": "4"}
    page = {sid: [line] for sid in reversed(ids)}
    original, expected = build_split_package_expectations(source, plan)
    verify_split_result_contents(original, expected, page, original_sid=source.system_order_id, result_ids=ids)
    page.pop("N3")
    with pytest.raises(SplitEvidenceError, match="未覆盖全部"):
        verify_split_result_contents(original, expected, page, original_sid=source.system_order_id, result_ids=ids)


@pytest.mark.parametrize(("failure", "message"), [
    (None, ""),
    ("unlisted_result", "不在本次剩余待核验清单中"),
    ("another_result_source", "分包与方案不符"),
    ("ambiguous_original_source", "无法唯一追溯到原单来源"),
    ("wrong_package", "分包与方案不符"),
])
def test_rewritten_source_requires_current_result_id_and_one_original_source(failure, message):
    original_sid = "SYSTEM-1"
    result_ids = ("N1", "N2", "N3", original_sid)
    original_key = (original_sid, "T1", "A", "SKU-A")
    original = Counter({original_key: 54})
    expected = [Counter({original_key: quantity}) for quantity in (36, 6, 6, 6)]
    page = {
        sid: [{"sourceSid": sid, "tid": "T1", "code": "A", "sku": "SKU-A", "num": quantity}]
        for sid, quantity in zip(("N1", "N2", "N3", original_sid), ("6", "6", "36", "6"))
    }
    if failure == "unlisted_result":
        page["OTHER"] = page.pop("N1")
        page["OTHER"][0]["sourceSid"] = "OTHER"
    elif failure == "another_result_source":
        page["N1"][0]["sourceSid"] = "N2"
    elif failure == "ambiguous_original_source":
        other_key = ("SOURCE-B", "T1", "A", "SKU-A")
        original[original_key] -= 6
        original[other_key] = 6
        expected[1] = Counter({other_key: 6})
    elif failure == "wrong_package":
        page["N1"][0]["num"] = "5"
        page["N2"][0]["num"] = "7"

    context = pytest.raises(SplitEvidenceError, match=message) if failure else nullcontext()
    with context:
        verify_split_result_contents(original, expected, page, original_sid=original_sid, result_ids=result_ids)


@pytest.mark.parametrize(("inserted", "explanation"), [
    (["N2"], "实际 1 项（N2）"),
    (["N2", "N2"], "实际 2 项（N2 ×2）"),
    (None, "字段类型为 NoneType"),
    ({"unexpected": "private"}, "字段类型为 dict"),
    ([{"unexpected": "private"}], "第 1 项不是有效单号（dict）"),
])
def test_insert_sid_discrepancy_reports_only_identifier_evidence(inserted, explanation):
    source, plan = _source_and_plan()
    payload = split_payload()
    payload["data"]["splitResult"]["insertSids"] = inserted
    with pytest.raises(SplitEvidenceError) as exc:
        read_split_result_ids(source.system_order_id, len(plan.packages), payload)
    message = str(exc.value)
    assert "按原单映射应新增 2 个（N2、N3）" in message
    assert explanation in message
    assert "private" not in message

def test_empty_insert_sids_uses_mapping_and_only_page_evidence_can_verify_packages():
    source, plan = _source_and_plan()
    payload = split_payload()
    payload["data"]["splitResult"]["insertSids"] = []
    payload["data"]["list"] = "malformed receipt detail"
    ids = read_split_result_ids(source.system_order_id, len(plan.packages), payload)
    assert ids == ("SYSTEM-1", "N2", "N3")

    page = result_page_packages()
    original, expected = build_split_package_expectations(source, plan)
    verify_split_result_contents(original, expected, page, original_sid=source.system_order_id, result_ids=ids)
    page["N2"][0]["num"] = "5"
    page["N3"][0]["num"] = "4"
    with pytest.raises(SplitEvidenceError, match="分包与方案不符"):
        verify_split_result_contents(original, expected, page, original_sid=source.system_order_id, result_ids=ids)

@pytest.mark.parametrize("variant", ["missing", "null", "empty", "mixed_types", "object"])
def test_split_evidence_keeps_received_fields_and_duplicate_rows(tmp_path, variant):
    values = {"null": None, "empty": [], "mixed_types": [123, "00123", 123], "object": {"ids": ["N2"]}}
    split = {"sidSplitSidsMap": {"orig": ["orig", 123, "123", "00123"]}}
    if variant in values:
        split["insertSids"] = values[variant]
    detail = [{"tid": "0009", "skuId": 123, "sysOuterId": "001", "num": "3", "detail": {"unit": "盒"}}]
    trades = [{"sid": 123, "orders": detail, "buyerAddress": "omit"},
              {"sid": "123", "orderList": None, "orders": []},
              {"sid": "00123", "orderList": detail, "orders": {"unexpected": []}}, {"sid": "orig"}]
    payload = {"result": 1, "data": {"splitResult": split, "list": trades, "unrelated": "omit"}}
    path = tmp_path / "split-responses" / "split-test.json"
    save_split_response(path, SplitHttpResponse(200, payload), execution_id="split-test", original_sid="orig", received_at="now")
    saved = json.loads(path.read_text())
    assert saved["splitResult"] == split
    assert saved["duplicateSidIndexes"] == {"123": [0, 1]}
    assert saved["rows"] == [{"listIndex": 0, "sid": 123, "orders": detail},
                             {"listIndex": 1, "sid": "123", "orderList": None, "orders": []},
                             {"listIndex": 2, "sid": "00123", "orderList": detail, "orders": {"unexpected": []}},
                             {"listIndex": 3, "sid": "orig"}]
    assert "omit" not in path.read_text()
