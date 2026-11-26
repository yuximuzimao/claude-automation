'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const BASE = path.join(__dirname, '../..');
const indexHtml = fs.readFileSync(path.join(BASE, 'public/index.html'), 'utf8');
const appJs = fs.readFileSync(path.join(BASE, 'public/app.js'), 'utf8');
const routesJs = fs.readFileSync(path.join(BASE, 'lib/server/routes.js'), 'utf8');
const opQueueJs = fs.readFileSync(path.join(BASE, 'lib/server/op-queue.js'), 'utf8');

function section(id) {
  const start = indexHtml.indexOf(`<section id="${id}"`);
  assert.notEqual(start, -1, `${id} section exists`);
  const next = indexHtml.indexOf('</section>', start);
  assert.notEqual(next, -1, `${id} section closes`);
  return indexHtml.slice(start, next);
}

function loadActionDedupeHelpers() {
  const start = appJs.indexOf('function normalizeActionTracking(');
  const end = appJs.indexOf('// 从 collectedData 中收集所有需拦截的发货快递单号', start);
  assert.notEqual(start, -1, 'action dedupe helper start exists');
  assert.notEqual(end, -1, 'action dedupe helper end exists');
  const context = {
    h: value => String(value || ''),
  };
  vm.runInNewContext(
    `${appJs.slice(start, end)}\nthis.dedupeActionItems = dedupeActionItems; this.renderActionOrderLinks = renderActionOrderLinks;`,
    context
  );
  return context;
}

test('pending toolbar has store filter and batch actions send explicit pending scope', () => {
  const pending = section('tab-pending');
  assert.match(pending, /id="pending-store-filter"/);
  assert.match(pending, /setLiveStoreFilter\('pending', this\.value\)/);
  assert.match(pending, /batchExecute\(\)/);
  assert.match(pending, /batchReprocess\('pending'\)/);

  assert.match(appJs, /function getLiveBatchScope\(tabKey\)/);
  assert.match(appJs, /statusScope: tabKey === 'waiting' \? 'waiting' : 'pending'/);
  assert.match(appJs, /batch-execute', \{ method: 'POST', body: JSON\.stringify\(scope\) \}/);
  assert.match(appJs, /queue\/batch-reprocess', \{ method: 'POST', body: JSON\.stringify\(scope\) \}/);
});

test('waiting toolbar has store filter and scoped batch reprocess but no batch execute', () => {
  const waiting = section('tab-waiting-tab');
  assert.match(waiting, /id="waiting-store-filter"/);
  assert.match(waiting, /setLiveStoreFilter\('waiting', this\.value\)/);
  assert.match(waiting, /batchReprocess\('waiting'\)/);
  assert.doesNotMatch(waiting, /batchExecute\(/);
});

test('live tab rendering filters by accountNum without changing sorted item order', () => {
  assert.match(appJs, /const visiblePendingItems = applyLiveStoreFilter\('pending', pendingItems\)/);
  assert.match(appJs, /const visibleWaitingItems = applyLiveStoreFilter\('waiting', waitingItems\)/);
  assert.match(appJs, /setScopedCount\('pending-count', visiblePendingItems\.length, pendingItems\.length\)/);
  assert.match(appJs, /setScopedCount\('waiting-count', visibleWaitingItems\.length, waitingItems\.length\)/);
  assert.match(appJs, /return \(items \|\| \[\]\)\.filter\(item => liveStoreKey\(item\) === selected\)/);
});

test('等待重查卡片保留默认等待，只为单笔待入库和拦截件显示提前拒绝', () => {
  const start = appJs.indexOf('function renderActions(');
  const end = appJs.indexOf('// ── 查看工单', start);
  const context = { queuedSimIds: new Set() };
  vm.runInNewContext(appJs.slice(start, end), context);
  const item = { id: 'q1', status: 'waiting', type: '退货退款', workOrderNum: 'WO1' };
  const sim = { id: 's1', decision: { action: 'reject', waitingRescan: true } };
  const render = fields => context.renderActions(item, { ...sim, ...fields }, 'live');
  assert.doesNotMatch(render({}), /onclick="executeSim/);
  const warehouse = render({ canEarlyRejectWarehouseReturn: true });
  assert.match(warehouse, /等待下次扫描重查/);
  assert.match(warehouse, /onclick="executeSim\('s1', this, true\)"[^>]*>▶ 执行操作（提前拒绝）/);
  assert.doesNotMatch(render({ executedAt: '2026-11-26', canEarlyRejectWarehouseReturn: true }), /onclick="executeSim/);
  const intercept = render({ decision: { ...sim.decision, reasonCode: 'INTERCEPT_WAITING', manualExecutionAllowedWhileWaiting: true } });
  assert.match(intercept, /onclick="executeSim\('s1', this\)"[^>]*>▶ 执行操作（提前拒绝）/);
});

test('待入库提前拒绝沿用人工确认，取消时不入队', async () => {
  const requests = [];
  const context = {
    confirm: () => false,
    fetch: async (url, options) => { requests.push([url, JSON.parse(options.body)]); return { status: 202 }; },
    showToast: () => {},
  };
  vm.runInNewContext(appJs.slice(appJs.indexOf('async function executeSim('), appJs.indexOf('async function revokeFeedback(')), context);
  await context.executeSim('s1', null, true);
  assert.equal(requests.length, 0);
  context.confirm = () => true;
  await context.executeSim('s1', null, true);
  await context.executeSim('s2', null);
  assert.deepEqual(requests, [
    ['/api/simulations/s1/execute', { earlyWarehouseReject: true }],
    ['/api/simulations/s2/execute', {}],
  ]);
});

test('混合签收分支只展示并记录显式可拦截单号', () => {
  assert.match(appJs, /Array\.isArray\(decision && decision\.interceptTrackings\)/);
  assert.match(appJs, /getCourierActionsForSimulation\(sim, item\)/);
  assert.match(appJs, /getShipRows\(cd, decision\)/);
  assert.match(opQueueJs, /Array\.isArray\(sim\.decision\.interceptTrackings\)/);
  assert.match(opQueueJs, /extractShippedTrackings\(cd\)/);
});

test('快递行动按运单号去重并保留全部关联工单', () => {
  const { dedupeActionItems, renderActionOrderLinks } = loadActionDedupeHelpers();
  const result = dedupeActionItems([
    { tracking: ' yt-duplicate ', workOrderNum: 'WO-LATE', queueItemId: 'q-late', status: 'simulated', accountNum: 2, deadlineAt: '2026-09-28T12:00:00.000Z' },
    { tracking: 'YT-DUPLICATE', workOrderNum: 'WO-EARLY', queueItemId: 'q-early', status: 'waiting', accountNum: 1, deadlineAt: '2026-09-27T12:00:00.000Z' },
    { tracking: 'YT-UNIQUE', workOrderNum: 'WO-ONLY', queueItemId: 'q-only', status: 'simulated', accountNum: 3, deadlineAt: null },
  ]);

  assert.equal(result.length, 2);
  assert.equal(result[0].tracking, 'YT-DUPLICATE');
  assert.equal(result[0].workOrderNum, 'WO-EARLY');
  assert.deepEqual(
    Array.from(result[0].relatedOrders, relation => relation.workOrderNum),
    ['WO-LATE', 'WO-EARLY']
  );
  assert.deepEqual(
    Array.from(result[0].relatedOrders, relation => relation.queueItemId),
    ['q-late', 'q-early']
  );
  assert.equal(result[1].tracking, 'YT-UNIQUE');
  const links = renderActionOrderLinks(result[0]);
  assert.match(links, />WO-LATE<\/button><span[^>]*>；<\/span><button/);
  assert.match(links, />WO-EARLY<\/button>/);
  assert.doesNotMatch(links, /关联 2 个工单/);
  assert.match(appJs, /const uniqueIntercepts = dedupeActionItems\(intercepts\)/);
  assert.match(appJs, /async function jumpToActionWorkOrder\(queueItemId\)/);
  assert.match(appJs, /const targetTab = isWaiting \? 'waiting-tab' : 'pending'/);
  assert.match(appJs, /card\.scrollIntoView\(\{ behavior: 'smooth', block: 'center' \}\)/);
});

test('历史记录并入统计复盘，保持完整详情并改为每页10条', () => {
  assert.doesNotMatch(indexHtml, /data-tab="history"/);
  assert.doesNotMatch(indexHtml, /id="tab-history"/);
  assert.match(appJs, /const HISTORY_PAGE_SIZE = 10/);
  assert.match(appJs, /data-stats-section="history"/);
  assert.doesNotMatch(appJs, /stats-history-toolbar/);
  assert.match(appJs, /const historyDecision = c\.decision \|\|/);
  assert.match(appJs, /const historyBody = c\.collectedData/);
  assert.match(appJs, /renderBody\(/);
  assert.match(appJs, /该历史记录未保存采集详情/);
  assert.match(routesJs, /decision: decision \|\| null/);
  assert.match(opQueueJs, /decision: sim\.decision/);
});

test('详情独立汇总主品、赠品和鲸灵发货运单，退货单号单列', () => {
  const start = appJs.indexOf('function renderBody(');
  const end = appJs.indexOf('function renderActions(', start);
  const { renderBody } = vm.runInNewContext(appJs.slice(start, end) + '\n({ renderBody })', { h: String });
  const search = (...rows) => ({ rows: { rows } });
  const main = search({ tracking: 'MAIN1' });
  const gift = search({ tracking: 'GIFT1' });
  const jl = text => ({ text });
  const packages = [
    jl('物流单号：\nMAIN1\n复制'),
    jl('物流单号: GIFT1'),
    jl('查看物流\n物流单号：\nJL1\n发货时间：'),
  ];
  const inbound = {
    ticket: { returnTracking: 'RETURN1' },
    returnLogistics: { tracking: 'RETURN1', text: '物流单号：RETURN1' },
    erpAftersale: { rows: [{ tracking: 'RETURN1' }] },
  };
  const samples = [
    [{
      erpSearches: [main, search({ tracking: 'MAIN2' })],
      giftErpSearches: [gift, search({ trackings: ['MAIN1', 'GIFT2', 'GIFT3'] })],
      logistics: { packages },
    }, 'MAIN1, MAIN2, GIFT1, GIFT2, GIFT3, JL1'],
    [{ erpSearches: [search({ status: '待审核' })], giftErpSearches: [gift] }, 'GIFT1'],
    [{ logistics: { packages } }, 'MAIN1, GIFT1, JL1'],
    [{ erpSearch: main, giftErpSearch: gift }, 'MAIN1, GIFT1'],
    [{ erpSearches: [main], giftErpSearches: [], giftErpSearch: gift }, 'MAIN1, GIFT1'],
    [{ erpSearch: main, giftErpSearches: [gift] }, 'MAIN1, GIFT1'],
    [{ ...inbound, logistics: { packages: [
      jl('退货物流单号：RETURN1'), jl('物流单号：RETURN1'), ...packages,
    ] } }, 'MAIN1, GIFT1, JL1'],
    [{ ...inbound, logistics: { packages: [
      jl('退货物流单号：RETURN1'), jl('子订单号：12345678'), jl('物流单号：\n暂无信息'), { error: '未读到' },
    ] } }, undefined],
  ];
  for (const [collectedData, expected] of samples) {
    const html = renderBody({ status: 'done' }, { collectedData }, 'history');
    const field = label => html.match(new RegExp(label + '</span><span class="summary-value">([^<]*)</span>'))?.[1];
    assert.equal(field('发货快递'), expected);
    assert.equal(field('退货快递'), collectedData.ticket?.returnTracking);
  }
});

test('已自动执行页每页显示10条并复用历史归档分页样式', () => {
  assert.match(appJs, /const AUTO_PAGE_SIZE = 10/);
  assert.match(appJs, /const autoPageItems = autoItems\.slice\(autoStart, autoStart \+ AUTO_PAGE_SIZE\)/);
  assert.match(appJs, /renderAutoPagination\(autoPage, totalPages, autoItems\.length\)/);
  assert.match(appJs, /onclick="loadAutoPage\(/);
  assert.match(appJs, /renderItemWithSequence\(item, autoStart \+ idx \+ 1\)/);
});

test('自动执行工单明细缺失时不误报待推理，也不引导运行 legacy collect', () => {
  assert.match(appJs, /\['auto_executed', 'auto_executing'\]\.includes\(item\.status\)\s*\? ''/);
  assert.match(appJs, /执行状态已保留，但推理明细缺失/);
  assert.doesNotMatch(appJs, /node collect\.js --sim/);
});

test('统计复盘三大区块记住上次展开状态，历史记录仅展开后加载', () => {
  assert.match(appJs, /STATS_SECTION_DEFAULTS = \{ branches: true, insights: false, history: false \}/);
  assert.match(appJs, /localStorage\.setItem\(STATS_SECTION_STATE_KEY/);
  assert.match(appJs, /data-stats-section="branches"/);
  assert.match(appJs, /data-stats-section="insights"/);
  assert.match(appJs, /key === 'history' && section\.open && section\.dataset\.loaded !== 'true'/);
});
