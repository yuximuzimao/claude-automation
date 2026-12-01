'use strict';

const cdp = require('../cdp');
const { readTicket } = require('./read-ticket');

const ERP_URL = 'https://viperp.superboss.cc';
const ERP_DOMAIN = 'superboss.cc';
const { getLogistics, getReturnLogistics } = require('./logistics');
const { erpSearch } = require('../erp/search');
const { readAllErpLogistics } = require('../erp/read-logistics');
const { erpAftersale } = require('../erp/aftersale');
const { productMatch } = require('../product/match');
const { productArchive } = require('../product/archive');
const { getErpShop } = require('../erp/shop-map');
const { normalizeAfterSaleType, isOfflineExchange } = require('./after-sale-type');
const { isMerchantFaultReason } = require('../constants');

function loadDefaultDependencies() {
  return {
    readTicket,
    getLogistics,
    getReturnLogistics,
    erpSearch,
    readAllErpLogistics,
    erpAftersale,
    productMatch,
    productArchive,
    getErpShop,
  };
}

function emptyCollectedData() {
  return {
    ticket: null,
    erpSearch: null,
    erpSearches: [],
    erpLogistics: null,
    logistics: null,
    erpAftersale: null,
    productMatch: null,
    productArchive: null,
    productMatches: [],
    productArchives: [],
    giftErpSearch: null,
    giftErpSearches: [],
    giftProductMatch: null,
    giftProductArchive: null,
    collectErrors: [],
  };
}

function resultData(result, errorPrefix, collected) {
  if (!result || !result.success) {
    collected.collectErrors.push(`${errorPrefix}: ${(result && result.error) || '未知错误'}`);
    return null;
  }
  return result.data;
}

function createAbortError() {
  const error = new Error('操作已被用户停止');
  error.name = 'AbortError';
  return error;
}

function assertNotAborted(context) {
  if (context && context.abortSignal && context.abortSignal.aborted) {
    throw createAbortError();
  }
}

function isAbortError(error) {
  return Boolean(error && (error.name === 'AbortError' || String(error.message || '').includes('操作已被用户停止')));
}

function targetIdOf(target) {
  return target && (target.id || target.targetId || null);
}

function isErpTarget(target) {
  return Boolean(target && target.type === 'page' && target.url && target.url.includes(ERP_DOMAIN));
}

async function resolveUniqueErpTargetId(dependencies = { getTargets: cdp.getTargets, createTarget: cdp.createTarget, activateTarget: cdp.activateTarget }, requestedTargetId) {
  const targets = await dependencies.getTargets();
  const erpTargets = (targets || []).filter(isErpTarget);
  if (requestedTargetId) {
    const requested = erpTargets.find(target => targetIdOf(target) === requestedTargetId);
    if (!requested) throw new Error(`指定ERP标签页不存在: ${requestedTargetId}`);
    return targetIdOf(requested);
  }
  if (erpTargets.length > 0) return targetIdOf(erpTargets[0]);

  const createTarget = typeof dependencies.createTarget === 'function' ? dependencies.createTarget : cdp.createTarget;
  const activateTarget = typeof dependencies.activateTarget === 'function' ? dependencies.activateTarget : cdp.activateTarget;
  if (typeof createTarget !== 'function') throw new Error('未找到ERP标签页，且无法创建ERP标签页');
  const created = await createTarget(ERP_URL);
  const createdTargetId = targetIdOf(created);
  if (!createdTargetId) throw new Error('ERP标签页已创建但缺少 targetId');
  if (typeof activateTarget === 'function') await activateTarget(createdTargetId);
  return createdTargetId;
}

async function collectProductDetails(context, ticket, collected, dependencies) {
  const shopName = dependencies.getErpShop(context.accountNote || '');
  for (const subOrder of ticket.subOrders || []) {
    assertNotAborted(context);
    if (!subOrder.id || !subOrder.sku) {
      collected.collectErrors.push(`product-match(${subOrder.id || 'unknown'}): 无货号，跳过`);
      continue;
    }
    const matchResult = await dependencies.productMatch(
      context.erpTargetId,
      subOrder.sku,
      subOrder.attr1 || '',
      shopName
    );
    assertNotAborted(context);
    const match = resultData(matchResult, `product-match(${subOrder.id})`, collected);
    if (!match) continue;
    const matchEntry = { subOrderId: subOrder.id, ...match };
    collected.productMatches.push(matchEntry);
    if (match.matched === false || !match.specCode) {
      collected.collectErrors.push(`product-archive(${subOrder.id}): 商品规格未精确匹配，跳过`);
      continue;
    }
    const archiveResult = await dependencies.productArchive(context.erpTargetId, match.specCode);
    assertNotAborted(context);
    const archive = resultData(archiveResult, `product-archive(${subOrder.id})`, collected);
    if (archive) collected.productArchives.push({ subOrderId: subOrder.id, ...archive });
  }
  collected.productMatch = collected.productMatches[0] || null;
  collected.productArchive = collected.productArchives[0] || null;

  const gift = (ticket.gifts || [])[0];
  if (!gift || !gift.sku) return;
  assertNotAborted(context);
  const giftMatchResult = await dependencies.productMatch(
    context.erpTargetId,
    gift.sku,
    gift.attr1 || '',
    shopName
  );
  assertNotAborted(context);
  const giftMatch = resultData(giftMatchResult, 'product-match(gift)', collected);
  if (!giftMatch) return;
  collected.giftProductMatch = giftMatch;
  if (giftMatch.matched === false || !giftMatch.specCode) {
    collected.collectErrors.push('product-archive(gift): 商品规格未精确匹配，跳过');
    return;
  }
  const giftArchiveResult = await dependencies.productArchive(context.erpTargetId, giftMatch.specCode);
  assertNotAborted(context);
  collected.giftProductArchive = resultData(giftArchiveResult, 'product-archive(gift)', collected);
}

async function collectErpOrder(context, subOrderId, errorLabel, collected, dependencies, erpEvidence, includeShipmentItems = false) {
  assertNotAborted(context);
  const searchResult = await dependencies.erpSearch(context.erpTargetId, subOrderId, {
    abortSignal: context.abortSignal,
    onExcludedReshipmentTrackings: trackings => {
      for (const tracking of trackings) erpEvidence.excludedTrackings.add(tracking);
    },
  });
  assertNotAborted(context);
  const search = resultData(searchResult, errorLabel, collected);
  if (!search) {
    if (searchResult?.reshipmentVerificationError) {
      collected.erpReshipmentVerificationError = searchResult.reshipmentVerificationError;
    }
    return null;
  }
  const originalRows = search.rows?.excludedReshipmentCount ? search.rows.rows || [] : null;
  if (originalRows && !originalRows.length) {
    collected.collectErrors.push(`${errorLabel}：排除已标记的补发单后未找到原单`);
    return search;
  }

  assertNotAborted(context);
  const logisticsResult = await dependencies.readAllErpLogistics(
    context.erpTargetId, search.rows?.rows || [], {
      requireAllRows: Boolean(originalRows), abortSignal: context.abortSignal, includeShipmentItems,
    }
  );
  assertNotAborted(context);
  if (originalRows && (!logisticsResult?.success || logisticsResult.data?.results?.length !== originalRows.length)) {
    const message = logisticsResult?.error || '原单物流详情未读全';
    collected.collectErrors.push(`${errorLabel}：排除补发单后原单物流核验失败（${message}）`);
    return { ...search, rows: { ...search.rows, originalLogisticsError: message } };
  }
  const logistics = resultData(logisticsResult, `erp-logistics(${subOrderId})`, collected);
  if (Array.isArray(logistics?.results)) {
    for (const row of logistics.results) {
      if (row.trackingMismatch) collected.collectErrors.push(`erp-logistics(${subOrderId}): ${row.error}`);
      erpEvidence.logisticsResults.push(row);
    }
  }
  return search;
}

async function collectTicketTargetAware(context, customDependencies) {
  if (!context || !context.detailTargetId) throw new Error('target-aware 采集缺少 detailTargetId');
  if (!context.workOrderNum) throw new Error('target-aware 采集缺少 workOrderNum');

  const dependencies = customDependencies || loadDefaultDependencies();
  const collected = emptyCollectedData();
  assertNotAborted(context);
  const ticketResult = await dependencies.readTicket(context.detailTargetId, context.workOrderNum);
  assertNotAborted(context);
  if (!ticketResult || !ticketResult.success) {
    throw new Error(`read-ticket: ${(ticketResult && ticketResult.error) || '未知错误'}`);
  }
  const ticket = resultData(ticketResult, 'read-ticket', collected);
  if (!ticket) return collected;
  collected.ticket = ticket;

  // 详情可能比列表更具体；线下换货只保留平台事实，不进入任何 ERP 采集。
  if (isOfflineExchange(context.type, ticket.afterSaleType, ticket.subBizType)) {
    ticket.type = '线下换货';
    if (ticket.returnTracking) {
      const result = await dependencies.getReturnLogistics(
        context.detailTargetId, context.workOrderNum, ticket.returnTracking
      );
      assertNotAborted(context);
      if (!result || !result.success) {
        throw new Error(`return-logistics: ${(result && result.error) || '未知错误'}`);
      }
      collected.returnLogistics = result.data;
    }
    return collected;
  }
  if (!context.erpTargetId) throw new Error('target-aware 采集缺少 erpTargetId');

  const type = normalizeAfterSaleType(context.type) || normalizeAfterSaleType(ticket.subBizType) || '';
  const includeShipmentItems = type === '退货退款' && Boolean(ticket.returnTracking)
    && !ticket.returnTrackingMultiUse && !isMerchantFaultReason(ticket.afterSaleReason);
  const erpEvidence = { logisticsResults: [], excludedTrackings: new Set() };
  for (const subOrder of ticket.subOrders || []) {
    assertNotAborted(context);
    if (!subOrder.id) continue;
    const search = await collectErpOrder(
      context,
      subOrder.id,
      `erp-search: 子订单 ${subOrder.id}`,
      collected,
      dependencies,
      erpEvidence,
      includeShipmentItems
    );
    if (search) collected.erpSearches.push({ subOrderId: subOrder.id, ...search });
  }
  collected.erpSearch = collected.erpSearches[0] || null;

  assertNotAborted(context);
  const logisticsResult = await dependencies.getLogistics(context.detailTargetId, context.workOrderNum);
  assertNotAborted(context);
  if (!logisticsResult || !logisticsResult.success) {
    throw new Error(`logistics: ${(logisticsResult && logisticsResult.error) || '未知错误'}`);
  }
  collected.logistics = resultData(logisticsResult, 'logistics', collected);

  // 换货有退货单号时同样需要证明客户实际退回了什么商品。
  // 是否换货/商责只限制最终执行，不应阻断商品事实采集。
  const skipProductDetail = type === '仅退款';
  if (skipProductDetail) {
    collected.collectErrors.push(`product-detail: 跳过（工单类型=${type}，无需核对商品明细）`);
  } else {
    try {
      await collectProductDetails(context, ticket, collected, dependencies);
    } catch (error) {
      if (isAbortError(error)) throw error;
      collected.collectErrors.push(`product-match: ${error.message}`);
    }
  }

  if (ticket.returnTracking) {
    assertNotAborted(context);
    const aftersaleResult = await dependencies.erpAftersale(context.erpTargetId, ticket.returnTracking);
    assertNotAborted(context);
    collected.erpAftersale = resultData(aftersaleResult, 'erp-aftersale', collected);
  } else {
    collected.collectErrors.push('erp-aftersale: 无退货快递单号，跳过');
  }

  const giftsToCollect = type === '仅退款' ? (ticket.gifts || []) : (ticket.gifts || []).slice(0, 1);
  for (const gift of giftsToCollect) {
    assertNotAborted(context);
    if (!gift.id) continue;
    const search = await collectErpOrder(
      context,
      gift.id,
      `erp-search: 赠品 ${gift.id}`,
      collected,
      dependencies,
      erpEvidence
    );
    if (search) collected.giftErpSearches.push({ subOrderId: gift.id, ...search });
  }
  collected.giftErpSearch = collected.giftErpSearches[0] || null;

  assertNotAborted(context);
  const { logisticsResults, excludedTrackings } = erpEvidence;
  if (excludedTrackings.size) {
    const originalRows = [...collected.erpSearches, ...collected.giftErpSearches]
      .flatMap(search => search.rows?.rows || []);
    const hasConflictingTracking = [...originalRows, ...logisticsResults].some(row =>
      [row.tracking, ...(row.trackings || [])].some(tracking => excludedTrackings.has(tracking))
    );
    if (hasConflictingTracking) {
      collected.erpReshipmentVerificationError = '同一工单的原单和补发单共用运单号，无法确认物流归属';
      collected.collectErrors.push(`erp-search: ${collected.erpReshipmentVerificationError}`);
    }
  }
  if (logisticsResults.length) collected.erpLogistics = { results: logisticsResults };
  return collected;
}

module.exports = {
  collectTicketTargetAware,
  resolveUniqueErpTargetId,
  emptyCollectedData,
  loadDefaultDependencies,
};
