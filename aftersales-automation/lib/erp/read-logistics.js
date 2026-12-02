'use strict';
/**
 * WHAT: ERP 订单物流读取（逐行或全部）
 * WHERE: collect.js 物流采集 → CLI erp-logistics/erp-logistics-all → 此模块
 * WHY: ERP 物流是判断发货状态和物流进度的唯一权威数据源
 * ENTRY: cli.js: erp-logistics / erp-logistics-all 命令
 */
const cdp = require('../cdp');
const { sleep, waitFor, waitAbortable, assertNotAborted } = require('../wait');
const { ok, fail } = require('../result');
const { checkLogin, recoverLogin } = require('./navigate');
const { readErpOrderRow, VISIBLE_ORDER_ROWS_JS } = require('./search');

const READ_VISIBLE_ROWS_JS = `${VISIBLE_ORDER_ROWS_JS}.map(${readErpOrderRow.toString()})`;

function makeClickDetailJS(expectedRow, expandIfMissing = false, includeShipmentItems = false) {
  const { sid, platformOrderIds, status, trackings, isReshipment = false } = expectedRow;
  return `(function(){
    const expected = ${JSON.stringify({ sid, platformOrderIds, status, trackings, isReshipment })};
    const matches = ${VISIBLE_ORDER_ROWS_JS}.filter(row => row.getAttribute('sid') === expected.sid);
    if (!expected.sid || matches.length !== 1) return { error: '无法按唯一系统单号定位订单行' };
    const row = matches[0];
    const actual = (${readErpOrderRow.toString()})(row);
    if (actual.isReshipment !== expected.isReshipment || actual.status !== expected.status
      || JSON.stringify(actual.platformOrderIds) !== JSON.stringify(expected.platformOrderIds)
      || JSON.stringify(actual.trackings) !== JSON.stringify(expected.trackings)) {
      return { error: '原单信息已变化' };
    }
    const visible = el => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };
    const links = Array.from(row.querySelectorAll('a[data-name=show_detail_dialog]')).filter(visible);
    const byText = links.filter(el => el.innerText.trim() === expected.sid);
    const bySid = links.filter(el => el.getAttribute('data-sid') === expected.sid);
    // 短单号也能指向详情，只认该行短单号列实际显示的别名。
    // 短单号单元格还包含日志、数量和状态，只读取其中真正的详情链接文字。
    const shortIds = Array.from(row.querySelectorAll('.trade-cell.trade-shortId'))
      .filter(visible)
      .flatMap(cell => Array.from(cell.querySelectorAll('a[data-name=show_detail_dialog]'))
        .filter(visible).map(link => link.innerText.trim()).filter(Boolean));
    const otherNumber = bySid.some(el => {
      const text = el.innerText.trim();
      return /^\\d+$/.test(text) && text !== expected.sid && !shortIds.includes(text);
    });
    if (otherNumber || byText.some(el => el.getAttribute('data-sid') && el.getAttribute('data-sid') !== expected.sid)) {
      return { error: '订单详情入口的文字与系统单号属性不一致' };
    }
    const link = byText[0] || bySid[0];
    const expanded = Array.from(row.querySelectorAll('.module-trade-list-item-row2')).some(visible);
    if (${expandIfMissing} && !expanded && (!link || ${includeShipmentItems})) {
      const trigger = Array.from(row.querySelectorAll('.J_Trigger_Show_Orders')).find(visible);
      if (trigger) {
        trigger.click();
        return { waiting: true };
      }
    }
    if (link) {
      link.click();
      return { clicked: true };
    }
    return { waiting: true };
  })()`;
}

function readShipmentItems(row) {
  const visible = el => {
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const getText = (root, selector) => {
    const matches = Array.from(root.querySelectorAll(selector)).filter(visible);
    return matches.length === 1 ? matches[0].innerText.trim() : '';
  };
  const total = getText(row, '.trade-cell.trade-num').match(/^(\d+)\s*\(\s*\d+\s*种\s*\)$/);
  const items = Array.from(row.querySelectorAll('.J_Orders_List .item-snapshot-itemname')).filter(visible).map(el => ({
    name: getText(el, '.product-name > a'),
    specCode: getText(el, '.seller-code').match(/^商家编码[：:]\s*(\S+)$/)?.[1] || '',
    qty: Number(getText(el, '.list-order-num .needNum')),
  }));
  if (!total || !items.length || items.some(item => !item.name || !item.specCode || !Number.isSafeInteger(item.qty) || item.qty <= 0)
      || items.reduce((sum, item) => sum + item.qty, 0) !== Number(total[1])) return null;
  return items;
}

function makeReadShipmentItemsJS(sid, tracking) {
  return `(function(){
    const matches = ${VISIBLE_ORDER_ROWS_JS}.filter(row => row.getAttribute('sid') === ${JSON.stringify(sid)});
    if (matches.length !== 1) return null;
    const row = matches[0];
    const actual = (${readErpOrderRow.toString()})(row);
    if (actual.isReshipment || actual.trackings.length !== 1 || actual.tracking !== ${JSON.stringify(tracking)}) return null;
    return (${readShipmentItems.toString()})(row);
  })()`;
}

const VISIBLE_DETAIL_DIALOGS_JS = `Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog'))
  .filter(el => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0)`;
const DIALOG_COUNT_JS = `${VISIBLE_DETAIL_DIALOGS_JS}.length`;

const READ_LOGISTICS_JS = `(function(){
  const dialogs = ${VISIBLE_DETAIL_DIALOGS_JS};
  if (dialogs.length > 1) return { error: '多个可见物流详情弹窗，无法确定原单' };
  if (!dialogs.length) return null;
  const dialog = dialogs[0];
  const visible = el => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0;
  const label = Array.from(dialog.querySelectorAll('.list-title'))
    .find(el => visible(el) && /^运单号[：:]$/.test(el.innerText.trim()));
  const box = Array.from(dialog.querySelectorAll('.box')).find(el => visible(el)
    && Array.from(el.querySelectorAll('h3.sub-title')).some(h => visible(h) && h.innerText.includes('物流信息')));
  if (!label || !box || dialog.innerText.includes('加载中')) return null;
  const text = box.innerText;
  const empty = /^\\s*暂无物流信息\\s*$/m.test(text);
  const hasEvent = /^\\s*\\d{4}[-/]\\d{1,2}[-/]\\d{1,2}[^\\n]*\\n\\s*\\S/m.test(text);
  if (!empty && !hasEvent) return null;
  return { tracking: (label.nextElementSibling?.innerText || '').trim(), logisticsText: text.substring(0, 3000) };
})()`;

const CLOSE_DETAIL_JS = `(function(){
  const dialogs = ${VISIBLE_DETAIL_DIALOGS_JS};
  if (!dialogs.length) return { absent: true };
  if (dialogs.length !== 1) return { error: '多个可见物流详情弹窗，无法确定归属，已保留现场' };
  const btn = Array.from(dialogs[0].querySelectorAll('button.el-dialog__closeBtn, button.el-dialog__headerbtn[aria-label="Close"]'))
    .find(el => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0);
  if (!btn) return { error: '原单物流详情弹窗缺少可见关闭按钮' };
  btn.click();
  return { clicked: true };
})()`;

async function closeOrderDetail(targetId) {
  const result = await cdp.eval(targetId, CLOSE_DETAIL_JS);
  if (result?.absent) return;
  if (!result?.clicked) throw new Error(result?.error || '关闭原单详情未得到确认');
  // 后台标签页可能暂停 Element UI 离场动画。只唤醒仍在关闭的本标签，不重复点击。
  await sleep(500);
  if (await cdp.eval(targetId, `document.hidden && ${DIALOG_COUNT_JS} > 0`)) {
    await cdp.activateTarget(targetId);
  }
  await waitFor(async () => (await cdp.eval(targetId, DIALOG_COUNT_JS)) === 0,
    { timeoutMs: 8000, intervalMs: 400, label: '等待原单物流详情弹窗关闭' });
}

async function readErpLogistics(targetId, rowIndex, expectedRow, abortSignal, includeShipmentItems = false) {
  let mayHaveOpened = false;
  let trackingMismatch = false;
  try {
    assertNotAborted(abortSignal);
    const loginStatus = await checkLogin(targetId);
    assertNotAborted(abortSignal);
    if (!loginStatus.loggedIn) await recoverLogin(targetId);
    const row = expectedRow || (await cdp.eval(targetId, READ_VISIBLE_ROWS_JS))[rowIndex];
    if (!row?.sid) throw new Error('订单行不存在或缺少系统单号');
    if (await cdp.eval(targetId, DIALOG_COUNT_JS)) throw new Error('页面已有物流详情弹窗，无法核实原单');
    const readItems = includeShipmentItems && row.trackings.length === 1 && !row.isReshipment;

    let expandIfMissing = true;
    await waitFor(async () => {
      assertNotAborted(abortSignal);
      mayHaveOpened = true; // 点击响应丢失时也要确认弹窗收起。
      const result = await cdp.eval(targetId, makeClickDetailJS(row, expandIfMissing, readItems));
      expandIfMissing = false;
      if (result?.waiting || result?.error) mayHaveOpened = false;
      if (result?.waiting) return false;
      if (!result?.clicked) throw new Error(result?.error || '点击订单详情入口未得到确认');
      return true;
    }, { timeoutMs: 6000, intervalMs: 400, label: `未找到系统单号 ${row.sid} 的可见详情入口` });

    const waitForLog = () => waitFor(async () => {
      assertNotAborted(abortSignal);
      const log = await cdp.eval(targetId, READ_LOGISTICS_JS);
      if (log?.error) throw new Error(log.error);
      return log;
    }, { timeoutMs: 15000, intervalMs: 800, label: '等待物流轨迹或明确的暂无物流信息' });
    await waitAbortable(1500, abortSignal);
    await waitForLog();
    await waitAbortable(3000, abortSignal);
    const log = await waitForLog();
    if (row.trackings.length ? !row.trackings.includes(log.tracking) : Boolean(log.tracking)) {
      trackingMismatch = true;
      throw new Error('物流详情运单号与原单行不一致');
    }
    const shipmentItems = readItems ? await cdp.eval(targetId, makeReadShipmentItemsJS(row.sid, log.tracking)) : null;
    mayHaveOpened = false;
    await closeOrderDetail(targetId);
    return ok({ rowIndex, ...log, ...(shipmentItems ? { sid: row.sid, shipmentItems } : {}) });
  } catch (error) {
    if (mayHaveOpened) {
      try { await closeOrderDetail(targetId); } catch (closeError) {
        error.message += `；${closeError.message}`;
      }
    }
    if (error.name === 'AbortError') throw error;
    return trackingMismatch ? { ...fail(error), trackingMismatch: true } : fail(error);
  }
}

async function readAllErpLogistics(targetId, expectedRows, { requireAllRows = Boolean(expectedRows), abortSignal, includeShipmentItems = false } = {}) {
  try {
    assertNotAborted(abortSignal);
    const loginStatus = await checkLogin(targetId);
    assertNotAborted(abortSignal);
    if (!loginStatus.loggedIn) await recoverLogin(targetId);
    const rows = expectedRows || await cdp.eval(targetId, READ_VISIBLE_ROWS_JS);
    if (requireAllRows) {
      const ids = rows.map(row => row.sid);
      if (ids.some(id => !id) || new Set(ids).size !== ids.length || rows.some(row => row.isReshipment)) {
        return fail(new Error('无法按唯一系统单号定位原单行'));
      }
    }
    if (!rows.length) return ok({ results: [], note: '无ERP行' });

    const entries = Array.from(rows.entries());
    if (!requireAllRows) entries.reverse();
    const results = [];
    for (const [index, row] of entries) {
      const result = await readErpLogistics(targetId, index, row, abortSignal, includeShipmentItems);
      assertNotAborted(abortSignal);
      if (!result.success && requireAllRows) return result;
      if (result.success) results.push(result.data);
      else {
        const failure = { rowIndex: index, error: result.error };
        if (result.trackingMismatch) failure.trackingMismatch = true;
        results.push(failure);
      }
    }
    return ok({ results });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    return fail(error);
  }
}

module.exports = { readErpLogistics, readAllErpLogistics, makeClickDetailJS, makeReadShipmentItemsJS };
