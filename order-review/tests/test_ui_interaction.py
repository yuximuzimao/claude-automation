import tkinter as tk
import threading
import time
from types import SimpleNamespace

import pytest

from order_review.audit_probe import AuditExecutionState
from order_review.audit_runner import SingleOrderAuditReport
from order_review.split_runner import SplitOrderReport
from order_review.case_repository import JsonCaseRepository
from order_review.erp_reader import SequenceOneIdentityProbe
from order_review.models import OrderSnapshot, Product
from order_review.package_plan import PackageDraft
from order_review.recommendations import (
    MATCH_EXACT_STRUCTURE, RecommendationCandidate, RecommendationItem, RecommendationPackage, RecommendationResult,
)
import order_review.ui as ui


def _walk(widget):
    return [
        item
        for child in widget.winfo_children()
        for item in [child, *_walk(child)]
    ]


def _buttons(window, text: str):
    return [
        item
        for item in _walk(window.content_frame)
        if isinstance(item, tk.Button) and item.cget("text") == text
    ]


def _quantity_entries(window):
    return [
        item
        for item in _walk(window.content_frame)
        if isinstance(item, tk.Entry) and item.cget("width") == 4
    ]


def _micro_controls(window, text: str):
    return [
        item.master
        for item in _walk(window.content_frame)
        if isinstance(item, tk.Label)
        and item.cget("text") == text
        and isinstance(item.master, tk.Frame)
        and int(item.master.cget("height")) == 24
    ]


def _enter_quantity(root, window, value: int):
    entry = _quantity_entries(window)[0]
    entry.delete(0, "end")
    entry.insert(0, str(value))
    draft = window.package_workflow.draft
    source = window.package_workflow.source_snapshot
    package = next(
        item for item in draft.packages if item.package_id == window._active_package_id
    )
    product = next(
        item
        for item in source.products
        if any(
            package_item.source_product_id == item.source_product_id
            for package_item in package.items
        )
        or draft.remaining_quantity(item) > 0
    )
    current = next(
        (
            item.quantity
            for item in package.items
            if item.source_product_id == product.source_product_id
        ),
        0,
    )
    maximum = current + draft.remaining_quantity(product)
    variable = tk.StringVar(master=root, value=str(value))
    window._commit_package_quantity(
        package.package_id,
        product.source_product_id,
        variable,
        maximum,
        current,
    )
    root.update_idletasks()


@pytest.fixture
def rendered_window(tmp_path, monkeypatch):
    root = None
    window = None
    original_tk_scaling = None
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    try:
        original_tk_scaling = float(root.tk.call("tk", "scaling"))
        root.withdraw()
        clipboard = []
        monkeypatch.setattr(root, "clipboard_clear", clipboard.clear)
        monkeypatch.setattr(root, "clipboard_append", clipboard.append)
        monkeypatch.setattr(root, "clipboard_get", lambda: "".join(clipboard))
        monkeypatch.setattr(ui, "get_chrome_window_bounds", lambda: None)
        monkeypatch.setattr(ui, "get_chrome_window_state", lambda: None)
        monkeypatch.setattr(ui, "WINDOW_FOLLOW_INTERVAL_MS", 60_000)
        snapshot = OrderSnapshot(
            is_expanded=True,
            system_order_id="SYSTEM-ORDER-1",
            products=[
                Product(
                    title="商品A（简称A）",
                    standard_name="商品A",
                    short_name="简称A",
                    quantity=120,
                    merchant_code="CODE-A",
                    platform_order_number="ORDER-COPY",
                )
            ],
            raw_payload={"ui": True},
        )
        window = ui.OrderReviewWindow(
            root,
            reader=lambda: snapshot,
            repository=JsonCaseRepository(tmp_path / "cases.json"),
        )
        root.after_cancel(window._follow_browser_job)
        window._follow_browser_job = None
        root.after_cancel(window._order_watch_job)
        window._order_watch_job = None
        root.after_cancel(window._companion_visibility_job)
        window._companion_visibility_job = None
        window.refresh()
        # Render geometry without running unrelated timer callbacks in the test fixture.
        root.update_idletasks()
        yield root, window
    finally:
        if window is not None:
            window._audit_running = False
            for job_name in (
                "_initial_refresh_job",
                "_audit_poll_job",
                "_follow_browser_job",
                "_companion_visibility_job",
                "_order_watch_job",
            ):
                job_id = getattr(window, job_name, None)
                if job_id is not None:
                    try:
                        root.after_cancel(job_id)
                    except tk.TclError:
                        pass
                    setattr(window, job_name, None)
            window.package_workflow.close()
        if root is not None:
            try:
                root.unbind_all("<MouseWheel>")
                if original_tk_scaling is not None:
                    root.tk.call("tk", "scaling", original_tk_scaling)
                root.destroy()
            except tk.TclError:
                pass


def test_split_quantity_keeps_edit_until_enter_or_step(rendered_window):
    root, window = rendered_window
    _buttons(window, "拆分包裹")[0].invoke()
    root.update_idletasks()
    entry = _quantity_entries(window)[0]
    assert entry.cget("state") == "normal"
    if root.tk.call("tk", "windowingsystem") == "aqua":
        _, attributes = root.tk.call("tk::unsupported::MacWindowStyle", "style", root)
        assert "noActivates" not in attributes
    assert "Entry" in entry.bindtags()
    assert not entry.bind("<KeyRelease>")  # No timer can destroy the field while typing.

    def type_value(value):
        entry.delete(0, "end")
        entry.insert(0, value)

    def enter():
        # Execute Tk's actual registered Return binding. A withdrawn test root
        # intentionally cannot receive physical keyboard input on the desktop.
        script = entry.bind("<Return>").replace("%#", "0").replace("%W", str(entry))
        assert entry.tk.call("catch", script) == 3  # Tk binding consumed Return.
        root.update_idletasks()

    type_value("1")
    time.sleep(0.48)
    root.update()
    assert entry.winfo_exists() and entry.get() == "1"
    assert window.package_workflow.remaining_quantity == 120
    entry.insert("end", "2")
    _buttons(window, "保存方案")[0].invoke()
    assert "请按回车" in window.status.get()
    assert entry.get() == "12"
    assert window.package_workflow.confirmed_plan is None
    enter()
    assert window.package_workflow.remaining_quantity == 108

    entry = _quantity_entries(window)[0]
    type_value("20")
    _micro_controls(window, "+")[0].event_generate("<Button-1>", when="now")
    root.update_idletasks()
    assert window.package_workflow.remaining_quantity == 99

    entry = _quantity_entries(window)[0]
    _micro_controls(window, "−")[0].event_generate("<Button-1>", when="now")
    root.update_idletasks()
    assert window.package_workflow.remaining_quantity == 100

    entry = _quantity_entries(window)[0]
    type_value("")
    enter()
    assert entry.get() == "20"
    assert window.package_workflow.remaining_quantity == 100

    type_value("121")
    enter()
    assert window.package_workflow.remaining_quantity == 100
    assert "最多可设置为 120 件" in window._package_feedback

    entry = _quantity_entries(window)[0]
    type_value("120")
    enter()
    assert window.package_workflow.remaining_quantity == 0


def _check_return_from_recommendations(window, monkeypatch):
    workflow = window.package_workflow
    product = workflow.source_snapshot.products[0]
    def candidate(name, quantities):
        packages = tuple(RecommendationPackage((RecommendationItem(
            product.package_match_key, product.display_name, quantity,
        ),)) for quantity in quantities)
        return RecommendationCandidate(name, name, MATCH_EXACT_STRUCTURE, packages, (name,), 1)

    candidates = (candidate("first", (50, 70)), candidate("second", (60, 60)))
    recommendations = RecommendationResult(candidates, conflict=True)
    with monkeypatch.context() as patch:
        patch.setattr("order_review.package_workflow.find_recommendations", lambda *_: recommendations)
        window.refresh()
        source = workflow.source_snapshot
        pending = dict(workflow._pending_recommendations)
        assert len(pending) == 2
        patch.setattr(window, "reader", lambda: pytest.fail("取消操作不能重读 ERP"))
        patch.setattr(ui.messagebox, "askyesno", lambda *_a, **_kw: pytest.fail("仅查看不应弹确认框"))
        for index in (1, 0):
            buttons = _buttons(window, "采用此方案")
            assert len(buttons) == 2
            buttons[index].invoke()
            assert workflow.selected_recommendation is candidates[index]
            _buttons(window, "取消操作")[0].invoke()
            assert workflow.draft is None and workflow.selected_recommendation is None
            assert workflow.source_snapshot is source
            assert workflow.recommendations is recommendations
            assert workflow._pending_recommendations == pending
        assert len(_buttons(window, "采用此方案")) == 2
        assert not workflow.repository.list_cases()

    window.refresh()
    source = workflow.source_snapshot
    preview = ui.ParcelPreview("首选", "普通快递", PackageDraft.single_package(source))
    window._parcel_preview = preview
    window._rerender_current_snapshot()
    _buttons(window, "采用并编辑")[0].invoke()
    variable, quantity = window._quantity_inputs[0]
    variable.set(str(quantity - 1))
    with monkeypatch.context() as patch:
        answers = iter((False, True))
        patch.setattr(ui.messagebox, "askyesno", lambda *_a, **_kw: next(answers))
        _buttons(window, "取消操作")[0].invoke()
        assert window._quantity_inputs[0][0] is variable
        _buttons(window, "取消操作")[0].invoke()
    assert workflow.draft is None and window._parcel_preview is preview
    assert _buttons(window, "采用并编辑")
    window.refresh()


def test_package_buttons_refresh_visible_state_and_enforce_package_rules(
    rendered_window,
    monkeypatch,
):
    root, window = rendered_window
    _check_return_from_recommendations(window, monkeypatch)
    assert isinstance(window.close_button, tk.Button)
    assert window.close_button.cget("text") == "关闭浮窗"
    window._audit_running = True
    window.close_button.invoke()
    assert root.winfo_exists()
    assert "完成前不能关闭" in window._audit_feedback
    window._audit_running = False
    window._audit_feedback = ""
    assert not _buttons(window, "复制组合公式")
    assert window._auto_refresh_enabled is False
    assert window.auto_refresh_button.cget("text") == "自动刷新"
    window.auto_refresh_button.invoke()
    assert window._auto_refresh_enabled is True
    assert window.auto_refresh_button.cget("text") == "停止自动刷新"
    window.auto_refresh_button.invoke()
    assert window._auto_refresh_enabled is False

    notice_widgets = [
        item
        for item in _walk(window.content_frame)
        if isinstance(item, tk.Text)
        and "不会估算包裹数" in item.get("1.0", "end-1c")
    ]
    assert notice_widgets
    assert notice_widgets[0].cget("wrap") == "char"
    assert int(notice_widgets[0].cget("height")) >= 2
    assert any(
        isinstance(item, tk.Label) and item.cget("text") == "建议复核物流"
        for item in _walk(window.content_frame)
    )
    assert all(
        button.cget("fg") != "#ffffff"
        for label in ("单包方案", "拆分包裹")
        for button in _buttons(window, label)
    )

    _buttons(window, "单包方案")[0].invoke()
    root.update_idletasks()
    assert not _buttons(window, "复制组合公式")
    assert _buttons(window, "新增包裹")[0].cget("state") == "disabled"
    save_button = _buttons(window, "保存方案")[0]
    assert save_button.cget("fg") != "#ffffff"
    assert [
        child.cget("text")
        for child in save_button.master.winfo_children()
        if isinstance(child, tk.Button)
    ] == ["新增包裹", "恢复初始", "保存方案"]
    assert not _buttons(window, "确定")
    assert all(
        button.cget("fg") != "#ffffff" and int(button.cget("pady")) <= 4
        for button in _walk(window.root)
        if isinstance(button, tk.Button)
    )

    quantity_entry = _quantity_entries(window)[0]
    assert quantity_entry.bind("<Return>")
    assert not quantity_entry.bind("<FocusOut>")
    assert not quantity_entry.bind("<KeyRelease>")
    _enter_quantity(root, window, 25)
    assert window.package_workflow.remaining_quantity == 95

    _enter_quantity(root, window, 120)
    assert window.package_workflow.remaining_quantity == 0

    _enter_quantity(root, window, 37)
    assert window.package_workflow.remaining_quantity == 83
    assert len(_micro_controls(window, "MIN")) == 1
    _micro_controls(window, "MIN")[0].event_generate("<Button-1>", when="now")
    root.update_idletasks()
    assert window.package_workflow.remaining_quantity == 120
    _enter_quantity(root, window, 37)
    assert window.package_workflow.remaining_quantity == 83
    assert _buttons(window, "新增包裹")[0].cget("state") == "normal"
    assert all(control.winfo_width() <= 24 for control in _micro_controls(window, "+"))
    assert all(control.winfo_width() <= 24 for control in _micro_controls(window, "−"))

    _micro_controls(window, "+")[0].event_generate("<Button-1>", when="now")
    root.update_idletasks()
    assert window.package_workflow.remaining_quantity == 82
    _micro_controls(window, "−")[0].event_generate("<Button-1>", when="now")
    root.update_idletasks()
    assert window.package_workflow.remaining_quantity == 83

    _buttons(window, "新增包裹")[0].invoke()
    root.update_idletasks()
    assert len(window.package_workflow.draft.packages) == 2
    assert len(_quantity_entries(window)) == 1
    assert len(_buttons(window, "编辑")) == 1
    _buttons(window, "删除空包裹")[0].invoke()
    root.update_idletasks()
    assert len(window.package_workflow.draft.packages) == 1
    assert not _buttons(window, "删除空包裹")

    _buttons(window, "新增包裹")[0].invoke()
    root.update_idletasks()
    assert len(_quantity_entries(window)) == 1
    assert len(_micro_controls(window, "MAX")) == 1
    assert not _buttons(window, "剩余全部归入本包")
    assert not _buttons(window, "取消")
    assert window.package_workflow.remaining_quantity == 83

    _buttons(window, "保存方案")[0].invoke()
    root.update_idletasks()
    assert window.package_workflow.confirmed_case is not None, window._package_feedback
    assert [
        package.total_quantity
        for package in window.package_workflow.confirmed_plan.packages
    ] == [37, 83]
    assert "保存时已将剩余 83 件归入最后一个空包裹" in window._package_feedback
    assert not _buttons(window, "审核前检查")
    assert not _buttons(window, "审核当前订单")
    assert any(
        isinstance(item, tk.Label) and item.cget("text") == "订单拆分"
        for item in _walk(window.content_frame)
    )
    assert any(
        isinstance(item, tk.Text)
        and "目标包裹：2 个" in item.get("1.0", "end-1c")
        and "数量核对：120 / 120 件" in item.get("1.0", "end-1c")
        for item in _walk(window.content_frame)
    )
    assert len(_buttons(window, "拆分并审核当前订单")) == 1
    copy_buttons = _buttons(window, "复制组合公式")
    assert len(copy_buttons) == 2
    for button, quantity in zip(copy_buttons, (37, 83)):
        button.invoke()
        root.update_idletasks()
        assert root.clipboard_get() == f"CODE-A*{quantity}"
    assert not any(
        isinstance(item, tk.Text) and "CODE-A*" in item.get("1.0", "end-1c")
        or isinstance(item, tk.Label) and "CODE-A*" in item.cget("text")
        for item in _walk(window.content_frame)
    )
    text_widgets = [
        item
        for item in _walk(window.content_frame)
        if isinstance(item, tk.Text) and "简称A" in item.get("1.0", "end-1c")
    ]

    assert text_widgets
    widget = text_widgets[0]
    widget.tag_add("sel", "1.0", "end-1c")
    window._copy_text_selection(type("CopyEvent", (), {"widget": widget})())
    root.update_idletasks()

    assert "简称A" in root.clipboard_get()
    widget.tag_remove("sel", "1.0", "end")
    window._copy_text_selection(type("CopyEvent", (), {"widget": widget})())
    root.update_idletasks()
    assert "简称A" in root.clipboard_get()
    assert len(_buttons(window, "复制单号")) == 1
    _buttons(window, "复制单号")[0].invoke()
    root.update_idletasks()
    assert root.clipboard_get() == "ORDER-COPY"

    split_calls = []

    def fake_split_executor(**kwargs):
        split_calls.append(kwargs)
        kwargs["progress_callback"](
            AuditExecutionState.AUDIT_DIALOG_VERIFYING,
            "正在添加包裹 1/2",
        )
        return SplitOrderReport(
            execution_id="split-ui-1",
            started_at="2026-07-29T00:00:00Z",
            finished_at="2026-07-29T00:00:01Z",
            target_system_order_id=kwargs["target_system_order_id"],
            source_snapshot_id=kwargs["expected_source"].snapshot_id,
            confirmation_reference_id=kwargs["confirmation_reference_id"],
            state=AuditExecutionState.STOPPED,
            steps=(),
            split_confirmation_attempted=True,
        )

    window.split_executor = fake_split_executor
    window._set_auto_refresh_enabled(True)
    split_button = _buttons(window, "拆分并审核当前订单")[0]
    assert split_button.cget("state") == "normal"
    split_button.invoke()
    for _ in range(20):
        window._drain_audit_events()
        if not window._audit_running:
            break
        time.sleep(0.01)

    assert len(split_calls) == 1
    assert split_calls[0]["target_system_order_id"] == "SYSTEM-ORDER-1"
    assert len(split_calls[0]["plan"].packages) == 2
    assert "SYSTEM-ORDER-1" in window._split_submitted_order_ids
    assert window._auto_refresh_enabled is False
    assert window.auto_refresh_button.cget("text") == "自动刷新"
    assert "请在 ERP 核对，勿重复拆分" in window._audit_feedback
    assert (
        _buttons(window, "拆分并审核当前订单")[0].cget("state")
        == "disabled"
    )
    assert not _buttons(window, "审核当前订单")

    window.refresh()
    root.update_idletasks()
    assert _buttons(window, "修改方案")
    assert not _buttons(window, "单包方案")
    original_plan = window.package_workflow.historical_plan
    assert original_plan is not None
    case_path = window.package_workflow.repository.path
    saved_bytes = case_path.read_bytes()
    _buttons(window, "修改方案")[0].invoke()
    root.update_idletasks()
    assert window.package_workflow.draft is not None
    assert _buttons(window, "保存方案")
    monkeypatch.setattr(
        ui.messagebox, "askyesno", lambda *args, **kwargs: pytest.fail("未修改的草稿无需确认")
    )
    _buttons(window, "取消修改")[0].invoke()
    assert window.package_workflow.draft is None
    assert window.package_workflow.historical_plan == original_plan
    assert _buttons(window, "修改方案") and not _buttons(window, "保存方案")
    assert case_path.read_bytes() == saved_bytes

    _buttons(window, "修改方案")[0].invoke()
    variable, quantity = window._quantity_inputs[0]
    variable.set(str(quantity + 1))
    answers = iter((False, True))
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *args, **kwargs: next(answers))
    _buttons(window, "取消修改")[0].invoke()
    assert window.package_workflow.draft is not None
    assert window._quantity_inputs[0][0] is variable
    assert variable.get() == str(quantity + 1)
    _buttons(window, "取消修改")[0].invoke()
    assert window.package_workflow.draft is None
    assert window.package_workflow.historical_plan == original_plan
    assert case_path.read_bytes() == saved_bytes

    large_snapshot = OrderSnapshot(
        is_expanded=True,
        products=[
            Product(
                title=f"大型商品{index}",
                standard_name=f"大型商品{index}",
                short_name=f"大型商品{index}",
                quantity=1,
                merchant_code=f"LARGE-{index}",
            )
            for index in range(20)
        ],
        raw_payload={"ui": "large"},
    )
    window.current_snapshot = large_snapshot
    window.package_workflow.load_order(large_snapshot)
    window.package_workflow.start_split()
    source = window.package_workflow.source_snapshot
    first_package_id = window.package_workflow.draft.packages[0].package_id
    window.package_workflow.set_quantity(
        first_package_id, source.products[0].source_product_id, 1
    )
    window.package_workflow.set_quantity(
        first_package_id, source.products[1].source_product_id, 1
    )
    window.package_workflow.add_package()
    for product_index in range(2, 10):
        active_id = window.package_workflow.draft.packages[-1].package_id
        window.package_workflow.set_quantity(
            active_id, source.products[product_index].source_product_id, 1
        )
        window.package_workflow.add_package()
    window._active_package_id = window.package_workflow.draft.packages[-1].package_id
    window._rerender_current_snapshot()
    root.update_idletasks()

    assert len(window.package_workflow.draft.packages) == 10
    assert len(_buttons(window, "编辑")) == 9
    assert len(_quantity_entries(window)) == 10

    window.canvas.yview_moveto(0.5)
    root.update_idletasks()
    scroll_offset = window.canvas.canvasy(0)
    window._audit_feedback = "拆分进行中：" + "结果核对状态更新。\n" * 20
    window._rerender_current_snapshot()
    root.update_idletasks()
    assert abs(window.canvas.canvasy(0) - scroll_offset) <= 2
    window._audit_feedback = ""

    single_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-SINGLE-1",
        products=[
            Product(
                title="单包商品（单包简称）",
                standard_name="单包商品",
                short_name="单包简称",
                quantity=2,
                merchant_code="SINGLE-CODE",
                platform_order_number="SINGLE-PLATFORM-ORDER",
            )
        ],
        raw_payload={"ui": "single-audit-dry-run"},
    )
    window.current_snapshot = single_snapshot
    window.package_workflow.load_order(single_snapshot)
    window.package_workflow.start_single_package()
    window.package_workflow.confirm()
    window._rerender_current_snapshot()
    assert not _buttons(window, "审核前检查")
    audit_buttons = _buttons(window, "审核当前订单")
    assert len(audit_buttons) == 1
    assert audit_buttons[0].cget("state") == "normal"

    calls = []

    def fake_audit_executor(**kwargs):
        calls.append(kwargs)
        kwargs["progress_callback"](
            AuditExecutionState.SELECTING_ORDER,
            "正在勾选当前订单",
        )
        return SingleOrderAuditReport(
            execution_id="audit-ui-1",
            started_at="2026-07-28T00:00:00Z",
            finished_at="2026-07-28T00:00:01Z",
            target_system_order_id="SYSTEM-SINGLE-1",
            source_snapshot_id=kwargs["expected_source"].snapshot_id,
            confirmation_reference_id=kwargs["confirmation_reference_id"],
            state=AuditExecutionState.SUCCESS,
            steps=(),
        )

    window.audit_executor = fake_audit_executor
    audit_buttons[0].invoke()
    for _ in range(20):
        window._drain_audit_events()
        if not window._audit_running:
            break
        time.sleep(0.01)

    assert len(calls) == 1
    assert calls[0]["target_system_order_id"] == "SYSTEM-SINGLE-1"
    assert calls[0]["target_package_count"] == 1
    assert window._audit_running is False
    assert window._audit_completed_system_order_id == "SYSTEM-SINGLE-1"
    assert (
        window._auto_refresh_not_before - window.monotonic()
        <= ui.POST_AUDIT_REFRESH_DELAY_SECONDS
    )
    assert _buttons(window, "审核当前订单")[0].cget("state") == "disabled"

    matched_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-SINGLE-2",
        products=[
            Product(
                title="单包商品（单包简称）",
                standard_name="单包商品",
                short_name="单包简称",
                quantity=2,
                merchant_code="SINGLE-CODE",
                platform_order_number="SINGLE-PLATFORM-ORDER-2",
            )
        ],
        raw_payload={"ui": "exact-history-next"},
    )
    window.current_snapshot = matched_snapshot
    window.package_workflow.load_order(matched_snapshot)
    window._show_package_editor = False
    window._rerender_current_snapshot()
    root.update_idletasks()

    assert window.package_workflow.auto_adopted_recommendation is True
    assert _buttons(window, "修改方案")
    assert _buttons(window, "审核当前订单")
    assert not _buttons(window, "保存方案")
    original_draft = window.package_workflow.draft
    original_recommendation = window.package_workflow.selected_recommendation
    saved_bytes = case_path.read_bytes()
    _buttons(window, "修改方案")[0].invoke()
    source_product = window.package_workflow.source_snapshot.products[0]
    window.package_workflow.set_quantity(original_draft.packages[0].package_id, source_product.source_product_id, 1)
    assert window.package_workflow.draft_has_changes
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *args, **kwargs: True)
    _buttons(window, "取消修改")[0].invoke()
    assert window.package_workflow.draft == original_draft
    assert window.package_workflow.selected_recommendation is original_recommendation
    assert not window.package_workflow.recommendation_modified
    assert _buttons(window, "审核当前订单") and not _buttons(window, "保存方案")
    assert case_path.read_bytes() == saved_bytes
    window._set_auto_refresh_enabled(True)
    assert window._can_poll_order_identity() is True
    window._show_package_editor = True
    assert window._can_poll_order_identity() is False
    window._show_package_editor = False

    combined_calls = []

    def stopped_audit_executor(**kwargs):
        combined_calls.append(kwargs)
        return SingleOrderAuditReport(
            execution_id="audit-combined-1",
            started_at="2026-07-28T00:00:00Z",
            finished_at="2026-07-28T00:00:01Z",
            target_system_order_id="SYSTEM-SINGLE-2",
            source_snapshot_id=kwargs["expected_source"].snapshot_id,
            confirmation_reference_id=kwargs["confirmation_reference_id"],
            state=AuditExecutionState.STOPPED,
            steps=(),
        )

    window.audit_executor = stopped_audit_executor
    original_confirm = window.package_workflow.confirm
    audit_confirm_threads = []

    def tracked_audit_confirm(**kwargs):
        audit_confirm_threads.append(threading.current_thread().name)
        return original_confirm(**kwargs)

    window.package_workflow.confirm = tracked_audit_confirm
    _buttons(window, "审核当前订单")[0].invoke()
    for _ in range(500):
        window._drain_audit_events()
        if not window._audit_running:
            break
        time.sleep(0.01)

    assert len(combined_calls) == 1
    assert audit_confirm_threads == []
    assert window.package_workflow.confirmed_plan is None
    assert window.package_workflow.draft is not None
    window.package_workflow.confirm = original_confirm

    historical_multi_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-MULTI-HISTORY",
        products=[
            Product(
                title="多包商品",
                standard_name="多包商品",
                short_name="多包商品",
                quantity=4,
                merchant_code="MULTI-CODE",
                platform_order_number="MULTI-HISTORY-ORDER",
            )
        ],
        raw_payload={"ui": "multi-history"},
    )
    window.current_snapshot = historical_multi_snapshot
    window.package_workflow.load_order(historical_multi_snapshot)
    window.package_workflow.start_split()
    multi_product = window.package_workflow.source_snapshot.products[0]
    first_package = window.package_workflow.draft.packages[0]
    window.package_workflow.set_quantity(
        first_package.package_id,
        multi_product.source_product_id,
        2,
    )
    window.package_workflow.add_package()
    second_package = window.package_workflow.draft.packages[1]
    window.package_workflow.set_quantity(
        second_package.package_id,
        multi_product.source_product_id,
        2,
    )
    window.package_workflow.confirm()

    matched_multi_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-MULTI-CURRENT",
        products=[
            Product(
                title="多包商品",
                standard_name="多包商品",
                short_name="多包商品",
                quantity=4,
                merchant_code="MULTI-CODE",
                platform_order_number="MULTI-CURRENT-ORDER",
            )
        ],
        raw_payload={"ui": "multi-current"},
    )
    window.current_snapshot = matched_multi_snapshot
    window.package_workflow.load_order(matched_multi_snapshot)
    window._show_package_editor = False
    window._rerender_current_snapshot()
    root.update_idletasks()

    assert window.package_workflow.auto_adopted_recommendation is True
    assert len(window.package_workflow.draft.packages) == 2
    assert _buttons(window, "修改方案")
    assert _buttons(window, "拆分并审核当前订单")
    assert not _buttons(window, "保存方案")
    window._set_auto_refresh_enabled(True)
    assert window._can_poll_order_identity() is True

    split_calls.clear()
    window.split_executor = fake_split_executor
    original_confirm = window.package_workflow.confirm
    split_confirm_threads = []

    def tracked_split_confirm(**kwargs):
        split_confirm_threads.append(threading.current_thread().name)
        return original_confirm(**kwargs)

    window.package_workflow.confirm = tracked_split_confirm
    _buttons(window, "拆分并审核当前订单")[0].invoke()
    for _ in range(500):
        window._drain_audit_events()
        if not window._audit_running:
            break
        time.sleep(0.01)

    assert len(split_calls) == 1
    assert split_confirm_threads == []
    assert split_calls[0]["target_system_order_id"] == "SYSTEM-MULTI-CURRENT"
    assert len(split_calls[0]["plan"].packages) == 2
    assert window.package_workflow.confirmed_plan is None
    assert window.package_workflow.draft is not None
    assert window.package_workflow.confirmation_note == ""
    assert window._auto_refresh_enabled is False
    window.package_workflow.confirm = original_confirm

    enzyme_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-ENZYME-14",
        order_numbers=("ORDER-ENZYME-1", "ORDER-ENZYME-2"),
        products=[
            Product(
                title="酵素4.0",
                standard_name="酵素4.0",
                short_name="酵素4.0",
                quantity=7,
                merchant_code="ENZYME-4",
                platform_order_number="ORDER-ENZYME-1",
            ),
            Product(
                title="酵素4.0",
                standard_name="酵素4.0",
                short_name="酵素4.0",
                quantity=7,
                merchant_code="ENZYME-4",
                platform_order_number="ORDER-ENZYME-2",
            ),
        ],
        raw_payload={"ui": "enzyme-7-plus-7"},
    )
    window.reader = lambda: enzyme_snapshot
    window.refresh()
    root.update_idletasks()

    _buttons(window, "拆分包裹")[0].invoke()
    root.update_idletasks()
    first, second = window.package_workflow.source_snapshot.products
    _enter_quantity(root, window, 7)
    assert window.package_workflow.remaining_quantity == 7

    _buttons(window, "保存方案")[0].invoke()
    root.update_idletasks()

    plan = window.package_workflow.confirmed_plan
    assert plan is not None, window._package_feedback
    assert [package.total_quantity for package in plan.packages] == [7, 7]
    assert [
        {item.source_product_id: item.quantity for item in package.items}
        for package in plan.packages
    ] == [
        {first.source_product_id: 7},
        {second.source_product_id: 7},
    ]
    assert "保存时已将剩余 7 件自动生成最后一个包裹" in window._package_feedback


def _headless_auto_refresh_window(current_snapshot, clock):
    window = object.__new__(ui.OrderReviewWindow)
    workflow = SimpleNamespace(
        freight_pending=False,
        draft=None,
        recommendation_error="",
        load_order=lambda _snapshot: None,
        clear_order=lambda: None,
    )
    window.current_snapshot = current_snapshot
    window.package_workflow = workflow
    window.monotonic = lambda: clock[0]
    window.reader = lambda: current_snapshot
    window.auto_refresh_reader = lambda _expected: current_snapshot
    window._audit_running = False
    window._auto_refresh_enabled = True
    window._auto_refresh_paused = False
    window._auto_refresh_not_before = 0.0
    window._auto_refresh_same_order_id = ""
    window._auto_refresh_attempted_order_ids = set()
    window._order_watch_generation = 0
    window._order_change_candidate_id = ""
    window._order_change_candidate_count = 0
    window._order_change_candidate_since = 0.0
    window._show_package_editor = False
    window._initial_refresh_job = None
    window._parcel_executor = None
    window._parcel_future = None
    window._parcel_poll_job = None
    window._active_package_id = None
    window._package_feedback = ""
    window._audit_feedback = ""
    window._current_view = None
    window._render_view = lambda view: setattr(window, "_current_view", view)
    return window


def test_auto_refresh_waits_for_stable_new_order_and_never_retries_failure():
    assert ui.ORDER_WATCH_INTERVAL_MS == 500
    assert ui.ORDER_CHANGE_STABLE_OBSERVATIONS == 2
    assert ui.ORDER_CHANGE_STABLE_SECONDS == 0.5
    assert ui.POST_AUDIT_REFRESH_DELAY_SECONDS == 0.0
    clock = [100.0]
    current_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-CURRENT-1",
        products=[],
        raw_payload={"ui": "current"},
    )
    window = _headless_auto_refresh_window(current_snapshot, clock)
    next_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-NEXT-1",
        products=[
            Product(
                title="下一单商品（下一单）",
                standard_name="下一单商品",
                short_name="下一单",
                quantity=2,
                merchant_code="NEXT-CODE",
                platform_order_number="NEXT-PLATFORM",
            )
        ],
        raw_payload={"ui": "auto-next"},
    )
    calls = []
    window.auto_refresh_reader = lambda expected: (
        calls.append(expected) or next_snapshot
    )
    safe_next = SequenceOneIdentityProbe(
        system_order_id="SYSTEM-NEXT-1",
        loading_count=0,
        visible_dialog_count=0,
        selected_row_count=0,
    )

    window._auto_refresh_not_before = 100.0
    window._handle_order_identity(safe_next)
    assert calls == []

    clock[0] = 100.49
    window._handle_order_identity(safe_next)
    assert calls == []
    clock[0] = 100.5
    window._handle_order_identity(safe_next)
    assert calls == ["SYSTEM-NEXT-1"]
    assert window.current_snapshot.system_order_id == "SYSTEM-NEXT-1"

    failed_calls = []
    window.current_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-NEXT-1",
        products=next_snapshot.products,
        raw_payload={"ui": "before-failed-next"},
    )
    window.package_workflow.load_order(window.current_snapshot)

    def failed_reader(expected):
        failed_calls.append(expected)
        raise RuntimeError("展开失败")

    window.auto_refresh_reader = failed_reader
    failed_probe = SequenceOneIdentityProbe(
        system_order_id="SYSTEM-NEXT-2",
        loading_count=0,
        visible_dialog_count=0,
        selected_row_count=0,
    )
    window._handle_order_identity(failed_probe)
    clock[0] = 101.0
    window._handle_order_identity(failed_probe)
    window._handle_order_identity(failed_probe)

    assert failed_calls == ["SYSTEM-NEXT-2"]
    assert window._auto_refresh_enabled is False
    assert "不会点击或重试展开" in window._current_view.footer_note


def test_auto_refresh_does_not_start_while_page_is_selected_or_loading():
    window = _headless_auto_refresh_window(
        OrderSnapshot(
            is_expanded=True,
            system_order_id="SYSTEM-CURRENT",
            products=[],
            raw_payload={"ui": "unsafe-probe-current"},
        ),
        [100.0],
    )
    calls = []
    window.auto_refresh_reader = lambda expected: calls.append(expected)
    unsafe_probes = (
        SequenceOneIdentityProbe("SYSTEM-NEXT", 1, 0, 0),
        SequenceOneIdentityProbe("SYSTEM-NEXT", 0, 1, 0),
        SequenceOneIdentityProbe("SYSTEM-NEXT", 0, 0, 1),
    )

    for probe in unsafe_probes:
        window._handle_order_identity(probe)
        window._handle_order_identity(probe)

    assert calls == []


def test_auto_refresh_never_retries_same_unexpanded_order():
    current_snapshot = OrderSnapshot(
        is_expanded=True,
        system_order_id="SYSTEM-CURRENT",
        products=[],
        raw_payload={"ui": "before-unexpanded-next"},
    )
    clock = [100.0]
    window = _headless_auto_refresh_window(current_snapshot, clock)
    collapsed_next = OrderSnapshot(
        is_expanded=False,
        system_order_id="SYSTEM-COLLAPSED-NEXT",
        products=[],
        raw_payload={"ui": "collapsed-next"},
    )
    calls = []
    window.auto_refresh_reader = lambda expected: (
        calls.append(expected) or collapsed_next
    )
    probe = SequenceOneIdentityProbe(
        system_order_id="SYSTEM-COLLAPSED-NEXT",
        loading_count=0,
        visible_dialog_count=0,
        selected_row_count=0,
    )

    window._handle_order_identity(probe)
    clock[0] = 100.5
    window._handle_order_identity(probe)
    window._handle_order_identity(probe)
    window._handle_order_identity(probe)

    assert calls == ["SYSTEM-COLLAPSED-NEXT"]
    assert window.current_snapshot.is_expanded is False


def test_manual_mode_and_stop_button_prevent_background_refresh():
    window = _headless_auto_refresh_window(
        OrderSnapshot(
            is_expanded=True,
            system_order_id="SYSTEM-CURRENT",
            products=[],
            raw_payload={"ui": "manual-mode"},
        ),
        [100.0],
    )
    calls = []
    window.auto_refresh_reader = lambda expected: calls.append(expected)
    probe = SequenceOneIdentityProbe(
        system_order_id="SYSTEM-NEXT",
        loading_count=0,
        visible_dialog_count=0,
        selected_row_count=0,
    )

    window._set_auto_refresh_enabled(False)
    window._handle_order_identity(probe)
    window._handle_order_identity(probe)

    assert window._auto_refresh_enabled is False
    assert calls == []
