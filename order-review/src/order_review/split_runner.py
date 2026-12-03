from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any, Callable
from uuid import uuid4

from . import cdp
from .audit_probe import (
    AuditExecutionLogStore,
    AuditExecutionState,
    AuditProbeError,
    default_audit_log_path,
    run_audit_preflight,
)
from .audit_runner import (
    AuditStep,
    build_select_target_order_js,
    click_mouse_at,
)
from .erp_reader import find_erp_toaudit_target
from .file_lock import FileLock
from .package_plan import PackagePlan, SourceSnapshot
from .split_audit import (
    SplitAuditBlocked, build_split_package_expectations, read_split_result_packages,
    run_split_audit_step, split_page_helpers_js, split_source_product_keys, verify_split_result_contents,
)
from .split_response import SplitEvidenceError, observe_split_response, read_split_result_ids, save_split_response
from .split_dry_run import build_split_dry_run


SPLIT_DIALOG_WAIT_SECONDS = 5.0
SPLIT_POLL_INTERVAL_SECONDS = 0.1
SPLIT_ACTION_PAUSE_SECONDS = 0.3
SPLIT_SECONDARY_CONFIRM_SETTLE_SECONDS = 1.0
SPLIT_RESULT_ROW_WAIT_SECONDS = 15.0


@dataclass(frozen=True)
class SplitOrderReport:
    execution_id: str
    started_at: str
    finished_at: str
    target_system_order_id: str
    source_snapshot_id: str
    confirmation_reference_id: str
    state: AuditExecutionState
    steps: tuple[AuditStep, ...]
    split_completed: bool = False
    split_confirmation_clicked: bool = False
    split_confirmation_attempted: bool = False
    result_system_order_ids: tuple[str, ...] = ()
    audit_submission_attempted: bool = False

    @property
    def successful(self) -> bool:
        return self.state == AuditExecutionState.SUCCESS

    def to_log_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "mode": "mixed_split_order",
            "executionId": self.execution_id,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "targetSystemOrderId": self.target_system_order_id,
            "sourceSnapshotId": self.source_snapshot_id,
            "confirmationReferenceId": self.confirmation_reference_id,
            "splitCompleted": self.split_completed,
            "splitConfirmationAttempted": self.split_confirmation_attempted,
            "verifiedResultSystemOrderIds": list(self.result_system_order_ids),
            "auditSubmissionAttempted": self.audit_submission_attempted,
            "splitConfirmationClicked": self.split_confirmation_clicked,
            "state": self.state.value,
            "steps": [step.to_dict() for step in self.steps],
        }

    def render_text(self) -> str:
        detail = self.steps[-1].detail if self.steps else "缺少执行回执"
        if self.successful:
            return f"拆分并审核成功：原单 {self.target_system_order_id} 的 {len(self.result_system_order_ids)} 个结果单均已离开待审核列表。"
        if self.audit_submission_attempted:
            return f"拆分核验通过，审核提交结果待人工核对：{detail}。请勿重复提交。"
        if self.split_completed:
            return f"拆分核验通过，审核已停止：{detail}。请在 ERP 核对。"
        if self.split_confirmation_attempted or self.split_confirmation_clicked:
            return f"拆分结果核验失败：{detail}。请在 ERP 核对，勿重复拆分。"
        return f"拆分已停止：{detail}。"


class _SplitStopped(RuntimeError):
    pass


class _SplitSubmittedUncertain(RuntimeError):
    pass


def run_mixed_order_split(
    *,
    target_system_order_id: str,
    expected_source: SourceSnapshot,
    plan: PackagePlan,
    confirmation_reference_id: str = "",
    target_id: str | None = None,
    evaluator: Callable[[str, str], Any] = cdp.eval_js,
    mouse_clicker: Callable[[str, float, float], None] = click_mouse_at,
    mouse_mover: Callable[[str, float, float], None] | None = None,
    target_finder: Callable[[], str | None] = find_erp_toaudit_target,
    preflight_runner: Callable[..., Any] = run_audit_preflight,
    progress_callback: Callable[[AuditExecutionState, str], None] | None = None,
    log_store: AuditExecutionLogStore | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    dialog_wait_seconds: float = SPLIT_DIALOG_WAIT_SECONDS,
    action_pause_seconds: float = SPLIT_ACTION_PAUSE_SECONDS,
    response_observer=observe_split_response,
) -> SplitOrderReport:
    execution_id = f"split-{uuid4()}"
    started_at = _utc_now()
    steps: list[AuditStep] = []
    final_state = AuditExecutionState.STOPPED
    split_submitted = False
    split_confirmation_clicked = False
    verified_ids: tuple[str, ...] = ()
    audit_attempted = False
    mouse_mover = mouse_mover or move_mouse_at

    def record(
        state: AuditExecutionState,
        detail: str,
        *,
        status: str = "pass",
    ) -> None:
        steps.append(
            AuditStep(
                state=state,
                observed_at=_utc_now(),
                status=status,
                detail=detail,
            )
        )
        if progress_callback is not None:
            progress_callback(state, detail)

    def stop(state: AuditExecutionState, detail: str) -> None:
        record(state, detail, status="blocked")
        raise _SplitStopped(detail)

    local = build_split_dry_run(expected_source, plan)
    if expected_source.system_order_id != target_system_order_id or not local.local_plan_valid:
        record(
            AuditExecutionState.STOPPED,
            "原单系统订单号与执行目标不一致" if expected_source.system_order_id != target_system_order_id else "；".join(local.blocked_reasons),
            status="blocked",
        )
        return _finish_report(
            execution_id,
            started_at,
            target_system_order_id,
            expected_source,
            confirmation_reference_id,
            AuditExecutionState.STOPPED,
            steps,
            log_store,
        )

    expected_rows = _expected_dialog_rows(expected_source)
    package_quantities = _package_quantities(expected_source, plan)
    operation_lock = _operation_lock_path(log_store)

    try:
        original, expected = build_split_package_expectations(expected_source, plan)
        with FileLock(operation_lock, timeout=0.0):
            target_id = target_id or target_finder()
            if not target_id:
                stop(
                    AuditExecutionState.PREFLIGHT_CHECKING,
                    "没有找到当前前台的 ERP 待审核标签页",
                )

            record(
                AuditExecutionState.PREFLIGHT_CHECKING,
                "正在核对当前订单、已保存方案和页面状态",
            )
            preflight = preflight_runner(
                target_system_order_id=target_system_order_id,
                expected_source=expected_source,
                confirmation_reference_id=confirmation_reference_id,
                target_id=target_id,
                evaluator=evaluator,
                log_store=None,
                split_source_check=lambda fresh_source: split_source_product_keys(fresh_source)[1] == original,
            )
            if not preflight.preflight_ready:
                stop(
                    AuditExecutionState.PREFLIGHT_CHECKING,
                    "；".join(check.detail for check in preflight.blockers),
                )

            record(
                AuditExecutionState.SELECTING_ORDER,
                "检查通过，正在确保只勾选当前订单",
            )
            selected = _require_payload(
                evaluator(
                    target_id,
                    build_select_target_order_js(
                        target_system_order_id,
                        guard_footer_multiple=False,
                    ),
                ),
                "SELECT_TARGET_FAILED",
                "未能安全勾选当前订单",
            )
            if (
                int(selected.get("selectedRowCount") or 0) != 1
                or selected.get("selectedSystemOrderIds")
                != [target_system_order_id]
            ):
                stop(
                    AuditExecutionState.SELECTION_VERIFYING,
                    "勾选后并非只选中当前目标订单",
                )
            if selected.get("selectionMode") == "reset":
                record(AuditExecutionState.SELECTION_VERIFYING, "已重置勾选，只选中了当前目标订单")
            sleeper(action_pause_seconds)

            trigger = _require_payload(
                evaluator(
                    target_id,
                    build_prepare_split_menu_trigger_js(target_system_order_id),
                ),
                "SPLIT_MENU_TRIGGER_NOT_READY",
                "订单拆分菜单入口无法唯一定位",
            )
            record(
                AuditExecutionState.OPENING_AUDIT_MENU,
                "正在悬浮打开订单拆分菜单",
            )
            mouse_mover(target_id, float(trigger["x"]), float(trigger["y"]))
            sleeper(action_pause_seconds)
            mixed_item = _poll_payload(
                target_id,
                evaluator,
                lambda: build_prepare_mixed_split_item_js(target_system_order_id),
                dialog_wait_seconds,
                sleeper,
                monotonic,
            )
            if mixed_item is None:
                stop(
                    AuditExecutionState.OPENING_AUDIT_MENU,
                    "混合拆分菜单没有在限定时间内出现",
                )
            mouse_clicker(
                target_id,
                float(mixed_item["x"]),
                float(mixed_item["y"]),
            )

            record(
                AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                "已打开混合拆分，正在核对商品行顺序和可拆数量",
            )
            dialog = _poll_payload(
                target_id,
                evaluator,
                lambda: build_probe_split_dialog_js(
                    target_system_order_id,
                    expected_rows,
                ),
                dialog_wait_seconds,
                sleeper,
                monotonic,
            )
            if dialog is None:
                stop(
                    AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                    "混合拆分弹窗未出现，或商品明细与原订单不一致",
                )
            component_uid = int(dialog["componentUid"])
            sleeper(action_pause_seconds)

            remaining = [row["quantity"] for row in expected_rows]
            added_packages: list[list[int]] = []
            packages_to_fill = package_quantities[:-1]
            final_package = package_quantities[-1]
            for index, quantities in enumerate(packages_to_fill, start=1):
                _require_payload(
                    evaluator(
                        target_id,
                        build_fill_split_package_js(
                            target_system_order_id,
                            component_uid,
                            expected_rows,
                            quantities,
                            remaining,
                            added_packages,
                        ),
                    ),
                    "SPLIT_PACKAGE_FILL_FAILED",
                    f"包裹 {index} 数量填写失败",
                )
                record(
                    AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                    f"包裹 {index}/{len(package_quantities)} 数量已填写，正在等待页面稳定",
                )
                sleeper(action_pause_seconds)
                if index == len(packages_to_fill):
                    record(
                        AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                        (
                            f"包裹 {index}/{len(package_quantities)} 数量已填写；"
                            "将直接确认，最后一包由 ERP 按剩余量生成"
                        ),
                    )
                    break

                add_button = _poll_payload(
                    target_id,
                    evaluator,
                    lambda: build_prepare_add_split_package_js(
                        target_system_order_id,
                        component_uid,
                        expected_rows,
                        quantities,
                        remaining,
                        added_packages,
                    ),
                    dialog_wait_seconds,
                    sleeper,
                    monotonic,
                )
                if add_button is None:
                    stop(
                        AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                        f"包裹 {index} 填写后页面或添加按钮未稳定",
                    )
                record(
                    AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                    f"包裹 {index}/{len(package_quantities)} 数量已核对，正在点击添加待拆分",
                )
                mouse_clicker(
                    target_id,
                    float(add_button["x"]),
                    float(add_button["y"]),
                )
                remaining = [
                    current - quantity
                    for current, quantity in zip(remaining, quantities)
                ]
                added_packages.insert(0, list(quantities))
                sleeper(action_pause_seconds)
                added = _poll_payload(
                    target_id,
                    evaluator,
                    lambda: build_verify_added_package_js(
                        target_system_order_id,
                        component_uid,
                        expected_rows,
                        remaining,
                        added_packages,
                    ),
                    dialog_wait_seconds,
                    sleeper,
                    monotonic,
                )
                if added is None:
                    stop(
                        AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                        f"包裹 {index} 添加后的剩余量或包裹卡片不一致",
                    )

            confirm = _poll_payload(
                target_id,
                evaluator,
                lambda: build_prepare_split_confirm_js(
                    target_system_order_id,
                    component_uid,
                    expected_rows,
                    packages_to_fill[-1],
                    final_package,
                    remaining,
                    added_packages,
                ),
                dialog_wait_seconds,
                sleeper,
                monotonic,
            )
            if confirm is None:
                stop(
                    AuditExecutionState.AUDIT_DIALOG_VERIFYING,
                    "倒数第二包填写后，确认按钮或最后剩余包裹未稳定",
                )
            record(
                AuditExecutionState.SUBMITTING,
                "已核对待拆包裹、倒数第二包和最后剩余包裹，正在点击确定",
            )
            sleeper(action_pause_seconds)
            mouse_clicker(target_id, float(confirm["x"]), float(confirm["y"]))
            sleeper(SPLIT_SECONDARY_CONFIRM_SETTLE_SECONDS)

            secondary = _poll_payload(
                target_id,
                evaluator,
                lambda: build_prepare_secondary_confirm_js(
                    target_system_order_id
                ),
                dialog_wait_seconds,
                sleeper,
                monotonic,
            )
            if secondary is None:
                stop(
                    AuditExecutionState.SUBMITTING,
                    "没有出现唯一的订单拆分二次确认",
                )
            record(
                AuditExecutionState.SUBMITTING,
                "二次确认内容正确，正在点击一次确定",
            )
            sleeper(action_pause_seconds)
            page_url = secondary["pageUrl"]
            time_origin = secondary["timeOrigin"]
            with response_observer(target_id, secondary["origin"]) as read_response:
                # 安装网络监听后再次核对按钮，避免用连接建立前的旧坐标提交。
                current = _require_payload(evaluator(target_id, build_prepare_secondary_confirm_js(target_system_order_id)),
                                           "SECONDARY_CHANGED", "拆分二次确认已变化")
                if current["pageUrl"] != page_url or current["timeOrigin"] != time_origin:
                    stop(AuditExecutionState.SUBMITTING, "拆分二次确认页面已变化")
                split_submitted = True
                try:
                    mouse_clicker(target_id, float(current["x"]), float(current["y"]))
                except Exception as exc:
                    raise _SplitSubmittedUncertain(f"二次确认点击过程返回异常：{exc}") from exc
                split_confirmation_clicked = True
                response = read_response()
                log_path = log_store.path if log_store is not None else default_audit_log_path()
                receipt_path = log_path.parent / "split-responses" / f"{execution_id}.json"
                try:
                    save_split_response(receipt_path, response, execution_id=execution_id,
                                        original_sid=target_system_order_id, received_at=_utc_now())
                except OSError as exc:
                    raise SplitEvidenceError(f"拆分已确认，响应记录写入失败：{exc}") from exc
                record(AuditExecutionState.RESULT_VERIFYING,
                       f"拆分响应已保存至 split-responses/{receipt_path.name}，正在核验")
                if response.status != 200:
                    raise SplitEvidenceError(f"拆分响应 HTTP 状态为 {response.status}")
                result_ids = read_split_result_ids(target_system_order_id, len(plan.packages), response.payload)

            record(AuditExecutionState.RESULT_VERIFYING,
                   f"回执确认 {len(result_ids)} 张结果单，正在从 ERP 列表核对勾选及逐包明细")
            results = read_split_result_packages(
                result_ids, page_url, time_origin, target_id=target_id, evaluator=evaluator,
                sleeper=sleeper, monotonic=monotonic, timeout=SPLIT_RESULT_ROW_WAIT_SECONDS,
            )
            verify_split_result_contents(
                original, expected, results, original_sid=target_system_order_id, result_ids=result_ids,
            )
            verified_ids = result_ids

            record(AuditExecutionState.RESULT_VERIFYING,
                   f"{len(verified_ids)} 个结果单逐包核对一致，0.2 秒后开始普通审核")
            sleeper(0.2)

            def audit_step(stage, timeout=dialog_wait_seconds, unaffected_id=""):
                return run_split_audit_step(stage, verified_ids, page_url, time_origin,
                                            target_id=target_id, evaluator=evaluator, sleeper=sleeper,
                                            monotonic=monotonic, timeout=timeout, unaffected_id=unaffected_id)

            if target_finder() != target_id:
                stop(AuditExecutionState.SELECTION_VERIFYING, "前台 ERP 标签已变化")
            record(AuditExecutionState.OPENING_AUDIT_MENU, "正在核对结果单勾选并打开普通审核")
            point = audit_step("menu")
            mouse_mover(target_id, float(point["x"]), float(point["y"]))
            audit_step("item")
            record(AuditExecutionState.AUDIT_DIALOG_VERIFYING, "正在核对审核弹窗范围、条数及系统单号")
            if target_finder() != target_id:
                stop(AuditExecutionState.AUDIT_DIALOG_VERIFYING, "审核确认前台标签已变化")
            # DOM 点击不会移动真实指针。先离开工具栏，避免弹窗关闭时重新触发悬停菜单。
            confirm_point = audit_step("dialog")
            mouse_mover(target_id, float(confirm_point["x"]), float(confirm_point["y"]))
            try:
                # 脚本在同一次执行中检查范围并点击；通信中断时不能推断未提交。
                audit_attempted = True
                receipt = audit_step("confirm")
            except SplitAuditBlocked:
                audit_attempted = False
                raise
            record(AuditExecutionState.RESULT_VERIFYING, "已点击一次审核确定，正在核对全部结果单")
            audit_step("result", timeout=15.0, unaffected_id=receipt["unaffectedId"])
            final_state = AuditExecutionState.SUCCESS
            record(final_state, f"{len(verified_ids)} 个结果单均已离开待审核列表，勾选已清空")
    except _SplitStopped:
        final_state = AuditExecutionState.STOPPED
    except _SplitSubmittedUncertain as exc:
        final_state = AuditExecutionState.UNKNOWN
        record(AuditExecutionState.UNKNOWN, str(exc), status="blocked")
    except Exception as exc:
        final_state = (
            AuditExecutionState.UNKNOWN
            if audit_attempted or (split_submitted and not verified_ids)
            else AuditExecutionState.STOPPED
        )
        detail = str(exc) if isinstance(exc, (SplitEvidenceError, SplitAuditBlocked)) else f"执行异常：{exc}"
        record(final_state, detail, status="blocked")

    return _finish_report(
        execution_id,
        started_at,
        target_system_order_id,
        expected_source,
        confirmation_reference_id,
        final_state,
        steps,
        log_store,
        split_confirmation_clicked=split_confirmation_clicked,
        split_confirmation_attempted=split_submitted,
        verified_ids=verified_ids,
        audit_attempted=audit_attempted,
    )


def move_mouse_at(target_id: str, x: float, y: float) -> None:
    cdp.cdp_call(
        target_id,
        "Input.dispatchMouseEvent",
        {"type": "mouseMoved", "x": x, "y": y},
    )


def build_prepare_split_menu_trigger_js(target_system_order_id: str) -> str:
    return _split_menu_guard_js(
        target_system_order_id,
        "return menuPoint(trigger, 'TRIGGER_NOT_REACHABLE');",
        marker="PREPARE_SPLIT_TRIGGER",
    )


def build_prepare_mixed_split_item_js(target_system_order_id: str) -> str:
    return _split_menu_guard_js(
        target_system_order_id,
        r"""
  var items = Array.from(trigger.parentElement.querySelectorAll(
    ':scope > .toolbar-sub_list a.toolbar-sub_menu_item[data-name]'
  )).filter(function(el){
    return visible(el) && menuLabel(el) === '混合拆分';
  });
  if (items.length !== 1) return JSON.stringify({ok:false,error:'MIXED_ITEM_NOT_UNIQUE'});
  return menuPoint(items[0], 'MIXED_ITEM_NOT_REACHABLE');
""",
        marker="PREPARE_MIXED_SPLIT_ITEM",
    )


def build_probe_split_dialog_js(
    target_system_order_id: str,
    expected_rows: list[dict[str, Any]],
) -> str:
    target_json = json.dumps(target_system_order_id, ensure_ascii=False)
    rows_json = json.dumps(expected_rows, ensure_ascii=False)
    return rf"""(function(){{
  var target = {target_json};
  var expected = {rows_json};
  { _dialog_helpers_js() }
  var found = currentDialog(target);
  if (!found) return JSON.stringify({{ok:false,error:'DIALOG_NOT_READY'}});
  var state = validateRows(found.biz, expected);
  var inputs = Array.from(found.dialog.querySelectorAll(
    '.el-table__body input.el-input__inner'
  ));
  var ready = state.ok && found.biz.pendingSplitList.length === 0 &&
    inputs.length === expected.length &&
    inputs.every(function(input){{ return String(input.value) === '0' && !input.disabled; }});
  if (!ready) return JSON.stringify({{ok:false,error:'DIALOG_DATA_MISMATCH'}});
  return JSON.stringify({{
    ok:true,
    componentUid:found.biz._uid,
    rows:state.rows
  }});
}})()"""


def build_fill_split_package_js(
    target_system_order_id: str,
    component_uid: int,
    expected_rows: list[dict[str, Any]],
    quantities: list[int],
    remaining: list[int],
    added_packages: list[list[int]],
) -> str:
    return _split_component_action_js(
        target_system_order_id,
        component_uid,
        expected_rows,
        remaining,
        added_packages,
        rf"""
  var quantities = {json.dumps(quantities)};
  if (quantities.length !== expected.length || quantities.every(function(x){{ return x === 0; }}))
    return JSON.stringify({{ok:false,error:'EMPTY_PACKAGE'}});
  for (var i = 0; i < quantities.length; i += 1) {{
    if (quantities[i] < 0 || quantities[i] > remaining[i])
      return JSON.stringify({{ok:false,error:'PACKAGE_QUANTITY_INVALID'}});
  }}
  var setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  quantities.forEach(function(quantity, index){{
    if (quantity <= 0) return;
    setter.call(inputs[index], String(quantity));
    inputs[index].dispatchEvent(new Event('input', {{bubbles:true}}));
    inputs[index].dispatchEvent(new Event('change', {{bubbles:true}}));
    inputs[index].blur();
  }});
  var actual = found.biz.tableData.map(function(row){{ return Number(row.rcSplitNum || 0); }});
  if (!actual.every(function(value, index){{
    return remaining[index] === 0 ?
      quantities[index] === 0 : value === quantities[index];
  }}))
    return JSON.stringify({{ok:false,error:'INPUT_COMPONENT_MISMATCH'}});
  return JSON.stringify({{ok:true,filled:true}});
""",
    )


def build_prepare_add_split_package_js(
    target_system_order_id: str,
    component_uid: int,
    expected_rows: list[dict[str, Any]],
    quantities: list[int],
    remaining: list[int],
    added_packages: list[list[int]],
) -> str:
    return _split_component_action_js(
        target_system_order_id,
        component_uid,
        expected_rows,
        remaining,
        added_packages,
        rf"""
  var quantities = {json.dumps(quantities)};
  var actual = found.biz.tableData.map(function(row){{ return Number(row.rcSplitNum || 0); }});
  if (!actual.every(function(value, index){{
    return remaining[index] === 0 ?
      quantities[index] === 0 : value === quantities[index];
  }}))
    return JSON.stringify({{ok:false,error:'INPUT_COMPONENT_MISMATCH'}});
  if (!inputs.every(function(input, index){{
    return remaining[index] === 0 ?
      quantities[index] === 0 && input.disabled :
      String(input.value) === String(quantities[index]) && !input.disabled;
  }}))
    return JSON.stringify({{ok:false,error:'INPUT_DOM_MISMATCH'}});
  var buttons = Array.from(found.dialog.querySelectorAll('button')).filter(function(button){{
    return visible(button) && clean(button.innerText || button.textContent) === '添加待拆分';
  }});
  if (buttons.length !== 1 || buttons[0].disabled)
    return JSON.stringify({{ok:false,error:'ADD_BUTTON_NOT_READY'}});
  return center(buttons[0]);
""",
        input_quantities=quantities,
    )


def build_verify_added_package_js(
    target_system_order_id: str,
    component_uid: int,
    expected_rows: list[dict[str, Any]],
    remaining: list[int],
    added_packages: list[list[int]],
) -> str:
    return _split_component_action_js(
        target_system_order_id,
        component_uid,
        expected_rows,
        remaining,
        added_packages,
        r"""
  var cards = Array.from(found.dialog.querySelectorAll('.split-item-wrapper')).filter(visible);
  if (cards.length !== pendingExpected.length)
    return JSON.stringify({ok:false,error:'PACKAGE_CARD_COUNT_CHANGED'});
  return JSON.stringify({ok:true,pendingCount:found.biz.pendingSplitList.length});
""",
    )


def build_prepare_split_confirm_js(
    target_system_order_id: str,
    component_uid: int,
    expected_rows: list[dict[str, Any]],
    current_quantities: list[int],
    final_quantities: list[int],
    remaining: list[int],
    added_packages: list[list[int]],
) -> str:
    return _split_component_action_js(
        target_system_order_id,
        component_uid,
        expected_rows,
        remaining,
        added_packages,
        rf"""
  var current = {json.dumps(current_quantities)};
  var finalPackage = {json.dumps(final_quantities)};
  var actual = found.biz.tableData.map(function(row){{ return Number(row.rcSplitNum || 0); }});
  if (!actual.every(function(value, index){{
    return remaining[index] === 0 ?
      current[index] === 0 : value === current[index];
  }}))
    return JSON.stringify({{ok:false,error:'CONFIRM_INPUT_COMPONENT_MISMATCH'}});
  var finalRemaining = remaining.map(function(value, index){{
    return value - current[index];
  }});
  if (finalRemaining.some(function(value){{ return value < 0; }}) ||
      JSON.stringify(finalRemaining) !== JSON.stringify(finalPackage))
    return JSON.stringify({{ok:false,error:'FINAL_PACKAGE_MISMATCH'}});
  var cards = Array.from(found.dialog.querySelectorAll('.split-item-wrapper')).filter(visible);
  if (cards.length !== pendingExpected.length)
    return JSON.stringify({{ok:false,error:'PACKAGE_CARD_COUNT_CHANGED'}});
  var buttons = Array.from(found.dialog.querySelectorAll('button')).filter(function(button){{
    return visible(button) && clean(button.innerText || button.textContent) === '确定';
  }});
  if (buttons.length !== 1 || buttons[0].disabled)
    return JSON.stringify({{ok:false,error:'MAIN_CONFIRM_NOT_READY'}});
  return center(buttons[0]);
""",
        input_quantities=current_quantities,
    )


def build_prepare_secondary_confirm_js(target_system_order_id: str) -> str:
    target_json = json.dumps(target_system_order_id, ensure_ascii=False)
    return rf"""(function(){{
  var expected = {target_json};
  { split_page_helpers_js() }
  if (document.visibilityState !== 'visible')
    return JSON.stringify({{ok:false,error:'PAGE_NOT_VISIBLE'}});
  var rows = Array.from(document.querySelectorAll('.module-trade-list-item')).filter(visible);
  var selected = rows.filter(checked);
  if (selected.length !== 1 || systemOrderId(selected[0]) !== expected || !modelSelectsOnly(expected))
    return JSON.stringify({{ok:false,error:'TARGET_SELECTION_CHANGED'}});
  var boxes = Array.from(document.querySelectorAll('.el-message-box__wrapper'))
    .filter(function(el){{
      return visible(el) && !el.classList.contains('msgbox-fade-leave') &&
        !el.classList.contains('msgbox-fade-leave-active');
    }});
  if (boxes.length !== 1) return JSON.stringify({{ok:false,error:'CONFIRM_NOT_UNIQUE'}});
  var text = clean(boxes[0].innerText || boxes[0].textContent);
  if (text !== '提示 您是否确定进行订单拆分？ 取消确定')
    return JSON.stringify({{ok:false,error:'CONFIRM_TEXT_CHANGED'}});
  var buttons = Array.from(boxes[0].querySelectorAll('button')).filter(function(button){{
    return visible(button) && clean(button.innerText || button.textContent) === '确定';
  }});
  if (buttons.length !== 1 || buttons[0].disabled)
    return JSON.stringify({{ok:false,error:'SECONDARY_CONFIRM_NOT_READY'}});
  var point = JSON.parse(center(buttons[0]));
  if (!buttons[0].contains(document.elementFromPoint(point.x, point.y)))
    return JSON.stringify({{ok:false,error:'SECONDARY_CONFIRM_COVERED'}});
  return JSON.stringify(Object.assign(point, {{origin:location.origin, pageUrl:location.href, timeOrigin:performance.timeOrigin}}));
}})()"""


def _split_component_action_js(
    target_system_order_id: str,
    component_uid: int,
    expected_rows: list[dict[str, Any]],
    remaining: list[int],
    added_packages: list[list[int]],
    body: str,
    *,
    input_quantities: list[int] | None = None,
) -> str:
    return rf"""(function(){{
  var target = {json.dumps(target_system_order_id, ensure_ascii=False)};
  var expected = {json.dumps(expected_rows, ensure_ascii=False)};
  var remaining = {json.dumps(remaining)};
  var pendingExpected = {json.dumps(added_packages)};
  var inputExpected = {json.dumps(input_quantities)};
  var componentUid = {component_uid};
  { _dialog_helpers_js() }
  if (!modelSelectsOnly(target))
    return JSON.stringify({{ok:false,error:'TARGET_SELECTION_CHANGED'}});
  var found = currentDialog(target);
  if (!found || found.biz._uid !== componentUid)
    return JSON.stringify({{ok:false,error:'DIALOG_COMPONENT_CHANGED'}});
  var state = validateRows(found.biz, expected);
  if (!state.ok) return JSON.stringify({{ok:false,error:'DIALOG_DATA_MISMATCH'}});
  var actualRemaining = found.biz.tableData.map(function(row){{
    return Number(row.rcCanSplitNum || 0);
  }});
  if (JSON.stringify(actualRemaining) !== JSON.stringify(remaining))
    return JSON.stringify({{ok:false,error:'REMAINING_QUANTITY_CHANGED'}});
  var pending = found.biz.pendingSplitList.map(function(packageRows){{
    var result = Array(expected.length).fill(0);
    packageRows.forEach(function(row){{
      var index = expected.findIndex(function(item, rowIndex){{
        return rowIndex < expected.length &&
          String(row.id || '') === String(item.id || '') &&
          String(row.tid || '') === String(item.tid || '');
      }});
      if (index >= 0) result[index] = Number(row.rcSplitNum || 0);
    }});
    return result;
  }});
  if (JSON.stringify(pending) !== JSON.stringify(pendingExpected))
    return JSON.stringify({{ok:false,error:'PENDING_PACKAGES_CHANGED'}});
  var inputs = Array.from(found.dialog.querySelectorAll(
    '.el-table__body input.el-input__inner'
  ));
  if (inputs.length !== expected.length ||
      !inputs.every(function(input, index){{
        if (inputExpected !== null)
          return remaining[index] === 0 ?
            Number(inputExpected[index] || 0) === 0 && input.disabled :
            String(input.value) === String(inputExpected[index]) && !input.disabled;
        return remaining[index] === 0 ? input.disabled :
          String(input.value) === '0' && !input.disabled;
      }}))
    return JSON.stringify({{ok:false,error:'INPUT_STATE_CHANGED'}});
{body}
}})()"""


def _split_menu_guard_js(target_system_order_id: str, body: str, *, marker: str) -> str:
    return rf"""/* ORDER_REVIEW_ACTION:{marker} */
(function(){{
  var expected = {json.dumps(target_system_order_id, ensure_ascii=False)};
  { split_page_helpers_js() }
  if (location.hash.indexOf('#/trade/toaudit/') !== 0 ||
      document.title.indexOf('快麦ERP--待审核订单') < 0)
    return JSON.stringify({{ok:false,error:'NOT_TOAUDIT_PAGE'}});
  if (document.visibilityState !== 'visible')
    return JSON.stringify({{ok:false,error:'PAGE_NOT_VISIBLE'}});
  var rows = Array.from(document.querySelectorAll('.module-trade-list-item')).filter(visible);
  var selected = rows.filter(checked);
  if (selected.length !== 1 || systemOrderId(selected[0]) !== expected || !modelSelectsOnly(expected))
    return JSON.stringify({{ok:false,error:'TARGET_SELECTION_CHANGED'}});
  function menuLabel(el){{
    return clean(String(el.innerText || el.textContent || '').replace(/[\uE000-\uF8FF]/g, ''));
  }}
  function menuPoint(el, error){{
    var bounds = el.getBoundingClientRect();
    var hit = document.elementFromPoint(
      bounds.left + bounds.width / 2, bounds.top + bounds.height / 2
    );
    return hit && el.contains(hit) ? center(el) : JSON.stringify({{ok:false,error:error}});
  }}
  var taskbars = Array.from(document.querySelectorAll(
    '.module-trade-taskbar-inner.J_Taskbar'
  )).filter(visible);
  if (taskbars.length !== 1) return JSON.stringify({{ok:false,error:'TASKBAR_NOT_UNIQUE'}});
  var triggers = Array.from(taskbars[0].querySelectorAll('.toolbar-list-item > a.toolbar-menu_item'))
    .filter(function(el){{ return visible(el) && menuLabel(el) === '订单拆分'; }});
  if (triggers.length !== 1)
    return JSON.stringify({{ok:false,error:triggers.length ? 'TRIGGER_AMBIGUOUS' : 'TRIGGER_NOT_FOUND'}});
  var trigger = triggers[0];
{body}
}})()"""


def _dialog_helpers_js() -> str:
    return split_page_helpers_js() + r"""
  function currentDialog(target){
    var dialogs = Array.from(document.querySelectorAll(
      '[role="dialog"].el-dialog[aria-label="混合拆分"]'
    ));
    var matches = dialogs.map(function(dialog){
      var transition = dialog.parentElement && dialog.parentElement.__vue__;
      var elementDialog = transition && transition.$parent;
      var biz = elementDialog && elementDialog.$parent;
      var host = biz && biz.$parent;
      return {dialog:dialog,biz:biz,host:host};
    }).filter(function(item){
      return item.biz && item.host &&
        String(item.host.sid || '') === String(target) &&
        item.biz.visible === true && visible(item.dialog);
    });
    return matches.length === 1 ? matches[0] : null;
  }
  function validateRows(biz, expected){
    var rows = biz && Array.isArray(biz.tableData) ? biz.tableData : [];
    if (rows.length !== expected.length) return {ok:false,rows:[]};
    var result = rows.map(function(row, index){
      var item = expected[index];
      var ids = [row.outerId,row.sysOuterId,row.mainOuterId].map(String);
      var idMatches = !item.id || String(row.id || '') === String(item.id);
      return {
        ok:ids.indexOf(String(item.outerId || '')) >= 0 &&
          String(row.tid || '') === String(item.tid || '') &&
          Number(row.rcNum || row.num || 0) === Number(item.quantity || 0) &&
          idMatches,
        outerId:String(row.outerId || ''),
        tid:String(row.tid || ''),
        id:String(row.id || ''),
        quantity:Number(row.rcNum || row.num || 0)
      };
    });
    return {ok:result.every(function(row){ return row.ok; }),rows:result};
  }
"""


def _expected_dialog_rows(source: SourceSnapshot) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for product in source.products:
        details = product.details
        attributes = details.get("rawAttributes")
        attributes = attributes if isinstance(attributes, dict) else {}
        rows.append(
            {
                "outerId": product.merchant_code
                or product.main_merchant_code
                or "",
                "tid": product.platform_order_number,
                "id": str(
                    attributes.get("data-orderid")
                    or attributes.get("data-id")
                    or ""
                ),
                "quantity": product.quantity,
            }
        )
    return rows


def _package_quantities(
    source: SourceSnapshot,
    plan: PackagePlan,
) -> list[list[int]]:
    indexes = {
        product.source_product_id: index
        for index, product in enumerate(source.products)
    }
    result: list[list[int]] = []
    for package in plan.packages:
        quantities = [0] * len(source.products)
        for item in package.items:
            quantities[indexes[item.source_product_id]] = item.quantity
        result.append(quantities)
    return result


def _poll_payload(
    target_id: str,
    evaluator: Callable[[str, str], Any],
    js_builder: Callable[[], str],
    timeout_seconds: float,
    sleeper: Callable[[float], None],
    monotonic: Callable[[], float],
) -> dict[str, Any] | None:
    deadline = monotonic() + timeout_seconds
    while True:
        payload = evaluator(target_id, js_builder())
        if isinstance(payload, dict) and payload.get("ok"):
            return payload
        if monotonic() >= deadline:
            return None
        sleeper(SPLIT_POLL_INTERVAL_SECONDS)


def _require_payload(payload: Any, code: str, message: str) -> dict[str, Any]:
    if not isinstance(payload, dict) or not payload.get("ok"):
        detail = payload.get("error") if isinstance(payload, dict) else ""
        raise AuditProbeError(code, f"{message}{f'：{detail}' if detail else ''}")
    return payload


def _finish_report(
    execution_id: str,
    started_at: str,
    target_system_order_id: str,
    source: SourceSnapshot,
    confirmation_reference_id: str,
    state: AuditExecutionState,
    steps: list[AuditStep],
    log_store: AuditExecutionLogStore | None,
    split_confirmation_clicked: bool = False,
    split_confirmation_attempted: bool = False,
    verified_ids: tuple[str, ...] = (),
    audit_attempted: bool = False,
) -> SplitOrderReport:
    report = SplitOrderReport(
        execution_id=execution_id,
        started_at=started_at,
        finished_at=_utc_now(),
        target_system_order_id=target_system_order_id,
        source_snapshot_id=source.snapshot_id,
        confirmation_reference_id=confirmation_reference_id,
        state=state,
        steps=tuple(steps),
        split_completed=bool(verified_ids),
        result_system_order_ids=verified_ids,
        audit_submission_attempted=audit_attempted,
        split_confirmation_attempted=split_confirmation_attempted,
        split_confirmation_clicked=split_confirmation_clicked,
    )
    if log_store is not None:
        try:
            log_store.append_payload(report.to_log_dict())
        except Exception:
            pass
    return report


def _operation_lock_path(log_store: AuditExecutionLogStore | None) -> Path:
    if log_store is not None:
        return log_store.path.with_name("audit-operation.lock")
    return Path("/tmp/order-review-audit-operation.lock")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
