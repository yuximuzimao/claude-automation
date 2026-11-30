'use strict';
/**
 * WHAT: ERP 订单搜索 + READ_ROWS_JS 解析订单行（含订单状态）
 * WHERE: collect.js 数据采集 → CLI erp-search 命令 → 此模块
 * WHY: 订单状态解析缺失终态会导致空值传播到 infer.js → escalate 误报
 * ENTRY: cli.js: erp-search 命令, collect.js: 采集 ERP 订单数据
 */
const cdp = require('../cdp');
const {
  navigateErp,
  forceReloadErpPage,
  checkLogin,
  recoverLogin,
  CLOSE_ALL_DIALOGS_JS,
} = require('./navigate');
const { sleep, retry } = require('../wait');
const { ok, fail } = require('../result');

const RESHIPMENT_VERIFICATION_ERROR = 'ERP_RESHIPMENT_VERIFICATION_FAILED';

function reshipmentVerificationError(message) {
  const error = new Error(message);
  error.code = RESHIPMENT_VERIFICATION_ERROR;
  return error;
}

function createAbortError() {
  const error = new Error('操作已被用户停止');
  error.name = 'AbortError';
  return error;
}

function assertNotAborted(signal) {
  if (signal && signal.aborted) throw createAbortError();
}

function abortableSleep(ms, signal) {
  assertNotAborted(signal);
  if (!signal) return sleep(ms);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', onAbort);
      reject(createAbortError());
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

function parsePlatformOrderIds(text) {
  return String(text || '')
    .split(/[；;]/)
    .map(id => id.trim())
    .filter(Boolean);
}

function validatePlatformOrderRows(rows, subOrderId) {
  const expected = String(subOrderId);
  const verificationError = rows.some(row => row.isReshipment === true)
    ? reshipmentVerificationError
    : message => new Error(message);
  const originalRows = [];
  const reshipmentRows = [];
  rows.forEach((row, index) => {
    if (row.isReshipment === true) {
      reshipmentRows.push(row);
      return;
    }
    const ids = Array.isArray(row.platformOrderIds)
      ? row.platformOrderIds.map(id => String(id).trim()).filter(Boolean)
      : parsePlatformOrderIds(row.platformTradeText);
    if (!ids.length) {
      throw verificationError(`ERP搜索结果第${index + 1}行未读取到平台交易号`);
    }
    if (!ids.includes(expected)) {
      const message = `ERP搜索结果第${index + 1}行平台交易号不包含搜索子订单 ${expected}（实际：${ids.join('；')}）`;
      throw ids.some(id => id.startsWith(`${expected}-`))
        ? reshipmentVerificationError(message)
        : verificationError(message);
    }
    if (ids.some(id => ids.some(original => id.startsWith(`${original}-`)))) {
      throw reshipmentVerificationError(`ERP搜索结果第${index + 1}行混有原单及带后缀的交易号，无法确认订单归属`);
    }
    originalRows.push(row);
  });
  const reshipmentTrackings = new Set(reshipmentRows.flatMap(row => [row.tracking, ...(row.trackings || [])]).filter(Boolean));
  if (originalRows.some(row => [row.tracking, ...(row.trackings || [])].some(tracking => reshipmentTrackings.has(tracking)))) {
    throw reshipmentVerificationError('ERP原单和补发单共用运单号，无法确认物流归属');
  }
  return {
    originalRows,
    excludedReshipmentCount: reshipmentRows.length,
    excludedReshipmentTrackings: [...reshipmentTrackings],
  };
}

// 填入子订单号并搜索，返回所有行信息
function makeSearchJS(subOrderId) {
  const expected = JSON.stringify(String(subOrderId));
  return `(function(){
    // 找可见的搜索输入框（过滤隐藏元素，见错误#35）
    var inputs = Array.from(document.querySelectorAll('input.el-input__inner')).filter(function(i){
      var r = i.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });
    // 用 placeholder 精确匹配搜索框（见 docs/ops-tech.md #3, 坑#35）
    var inp = inputs.find(function(i){ return i.placeholder && i.placeholder.includes('系统单号'); });
    // 禁止 fallback：找不到精确字段直接报错，不能填错位置
    if (!inp) return JSON.stringify({error:'未找到系统单号搜索框，当前页面可见input placeholders: ' + inputs.map(function(i){return i.placeholder;}).join('|')});
    inp.click();
    inp.focus();
    document.execCommand('selectAll');
    document.execCommand('delete');
    document.execCommand('insertText', false, ${expected});
    if (inp.value !== ${expected}) return JSON.stringify({error:'填值失败: ' + inp.value, placeholder: inp.placeholder});
    ['keydown','keypress','keyup'].forEach(function(type){
      inp.dispatchEvent(new KeyboardEvent(type, {key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true,cancelable:true}));
    });
    return JSON.stringify({filled: inp.value, placeholder: inp.placeholder, enterSent: true});
  })()`;
}

// 确保 mixKey radio 已勾选（见 docs/ops-tech.md #4）
const CHECK_MIXKEY_JS = `(function(){
  var radio = document.querySelector('input[value="mixKey"]');
  return JSON.stringify({exists: !!radio, checked: radio ? radio.checked : false});
})()`;

const READ_ORDER_PAGE_READINESS_JS = `(function(){
  var inputs = Array.from(document.querySelectorAll('input.el-input__inner')).filter(function(i){
    var r = i.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  });
  var searchInput = inputs.find(function(i){
    return i.placeholder && i.placeholder.includes('系统单号');
  });
  var radio = document.querySelector('input[value="mixKey"]');
  var sessionExpired = !!document.querySelector('.inner-login-wrapper');
  var masks = Array.from(document.querySelectorAll('.el-loading-mask'));
  var loading = masks.some(function(m){
    var s = window.getComputedStyle(m);
    return s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
  });
  return JSON.stringify({
    ready: !!searchInput && !!radio && radio.checked && !loading && !sessionExpired,
    hasSearchInput: !!searchInput,
    searchValue: searchInput ? searchInput.value : null,
    mixKeyExists: !!radio,
    mixKeyChecked: radio ? radio.checked : false,
    loading: loading,
    sessionExpired: sessionExpired
  });
})()`;

// 在浏览器中执行，也用于打开原单物流前复核同一行。
function readErpOrderRow(row) {
  function isVisible(element) {
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0;
  }
  const text = row.innerText;
  const platformCell = Array.from(row.querySelectorAll('.trade-cell.trade-ptid')).find(isVisible);
  const platformTradeText = platformCell ? platformCell.innerText.trim() : '';
  const platformOrderIds = platformCell
    ? Array.from(platformCell.querySelectorAll('span')).filter(isVisible)
      .map(span => span.innerText.trim()).filter(Boolean)
    : [];
  if (!platformOrderIds.length && platformTradeText) {
    platformOrderIds.push(...platformTradeText.split(/[；;]/).map(id => id.trim()).filter(Boolean));
  }
  const isReshipment = Array.from(row.querySelectorAll('.trade-icon__wrap span.trade-icon')).some(badge =>
    isVisible(badge) && badge.innerText.trim() === '补发'
    && [badge.getAttribute('title'), badge.getAttribute('data-title')].includes('补发订单')
  );
  const internalId = (text.match(/\t(\d{9,12})\t/) || [])[1];
  const trackings = Array.from(text.matchAll(/(\S+)\n物流\n复制/g), match => match[1]);
  const tracking = trackings[0] || null;
  let status = '';
  if (text.includes('待审核')) status = '待审核';
  else if (text.includes('待打印')) status = '待打印快递单';
  else if (text.includes('待发货')) status = '待发货';
  else if (text.includes('卖家已发货')) status = '卖家已发货';
  else if (text.includes('交易成功')) status = '交易成功';
  else if (text.includes('交易关闭')) status = '交易关闭';
  const sid = row.getAttribute('sid') || '';
  return { sid, isReshipment, internalId, platformTradeText, platformOrderIds, tracking, trackings, status, textSnippet: text.substring(0, 150) };
}

const VISIBLE_ORDER_ROWS_JS = `Array.from(document.querySelectorAll('.module-trade-list-item')).filter(function(row){
  var rect = row.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0;
})`;

const READ_ROWS_JS = `(function(){
  var countMatch = document.body.innerText.match(/共\\s*(\\d+)\\s*条/);
  var totalCount = countMatch ? parseInt(countMatch[1]) : 0;
  var rows = ${VISIBLE_ORDER_ROWS_JS};
  return JSON.stringify({totalCount: totalCount, rows: rows.map(${readErpOrderRow.toString()})});
})()`;

const READ_SEARCH_SNAPSHOT_JS = `(function(){
  var list = JSON.parse(${READ_ROWS_JS});
  var readiness = JSON.parse(${READ_ORDER_PAGE_READINESS_JS});
  return JSON.stringify({ ...list, readiness });
})()`;

function verifyReshipmentSearchSnapshot(before, after, subOrderId) {
  const rowIds = snapshot => snapshot.rows.map(row => row.sid).sort();
  if (!after.readiness?.ready || after.readiness.searchValue !== String(subOrderId)
    || (before.totalCount === after.totalCount && JSON.stringify(rowIds(before)) === JSON.stringify(rowIds(after)))) {
    throw reshipmentVerificationError('无法确认ERP列表已刷新为本次查询结果');
  }
  if (after.totalCount !== after.rows.length || new Set(rowIds(after)).size !== after.rows.length
    || after.rows.some(row => !row.sid)) {
    throw reshipmentVerificationError('ERP搜索结果未完整显示，无法核实排除补发单后的原单范围');
  }
}

function validateSearchSnapshot(before, snapshot, subOrderId, recoveringReshipmentSearch) {
  const { readiness, ...result } = snapshot;
  const { originalRows, excludedReshipmentCount, excludedReshipmentTrackings } =
    validatePlatformOrderRows(result.rows || [], subOrderId);
  if (excludedReshipmentCount || recoveringReshipmentSearch) {
    verifyReshipmentSearchSnapshot(before, snapshot, subOrderId);
  }
  if (excludedReshipmentCount) {
    return {
      ...result, totalCount: originalRows.length, rows: originalRows,
      excludedReshipmentCount, excludedReshipmentTrackings,
    };
  }
  return result;
}

async function ensureOrderPageReady(targetId, options = {}) {
  const signal = options.abortSignal;
  await retry(async () => {
    assertNotAborted(signal);
    const mk = await cdp.eval(targetId, CHECK_MIXKEY_JS);
    assertNotAborted(signal);
    if (!mk.exists) throw new Error('mixKey radio 不存在');
    if (!mk.checked) {
      await cdp.clickAt(targetId, 'input[value="mixKey"]');
      await abortableSleep(800, signal);
    }
    const readiness = await cdp.eval(targetId, READ_ORDER_PAGE_READINESS_JS);
    assertNotAborted(signal);
    if (!readiness.ready) {
      throw new Error(
        `订单管理页未就绪（搜索框=${readiness.hasSearchInput ? '有' : '无'}，` +
        `mixKey=${readiness.mixKeyChecked ? '已选' : '未选'}，` +
        `loading=${readiness.loading ? '是' : '否'}，登录浮层=${readiness.sessionExpired ? '有' : '无'}）`
      );
    }
  }, { maxRetries: 8, delayMs: 1200, label: 'ERP订单页 readiness' });
  return cdp.eval(targetId, READ_ORDER_PAGE_READINESS_JS);
}

async function prepareErpOrderPage(targetId, options = {}) {
  const signal = options.abortSignal;
  assertNotAborted(signal);
  if (options.forceReload) {
    await forceReloadErpPage(targetId, '订单管理');
    assertNotAborted(signal);
  } else {
    const loginStatus = await checkLogin(targetId);
    assertNotAborted(signal);
    if (!loginStatus.loggedIn) await recoverLogin(targetId);
    assertNotAborted(signal);
    await cdp.eval(targetId, CLOSE_ALL_DIALOGS_JS);
    assertNotAborted(signal);
    await navigateErp(targetId, '订单管理');
    assertNotAborted(signal);
  }
  const readiness = await ensureOrderPageReady(targetId, options);
  assertNotAborted(signal);
  return { targetId, page: '订单管理', reloaded: !!options.forceReload, readiness };
}

async function performSearchAttempt(targetId, subOrderId, options, recoveringReshipmentSearch) {
  const signal = options.abortSignal;
  assertNotAborted(signal);
  // 保留已验证的原搜索动作：激活输入框、同一 eval 填值并 Enter。
  await cdp.clickAt(targetId, 'input.el-input__inner');
  await abortableSleep(800, signal);

  const FINGERPRINT_JS = `(function(){
    var items = Array.from(document.querySelectorAll('.module-trade-list-item'));
    return items.map(function(r){ return r.innerText.substring(0,30); }).join('|');
  })()`;
  const prevFingerprint = await cdp.eval(targetId, FINGERPRINT_JS);
  const validateOrders = options.validatePlatformOrderId !== false;
  const before = validateOrders ? await cdp.eval(targetId, READ_ROWS_JS) : null;
  assertNotAborted(signal);

  const fill = await cdp.eval(targetId, makeSearchJS(subOrderId));
  assertNotAborted(signal);
  if (fill.error) throw new Error(fill.error);
  if (!fill.placeholder || !fill.placeholder.includes('系统单号')) {
    throw new Error(`填入字段不正确，placeholder: ${fill.placeholder}，期望含「系统单号」`);
  }

  let newFingerprint = '';
  let polls = 0;
  while (polls < 20) {
    await abortableSleep(500, signal);
    polls++;
    newFingerprint = await cdp.eval(targetId, FINGERPRINT_JS);
    assertNotAborted(signal);
    if (newFingerprint && newFingerprint !== prevFingerprint) break;
  }
  if (newFingerprint === prevFingerprint) {
    const countText = await cdp.eval(targetId, `(document.body.innerText.match(/共\\d+条/) || [''])[0]`);
    assertNotAborted(signal);
    if (!countText) throw new Error('搜索未执行（指纹未变且无共N条文字）');
  }

  let snapshot = await cdp.eval(targetId, validateOrders ? READ_SEARCH_SNAPSHOT_JS : READ_ROWS_JS);
  assertNotAborted(signal);
  if (!validateOrders) return snapshot;

  if (polls === 1) {
    try {
      return validateSearchSnapshot(before, snapshot, subOrderId, recoveringReshipmentSearch);
    } catch (error) {
      if (error.code === RESHIPMENT_VERIFICATION_ERROR) throw error;
      // 表格可能先重绘旧列表，再渲染本次搜索结果。再读一次，避免提前整页刷新。
      await abortableSleep(500, signal);
      snapshot = await cdp.eval(targetId, READ_SEARCH_SNAPSHOT_JS);
      assertNotAborted(signal);
    }
  }
  return validateSearchSnapshot(before, snapshot, subOrderId, recoveringReshipmentSearch);
}

async function runSearchWithSingleRecovery(searchAttempt, recoverPage, onFirstFailure = () => {}) {
  try {
    return await searchAttempt(0);
  } catch (firstError) {
    if (firstError && firstError.name === 'AbortError') throw firstError;
    onFirstFailure(firstError);
    await recoverPage(firstError);
    return searchAttempt(1);
  }
}

async function erpSearch(targetId, subOrderId, options = {}) {
  let firstReshipmentError;
  try {
    assertNotAborted(options.abortSignal);
    await prepareErpOrderPage(targetId, options);

    const { excludedReshipmentTrackings, ...rows } = await runSearchWithSingleRecovery(
      () => performSearchAttempt(targetId, subOrderId, options, Boolean(firstReshipmentError)),
      () => prepareErpOrderPage(targetId, { forceReload: true, abortSignal: options.abortSignal }),
      error => {
        if (error?.code === RESHIPMENT_VERIFICATION_ERROR) firstReshipmentError = error;
        console.warn(
          `[erp-search] 子订单 ${subOrderId} 首次搜索未形成可信结果，` +
          `强制刷新订单页后重试一次：${error.message}`
        );
      }
    );

    if (excludedReshipmentTrackings) options.onExcludedReshipmentTrackings?.(excludedReshipmentTrackings);
    return ok({ subOrderId, rows });
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    if (firstReshipmentError || e?.code === RESHIPMENT_VERIFICATION_ERROR) {
      return { ...fail(e), reshipmentVerificationError: (firstReshipmentError || e).message };
    }
    return fail(e);
  }
}

module.exports = {
  erpSearch,
  prepareErpOrderPage,
  parsePlatformOrderIds,
  validatePlatformOrderRows,
  runSearchWithSingleRecovery,
  makeSearchJS,
  readErpOrderRow,
  VISIBLE_ORDER_ROWS_JS,
  verifyReshipmentSearchSnapshot,
};
