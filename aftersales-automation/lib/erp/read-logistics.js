'use strict';
/**
 * WHAT: ERP 订单物流读取（逐行或全部）
 * WHERE: collect.js 物流采集 → CLI erp-logistics/erp-logistics-all → 此模块
 * WHY: ERP 物流是判断发货状态和物流进度的唯一权威数据源
 * ENTRY: cli.js: erp-logistics / erp-logistics-all 命令
 */
const cdp = require('../cdp');
const { sleep, waitFor } = require('../wait');
const { ok, fail } = require('../result');
const { checkLogin, recoverLogin } = require('./navigate');
const { readErpOrderRow, VISIBLE_ORDER_ROWS_JS } = require('./search');

function makeFindRowJS(rowIndex, expectedRow) {
  const rows = VISIBLE_ORDER_ROWS_JS;
  if (!expectedRow) return `${rows}[${rowIndex}]`;
  const { sid, platformOrderIds, status, trackings } = expectedRow;
  return `(function(){
    var expected = ${JSON.stringify({ sid, platformOrderIds, status, trackings })};
    var matches = ${rows}.filter(row => row.getAttribute('sid') === expected.sid);
    if (matches.length !== 1) return null;
    var actual = (${readErpOrderRow.toString()})(matches[0]);
    if (actual.isReshipment || actual.status !== expected.status
      || JSON.stringify(actual.platformOrderIds) !== JSON.stringify(expected.platformOrderIds)
      || JSON.stringify(actual.trackings) !== JSON.stringify(expected.trackings)) return null;
    return matches[0];
  })()`;
}

// 展开订单行并打开 show_detail_dialog 读物流
function makeOpenDialogJS(rowIndex, expectedRow) {
  return `(function(){
    var row = ${makeFindRowJS(rowIndex, expectedRow)};
    if (!row) return JSON.stringify({error:'订单行不存在，或原单信息已变化'});
    // 展开（如果未展开）
    var isExpanded = !!row.querySelector('.module-trade-list-item-row2');
    if (!isExpanded) {
      var trigger = Array.from(row.querySelectorAll('.J_Trigger_Show_Orders')).find(function(el){
        var rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      });
      if (trigger) trigger.click();
    }
    return JSON.stringify({expanded: isExpanded, rowText: row.innerText.substring(0, 100)});
  })()`;
}

function makeClickDetailJS(rowIndex, expectedRow) {
  return `(function(){
    var row = ${makeFindRowJS(rowIndex, expectedRow)};
    if (!row) return JSON.stringify({error:'订单行不存在，或原单信息已变化'});
    var expectedSid = ${JSON.stringify(expectedRow?.sid || "")};
    var selector = 'a[data-name=show_detail_dialog]' + (expectedSid ? '' : '[data-sid]');
    var link = Array.from(row.querySelectorAll(selector)).find(function(el){
      var rect = el.getBoundingClientRect();
      var sid = el.getAttribute('data-sid') || el.innerText.trim();
      return rect.width > 0 && rect.height > 0
        && (!expectedSid || sid === expectedSid);
    });
    if (!link) return JSON.stringify({error:'show_detail_dialog 链接未找到'});
    link.click();
    return JSON.stringify({clicked: true, sid: link.getAttribute('data-sid')});
  })()`;
}

const READ_LOGISTICS_JS = `(function(){
  // 找最后一个可见的 trade-detail-dialog
  var wrappers = Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog')).filter(function(d){
    return d.getBoundingClientRect().width > 0;
  });
  if (!wrappers.length) return JSON.stringify({error:'订单详情弹窗未打开'});
  var dialog = wrappers[wrappers.length - 1];

  // 运单号：从 .list-title「运单号:」的相邻 span 读取
  var trackingEl = Array.from(dialog.querySelectorAll('.list-title')).find(function(el){
    return el.innerText.trim() === '运单号:';
  });
  var tracking = (trackingEl && trackingEl.nextElementSibling) ? trackingEl.nextElementSibling.innerText.trim() : '';

  // 物流追踪文本：找含「物流信息」h3 的 .box 容器
  var logBox = Array.from(dialog.querySelectorAll('.box')).find(function(b){
    var h3 = b.querySelector('h3.sub-title');
    return h3 && h3.innerText.includes('物流信息');
  });
  var logisticsText = logBox ? logBox.innerText.substring(0, 3000) : '';

  return JSON.stringify({
    tracking: tracking,
    logisticsText: logisticsText
  });
})()`;

const CLOSE_DETAIL_JS = `(function(){
  // 关闭最顶层的 trade-detail-dialog（Element UI，关闭按钮 class=el-dialog__closeBtn）
  var wrappers = Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog')).filter(function(e){
    return e.getBoundingClientRect().width > 0;
  });
  if (!wrappers.length) return 'none';
  var last = wrappers[wrappers.length - 1];
  var btn = last.querySelector('.el-dialog__closeBtn');
  if (btn) { btn.click(); return 'closed'; }
  return 'btn not found';
})()`;

// 检测还剩多少层 trade-detail-dialog
const DIALOG_COUNT_JS = `Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog')).filter(function(e){
  return e.getBoundingClientRect().width > 0;
}).length`;

async function readErpLogistics(targetId, rowIndex, expectedRow) {
  let opened = false;
  async function closeDialogs() {
    for (let i = 0; i < 16; i++) {
      const count = await cdp.eval(targetId, DIALOG_COUNT_JS);
      if (!count) return;
      await cdp.eval(targetId, CLOSE_DETAIL_JS);
      await sleep(500);
    }
    if (expectedRow && await cdp.eval(targetId, DIALOG_COUNT_JS)) {
      throw new Error('原单物流详情弹窗未关闭');
    }
  }
  try {
    // 登录检查 + 自动恢复
    const loginStatus = await checkLogin(targetId);
    if (!loginStatus.loggedIn) {
      await recoverLogin(targetId);
    }
    // 展开行
    const expand = await cdp.eval(targetId, makeOpenDialogJS(rowIndex, expectedRow));
    if (expand.error) throw new Error(expand.error);
    if (!expand.expanded) await sleep(2000); // 等待展开动画

    // 打开订单详情弹窗
    if (expectedRow && await cdp.eval(targetId, DIALOG_COUNT_JS)) {
      throw new Error('页面已有物流详情弹窗，无法核实原单');
    }
    // 点击响应丢失时，浏览器可能已经打开了详情。
    opened = Boolean(expectedRow);
    const click = await cdp.eval(targetId, makeClickDetailJS(rowIndex, expectedRow));
    if (click.error) throw new Error(click.error);
    opened = true;

    // 先等 1.5s，确保弹窗 DOM 开始渲染再进入轮询（防止 waitFor 在骨架出现前就检测）
    await sleep(1500);

    // 等待物流框（含「物流信息」h3 的 .box）实际有内容（最多 15s）
    // 关键：h3.sub-title 存在只代表骨架渲染；必须等物流框文本超过标题本身（>20字）才说明异步内容已填充
    await waitFor(
      async () => {
        const r = await cdp.eval(targetId, `(function(){
          var w = Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog')).filter(function(d){ return d.getBoundingClientRect().width > 0; });
          if (!w.length) return false;
          var last = w[w.length-1];
          var text = last.innerText || '';
          // 还在加载中（纯骨架）
          if (text.includes('加载中') || (text.includes('暂无数据') && text.length < 300)) return false;
          // 找物流信息框
          var logBox = Array.from(last.querySelectorAll('.box')).find(function(b){
            var h3 = b.querySelector('h3.sub-title');
            return h3 && h3.innerText.includes('物流信息');
          });
          if (!logBox) return false; // 物流框还未渲染
          // 物流框文本必须超过 h3 标题本身（说明异步内容已填充，无论有无实际物流）
          return (logBox.innerText || '').length > 20;
        })()`);
        return r === true;
      },
      { timeoutMs: 15000, intervalMs: 800, label: '等待订单详情弹窗内容加载' }
    );

    // 至少驻留 3s（确保内容稳定，避免 DOM 还在更新就被读走）
    await sleep(3000);

    // 读物流
    const log = await cdp.eval(targetId, READ_LOGISTICS_JS);
    if (log.error) throw new Error(log.error);

    // 关闭弹窗后再交付已复核的物流证据。
    opened = false;
    await closeDialogs();
    if (expectedRow && (expectedRow.trackings.length
      ? !expectedRow.trackings.includes(log.tracking)
      : Boolean(log.tracking))) {
      throw new Error('物流详情运单号与原单行不一致');
    }

    return ok({ rowIndex, tracking: log.tracking, logisticsText: log.logisticsText });
  } catch (e) {
    if (expectedRow && opened) {
      try { await closeDialogs(); } catch (closeError) {
        return fail(new Error(`${e.message}；${closeError.message}`));
      }
    }
    return fail(e);
  }
}

// 读取所有行的物流信息（遍历每行展开→详情→读物流→关闭）
async function readAllErpLogistics(targetId, originalRows) {
  try {
    // 登录检查
    const loginStatus = await checkLogin(targetId);
    if (!loginStatus.loggedIn) await recoverLogin(targetId);

    if (originalRows) {
      const ids = originalRows.map(row => row.sid);
      if (ids.some(id => !id) || new Set(ids).size !== ids.length) {
        return fail(new Error('无法按唯一系统单号定位原单行'));
      }
      const results = [];
      for (const [index, row] of originalRows.entries()) {
        const result = await readErpLogistics(targetId, index, row);
        if (!result.success) return result;
        results.push(result.data);
      }
      return ok({ results });
    }

    // 获取总行数
    const rowCount = await cdp.eval(targetId, `${VISIBLE_ORDER_ROWS_JS}.length`);
    if (!rowCount || rowCount === 0) return ok({ results: [], note: '无ERP行' });

    const results = [];
    // 从后往前读取：打开/关闭某一行详情后，ERP 列表 DOM 可能收缩，
    // 高位索引会消失；逆序读取可保证剩余低位索引继续有效。
    for (let i = rowCount - 1; i >= 0; i--) {
      try {
        const r = await readErpLogistics(targetId, i);
        if (r.success) {
          results.push(r.data);
        } else {
          results.push({ rowIndex: i, error: r.error });
        }
      } catch (e) {
        results.push({ rowIndex: i, error: e.message });
      }
    }
    return ok({ results });
  } catch (e) {
    return fail(e);
  }
}

module.exports = { readErpLogistics, readAllErpLogistics, makeOpenDialogJS, makeClickDetailJS };
