'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { inferDecision } = require('../../lib/infer');
const { shouldAutoExecute } = require('../../lib/server/after-sales-auto-gate');
const { classifySimulation } = require('../../lib/server/after-sales-branch-history');

const queueItem = { type: '退货退款', source: 'scan' };

function fixture() {
  const tea = { name: '茉莉花茶味黑茶', specCode: 'TEA', qty: 8 };
  const coffees = [
    { name: '生椰拿铁', specCode: 'LATTE', qty: 5 },
    { name: '肉桂可可', specCode: 'COCOA', qty: 5 },
  ];
  const gifts = [
    { name: '饮料袋', specCode: 'BAG', qty: 3 },
    { name: '黑茶体验装', specCode: 'TRIAL', qty: 4 },
    { name: '单肩包', specCode: 'TRAVEL', qty: 1 },
  ];
  const packages = [
    { id: 'MAIN-TEA', sid: 'ERP-TEA', tracking: 'OUT-TEA', items: [tea], text: '签收 2026-11-29\n您的包裹已到达-商家退件仓' },
    { id: 'MAIN-COFFEE', sid: 'ERP-COFFEE', tracking: 'OUT-COFFEE', items: coffees, text: '快件已安排退回，换为运单 NEW-COFFEE，正在退回途中' },
  ];
  return {
    ticket: {
      workOrderStatus: '待处理',
      afterSaleReason: '七天无理由退货（不喜欢/不合适）',
      returnTracking: 'RETURN-GIFT',
      subOrders: packages.map(pkg => ({ id: pkg.id, afterSaleNum: 1 })),
      gifts: [{ id: 'GIFT' }],
    },
    erpSearches: packages.map(pkg => ({
      subOrderId: pkg.id,
      rows: { rows: [{ sid: pkg.sid, platformOrderIds: [pkg.id], trackings: [pkg.tracking] }] },
    })),
    erpLogistics: { results: packages.map(pkg => ({ sid: pkg.sid, tracking: pkg.tracking, logisticsText: pkg.text, shipmentItems: pkg.items })) },
    productArchives: packages.map(pkg => ({ subOrderId: pkg.id, subItems: pkg.items })),
    giftProductArchive: { subItems: gifts },
    erpAftersale: { rows: [{
      tracking: 'RETURN-GIFT',
      erpOrderId: 'ERP-AFTER',
      goodsStatus: '卖家已收到退货',
      returnQty: 8,
      items: gifts.map(item => ({ ...item, qtyGood: item.qty, qtyBad: 0 })),
    }] },
    collectErrors: [],
  };
}

function infer(collectedData) {
  return inferDecision({ mode: 'live', collectedData }, queueItem);
}

function assertOriginalReturnDecision(data) {
  const result = infer(data);
  const { steps, ...decision } = result;
  const original = infer({ ...data, erpLogistics: null });
  const { steps: originalSteps, ...originalDecision } = original;
  assert.deepEqual(decision, originalDecision);
  assert.ok(steps.length > originalSteps.length);
  return result;
}

test('主品两票原包裹明确退回加上客户寄回入库，逐规格相等时仅人工确认退款', () => {
  const collectedData = fixture();
  // 合单在多个子订单下被查到时也只能计同一运单一次。
  collectedData.erpSearches[0].rows.rows.push(collectedData.erpSearches[1].rows.rows[0]);
  const decision = infer(collectedData);
  assert.equal(decision.action, 'approve');
  assert.equal(decision.reasonCode, 'MIXED_RETURN_INTERCEPT_CONFIRMED');
  assert.match(decision.reason, /入库8件，原包裹明确退回18件/);
  assert.equal(decision.humanTriggeredExecutionAllowed, true);
  assert.equal(shouldAutoExecute(decision, collectedData, queueItem), false);
  assert.equal(classifySimulation({ decision, collectedData }, queueItem).branchId, 'refund_return.mixed_intercept.manual_approve');
});

test('同一规格可分两路退回，原包裹只按实际发货件数计入', () => {
  const data = fixture();
  data.erpLogistics.results[0].shipmentItems = [{ name: '茉莉花茶味黑茶', specCode: 'TEA', qty: 6 }];
  const customerReturn = data.erpAftersale.rows[0];
  customerReturn.items.push({ name: '茉莉花茶味黑茶', specCode: 'TEA', qtyGood: 2, qtyBad: 0 });
  customerReturn.returnQty += 2;
  const decision = infer(data);
  assert.equal(decision.action, 'approve');
  assert.ok(decision.steps.some(step => step.condition === '规格 TEA' && /应退8件，客户寄回入库2件，原包裹退回6件/.test(step.result)));
});

test('明确退回仍按原运单计数，物流提到客户退货单号与同规格超量均可通过', () => {
  const data = fixture();
  data.erpLogistics.results[1].logisticsText = '承运商已安排退回，换为退回单号 RETURN-GIFT';
  const customerReturn = data.erpAftersale.rows[0];
  customerReturn.items.push({ name: '生椰拿铁', specCode: 'LATTE', qtyGood: 2, qtyBad: 0 });
  customerReturn.returnQty += 2;

  const decision = infer(data);
  assert.equal(decision.action, 'approve');
  assert.equal(decision.reasonCode, 'MIXED_RETURN_INTERCEPT_CONFIRMED');
  assert.ok(decision.steps.some(step => step.condition === '规格 LATTE' && /应退5件，客户寄回入库2件，原包裹退回5件/.test(step.result)));
  assert.equal(shouldAutoExecute(decision, data, queueItem), false);
});

test('仅申请拦截、买家普通签收、改址待定和取消退回均不计入，仍缺时走原规则', () => {
  for (const logisticsText of [
    '收件人要求退回，等待发件人确认',
    '签收 2026-11-29\n买家已签收',
    '发件人拦截，快件将原路退回或更改派送地址！',
    '已安排退回，随后取消拦截，继续派送',
  ]) {
    const data = fixture();
    data.erpLogistics.results[1].logisticsText = logisticsText;
    const decision = assertOriginalReturnDecision(data);
    assert.equal(decision.action, 'escalate', logisticsText);
    assert.ok(decision.steps.some(step => /LATTE仍缺5件/.test(step.text)));
  }
});

test('一个 ERP 行有多票或旧记录缺少原包裹商品明细时走原规则', () => {
  const missingItems = fixture();
  delete missingItems.erpLogistics.results[1].shipmentItems;
  const multipleTrackings = fixture();
  multipleTrackings.erpSearches[1].rows.rows[0].trackings.push('OTHER');
  for (const data of [missingItems, multipleTrackings]) {
    const decision = assertOriginalReturnDecision(data);
    assert.ok(decision.steps.some(step => step.condition === '原包裹 OUT-COFFEE' && /无法唯一核实/.test(step.result)));
  }
});

test('一个规格的超量不能补另一个规格的缺件', () => {
  const data = fixture();
  data.erpLogistics.results[1].shipmentItems = [
    { name: '生椰拿铁', specCode: 'LATTE', qty: 6 },
    { name: '肉桂可可', specCode: 'COCOA', qty: 4 },
  ];
  const decision = assertOriginalReturnDecision(data);
  assert.equal(decision.action, 'escalate');
  assert.ok(decision.steps.some(step => /COCOA仍缺1件/.test(step.text)));
});

test('两路核对仍不足时保留原来的单商品部分退货金额建议', () => {
  const data = fixture();
  data.ticket.subOrders = [data.ticket.subOrders[0]];
  data.ticket.gifts = [];
  data.ticket.amount = 80;
  data.productArchives = [data.productArchives[0]];
  data.productMatches = [{ subOrderId: 'MAIN-TEA', specCode: 'TEA', matched: true }];
  data.erpSearches = [data.erpSearches[0]];
  data.erpLogistics.results[0].shipmentItems = [{ name: '茉莉花茶味黑茶', specCode: 'TEA', qty: 1 }];
  const customerReturn = data.erpAftersale.rows[0];
  customerReturn.items = [{ name: '茉莉花茶味黑茶', specCode: 'TEA', qtyGood: 2, qtyBad: 0 }];
  customerReturn.returnQty = 2;

  const decision = assertOriginalReturnDecision(data);
  assert.equal(decision.reasonCode, 'PARTIAL_RETURN_AMOUNT_MANUAL');
  assert.equal(decision.refundAmountRecommendation.recommendedAmount, 20);
});
