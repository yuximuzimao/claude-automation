'use strict';
/**
 * infer.js - 规则推理引擎（只查信息，不执行操作）
 *
 * 架构说明：
 *   inferDecision(sim, queueItem)  — 主入口：校验 + 路由
 *   inferRefundOnly(ctx)           — flow-5.2/5.3 仅退款（独立函数）
 *   inferRefundReturn(ctx)         — flow-5.1 退货退款（独立函数）
 *
 * 数据合约见 docs/collect-schema.md。
 * 变更任一读取字段必须同步更新该文档。
 */

const { hasConfirmedReturn, RETURN_OR_REDIRECT, SIGNED_KEYWORDS, YIZHAN_KEYWORDS, EXEMPT_ACCESSORY_KEYWORDS, NON_MERCHANT_REASONS, MERCHANT_FAULT_REASONS, REMIND_HOURS, SAFETY_MARGIN_HOURS } = require('./constants');
const { proveReturnItems } = require('./return-item-proof');
const { DEFINITELY_UNSHIPPED_STATUSES, getGiftShipmentState } = require('./gift-shipment-status');
const { mergeExternalLogisticsIntoErp } = require('./external-logistics-baidu');
const { resolveSkuPricing } = require('./sku-pricing');
const { isOfflineExchange } = require('./jl/after-sale-type');

// 解析 urgency 字符串（如 "1天3小时" / "3小时"）为总小时数
function parseUrgencyHours(urgency) {
  if (!urgency) return null;
  const dayMatch = urgency.match(/(\d+)天/);
  const hourMatch = urgency.match(/(\d+)小时/);
  return ((dayMatch ? parseInt(dayMatch[1]) : 0) * 24) + (hourMatch ? parseInt(hourMatch[1]) : 0);
}

// 判断是否有包裹签收超过指定天数（从物流文本解析签收时间）
// 返回 { overdue: boolean, days: number, signedAt: string|null }
function checkSignedOverDays(cd, days) {
  const packages = (cd.logistics && cd.logistics.packages) || [];
  const signRegex = /签收\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})/;

  for (const pkg of packages) {
    const m = (pkg.text || '').match(signRegex);
    if (!m) continue;
    const signedAt = new Date(m[1]);
    if (isNaN(signedAt.getTime())) continue;
    const diffDays = (Date.now() - signedAt.getTime()) / (1000 * 60 * 60 * 24);
    if (diffDays > days) {
      return { overdue: true, days: Math.floor(diffDays), signedAt: m[1] };
    }
  }
  return { overdue: false, days: 0, signedAt: null };
}

// 返回所有 ERP 行数据（见 docs/collect-schema.md）
function getErpRows(cd, field) {
  // 主品 ERP：优先合并 erpSearches（所有子订单），fallback 到 erpSearch（向后兼容）
  if (field === 'erpSearch' && cd.erpSearches && cd.erpSearches.length > 0) {
    return cd.erpSearches.flatMap(s => (s.rows && s.rows.rows) || []);
  }
  // 赠品 ERP：优先合并 giftErpSearches（所有赠品子订单），fallback 到 giftErpSearch
  if (field === 'giftErpSearch' && cd.giftErpSearches && cd.giftErpSearches.length > 0) {
    return cd.giftErpSearches.flatMap(s => (s.rows && s.rows.rows) || []);
  }
  return (cd[field] && cd[field].rows && cd[field].rows.rows) || [];
}

function getRowTrackings(row) {
  const trackings = [
    ...((row && Array.isArray(row.trackings)) ? row.trackings : []),
    row && row.tracking,
  ];
  return [...new Set(trackings.filter(Boolean))];
}

function getPackageTracking(pkg) {
  const match = ((pkg && pkg.text) || '').match(/物流单号[：:]\s*\n?(\S+)/);
  return match ? match[1] : null;
}

function observeGiftOutboundLogistics(cd) {
  const rows = getErpRows(cd, 'giftErpSearch');
  const trackings = [...new Set(rows.flatMap(getRowTrackings))];
  const erpResults = (cd.erpLogistics && Array.isArray(cd.erpLogistics.results))
    ? cd.erpLogistics.results
    : [];

  const packages = trackings.map(tracking => {
    const matchingResults = erpResults.filter(result => result && result.tracking === tracking);
    const logisticsTexts = matchingResults
      .map(result => String(result.logisticsText || '').trim())
      .filter(Boolean);
    const returned = logisticsTexts.some(hasConfirmedReturn);
    const returnedSigned = logisticsTexts.some(text =>
      /已退回签收|退回签收|退回商家后.*签收/.test(text)
    );
    const interceptSucceeded = logisticsTexts.some(text =>
      /拦截成功|成功拦截|拒收成功|已拒收/.test(text)
    );
    const signed = !returned && !interceptSucceeded && logisticsTexts.some(text =>
      SIGNED_KEYWORDS.some(keyword => text.includes(keyword))
      || /已投递|已领取|已派送至本人/.test(text)
    );
    const yizhan = !returned && !signed && logisticsTexts.some(text =>
      YIZHAN_KEYWORDS.some(keyword => text.includes(keyword))
    );
    return {
      tracking,
      returned,
      returnedSigned,
      interceptSucceeded,
      signed,
      yizhan,
      hasLogistics: logisticsTexts.length > 0,
    };
  });

  return {
    trackings,
    packages,
    returnedCount: packages.filter(pkg => pkg.returned).length,
    returnedSignedCount: packages.filter(pkg => pkg.returnedSigned).length,
    interceptSucceededCount: packages.filter(pkg => pkg.interceptSucceeded).length,
    signedCount: packages.filter(pkg => pkg.signed).length,
    yizhanCount: packages.filter(pkg => pkg.yizhan).length,
    inTransitCount: packages.filter(pkg => pkg.hasLogistics && !pkg.returned && !pkg.signed && !pkg.yizhan).length,
    unknownCount: packages.filter(pkg => !pkg.hasLogistics).length,
    allReturned: packages.length > 0 && packages.every(pkg => pkg.returned),
    allReturnedSigned: packages.length > 0 && packages.every(pkg => pkg.returnedSigned),
    allInterceptSucceeded: packages.length > 0 && packages.every(pkg => pkg.interceptSucceeded),
  };
}

function summarizeGiftOutboundState(giftOutbound) {
  const packageCount = giftOutbound && giftOutbound.packages ? giftOutbound.packages.length : 0;
  if (!packageCount) return '赠品未取得可核验运单号';
  if (giftOutbound.allReturnedSigned) return `赠品${packageCount}个包裹均已退回签收`;
  if (giftOutbound.allReturned) return `赠品${packageCount}个包裹均已进入明确退回链路`;

  if (packageCount === 1) {
    const pkg = giftOutbound.packages[0];
    if (pkg.returnedSigned) return '赠品1个包裹已退回签收';
    if (pkg.returned) return '赠品1个包裹已进入退回链路';
    if (pkg.signed) return '赠品1个包裹已签收，暂无退回证据';
    if (pkg.yizhan) return '赠品1个包裹在驿站待取，暂无退回证据';
    if (pkg.hasLogistics) return '赠品1个包裹仍在运输，暂无退回证据';
    return '赠品1个包裹暂无可核验物流状态';
  }

  const parts = [];
  if (giftOutbound.returnedSignedCount) parts.push(`${giftOutbound.returnedSignedCount}个已退回签收`);
  const returningCount = giftOutbound.returnedCount - giftOutbound.returnedSignedCount;
  if (returningCount > 0) parts.push(`${returningCount}个已进入退回链路`);
  if (giftOutbound.signedCount) parts.push(`${giftOutbound.signedCount}个已签收未退回`);
  if (giftOutbound.yizhanCount) parts.push(`${giftOutbound.yizhanCount}个驿站待取`);
  if (giftOutbound.inTransitCount) parts.push(`${giftOutbound.inTransitCount}个仍在运输`);
  if (giftOutbound.unknownCount) parts.push(`${giftOutbound.unknownCount}个物流状态未知`);

  const suffix = giftOutbound.returnedCount === 0
    ? '，暂无退回证据'
    : giftOutbound.returnedCount < packageCount
      ? '，仍有包裹未退回'
      : '';
  return `赠品${packageCount}个包裹：${parts.join('、')}${suffix}`;
}

const NOT_PICKED_UP_KEYWORDS = ['未揽收', '等待揽收', '尚未揽收'];
const ACTUAL_SHIPMENT_RE = /揽收|在途|派件|签收|入站|到达|离开|运输/;
// 「菜鸟」也可能只是物流公司名称。这里用明确的发件、送达或待取节点核对未揽收。
const REFUSAL_DELIVERY_KEYWORDS = [...SIGNED_KEYWORDS, ...YIZHAN_KEYWORDS.filter(word => word !== '菜鸟'),
  '已发出', '已发往', '已收件', '已投递', '已领取', '已派送至本人'];

function evaluateRefundOnlyTrackings(cd, rows) {
  const trackings = [...new Set(rows.flatMap(getRowTrackings))];
  const erpResults = mergeExternalLogisticsIntoErp(cd);
  const packages = (cd.logistics && cd.logistics.packages) || [];
  const packageTrackings = packages.map(getPackageTracking).filter(Boolean);
  const missingFromErpRows = packageTrackings.filter(tracking => !trackings.includes(tracking));

  const outcomes = trackings.map(tracking => {
    const texts = [
      ...erpResults.filter(result => result.tracking === tracking).map(result => result.logisticsText || ''),
      ...packages.filter(pkg => getPackageTracking(pkg) === tracking).map(pkg => pkg.text || ''),
    ].filter(Boolean);
    const hasReturn = texts.some(hasConfirmedReturn);
    if (hasReturn) return { tracking, outcome: 'returned' };

    const hasNotPickedUp = texts.some(text => NOT_PICKED_UP_KEYWORDS.some(keyword => text.includes(keyword)));
    const hasActualShipment = texts.some(text => {
      let withoutNotPickedUp = text;
      NOT_PICKED_UP_KEYWORDS.forEach(keyword => {
        withoutNotPickedUp = withoutNotPickedUp.split(keyword).join('');
      });
      return ACTUAL_SHIPMENT_RE.test(withoutNotPickedUp)
        || (cd.ticket?.afterSaleReason === '拒收' && REFUSAL_DELIVERY_KEYWORDS.some(word => text.includes(word)));
    });
    if (hasActualShipment) return { tracking, outcome: 'shipped' };
    if (hasNotPickedUp && !texts.some(text => text.includes(RETURN_OR_REDIRECT) || text.includes('不同意退回'))) {
      return { tracking, outcome: 'not_picked_up' };
    }
    return { tracking, outcome: 'unknown' };
  });

  return { trackings, outcomes, missingFromErpRows };
}

// 聚合所有行的发货状态，替代只读第一行的 getErpStatus()
// 已发货状态：卖家已发货 / 交易成功 / 交易关闭（订单已关闭但曾是发货状态）
// 无快递单号时可确认未发货的状态：待审核 / 待打印快递单 / 待发货
function getAggregatedErpStatus(cd, field) {
  const rows = getErpRows(cd, field);
  if (!rows.length) return { raw: null, statuses: [], hasShipped: false, allNotShipped: false, hasTracking: false };
  const statuses = [...new Set(rows.map(r => r.status).filter(Boolean))];
  const SHIPPED = ['卖家已发货', '交易成功', '交易关闭'];
  return {
    raw: rows[0].status || null,
    statuses,
    hasShipped: statuses.some(s => SHIPPED.includes(s)),
    allNotShipped: statuses.length > 0 && statuses.every(s => DEFINITELY_UNSHIPPED_STATUSES.has(s)),
    hasTracking: rows.some(r => !!(r.tracking || (r.trackings && r.trackings.length))),
  };
}

// 检查所有包裹是否都有退回物流节点
function allPackagesReturned(packages) {
  if (!packages || !packages.length) return false;
  return packages.every(pkg => hasConfirmedReturn(pkg.text));
}

// 检查是否有包裹已被买家签收（且无退回节点）
function anyPackageSignedByBuyer(packages) {
  if (!packages || !packages.length) return false;
  return packages.some(pkg => {
    const text = pkg.text || '';
    const hasReturn = hasConfirmedReturn(text);
    const hasSigned = SIGNED_KEYWORDS.some(kw => text.includes(kw));
    return hasSigned && !hasReturn;
  });
}

function approve(reason, rulesApplied) {
  return { action: 'approve', reason, confidence: 'high', rulesApplied: rulesApplied || [], warnings: [] };
}

function reject(reason, warnings, rulesApplied) {
  return { action: 'reject', reason, confidence: 'high', warnings: warnings || [], rulesApplied: rulesApplied || [] };
}

const INTERCEPT_REJECT_REASON_TRANSIT = '已通知快递拦截暂未退回';
const INTERCEPT_REJECT_REASON_STATION = '已到驿站待取件';
const INTERCEPT_REJECT_DETAIL = '订单已发出，已通知快递拦截暂未退回，等快递退返回我司后再退款';

function withInterceptRejectCopy(decision, rejectReason) {
  return {
    ...decision,
    rejectReason,
    rejectDetail: INTERCEPT_REJECT_DETAIL,
  };
}

const INTERCEPT_ACTION_REASON_CODES = new Set([
  'INTERCEPT_WAITING',
  'INTERCEPT_TIMEOUT',
  'MIXED_SIGNED_INTERCEPTABLE',
  'GIFT_INTERCEPTABLE_AFTER_MAIN_RETURNED',
]);

const RETURN_WAIT_RULE_SUMMARIES = new Set([
  '未入库+剩余>12h→等待重查',
  '有记录未入库+剩余>12h→等待重查',
  '未入库+剩余≤12h→拒绝',
  '有记录未入库+剩余≤12h→拒绝',
]);

function classifyCourierTracking(cd, tracking) {
  const target = String(tracking || '');
  const texts = [
    ...((cd.erpLogistics && Array.isArray(cd.erpLogistics.results))
      ? cd.erpLogistics.results.filter(result => String(result?.tracking || '') === target).map(result => result.logisticsText || '')
      : []),
    ...((cd.logistics && Array.isArray(cd.logistics.packages))
      ? cd.logistics.packages.filter(pkg => getPackageTracking(pkg) === target).map(pkg => pkg.text || '')
      : []),
  ].filter(Boolean).map(String);
  if (texts.some(hasConfirmedReturn)) return 'returned';
  if (texts.some(text => SIGNED_KEYWORDS.some(keyword => text.includes(keyword)))) return 'signed';
  if (texts.some(text => YIZHAN_KEYWORDS.some(keyword => text.includes(keyword)))) return 'yizhan';
  if (texts.some(text => NOT_PICKED_UP_KEYWORDS.some(keyword => text.includes(keyword)))) return 'not_picked_up';
  if (texts.some(text => ACTUAL_SHIPMENT_RE.test(text))) return 'transit';
  return 'unknown';
}

function allCollectedTrackings(cd) {
  return [...new Set([
    ...getErpRows(cd, 'erpSearch').flatMap(getRowTrackings),
    ...getErpRows(cd, 'giftErpSearch').flatMap(getRowTrackings),
  ])];
}

const UNKNOWN_REFUND_TRACKING_STEP = '上报 → 有快递单号但物流结果不明';

function refundTrackingReviewActions(cd, outcomes) {
  return outcomes.map(({ tracking, outcome }) => {
    const status = outcome === 'returned' || outcome === 'not_picked_up'
      ? outcome : classifyCourierTracking(cd, tracking);
    return { type: 'intercept', tracking, status: status === 'unknown' ? 'logistics_unverified' : status, source: 'branch' };
  });
}

// 旧记录只在读取展示时补行动，按当时实际走到的末步识别分支。
function withLegacyRefundTrackingActions(sim) {
  const decision = sim.decision;
  const lastStep = decision?.steps?.at(-1);
  if (decision?.action !== 'escalate' || lastStep?.type !== 'branch'
    || lastStep.text !== UNKNOWN_REFUND_TRACKING_STEP || decision.courierActions?.length
    || !sim.collectedData) return sim;
  const cd = sim.collectedData;
  const rows = [...getErpRows(cd, 'erpSearch'), ...getErpRows(cd, 'giftErpSearch')];
  const { outcomes } = evaluateRefundOnlyTrackings(cd, rows);
  return { ...sim, decision: { ...decision, courierActions: refundTrackingReviewActions(cd, outcomes) } };
}

function buildCourierActions(cd, ticket, decision, queueItem) {
  if (!decision || !cd) return [];
  const summaryTexts = (decision.rulesApplied || []).map(rule => String(rule?.summary || ''));
  const explicitTrackings = Array.isArray(decision.interceptTrackings)
    ? [...new Set(decision.interceptTrackings.filter(Boolean).map(String))]
    : [];
  const safeRefundApprove = queueItem?.type === '仅退款'
    && decision.action === 'approve'
    && summaryTexts.includes('全部ERP行逐行核验通过→同意退款');
  const interceptBranch = explicitTrackings.length > 0
    || INTERCEPT_ACTION_REASON_CODES.has(String(decision.reasonCode || ''))
    || safeRefundApprove;
  const actions = [];
  if (interceptBranch) {
    const trackings = explicitTrackings.length ? explicitTrackings : allCollectedTrackings(cd);
    const safeTrackingOutcomes = safeRefundApprove
      ? evaluateRefundOnlyTrackings(cd, [
        ...getErpRows(cd, 'erpSearch'),
        ...getErpRows(cd, 'giftErpSearch'),
      ]).outcomes
      : [];
    const outcomeByTracking = new Map(safeTrackingOutcomes.map(item => [String(item.tracking), item.outcome]));
    for (const tracking of trackings) {
      actions.push({
        type: 'intercept',
        tracking,
        status: outcomeByTracking.get(String(tracking)) || classifyCourierTracking(cd, tracking),
        source: 'branch',
      });
    }
  }
  const returnWaitBranch = decision.reasonCode === 'WAREHOUSE_NOT_RECEIVED'
    || summaryTexts.some(summary => RETURN_WAIT_RULE_SUMMARIES.has(summary));
  if (returnWaitBranch && String(ticket?.returnTracking || '').trim()) {
    actions.push({
      type: 'return_wait',
      tracking: String(ticket.returnTracking).trim(),
      status: 'waiting_receipt',
      source: 'customer_return',
    });
  }
  return actions;
}

// 有拦截记录时不创建重复拦截提醒
function interceptWarnings(cd) {
  return cd.intercepted ? [] : ['需创建快递拦截提醒'];
}

function escalate(reason, extra) {
  return { action: 'escalate', reason, confidence: 'low', rulesApplied: [], warnings: [], ...extra };
}

function summarizeReceivedReturnItems(cd) {
  const grouped = new Map();
  const receivedRows = (cd.erpAftersale?.rows || []).filter(row =>
    String(row?.goodsStatus || '').includes('卖家已收到退货')
  );
  for (const row of receivedRows) {
    for (const item of row.items || []) {
      const name = String(item?.name || item?.specCode || '未知商品').trim();
      const current = grouped.get(name) || { qtyGood: 0, qtyBad: 0 };
      current.qtyGood += Number(item?.qtyGood) || 0;
      current.qtyBad += Number(item?.qtyBad) || 0;
      grouped.set(name, current);
    }
  }
  if (!grouped.size) return '尚未取得已收货商品明细';
  return [...grouped.entries()].map(([name, qty]) => {
    const parts = [];
    if (qty.qtyGood) parts.push(`良品${qty.qtyGood}件`);
    if (qty.qtyBad) parts.push(`次品${qty.qtyBad}件`);
    return `${name}（${parts.join('、') || '数量为0'}）`;
  }).join('、');
}

function appendCurrentReturnEvidenceSteps(s, cd) {
  const proof = proveReturnItems(cd);
  const namesBySpec = new Map();
  const rememberItems = items => {
    for (const item of items || []) {
      const specCode = String(item?.specCode || '').trim();
      const name = String(item?.name || '').trim();
      if (specCode && name && !namesBySpec.has(specCode)) namesBySpec.set(specCode, name);
    }
  };
  for (const archive of cd.productArchives || []) rememberItems(archive?.subItems);
  rememberItems(cd.productArchive?.subItems);
  rememberItems(cd.giftProductArchive?.subItems);
  for (const row of cd.erpAftersale?.rows || []) rememberItems(row?.items);

  const expected = proof.expectedBySpec || {};
  const receivedGood = proof.receivedGoodBySpec || {};
  const receivedBad = proof.receivedBadBySpec || {};
  const specCodes = [...new Set([
    ...Object.keys(expected),
    ...Object.keys(receivedGood),
    ...Object.keys(receivedBad),
  ])].sort();

  s({ type: 'read', label: 'ERP已收货退货明细', value: summarizeReceivedReturnItems(cd) });
  if (specCodes.length) {
    const comparison = specCodes.map(specCode => {
      const name = namesBySpec.get(specCode) || specCode;
      const parts = [
        `当前工单应退${Number(expected[specCode]) || 0}件`,
        `ERP良品${Number(receivedGood[specCode]) || 0}件`,
      ];
      const badQty = Number(receivedBad[specCode]) || 0;
      if (badQty) parts.push(`ERP次品${badQty}件`);
      return `${name}[${specCode}]：${parts.join('、')}`;
    }).join('；');
    s({ type: 'read', label: '当前工单 ↔ ERP逐规格对应', value: comparison });
  } else {
    s({ type: 'read', label: '当前工单 ↔ ERP逐规格对应', value: '当前已取得数据中没有可对应的规格明细' });
  }
  if ((proof.missingFacts || []).length) {
    s({ type: 'read', label: '当前退货证据缺失项', value: [...new Set(proof.missingFacts)].join('；') });
  }
  s({
    type: 'read',
    label: '对应关系说明',
    value: '平台点名的关联工单资料缺失；以上仅展示当前工单与ERP已取得证据，不能据此单独判断多退、少退或是否应退款',
  });
}

function merchantReturnApplicationRejectionGuidance(afterSaleReason, buyerRemark, imageCount) {
  const reason = String(afterSaleReason || '').trim();
  const remark = String(buyerRemark || '').trim();
  const hasImages = Number(imageCount) > 0;
  if (reason.includes('瑕疵') && /试用|不适合|不喜欢|不太适合/.test(remark)) {
    return `客户说明偏向试用后的个人感受，未具体描述瑕疵点；请核对${hasImages ? '售后图片能否清晰证明具体瑕疵' : '客户是否能补充具体瑕疵凭证'}，不能证明时可按“商责主张与说明不一致、凭证不足”方向拒绝`;
  }
  if ((reason.includes('质量') || reason.includes('瑕疵')) && /过敏|不适|刺痛|发红/.test(remark)) {
    return `客户仅描述个体使用后的不适反应，暂不能直接证明商品存在质量问题；请核对${hasImages ? '图片及其他凭证是否能证明产品本身异常' : '是否有能证明产品本身异常的凭证'}，不能证明时可按“未证明商品质量责任”方向拒绝`;
  }
  return `围绕客户主张是否具体、售后说明是否与所选商责原因一致、${hasImages ? '图片能否直接证明商品责任' : '是否缺少能证明商品责任的凭证'}进行核实；无法证明商责时优先拒绝退货`;
}

function inferManualReturnReview({ cd, ticket, queueItem, s, fin, isMerchantFault }) {
  const type = queueItem.type;
  const isExchange = type === '换货';
  const reviewTitle = isMerchantFault
    ? (isExchange ? '商责换货' : '商责退货退款')
    : '换货';
  const recommendedActionLabel = isExchange ? '同意换货' : '同意退款';
  const merchantReasonText = isMerchantFault
    ? `，售后原因「${ticket.afterSaleReason || '未知'}」`
    : '';
  const manualReasons = [
    ...(isMerchantFault ? ['商责'] : []),
    ...(isExchange ? ['换货'] : []),
  ];

  s({ type: 'read', label: '人工确认类型', value: reviewTitle });
  s({ type: 'read', label: '退货快递单号', value: ticket.returnTracking || '无' });

  if (!ticket.returnTracking) {
    const rawPlatformStage = cd.platformStage && cd.platformStage.raw
      ? String(cd.platformStage.raw)
      : '';
    if (isMerchantFault && !isExchange && rawPlatformStage === '商家-待处理') {
      const merchantReason = ticket.afterSaleReason || '未知';
      const platformStage = rawPlatformStage;
      const buyerRemark = String(ticket.buyerRemark || '').trim();
      const imageCount = Number(ticket.imageCount) || 0;
      const customerClaimsReturned = /寄回|退回|寄出/.test(buyerRemark);
      const rejectionGuidance = merchantReturnApplicationRejectionGuidance(
        merchantReason,
        buyerRemark,
        imageCount,
      );
      s({ type: 'read', label: '平台阶段', value: platformStage });
      s({ type: 'read', label: '客户商责主张', value: merchantReason });
      s({ type: 'read', label: '售后说明', value: buyerRemark || '无' });
      s({ type: 'read', label: '售后图片', value: imageCount ? `${imageCount}张（内容需人工核实）` : '无' });
      s({ type: 'read', label: '建议拒绝方向', value: rejectionGuidance });
      s({ type: 'branch', text: '商责退货申请尚无退货单号 → 优先推荐人工拒绝退货；确认确属商责且无法合理拒绝时才同意退货' });
      return fin({
        action: 'reject',
        reason: `【商责退货申请｜只推荐不执行】客户以「${merchantReason}」申请退货，当前处于「${platformStage}」且尚无退货单号；客户需先获商家同意才能填写单号，因此无单号属于正常申请阶段。优先建议拒绝退货，请人工根据客户填写内容寻找合理拒绝理由。拒绝方向：${rejectionGuidance}。只有核实确属商责且无法合理拒绝时才同意退货。`,
        confidence: 'high',
        requiresHumanReview: true,
        autoExecutionBlocked: true,
        humanTriggeredExecutionAllowed: false,
        manualReviewKind: 'merchant_refund_return_application_reject',
        manualReviewReasons: ['商责', '退货申请'],
        recommendedActionLabel: '拒绝退货',
        manualRejectionGuidance: rejectionGuidance,
        reasonCode: 'MERCHANT_RETURN_APPLICATION_REVIEW',
        rulesApplied: [{
          doc: 'flow-5.1',
          section: '商责退货申请阶段',
          summary: '商责退货申请无单号→优先推荐人工拒绝退货',
        }],
        warnings: [
          '⚠️ 仅推荐拒绝退货，不提供系统执行；请人工根据客户填写的原因寻找平台可成立的拒绝理由',
          `建议拒绝方向：${rejectionGuidance}`,
          '客户选择商责原因不等于商责已经确认；请人工核实售后凭证',
          '只有确认确属商责且无法合理拒绝时，才改为同意退货',
          ...(imageCount ? [`售后图片共${imageCount}张：系统只记录数量，不判断图片内容`] : []),
          ...(customerClaimsReturned ? ['客户说明提到已寄回，但平台尚未授权退货且无退货单号，请核实是否为私下寄回'] : []),
        ],
      });
    }
    if (isMerchantFault && !isExchange) {
      const stageLabel = rawPlatformStage || '未读取';
      s({ type: 'read', label: '平台阶段', value: stageLabel });
      s({ type: 'branch', text: '商责退货退款无退货单号，但无法确认仍处于商家待处理的申请阶段 → 人工确认流程阶段' });
      return fin(escalate(`【商责退货退款｜流程阶段待确认】当前平台阶段「${stageLabel}」且无退货单号，无法确认这是待审核的退货申请还是后续流程异常；请先人工确认平台阶段，再判断拒绝或同意退货。`, {
        requiresHumanReview: true,
        autoExecutionBlocked: true,
        humanTriggeredExecutionAllowed: false,
        manualReviewKind: 'merchant_refund_return_no_tracking',
        manualReviewReasons: ['商责'],
        rulesApplied: [{
          doc: 'flow-5.1',
          section: '商责退货申请阶段',
          summary: '商责退货退款无退货单号→人工处理',
        }],
        warnings: ['平台阶段不是明确的「商家-待处理」，不能套用退货申请优先拒绝规则'],
      }));
    }
    if (isMerchantFault && isExchange) {
      const merchantReason = ticket.afterSaleReason || '未知';
      s({ type: 'branch', text: `客户申请「${merchantReason}」退货，尚未提供退货单号 → 人工核实商责情况` });
      return fin(escalate(`【商责换货｜人工确认】客户申请「${merchantReason}」退货，请确认商责情况是否属实，需人工处理。`, {
        requiresHumanReview: true,
        autoExecutionBlocked: true,
        humanTriggeredExecutionAllowed: false,
        manualReviewKind: 'merchant_exchange_no_tracking',
        manualReviewReasons: manualReasons,
        rulesApplied: [{
          doc: 'flow-5.4',
          section: '商责换货申请阶段',
          summary: '商责换货无退货单号→人工核实商责情况',
        }],
        warnings: [`⚠️ 请人工确认售后原因「${merchantReason}」是否属于商责`],
      }));
    }
    s({ type: 'branch', text: `${reviewTitle}无退货单号，无法核验退回商品 → 人工处理` });
    return fin(escalate(`【${reviewTitle}｜人工确认】无退货单号${merchantReasonText}，无法核验客户实际退回商品，请人工处理`, {
      requiresHumanReview: true,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: false,
      manualReviewKind: isMerchantFault
        ? (isExchange ? 'merchant_exchange_no_tracking' : 'merchant_refund_return_no_tracking')
        : 'exchange_no_tracking',
      manualReviewReasons: manualReasons,
      rulesApplied: [{
        doc: isExchange ? 'flow-5.4' : 'INDEX.md',
        section: '人工确认',
        summary: `${reviewTitle}无退货单号→人工处理`,
      }],
      warnings: [`⚠️ ${reviewTitle}缺少退货核验依据，请人工打开工单确认后处理`],
    }));
  }

  const proof = proveReturnItems(cd);
  const receivedSummary = summarizeReceivedReturnItems(cd);
  const outcomeLabels = {
    exact: '规格、数量及良次品核对一致',
    excess: '存在多退商品',
    short: '存在少退商品',
    damaged: '退回商品含次品',
    unmatched: '退回商品规格与订单不符',
    incomplete: `核验依据不完整：${(proof.missingFacts || []).join('；') || '未知缺失项'}`,
  };
  const outcomeLabel = outcomeLabels[proof.outcome] || `核验结果未知（${proof.outcome || 'unknown'}）`;
  s({ type: 'read', label: '仓库实际退回', value: receivedSummary });
  s({ type: 'check', condition: '退回商品严格核验', result: outcomeLabel });

  if (proof.outcome === 'exact') {
    const manualReviewKind = isMerchantFault
      ? (isExchange ? 'merchant_exchange_return_exact' : 'merchant_refund_return_exact')
      : 'exchange_return_exact';
    const summary = isMerchantFault
      ? (isExchange
        ? '商责换货退回核验通过→推荐人工同意换货'
        : '商责退货退款核验通过→推荐人工同意退款')
      : '换货退回核验通过→推荐人工同意换货';
    const consequence = isExchange
      ? '同意后会生成新的发货单；还必须确认正确商品没有被提前人工补发'
      : '商责案件涉及责任及罚款风险';
    s({ type: 'branch', text: `退回商品核对无误 → 推荐人工确认后${recommendedActionLabel}，禁止无人自动执行` });
    return fin({
      action: 'approve',
      reason: `【${reviewTitle}｜推荐人工${recommendedActionLabel}】退回商品核对无误：${receivedSummary}${merchantReasonText}；${consequence}，请人工核对后再执行`,
      confidence: 'high',
      requiresHumanReview: true,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: true,
      manualReviewKind,
      manualReviewReasons: manualReasons,
      recommendedActionLabel,
      rulesApplied: [{
        doc: isExchange ? 'flow-5.4' : 'INDEX.md',
        section: '有退货单号',
        summary,
      }],
      warnings: [
        `⚠️ ${reviewTitle}禁止无人自动执行；人工核对无误后，可使用单笔或批量执行`,
        ...(isExchange ? [
          '⚠️ 请先确认正确商品是否已提前补发/换出：若已发出，应拒绝换货并手动归档；只有未提前发出时才执行同意换货',
          '同意换货将生成新的发货单，请确认退回商品无误',
        ] : []),
      ],
    });
  }

  const manualReviewKind = isMerchantFault
    ? (isExchange ? 'merchant_exchange_return_review' : 'merchant_refund_return_review')
    : 'exchange_return_review';
  s({ type: 'branch', text: `${outcomeLabel} → 不推荐直接同意，转人工确认` });
  return fin(escalate(`【${reviewTitle}｜人工确认】${outcomeLabel}；仓库实际退回：${receivedSummary}${merchantReasonText}，请人工核对后处理`, {
    confidence: proof.outcome === 'incomplete' ? 'low' : 'high',
    requiresHumanReview: true,
    autoExecutionBlocked: true,
    humanTriggeredExecutionAllowed: false,
    manualReviewKind,
    manualReviewReasons: manualReasons,
    rulesApplied: [{
      doc: isExchange ? 'flow-5.4' : 'INDEX.md',
      section: '有退货单号',
      summary: `${reviewTitle}退回核验异常→人工确认`,
    }],
    warnings: [`⚠️ ${reviewTitle}退回核验未通过，不能直接执行推荐同意；请人工确认实际处理动作`],
  }));
}

function isLiveScanItem(sim, queueItem) {
  return sim.mode === 'live' && queueItem.source === 'scan';
}

// hint 关键词 → 覆盖 action
function parseHintAction(hint) {
  if (!hint) return null;
  if (/同意|approve|退款|可退/.test(hint)) return 'approve';
  if (/拒绝|reject|不退|拒退/.test(hint)) return 'reject';
  if (/人工|escalate|上报|待确认/.test(hint)) return 'escalate';
  return null;
}

// ── 采集数据完整性校验 ─────────────────────────────────────────────
// 必填字段缺失时立即 escalate，禁止走 else 默认分支（防止无声失败）
// 见 docs/collect-schema.md
function validateCollectedData(cd, type) {
  if (!cd.ticket) return '采集数据缺失：ticket 未采集（read-ticket 失败）';
  const collectErrors = cd.collectErrors || [];
  if (type === '仅退款' && !cd.erpSearch && !collectErrors.some(e => e.startsWith('erp-search:'))) {
    return '采集数据缺失：仅退款工单缺少 erpSearch 且无对应 collectError';
  }
  return null; // null = 通过
}

// ── flow-5.2/5.3 仅退款 ──────────────────────────────────────────
function findUnreportedShipmentTrackings(cd, ticket, { outcomes }) {
  const packages = cd.logistics?.packages || [];
  if (!packages.length || packages.some(pkg =>
    pkg.error || getPackageTracking(pkg) || ACTUAL_SHIPMENT_RE.test(pkg.text || '')
      || !(pkg.text || '').split('\n').some(line => line.trim() === '暂无信息')
  )) return [];
  if (cd.logistics.closeErrors?.length && ticket.subOrders?.length > 1) return [];

  const preparedOrderIds = new Set((ticket.subOrders || [])
    .filter(order => order.id && order.logistics === '准备发货')
    .map(order => String(order.id)));
  const searches = cd.erpSearches?.length ? cd.erpSearches : [cd.erpSearch];
  const preparedOrderTrackings = new Set(searches
    .filter(search => preparedOrderIds.has(String(search?.subOrderId)))
    .flatMap(search => (search.rows?.rows || []).flatMap(getRowTrackings)));
  const unreturned = outcomes.filter(item => item.outcome === 'shipped' || item.outcome === 'unknown');

  const erpLogs = cd.erpLogistics?.results || [cd.erpLogistics];
  const externalLogs = cd.externalLogistics?.results || [];
  if (!unreturned.length || !preparedOrderTrackings.size) return [];
  const confirmed = unreturned.every(({ tracking }) => {
    if (!preparedOrderTrackings.has(tracking)) return false;
    const texts = erpLogs.filter(log => log?.tracking === tracking).map(log => log.logisticsText || '');
    const hasShipment = texts.some(text => /已揽收|(?<!未)揽收成功|已收件|已发出|已发往|已离开|(?:^|\n)\s*揽收(?=\s|$)/.test(text));
    const alreadyHandled = texts.some(text =>
      /(?<!未)拦截成功|(?<!未)成功拦截/.test(text)
      || SIGNED_KEYWORDS.some(keyword => text.includes(keyword))
      || YIZHAN_KEYWORDS.some(keyword => text.includes(keyword))
    ) || externalLogs.some(log => log.tracking === tracking && ['returned', 'signed', 'yizhan'].includes(log.status));
    return hasShipment && !alreadyHandled;
  });
  return confirmed ? unreturned.map(item => item.tracking) : [];
}

// 接收显式 ctx，不访问外层变量
// 见 docs/flow-5.2.md / docs/flow-5.3.md
function inferRefundOnly({ cd, ticket, queueItem, s, fin }) {
  const erpAgg = getAggregatedErpStatus(cd, 'erpSearch');
  const erpStatus = erpAgg.raw;
  const gifts = ticket.gifts || [];
  const giftAgg = gifts.length > 0 ? getAggregatedErpStatus(cd, 'giftErpSearch') : null;
  const mainRows = getErpRows(cd, 'erpSearch');
  const giftRows = getErpRows(cd, 'giftErpSearch');
  const allRows = [...mainRows, ...giftRows];
  s({ type: 'read', label: 'ERP主商品状态', value: erpAgg.statuses.length ? erpAgg.statuses.join('/') : '未获取' });
  if (cd.externalLogistics && Array.isArray(cd.externalLogistics.attemptedTrackings)) {
    const results = Array.isArray(cd.externalLogistics.results) ? cd.externalLogistics.results : [];
    const errors = Array.isArray(cd.externalLogistics.errors) ? cd.externalLogistics.errors : [];
    const details = [
      ...results.map(result => `${result.tracking}：${result.status === 'returned' ? '已退回' : result.status === 'signed' ? '已签收' : result.status === 'yizhan' ? '驿站待取' : '在途'}`),
      ...errors.map(item => `${item.tracking}：查询失败（${item.error || '未知错误'}）`),
    ];
    s({
      type: 'read',
      label: '百度物流补证',
      value: details.length ? details.join('；') : `已查询：${cd.externalLogistics.attemptedTrackings.join('、')}`,
    });
  }

  if (!erpStatus && !erpAgg.statuses.length) {
    s({ type: 'branch', text: '上报 → ERP状态未获取' });
    return fin(escalate('未获取到ERP状态，需人工核查'));
  }

  if (gifts.length > 0 && giftRows.length === 0) {
    s({ type: 'branch', text: '上报 → 赠品ERP状态未获取' });
    return fin(escalate('赠品ERP状态未获取，需人工核查'));
  }

  const abnormalNoTrackingRow = allRows.find(row =>
    getRowTrackings(row).length === 0 && !DEFINITELY_UNSHIPPED_STATUSES.has(row.status)
  );
  if (abnormalNoTrackingRow) {
    const status = abnormalNoTrackingRow.status || '未知';
    s({ type: 'branch', text: `上报 → ERP状态${status}但无快递单号，属于数据异常` });
    return fin(escalate(`ERP状态为「${status}」但无快递单号，数据异常，需人工核查`));
  }

  const trackingEvaluation = evaluateRefundOnlyTrackings(cd, allRows);
  const hasErpTracking = trackingEvaluation.trackings.length > 0;
  if (hasErpTracking) {
    const outcomeLabels = {
      returned: '已退回',
      not_picked_up: '未揽收',
      shipped: '已发货未退回',
      unknown: '未知',
    };
    const outcomeDetails = trackingEvaluation.outcomes
      .map(item => `${item.tracking}：${outcomeLabels[item.outcome] || item.outcome}`)
      .join('；');
    s({
      type: 'read',
      label: '逐行物流核验',
      value: `单号${trackingEvaluation.trackings.length}个：${outcomeDetails}`,
    });
  }

  // ERP 全无单号时，只认鲸灵发货包裹里的单号字段，排除退货单号和占位文案。
  const hasUnmatchedJlTracking = hasErpTracking
    ? trackingEvaluation.missingFromErpRows.length > 0
    : (cd.logistics?.packages || []).some(pkg => {
        const match = pkg?.text?.match(/^[ \t]*(?:发货)?物流单号[：:]\s*([A-Za-z0-9][A-Za-z0-9-]*)(?=\s|$)/m);
        return match && match[1] !== String(ticket.returnTracking || '').trim();
      });
  if (hasUnmatchedJlTracking) {
    s({ type: 'branch', text: '上报 → 鲸灵存在未包含在ERP行中的快递单号，采集不完整' });
    return fin(escalate('物流采集不完整：鲸灵存在ERP行中未采集到的快递单号，需人工核查'));
  }

  if (hasErpTracking) {
    const unreportedTrackings = findUnreportedShipmentTrackings(cd, ticket, trackingEvaluation);
    if (unreportedTrackings.length) {
      const reason = `鲸灵子订单显示「准备发货」，物流显示「暂无信息」。ERP 运单 ${unreportedTrackings.join('、')} 已有揽收或发出记录。`;
      s({ type: 'branch', text: '鲸灵未显示发货物流，ERP 已确认发出 → 待人工处理' });
      return fin(escalate(reason, {
        reasonCode: 'UNREPORTED_SHIPMENT_MANUAL',
        confidence: 'high',
        requiresHumanReview: true,
        autoExecutionBlocked: true,
        humanTriggeredExecutionAllowed: false,
        recommendedActionLabel: '人工处理',
        manualInstructions: [
          '在 ERP 打开对应运单的物流弹窗，截图作为拒绝凭证。',
          '拒绝原因选「商品发货中」。给买家的说明：亲，商品已发出，如确认不需要商品可在派件时拒收（生鲜、大件商品等除外）。',
          '拒绝成功后，须向鲸灵补传发货物流，填写快递公司和运单号。',
        ],
        rulesApplied: [{ doc: 'flow-5.3', section: 'Step 3a', summary: '鲸灵准备发货且无物流、ERP 已确认发出→人工处理' }],
      }));
    }

    const hasUnknownTracking = trackingEvaluation.outcomes.some(item => item.outcome === 'unknown');
    const hasShippedTracking = trackingEvaluation.outcomes.some(item => item.outcome === 'shipped');
    if (hasUnknownTracking && !hasShippedTracking) {
      s({ type: 'branch', text: UNKNOWN_REFUND_TRACKING_STEP });
      return fin(escalate('有快递单号但未读取到明确物流结果，需人工核查', {
        courierActions: refundTrackingReviewActions(cd, trackingEvaluation.outcomes),
      }));
    }

    const allTrackingSafe = trackingEvaluation.outcomes.every(item =>
      item.outcome === 'returned' || item.outcome === 'not_picked_up'
    );
    if (allTrackingSafe) {
      s({ type: 'branch', text: '同意退款 → 所有ERP行均未发货或物流已退回' });
      return fin(approve(
        '主商品和赠品全部ERP行均未发货或物流已退回',
        [{ doc: 'flow-5.2', section: 'Step4', summary: '全部ERP行逐行核验通过→同意退款' }]
      ));
    }
  }

  // 5.2：未发货
  // 待审核 / 待打印快递单 / 待发货：所有行都无快递单号时可退款
  const isNotShipped = erpAgg.allNotShipped && trackingEvaluation.trackings.length === 0;
  s({ type: 'check', condition: `所有ERP行 ∈ [待审核, 待打印快递单, 待发货] 且全部无快递单号`, result: isNotShipped });

  if (isNotShipped) {
    s({ type: 'branch', text: '进入「仅退款-未发货」流程 (flow-5.2)' });
    s({ type: 'read', label: '赠品数量', value: `${gifts.length} 件` });

    if (gifts.length > 0) {
      const giftErpStatus = giftAgg.raw;
      s({ type: 'read', label: 'ERP赠品状态', value: giftAgg.statuses.length ? giftAgg.statuses.join('/') : '未获取' });

      if (!giftErpStatus && !giftAgg.statuses.length) {
        s({ type: 'branch', text: '上报 → 赠品ERP状态未获取' });
        return fin(escalate('赠品ERP状态未获取，需人工核查'));
      }
      const giftOk = giftAgg.allNotShipped;
      s({ type: 'check', condition: `赠品所有ERP行 ∈ [待审核, 待打印快递单, 待发货]（全部未发货）`, result: giftOk });

      if (!giftOk && giftAgg.hasShipped) {
        // 赠品有已发货行 → 读 ERP 物流判断是否可等待（与 flow-5.3 赠品逻辑一致）
        const erpLogResults = mergeExternalLogisticsIntoErp(cd);
        const giftShippedRows52 = getErpRows(cd, 'giftErpSearch').filter(r =>
          ['卖家已发货', '交易成功', '交易关闭'].includes(r.status)
        );
        const giftTrackings52 = giftShippedRows52.flatMap(r => r.trackings || (r.tracking ? [r.tracking] : []));
        s({ type: 'read', label: '赠品已发货快递单号', value: giftTrackings52.join('/') || '无' });

        // 无快递单号的已发货行 → 无法判断物流，人工
        if (!giftTrackings52.length) {
          s({ type: 'branch', text: `上报 → 赠品已发货（${giftAgg.statuses.join('/')}）但无快递单号，需人工核查` });
          return fin(escalate(`赠品已发货（${giftAgg.statuses.join('/')}）但无快递单号，需人工核查`, {
            rulesApplied: [{ doc: 'flow-5.2', section: 'Step4c', summary: '赠品已发货无单号→上报人工' }],
          }));
        }

        const giftStatuses52 = giftTrackings52.map(tr => {
          const erpEntry = erpLogResults.find(r => r.tracking === tr);
          if (erpEntry && erpEntry.logisticsText) {
            const text = erpEntry.logisticsText;
            if (hasConfirmedReturn(text)) return { tr, status: 'returned', label: `${tr}（已退回）` };
            if (SIGNED_KEYWORDS.some(kw => text.includes(kw))) return { tr, status: 'signed', label: `${tr}（已签收）` };
            if (YIZHAN_KEYWORDS.some(kw => text.includes(kw))) return { tr, status: 'yizhan', label: `${tr}（驿站待取件）` };
            return { tr, status: 'transit', label: `${tr}（在途）` };
          }
          // 有快递单号但无物流记录 = 刚揽收/暂无信息 → 按在途处理
          return { tr, status: 'transit', label: `${tr}（暂无物流信息，在途）` };
        });
        s({ type: 'read', label: '赠品物流状态', value: giftStatuses52.map(p => p.label).join('；') });

        const giftAllReturned52 = giftStatuses52.every(p => p.status === 'returned');
        s({ type: 'check', condition: '赠品快递全部已退回', result: giftAllReturned52 });

        if (!giftAllReturned52) {
          const giftAnySigned52 = giftStatuses52.some(p => p.status === 'signed');
          const giftAnyYizhan52 = giftStatuses52.some(p => p.status === 'yizhan');
          if (giftAnySigned52 || giftAnyYizhan52) {
            // 已签收/驿站 → 无法自动等待，上报人工
            const desc = `主商品未发货，赠品${giftStatuses52.map(p => p.label).join('；')}，需人工处理赠品退回`;
            s({ type: 'branch', text: `上报 → ${desc}` });
            return fin(escalate(desc, {
              rulesApplied: [{ doc: 'flow-5.2', section: 'Step4c', summary: '赠品已签收/驿站→上报人工' }],
            }));
          }
          // 在途 → 等待重查（主商品可先不退款，等赠品退回后一起处理）
          const giftDesc = `赠品${giftStatuses52.map(p => p.label).join('；')}`;
          s({ type: 'branch', text: `等待重查 → 主商品未发货，${giftDesc}，等快递退回后再同意退款` });
          return fin(withInterceptRejectCopy({
            action: 'reject',
            waitingRescan: true,
            manualExecutionAllowedWhileWaiting: true,
            reasonCode: 'INTERCEPT_WAITING',
            reason: `主商品未发货，${giftDesc}，赠品拦截尚未退回，当前等待重查；人工可提前沿用该工单原拒绝原因执行拒绝`,
            confidence: 'medium',
            rulesApplied: [{ doc: 'flow-5.2', section: 'Step4c', summary: '赠品在途→等待重查，可人工提前拒绝' }],
            warnings: interceptWarnings(cd),
          }, INTERCEPT_REJECT_REASON_TRANSIT));
        }
        // 赠品全退回 → 继续走主商品未发货 → approve
        s({ type: 'branch', text: '赠品全部已退回 → 继续走主商品未发货→同意退款' });
      }

      if (!giftOk && !giftAgg.hasShipped) {
        s({ type: 'branch', text: `上报 → 赠品ERP状态异常: ${giftAgg.statuses.join('/')}` });
        return fin(escalate(`赠品ERP状态异常: ${giftAgg.statuses.join('/')}，需人工核查`));
      }

    }

    s({ type: 'branch', text: `同意退款 → 主商品${gifts.length ? '+赠品' : ''}均未发货（无快递单号）` });
    return fin(approve(
      `主商品${gifts.length ? '+赠品' : ''}均未发货（无快递单号）`,
      [{ doc: 'flow-5.2', section: 'Step4', summary: '主商品+赠品未发货→同意退款' }]
    ));
  }

  // 5.3：任意主品或赠品单号已有实际发货节点 → 进入现有已发货处理流程
  const isShipped = trackingEvaluation.outcomes.some(item => item.outcome === 'shipped');
  s({ type: 'check', condition: `主品或赠品任意快递单已有实际发货节点`, result: isShipped });

  if (isShipped) {
    s({ type: 'branch', text: '进入「仅退款-已发货」流程 (flow-5.3)' });
    const shippedFlowTrackings = new Set(
      trackingEvaluation.outcomes
        .filter(item => item.outcome !== 'not_picked_up')
        .map(item => item.tracking)
    );

    // 已拦截记录仅影响输出文案和快递行动，不影响物流验证流程
    if (cd.intercepted) {
      const it = cd.intercepted;
      s({ type: 'read', label: '拦截记录', value: `快递 ${it.tracking} 已拦截（首次工单 ${it.workOrderNum}，${it.executedAt ? it.executedAt.slice(0, 10) : '未知时间'}）` });
    }

    const packages = cd.logistics && cd.logistics.packages
      ? cd.logistics.packages.filter(pkg => {
        const tracking = getPackageTracking(pkg);
        return !tracking || shippedFlowTrackings.has(tracking);
      })
      : null;
    const packageTrackings = packages ? packages.map(getPackageTracking).filter(Boolean) : [];
    s({
      type: 'read',
      label: '鲸灵物流包裹',
      value: packages ? `${packages.length}个：${packageTrackings.join('、') || '单号未识别'}` : '未获取',
    });

    // 第二物流证据源：正常为 ERP；若异常补证已触发，则把百度物流卡片按同一 tracking 合并后复用原判断。
    // erpLogistics 格式：{ results: [{ tracking, logisticsText }, ...] }（多行）或旧格式 { logisticsText }（单行兼容）
    const allErpLogResults = mergeExternalLogisticsIntoErp(cd);
    const hasBaiduEvidence = Boolean(cd.externalLogistics && Array.isArray(cd.externalLogistics.results) && cd.externalLogistics.results.length);
    const secondarySourceLabel = hasBaiduEvidence ? 'ERP/百度补证' : 'ERP';
    const erpLogResults = allErpLogResults.filter(result =>
      !result.tracking || shippedFlowTrackings.has(result.tracking)
    );
    // 修正：所有有物流信息的行都必须有退回关键词才算全部退回（之前 .some() 导致部分退回误判为全部退回）
    const erpLogsWithText = erpLogResults.filter(r => r.logisticsText);
    const erpReturned = erpLogsWithText.length > 0 && erpLogsWithText.every(r => hasConfirmedReturn(r.logisticsText));
    // 逐运单物流状态（替代原来的 tracking 列表 + '?'）
    const erpTrackingStatuses = erpLogResults.filter(r => r.tracking).map(r => {
      const text = r.logisticsText || '';
      const hasReturn = hasConfirmedReturn(text);
      const hasSigned = SIGNED_KEYWORDS.some(kw => text.includes(kw));
      const status = hasReturn ? '已退回' : hasSigned ? '已签收' : '在途';
      return `${r.tracking}：${status}`;
    });
    s({ type: 'read', label: '各运单物流状态', value: erpTrackingStatuses.length ? erpTrackingStatuses.join('；') : '未采集' });

    if (!packages || !packages.length) {
      if (erpReturned && !trackingEvaluation.outcomes.some(item => item.outcome === 'unknown')) {
        s({ type: 'branch', text: `同意退款 → 鲸灵物流未读到，但${secondarySourceLabel}物流显示已退回` });
        return fin(approve(
          '物流显示已退回',
          [{ doc: 'flow-5.3', section: 'Step3', summary: 'ERP双源核查→已退回→同意退款' }]
        ));
      }
      // 鲸灵物流未读到，但 ERP/百度补证有物流数据 → 按合并后的物流状态决策
      if (erpLogsWithText.length > 0) {
        const anySigned = erpLogsWithText.some(r => SIGNED_KEYWORDS.some(kw => r.logisticsText.includes(kw)));
        const anyYizhan = erpLogsWithText.some(r => YIZHAN_KEYWORDS.some(kw => r.logisticsText.includes(kw)));
        const erpDesc = erpTrackingStatuses.join('；');
        if (anySigned || anyYizhan) {
          s({ type: 'branch', text: `上报 → 鲸灵物流未读到，${secondarySourceLabel}显示已签收/驿站：${erpDesc}` });
          return fin(escalate(`鲸灵物流未读到，${secondarySourceLabel}显示${erpDesc}，需人工确认`));
        }
        // 在途 → 等待重查
        s({ type: 'branch', text: `等待重查 → 鲸灵物流未读到，${secondarySourceLabel}显示在途：${erpDesc}` });
        return fin(withInterceptRejectCopy({
          action: 'reject',
          waitingRescan: true,
          manualExecutionAllowedWhileWaiting: true,
          reasonCode: 'INTERCEPT_WAITING',
          reason: `鲸灵物流未读到，${secondarySourceLabel}显示${erpDesc}，拦截尚未退回，当前等待重查；人工可提前沿用该工单原拒绝原因执行拒绝`,
          rulesApplied: [{ doc: 'flow-5.3', section: 'Step3', summary: 'ERP在途→等待重查，可人工提前拒绝' }],
          warnings: interceptWarnings(cd),
        }, INTERCEPT_REJECT_REASON_TRANSIT));
      }
      s({ type: 'branch', text: '上报 → 已发货但无法读取物流信息' });
      return fin(escalate('已发货但无法读取物流信息'));
    }

    const pkgSummary = packages.map(p => {
      const text = p.text || '';
      const hasRet = hasConfirmedReturn(text);
      const hasSigned = SIGNED_KEYWORDS.some(kw => text.includes(kw));
      const numMatch = text.match(/物流单号[：:]\s*\n?(\S+)/);
      const num = numMatch ? numMatch[1] : (p.tab || '?');
      return `${num}：${hasRet ? '已退回' : hasSigned ? '已签收' : '在途'}`;
    }).join('；');
    s({ type: 'read', label: '各包裹物流状态', value: pkgSummary });

    // 交叉核查：合并 ERP 全部 tracking（主品+赠品）+ 鲸灵全部包裹 tracking → 去重
    // 鲸灵工单详情页不显示赠品物流，因此必须从 ERP 补充赠品 tracking
    const mainShippedRows = getErpRows(cd, 'erpSearch').filter(r =>
      getRowTrackings(r).some(tracking => shippedFlowTrackings.has(tracking))
    );
    const giftShippedRows = getErpRows(cd, 'giftErpSearch').filter(r =>
      getRowTrackings(r).some(tracking => shippedFlowTrackings.has(tracking))
    );
    const totalShipRows = mainShippedRows.length + giftShippedRows.length;
    const mainRowTrackings = [...new Set(mainShippedRows.flatMap(getRowTrackings))];
    const giftRowTrackings = [...new Set(giftShippedRows.flatMap(getRowTrackings))];
    s({
      type: 'read',
      label: 'ERP发货行及单号',
      value: `${totalShipRows}行（主品${mainShippedRows.length}行：${mainRowTrackings.join('、') || '无单号'}；赠品${giftShippedRows.length}行：${giftRowTrackings.join('、') || '无单号'}）`,
    });

    // 提取所有已知 tracking：ERP主品 + ERP赠品 + 鲸灵物流包裹
    const erpTrackings = [...mainShippedRows, ...giftShippedRows]
      .flatMap(getRowTrackings)
      .filter(tracking => shippedFlowTrackings.has(tracking));
    const jlTrackings = (packages || []).map(p => {
      const m = (p.text || '').match(/物流单号：\n(\S+)/);
      return m ? m[1] : null;
    }).filter(Boolean);
    const allTrackings = [...new Set([...erpTrackings, ...jlTrackings])];
    s({
      type: 'read',
      label: '合并去重单号',
      value: `ERP：${[...new Set(erpTrackings)].join('、') || '无'}；鲸灵：${[...new Set(jlTrackings)].join('、') || '无'}；去重后${allTrackings.length}个：${allTrackings.join('、') || '无'}`,
    });

    // 采集完整性：鲸灵读到的每个 tracking 必须都能在 ERP 结果里找到
    // ERP 是权威发货记录，鲸灵是物流读取。若鲸灵有 tracking 不在 ERP → ERP 采集遗漏了该发货行
    const allShippedRows = [...mainShippedRows, ...giftShippedRows];
    const noTrackingRows = allShippedRows.filter(r => !r.tracking && (!r.trackings || r.trackings.length === 0));
    const erpUniqueTrackings = new Set(erpTrackings);
    const jlOnlyTrackings = jlTrackings.filter(tr => !erpUniqueTrackings.has(tr));
    const collectionComplete = jlOnlyTrackings.length === 0;
    s({
      type: 'check',
      condition: `物流采集完整（ERP单号：${[...erpUniqueTrackings].join('、') || '无'}；鲸灵单号：${[...new Set(jlTrackings)].join('、') || '无'}；ERP无单号行${noTrackingRows.length}行；鲸灵仅有单号：${jlOnlyTrackings.join('、') || '无'}）`,
      result: collectionComplete,
    });

    const allJLReturned = allPackagesReturned(packages);

    const collectionTotal = allTrackings.length + noTrackingRows.length;
    if (allJLReturned && !collectionComplete) {
      s({
        type: 'branch',
        text: `上报 → 采集不完整（已知单号：${allTrackings.join('、') || '无'}；无单号${noTrackingRows.length}行；合计${collectionTotal}，但ERP有${totalShipRows}行发货）`,
      });
      return fin(escalate(`物流采集不完整（已采集${collectionTotal}/${totalShipRows}条），无法确认全部退回，需人工核查`));
    }

    // 赠品已发货独立校验：计算赠品物流状态，仅在主品全部退回时用于决策（不提前 escalate）
    // 交叉验证原则：同一快递单号，鲸灵、ERP 或已触发的百度补证任一来源显示「退回」即判退回。
    // 不再区分"主品/赠品包裹"或"哪个源优先"——退回信息只要存在就算数。
    const jlReturnedTrackings = new Set(
      (packages || []).filter(pkg => hasConfirmedReturn(pkg.text))
        .map(pkg => {
          const m = (pkg.text || '').match(/物流单号[：:]\s*\n?(\S+)/);
          return m ? m[1] : null;
        }).filter(Boolean)
    );
    const jlSignedTrackings = new Set(
      (packages || []).filter(pkg => {
        const text = pkg.text || '';
        return SIGNED_KEYWORDS.some(kw => text.includes(kw)) && !hasConfirmedReturn(text);
      }).map(pkg => {
        const m = (pkg.text || '').match(/物流单号[：:]\s*\n?(\S+)/);
        return m ? m[1] : null;
      }).filter(Boolean)
    );
    let giftPkgStatuses = [];
    let giftNotReturned = [];
    if (giftShippedRows.length > 0) {
      const giftTrackings = giftShippedRows
        .flatMap(getRowTrackings)
        .filter(tracking => shippedFlowTrackings.has(tracking));
      giftPkgStatuses = giftTrackings.map(tr => {
        const erpEntry = erpLogResults.find(r => r.tracking === tr);
        const erpReturned = erpEntry && erpEntry.logisticsText && hasConfirmedReturn(erpEntry.logisticsText);
        // 任一数据源显示退回 → 判退回
        if (jlReturnedTrackings.has(tr) || erpReturned) return { tr, status: 'returned', label: `${tr}已退回` };
        // 鲸灵显示已签收（且两边都不是退回）
        if (jlSignedTrackings.has(tr)) return { tr, status: 'signed', label: `${tr}已签收未退回` };
        // 余下走 ERP 判断
        if (erpEntry && erpEntry.logisticsText) {
          const text = erpEntry.logisticsText;
          const hasSigned = SIGNED_KEYWORDS.some(kw => text.includes(kw));
          const hasYizhan = !hasSigned && YIZHAN_KEYWORDS.some(kw => text.includes(kw));
          if (hasYizhan) return { tr, status: 'yizhan', label: `${tr}驿站待取件未拦截成功` };
          if (hasSigned) return { tr, status: 'signed', label: `${tr}已签收未退回` };
          return { tr, status: 'transit', label: `${tr}在途未拦截成功需拦截` };
        }
        return { tr, status: '未读取到物流', label: `${tr}未读取到物流需人工拦截` };
      });
      giftNotReturned = giftPkgStatuses.filter(p => p.status !== 'returned');
      s({ type: 'read', label: '赠品快递单号', value: giftTrackings.join('/') || '无' });
      s({ type: 'read', label: '赠品物流状态', value: giftPkgStatuses.map(p => p.label).join('；') });
      s({ type: 'check', condition: '赠品快递全部已退回', result: giftNotReturned.length === 0 });
    }

    const allReturned = collectionComplete && (allJLReturned || erpReturned);
    s({ type: 'check', condition: `全部包裹有退回物流节点（鲸灵:${allJLReturned}，${secondarySourceLabel}:${erpReturned}，采集完整:${collectionComplete}）`, result: allReturned });

    if (allReturned) {
      if (trackingEvaluation.outcomes.some(item => item.outcome === 'unknown')) {
        s({ type: 'branch', text: '上报 → 部分快递单物流结果不明，不能按全部退回处理' });
        return fin(escalate('部分快递单未读取到明确物流结果，无法确认全部退回，需人工核查'));
      }
      if (giftNotReturned.length > 0) {
        const giftDesc = giftPkgStatuses.map(p => p.label).join('；');
        const giftTransit = giftNotReturned.filter(p => p.status === 'transit');
        if (giftTransit.length === giftNotReturned.length) {
          s({ type: 'branch', text: `拒绝退款 → 主品全部退回，但赠品仍在途需拦截: ${giftDesc}` });
          return fin(withInterceptRejectCopy({
            ...reject(
              `主品已退回，但赠品${giftDesc}`,
              [],
              [{ doc: 'flow-5.3', section: 'Step3-gift', summary: '主品退回但赠品未退回→上报人工' }]
            ),
            reasonCode: 'GIFT_INTERCEPTABLE_AFTER_MAIN_RETURNED',
            interceptTrackings: giftTransit.map(item => item.tr),
            requiresHumanReview: true,
            autoExecutionBlocked: true,
            humanTriggeredExecutionAllowed: true,
            recommendedActionLabel: '拒绝退款',
          }, INTERCEPT_REJECT_REASON_TRANSIT));
        }
        s({ type: 'branch', text: `上报 → 主品全部退回，但赠品未退回: ${giftDesc}` });
        return fin(escalate(`主品已退回，但赠品${giftDesc}，需人工确认`, {
          rulesApplied: [{ doc: 'flow-5.3', section: 'Step3-gift', summary: '主品退回但赠品未退回→上报人工' }],
        }));
      }
      s({ type: 'branch', text: `同意退款 → 全部包裹已退回` });
      return fin(approve(
        '全部包裹物流显示已退回',
        [{ doc: 'flow-5.3', section: 'Step3', summary: '所有包裹已退回→同意退款' }]
      ));
    }

    // 逐包裹分类：已签收 vs 在途/驿站待取件（可拦截）
    const signedPkgs = [];
    const inTransitPkgs = [];
    const yizhanPkgs = [];
    const returnedPkgs = [];
    packages.forEach(pkg => {
      const text = pkg.text || '';
      const hasReturn = hasConfirmedReturn(text);
      const hasSigned = SIGNED_KEYWORDS.some(kw => text.includes(kw));
      const numMatch = text.match(/物流单号[：:]\s*([A-Za-z0-9]+)/);
      const tracking = numMatch ? numMatch[1] : (pkg.num || '?');
      if (hasReturn) returnedPkgs.push(tracking);
      else if (hasSigned) signedPkgs.push(tracking);
      else if (YIZHAN_KEYWORDS.some(kw => text.includes(kw))) yizhanPkgs.push(tracking);
      else inTransitPkgs.push(tracking);
    });
    s({ type: 'read', label: '包裹分类', value: `已签收:${signedPkgs.join(',') || '无'} 在途:${inTransitPkgs.join(',') || '无'} 驿站待取:${yizhanPkgs.join(',') || '无'} 已退回:${returnedPkgs.join(',') || '无'}` });

    // 构建统一物流行动摘要（主品 + 赠品），用于 reason 输出
    const mainActionParts = [];
    if (returnedPkgs.length) mainActionParts.push(`${returnedPkgs.join('、')}已退回`);
    if (inTransitPkgs.length) mainActionParts.push(`${inTransitPkgs.join('、')}在途未拦截成功需拦截`);
    if (yizhanPkgs.length) mainActionParts.push(`${yizhanPkgs.join('、')}驿站待取件未拦截成功需拦截`);
    if (signedPkgs.length) mainActionParts.push(`${signedPkgs.join('、')}已签收未退回`);
    const giftActionParts = [];
    giftPkgStatuses.forEach(p => {
      if (p.status === 'returned') giftActionParts.push(`${p.tr}已退回`);
      else if (p.status === 'transit') giftActionParts.push(`${p.tr}在途未拦截成功需拦截`);
      else if (p.status === 'signed') giftActionParts.push(`${p.tr}已签收未退回`);
      else if (p.status === 'yizhan') giftActionParts.push(`${p.tr}驿站待取件未拦截成功`);
      else giftActionParts.push(`${p.tr}未读取到物流需人工拦截`);
    });
    const actionSummary = [
      mainActionParts.length ? `主品${mainActionParts.join('，')}` : '',
      giftActionParts.length ? `赠品${giftActionParts.join('，')}` : ''
    ].filter(Boolean).join('；');

    // 鲸灵详情不展示赠品物流。这里只补充“鲸灵当前看不到”的赠品状态，
    // 不改变现有主品包裹分类，也不让 ERP 覆盖鲸灵已经识别到的同一运单。
    const jlPackageTrackings = new Set(packages.map(getPackageTracking).filter(Boolean));
    const giftSupplementStatuses = giftPkgStatuses.filter(p => p.tr && !jlPackageTrackings.has(p.tr));
    const allSignedPkgs = [...new Set([
      ...signedPkgs,
      ...giftSupplementStatuses.filter(p => p.status === 'signed').map(p => p.tr),
    ])];
    const allInTransitPkgs = [...new Set([
      ...inTransitPkgs,
      ...giftSupplementStatuses.filter(p => p.status === 'transit').map(p => p.tr),
    ])];
    const allYizhanPkgs = [...new Set([
      ...yizhanPkgs,
      ...giftSupplementStatuses.filter(p => p.status === 'yizhan').map(p => p.tr),
    ])];

    const anySigned = allSignedPkgs.length > 0;
    const interceptablePkgs = [...new Set([...allInTransitPkgs, ...allYizhanPkgs])];

    if (anySigned) {
      // 有包裹已签收：如果同时有可拦截包裹 → 拒绝退款，并只提醒拦截未签收件。
      // 如果全部已签收 → 沿用原有 reject（无件可拦截）。
      if (interceptablePkgs.length > 0) {
        const desc = `已签收包裹（${allSignedPkgs.join('、')}）无法拦截；未签收包裹（${interceptablePkgs.join('、')}）需拦截`;
        const rejectDetail = `快递单号${allSignedPkgs.join('、')}已签收，无法拦截，可联系快递尝试拒收；如无法拒收，请自行退回商品后申请退货退款。快递单号${interceptablePkgs.join('、')}已反馈快递拦截。`;
        s({ type: 'branch', text: `拒绝退款 → 混合状态：${desc}` });
        return fin({
          ...reject(
            desc,
            interceptWarnings(cd),
            [{ doc: 'flow-5.3', section: 'Step4', summary: '部分签收+部分可拦截→拒绝退款+拦截未签收件' }]
          ),
          reasonCode: 'MIXED_SIGNED_INTERCEPTABLE',
          rejectReason: '商品已签收，无法拦截，请自行申请退货退款',
          rejectDetail,
          interceptTrackings: interceptablePkgs,
        });
      }
      // 全部已签收，无在途件
      s({ type: 'branch', text: '拒绝退款 → 全部包裹已签收，无件可拦截，请申请退货退款' });
      return fin({ ...reject(
        '商品已签收，无法拦截，请自行申请退货退款',
        [],
        [{ doc: 'flow-5.3', section: 'Step4', summary: '已签收→拒绝，让改退货退款' }]
      ), reasonCode: 'SIGNED_NO_INTERCEPT' });
    }

    // 在途和驿站待取件使用同一时间分支：时效充足先拦截等待，时效不足再拒绝
    const remainingHours = queueItem.deadlineAt
      ? Math.max(0, (new Date(queueItem.deadlineAt).getTime() - Date.now()) / 3600000)
      : parseUrgencyHours(queueItem.urgency);
    const hoursUntilNextScan = queueItem.hoursUntilNextScan != null ? queueItem.hoursUntilNextScan : null;
    const remainingDisplay = remainingHours != null ? `${remainingHours.toFixed(1)}小时` : (queueItem.urgency || '未知');
    s({ type: 'read', label: '剩余时效', value: remainingDisplay });
    s({ type: 'read', label: '距下次扫描', value: hoursUntilNextScan != null ? `${hoursUntilNextScan.toFixed(1)}小时` : '未知' });

    const margin = remainingHours != null && hoursUntilNextScan != null
      ? remainingHours - hoursUntilNextScan
      : null;
    const safeToWait = margin != null
      ? margin > SAFETY_MARGIN_HOURS
      // fallback：hoursUntilNextScan 缺失时用剩余时间 vs REMIND_HOURS 兜底
      : (remainingHours != null ? remainingHours > REMIND_HOURS : null);
    if (margin === null && remainingHours != null) {
      console.warn(`[waitingRescan][${queueItem.workOrderNum}] hoursUntilNextScan 缺失，fallback to remainingHours(${remainingHours.toFixed(1)}h) > REMIND_HOURS(${REMIND_HOURS}h)`);
    }

    const interceptRejectReason = yizhanPkgs.length > 0 && inTransitPkgs.length === 0
      ? INTERCEPT_REJECT_REASON_STATION
      : INTERCEPT_REJECT_REASON_TRANSIT;

    if (safeToWait === true) {
      const scanStr = hoursUntilNextScan != null ? `${hoursUntilNextScan.toFixed(1)}h` : '?h';
      const marginStr = margin != null ? margin.toFixed(1) : '?';
      s({ type: 'branch', text: `自动标记等待重查 → 剩余${remainingHours.toFixed(1)}h - 扫描${scanStr} = ${marginStr}h > ${SAFETY_MARGIN_HOURS}h安全边际` });
      return fin(withInterceptRejectCopy({
        action: 'reject',
        reason: `${actionSummary}；剩余${remainingHours.toFixed(1)}h，距下次扫描${scanStr}，安全边际${marginStr}h，当前等待拦截退回后重查；人工可提前沿用该工单原拒绝原因执行拒绝`,
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.3', section: 'Step4', summary: '在途/驿站拦截件+剩余-扫描>8h→自动等待重查，可人工提前拒绝' }],
        warnings: interceptWarnings(cd),
        waitingRescan: true,
        manualExecutionAllowedWhileWaiting: true,
        reasonCode: 'INTERCEPT_WAITING',
      }, interceptRejectReason));
    }

    const marginStr = margin != null ? margin.toFixed(1) : '?';
    s({ type: 'branch', text: `拒绝退款 → 剩余${remainingHours != null ? remainingHours.toFixed(1) : '?'}h - 扫描${hoursUntilNextScan != null ? hoursUntilNextScan.toFixed(1) : '?'}h = ${marginStr}h ≤ ${SAFETY_MARGIN_HOURS}h安全边际，立即处理防止超时自动退款` });
    return fin(withInterceptRejectCopy({ ...reject(
      `${actionSummary}；剩余${remainingHours != null ? remainingHours.toFixed(1) : '?'}h，距下次扫描${hoursUntilNextScan != null ? hoursUntilNextScan.toFixed(1) : '?'}h，安全边际${marginStr}h，时效不足，需立即拒绝防止超时自动退款`,
      interceptWarnings(cd),
      [{ doc: 'flow-5.3', section: 'Step4', summary: '在途/驿站拦截件+剩余-扫描≤8h→拒绝+创建拦截提醒' }]
    ), reasonCode: 'INTERCEPT_TIMEOUT' }, interceptRejectReason));
  }

  s({ type: 'branch', text: `上报 → ERP状态未识别: ${erpStatus}` });
  return fin(escalate(`ERP状态未识别: ${erpStatus}`));
}

// ── flow-5.1 退货退款 ─────────────────────────────────────────────
// 接收显式 ctx，不访问外层变量
// 见 docs/flow-5.1.md
function hasMixedReturnLogistics(text) {
  const evidence = String(text || '').replace(/(?:尚未|未|等待)(?:确认)?(?:拦截成功|成功拦截|已退回|安排退回|拒收)/g, '');
  if (/拦截成功|成功拦截/.test(evidence)) return true;
  return hasConfirmedReturn(evidence) && /安排退回|已退回|退回商家|退回发件人|正在退回|退回途中|退回运输|退回中|已到达.*退件仓|到达商家仓库|退回签收|已拒收|(?:收件人|买家)拒收|拒收成功|退回\s+\d{4}-/.test(evidence);
}

function inferMixedReturn(cd, s) {
  const ticket = cd.ticket;
  const mainRows = getErpRows(cd, 'erpSearch');
  const erpResults = cd.erpLogistics?.results || [];
  const jlPackages = cd.logistics?.packages || [];
  const returnedTrackings = [...new Set(mainRows.flatMap(getRowTrackings))].filter(tracking => {
    const texts = erpResults.filter(row => row.tracking === tracking && !row.error).map(row => row.logisticsText)
      .concat(jlPackages.filter(pkg => getPackageTracking(pkg) === tracking).map(pkg => pkg.text));
    return !texts.some(text => /取消拦截|拦截(?:已取消|失败)|取消退回|退回(?:已取消|失败)|拒收失败/.test(text))
      && texts.some(hasMixedReturnLogistics);
  });
  if (!returnedTrackings.length) return null;

  const proof = proveReturnItems(cd, { excludeExemptReceived: true });
  const expected = new Map(Object.entries(proof.expectedBySpec));
  const received = new Map(Object.entries(proof.receivedGoodBySpec));
  if (![...received.values()].some(qty => qty > 0)
      || ![...expected].some(([code, qty]) => (received.get(code) || 0) < qty)) return null;

  const orderIds = new Set([...(ticket.subOrders || []), ...(ticket.gifts || [])].map(order => String(order.id)));
  const allRows = [...mainRows, ...getErpRows(cd, 'giftErpSearch')];
  const originalBySpec = new Map();
  const issues = [...proof.missingFacts];
  s({ type: 'branch', text: '部分客户寄回、部分原包裹退回 → 按运单与规格核对' });

  for (const tracking of returnedTrackings) {
    const rows = allRows.filter(row => getRowTrackings(row).includes(tracking));
    const sid = rows[0]?.sid;
    const unambiguous = sid && rows.every(row => row.sid === sid)
      && allRows.filter(row => row.sid === sid).every(row => !row.isReshipment
        && getRowTrackings(row).length === 1 && getRowTrackings(row)[0] === tracking
        && row.platformOrderIds?.length && row.platformOrderIds.every(id => orderIds.has(String(id))));
    const captures = erpResults.filter(row => row.sid === sid && row.tracking === tracking
      && Array.isArray(row.shipmentItems) && row.shipmentItems.length && !row.error);
    const items = captures[0]?.shipmentItems;
    const consistent = items && captures.every(row => JSON.stringify(row.shipmentItems) === JSON.stringify(items));
    if (!unambiguous || !consistent || items.some(item => !item.specCode || !Number.isSafeInteger(item.qty) || item.qty <= 0)) {
      const issue = `${tracking} 已见退回物流，原包裹商品规格或数量无法唯一核实`;
      s({ type: 'check', condition: `原包裹 ${tracking}`, result: issue });
      issues.push(issue);
      continue;
    }

    const counted = items.filter(item => !EXEMPT_ACCESSORY_KEYWORDS.some(keyword => String(item.name || '').includes(keyword)));
    for (const item of counted) {
      originalBySpec.set(item.specCode, (originalBySpec.get(item.specCode) || 0) + item.qty);
    }
    s({ type: 'read', label: `原包裹 ${tracking}（已明确退回）`, value: counted.map(item => `${item.name || item.specCode}×${item.qty}`).join('、') || '仅免退配件' });
  }

  const codes = new Set([...expected.keys(), ...received.keys(), ...originalBySpec.keys()]);
  for (const code of codes) {
    const due = expected.get(code) || 0;
    const warehouse = received.get(code) || 0;
    const intercepted = originalBySpec.get(code) || 0;
    const difference = warehouse + intercepted - due;
    s({ type: 'check', condition: `规格 ${code}`, result: `应退${due}件，客户寄回入库${warehouse}件，原包裹退回${intercepted}件` });
    if (difference < 0) issues.push(`规格${code}仍缺${-difference}件`);
    if (!expected.has(code)) issues.push(`规格${code}不在本工单应退清单中`);
  }

  if (issues.length > 0) {
    s({ type: 'branch', text: `两路退回核验未通过，继续原退货退款规则：${issues.join('；')}` });
    return null;
  }

  const warehouseTotal = [...received.values()].reduce((sum, qty) => sum + qty, 0);
  const originalTotal = [...originalBySpec.values()].reduce((sum, qty) => sum + qty, 0);
  return {
    ...approve(`客户寄回入库${warehouseTotal}件，原包裹明确退回${originalTotal}件，各应退规格数量均已满足，人工确认后可同意退款`,
      [{ doc: 'flow-5.1', section: 'Step4d', summary: '客户寄回与原包裹退回合并核验通过→人工确认同意退款' }]),
    reasonCode: 'MIXED_RETURN_INTERCEPT_CONFIRMED',
    requiresHumanReview: true,
    autoExecutionBlocked: true,
    humanTriggeredExecutionAllowed: true,
    recommendedActionLabel: '同意退款',
  };
}

function inferRefundReturn({ cd, ticket, queueItem, s, fin }) {
  const returnTracking = ticket.returnTracking;
  s({ type: 'read', label: '退货快递单号', value: returnTracking || '无' });

  if (!returnTracking) {
    // 七天无理由退货无单号固定人工；其他原因保留原超期判断
    const reason = ticket.afterSaleReason || '';
    const remark = ticket.buyerRemark || '';

    s({ type: 'read', label: '售后原因', value: reason || '无' });
    s({ type: 'read', label: '售后说明', value: remark || '无' });

    if (reason.includes('七天无理由退货')) {
      const manualReason = '无退货快递单号，可能为超期特殊退货或次品特殊处理，请人工查询并判断是否可以同意提前无理由退货';
      s({ type: 'branch', text: `上报 → ${manualReason}` });
      return fin(escalate(manualReason));
    }

    // 其他平台标准非商责原因（无理由/个人原因类），无快递单号→直接拒绝
    const isNonQualityReason = NON_MERCHANT_REASONS.some(kw => reason.includes(kw));

    // 售后原因是"质量问题"/"其他"但buyerRemark含超期/无理由关键词（实为个人原因）
    // 三重校验：原因 + 关键词 + 签收距今>7天
    const OVERDUE_KEYWORDS = ['买重复', '买多', '买多了', '买错', '拍错', '重复购买', '不想要', '拍多', '未拆封', '没拆开'];
    const hasOverdueKeyword = (reason.includes('质量问题') || reason.includes('其他')) &&
      OVERDUE_KEYWORDS.some(kw => remark.includes(kw));
    const signedCheck = hasOverdueKeyword ? checkSignedOverDays(cd, 7) : { overdue: false };
    const isQualityOrOtherWithOverdueRemark = hasOverdueKeyword && signedCheck.overdue;
    if (hasOverdueKeyword) {
      s({ type: 'check', condition: '签收距今>7天', result: signedCheck.overdue ? `是（签收${signedCheck.days}天前 ${signedCheck.signedAt}）` : '否' });
    }

    if (isNonQualityReason || isQualityOrOtherWithOverdueRemark) {
      const rejectNote = isQualityOrOtherWithOverdueRemark
        ? `售后原因"${reason}"备注"${remark}"，签收${signedCheck.days}天前（${signedCheck.signedAt}），超售后期不支持`
        : `售后原因"${reason}"属于无理由退货诉求，超过售后期不支持`;
      s({ type: 'branch', text: `拒绝退款 → ${rejectNote}` });
      const d = reject(
        rejectNote,
        ['超过售后期，不支持无理由退货'],
        [{ doc: 'flow-5.1', section: 'overdue', summary: '超售后期无理由退货→拒绝' }]
      );
      d.rejectReason = '已超过售后期';
      d.rejectDetail = '商品已超过售后期，不支持退货，图片为发货快递截图';
      d.reasonCode = 'OVERDUE_RETURN';
      return fin(d);
    }

    // 其他质量问题类（无法自动判断）→ 上报人工
    s({ type: 'branch', text: `上报 → 售后原因"${reason}"，无退货快递单号，需人工核查` });
    return fin(escalate(`退货退款无快递单号，售后原因：${reason || '未知'}，需人工核查`));
  }

  const sharedReturnGroup = cd.sharedReturnGroup;

  // 只根据平台详情给出的关联工单处理重复退货单号
  if (ticket.returnTrackingMultiUse) {
    const usedBy = ticket.returnTrackingUsedBy && ticket.returnTrackingUsedBy.length
      ? `，已关联工单：${ticket.returnTrackingUsedBy.join('、')}`
      : '';
    s({ type: 'check', condition: '退货快递单号是否被多个售后工单使用', result: true });
    if (!sharedReturnGroup) {
      s({ type: 'branch', text: `上报 → 平台提示快递单号多次使用${usedBy}，但关联记录尚未核对` });
      return fin(escalate(`退货快递单号已被多个工单共用${usedBy}，系统没有完成关联记录核对，需人工处理`));
    }
    if (sharedReturnGroup.mode === 'incomplete') {
      appendCurrentReturnEvidenceSteps(s, cd);
      s({ type: 'branch', text: `上报 → ${sharedReturnGroup.reason}` });
      return fin(escalate(sharedReturnGroup.reason));
    }
    if (sharedReturnGroup.mode === 'combined_applications') {
      s({ type: 'read', label: '重复退货单处理', value: '当前48小时关联工单合并核对；历史关联只用于扣除已经成功退款占用的退货数量' });
      for (const history of sharedReturnGroup.historicalWorkOrders || []) {
        const status = history.consumesReturnQty
          ? '历史已执行同意退款，本次需扣除其已占用退货数量'
          : history.action === 'approve'
            ? '历史曾建议同意但没有执行记录，不占用退货数量'
            : `历史动作${history.action || '未知'}，未执行同意退款，不占用退货数量`;
        s({ type: 'read', label: `历史关联工单 ${history.workOrderNum}`, value: status });
      }
    } else {
      s({ type: 'branch', text: '上报 → 重复退货单关联结果无法识别' });
      return fin(escalate('重复退货单关联结果无法识别，需人工核对'));
    }
  }

  const aftersale = cd.erpAftersale;
  const hasRows = aftersale && aftersale.rows && aftersale.rows.length;
  s({ type: 'read', label: 'ERP售后入库记录', value: hasRows ? `${aftersale.rows.length} 条记录` : '无记录' });

  // 场景B/C公共变量（无记录和有记录未入库两种情况共用相同判断逻辑）
  const buyerRemark = ticket.buyerRemark || '';
  const hasImages = !!(ticket.images && ticket.images.length);
  const remainingHoursWait = queueItem.deadlineAt
    ? Math.max(0, (new Date(queueItem.deadlineAt).getTime() - Date.now()) / 3600000)
    : parseUrgencyHours(queueItem.urgency);

  if (!hasRows) {
    // 场景B：无入库记录，基于剩余时效自动决策
    s({ type: 'read', label: '售后说明', value: buyerRemark || '无' });
    s({ type: 'read', label: '售后图片', value: hasImages ? '有' : '无' });
    s({ type: 'read', label: '剩余时效', value: remainingHoursWait != null ? `${remainingHoursWait.toFixed(1)}小时` : '未知' });

    if (remainingHoursWait != null && remainingHoursWait > REMIND_HOURS) {
      s({ type: 'branch', text: `自动标记等待重查 → 仓库未收到退货，剩余${remainingHoursWait.toFixed(1)}h > ${REMIND_HOURS}h，等待下次扫描` });
      return fin({
        action: 'reject',
        waitingRescan: true,
        reason: `仓库未收到退货，剩余${remainingHoursWait.toFixed(1)}h，等待下次扫描自动重查`,
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.1', section: 'Step3', summary: '未入库+剩余>12h→等待重查' }],
        warnings: [],
      });
    }

    if (remainingHoursWait != null && remainingHoursWait <= REMIND_HOURS) {
      s({ type: 'branch', text: `拒绝退款 → 剩余${remainingHoursWait.toFixed(1)}h ≤ ${REMIND_HOURS}h，时效不足，立即处理` });
      return fin({ ...reject(
        `仓库暂未收到此件，已反馈快递找件`,
        ['⚠️ 时效不足，退货仓库待拆包，建议人工核实'],
        [{ doc: 'flow-5.1', section: 'Step3', summary: '未入库+剩余≤12h→拒绝' }]
      ), reasonCode: 'WAREHOUSE_NOT_RECEIVED' });
    }

    s({ type: 'branch', text: '上报 → 无法确定剩余时效' });
    return fin(escalate('退货尚未入库确认，需人工核查'));
  }

  // 必须有「卖家已收到退货」状态
  const receivedRows = aftersale.rows.filter(row =>
    row.goodsStatus && row.goodsStatus.includes('卖家已收到退货')
  );
  const hasConfirmedReceipt = receivedRows.length > 0;
  const statusList = aftersale.rows.map(r => r.goodsStatus || '?').join('；');
  s({ type: 'check', condition: `存在「卖家已收到退货」状态的入库行（实际：${statusList}）`, result: hasConfirmedReceipt });

  if (!hasConfirmedReceipt) {
    // 场景C：有ERP记录但未入库，基于剩余时效自动决策
    s({ type: 'read', label: '剩余时效', value: remainingHoursWait != null ? `${remainingHoursWait.toFixed(1)}小时` : '未知' });

    if (remainingHoursWait != null && remainingHoursWait > REMIND_HOURS) {
      s({ type: 'branch', text: `自动标记等待重查 → ERP有记录但未入库（状态：${statusList}），剩余${remainingHoursWait.toFixed(1)}h > ${REMIND_HOURS}h，等待下次扫描` });
      return fin({
        action: 'reject',
        waitingRescan: true,
        reason: `仓库未收到退货，剩余${remainingHoursWait.toFixed(1)}h，等待下次扫描自动重查`,
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.1', section: 'Step3', summary: '有记录未入库+剩余>12h→等待重查' }],
        warnings: [],
      });
    }

    if (remainingHoursWait != null && remainingHoursWait <= REMIND_HOURS) {
      s({ type: 'branch', text: `拒绝退款 → 剩余${remainingHoursWait.toFixed(1)}h ≤ ${REMIND_HOURS}h，时效不足，立即处理` });
      return fin({ ...reject(
        `仓库暂未收到此件，已反馈快递找件`,
        ['⚠️ 时效不足，退货仓库待拆包，建议人工核实'],
        [{ doc: 'flow-5.1', section: 'Step3', summary: '有记录未入库+剩余≤12h→拒绝' }]
      ), reasonCode: 'WAREHOUSE_NOT_RECEIVED' });
    }

    s({ type: 'branch', text: '上报 → 无法确定剩余时效' });
    return fin(escalate('退货尚未入库确认，需人工核查'));
  }

  // ERP 主行显示已收货，不代表商品明细已经成功采到。若展开明细为空或数量对不上，
  // 只能判采集证据不完整，不能把“没采到”翻译成“客户没退”。
  const incompleteReceiptDetails = [];
  for (const row of receivedRows) {
    const rowId = row.erpOrderId || '未知售后单';
    if (!Array.isArray(row.items) || row.items.length === 0) {
      incompleteReceiptDetails.push(`${rowId}商品明细为空`);
      continue;
    }
    let detailQuantity = 0;
    let hasInvalidQuantity = false;
    for (const item of row.items) {
      const qtyGood = Number(item && item.qtyGood);
      const qtyBad = Number(item && item.qtyBad);
      if (!Number.isFinite(qtyGood) || qtyGood < 0 || !Number.isFinite(qtyBad) || qtyBad < 0) {
        hasInvalidQuantity = true;
        break;
      }
      detailQuantity += qtyGood + qtyBad;
    }
    const hasReturnQty = row.returnQty !== undefined && row.returnQty !== null && row.returnQty !== '';
    const returnQty = Number(row.returnQty);
    if (hasInvalidQuantity || (hasReturnQty && (!Number.isFinite(returnQty) || returnQty < 0 || returnQty !== detailQuantity))) {
      incompleteReceiptDetails.push(`${rowId}退回总数与良品次品合计不一致`);
    }
  }
  if (incompleteReceiptDetails.length) {
    const reason = `ERP已收货商品明细采集不完整：${incompleteReceiptDetails.join('；')}，请重新采集后再判断`;
    s({ type: 'branch', text: `上报 → ${reason}` });
    return fin(escalate(reason));
  }

  // ── 收集入库明细 ─────────────────────────────────────────────────
  const receivedItems = [];  // { name, qtyGood, qtyBad }
  receivedRows.forEach(row => {
    (row.items || []).forEach(item => {
      const name = item.name || '';
      if (EXEMPT_ACCESSORY_KEYWORDS.some(kw => name.includes(kw))) return;
      receivedItems.push({
        name,
        specCode: item.specCode || '',
        qtyGood: parseInt(item.qtyGood) || 0,
        qtyBad: parseInt(item.qtyBad) || 0,
      });
    });
  });
  const totalGood = receivedItems.reduce((s, i) => s + i.qtyGood, 0);
  const totalBad = receivedItems.reduce((s, i) => s + i.qtyBad, 0);
  s({ type: 'read', label: '入库数量', value: `良品 ${totalGood} 件，次品 ${totalBad} 件` });

  // ── 问题收集（次品 + 后续缺件统一输出，避免短路隐藏信息）─────
  const issues = [];

  // ── 次品检查：逐商品报告 ────────────────────────────────────────
  const badItems = receivedItems.filter(i => i.qtyBad > 0);
  if (badItems.length > 0) {
    const badDesc = badItems.map(i => `${i.name}（次品${i.qtyBad}件）`).join('、');
    s({ type: 'branch', text: `上报 → 次品：${badDesc}` });
    issues.push({ type: 'qtyBad', message: `退货含次品：${badDesc}` });
  }

  // 当前有效工单共用同一退货单：主品逐工单累计，赠品按赠品子订单去重后逐规格核对
  if (sharedReturnGroup && sharedReturnGroup.mode === 'combined_applications') {
    const receivedRowProof = proveReturnItems(cd);
    if (receivedRowProof.missingFacts.length > 0) {
      return fin(escalate(
        `共用退货单的 ERP 已收货记录不完整：${receivedRowProof.missingFacts.join('；')}`,
        {
          confidence: 'high',
          rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '共用退货单入库行完整性不足→上报人工' }],
        }
      ));
    }
    const expectedItems = sharedReturnGroup.expectedItems || [];
    const historicalConsumedItems = sharedReturnGroup.historicalConsumedItems || [];
    const expectedBySpec = new Map();
    const consumedBySpec = new Map();
    for (const item of expectedItems) {
      const specCode = String(item.specCode || '').trim();
      const qty = Number(item.qty);
      if (!specCode || !Number.isFinite(qty) || qty <= 0) {
        return fin(escalate('共用退货单的当前应退商品记录不完整，需人工核对'));
      }
      const existing = expectedBySpec.get(specCode);
      if (existing) existing.qty += qty;
      else expectedBySpec.set(specCode, { specCode, name: item.name || specCode, qty });
    }
    if (!expectedBySpec.size) return fin(escalate('共用退货单没有可核对的当前应退商品记录'));
    for (const item of historicalConsumedItems) {
      const specCode = String(item.specCode || '').trim();
      const qty = Number(item.qty);
      if (!specCode || !Number.isFinite(qty) || qty <= 0) {
        return fin(escalate('共用退货单的历史退款占用记录不完整，需人工核对'));
      }
      const existing = consumedBySpec.get(specCode);
      if (existing) existing.qty += qty;
      else consumedBySpec.set(specCode, { specCode, name: item.name || specCode, qty });
    }

    const receivedBySpec = new Map();
    const missingSpecItems = [];
    for (const item of receivedItems) {
      const specCode = String(item.specCode || '').trim();
      if (!specCode && (item.qtyGood > 0 || item.qtyBad > 0)) {
        missingSpecItems.push(item.name || '未知商品');
        continue;
      }
      if (!specCode) continue;
      const existing = receivedBySpec.get(specCode) || {
        specCode,
        name: item.name || specCode,
        qtyGood: 0,
        qtyBad: 0,
      };
      existing.qtyGood += item.qtyGood;
      existing.qtyBad += item.qtyBad;
      receivedBySpec.set(specCode, existing);
    }
    if (missingSpecItems.length) {
      return fin(escalate(`共用退货单的入库商品缺少规格编码：${missingSpecItems.join('、')}`));
    }
    if (issues.length) {
      return fin(escalate(issues.map(issue => issue.message).join('；'), {
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '共用退货单含次品→上报人工' }],
      }));
    }

    const invalidHistoricalOccupancy = [];
    for (const consumed of consumedBySpec.values()) {
      const received = receivedBySpec.get(consumed.specCode);
      const actual = received ? received.qtyGood : 0;
      if (actual < consumed.qty) {
        invalidHistoricalOccupancy.push(`${consumed.name}（ERP现有${actual}件，历史已退款占用${consumed.qty}件）`);
      }
    }
    if (invalidHistoricalOccupancy.length) {
      return fin(escalate(`共用退货单历史退款占用与当前ERP入库矛盾：${invalidHistoricalOccupancy.join('、')}`, {
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '历史已退款占用超过当前可证明入库数量→上报人工' }],
      }));
    }

    const shortages = [];
    for (const expected of expectedBySpec.values()) {
      const received = receivedBySpec.get(expected.specCode);
      const actual = received ? received.qtyGood : 0;
      const consumed = consumedBySpec.get(expected.specCode);
      const occupied = consumed ? consumed.qty : 0;
      const available = Math.max(0, actual - occupied);
      if (available < expected.qty) {
        shortages.push(
          `${expected.name}（本次可用${available}件，应退${expected.qty}件${occupied ? `；历史已退款占用${occupied}件` : ''}）`
        );
      }
    }
    if (shortages.length) {
      return fin(escalate(`共用退货单可用于本次退款的退货数量不足：${shortages.join('、')}`, {
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '扣除历史已成功退款占用后，本次逐规格数量不足→上报人工' }],
      }));
    }

    const extras = [];
    for (const received of receivedBySpec.values()) {
      const expected = expectedBySpec.get(received.specCode);
      const consumed = consumedBySpec.get(received.specCode);
      const extraQty = received.qtyGood - (consumed ? consumed.qty : 0) - (expected ? expected.qty : 0);
      if (extraQty > 0) extras.push(`${received.name}多${extraQty}件`);
    }
    const summary = [...expectedBySpec.values()].map(item => `${item.name}×${item.qty}`).join('、');
    const consumedSummary = [...consumedBySpec.values()].map(item => `${item.name}×${item.qty}`).join('、');
    const decision = approve(
      `共用退货单逐规格核对通过：${summary}${consumedSummary ? `；历史已退款占用：${consumedSummary}` : ''}${extras.length ? `；确认多退：${extras.join('、')}` : ''}`,
      [{ doc: 'flow-5.1', section: 'Step4', summary: '平台明确提示共用退货单；当前工单合并并扣除历史已成功退款占用后核对通过→同意退款' }]
    );
    decision.requiresHumanReview = true;
    decision.autoExecutionBlocked = true;
    decision.humanTriggeredExecutionAllowed = true;
    decision.recommendedActionLabel = '同意退款';
    if (extras.length) decision.warnings = [`客户实际多退：${extras.join('、')}`];
    return fin(decision);
  }

  // ── 逐商品对比（有 productArchive 时）────────────────────────────
  if (!ticket.returnTrackingMultiUse && !sharedReturnGroup && issues.length === 0) {
    const mixedReturn = inferMixedReturn(cd, s);
    if (mixedReturn) return fin(mixedReturn);
  }

  const subOrders = ticket.subOrders || [];
  const gifts = ticket.gifts || [];
  const giftShipmentState = getGiftShipmentState(cd);
  const giftDefinitelyUnshipped = gifts.length > 0 && giftShipmentState.definitelyUnshipped;
  if (giftDefinitelyUnshipped) {
    s({
      type: 'check',
      condition: '赠品是否实际发出',
      result: `否（${giftShipmentState.statuses.join('/')}，无快递单号）`,
    });
  }

  // 合并所有子订单的商品档案（多子订单各需独立 product-match）
  const productArchives = cd.productArchives || [];
  const productMatches = cd.productMatches || [];
  let archiveSubItems = [];
  // 向后兼容：旧数据无 productArchives 数组时，使用 productArchive 单字段
  if (productArchives.length === 0 && cd.productArchive && cd.productArchive.subItems) {
    archiveSubItems = cd.productArchive.subItems;
    // 单品向后兼容：subItems 为空但有 title → 构造虚拟 subItem
    if (archiveSubItems.length === 0 && cd.productArchive.title) {
      archiveSubItems = [{ name: (cd.productArchive.title || '').split(';')[0].split('-')[0].trim(), specCode: cd.productArchive.outerId, qty: 1 }];
    }
  } else {
    for (const pa of productArchives) {
      if (pa && pa.subItems && pa.subItems.length > 0) {
        for (const item of pa.subItems) {
          archiveSubItems.push({ ...item, _subOrderId: pa.subOrderId });
        }
      } else if (pa && pa.title) {
        // 单品（type=0，subItems 为空）：用档案 title 构造虚拟 subItem，与赠品处理对称
        archiveSubItems.push({ name: (pa.title || '').split(';')[0].split('-')[0].trim(), specCode: pa.outerId, qty: 1, _subOrderId: pa.subOrderId });
      }
    }
  }

  // 检查 product-match 是否有任何子订单失败
  const anyMatchFailed = productMatches.length > 0 && productMatches.every(m => m.error || m.matched === false);
  const anyArchiveAvailable = productArchives.some(pa => pa && pa.subItems);
  // 全部子订单 product-match 失败且无档案可用 → 上报
  if (anyMatchFailed && !anyArchiveAvailable && archiveSubItems.length === 0) {
    const allErrors = productMatches.map(m => `${m.subOrderId || '?'}: ${m.error || 'attr1未匹配'}`).join('; ');
    s({ type: 'branch', text: `上报 → 所有子订单对应表匹配失败，无法确认商品明细` });
    return fin(escalate(`商品对应表匹配失败（${allErrors}），需人工核查`, {
      rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '全部子订单 attr1 mismatch → 上报' }],
    }));
  }

  // 只有实际发出或无法明确证明未发出的赠品才进入应退集合。
  // 待审核/待打印快递单/待发货且无快递单号，沿用既有仅退款规则按未发货处理。
  const giftArchive = giftDefinitelyUnshipped ? null : cd.giftProductArchive;
  let giftArchiveSubItems = (giftArchive && giftArchive.subItems && giftArchive.subItems.length > 0)
    ? giftArchive.subItems
    : [];
  if (giftArchive && giftArchiveSubItems.length === 0 && giftArchive.title) {
    // 单品赠品：用档案 title 构造虚拟 subItem（qty=1，名称取分号前）
    giftArchiveSubItems = [{ name: (giftArchive.title || '').split(';')[0].split('-')[0].trim(), specCode: giftArchive.outerId, qty: 1 }];
  }

  if (archiveSubItems.length > 0) {
    // ── 逐商品匹配 ──────────────────────────────────────────────
    // 每个主子订单必须使用自己的 afterSaleNum，禁止跨子订单复用第一个倍数。
    // 旧单子订单仅有一条且历史档案没有 _subOrderId 时，仍兼容使用唯一子订单。
    const subOrderById = new Map(subOrders.map(order => [String(order.id), order]));
    function resolveMainAfterSaleNum(exp) {
      let order = null;
      if (exp._subOrderId !== undefined && exp._subOrderId !== null && exp._subOrderId !== '') {
        order = subOrderById.get(String(exp._subOrderId)) || null;
      } else if (subOrders.length === 1) {
        order = subOrders[0];
      }
      if (!order) return null;
      const qty = Number(order.afterSaleNum);
      return Number.isFinite(qty) && qty > 0 ? qty : null;
    }

    const unresolvedMainItem = archiveSubItems.find(exp => {
      const isExempt = EXEMPT_ACCESSORY_KEYWORDS.some(kw => (exp.name || '').includes(kw));
      return !isExempt && resolveMainAfterSaleNum(exp) === null;
    });
    if (unresolvedMainItem) {
      const subOrderLabel = unresolvedMainItem._subOrderId || '缺失';
      s({ type: 'branch', text: '上报 → 主商品无法确定对应子订单倍数，禁止猜测数量' });
      return fin(escalate(`主商品数量归属不完整（商品：${unresolvedMainItem.name || '未知'}，子订单：${subOrderLabel}），无法确定 afterSaleNum，需人工核查`));
    }

    const matchResults = [];  // { expected: item, expectedQty, matched, receivedQty, status }

    // 同一退货单下，只统计明确“卖家已收到退货”的行；同规格跨 ERP 行先合计，再与应退总量比较。
    // 这避免同一规格分散在多个入库行时，被旧的一次性“占用整行”算法制造出假缺件。
    const groupedReceived = [];
    const receivedIndexByKey = new Map();
    receivedItems.forEach(ri => {
      const specCode = String(ri.specCode || '').trim();
      const nameNorm = String(ri.name || '').replace(/\s+/g, '');
      const key = specCode ? `spec:${specCode}` : `name:${nameNorm}`;
      let idx = receivedIndexByKey.get(key);
      if (idx === undefined) {
        idx = groupedReceived.length;
        receivedIndexByKey.set(key, idx);
        groupedReceived.push({ ...ri, qtyGood: 0, qtyBad: 0 });
      }
      groupedReceived[idx].qtyGood += Number(ri.qtyGood) || 0;
      groupedReceived[idx].qtyBad += Number(ri.qtyBad) || 0;
    });
    const usedReceived = new Set();  // 已匹配的“规格汇总项”索引

    const groupedMainExpected = [];
    const mainExpectedIndexByKey = new Map();
    archiveSubItems.forEach(exp => {
      const isExempt = EXEMPT_ACCESSORY_KEYWORDS.some(kw => (exp.name || '').includes(kw));
      if (isExempt) return;
      const afterSaleNum = resolveMainAfterSaleNum(exp);
      const expQty = (exp.qty || 1) * afterSaleNum;
      const specCode = String(exp.specCode || '').trim();
      const nameNorm = String(exp.name || '').replace(/\s+/g, '');
      const key = specCode ? `spec:${specCode}` : `name:${nameNorm}`;
      let idx = mainExpectedIndexByKey.get(key);
      if (idx === undefined) {
        idx = groupedMainExpected.length;
        mainExpectedIndexByKey.set(key, idx);
        groupedMainExpected.push({ ...exp, expectedQty: 0 });
      }
      groupedMainExpected[idx].expectedQty += expQty;
    });

    // 主品按规格汇总后匹配
    groupedMainExpected.forEach(exp => {
      const expQty = exp.expectedQty;

      let bestIdx = -1;
      let bestScore = 0;
      groupedReceived.forEach((ri, idx) => {
        if (usedReceived.has(idx)) return;
        const expSpec = String(exp.specCode || '').trim();
        const riSpec = String(ri.specCode || '').trim();
        if (expSpec && riSpec && expSpec === riSpec) {
          bestIdx = idx;
          bestScore = Number.MAX_SAFE_INTEGER;
          return;
        }
        if (bestScore === Number.MAX_SAFE_INTEGER) return;
        const nameA = (exp.name || '').replace(/\s+/g, '');
        const nameB = (ri.name || '').replace(/\s+/g, '');
        if (nameA.includes(nameB) || nameB.includes(nameA)) {
          const score = Math.min(nameA.length, nameB.length);
          if (score > bestScore) { bestScore = score; bestIdx = idx; }
        }
      });

      if (bestIdx >= 0) {
        usedReceived.add(bestIdx);
        const ri = groupedReceived[bestIdx];
        const status = ri.qtyGood >= expQty ? 'ok' : 'short';
        matchResults.push({ expected: exp.name, expectedQty: expQty, matched: ri.name, receivedQty: ri.qtyGood, status, source: '主品', specCode: exp.specCode || ri.specCode || '' });
      } else {
        matchResults.push({ expected: exp.name, expectedQty: expQty, matched: null, receivedQty: 0, status: 'missing', source: '主品', specCode: exp.specCode || '' });
      }
    });

    // 赠品子品匹配（有 giftProductArchive 时）
    // 如果赠品和主品是同一种商品（名称包含匹配），合并到主品的 expectedQty，不单独占用入库行
    const giftAfterSaleNum = (gifts[0] && gifts[0].afterSaleNum) || 1;
    giftArchiveSubItems.forEach(exp => {
      const isExempt = EXEMPT_ACCESSORY_KEYWORDS.some(kw => (exp.name || '').includes(kw));
      if (isExempt) return;
      const expQty = (exp.qty || 1) * giftAfterSaleNum;
      const giftNameNorm = (exp.name || '').replace(/\s+/g, '');

      // 先检查是否和某个已匹配的主品是同一种商品 → 合并
      const sameItemMain = matchResults.find(m => {
        if (!m.matched) return false;
        const mainName = (m.matched || '').replace(/\s+/g, '');
        return mainName.includes(giftNameNorm) || giftNameNorm.includes(mainName);
      });
      if (sameItemMain) {
        // 合并：保留主品/赠品各自期望数，避免后续把“赠品未进本次退货入库”误写成“主品少退”。
        sameItemMain.giftExpectedQty = (sameItemMain.giftExpectedQty || 0) + expQty;
        sameItemMain.expectedQty += expQty;
        sameItemMain.status = sameItemMain.receivedQty >= sameItemMain.expectedQty ? 'ok' : 'short';
        sameItemMain.source = '主品+赠品';
        return;
      }

      // 赠品和主品不同 → 在已收货规格汇总中独立匹配
      let bestIdx = -1;
      let bestScore = 0;
      groupedReceived.forEach((ri, idx) => {
        if (usedReceived.has(idx)) return;
        const expSpec = String(exp.specCode || '').trim();
        const riSpec = String(ri.specCode || '').trim();
        if (expSpec && riSpec && expSpec === riSpec) {
          bestIdx = idx;
          bestScore = Number.MAX_SAFE_INTEGER;
          return;
        }
        if (bestScore === Number.MAX_SAFE_INTEGER) return;
        const nameA = giftNameNorm;
        const nameB = (ri.name || '').replace(/\s+/g, '');
        if (nameA.includes(nameB) || nameB.includes(nameA)) {
          const score = Math.min(nameA.length, nameB.length);
          if (score > bestScore) { bestScore = score; bestIdx = idx; }
        }
      });

      if (bestIdx >= 0) {
        usedReceived.add(bestIdx);
        const ri = groupedReceived[bestIdx];
        const status = ri.qtyGood >= expQty ? 'ok' : 'short';
        matchResults.push({ expected: exp.name, expectedQty: expQty, matched: ri.name, receivedQty: ri.qtyGood, status, source: '赠品', specCode: exp.specCode || ri.specCode || '' });
      } else {
        matchResults.push({ expected: exp.name, expectedQty: expQty, matched: null, receivedQty: 0, status: 'missing', source: '赠品', specCode: exp.specCode || '' });
      }
    });

    // 输出匹配结果
    matchResults.forEach(m => {
      if (m.source === '主品+赠品' && m.status !== 'ok') {
        const giftExpectedQty = m.giftExpectedQty || 0;
        const mainExpectedQty = Math.max(0, m.expectedQty - giftExpectedQty);
        const mainComplete = m.receivedQty >= mainExpectedQty;
        s({
          type: 'check',
          condition: `[主+赠]${m.expected}`,
          result: mainComplete
            ? `△ 主品期望${mainExpectedQty}件，入库${m.receivedQty}件（主品完整）；赠品另${giftExpectedQty}件未在本次退货入库，转查赠品独立物流`
            : `✗ 主品期望${mainExpectedQty}件，入库${m.receivedQty}件；赠品另${giftExpectedQty}件，主品本身已不足`,
        });
        return;
      }
      if (m.source === '赠品' && m.status !== 'ok') {
        s({
          type: 'check',
          condition: `[赠]${m.expected}`,
          result: `△ 本次退货入库${m.receivedQty}件/应退${m.expectedQty}件；转查赠品独立发货物流`,
        });
        return;
      }
      const label = m.status === 'ok' ? '✓' : m.status === 'short' ? '✗不足' : '✗缺失';
      const srcTag = m.source === '赠品' ? '[赠]' : '';
      s({ type: 'check', condition: `${srcTag}${m.expected}`, result: `${label} 期望${m.expectedQty}件，入库${m.receivedQty}件${m.matched ? `（匹配：${m.matched}）` : ''}` });
    });

    // 检查赠品是否在入库中（未匹配的入库项可能是赠品或 archive 缺失的品类）
    const unmatchedReceived = groupedReceived.filter((_, idx) => !usedReceived.has(idx));
    if (unmatchedReceived.length > 0) {
      const giftDesc = unmatchedReceived.map(i => `${i.name}(${i.qtyGood}件)`).join('、');
      s({ type: 'read', label: '入库额外项（可能为赠品）', value: giftDesc });
    }

    // 判断结果
    const hasShortage = matchResults.some(m => m.status !== 'ok');
    if (hasShortage) {
      const shortItems = matchResults.filter(m => m.status !== 'ok');
      const mainShortItems = shortItems.filter(m => {
        if (m.source === '赠品') return false;
        if (m.source === '主品+赠品') {
          const mainExpectedQty = Math.max(0, m.expectedQty - (m.giftExpectedQty || 0));
          return m.receivedQty < mainExpectedQty;
        }
        return true;
      });
      const shortDesc = shortItems.map(m => {
        const name = (m.expected || '').replace(/\s+/g, '');
        if (m.status === 'missing') return `${name}（退货里没有）`;
        return `${name}（退了${m.receivedQty}件，应退${m.expectedQty}件）`;
      }).join('，');

      const hasGiftShortage = shortItems.some(m => m.source === '赠品' || m.source === '主品+赠品');
      const giftMatchResults = matchResults.filter(m =>
        m.source === '赠品' || (m.source === '主品+赠品' && (m.giftExpectedQty || 0) > 0)
      );
      const allGiftCompletelyMissing = giftMatchResults.length > 0 && giftMatchResults.every(m => {
        if (m.source === '赠品') return m.receivedQty === 0;
        const mainExpectedQty = Math.max(0, m.expectedQty - (m.giftExpectedQty || 0));
        const giftReceivedQty = Math.max(0, m.receivedQty - mainExpectedQty);
        return giftReceivedQty === 0;
      });
      let giftOutbound = null;
      if (hasGiftShortage) {
        giftOutbound = observeGiftOutboundLogistics(cd);
        const giftSubOrderId = (gifts[0] && gifts[0].id) || '未知';
        if (giftOutbound.packages.length > 0) {
          s({
            type: 'read',
            label: '赠品发货包裹',
            value: `子订单${giftSubOrderId}，共${giftOutbound.packages.length}个运单：${giftOutbound.trackings.join('、')}`,
          });
          giftOutbound.packages.forEach(pkg => {
            const result = pkg.returnedSigned
              ? '已退回签收'
              : pkg.interceptSucceeded
                ? '拦截成功，已进入退回'
                : pkg.returned
                  ? '识别到退回节点，但尚未确认退回签收'
                  : pkg.signed
                  ? '已签收，未识别到明确退回证据'
                  : pkg.yizhan
                    ? '驿站待取，未识别到明确退回证据'
                    : pkg.hasLogistics
                      ? '仍在运输/配送，未识别到明确退回证据'
                      : '未采集到可核验物流';
            s({ type: 'check', condition: `[赠品物流]${pkg.tracking}`, result });
          });
          s({
            type: 'read',
            label: '赠品发货物流观察',
            value: `${giftOutbound.returnedSignedCount}/${giftOutbound.packages.length}个包裹已退回签收，${giftOutbound.returnedCount}/${giftOutbound.packages.length}个包裹识别到退回证据；当前仅供人工复核，不改变自动放行条件`,
          });
        } else {
          s({
            type: 'read',
            label: '赠品发货物流观察',
            value: `子订单${giftSubOrderId}未取得可核验运单号；当前仅供人工复核，不改变自动放行条件`,
          });
        }
      }

      // 仅在“单子订单 + 单一主商品 + 主品少退”这个固定分支中提供退款金额辅助。
      // 独立赠品必须已随退货入库，或物流明确显示已退回签收 / 拦截成功；其他情况继续走原人工分支。
      const singleMainExpected = groupedMainExpected.length === 1 ? groupedMainExpected[0] : null;
      const mainAfterSaleNum = singleMainExpected ? resolveMainAfterSaleNum(singleMainExpected) : null;
      const physicalQtyPerSet = singleMainExpected && mainAfterSaleNum
        ? singleMainExpected.expectedQty / mainAfterSaleNum
        : null;
      const mainProductMatch = subOrders.length === 1
        ? productMatches.find(match => String(match.subOrderId || '') === String(subOrders[0].id || '')) || productMatches[0]
        : null;
      const separateGiftSafeForPricing = gifts.length === 0 || (
        !giftDefinitelyUnshipped
        && giftArchiveSubItems.length > 0
        && (
          !hasGiftShortage
          || Boolean(giftOutbound && giftOutbound.allReturnedSigned)
          || Boolean(giftOutbound && giftOutbound.allInterceptSucceeded)
        )
      );
      const amountBase = Number(ticket.amount);
      const pricingBranchEligible = issues.length === 0
        && subOrders.length === 1
        && groupedMainExpected.length === 1
        && mainShortItems.length === 1
        && unmatchedReceived.length === 0
        && Number.isInteger(physicalQtyPerSet)
        && physicalQtyPerSet > 0
        && mainAfterSaleNum !== null
        && mainProductMatch
        && mainProductMatch.specCode
        && Number.isFinite(amountBase)
        && amountBase > 0
        && separateGiftSafeForPricing;

      if (pricingBranchEligible) {
        const mainShort = mainShortItems[0];
        const pricing = resolveSkuPricing({
          specCode: mainProductMatch.specCode,
          specName: subOrders[0].attr1 || '',
          physicalQty: physicalQtyPerSet,
        });

        if (pricing.status === 'confirmation_required') {
          const mismatchText = pricing.compositionMismatch
            ? `；已保存的ERP实际组成是${pricing.savedPhysicalQty}件，本次读取为${pricing.physicalQty}件`
            : '';
          s({ type: 'branch', text: `等待SKU计价确认 → ${pricing.specName || pricing.specCode}${mismatchText}` });
          return fin(escalate(`该规格疑似包含随主品赠送数量，需先确认计价主品/赠品数量${mismatchText}`, {
            confidence: 'high',
            rulesApplied: [{ doc: 'flow-5.1', section: 'Step4c', summary: '单商品部分退货遇到疑似买赠SKU→先确认SKU计价关系，仅本地重推理' }],
            autoExecutionBlocked: true,
            humanTriggeredExecutionAllowed: false,
            skuPricingPending: {
              specCode: pricing.specCode,
              specName: pricing.specName,
              physicalQty: pricing.physicalQty,
              suggestedPricedQty: pricing.suggestedPricedQty,
              suggestedBundledGiftQty: pricing.suggestedBundledGiftQty,
              compositionMismatch: Boolean(pricing.compositionMismatch),
            },
          }));
        }

        if (pricing.status === 'resolved') {
          const totalPricedQty = pricing.pricedQty * mainAfterSaleNum;
          const totalBundledGiftQty = pricing.bundledGiftQty * mainAfterSaleNum;
          const refundablePricedQty = Math.max(0, Math.min(
            totalPricedQty,
            Number(mainShort.receivedQty || 0) - totalBundledGiftQty,
          ));
          const recommendedAmount = Math.round((amountBase / totalPricedQty * refundablePricedQty + Number.EPSILON) * 100) / 100;
          const compactAmount = Number(recommendedAmount.toFixed(2)).toString();
          const compactBase = Number(amountBase.toFixed(2)).toString();
          const formula = `${compactBase}/${totalPricedQty}*${refundablePricedQty}=${compactAmount}`;

          s({
            type: 'branch',
            text: `推荐人工拒绝退款并修改金额 → ${formula}`,
          });
          const decision = reject(
            `部分退货：实际退回${mainShort.receivedQty}件，应退${mainShort.expectedQty}件；建议退款金额¥${recommendedAmount.toFixed(2)}（${formula}）`,
            ['⚠️ 仅提供人工退款金额辅助，禁止无人自动执行'],
            [{ doc: 'flow-5.1', section: 'Step4c', summary: '单商品部分退货→按SKU计价主品数量计算建议退款金额，人工确认后拒绝并修改金额' }],
          );
          decision.reasonCode = 'PARTIAL_RETURN_AMOUNT_MANUAL';
          decision.rejectReason = '其他';
          const shortQty = Math.max(0, Number(mainShort.expectedQty || 0) - Number(mainShort.receivedQty || 0));
          const shortProductName = String(mainShort.name || singleMainExpected.name || subOrders[0].attr1 || '商品').trim();
          decision.rejectDetail = `退回少${shortQty}件${shortProductName}，修改金额${formula}`;
          decision.requiresHumanReview = true;
          decision.autoExecutionBlocked = true;
          decision.humanTriggeredExecutionAllowed = true;
          decision.recommendedActionLabel = `拒绝退款（修改金额¥${recommendedAmount.toFixed(2)}）`;
          decision.refundAmountRecommendation = {
            baseAmount: amountBase,
            physicalQtyPerSet,
            pricedQtyPerSet: pricing.pricedQty,
            bundledGiftQtyPerSet: pricing.bundledGiftQty,
            setCount: mainAfterSaleNum,
            receivedQty: Number(mainShort.receivedQty || 0),
            refundablePricedQty,
            recommendedAmount,
            formula,
            pricingSource: pricing.source,
            specCode: pricing.specCode,
          };
          return fin(decision);
        }
      }

      if (hasGiftShortage && mainShortItems.length === 0 && giftOutbound && giftOutbound.allReturned) {
        const packageCount = giftOutbound.packages.length;
        const giftReturnSummary = giftOutbound.allReturnedSigned
          ? `赠品${packageCount}个包裹均已退回签收`
          : `赠品${packageCount}个包裹均已进入明确退回链路（退回途中/到达商家仓库/已退回签收）`;
        s({
          type: 'branch',
          text: `推荐人工确认后同意退款 → 主品已完整入库，${giftReturnSummary}；实际退回商品不存在少退`,
        });
        const decision = approve(
          `主品已完整退回；${giftReturnSummary}，实际退回商品不存在少退；人工确认后可同意退款`,
          [{ doc: 'flow-5.1', section: 'Step4b', summary: '主品完整且赠品全部包裹已明确进入退回链路→仅允许人工确认后同意退款' }]
        );
        decision.requiresHumanReview = true;
        decision.autoExecutionBlocked = true;
        decision.humanTriggeredExecutionAllowed = true;
        decision.recommendedActionLabel = '同意退款';
        return fin(decision);
      } else if (
        hasGiftShortage
        && mainShortItems.length === 0
        && allGiftCompletelyMissing
        && giftOutbound
        && giftOutbound.signedCount > 0
      ) {
        const giftStateSummary = summarizeGiftOutboundState(giftOutbound);
        s({
          type: 'branch',
          text: `推荐人工拒绝退款 → 主品已完整入库；整套赠品未随本次退货入库；${giftStateSummary}`,
        });
        const decision = reject(
          `主品已完整退回；整套赠品未随本次退货入库；${giftStateSummary}`,
          ['⚠️ 赠品未退回分支禁止无人自动执行；人工核对无误后可执行拒绝退款'],
          [{ doc: 'flow-5.1', section: 'Step4b', summary: '主品完整且整套赠品已签收未退回→仅允许人工确认后拒绝退款' }],
        );
        decision.reasonCode = 'GIFT_NOT_RETURNED_SIGNED';
        decision.rejectReason = '其他';
        decision.rejectDetail = '已收到退回主商品，但赠品暂未收到退回，请将赠品一并退回后再申请退款';
        decision.requiresHumanReview = true;
        decision.autoExecutionBlocked = true;
        decision.humanTriggeredExecutionAllowed = true;
        decision.recommendedActionLabel = '拒绝退款';
        return fin(decision);
      } else if (hasGiftShortage && mainShortItems.length === 0 && allGiftCompletelyMissing) {
        const giftStateSummary = summarizeGiftOutboundState(giftOutbound);
        s({
          type: 'branch',
          text: `上报 → 主品已完整入库；整套赠品未随本次退货入库；${giftStateSummary}`,
        });
        issues.push({
          type: 'shortage',
          message: `主品已完整退回；整套赠品未随本次退货入库；${giftStateSummary}`,
        });
      } else {
        s({ type: 'branch', text: `上报 → 入库不足：${shortDesc}` });
        issues.push({ type: 'shortage', message: `退货数量不足：${shortDesc}` });
      }
    }

    // 汇总所有问题统一上报
    if (issues.length > 0) {
      return fin(escalate(issues.map(i => i.message).join('；'), {
        confidence: 'high',
        rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '退货异常→上报人工' }],
      }));
    }

    // 全部已知品匹配通过，但有未匹配的入库项
    if (unmatchedReceived.length > 0) {
      const matchedSummary = matchResults.map(m => {
        const name = (m.matched || m.expected || '').replace(/\s+/g, '');
        return `${name}×${m.receivedQty}`;
      }).join('、');
      const unmatchedSummary = unmatchedReceived.map(i => {
        const name = (i.name || '').replace(/\s+/g, '');
        return `${name}×${i.qtyGood}件`;
      }).join('、');
      s({ type: 'branch', text: `上报 → ${unmatchedSummary} 未在对应表中` });
      return fin(escalate(
        `对应表查无此规格：${unmatchedSummary}（已匹配 ${matchedSummary}），请确认是否为赠品或活动搭配`,
        {
          confidence: 'medium',
          rulesApplied: [{ doc: 'flow-5.1', section: 'Step4', summary: '对应表缺规格→上报' }],
          warnings: [`未匹配商品：${unmatchedReceived.map(i => i.name).join('、')}`],
        }
      ));
    }

    // 全部品匹配通过且无未匹配项
    const totalExpected = matchResults.reduce((s, m) => s + m.expectedQty, 0);
    const summary = matchResults.map(m => {
      const name = (m.expected || '').replace(/\s+/g, '');
      return `${name}×${m.expectedQty}`;
    }).join('、');
    const surplus = totalGood - totalExpected;
    const surplusWarning = surplus > 0
      ? [`入库${totalGood}件，比期望多${surplus}件（可能少申请了退货份数）`]
      : [];
    if (surplus > 0) {
      s({ type: 'read', label: '入库多于期望', value: `多${surplus}件` });
    }
    s({ type: 'branch', text: `同意退款 → ${summary}，入库${totalGood}件 ≥ 期望${totalExpected}件` });
    const approveResult = approve(
      `核对通过：${summary}，实退${totalGood}件${surplus > 0 ? `（多${surplus}件）` : ''}`,
      [{ doc: 'flow-5.1', section: 'Step4', summary: '逐商品对比通过→同意退款' }]
    );
    if (surplusWarning.length) approveResult.warnings = surplusWarning;
    return fin(approveResult);
  }

  // ── 无 productArchive 时的降级逻辑：上报人工 ─────────────────────
  let expectedMainQty = 0;
  subOrders.forEach(so => {
    expectedMainQty += (so.afterSaleNum || 1);
  });
  let expectedGiftQty = 0;
  if (!giftDefinitelyUnshipped) {
    gifts.forEach(g => {
      const attr = g.attr1 || '';
      const parts = attr.split(/[+＋、]/).filter(Boolean);
      expectedGiftQty += parts.length > 0 ? parts.length : 1;
    });
  }
  const expectedQty = expectedMainQty + expectedGiftQty;
  const qtyDesc = expectedGiftQty > 0 ? `主品${expectedMainQty}件+赠品${expectedGiftQty}件` : `${expectedMainQty}件`;

  s({ type: 'check', condition: `良品 ${totalGood} ≥ 应退 ${expectedQty}（${qtyDesc}，无商品档案按单品算）`, result: totalGood >= expectedQty });

  // 无 productArchive 时无法准确计算应退数量，禁止自动批准
  s({ type: 'branch', text: `上报 → 缺少商品档案，无法核对应退数量` });
  return fin(escalate(
    `缺少商品档案，无法核对明细（入库${totalGood}件，申请退${expectedMainQty}件）`,
    [{ doc: 'flow-5.1', section: 'Step4', summary: '无档案→上报人工（安全优先）' }]
  ));
}

// ── 主入口：校验 + 路由 ───────────────────────────────────────────
// 变更规则：只修改此函数时，不影响 inferRefundOnly / inferRefundReturn；
// 修改某个 flow 函数时，只影响该类型工单，不影响其他类型。
function inferDecision(sim, queueItem) {
  const steps = [];
  function s(step) { steps.push(step); return step; }
  function fin(decision) {
    const finalized = { ...decision, steps };
    finalized.courierActions = decision.courierActions ?? buildCourierActions(
      sim.collectedData || {},
      sim.collectedData?.ticket || {},
      finalized,
      queueItem || {},
    );
    return finalized;
  }

  const cd = sim.collectedData || {};
  const ticket = cd.ticket || {};
  const offlineExchange = isOfflineExchange(queueItem.type, ticket.type, ticket.afterSaleType, ticket.subBizType);
  const type = offlineExchange ? '线下换货' : queueItem.type;
  const incompleteOriginalSearches = [
    ...(cd.erpSearches || []),
    ...(cd.giftErpSearches || []),
  ].filter(search => search.rows?.excludedReshipmentCount
    && (!search.rows.rows?.length || search.rows.originalLogisticsError));
  const hasReshipmentVerificationError = cd.erpReshipmentVerificationError || incompleteOriginalSearches.length;

  // ── hint 覆盖 ─────────────────────────────────────────────────
  const hint = queueItem.hint || '';
  if (hint && !offlineExchange && !hasReshipmentVerificationError) {
    s({ type: 'read', label: '用户评价指令', value: hint });
    const hintAction = parseHintAction(hint);
    s({ type: 'check', condition: '解析评价指令', result: hintAction ? `→ ${hintAction}` : '未识别' });
    // 物流待补传分支没有系统执行能力，评价指令也不能覆盖人工处理约束。
    const keepShipmentManual = hintAction && type === '仅退款' && findUnreportedShipmentTrackings(
      cd, ticket, evaluateRefundOnlyTrackings(cd, [
        ...getErpRows(cd, 'erpSearch'),
        ...getErpRows(cd, 'giftErpSearch'),
      ]),
    ).length > 0;
    if (hintAction && !keepShipmentManual) {
      s({ type: 'branch', text: `执行评价指令覆盖 → ${hintAction}` });
      const hintedMerchantFault = MERCHANT_FAULT_REASONS.some(kw => String(ticket.afterSaleReason || '').includes(kw));
      const merchantReturnApplication = hintedMerchantFault
        && type === '退货退款'
        && !String(ticket.returnTracking || '').trim()
        && String(cd.platformStage && cd.platformStage.raw || '') === '商家-待处理';
      const constrainedReasons = [
        ...(hintedMerchantFault ? ['商责'] : []),
        ...(type === '换货' ? ['换货'] : []),
      ];
      const hintedDecision = {
        action: hintAction,
        reason: `根据评价内容调整：${hint}`,
        confidence: 'high',
        rulesApplied: [],
        warnings: [],
        hinted: true,
      };
      if (constrainedReasons.length) {
        hintedDecision.requiresHumanReview = true;
        hintedDecision.autoExecutionBlocked = true;
        hintedDecision.humanTriggeredExecutionAllowed = merchantReturnApplication
          ? false
          : hintAction === 'approve' || hintAction === 'reject';
        hintedDecision.manualReviewReasons = constrainedReasons;
        hintedDecision.recommendedActionLabel = merchantReturnApplication
          ? ({ approve: '同意退货', reject: '拒绝退货', escalate: '人工判断' }[hintAction])
          : (type === '换货' && hintAction === 'approve'
              ? '同意换货'
              : (type === '换货' && hintAction === 'reject' ? '拒绝换货' : undefined));
        hintedDecision.warnings = [
          merchantReturnApplication
            ? '⚠️ 商责退货申请只记录推荐，不提供系统执行；请人工在平台核实原因后操作'
            : `⚠️ ${constrainedReasons.join('+')}工单禁止无人自动执行；当前动作只能由人工确认后触发`,
          ...(type === '换货' ? ['请确认正确商品是否已提前补发/换出，避免再次生成发货单'] : []),
        ];
      }
      return fin(hintedDecision);
    }
    s({ type: 'branch', text: keepShipmentManual ? '发货物流待补传，评价指令保留人工处理' : '评价指令未识别为操作，继续规则推理' });
  }

  // ── 平台终态检测（优先于一切校验）────────────────────────────────
  // 工单已终结（退款成功/已关闭等）→ 无需操作，自动归档
  // 注意：此检测不依赖 erpSearch，必须在 validateCollectedData 之前执行
  const workOrderStatus = ticket.workOrderStatus || '';

  // 已取消/取消中 → 上报人工确认（可能恢复，不入终态 skip）
  const CANCELLED_STATES = ['已取消', '用户已取消', '取消中'];
  if (workOrderStatus && CANCELLED_STATES.some(cs => workOrderStatus.includes(cs))) {
    s({ type: 'read', label: '工单状态', value: workOrderStatus });
    s({ type: 'branch', text: `等待归档 → 客户取消退款，建议人工取消拦截快递` });
    return fin({
      action: 'wait_archive',
      reason: `工单状态：${workOrderStatus}，客户取消退款，建议人工取消拦截快递`,
      confidence: 'high',
      rulesApplied: [{ doc: 'INDEX.md', section: '工单取消', summary: '取消状态→等待归档+提醒取消拦截' }],
      warnings: ['客户取消退款，如有拦截记录请取消快递拦截'],
    });
  }

  const TERMINAL_STATES = ['已退款', '退款成功', '已完成退款', '已关闭', '已撤销', '客服-已同意', '客服-已拒绝'];
  if (workOrderStatus && TERMINAL_STATES.some(ts => workOrderStatus.includes(ts))) {
    s({ type: 'read', label: '工单状态', value: workOrderStatus });
    s({ type: 'branch', text: `工单已终结（${workOrderStatus}），平台已自动处理，无需操作` });
    return fin({
      action: 'skip',
      reason: `工单状态：${workOrderStatus}，平台已自动处理，无需操作`,
      confidence: 'high',
      rulesApplied: [],
      warnings: [],
    });
  }

  // ── 工单不可访问 → 按来源分流 ───────────────────────────────
  // 必须在 validateCollectedData 之前，因为此时 ticket 为 null
  // 扫描刚发现的 live 工单：列表反查未命中不是明确终态，保留待复查。
  // 非扫描来源保留旧行为，避免历史/手工场景重复卡住。
  // 注意："不属于当前商家" 不在此处处理——这是账号注入异常，不是工单终态。
  //       下方 validateCollectedData (ticket=null) 会捕获并 escalate 到人工。
  const goneFromList = (cd.collectErrors || []).find(e =>
    e.startsWith('read-ticket:') && (
      e.includes('已不在待处理列表') || e.includes('已处理或已关闭')
    )
  );
  if (goneFromList) {
    if (isLiveScanItem(sim, queueItem)) {
      s({ type: 'branch', text: `详情页未确认，保留待复查 → ${goneFromList}` });
      return fin(escalate(`详情页未确认，需复查：${goneFromList}`, {
        rulesApplied: [{ doc: 'terminal', section: 'gone', summary: '扫描工单详情页未确认→保留待复查' }],
        warnings: ['扫描刚发现的工单详情页暂时不可确认，未自动归档'],
      }));
    }
    s({ type: 'branch', text: `工单不可访问 → ${goneFromList}` });
    return fin({
      action: 'skip',
      reason: goneFromList,
      confidence: 'high',
      rulesApplied: [{ doc: 'terminal', section: 'gone', summary: '工单不可访问→自动归档' }],
      warnings: [],
    });
  }

  // ── 采集数据完整性校验 ────────────────────────────────────────
  // 必填字段缺失 → 立即 escalate，禁止走默认分支（无声失败的根本防护）
  const validationErr = validateCollectedData(cd, type);
  if (validationErr) {
    s({ type: 'branch', text: `采集数据不完整：${validationErr}` });
    return fin(escalate(validationErr));
  }

  s({ type: 'read', label: '工单类型', value: type || '未知' });

  if (offlineExchange) {
    const returnLogistics = cd.returnLogistics || {};
    const trackingMatches = Boolean(ticket.returnTracking)
      && returnLogistics.tracking === ticket.returnTracking;
    const status = trackingMatches && ['signed', 'not_signed'].includes(returnLogistics.status)
      ? returnLogistics.status : 'unknown';
    const statusText = !ticket.returnTracking ? '未提供退货单号'
      : status === 'signed' ? '退货已签收'
      : status === 'not_signed' ? '退货尚未签收' : '退货签收状态未确认';
    s({ type: 'read', label: '退货物流签收核验', value: `${ticket.returnTracking || '无单号'}：${statusText}` });
    s({ type: 'branch', text: '线下换货固定转人工，跳过 ERP 和商品核验' });
    return fin(escalate(`【线下换货｜需人工处理】${statusText}。请人工处理该工单。`, {
      reasonCode: 'OFFLINE_EXCHANGE_MANUAL',
      confidence: 'high',
      requiresHumanReview: true,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: false,
      manualReviewKind: 'offline_exchange',
      manualReviewReasons: ['线下换货'],
      recommendedActionLabel: '人工处理',
      returnLogisticsStatus: status,
      rulesApplied: [{ doc: 'flow-5.4', section: '线下换货', summary: '线下换货→保留详情及退货签收结果，转人工' }],
      warnings: status === 'signed' ? [] : ['退货签收尚未确认，请人工核实'],
    }));
  }

  if (hasReshipmentVerificationError) {
    const incomplete = incompleteOriginalSearches.map(search =>
      `${search.subOrderId}（${search.rows.originalLogisticsError ? '原单物流未核实' : '未找到原单'}）`
    );
    const reason = cd.erpReshipmentVerificationError
      ? `ERP 补发核验未通过：${cd.erpReshipmentVerificationError}。请人工核实。`
      : `ERP 排除补发单后，以下子订单的原单证据不完整：${incomplete.join('、')}。请人工核实。`;
    s({ type: 'branch', text: reason });
    return fin(escalate(reason, {
      requiresHumanReview: true,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: false,
    }));
  }

  // ── 关键采集失败 → 上报 ───────────────────────────────────────
  const needsErpAftersale = (type === '退货退款' || type === '换货') && Boolean(ticket.returnTracking);
  const criticalErrors = (cd.collectErrors || []).filter(e =>
    e.startsWith('read-ticket')
    || e.startsWith('erp-search:')
    || (needsErpAftersale && e.startsWith('erp-aftersale:'))
  );
  s({
    type: 'check',
    condition: needsErpAftersale
      ? '关键数据采集成功 (read-ticket + erp-search + erp-aftersale)'
      : '关键数据采集成功 (read-ticket + erp-search)',
    result: criticalErrors.length === 0,
  });
  if (criticalErrors.length) {
    s({ type: 'branch', text: `关键采集失败，上报 → ${criticalErrors[0]}` });
    return fin(escalate(`关键数据采集失败：${criticalErrors[0]}`));
  }

  // ── 操作约束不阻断事实采集：换货/商责有退货单号时先核验退回商品 ──
  const afterSaleReason = ticket.afterSaleReason || '';
  const isMerchantFault = MERCHANT_FAULT_REASONS.some(kw => afterSaleReason.includes(kw));
  const isReturnReviewType = type === '换货' || type === '退货退款';
  if (isReturnReviewType && (type === '换货' || isMerchantFault)) {
    return inferManualReturnReview({ cd, ticket, queueItem, s, fin, isMerchantFault });
  }

  // ── 其他商责售后原因仍固定人工 ─────────────────────────────────
  if (isMerchantFault) {
    s({ type: 'read', label: '售后原因', value: afterSaleReason });
    s({ type: 'branch', text: `上报 → 商责售后原因「${afterSaleReason}」，有罚款风险，需人工处理` });
    return fin(escalate(`商责售后原因「${afterSaleReason}」，需人工核实处理（商责有罚款风险）`, {
      rulesApplied: [{ doc: 'INDEX.md', section: '商责拦截', summary: '商责原因→上报人工' }],
    }));
  }

  // ── 路由到独立 flow 函数 ──────────────────────────────────────
  const ctx = { cd, ticket, queueItem, s, fin };

  if (type === '仅退款') return inferRefundOnly(ctx);
  if (type === '退货退款') {
    const result = inferRefundReturn(ctx);
    // 退货退款检测已有拦截记录 → 追加 warning 但不改变决策
    if (cd.intercepted && !result.warnings.some(w => w.includes('已有拦截记录'))) {
      result.warnings.push(`该工单关联运单 ${cd.intercepted.tracking} 已有拦截记录（来自 ${cd.intercepted.workOrderNum}），请核实是否重复`);
    }
    return result;
  }

  s({ type: 'branch', text: `上报 → 工单类型未识别: ${type || '未知'}` });
  return fin(escalate(`工单类型未识别: ${type || '未知'}`));
}

module.exports = { evaluateRefundOnlyTrackings, inferDecision, withLegacyRefundTrackingActions };
