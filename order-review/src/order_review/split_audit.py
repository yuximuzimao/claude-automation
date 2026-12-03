"""读取 ERP 拆分结果行，逐包核实后执行一次普通审核。"""
from collections import Counter
import json
import re

from .audit_runner import (
    AUDIT_MENU_TRIGGER_JS, CHECKBOX_VISIBLE_JS, ORDINARY_AUDIT_ITEM_JS, selection_model_helpers_js,
)
from .split_response import SplitEvidenceError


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


def _page_scope_js(result_ids, page_url, time_origin):
    return f"""
  const expected = {json.dumps(result_ids)};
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
  const exactSelection = model && new Set(expected).size === expected.length &&
    model.selectedIds.length === expected.length &&
    expected.every(id => model.selectedIds.includes(id) && model.pageIds.includes(id));
  const mountedMatchesSelection = new Set(mounted.map(row => row.id)).size === mounted.length &&
    mounted.every(row => row.id && row.selected === expected.includes(row.id));
"""


_READ_RESULT_ORDER = r"""
  if (loading || dialogs.length) return waiting('等待拆分弹窗关闭和列表加载结束');
  if (!exactSelection) return waiting('待审核列表尚未只勾选本次全部结果单');
  if (!mountedMatchesSelection) return waiting('可见订单行与 ERP 勾选清单不一致');

  const row = rows.find(row => systemOrderId(row) === resultId);
  const expanded = row?.classList.contains('module-trade-list-item-open');
  const visibleWithin = (root, selector) => [...root.querySelectorAll(selector)].filter(visible);
  if (!row || !expanded) {
    if (expandedOnce) return waiting('等待目标结果单展开并加载明细');
    const scrollers = visibleWithin(document, '.module-trade-list.J_TradeList_Body');
    if (scrollers.length !== 1) return fail('无法唯一定位待审核列表滚动区域');
    const scroller = scrollers[0];
    if (!row) {
      const mountedIndexes = rows.map(row => model.pageIds.indexOf(systemOrderId(row)));
      if (!mountedIndexes.length || mountedIndexes.includes(-1)) return waiting('等待待审核列表挂载');
      const targetIndex = model.pageIds.indexOf(resultId);
      const direction = targetIndex > Math.max(...mountedIndexes) ? 1 :
        targetIndex < Math.min(...mountedIndexes) ? -1 : 0;
      if (direction) scroller.scrollTop += direction * Math.max(1, scroller.clientHeight * 0.75);
      return waiting('等待目标结果单滚入列表');
    }

    const buttons = visibleWithin(row, '.trade-plus .trade-expand [data-name="trigger_show_orders"]');
    if (buttons.length !== 1) return fail('目标结果单的展开按钮不唯一');
    const button = buttons[0];
    const rect = button.getBoundingClientRect();
    const y = rect.top + rect.height / 2;
    const viewport = scroller.getBoundingClientRect();
    const top = Math.max(0, viewport.top);
    const bottom = Math.min(window.innerHeight, viewport.bottom);
    if (y <= top || y >= bottom) {
      scroller.scrollTop += y - (top + bottom) / 2;
      return waiting('等待目标结果单展开按钮滚入视口');
    }
    if (!reachable(button)) return fail('目标结果单的展开按钮被遮挡');
    button.click();
    return JSON.stringify({waiting:true, expanded:true, error:'等待目标结果单展开并加载明细'});
  }

  function labelValue(root, selector, pattern) {
    const nodes = visibleWithin(root, selector);
    return nodes.length === 1 ? nodes[0].innerText.match(pattern)?.[1] : undefined;
  }
  const groups = visibleWithin(row, 'tr.order-temp');
  if (!groups.length) return waiting('等待目标结果单商品明细');
  const products = [];
  for (const [index, group] of groups.entries()) {
    const left = [...group.children].filter(el => el.matches('td.order-colum.ft-center') && visible(el));
    if (left.length !== 1) return fail('明细第 ' + (index + 1) + ' 组缺少唯一的左侧来源栏');
    const sourceSid = labelValue(left[0], '.sid-content-container', /^系统单号[：:]\s*([A-Za-z0-9_-]+)\s*$/m);
    const tid = labelValue(left[0], '.tid-content-container', /^平台单号[：:]\s*([A-Za-z0-9_-]+)\s*$/m);
    if (!sourceSid || !tid) return fail('明细第 ' + (index + 1) + ' 组缺少左侧系统单号或平台单号');
    const items = visibleWithin(group, '.item-snapshot-itemname');
    if (!items.length) return waiting('等待平台子单 ' + tid + ' 的商品明细');
    for (const [itemIndex, item] of items.entries()) {
      const quantities = visibleWithin(item, '.module-trade-list-item-price .needNum');
      const num = quantities.length === 1 ? clean(quantities[0].innerText) : '';
      const codes = [...item.innerText.matchAll(/^\s*商家编码[：:][ \t]*([^\s]+)[ \t]*$/gm)];
      const skus = [...item.innerText.matchAll(/^\s*平台ID\s*[（(]\s*sku\s*id\s*[）)]\s*[：:][^\n]*[（(]\s*([A-Za-z0-9_-]+)\s*[）)]\s*$/gim)];
      if (codes.length !== 1 || skus.length !== 1 || !/^[1-9]\d*$/.test(num))
        return fail('平台子单 ' + tid + ' 第 ' + (itemIndex + 1) + ' 个商品缺少唯一的编码、SKU 或件数');
      products.push({sourceSid, tid, code:codes[0][1], sku:skus[0][1], num});
    }
  }
  return JSON.stringify({ok:true, resultId, products});
"""


def build_split_result_read_js(result_ids, result_id, page_url, time_origin, *, expanded_once=False):
    return f"""/* ORDER_REVIEW_SPLIT_RESULT_DETAILS */
(function(){{
  const resultId = {json.dumps(result_id)};
  const expandedOnce = {json.dumps(expanded_once)};
  {_page_scope_js(result_ids, page_url, time_origin)}
  {_READ_RESULT_ORDER}
}})()"""


def read_split_result_packages(ids, page_url, time_origin, *, target_id, evaluator, sleeper, monotonic, timeout):
    packages = {}
    for sid in ids:
        deadline = monotonic() + timeout
        expanded_once = False
        previous_products = None
        while True:
            result = evaluator(target_id, build_split_result_read_js(
                ids, sid, page_url, time_origin, expanded_once=expanded_once,
            ))
            if not isinstance(result, dict):
                raise SplitEvidenceError(f"结果单 {sid} 未返回可识别的页面明细")
            if result.get("ok") and result.get("resultId") == sid:
                products = result.get("products")
                if isinstance(products, list) and products and products == previous_products:
                    packages[sid] = products
                    break
                previous_products = products
            elif result.get("waiting"):
                expanded_once = expanded_once or result.get("expanded") is True
                previous_products = None
            else:
                detail = result.get("error") or "读回的结果单号与预期不符"
                raise SplitEvidenceError(f"结果单 {sid} {detail}")
            if monotonic() >= deadline:
                detail = result.get("error") or "商品明细未稳定"
                raise SplitEvidenceError(f"结果单 {sid} {detail}")
            sleeper(0.2)
    return packages


def _source_label(lines, label):
    values = []
    for index, line in enumerate(lines):
        match = re.fullmatch(rf"{label}[：:]\s*(.*)", line.strip())
        if match:
            values.append(match[1] or (lines[index + 1].strip() if index + 1 < len(lines) else ""))
    if len(values) == 1 and re.fullmatch(r"[A-Za-z0-9_-]+", values[0]):
        return values[0]
    return ""


def split_source_product_keys(source):
    """以拆前展开明细各组的左侧来源为准。"""
    keys = {}
    total = Counter()
    for product in source.products:
        lines = product.details.get("detailLines", [])
        source_sid = _source_label(lines, "系统单号")
        tid = _source_label(lines, "平台单号")
        if not source_sid or not tid or tid != product.platform_order_number:
            raise SplitEvidenceError(f"拆前商品 {product.display_name} 无法核实左侧系统单号或平台单号")
        if not product.merchant_code or not product.platform_sku_id:
            raise SplitEvidenceError(f"拆前商品 {product.display_name} 缺少商品编码或平台 SKU")
        key = (source_sid, tid, product.merchant_code, product.platform_sku_id)
        keys[product.source_product_id] = key
        total[key] += product.quantity
    return keys, total


def build_split_package_expectations(source, plan):
    keys, total = split_source_product_keys(source)
    packages = []
    for package in plan.packages:
        counts = Counter()
        for item in package.items:
            counts[keys[item.source_product_id]] += item.quantity
        packages.append(counts)
    return total, packages


def verify_split_result_contents(original, expected, results, *, original_sid, result_ids):
    """逐一核对回执单号、包裹内容及原单来源数量。"""
    remaining_result_ids = set(result_ids)
    if len(remaining_result_ids) != len(result_ids) or original_sid not in remaining_result_ids:
        raise SplitEvidenceError("结果单号清单重复或缺少原单保留号")
    new_result_ids = remaining_result_ids - {original_sid}
    original_keys_by_product = {}
    for key in original:
        original_keys_by_product.setdefault(key[1:], []).append(key)

    unmatched = list(enumerate(expected, 1))
    total = Counter()
    for sid, products in results.items():
        if sid not in remaining_result_ids:
            raise SplitEvidenceError(f"结果单 {sid} 不在本次剩余待核验清单中")
        actual = Counter()
        for product in products:
            fields = ("sourceSid", "tid", "code", "sku", "num")
            if not isinstance(product, dict) or any(
                not isinstance(product.get(field), str) or not product[field].strip() for field in fields
            ) or not re.fullmatch(r"[1-9][0-9]*", product["num"]):
                raise SplitEvidenceError(f"结果单 {sid} 缺少有效的实际商品明细")
            key = tuple(product[field] for field in fields[:-1])
            # ERP 可能在新增单的明细左栏填写该结果单自己的单号。
            if sid in new_result_ids and key[0] == sid:
                candidates = original_keys_by_product.get(key[1:], ())
                if len(candidates) > 1:
                    raise SplitEvidenceError(
                        f"结果单 {sid} 的平台单 {key[1]} / {key[2]} / SKU {key[3]} 无法唯一追溯到原单来源"
                    )
                if candidates:
                    key = candidates[0]
            actual[key] += int(product["num"])
        match = next((entry for entry in unmatched if entry[1] == actual), None)
        if match is None:
            if not unmatched:
                raise SplitEvidenceError(f"结果单 {sid} 没有可对应的方案包裹")
            index, nearest = min(unmatched, key=lambda entry: sum((entry[1] - actual).values()) +
                                 sum((actual - entry[1]).values()))
            differences = "、".join(
                f"来源系统单 {key[0]} / 平台单 {key[1]} / {key[2]} / SKU {key[3]}："
                f"预期 {nearest[key]} 件，实际 {actual[key]} 件"
                for key in sorted(nearest.keys() | actual.keys()) if nearest[key] != actual[key]
            )
            raise SplitEvidenceError(f"结果单 {sid} 分包与方案不符（最接近包裹 {index}）：{differences}")
        remaining_result_ids.remove(sid)
        unmatched.remove(match)
        total.update(actual)
    if remaining_result_ids or unmatched or total != original:
        raise SplitEvidenceError("拆后结果未覆盖全部回执单号和方案包裹，或来源商品数量不守恒")


def build_split_audit_js(stage, result_ids, page_url, time_origin, unaffected_id=""):
    if stage not in ("menu", "item", "dialog", "confirm", "result"):
        raise ValueError("未知的拆后审核步骤")
    preamble = f"""/* ORDER_REVIEW_SPLIT_AUDIT:{stage} */
(function(){{
  const previousOtherId = {json.dumps(unaffected_id)};
  {_page_scope_js(result_ids, page_url, time_origin)}
"""
    if stage == "result":
        return preamble + _RESULT + "})()"
    guard = """
  if (expected.length < 2 || !exactSelection)
    return fail('ERP 实际勾选清单与拆分结果系统单号不一致');
  if (!mountedMatchesSelection || !mounted.some(row => expected.includes(row.id)))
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
