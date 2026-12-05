'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const cdp = require('../../lib/cdp');
const navigation = require('../../lib/erp/navigate');
const {
  makeSearchJS,
  parsePlatformOrderIds,
  runSearchWithSingleRecovery,
  validatePlatformOrderRows,
  readErpOrderRow,
  verifyReshipmentSearchSnapshot,
} = require('../../lib/erp/search');
const { makeClickDetailJS, readErpLogistics } = require('../../lib/erp/read-logistics');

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
  function readBadge({ attributes = {}, text = '补发', visible = true, inOrderTypeArea = true } = {}) {
    const badge = {
      innerText: text,
      getAttribute: name => attributes[name] ?? null,
      getBoundingClientRect: () => ({ width: visible ? 30 : 0, height: 16 }),
    };
    return readErpOrderRow({
      innerText: '待发货\n买家备注：请补发',
      getAttribute: () => null,
      querySelectorAll(selector) {
        const badgeSelector = inOrderTypeArea ? '.trade-icon__wrap span.trade-icon' : '.js-tag-block span';
        return selector === badgeSelector ? [badge] : [];
      },
    }).isReshipment;
  }
  assert.equal(readBadge(), true);
  assert.equal(readBadge({ attributes: { title: '' } }), true);
  assert.equal(readBadge({ attributes: { title: '补发订单' } }), true);
  assert.equal(readBadge({ visible: false }), false);
  assert.equal(readBadge({ attributes: { title: '补发订单' }, text: '请补发' }), false);
  assert.equal(readBadge({ attributes: { 'data-title': '补发订单' }, inOrderTypeArea: false }), false);
});

test('物流按系统单号找到原单，列表重排、隐藏链接和补发行不会串单', () => {
  const actions = [];
  const rect = () => ({ width: 100, height: 20 });
  let links = [];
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
        if (selector === '.trade-cell.trade-shortId') {
          return [{
            innerText: '1347305\n日志\n10\n合2\n!\n已退款',
            getBoundingClientRect: rect,
            querySelectorAll: nestedSelector => nestedSelector === 'a[data-name=show_detail_dialog]'
              ? [{ innerText: '1347305', getBoundingClientRect: rect }]
              : [],
          }];
        }
        if (selector === 'a[data-name=show_detail_dialog]') {
          return links;
        }
        return [];
      },
    };
  }
  const original = row('100', '756292468');
  const reshipment = row('101', '756292468-1', true);
  const expected = readErpOrderRow(original);
  let pageRows = [reshipment, original];
  const read = expand => vm.runInNewContext(makeClickDetailJS(expected, expand), {
    document: { querySelectorAll: () => pageRows },
  });
  function link(text, dataSid, visible = true) {
    return {
      innerText: text, getAttribute: () => dataSid,
      getBoundingClientRect: visible ? rect : () => ({ width: 0, height: 0 }),
      click: () => actions.push(`open ${text}`),
    };
  }
  links = [link('100', '100', false)];
  assert.equal(read(true).waiting, true);
  assert.equal(read(false).waiting, true);
  pageRows = [original, reshipment];
  links.push(link('101', null), link('100', null));
  assert.equal(read(false).clicked, true);
  // 同样的入口初始已可见时，应直接点，不展开。
  assert.equal(read(true).clicked, true);
  links = [link('详情', '100')];
  assert.equal(read(true).clicked, true);
  // 短单号单元格还包含日志、数量和状态，仍应只认其中的 1347305。
  links = [link('1347305', '100')];
  assert.equal(read(true).clicked, true);
  for (const conflicting of [link('100', '101'), link('101', '100')]) {
    links = [link('100', null), conflicting];
    assert.match(read(true).error, /文字与系统单号属性不一致/);
  }
  original.innerText = '卖家已发货\nNEW-TRACKING\n物流\n复制';
  assert.match(read(false).error, /原单信息已变化/);
  pageRows = [row('100', '756292468', true)];
  assert.match(read(false).error, /原单信息已变化/);
  assert.deepEqual(actions, ['expand 100', 'open 100', 'open 100', 'open 详情', 'open 1347305']);
});

test('弹窗须给出目标运单和轨迹或明确空态；单号不符或只有标题时收起弹窗并返回错误', async t => {
  const { setImmediate: settle } = require('node:timers/promises');
  const rect = () => ({ width: 100, height: 20 });
  const expected = { sid: '100', platformOrderIds: ['A'], status: '卖家已发货', trackings: ['TRACK'] };
  const label = { innerText: '运单号:', getBoundingClientRect: rect, nextElementSibling: {} };
  const title = { innerText: '物流信息', getBoundingClientRect: rect };
  const box = { getBoundingClientRect: rect, querySelectorAll: () => [title] };
  let opened = false;
  let duplicateDialog = false;
  let allowClose = true;
  let stopAfterOpen;
  const dialog = { innerText: '', getBoundingClientRect: rect, querySelectorAll(selector) {
    if (selector === '.list-title') return [label];
    if (selector === '.box') return [box];
    return allowClose ? [{ getBoundingClientRect: rect, click: () => { opened = false; } }] : [];
  } };
  t.mock.method(require('../../lib/cdp'), 'eval', async (_targetId, script) => {
    if (script.includes('loginFormVisible')) return { loggedIn: true };
    if (script === makeClickDetailJS(expected, true)) {
      opened = true;
      stopAfterOpen?.abort();
      return { clicked: true };
    }
    const dialogs = duplicateDialog ? [dialog, dialog] : [dialog];
    return vm.runInNewContext(script, { document: { querySelectorAll: () => opened ? dialogs : [] } });
  });
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'] });
  async function finish(pending) {
    for (let i = 0; i < 8; i++) {
      await settle();
      t.mock.timers.tick(3000);
    }
    return pending;
  }
  for (const [tracking, content, error] of [
    ['TRACK', '暂无物流信息', null],
    ['TRACK', '2026-11-27 18:57:28\n应客户要求,快件正在退回中', null],
    ['WRONG', '暂无物流信息', /运单号与原单行不一致/],
    ['TRACK', '', /等待物流轨迹或明确的暂无物流信息/],
  ]) {
    label.nextElementSibling.innerText = tracking;
    box.innerText = '物流信息\n快递模板: 顺丰电商快标运单号: ' + tracking + '\n' + content;
    const result = await finish(readErpLogistics('erp-test', 0, expected));
    if (error) {
      assert.match(result.error, error);
      assert.equal(result.trackingMismatch === true, tracking === 'WRONG');
    }
    else {
      assert.equal(result.data.tracking, 'TRACK');
      assert.equal(result.data.logisticsText, box.innerText);
    }
    assert.equal(opened, false);
  }
  label.nextElementSibling.innerText = 'WRONG';
  box.innerText = '暂无物流信息';
  allowClose = false;
  const failedClose = await finish(readErpLogistics('erp-test', 0, expected));
  assert.match(failedClose.error, /运单号与原单行不一致.*缺少可见关闭按钮/);
  assert.equal(failedClose.trackingMismatch, true);

  opened = false;
  duplicateDialog = true;
  allowClose = true;
  const ambiguous = await finish(readErpLogistics('erp-test', 0, expected));
  assert.match(ambiguous.error, /多个可见物流详情弹窗/);
  assert.equal(opened, true);

  opened = false;
  duplicateDialog = false;
  stopAfterOpen = new AbortController();
  await finish(assert.rejects(readErpLogistics('erp-test', 0, expected, stopAfterOpen.signal), { name: 'AbortError' }));
  assert.equal(opened, false);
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

for (const { name, firstAttemptResults, expected } of [
  {
    name: '第一个500毫秒已读到目标订单，直接返回结果',
    firstAttemptResults: ['776872057'],
    expected: ['enter:0', 'snapshot:500'],
  },
  {
    name: '第一个500毫秒仍显示默认订单，再读一次即可取得结果',
    firstAttemptResults: ['777761783', '776872057'],
    expected: ['enter:0', 'snapshot:500', 'snapshot:1000'],
  },
  {
    name: '两次均显示默认订单，1000毫秒后才刷新并重搜一次',
    firstAttemptResults: ['777761783', '777761783'],
    expected: ['enter:0', 'snapshot:500', 'snapshot:1000', 'reload:1000', 'enter:1800', 'snapshot:2300'],
  },
]) {
  test(name, async t => {
    const targetOrder = '776872057';
    const calls = [];
    let searching = false;
    let reloaded = false;
    const searchPath = require.resolve('../../lib/erp/search');
    const originalModule = require.cache[searchPath];
    t.after(() => { require.cache[searchPath] = originalModule; });
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'] });
    const record = action => calls.push(`${action}:${Date.now() - 800}`);
    const readiness = { ready: true, searchValue: targetOrder };
    const rows = order => ({ totalCount: 1, rows: [{ sid: order, platformOrderIds: [order] }] });
    t.mock.method(navigation, 'checkLogin', async () => ({ loggedIn: true }));
    t.mock.method(navigation, 'navigateErp', async () => {});
    t.mock.method(navigation, 'forceReloadErpPage', async () => {
      record('reload');
      reloaded = true;
    });
    t.mock.method(cdp, 'clickAt', async () => { searching = false; });
    t.mock.method(cdp, 'eval', async (_targetId, expression) => {
      if (expression === navigation.CLOSE_ALL_DIALOGS_JS) return;
      if (expression.includes('var radio =')) {
        if (expression.includes('var list =')) {
          record('snapshot');
          return { ...rows(reloaded ? targetOrder : firstAttemptResults.shift()), readiness };
        }
        return { ...readiness, exists: true, checked: true };
      }
      if (expression.includes('items.map')) return searching ? 'redrawn-list' : 'initial-list';
      if (expression.includes('var countMatch')) return rows('777761783');
      if (expression.includes("execCommand('insertText'")) {
        record('enter');
        searching = true;
        return { filled: targetOrder, placeholder: '系统单号' };
      }
      assert.fail('意外的浏览器读取');
    });

    delete require.cache[searchPath];
    const { erpSearch } = require(searchPath);
    const resultPromise = erpSearch('test-erp-tab', targetOrder);
    const flush = () => new Promise(resolve => setImmediate(resolve));
    await flush();
    for (const delay of [800, 500, 500, 800, 500]) {
      t.mock.timers.tick(delay);
      await flush();
    }
    const result = await resultPromise;
    assert.equal(result.success, true, result.error);
    assert.deepEqual(result.data.rows, rows(targetOrder));
    assert.deepEqual(calls, expected);
  });
}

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
