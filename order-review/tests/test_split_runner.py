import json
from types import SimpleNamespace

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
                    platform_order_number="T1",
                    raw_attributes={"data-id": "ID-A"},
                ),
                Product(
                    title="商品B",
                    standard_name="商品B",
                    short_name="B",
                    quantity=2,
                    merchant_code="B",
                    platform_order_number="T2",
                    raw_attributes={"data-id": "ID-B"},
                ),
                Product(
                    title="商品C",
                    standard_name="商品C",
                    short_name="C",
                    quantity=1,
                    merchant_code="C",
                    platform_order_number="T2",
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


def test_split_runner_stops_immediately_after_split_confirmation(tmp_path):
    source, plan = _source_and_plan()
    log_store = AuditExecutionLogStore(tmp_path / "audit-executions.jsonl")
    evaluations = []
    clicks = []
    moves = []
    sleeps = []

    def evaluator(_target_id, js):
        evaluations.append(js)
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
            return {"ok": True, "x": 50, "y": 60}
        raise AssertionError("出现未预期的页面脚本")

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
        sleeper=lambda seconds: sleeps.append(seconds),
    )

    assert report.state == AuditExecutionState.STOPPED
    assert report.split_confirmation_clicked is True
    assert report.split_completed is False
    assert moves == [("target-1", 10.0, 20.0)]
    assert clicks == [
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
    assert "CONFIRM_TEXT_CHANGED" in evaluations[-1]
    assert report.render_text().startswith("已点击拆分确认")
    receipt = json.loads(log_store.path.read_text(encoding="utf-8"))
    assert receipt == report.to_log_dict()
    assert receipt["splitConfirmationClicked"] is True
    assert receipt["splitCompleted"] is False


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
            return {"ok": True, "x": 50, "y": 60}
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
    assert clicks[-1] == ("target-1", 50.0, 60.0)
    assert clicks.count(("target-1", 50.0, 60.0)) == 1
    assert "二次确认点击过程返回异常" in report.render_text()
    assert json.loads(log_store.path.read_text(encoding="utf-8")) == report.to_log_dict()
