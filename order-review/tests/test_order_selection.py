import json
import shutil
import subprocess

import pytest

from order_review.audit_runner import (
    build_prepare_audit_menu_trigger_js,
    build_prepare_confirm_js,
    build_select_target_order_js,
)
from order_review.split_audit import build_split_audit_js, build_split_result_read_js
from order_review.split_runner import (
    build_prepare_mixed_split_item_js,
    build_prepare_secondary_confirm_js,
    build_prepare_split_menu_trigger_js,
)


TARGET = "SYSTEM-1"
OTHER = "SYSTEM-2"
JS_FIXTURE = r"""
const fs = require('node:fs');
const {code, setup} = JSON.parse(fs.readFileSync(0, 'utf8'));
const page = setup.page ?? ['SYSTEM-1', 'SYSTEM-2', 'SYSTEM-3'];
const [target, otherId] = page;
const proxy = {_tradeCollection:{id_list:page}, _selected_item_ids:[...setup.selected]};
const clicks = [];
Object.defineProperty(global, 'performance', {value:{timeOrigin:100}});
const auditConfirm = {...node(), innerText:'确定', contains: el => el === auditConfirm,
  click: () => clicks.push('audit-confirm')};
const dialog = {...node(), querySelectorAll:selector => {
  if (selector === '.el-message-box__title') return [{...node(), innerText:'提示'}];
  if (selector === 'button') return [auditConfirm,{...node(),innerText:'取消'}];
  if (selector.includes('radio')) return [
    {value:'1', checked:!setup.queryScope, closest:()=>({...node(),innerText:'处理列表页勾选的订单 已勾选 '+(setup.dialogCount ?? 2)+' 条订单'})},
    {value:'2', checked:!!setup.queryScope, closest:()=>({...node(),innerText:'处理查询结果中的订单'})},
  ];
  return [];
}};
let now = 0;
Date.now = () => now;
global.setTimeout = (callback, ms) => { now += ms; callback(); };
global.location = {hash:'#/trade/toaudit/test', href:'https://erp.test/#/trade/toaudit/test'};
global.getComputedStyle = element => ({display:'block',visibility:'visible',opacity:element.opacity ?? '1'});
function node(attrs={}){
  return {
    dataset:{}, getBoundingClientRect:()=>({width:10,height:10}),
    getAttribute:name=>attrs[name]??null, querySelectorAll:()=>[], disabled:false,
  };
}
function change(ids){
  proxy._selected_item_ids = ids;
  targetBox.checked = ids.includes(target);
}
const targetBox = {...node(), checked:setup.visibleChecked ?? setup.selected.includes(target)};
targetBox.click = () => {
  clicks.push('target');
  change([...proxy._selected_item_ids, target]);
};
const header = {...node(), checked:!!setup.all, indeterminate:false};
const hiddenHeader = {...node(), getBoundingClientRect:()=>({width:0,height:0})};
if (setup.decorated) {
  for (const checkbox of [targetBox, header, hiddenHeader]) {
    checkbox.opacity = '0';
    checkbox.parentElement = {...node(), matches: selector => selector === 'span.check'};
  }
}
header.click = () => {
  header.checked = !header.checked;
  clicks.push(header.checked?'all':'clear');
  if (header.checked) {
    if (!setup.failAll) change([...page]);
    if (setup.changePage) proxy._tradeCollection.id_list = [target, 'REPLACED'];
  } else {
    change(setup.failClear ? ['UNMOUNTED'] : []);
  }
};
const first = {...node({uniqueid:target, sid:target}), innerText:'1\n待审核'};
first.querySelectorAll = () => [targetBox];
const resultButton = {...node(), getBoundingClientRect:()=>({top:10,left:10,width:10,height:10}),
  contains: el => el === resultButton, click: () => clicks.push('expand-result')};
const scroller = {...node(), scrollTop:0, clientHeight:100,
  getBoundingClientRect:()=>({top:0,bottom:100,width:100,height:100})};
global.window = {innerHeight:100};
const resultRow = {...node({uniqueid:otherId,sid:otherId}),
  classList:{contains:()=>!setup.collapsed}};
const resultBox = {...node(), checked:setup.selected.includes(otherId)};
function resultGroup(group) {
  const left = {...node(), matches:()=>true, querySelectorAll: selector => {
    if (selector === '.sid-content-container' && !group.sourceSid) return [];
    const innerText = selector === '.sid-content-container' ?
      '系统单号：\n' + group.sourceSid + '\n复制' : '平台单号：\n' + group.tid + '\n主\n复制';
    return [{...node(), innerText}];
  }};
  const itemNodes = group.items.map(item => ({...node(),
    innerText: '主商家编码： NOT-THE-CODE\n商家编码：'+item.code+'\n平台ID（skuId）： product （'+item.sku+'）',
    querySelectorAll: selector => selector.includes('needNum') ? [{...node(), innerText:item.num}] : [],
  }));
  return {...node({'data-sid':'SYSTEM-2','data-tid':'NOT-THE-SOURCE'}), children:[left],
    querySelectorAll:selector => selector === '.item-snapshot-itemname' ? itemNodes : []};
}
resultRow.querySelectorAll = selector => {
  if (selector.includes('J_Checkbox')) return [resultBox];
  if (selector.includes('trigger_show_orders')) return [resultButton];
  if (selector === 'tr.order-temp') return setup.resultGroups.map(resultGroup);
  return [];
};
const footer = node();
if (!setup.missingModel) {
  footer.__vue__ = {$options:{methods:{refreshCheckedData(){}}}, proxy};
}
const footerCount = {...node(), innerText:'已勾选：订单数：' + (setup.footerCount || 0)};
function menuLink(text, y, attributes = {}) {
  const link = {...node(attributes), innerText:text};
  link.getBoundingClientRect = () => ({left:10,top:y,width:20,height:10});
  link.contains = element => element === link;
  return link;
}
const trigger = menuLink('订单拆分\uE687', 20);
const mixed = menuLink('混合拆分', 70, {'data-name':setup.mixedAction});
if (setup.menuClosed) mixed.opacity = '0';
const other = menuLink('重量拆分', 40, {'data-name':'trade_split_by_weight'});
trigger.parentElement = {
  querySelectorAll: () => setup.duplicateMixed ? [mixed, {...mixed}, other] : [other, mixed],
};
const taskbar = {
  ...node(),
  querySelectorAll: () => setup.duplicateTrigger ? [trigger, {...trigger}] : [trigger],
};
global.document = {
  title:'快麦ERP--待审核订单',
  visibilityState:'visible',
  elementFromPoint(x,y) {
    if (setup.resultGroups) return resultButton;
    if (setup.auditDialog) return auditConfirm;
    if (y === 25) return trigger;
    if (y === 75) return setup.coveredItem ? other : mixed;
    return null;
  },
  querySelectorAll(selector){
    if (setup.auditDialog && selector.startsWith('[role="dialog"]')) return [dialog];
    if (selector === '.module-trade-list-item')
      return setup.resultGroups && !setup.unmounted ? [first, resultRow] : [first];
    if (selector === '.module-trade-list.J_TradeList_Body') return [scroller];
    if (selector === '.trade-footer-bar-vue-wrap') return [footer];
    if (selector === '.module-trade-taskbar-inner.J_Taskbar' && setup.mixedAction) return [taskbar];
    if (selector.startsWith('#module-trade-list-header')) {
      if (setup.noHeader) return [];
      return setup.decorated ? [hiddenHeader, header] : [header];
    }
    if (selector === 'body *') return [footerCount];
    return [];
  },
};
(async () => {
  const result = JSON.parse(await eval(code));
  process.stdout.write(JSON.stringify({result, clicks, selected:proxy._selected_item_ids, scroll:scroller.scrollTop}));
})().catch(err => { console.error(err); process.exit(1); });
"""


def run_action(setup, code):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required to execute ERP selection JavaScript")
    result = subprocess.run(
        [node, "-e", JS_FIXTURE],
        input=json.dumps({"setup": setup, "code": code}),
        text=True,
        capture_output=True,
        check=True,
        timeout=5,
    )
    return json.loads(result.stdout)


def run_selection(setup, *, guard_footer=True):
    return run_action(setup, build_select_target_order_js(TARGET, guard_footer_multiple=guard_footer))


@pytest.mark.parametrize("case", ["read", "not_selected", "missing_source", "expand", "already_clicked", "unmounted"])
def test_split_reads_source_only_inside_the_expected_result_row(case):
    group = {"sourceSid": TARGET, "tid": "PLATFORM-1",
             "items": [{"code": "coffee", "sku": "1234", "num": "5"}]}
    setup = {"selected": [TARGET, OTHER], "resultGroups": [group]}
    if case == "not_selected":
        setup["selected"] = [TARGET, "SYSTEM-3"]
    if case == "missing_source":
        del group["sourceSid"]
    if case in ("expand", "already_clicked"):
        setup["collapsed"] = True
    if case == "unmounted":
        setup["unmounted"] = True
    report = run_action(setup, build_split_result_read_js(
        [TARGET, OTHER], OTHER, "https://erp.test/#/trade/toaudit/test", 100,
        expanded_once=case == "already_clicked",
    ))
    result = report["result"]
    assert report["selected"] == setup["selected"]
    assert report["clicks"] == (["expand-result"] if case == "expand" else [])
    if case == "read":
        assert result == {"ok": True, "resultId": OTHER,
                          "products": [{"sourceSid": TARGET, "tid": "PLATFORM-1", **group["items"][0]}]}
    elif case == "missing_source":
        assert result["ok"] is False and "缺少左侧" in result["error"]
    else:
        assert result["waiting"]
        assert report["scroll"] == (75 if case == "unmounted" else 0)


@pytest.mark.parametrize(("setup", "clicks", "mode"), [
    ({"selected": []}, ["target"], "selected"),
    ({"selected": [TARGET]}, [], "reused"),
    ({"selected": [OTHER]}, ["all", "clear", "target"], "reset"),
    ({"selected": [OTHER], "decorated": True}, ["all", "clear", "target"], "reset"),
    ({"selected": [TARGET, OTHER]}, ["all", "clear", "target"], "reset"),
    ({"selected": [], "visibleChecked": True}, ["all", "clear", "target"], "reset"),
    ({"selected": [TARGET, OTHER, "SYSTEM-3"], "all": True}, ["clear", "target"], "reset"),
])
def test_selection_establishes_exactly_one_target(setup, clicks, mode):
    report = run_selection(setup)
    assert report["clicks"] == clicks
    assert report["selected"] == [TARGET]
    assert report["result"]["selectionMode"] == mode
    assert report["result"]["selectedSystemOrderIds"] == [TARGET]


@pytest.mark.parametrize(("setup", "clicks", "error"), [
    ({"missingModel": True}, [], "SELECTION_SCOPE_UNAVAILABLE"),
    ({"noHeader": True}, [], "SELECT_ALL_NOT_READY"),
    ({"failAll": True}, ["all"], "SELECT_ALL_NOT_VERIFIED"),
    ({"changePage": True}, ["all"], "SELECT_ALL_NOT_VERIFIED"),
    ({"failClear": True}, ["all", "clear"], "CLEAR_SELECTION_NOT_VERIFIED"),
])
def test_selection_stops_at_first_unverified_step(setup, clicks, error):
    report = run_selection({"selected": [OTHER], **setup})
    assert report["clicks"] == clicks
    assert report["result"] == {"ok": False, "error": error}


def test_footer_history_remains_an_audit_only_guard_after_reset():
    setup = {"selected": [OTHER], "footerCount": 2}
    audit = run_selection(setup)
    split = run_selection(setup, guard_footer=False)
    assert audit["clicks"] == split["clicks"] == ["all", "clear", "target"]
    assert audit["result"] == {"ok": False, "error": "FOOTER_MULTIPLE_ORDERS"}
    assert split["result"]["selectedSystemOrderIds"] == [TARGET]


def test_audit_reestablishes_selection_when_only_target_disagrees_with_footer():
    setup = {"selected": [TARGET], "footerCount": 2}
    audit = run_selection(setup)
    split = run_selection(setup, guard_footer=False)
    assert audit["clicks"] == ["all", "clear", "target"]
    assert audit["result"] == {"ok": False, "error": "FOOTER_MULTIPLE_ORDERS"}
    assert split["clicks"] == []
    assert split["result"]["selectionMode"] == "reused"


@pytest.mark.parametrize("builder", [
    build_prepare_audit_menu_trigger_js,
    build_prepare_confirm_js,
    build_prepare_split_menu_trigger_js,
    build_prepare_secondary_confirm_js,
])
def test_execution_guard_rejects_new_unmounted_selection(builder):
    report = run_action({"selected": [TARGET, OTHER]}, builder(TARGET))
    assert report["result"] == {"ok": False, "error": "TARGET_SELECTION_CHANGED"}
    assert not report["clicks"]


@pytest.mark.parametrize("action_name", ["trade_split_by_mixed", "splitMixedOrders"])
def test_split_menu_uses_the_scoped_labels_regardless_of_action_name(action_name):
    setup = {"selected": [TARGET], "mixedAction": action_name}
    trigger = run_action({**setup, "menuClosed": True}, build_prepare_split_menu_trigger_js(TARGET))
    item = run_action(setup, build_prepare_mixed_split_item_js(TARGET))
    assert trigger["result"] == {"ok": True, "x": 20, "y": 25}
    assert item["result"] == {"ok": True, "x": 20, "y": 75}
    assert trigger["clicks"] == item["clicks"] == []


@pytest.mark.parametrize(("setup", "builder", "error"), [
    ({"duplicateTrigger": True}, build_prepare_split_menu_trigger_js, "TRIGGER_AMBIGUOUS"),
    ({"menuClosed": True}, build_prepare_mixed_split_item_js, "MIXED_ITEM_NOT_UNIQUE"),
    ({"duplicateMixed": True}, build_prepare_mixed_split_item_js, "MIXED_ITEM_NOT_UNIQUE"),
    ({"coveredItem": True}, build_prepare_mixed_split_item_js, "MIXED_ITEM_NOT_REACHABLE"),
])
def test_split_menu_rejects_ambiguous_hidden_or_covered_controls(setup, builder, error):
    report = run_action({"selected": [TARGET], "mixedAction": "trade_split_by_mixed", **setup}, builder(TARGET))
    assert report["result"] == {"ok": False, "error": error}
    assert not report["clicks"]

@pytest.mark.parametrize(("setup", "can_submit"), [
    ({}, True),
    ({"selected": [TARGET, "SYSTEM-3"]}, False),
    ({"selected": [TARGET, OTHER, "UNMOUNTED"]}, False),
    ({"missingModel": True}, False),
    ({"visibleChecked": False}, False),
    ({"dialogCount": 1}, False),
    ({"queryScope": True}, False),
])
def test_split_audit_confirms_only_matching_model_and_dialog(setup, can_submit):
    action = build_split_audit_js("confirm", [TARGET, OTHER], "https://erp.test/#/trade/toaudit/test", 100)
    reply = run_action({"selected": [TARGET, OTHER], "auditDialog": True, **setup}, action)
    assert reply["result"]["ok"] is can_submit
    assert reply["clicks"] == (["audit-confirm"] if can_submit else [])

def test_split_dialog_pointer_target_is_read_only_and_submission_rechecks_scope():
    args = [TARGET, OTHER], "https://erp.test/#/trade/toaudit/test", 100
    page = {"selected": [TARGET, OTHER], "auditDialog": True}
    point = run_action(page, build_split_audit_js("dialog", *args))
    assert point["result"]["ok"] and "x" in point["result"] and "y" in point["result"]
    assert point["clicks"] == []
    changed = run_action({**page, "selected": [TARGET, "SYSTEM-3"]}, build_split_audit_js("confirm", *args))
    assert not changed["result"]["ok"] and changed["clicks"] == []
