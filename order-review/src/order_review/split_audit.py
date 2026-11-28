"""对已经逐包核实的系统单号执行一次普通审核。"""
import json

from .audit_runner import (
    AUDIT_MENU_TRIGGER_JS, CHECKBOX_VISIBLE_JS, ORDINARY_AUDIT_ITEM_JS, selection_model_helpers_js,
)


def split_page_helpers_js() -> str:
    return r"""
  function clean(value){ return String(value || '').replace(/\s+/g, ' ').trim(); }
  function visible(el){
    if (!el || !el.getBoundingClientRect) return false;
    var rect = el.getBoundingClientRect();
    var style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 &&
      style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
  }
  function systemOrderId(row){
    var values = Array.from(new Set([
      clean(row.getAttribute('uniqueid') || row.dataset.uniqueid),
      clean(row.getAttribute('sid') || row.dataset.sid)
    ].filter(Boolean)));
    return values.length === 1 ? values[0] : '';
  }
  function checked(row){
    return Array.from(row.querySelectorAll(
      'input.J_Checkbox[data-name="check_select_item"]'
    )).some(function(input){ return input.checked; });
  }
  function sequence(row){
    var values = String(row.innerText || row.textContent || '')
      .split(/\n+/).map(clean).filter(Boolean);
    var value = values.find(function(item){ return /^\d+$/.test(item); }) || '';
    return Number(value || 0);
  }
  function center(el){
    var rect = el.getBoundingClientRect();
    return JSON.stringify({
      ok:true,
      x:rect.left + rect.width / 2,
      y:rect.top + rect.height / 2
    });
  }
""" + selection_model_helpers_js()


# 最终确认在同一次页面执行中校验并触发，避免在两次 CDP 调用之间变更勾选。
_CONFIRM_TARGET = r"""
  if (!dialogs.length) return waiting('等候审核弹窗');
  if (dialogs.length !== 1) return fail('审核弹窗不唯一');
  const dialog = dialogs[0];
  const titles = [...dialog.querySelectorAll('.el-message-box__title')].filter(visible);
  if (titles.length !== 1 || clean(titles[0].innerText) !== '提示') return fail('审核弹窗标题不符');
  const radios = [...dialog.querySelectorAll('input[type="radio"]')].filter(
    input => input.closest('label.el-radio,[role=radio],label') && visible(input.closest('label.el-radio,[role=radio],label')));
  const list = radios.find(input => input.value === '1');
  const query = radios.find(input => input.value === '2');
  if (radios.length !== 2 || !list || !query || !list.checked || query.checked)
    return fail('审核弹窗没有唯一选择「处理列表页勾选的订单」');
  const listText = clean(list.closest('label.el-radio,[role=radio],label').innerText);
  if (!listText.includes('处理列表页勾选的订单') ||
      !clean(query.closest('label.el-radio,[role=radio],label').innerText).includes('处理查询结果中的订单'))
    return fail('审核弹窗处理范围文案无法确认');
  const count = listText.match(/已勾选\s*(\d+)\s*条订单/);
  if (!count || Number(count[1]) !== expected.length) return fail('审核弹窗条数与结果包数不符');
  const buttons = [...dialog.querySelectorAll('button')].filter(visible);
  const confirm = buttons.filter(el => clean(el.innerText) === '确定');
  const cancel = buttons.filter(el => clean(el.innerText) === '取消');
  if (confirm.length !== 1 || cancel.length !== 1 || confirm[0].disabled ||
      confirm[0].getAttribute('aria-disabled') === 'true' || !reachable(confirm[0]))
    return fail('审核确定按钮不可用');
"""

_RESULT = r"""
  const messages = [...document.querySelectorAll(
    '.el-message,.ivu-message-notice,.ant-message-notice,.toast,.toast-message,[role="status"],[role="alert"]'
  )].filter(visible).map(el => clean(el.innerText));
  if (messages.some(text => /失败|错误|异常|未成功/.test(text))) return fail('ERP 显示审核错误，请人工核对');
  if (dialogs.length || loading || !model) return waiting('等待列表完成审核刷新');
  const remaining = expected.filter(id => model.pageIds.includes(id) || rows.some(row => systemOrderId(row) === id));
  if (remaining.length) return waiting('仍在待审核列表：' + remaining.join('、'));
  if (previousOtherId && !model.pageIds.includes(previousOtherId)) return waiting('原页上的其他订单也已移出，无法确认当前列表范围');
  if (model.selectedIds.length || mounted.some(row => row.selected !== false)) return waiting('页面仍有勾选的订单');
  if (rows.some(row => !model.pageIds.includes(systemOrderId(row))) ||
      (model.pageIds.length && !rows.length)) return waiting('订单列表尚未稳定');
  return JSON.stringify({ok:true});
"""


def build_split_audit_js(stage, result_ids, page_url, time_origin, unaffected_id=""):
    if stage not in ("menu", "item", "dialog", "confirm", "result"):
        raise ValueError("未知的拆后审核步骤")
    preamble = f"""/* ORDER_REVIEW_SPLIT_AUDIT:{stage} */
(function(){{
  const expected = {json.dumps(result_ids)};
  const previousOtherId = {json.dumps(unaffected_id)};
  {split_page_helpers_js()}
  {CHECKBOX_VISIBLE_JS}
  function fail(error){{ return JSON.stringify({{ok:false,error:error}}); }}
  function waiting(error){{ return JSON.stringify({{ok:false,waiting:true,error:error}}); }}
  function reachable(el){{
    const rect = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(rect.left + rect.width/2, rect.top + rect.height/2));
  }}
  if (location.href !== {json.dumps(page_url)} || performance.timeOrigin !== {json.dumps(time_origin)} ||
      !location.hash.startsWith('#/trade/toaudit/') || !document.title.includes('快麦ERP--待审核订单') ||
      document.visibilityState !== 'visible') return fail('待审核页面或前台标签已变化');
  const model = readSelectionModel();
  const rows = [...document.querySelectorAll('.module-trade-list-item')].filter(visible);
  const mounted = rows.map(row => {{
    const boxes = [...row.querySelectorAll('input.J_Checkbox[data-name="check_select_item"]')].filter(checkboxVisible);
    return {{id:systemOrderId(row), selected:boxes.length === 1 ? boxes[0].checked : null}};
  }});
  const dialogs = [...document.querySelectorAll('[role="dialog"],.el-message-box__wrapper,.el-dialog__wrapper')]
    .filter(visible).filter(el => !el.parentElement?.closest('[role="dialog"],.el-dialog__wrapper,.el-message-box__wrapper'));
  const loading = [...document.querySelectorAll('.el-loading-mask,.ivu-spin-fix,.ant-spin-spinning,.loading-mask,.trade-loading,[aria-busy="true"]')].some(visible);
"""
    if stage == "result":
        return preamble + _RESULT + "})()"
    guard = """
  if (!model || expected.length < 2 || new Set(expected).size !== expected.length ||
      model.selectedIds.length !== expected.length ||
      !expected.every(id => model.selectedIds.includes(id) && model.pageIds.includes(id)))
    return fail('ERP 实际勾选清单与拆分结果系统单号不一致');
  if (!mounted.some(row => expected.includes(row.id)) ||
      new Set(mounted.map(row => row.id)).size !== mounted.length ||
      mounted.some(row => !row.id || row.selected !== expected.includes(row.id)))
    return fail('可见订单行与 ERP 勾选清单不一致');
  if (loading) return fail('待审核页面正在加载');
"""
    if stage in ("dialog", "confirm"):
        action = "return center(confirm[0]);" if stage == "dialog" else """
  const unaffectedId = model.pageIds.find(id => !expected.includes(id)) || '';
  confirm[0].click();
  return JSON.stringify({ok:true, unaffectedId});
"""
        return preamble + guard + _CONFIRM_TARGET + action + "})()"
    script = preamble + guard + "if (dialogs.length) return fail('打开审核菜单前发现其他弹窗');\n"
    if stage == "item":
        script += "if (![...document.querySelectorAll('.toolbar-sub_list')].some(visible)) return waiting('等候普通审核子菜单');\n"
    body = ORDINARY_AUDIT_ITEM_JS if stage == "item" else AUDIT_MENU_TRIGGER_JS
    action = "return center(el);" if stage == "menu" else "el.click(); return JSON.stringify({ok:true});"
    return script + "return ((center) => {" + body + """
  })(el => {
    if (!reachable(el)) return fail('审核控件被遮挡');
""" + action + "\n}); })()"



def run_split_audit_step(stage, ids, page_url, time_origin, *, target_id, evaluator, sleeper, monotonic, timeout, unaffected_id=""):
    """只重读尚未出现的界面。确定脚本仅在点击前返回 waiting，点击之后绝不重发。"""
    script = build_split_audit_js(stage, ids, page_url, time_origin, unaffected_id)
    deadline = monotonic() + timeout
    stable = 0
    while True:
        result = evaluator(target_id, script)
        if not isinstance(result, dict):
            raise RuntimeError("无法读取审核步骤结果")
        if result.get("ok"):
            stable += 1
            if stage != "result" or stable == 2:
                return result
        elif not result.get("waiting"):
            raise SplitAuditBlocked(result.get("error") or "审核条件不满足")
        else:
            stable = 0
        if monotonic() >= deadline:
            raise SplitAuditBlocked(result.get("error") or "审核结果未稳定")
        sleeper(0.2)


class SplitAuditBlocked(RuntimeError):
    """页面明确阻断了当前步骤。"""
