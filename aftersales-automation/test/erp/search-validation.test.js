'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {
  makeSearchJS,
  parsePlatformOrderIds,
  runSearchWithSingleRecovery,
  validatePlatformOrderRows,
  readErpOrderRow,
  verifyReshipmentSearchSnapshot,
} = require('../../lib/erp/search');
const { makeOpenDialogJS, makeClickDetailJS } = require('../../lib/erp/read-logistics');

test('平台交易号支持单号、中文分号和英文分号', () => {
  assert.deepEqual(parsePlatformOrderIds('756292468'), ['756292468']);
  assert.deepEqual(parsePlatformOrderIds('756292468；756311711'), ['756292468', '756311711']);
  assert.deepEqual(parsePlatformOrderIds('756292468; 756311711'), ['756292468', '756311711']);
});

test('合并发货行只要包含本次搜索子订单号即为有效', () => {
  assert.doesNotThrow(() => validatePlatformOrderRows([
    { platformOrderIds: ['756292468', '756311711'] },
  ], '756292468'));
});

test('合并发货时依据ERP补发标记排除记录，不依赖补发单使用哪个子订单号', () => {
  const original = { platformOrderIds: ['756292468', '756311711'], tracking: 'ORIGINAL' };
  const reshipment = { platformOrderIds: ['756311711-1'], tracking: 'RESEND', isReshipment: true };
  assert.deepEqual(validatePlatformOrderRows([reshipment, original], '756292468'), {
    originalRows: [original], excludedReshipmentCount: 1, excludedReshipmentTrackings: ['RESEND'],
  });
  assert.deepEqual(validatePlatformOrderRows([reshipment], '756311711'), {
    originalRows: [], excludedReshipmentCount: 1, excludedReshipmentTrackings: ['RESEND'],
  });
  assert.throws(() => validatePlatformOrderRows([
    original, { ...reshipment, tracking: original.tracking },
  ], '756292468'), /共用运单号/);
});

test('补发排除要求当前查询的就绪结果完整，旧列表或重排行不能通过', () => {
  const before = { totalCount: 2, rows: [{ sid: '1' }, { sid: '2' }] };
  const readiness = { ready: true, searchValue: 'main-2' };
  assert.throws(() => verifyReshipmentSearchSnapshot(before, {
    ...before, rows: [...before.rows].reverse(), readiness,
  }, 'main-2'), /无法确认ERP列表已刷新/);
  const after = { totalCount: 2, rows: [{ sid: '3' }, { sid: '4' }], readiness };
  assert.doesNotThrow(() => verifyReshipmentSearchSnapshot(before, after, 'main-2'));
  assert.throws(() => verifyReshipmentSearchSnapshot(before, after, 'main-1'), /无法确认ERP列表已刷新/);
  assert.throws(() => verifyReshipmentSearchSnapshot(before, {
    ...after, totalCount: 3,
  }, 'main-2'), /未完整显示/);
});

test('没有ERP补发标记时，交易号后缀不能作为排除行的依据', () => {
  for (const ids of [
    ['756292468-1'],
    ['7562924680-1'],
    ['756292468-1', '999999999'],
    ['756292468-'],
  ]) {
    assert.throws(() => validatePlatformOrderRows([
      { platformOrderIds: ids },
    ], '756292468'), /不包含搜索子订单/);
  }
  assert.throws(() => validatePlatformOrderRows([
    { platformOrderIds: ['756292468', '756311711', '756311711-1'] },
  ], '756292468'), /混有原单/);
});

test('只识别订单类型区域内可见的ERP补发标记', () => {
  function readBadge(attributes, text = '补发', visible = true) {
    return readErpOrderRow({
      innerText: '待发货\n买家备注：请补发',
      getAttribute: () => null,
      querySelectorAll(selector) {
        return selector === '.trade-icon__wrap span.trade-icon' ? [{
          innerText: text,
          getAttribute: name => attributes[name],
          getBoundingClientRect: () => ({ width: visible ? 30 : 0, height: 16 }),
        }] : [];
      },
    }).isReshipment;
  }
  assert.equal(readBadge({ title: '补发订单' }), true);
  assert.equal(readBadge({ 'data-title': '补发订单' }), true);
  assert.equal(readBadge({ title: '补发订单' }, '补发', false), false);
  assert.equal(readBadge({}, '补发'), false);
  assert.equal(readBadge({ title: '补发订单' }, '请补发'), false);
});

test('物流只展开并点击仍与采集证据一致的可见原单', () => {
  const actions = [];
  const rect = () => ({ width: 100, height: 20 });
  function row(sid, platformId, reshipment = false) {
    return {
      innerText: '卖家已发货\nORIGINAL\n物流\n复制',
      getAttribute: name => name === 'sid' ? sid : null,
      getBoundingClientRect: rect,
      querySelector: () => null,
      querySelectorAll(selector) {
        if (selector === '.trade-cell.trade-ptid') {
          return [{ innerText: platformId, getBoundingClientRect: rect, querySelectorAll: () => [] }];
        }
        if (selector === '.trade-icon__wrap span.trade-icon' && reshipment) {
          return [{ innerText: '补发', getBoundingClientRect: rect, getAttribute: () => '补发订单' }];
        }
        if (selector === '.J_Trigger_Show_Orders') {
          return [{ click: () => actions.push(`expand ${sid}`), getBoundingClientRect: rect }];
        }
        if (selector === 'a[data-name=show_detail_dialog]') {
          return [{ click: () => actions.push(`open ${sid}`), getAttribute: () => sid, getBoundingClientRect: rect }];
        }
        return [];
      },
    };
  }
  const original = row('100', '756292468');
  const reshipment = row('101', '756292468-1', true);
  const expected = readErpOrderRow(original);
  let pageRows = [reshipment, original];
  const read = js => JSON.parse(vm.runInNewContext(js, { document: { querySelectorAll: () => pageRows } }));

  assert.equal(read(makeOpenDialogJS(0, expected)).expanded, false);
  pageRows = [original, reshipment];
  assert.equal(read(makeClickDetailJS(0, expected)).clicked, true);
  original.innerText = '卖家已发货\nNEW-TRACKING\n物流\n复制';
  assert.match(read(makeClickDetailJS(0, expected)).error, /原单信息已变化/);
  pageRows = [row('100', '756292468', true)];
  assert.match(read(makeClickDetailJS(0, expected)).error, /原单信息已变化/);
  assert.deepEqual(actions, ['expand 100', 'open 100']);
});

test('任何一行不包含本次搜索子订单号时整次搜索失败', () => {
  assert.throws(() => validatePlatformOrderRows([
    { platformOrderIds: ['756292468', '756311711'] },
    { platformOrderIds: ['999999999'] },
  ], '756292468'), /第2行.*不包含.*756292468/);
});

test('任何一行没有读到平台交易号时整次搜索失败', () => {
  assert.throws(() => validatePlatformOrderRows([
    { platformOrderIds: [] },
  ], '756292468'), /第1行.*未读取到平台交易号/);
});

test('订单搜索保留原有 Enter，不改成点击搜索按钮', () => {
  const expression = makeSearchJS('756292468');
  assert.match(expression, /execCommand\('insertText'/);
  assert.match(expression, /KeyboardEvent/);
  assert.doesNotMatch(expression, /搜索按钮/);
});

test('首次搜索失败时先恢复页面，再且仅再搜一次', async () => {
  const calls = [];
  const result = await runSearchWithSingleRecovery(
    async attempt => {
      calls.push(`search-${attempt}`);
      if (attempt === 0) throw new Error('读到空搜索默认列表');
      return { rows: [{ platformOrderIds: ['756292468'] }] };
    },
    async error => calls.push(`recover-${error.message}`)
  );

  assert.deepEqual(calls, [
    'search-0',
    'recover-读到空搜索默认列表',
    'search-1',
  ]);
  assert.deepEqual(result.rows[0].platformOrderIds, ['756292468']);
});

test('页面恢复后第二次仍失败则停止，不进行第三次搜索', async () => {
  let searchCount = 0;
  let recoverCount = 0;
  await assert.rejects(
    runSearchWithSingleRecovery(
      async () => {
        searchCount++;
        throw new Error(`第${searchCount}次失败`);
      },
      async () => { recoverCount++; }
    ),
    /第2次失败/
  );
  assert.equal(searchCount, 2);
  assert.equal(recoverCount, 1);
});
