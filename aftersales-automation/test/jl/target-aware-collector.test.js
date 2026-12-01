'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { inferDecision } = require('../../lib/infer');
const { shouldAutoExecute } = require('../../lib/server/after-sales-auto-gate');

const {
  collectTicketTargetAware,
  resolveUniqueErpTargetId,
} = require('../../lib/jl/target-aware-collector');

const WORK_ORDER = '100001781188621717210';

for (const source of ['列表', '详情']) {
  test(`线下换货从${source}识别，只保留详情并核验退货签收，无需ERP标签`, async () => {
    const calls = [];
    const ticket = {
      subBizType: source === '列表' ? 999 : '线下换货',
      afterSaleType: source === '详情' ? '线下换货' : undefined,
      subOrders: [{ id: 'main-1', sku: 'SKU-1', afterSaleNum: 1 }],
      gifts: [{ id: 'gift-1', sku: 'GIFT-1' }],
      returnTracking: 'JT1234567890123', buyerRemark: '线下已沟通换货',
    };
    const dependencies = new Proxy({
      readTicket: async () => { calls.push('详情'); return ok(ticket); },
      getReturnLogistics: async (targetId, workOrderNum, tracking) => {
        assert.equal(targetId, 'detail-tab');
        assert.equal(workOrderNum, WORK_ORDER);
        assert.equal(tracking, ticket.returnTracking);
        calls.push('退货物流');
        return ok({ tracking, text: `${tracking}\n已签收`, status: 'signed', warnings: [] });
      },
    }, { get: (target, key) => key in target ? target[key] : () => assert.fail(`不应调用 ${String(key)}`) });
    const result = await collectTicketTargetAware({
      detailTargetId: 'detail-tab', workOrderNum: WORK_ORDER,
      type: source === '列表' ? '线下换货' : '换货',
    }, dependencies);
    assert.deepEqual(calls, ['详情', '退货物流']);
    assert.equal(result.ticket.buyerRemark, ticket.buyerRemark);
    assert.deepEqual(result.ticket.subOrders, ticket.subOrders);
    assert.deepEqual(result.ticket.gifts, ticket.gifts);
    assert.equal(result.ticket.type, '线下换货');
    assert.equal(result.returnLogistics.status, 'signed');
    assert.equal(result.erpSearch, null);
    assert.equal(result.erpAftersale, null);
    assert.equal(result.logistics, null);
    assert.deepEqual(result.collectErrors, []);
  });
}

test('线下换货缺退货单号不查询物流或ERP，仍保留详情转人工', async () => {
  const result = await collectTicketTargetAware({
    detailTargetId: 'detail-tab', workOrderNum: WORK_ORDER, type: '线下换货',
  }, {
    readTicket: async () => ok({ subOrders: [{ id: 'main-1' }], subBizType: '线下换货' }),
    getReturnLogistics: async () => assert.fail('无退货单号不读取物流'),
  });
  const decision = inferDecision({ collectedData: result }, { type: '线下换货' });
  assert.equal(decision.action, 'escalate');
  assert.match(decision.reason, /未提供退货单号/);
  assert.equal(result.returnLogistics, undefined);
});

test('线下换货退货物流读取失败只尝试一次并停止，不继续ERP', async () => {
  let reads = 0;
  await assert.rejects(collectTicketTargetAware({
    detailTargetId: 'detail-tab', workOrderNum: WORK_ORDER, type: '线下换货',
  }, {
    readTicket: async () => ok({ subOrders: [], returnTracking: 'JT1234567890123' }),
    getReturnLogistics: async () => { reads++; return { success: false, error: '物流弹窗未打开' }; },
    erpSearch: async () => assert.fail('失败后不应继续ERP'),
  }), /return-logistics: 物流弹窗未打开/);
  assert.equal(reads, 1);
});

function ok(data) {
  return { success: true, data };
}

test('采集全程显式绑定详情tab和ERP tab，不选择任意鲸灵tab', async () => {
  const calls = [];
  const orderRows = [{ sid: '101', trackings: ['TRACK-1'], platformOrderIds: ['sub-1'], status: '卖家已发货' }];
  const dependencies = {
    readTicket: async (targetId, workOrderNum) => {
      calls.push(['readTicket', targetId, workOrderNum]);
      return ok({
        subOrders: [{ id: 'sub-1', sku: 'sku-1', attr1: '红', afterSaleNum: 1 }],
        gifts: [],
        subBizType: '仅退款',
      });
    },
    getLogistics: async (targetId, workOrderNum) => {
      calls.push(['getLogistics', targetId, workOrderNum]);
      return ok({ packages: [] });
    },
    erpSearch: async (targetId, subOrderId) => {
      calls.push(['erpSearch', targetId, subOrderId]);
      return ok({ subOrderId, rows: { rows: orderRows } });
    },
    readAllErpLogistics: async (targetId, rows, options) => {
      assert.equal(rows, orderRows);
      assert.equal(options.requireAllRows, false);
      calls.push(['readAllErpLogistics', targetId]);
      return ok({ results: [] });
    },
    erpAftersale: async () => assert.fail('无退货单号不应查ERP售后'),
    productMatch: async () => assert.fail('仅退款不应查商品对应表'),
    productArchive: async () => assert.fail('仅退款不应查商品档案'),
    getErpShop: () => assert.fail('仅退款不需要ERP店铺映射'),
  };

  const result = await collectTicketTargetAware({
    detailTargetId: 'detail-tab',
    erpTargetId: 'erp-tab',
    workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS',
    type: '仅退款',
  }, dependencies);

  assert.deepEqual(calls, [
    ['readTicket', 'detail-tab', WORK_ORDER],
    ['erpSearch', 'erp-tab', 'sub-1'],
    ['readAllErpLogistics', 'erp-tab'],
    ['getLogistics', 'detail-tab', WORK_ORDER],
  ]);
  assert.equal(result.ticket.subOrders[0].id, 'sub-1');
  assert.deepEqual(result.collectErrors, ['product-detail: 跳过（工单类型=仅退款，无需核对商品明细）', 'erp-aftersale: 无退货快递单号，跳过']);
});

test('仅退款依次采集全部赠品子订单及其ERP物流', async () => {
  const calls = [];
  const dependencies = {
    readTicket: async () => ok({
      subOrders: [{ id: 'main-1' }],
      gifts: [{ id: 'gift-1' }, { id: 'gift-2' }],
      subBizType: '仅退款',
    }),
    erpSearch: async (_targetId, subOrderId) => {
      calls.push(['erpSearch', subOrderId]);
      return ok({ rows: { rows: [{ status: '待审核' }] } });
    },
    readAllErpLogistics: async () => {
      calls.push(['erpLogistics']);
      return ok({ results: [] });
    },
    getLogistics: async () => ok({ packages: [] }),
    erpAftersale: async () => assert.fail('无退货单号不应查ERP售后'),
    productMatch: async () => assert.fail('仅退款不应查商品对应表'),
    productArchive: async () => assert.fail('仅退款不应查商品档案'),
    getErpShop: () => assert.fail('仅退款不需要ERP店铺映射'),
  };

  const result = await collectTicketTargetAware({
    detailTargetId: 'detail-tab',
    erpTargetId: 'erp-tab',
    workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS',
    type: '仅退款',
  }, dependencies);

  assert.deepEqual(
    calls.filter(call => call[0] === 'erpSearch').map(call => call[1]),
    ['main-1', 'gift-1', 'gift-2']
  );
  assert.equal(calls.filter(call => call[0] === 'erpLogistics').length, 3);
  assert.deepEqual(result.giftErpSearches.map(item => item.subOrderId), ['gift-1', 'gift-2']);
  assert.equal(result.giftErpSearch.subOrderId, 'gift-1');
});

test('退货退款遍历全部主子订单和赠品，并复用同一ERP targetId', async () => {
  const calls = [];
  const dependencies = {
    readTicket: async () => ok({
      subOrders: [
        { id: 'sub-1', sku: 'sku-1', attr1: '红', afterSaleNum: 1 },
        { id: 'sub-2', sku: 'sku-2', attr1: '蓝', afterSaleNum: 1 },
      ],
      gifts: [{ id: 'gift-real-id', sku: 'gift-sku', attr1: '默认' }],
      returnTracking: 'SF1234567890',
      subBizType: '退货退款',
    }),
    getLogistics: async targetId => {
      calls.push(['getLogistics', targetId]);
      return ok({ packages: [] });
    },
    erpSearch: async (targetId, id) => {
      calls.push(['erpSearch', targetId, id]);
      return ok({ subOrderId: id, rows: [] });
    },
    readAllErpLogistics: async (targetId, _rows, options) => {
      calls.push(['erpLogistics', targetId, options.includeShipmentItems]);
      return ok({ results: [{ tracking: 'x' }] });
    },
    erpAftersale: async (targetId, tracking) => {
      calls.push(['erpAftersale', targetId, tracking]);
      return ok({ rows: [] });
    },
    productMatch: async (targetId, sku, attr1, shop) => {
      calls.push(['productMatch', targetId, sku, attr1, shop]);
      return ok({ matched: true, specCode: `code-${sku}` });
    },
    productArchive: async (targetId, code) => {
      calls.push(['productArchive', targetId, code]);
      return ok({ title: code, subItems: [] });
    },
    getErpShop: note => {
      assert.equal(note, '顺链-KGOS');
      return '顺链';
    },
  };

  const result = await collectTicketTargetAware({
    detailTargetId: 'detail-tab',
    erpTargetId: 'erp-tab',
    workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS',
    type: '退货退款',
  }, dependencies);

  assert.deepEqual(
    calls.filter(call => call[0] === 'erpSearch').map(call => call[2]),
    ['sub-1', 'sub-2', 'gift-real-id']
  );
  assert.equal(calls.every(call => !['erpSearch', 'erpLogistics', 'erpAftersale', 'productMatch', 'productArchive'].includes(call[0]) || call[1] === 'erp-tab'), true);
  assert.deepEqual(calls.filter(call => call[0] === 'erpLogistics').map(call => call[2]), [true, true, false]);
  assert.equal(result.productMatches.length, 2);
  assert.equal(result.giftProductMatch.specCode, 'code-gift-sku');
  assert.equal(result.erpLogistics.results.length, 3);
});

test('换货有退货单号时采集商品对应表、商品档案和ERP退货明细', async () => {
  const calls = [];
  const dependencies = {
    readTicket: async () => ok({
      subOrders: [{ id: 'sub-exchange', sku: 'sku-exchange', attr1: '规格A', afterSaleNum: 1 }],
      gifts: [],
      returnTracking: 'RETURN-EXCHANGE',
      subBizType: '换货',
    }),
    getLogistics: async () => ok({ packages: [] }),
    erpSearch: async () => ok({ rows: { rows: [{ status: '卖家已发货' }] } }),
    readAllErpLogistics: async () => ok({ results: [] }),
    erpAftersale: async (targetId, tracking) => {
      calls.push(['erpAftersale', targetId, tracking]);
      return ok({ rows: [] });
    },
    productMatch: async (targetId, sku, attr1, shop) => {
      calls.push(['productMatch', targetId, sku, attr1, shop]);
      return ok({ matched: true, specCode: 'SPEC-EXCHANGE' });
    },
    productArchive: async (targetId, specCode) => {
      calls.push(['productArchive', targetId, specCode]);
      return ok({ title: '换货商品', outerId: specCode, subItems: [] });
    },
    getErpShop: () => '百浩',
  };

  const result = await collectTicketTargetAware({
    detailTargetId: 'detail-tab',
    erpTargetId: 'erp-tab',
    workOrderNum: WORK_ORDER,
    accountNote: '百浩-RITEKOKO',
    type: '换货',
  }, dependencies);

  assert.deepEqual(calls, [
    ['productMatch', 'erp-tab', 'sku-exchange', '规格A', '百浩'],
    ['productArchive', 'erp-tab', 'SPEC-EXCHANGE'],
    ['erpAftersale', 'erp-tab', 'RETURN-EXCHANGE'],
  ]);
  assert.equal(result.productArchives[0].outerId, 'SPEC-EXCHANGE');
  assert.equal(result.collectErrors.some(error => error.includes('工单类型=换货')), false);
});

test('鲸灵详情读取失败立即抛错停止批次', async () => {
  const dependencies = {
    readTicket: async () => ({ success: false, error: '详情加载失败' }),
    getLogistics: async () => assert.fail('详情失败后不应继续'),
    erpSearch: async () => assert.fail('详情失败后不应继续'),
    readAllErpLogistics: async () => assert.fail('详情失败后不应继续'),
    erpAftersale: async () => assert.fail('详情失败后不应继续'),
    productMatch: async () => assert.fail('详情失败后不应继续'),
    productArchive: async () => assert.fail('详情失败后不应继续'),
    getErpShop: () => assert.fail('详情失败后不应继续'),
  };

  await assert.rejects(collectTicketTargetAware({
    detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS', type: '仅退款',
  }, dependencies), /read-ticket: 详情加载失败/);
});

test('鲸灵物流读取失败立即抛错停止批次', async () => {
  const dependencies = {
    readTicket: async () => ok({ subOrders: [], gifts: [], subBizType: '仅退款' }),
    getLogistics: async () => ({ success: false, error: '物流弹窗失败' }),
    erpSearch: async () => ok({}), readAllErpLogistics: async () => ok({ results: [] }),
    erpAftersale: async () => ok({}), productMatch: async () => ok({}),
    productArchive: async () => ok({}), getErpShop: () => '顺链',
  };
  await assert.rejects(collectTicketTargetAware({
    detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS', type: '仅退款',
  }, dependencies), /logistics: 物流弹窗失败/);
});

test('多子订单部分ERP搜索失败使用关键错误前缀，推理不得自动批准', async () => {
  const dependencies = {
    readTicket: async () => ok({
      subOrders: [{ id: 'sub-ok' }, { id: 'sub-fail' }],
      gifts: [],
      subBizType: '仅退款',
      afterSaleReason: '多拍/拍错/不想要',
    }),
    erpSearch: async (_targetId, id) => id === 'sub-ok'
      ? ok({ rows: { rows: [{ status: '待审核' }] } })
      : { success: false, error: '搜索失败' },
    readAllErpLogistics: async () => ok({ results: [] }),
    getLogistics: async () => ok({ packages: [] }),
    erpAftersale: async () => assert.fail('无退货单号'),
    productMatch: async () => assert.fail('仅退款不查商品'),
    productArchive: async () => assert.fail('仅退款不查商品'),
    getErpShop: () => assert.fail('仅退款不查店铺'),
  };
  const collected = await collectTicketTargetAware({
    detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS', type: '仅退款',
  }, dependencies);
  const decision = inferDecision({ collectedData: collected }, { type: '仅退款' });

  assert.equal(collected.collectErrors.some(error => error.startsWith('erp-search:')), true);
  assert.equal(decision.action, 'escalate');
});

test('排除补发后仅用原单物流，已授权的未发货和安全物流分支照常处理', async () => {
  for (const shipment of [
    { status: '待审核', trackings: [], tracking: '', logisticsText: '' },
    { status: '卖家已发货', trackings: ['ORIGINAL'], tracking: 'ORIGINAL', logisticsText: '已退回商家' },
  ]) {
    const original = {
      sid: '100', platformOrderIds: ['sub-1'], status: shipment.status,
      tracking: shipment.tracking, trackings: shipment.trackings,
    };
    const collected = await collectTicketTargetAware({
      detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
      accountNote: '顺链-KGOS', type: '仅退款',
    }, {
      readTicket: async () => ok({
        subOrders: [{ id: 'sub-1' }], gifts: [], subBizType: '仅退款',
        afterSaleReason: '多拍/拍错/不想要',
      }),
      erpSearch: async () => ok({
        subOrderId: 'sub-1', rows: { rows: [original], excludedReshipmentCount: 1 },
      }),
      readAllErpLogistics: async (target, rows) => {
        assert.equal(target, 'erp-tab');
        assert.deepEqual(rows, [original]);
        return ok({ results: [{ tracking: shipment.tracking, logisticsText: shipment.logisticsText }] });
      },
      getLogistics: async () => ok({ packages: [] }),
    });
    assert.deepEqual(collected.erpSearch.rows.rows, [original]);
    assert.equal(collected.collectErrors.some(error => error.startsWith('erp-search:')), false);
    const queueItem = { type: '仅退款' };
    const decision = inferDecision({ collectedData: collected }, queueItem);
    assert.equal(decision.action, 'approve');
    assert.equal(shouldAutoExecute(decision, collected, queueItem), true);
  }
});

test('普通待发货行与详情运单不符时保留逐行错误，已有门禁不能按全无单号放行', async () => {
  const row = { sid: '100', status: '待审核', platformOrderIds: ['sub-1'], trackings: [] };
  const failure = { rowIndex: 0, trackingMismatch: true, error: '物流详情运单号与原单行不一致' };
  const collected = await collectTicketTargetAware({
    detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER, type: '仅退款',
  }, {
    readTicket: async () => ok({ subOrders: [{ id: 'sub-1' }], gifts: [], afterSaleReason: '多拍/拍错/不想要' }),
    erpSearch: async () => ok({ subOrderId: 'sub-1', rows: { rows: [row] } }),
    readAllErpLogistics: async () => ok({ results: [failure] }),
    getLogistics: async () => ok({ packages: [] }),
  });
  assert.deepEqual(collected.erpLogistics.results, [failure]);
  assert.ok(collected.collectErrors.includes('erp-logistics(sub-1): ' + failure.error));
  const item = { type: '仅退款' };
  const decision = inferDecision({ collectedData: collected }, item);
  assert.equal(shouldAutoExecute(decision, collected, item), false);
});

test('排除补发后找不到原单或原单物流无法核验时保持人工处理', async () => {
  const original = { sid: '100', platformOrderIds: ['sub-1'], status: '待审核', trackings: [] };
  for (const rows of [[], [original]]) {
    const collected = await collectTicketTargetAware({
      detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
      accountNote: '顺链-KGOS', type: '仅退款',
    }, {
      readTicket: async () => ok({
        subOrders: [{ id: 'sub-1' }], gifts: [], subBizType: '仅退款',
        afterSaleReason: '多拍/拍错/不想要',
      }),
      erpSearch: async () => ok({
        subOrderId: 'sub-1', rows: { rows, excludedReshipmentCount: 1 },
      }),
      readAllErpLogistics: async () => {
        assert.equal(rows.length, 1, '原单缺失时不应尝试采集物流');
        return { success: false, error: '原单信息已变化' };
      },
      getLogistics: async () => ok({ packages: [] }),
    });
    assert.deepEqual(collected.erpSearch.rows.rows, rows);
    assert.equal(collected.erpLogistics, null);
    assert.match(collected.collectErrors[0], /^erp-search:.*排除.*补发/);
    const decision = inferDecision({ collectedData: collected }, { type: '仅退款', hint: '同意退款' });
    assert.equal(decision.action, 'escalate');
    assert.equal(decision.autoExecutionBlocked, true);
    assert.equal(decision.humanTriggeredExecutionAllowed, false);
    assert.match(decision.reason, rows.length ? /sub-1（原单物流未核实）/ : /sub-1（未找到原单）/);
    assert.deepEqual(decision.courierActions, []);
  }
});

test('跨子订单发现补发与原单共用运单或搜索核验失败时，评价指令不能放行', async () => {
  for (const searchConflict of [true, false]) {
    const collected = await collectTicketTargetAware({
      detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
      accountNote: '顺链-KGOS', type: '仅退款',
    }, {
      readTicket: async () => ok({
        subOrders: [{ id: 'sub-1' }, { id: 'sub-2' }], gifts: [],
        afterSaleReason: '多拍/拍错/不想要',
      }),
      erpSearch: async (_target, id, options) => {
        if (id === 'sub-1') {
          return ok({ subOrderId: id, rows: { rows: [{
            sid: '100', platformOrderIds: [id], status: '卖家已发货', tracking: 'SHARED',
          }] } });
        }
        if (searchConflict) return {
          success: false, error: '搜索核验失败', reshipmentVerificationError: '无法确认ERP列表已刷新为本次查询结果',
        };
        options.onExcludedReshipmentTrackings(['SHARED']);
        return ok({ subOrderId: id, rows: { excludedReshipmentCount: 1, rows: [{
          sid: '200', platformOrderIds: [id], status: '待审核',
        }] } });
      },
      readAllErpLogistics: async (_target, rows) => ok({
        results: [rows ? { tracking: '' } : { tracking: 'SHARED', logisticsText: '已退回商家' }],
      }),
      getLogistics: async () => ok({ packages: [] }),
    });
    assert.equal(collected.erpSearches[1]?.rows?.excludedReshipmentTrackings, undefined);
    assert.match(collected.erpReshipmentVerificationError, searchConflict ? /未?刷新|已刷新/ : /共用运单/);
    for (const hint of [undefined, '同意退款']) {
      const queueItem = { type: '仅退款', hint };
      const decision = inferDecision({ collectedData: collected }, queueItem);
      assert.equal(decision.action, 'escalate');
      assert.equal(decision.humanTriggeredExecutionAllowed, false);
      assert.equal(shouldAutoExecute(decision, collected, queueItem), false);
    }
  }
});

test('当前工单内收到停止信号后，不再继续ERP物流和后续子订单', async () => {
  const controller = new AbortController();
  const calls = [];
  const dependencies = {
    readTicket: async () => ok({
      subOrders: [{ id: 'sub-1' }, { id: 'sub-2' }],
      gifts: [],
      subBizType: '仅退款',
    }),
    erpSearch: async (_targetId, subOrderId, options) => {
      calls.push(['erpSearch', subOrderId]);
      assert.equal(options.abortSignal, controller.signal);
      controller.abort();
      return ok({ rows: [] });
    },
    readAllErpLogistics: async () => assert.fail('停止后不应继续读ERP物流'),
    getLogistics: async () => assert.fail('停止后不应继续读鲸灵物流'),
    erpAftersale: async () => assert.fail('停止后不应继续'),
    productMatch: async () => assert.fail('仅退款不查商品'),
    productArchive: async () => assert.fail('仅退款不查商品'),
    getErpShop: () => assert.fail('仅退款不查店铺'),
  };

  await assert.rejects(collectTicketTargetAware({
    detailTargetId: 'detail-tab', erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER,
    accountNote: '顺链-KGOS', type: '仅退款', abortSignal: controller.signal,
  }, dependencies), error => error && error.name === 'AbortError');

  assert.deepEqual(calls, [['erpSearch', 'sub-1']]);
});

test('缺少显式详情targetId或普通工单缺少ERP targetId时拒绝采集', async () => {
  await assert.rejects(
    collectTicketTargetAware({ erpTargetId: 'erp-tab', workOrderNum: WORK_ORDER }, {}),
    /detailTargetId/
  );
  await assert.rejects(
    collectTicketTargetAware({ detailTargetId: 'detail-tab', workOrderNum: WORK_ORDER, type: '仅退款' }, {
      readTicket: async () => ok({ subBizType: '仅退款' }),
    }),
    /erpTargetId/
  );
});

test('ERP tab存在多个候选时选择其中一个并锁定，显式指定仍校验', async () => {
  const targets = [
    { id: 'jl-tab', type: 'page', url: 'https://scrm.jlsupp.com/a' },
    { id: 'erp-1', type: 'page', url: 'https://viperp.superboss.cc/a' },
    { id: 'erp-2', type: 'page', url: 'https://viperp.superboss.cc/b' },
  ];

  assert.equal(await resolveUniqueErpTargetId({ getTargets: async () => targets }), 'erp-1');
  assert.equal(await resolveUniqueErpTargetId({ getTargets: async () => targets }, 'erp-2'), 'erp-2');
  await assert.rejects(resolveUniqueErpTargetId({ getTargets: async () => targets }, 'missing'), /指定ERP标签页不存在/);
});

test('ERP tab缺失时自动创建并锁定新target', async () => {
  const calls = [];
  const targetId = await resolveUniqueErpTargetId({
    getTargets: async () => [],
    createTarget: async url => {
      calls.push(['createTarget', url]);
      return { id: 'erp-created', type: 'page', url };
    },
    activateTarget: async id => calls.push(['activateTarget', id]),
  });

  assert.equal(targetId, 'erp-created');
  assert.deepEqual(calls, [
    ['createTarget', 'https://viperp.superboss.cc'],
    ['activateTarget', 'erp-created'],
  ]);
});
