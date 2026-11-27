#!/usr/bin/env node
'use strict';

const { matchShopName } = require('../../lib/jl/login-state');
const { assertNotAborted, createCircuitReader, isRiskControlError, jinglingCircuit, waitAbortable } = require('../../lib/wait');
const { getSkipCompletionStatus } = require('../../lib/server/pipeline-status');
const { UNFINISHED_INTENT_BLOCK_REASON } = require('../../lib/server/auto-execution-journal');
const { getHoursUntilNextScan } = require('../../lib/constants');
const { resolveSharedReturnGroup } = require('../../lib/return-tracking-group');
const { isOfflineExchange } = require('../../lib/jl/after-sale-type');
const {
  getTicketPlatformStage,
  matchesConfirmedNoAction,
  applyPlatformStageObservation,
} = require('../../lib/after-sales-platform-stage');

const MAX_PAGES = 20;
const JL_HOST_SUFFIX = 'jlsupp.com';
const AFTER_SALE_LIST_PATH = '/micro-customer/business/after-sale-list';

function isAbortError(error) {
  return Boolean(error && (error.name === 'AbortError' || String(error.message || '').includes('操作已被用户停止')));
}

function cloneSnapshot(items) {
  return JSON.parse(JSON.stringify(items || []));
}

function assertAccountNum(value) {
  const accountNum = String(value == null ? '' : value).trim();
  if (!/^\d+$/.test(accountNum)) throw new Error('缺少合法 accountNum');
  return accountNum;
}

function assertWorkOrderNum(value) {
  const workOrderNum = String(value == null ? '' : value).trim();
  if (!/^100001\d{12,}$/.test(workOrderNum)) throw new Error(`非法工单号: ${workOrderNum}`);
  return workOrderNum;
}

function targetIdOf(target) {
  return target && (target.id || target.targetId) || null;
}

function parseUrl(value) {
  try { return new URL(String(value || '')); } catch { return null; }
}

function isJlTarget(target) {
  const url = parseUrl(target && target.url);
  return Boolean(url && url.hostname.replace(/^\./, '').endsWith(JL_HOST_SUFFIX));
}

function isAfterSaleListTarget(target) {
  const url = parseUrl(target && target.url);
  return Boolean(url && url.hostname.replace(/^\./, '').endsWith(JL_HOST_SUFFIX) && url.pathname === AFTER_SALE_LIST_PATH);
}

function findTargetById(targets, targetId) {
  return (targets || []).find(target => targetIdOf(target) === targetId) || null;
}

async function assertCurrentAccountShop(targetId, context, dependencies) {
  const accountNote = context && context.account && context.account.matchedNote;
  const abortSignal = context && context.abortSignal;
  assertNotAborted(abortSignal);
  if (!accountNote) return;
  if (typeof dependencies.readShopName !== 'function') {
    throw new Error('缺少 readShopName 店铺校验依赖，拒绝操作当前账号鲸灵 tab');
  }
  const state = await dependencies.readShopName(targetId, 0, { abortSignal });
  assertNotAborted(abortSignal);
  if (context.requireCleanTabs && [state?.url, state?.title, state?.error].some(isRiskControlError)) {
    const error = new Error('跳过工单前发现页面风控信号');
    error.browserRiskSignal = true;
    throw error;
  }
  if (state && state.success === true && state.state === 'logged-out') {
    const error = new Error('账号登录已失效');
    error.accountSessionExpired = true;
    throw error;
  }
  if (!state || state.success !== true || state.state !== 'logged-in') {
    throw new Error(`标签页店铺态不可信: ${targetId} ${(state && state.error) || state && state.state || 'unknown'}`);
  }
  if (!matchShopName(state.shopName, accountNote)) {
    throw new Error(`拒绝操作非当前账号鲸灵 tab: 页面店铺="${state.shopName || ''}"，目标店铺="${accountNote}"`);
  }
}

async function assertFinalAccountShop(targetId, context, dependencies) {
  const accountNote = context && context.account && context.account.matchedNote;
  const abortSignal = context && context.abortSignal;
  assertNotAborted(abortSignal);
  if (!accountNote) throw new Error('账号结束校验缺少目标店铺名');
  if (typeof dependencies.readShopName !== 'function') {
    throw new Error('账号结束校验缺少 readShopName 依赖');
  }
  const state = await dependencies.readShopName(targetId, 0, { abortSignal });
  assertNotAborted(abortSignal);
  if (state && state.success === true && state.state === 'logged-out') {
    const error = new Error('账号结束时登录已失效');
    error.accountSessionExpired = true;
    throw error;
  }
  if (!state || state.success !== true || state.state !== 'logged-in') {
    throw new Error(`账号结束店铺态不可信: ${targetId} ${(state && state.error) || state && state.state || 'unknown'}`);
  }
  if (!matchShopName(state.shopName, accountNote)) {
    throw new Error(`账号结束店铺不匹配: 页面店铺="${state.shopName || ''}"，目标店铺="${accountNote}"`);
  }
  return state;
}

async function assertCurrentAccountListTarget(listTargetId, context, dependencies) {
  try {
    const abortSignal = context && context.abortSignal;
    assertNotAborted(abortSignal);
    if (!listTargetId) throw new Error('缺少售后列表主 tab targetId');
    const targets = await dependencies.getTargets();
    assertNotAborted(abortSignal);
    const target = findTargetById(targets, listTargetId);
    if (!target) throw new Error(`售后列表主 tab 不存在: ${listTargetId}`);
    if (!isJlTarget(target)) throw new Error(`售后列表主 tab 不是鲸灵域: ${target.url || listTargetId}`);
    if (!isAfterSaleListTarget(target)) throw new Error(`售后列表主 tab 不在售后列表页: ${target.url || listTargetId}`);
    if (context.requireCleanTabs) {
      if (!context.account?.matchedNote) throw new Error('跳过工单前无法确认当前店铺');
      if (!(context.beforeTargetIds instanceof Set)) throw new Error('跳过工单前缺少标签页基线');
      const unexpected = targets.find(page => page?.type === 'page' && targetIdOf(page) !== listTargetId && (
        isJlTarget(page) || !context.beforeTargetIds.has(targetIdOf(page))
      ));
      if (unexpected) throw new Error(`跳过工单前仍有未收尾的标签页: ${targetIdOf(unexpected)}`);
    }
    await assertCurrentAccountShop(listTargetId, context, dependencies);
    return target;
  } catch (error) {
    if (isAbortError(error)) throw error;
    if (error && error.accountSessionExpired !== true) {
      error.accountMainStateUntrusted = true;
      error.jlTargetId = listTargetId || null;
    }
    throw error;
  }
}

async function assertClosableCurrentAccountDetailTarget(detailTargetId, context, dependencies) {
  const abortSignal = context && context.abortSignal;
  assertNotAborted(abortSignal);
  if (!detailTargetId) throw new Error('缺少待关闭详情 tab targetId');
  if (context && context.listTargetId && detailTargetId === context.listTargetId) {
    throw new Error('拒绝关闭售后列表主 tab');
  }
  const targets = await dependencies.getTargets();
  assertNotAborted(abortSignal);
  const target = findTargetById(targets, detailTargetId);
  if (!target) throw new Error(`待关闭详情 tab 不存在: ${detailTargetId}`);
  if (!isJlTarget(target)) throw new Error(`拒绝关闭非鲸灵标签页: ${target.url || detailTargetId}`);
  if (isAfterSaleListTarget(target)) throw new Error(`拒绝关闭售后列表页 tab: ${target.url || detailTargetId}`);
  await assertCurrentAccountShop(detailTargetId, context, dependencies);
  return target;
}

function stepError(stepName, result, fallback = '未知错误') {
  return new Error(`${stepName}: ${(result && result.error) || fallback}`);
}

function activeNumericPages(pagination) {
  return (pagination && Array.isArray(pagination.pages) ? pagination.pages : [])
    .filter(item => item && /^\d+$/.test(String(item.text)))
    .map(item => ({
      ...item,
      number: Number(item.text),
    }));
}

function assertTrustedPagination(pageData) {
  const pagination = pageData && pageData.pagination;
  const pages = activeNumericPages(pagination);
  const active = pages.filter(item => item.active);
  if (pageData && pageData.loading === true) throw new Error('分页状态不可信: 工单列表仍在加载');
  if (!pagination || !Number.isSafeInteger(pagination.totalCount) || pagination.totalCount < 0) {
    throw new Error('分页状态不可信: 缺少有效工单总数');
  }
  if (!Number.isSafeInteger(pagination.currentPage) || pagination.currentPage < 1) {
    throw new Error('分页状态不可信: 缺少当前页码');
  }
  if (active.length !== 1 || active[0].number !== pagination.currentPage) {
    throw new Error('分页状态不可信: 激活页码与当前页不一致');
  }
  const expectedPages = Math.max(1, Math.ceil(pagination.totalCount / 10));
  if (pagination.currentPage > expectedPages) throw new Error('分页状态不可信: 当前页超过总数推导页数');
  return { pagination, pages };
}

function containsWorkOrder(pageData, workOrderNum) {
  return Boolean(findWorkOrderTicket(pageData, workOrderNum));
}

function findWorkOrderTicket(pageData, workOrderNum) {
  return (pageData && Array.isArray(pageData.tickets) ? pageData.tickets : [])
    .find(ticket => ticket && String(ticket.workOrderNum) === workOrderNum) || null;
}

function isConfirmedSinglePage(pagination, pages) {
  return pagination.totalCount <= 10 &&
    pagination.currentPage === 1 &&
    pages.length === 1 &&
    pages[0].number === 1 &&
    pages[0].active &&
    pagination.hasNext === false &&
    pagination.nextButton &&
    pagination.nextButton.disabled === true;
}

function ticketFingerprint(pageData) {
  return (pageData && Array.isArray(pageData.tickets) ? pageData.tickets : [])
    .map(ticket => ticket && ticket.workOrderNum).join('|');
}

function createWaitForPage(waitForFn, abortSignal = null) {
  return (targetId, expectedPage, readPage, beforeState) => {
    let previousFingerprint = null;
    let stableReads = 0;
    const beforeFingerprint = beforeState ? ticketFingerprint(beforeState) : null;
    return waitForFn(async () => {
      assertNotAborted(abortSignal);
      const state = await readPage();
      assertNotAborted(abortSignal);
      if (!state || state.loading || !state.pagination || state.pagination.currentPage !== expectedPage) return null;
      if (!Number.isSafeInteger(state.pagination.totalCount) || state.pagination.totalCount < 0) return null;
      const minimumOffset = (expectedPage - 1) * 10;
      if (state.pagination.totalCount > minimumOffset && state.tickets.length === 0) return null;
      const fingerprint = ticketFingerprint(state);
      if (beforeState && beforeState.pagination && beforeState.pagination.currentPage !== expectedPage && fingerprint === beforeFingerprint) {
        stableReads = 0;
        previousFingerprint = fingerprint;
        return null;
      }
      stableReads = fingerprint === previousFingerprint ? stableReads + 1 : 1;
      previousFingerprint = fingerprint;
      return stableReads >= 2 ? state : null;
    }, { timeoutMs: 15000, intervalMs: 500, label: `等待售后列表第${expectedPage}页刷新` });
  };
}

function createRefreshList({ reload, assertReady, readSortCheck, readCurrentPage, waitForFn, sleepFn, abortSignal = null }) {
  return async targetId => {
    assertNotAborted(abortSignal);
    await reload(targetId);
    assertNotAborted(abortSignal);
    await assertReady(targetId, { abortSignal, sleep: sleepFn });
    await waitAbortable(2000, abortSignal, sleepFn);
    assertNotAborted(abortSignal);
    await readSortCheck(targetId);
    assertNotAborted(abortSignal);

    let previousSignature = null;
    let stableReads = 0;
    return waitForFn(async () => {
      assertNotAborted(abortSignal);
      const state = await readCurrentPage(targetId);
      assertNotAborted(abortSignal);
      let trusted;
      try {
        trusted = assertTrustedPagination(state);
      } catch (_) {
        return null;
      }
      if (trusted.pagination.currentPage !== 1) return null;
      const signature = [
        trusted.pagination.totalCount,
        trusted.pagination.hasNext,
        ticketFingerprint(state),
      ].join(':');
      stableReads = signature === previousSignature ? stableReads + 1 : 1;
      previousSignature = signature;
      return stableReads >= 2 ? state : null;
    }, { timeoutMs: 15000, intervalMs: 500, label: '分页异常后刷新售后列表' });
  };
}

function createAutoExecutionGate({ readCircuit, executionJournal, readSimulations, hasArchivedRefundApproval }) {
  if (typeof readCircuit !== 'function') throw new Error('自动执行安全门缺少 readCircuit');
  if (!executionJournal || typeof executionJournal.getUnfinishedIntent !== 'function') {
    throw new Error('自动执行安全门缺少 executionJournal');
  }
  if (typeof readSimulations !== 'function') throw new Error('自动执行安全门缺少 readSimulations');

  return async ({ ticket, collectedData }) => {
    const workOrderNum = ticket && ticket.workOrderNum;
    if (!workOrderNum) throw new Error('自动执行安全门缺少工单号');
    const circuit = readCircuit();
    if (circuit && circuit.tripped) return { allowed: false, reason: '风控熔断中' };
    if (typeof executionJournal.getBlockingRecord === 'function') {
      const blocked = executionJournal.getBlockingRecord(workOrderNum);
      if (blocked) return { allowed: false, reason: blocked.blockReason || UNFINISHED_INTENT_BLOCK_REASON };
    } else {
      const unfinishedIntent = executionJournal.getUnfinishedIntent(workOrderNum);
      if (unfinishedIntent) return { allowed: false, reason: UNFINISHED_INTENT_BLOCK_REASON };
    }
    const duplicate = readSimulations().some(simulation =>
      simulation.workOrderNum === workOrderNum &&
      simulation.mode === 'live' &&
      simulation.executedAt &&
      simulation.decision &&
      simulation.decision.action !== 'skip'
    );
    const refusedRefund = ticket.type === '仅退款' && collectedData?.ticket?.afterSaleReason === '拒收';
    return duplicate || (refusedRefund && hasArchivedRefundApproval(workOrderNum))
      ? { allowed: false, reason: '已有真实执行记录，禁止重复执行' }
      : { allowed: true };
  };
}

async function clickPageOneLikeHuman(targetId, dependencies) {
  const abortSignal = dependencies && dependencies.abortSignal;
  assertNotAborted(abortSignal);
  const before = await dependencies.readCurrentPage(targetId);
  assertNotAborted(abortSignal);
  const { pagination } = assertTrustedPagination(before);
  if (pagination.currentPage === 1) return pagination;

  // 分页条在页面底部（top ≈ 2400px），CDP 物理点击只接受 viewport 坐标。
  // 先向下大幅滚动使分页条进入 viewport，重读坐标，物理点击——与 step 12 / clickNextPage 同原则。
  assertNotAborted(abortSignal);
  await dependencies.dispatchMouseEvent({
    type: 'mouseWheel', x: 640, y: 400, deltaX: 0, deltaY: 5000, button: 'none',
  });
  assertNotAborted(abortSignal);
  await waitAbortable(400, abortSignal, dependencies.sleep);

  const afterScroll = await dependencies.readCurrentPage(targetId);
  assertNotAborted(abortSignal);
  const { pages } = assertTrustedPagination(afterScroll);
  const pageOneLi = pages.find(p => p.number === 1 && !p.active);
  if (!pageOneLi || !pageOneLi.rect || !Number.isFinite(pageOneLi.rect.centerX)) {
    throw new Error('滚动后未找到第 1 页 li 按钮坐标');
  }

  const { centerX: x, centerY: y } = pageOneLi.rect;
  assertNotAborted(abortSignal);
  await dependencies.dispatchMouseEvent({ type: 'mouseMoved', x, y, button: 'none' });
  assertNotAborted(abortSignal);
  await waitAbortable(150, abortSignal, dependencies.sleep);

  // mousePressed 已发出后只完成配对的 mouseReleased，再响应停止。
  assertNotAborted(abortSignal);
  await dependencies.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await dependencies.sleep(130);
  await dependencies.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  assertNotAborted(abortSignal);

  await waitAbortable(1500, abortSignal, dependencies.sleep);

  const after = typeof dependencies.waitForPage === 'function'
    ? await dependencies.waitForPage(targetId, 1, () => dependencies.readCurrentPage(targetId), before)
    : await dependencies.readCurrentPage(targetId);
  assertNotAborted(abortSignal);
  const trusted = assertTrustedPagination(after);
  if (trusted.pagination.currentPage !== 1) {
    throw new Error(`切回第一页失败: 当前仍为第${trusted.pagination.currentPage}页`);
  }
  return after;
}

async function locateWorkOrderOnFreshList(targetId, workOrderNum, dependencies, options = {}) {
  const order = assertWorkOrderNum(workOrderNum);
  const maxPages = options.maxPages || MAX_PAGES;
  const abortSignal = options.abortSignal || null;
  assertNotAborted(abortSignal);
  let current = await dependencies.readCurrentPage(targetId);
  assertNotAborted(abortSignal);
  let trusted = assertTrustedPagination(current);

  if (containsWorkOrder(current, order)) {
    return {
      found: true,
      workOrderNum: order,
      ticket: findWorkOrderTicket(current, order),
      page: trusted.pagination.currentPage,
      pagesChecked: [trusted.pagination.currentPage],
    };
  }
  if (isConfirmedSinglePage(trusted.pagination, trusted.pages)) {
    return {
      found: false,
      gone: true,
      reason: '单页待处理列表未找到目标工单',
      pagesChecked: [1],
    };
  }

  if (trusted.pagination.currentPage !== 1) {
    assertNotAborted(abortSignal);
    const pageOne = await dependencies.clickPageOne(targetId);
    assertNotAborted(abortSignal);
    if (pageOne && pageOne.pagination && pageOne.pagination.currentPage === 1 && Array.isArray(pageOne.tickets)) {
      current = pageOne;
    } else {
      current = await dependencies.readCurrentPage(targetId);
      assertNotAborted(abortSignal);
    }
    trusted = assertTrustedPagination(current);
    if (trusted.pagination.currentPage !== 1) throw new Error('回到第一页后页码验证失败');
  }

  const pagesChecked = [];
  let refreshedAfterPaginationDrift = false;
  for (let checked = 0; checked < maxPages; checked++) {
    assertNotAborted(abortSignal);
    trusted = assertTrustedPagination(current);
    const pageNumber = trusted.pagination.currentPage;
    if (!pagesChecked.includes(pageNumber)) pagesChecked.push(pageNumber);
    if (containsWorkOrder(current, order)) {
      return {
        found: true,
        workOrderNum: order,
        ticket: findWorkOrderTicket(current, order),
        page: pageNumber,
        pagesChecked,
      };
    }

    if (!trusted.pagination.hasNext) {
      if (!trusted.pagination.nextButton || trusted.pagination.nextButton.disabled !== true) {
        throw new Error('分页状态不可信: 未确认下一页按钮已禁用');
      }
      const expectedPages = Math.max(1, Math.ceil(trusted.pagination.totalCount / 10));
      if (pageNumber !== expectedPages) {
        throw new Error(`分页状态不可信: 当前第${pageNumber}页，但总数推导末页为第${expectedPages}页`);
      }
      return {
        found: false,
        gone: true,
        reason: '完整遍历待处理列表后未找到目标工单',
        pagesChecked,
      };
    }

    if (checked === maxPages - 1) throw new Error(`达到最大页数 ${maxPages}，不能判定工单消失`);
    assertNotAborted(abortSignal);
    const next = await dependencies.clickNextPage(targetId);
    assertNotAborted(abortSignal);
    if (!next || next.clicked !== true) {
      if (!refreshedAfterPaginationDrift && typeof dependencies.refreshList === 'function') {
        current = await dependencies.refreshList(targetId, {
          reason: (next && next.reason) || '下一页点击未确认',
        });
        assertNotAborted(abortSignal);
        const refreshed = assertTrustedPagination(current);
        if (refreshed.pagination.currentPage !== 1) {
          throw new Error(`分页兜底刷新后未回到第1页: 当前第${refreshed.pagination.currentPage}页`);
        }
        refreshedAfterPaginationDrift = true;
        pagesChecked.length = 0;
        checked = -1;
        continue;
      }
      throw new Error(`翻页失败: ${(next && next.reason) || '下一页点击未确认'}`);
    }
    const expectedPage = pageNumber + 1;
    try {
      current = typeof dependencies.waitForPage === 'function'
        ? await dependencies.waitForPage(targetId, expectedPage, () => dependencies.readCurrentPage(targetId), current)
        : await dependencies.readCurrentPage(targetId);
      assertNotAborted(abortSignal);
    } catch (error) {
      if (isAbortError(error)) throw error;
      const expectedTimeout = error && error.message === `waitFor 超时: 等待售后列表第${expectedPage}页刷新`;
      if (!expectedTimeout || refreshedAfterPaginationDrift || typeof dependencies.refreshList !== 'function') throw error;
      current = await dependencies.refreshList(targetId, { reason: error.message });
      assertNotAborted(abortSignal);
      const refreshed = assertTrustedPagination(current);
      if (refreshed.pagination.currentPage !== 1) {
        throw new Error(`分页兜底刷新后未回到第1页: 当前第${refreshed.pagination.currentPage}页`);
      }
      refreshedAfterPaginationDrift = true;
      pagesChecked.length = 0;
      checked = -1;
      continue;
    }
    const after = assertTrustedPagination(current);
    if (after.pagination.currentPage !== expectedPage) {
      throw new Error(`翻页后页码未变化: 期望${expectedPage}，实际${after.pagination.currentPage}`);
    }
  }

  throw new Error(`达到最大页数 ${maxPages}，不能判定工单消失`);
}

async function closeAndVerifyDetailTarget(detailTargetId, dependencies, context = {}) {
  const abortSignal = context && context.abortSignal;
  assertNotAborted(abortSignal);
  await assertClosableCurrentAccountDetailTarget(detailTargetId, context, dependencies);
  assertNotAborted(abortSignal);
  await dependencies.closeTarget(detailTargetId);
  assertNotAborted(abortSignal);
  // Chrome closeTarget HTTP 返回成功后标签页可能尚未从 /json 列表移除，短等待 + 重试一次。
  // 用户停止时不再为了“收尾整洁”继续关闭/验证详情页。
  await waitAbortable(300, abortSignal, dependencies.sleep);
  let targets = await dependencies.getTargets();
  assertNotAborted(abortSignal);
  if ((targets || []).some(target => targetIdOf(target) === detailTargetId)) {
    assertNotAborted(abortSignal);
    await dependencies.closeTarget(detailTargetId);
    assertNotAborted(abortSignal);
    await waitAbortable(500, abortSignal, dependencies.sleep);
    targets = await dependencies.getTargets();
    assertNotAborted(abortSignal);
    if ((targets || []).some(target => targetIdOf(target) === detailTargetId)) {
      throw new Error(`详情标签页关闭验证失败: ${detailTargetId}`);
    }
  }
}

async function cleanupCurrentAccountJlTargets(context, dependencies) {
  const listTargetId = context && context.listTargetId;
  const abortSignal = context && context.abortSignal;
  assertNotAborted(abortSignal);
  await assertCurrentAccountListTarget(listTargetId, context, dependencies);
  assertNotAborted(abortSignal);

  const before = await dependencies.getTargets();
  assertNotAborted(abortSignal);
  const closeIds = [];
  for (const target of before || []) {
    assertNotAborted(abortSignal);
    const targetId = targetIdOf(target);
    if (!targetId || targetId === listTargetId || !isJlTarget(target)) continue;
    if (context && context.account && context.account.matchedNote && typeof dependencies.readShopName === 'function') {
      const state = await dependencies.readShopName(targetId, 0, { abortSignal });
      assertNotAborted(abortSignal);
      if (!state || state.success !== true || state.state !== 'logged-in') {
        throw new Error(`账号收尾清理遇到不可信鲸灵 tab: ${target.url || targetId}`);
      }
      if (!matchShopName(state.shopName, context.account.matchedNote)) continue;
    }
    await assertClosableCurrentAccountDetailTarget(targetId, context, dependencies);
    assertNotAborted(abortSignal);
    closeIds.push(targetId);
  }

  for (const targetId of closeIds) {
    assertNotAborted(abortSignal);
    await dependencies.closeTarget(targetId);
    assertNotAborted(abortSignal);
  }

  await assertCurrentAccountListTarget(listTargetId, context, dependencies);
  assertNotAborted(abortSignal);
  const after = await dependencies.getTargets();
  assertNotAborted(abortSignal);
  const remainingCurrentAccountJlTargets = [];
  for (const target of after || []) {
    assertNotAborted(abortSignal);
    const targetId = targetIdOf(target);
    if (!targetId || targetId === listTargetId || !isJlTarget(target)) continue;
    if (context && context.account && context.account.matchedNote && typeof dependencies.readShopName === 'function') {
      const state = await dependencies.readShopName(targetId, 0, { abortSignal });
      assertNotAborted(abortSignal);
      if (state && state.success === true && state.state === 'logged-in' && matchShopName(state.shopName, context.account.matchedNote)) {
        remainingCurrentAccountJlTargets.push(targetId);
      }
      continue;
    }
    remainingCurrentAccountJlTargets.push(targetId);
  }
  if (remainingCurrentAccountJlTargets.length) {
    throw new Error(`账号收尾后仍残留当前账号鲸灵 tab: ${remainingCurrentAccountJlTargets.join(', ')}`);
  }
  return { closedTargetIds: closeIds };
}

async function processOpenedDetail(context, dependencies) {
  assertNotAborted(context && context.abortSignal);
  const collectedData = await dependencies.collectDetail(context);
  assertNotAborted(context && context.abortSignal);
  const sharedReturnContext = context && context.sharedReturnContext;
  const currentWorkOrderNum = context && context.ticket && context.ticket.workOrderNum;
  if (sharedReturnContext && sharedReturnContext.collectedDataByWorkOrder instanceof Map && currentWorkOrderNum) {
    sharedReturnContext.collectedDataByWorkOrder.set(String(currentWorkOrderNum), collectedData);
  }
  const platformStage = getTicketPlatformStage(context && context.ticket);
  collectedData.platformStage = platformStage;
  const offlineExchange = isOfflineExchange(
    context.ticket && context.ticket.type,
    context.queueItem && context.queueItem.type,
    collectedData.ticket && collectedData.ticket.type,
    collectedData.ticket && collectedData.ticket.afterSaleType,
    collectedData.ticket && collectedData.ticket.subBizType
  );
  if (!offlineExchange && collectedData.ticket && collectedData.ticket.returnTrackingMultiUse &&
      typeof dependencies.resolveSharedReturnGroup === 'function') {
    collectedData.sharedReturnGroup = await dependencies.resolveSharedReturnGroup(
      collectedData,
      currentWorkOrderNum,
      sharedReturnContext
    );
    assertNotAborted(context && context.abortSignal);
    const batchWorkOrderNums = sharedReturnContext && sharedReturnContext.batchWorkOrderNums;
    const missingWorkOrderNums = collectedData.sharedReturnGroup &&
      Array.isArray(collectedData.sharedReturnGroup.missingWorkOrderNums)
      ? collectedData.sharedReturnGroup.missingWorkOrderNums.map(String)
      : [];
    const canDeferForBatch = (!context || context.allowSharedReturnDefer !== false) &&
      missingWorkOrderNums.length > 0 &&
      batchWorkOrderNums instanceof Set &&
      missingWorkOrderNums.every(num => batchWorkOrderNums.has(num));
    if (canDeferForBatch) {
      return {
        status: 'deferred_shared_return',
        collectedData,
        pendingSharedReturnWorkOrderNums: missingWorkOrderNums,
      };
    }
  }
  const queueItem = { ...context.queueItem, hoursUntilNextScan: getHoursUntilNextScan() };
  let baselineDecision = await dependencies.inferDecision(collectedData, queueItem);
  assertNotAborted(context && context.abortSignal);
  if (!offlineExchange && typeof dependencies.supplementExternalLogistics === 'function') {
    const supplement = await dependencies.supplementExternalLogistics(collectedData, baselineDecision, context);
    assertNotAborted(context && context.abortSignal);
    if (supplement && supplement.attempted) {
      baselineDecision = await dependencies.inferDecision(collectedData, queueItem);
      assertNotAborted(context && context.abortSignal);
    }
  }
  const stageResult = applyPlatformStageObservation({
    type: offlineExchange ? '线下换货' : context && context.ticket && context.ticket.type,
    platformStage,
    baselineDecision,
  });
  const decision = stageResult.decision;
  if (stageResult.assessment) collectedData.platformStageAssessment = stageResult.assessment;
  if (context && context.disableAutoExecute === true) {
    return {
      status: 'simulated',
      collectedData,
      decision,
      autoBlockedReason: context.autoBlockedReason || 'fixed_batch 已显式关闭自动执行',
    };
  }
  const auto = await dependencies.shouldAutoExecute(decision, collectedData, queueItem);
  assertNotAborted(context && context.abortSignal);
  if (!auto) return { status: 'simulated', collectedData, decision };
  if (typeof dependencies.assertAutoExecutionAllowed === 'function') {
    const gate = await dependencies.assertAutoExecutionAllowed({ ...context, collectedData, decision });
    assertNotAborted(context && context.abortSignal);
    if (!gate || gate.allowed !== true) {
      return {
        status: 'simulated',
        collectedData,
        decision,
        autoBlockedReason: (gate && gate.reason) || '自动执行安全门拒绝',
      };
    }
  }

  if (typeof dependencies.reserveAutoExecution !== 'function' || typeof dependencies.markAutoExecuted !== 'function') {
    throw new Error('自动执行安全配置缺失: execution journal 未装配');
  }
  // 从这里进入平台写操作临界区：开始前可以停；一旦页面动作已发出，
  // 必须完成结果验证和 journal 记账，避免留下“平台可能已执行”的不确定状态。
  assertNotAborted(context && context.abortSignal);
  context.onAutoExecutionEntered?.();
  await dependencies.reserveAutoExecution({ ...context, collectedData, decision });

  assertNotAborted(context && context.abortSignal);

  if (typeof dependencies.markPageActionStarted === 'function') {
    await dependencies.markPageActionStarted({ ...context, collectedData, decision });
  }
  const execution = await dependencies.executeDecision({ ...context, collectedData, decision });
  if (!execution || !execution.success) throw stepError('自动执行失败', execution);
  if (typeof dependencies.markPageActionSucceeded === 'function') {
    await dependencies.markPageActionSucceeded({ ...context, collectedData, decision, execution });
  }
  await dependencies.markAutoExecuted({ ...context, collectedData, decision, execution });
  return { status: 'auto_executed', collectedData, decision, execution };
}

function buildDeferredSafetyPlaceholder(processed) {
  const pendingNums = (processed.pendingSharedReturnWorkOrderNums || []).map(String).filter(Boolean);
  const reason = `共用退货单关联组尚未采齐${pendingNums.length ? `（等待工单：${pendingNums.join('、')}）` : ''}，暂不可执行`;
  return {
    status: 'simulated',
    collectedData: processed.collectedData,
    decision: {
      action: 'escalate',
      reason,
      confidence: 'low',
      requiresHumanReview: true,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: false,
      warnings: [],
    },
    autoBlockedReason: reason,
  };
}

function buildRelatedSharedReturnPlaceholder(relatedItem, sourceWorkOrderNum) {
  const reason = `同批次工单 ${sourceWorkOrderNum} 已将当前工单列为共用退货单关联成员，关联组核验完成前暂不可执行`;
  return {
    status: 'simulated',
    collectedData: {
      ticket: relatedItem.ticket,
      batchSafetyAssociation: { sourceWorkOrderNum: String(sourceWorkOrderNum) },
    },
    decision: {
      action: 'escalate',
      reason,
      confidence: 'low',
      requiresHumanReview: true,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: false,
      warnings: [],
    },
    autoBlockedReason: reason,
  };
}

async function processOpenedDetailAndPersist(context, dependencies, options = {}) {
  if (!context || !context.queueItem || !context.queueItem.id) {
    throw new Error('详情处理缺少完整 queue item，拒绝进入推理和自动执行');
  }
  if (typeof dependencies.persistOutcome !== 'function') {
    throw new Error('原售后系统数据流写回未装配: persistOutcome 缺失');
  }

  const processed = await processOpenedDetail(context, dependencies);
  if (processed && processed.status === 'deferred_shared_return') {
    const persisted = await dependencies.persistOutcome({
      account: context.account,
      queueItem: context.queueItem,
      ticket: context.ticket,
      processed: buildDeferredSafetyPlaceholder(processed),
      source: options.source || 'fixed_batch',
    });
    const relatedSafetyPlaceholders = [];
    const batchItemsByWorkOrder = context.sharedReturnContext &&
      context.sharedReturnContext.batchItemsByWorkOrder;
    if (batchItemsByWorkOrder instanceof Map) {
      for (const pendingNum of processed.pendingSharedReturnWorkOrderNums || []) {
        const relatedItem = batchItemsByWorkOrder.get(String(pendingNum));
        if (!relatedItem || String(pendingNum) === String(context.ticket.workOrderNum)) continue;
        const relatedPersisted = await dependencies.persistOutcome({
          account: context.account,
          queueItem: relatedItem.queueItem,
          ticket: relatedItem.ticket,
          processed: buildRelatedSharedReturnPlaceholder(relatedItem, context.ticket.workOrderNum),
          source: options.source || 'fixed_batch',
        });
        relatedItem.persistedSimulationId = relatedPersisted && relatedPersisted.id;
        relatedSafetyPlaceholders.push({
          workOrderNum: String(pendingNum),
          persisted: relatedPersisted,
        });
      }
    }
    return { processed, persisted, persistedSafetyPlaceholder: true, relatedSafetyPlaceholders };
  }
  const persisted = await dependencies.persistOutcome({
    account: context.account,
    queueItem: context.queueItem,
    ticket: context.ticket,
    processed,
    source: options.source || 'fixed_batch',
  });
  return { processed, persisted };
}

async function reportProgress(dependencies, item) {
  if (typeof dependencies.onProgress === 'function') {
    await dependencies.onProgress(cloneSnapshot(item));
  }
}

function buildUrgency(ticket) {
  if (ticket && ticket.remaining) return ticket.remaining;
  if (ticket && ticket.days !== undefined && ticket.hours !== undefined) {
    return ticket.days > 0 ? `${ticket.days}天${ticket.hours}小时` : `${ticket.hours}小时`;
  }
  if (ticket && ticket.totalHours != null) return `${Math.max(0, Math.floor(Number(ticket.totalHours)))}小时`;
  return '时间解析失败';
}

function buildDeadlineAt(ticket) {
  if (!ticket) return null;
  if (ticket.deadlineAt) return ticket.deadlineAt;
  if (ticket.totalHours == null) return null;
  const hours = Number(ticket.totalHours);
  if (!Number.isFinite(hours)) return null;
  return new Date(Date.now() + hours * 3600000).toISOString();
}

function createEnsureQueueItem(db) {
  if (!db || typeof db.readQueue !== 'function' || typeof db.updateQueueItem !== 'function' || typeof db.addQueueItem !== 'function') {
    throw new Error('ensureQueueItem 缺少 queue 数据依赖');
  }
  return async ({ account, ticket }) => {
    const queue = db.readQueue();
    const platformStage = getTicketPlatformStage(ticket);
    const existing = (queue.items || []).find(item => item.workOrderNum === ticket.workOrderNum && item.status !== 'done');
    const patch = {
      mode: 'live',
      source: 'fixed_batch',
      accountNum: account.accountNum || null,
      accountNote: account.matchedNote || ticket.accountNote || '',
      type: ticket.type || null,
      urgency: buildUrgency(ticket),
      deadlineAt: buildDeadlineAt(ticket),
      platformStage,
    };
    if (existing) return db.updateQueueItem(existing.id, patch) || { ...existing, ...patch };
    const confirmed = [...(queue.items || [])].reverse().find(item =>
      item.workOrderNum === ticket.workOrderNum
      && item.status === 'done'
      && matchesConfirmedNoAction({
        type: ticket.type,
        platformStage,
        confirmedNoAction: item.confirmedNoAction,
      })
    );
    if (confirmed) {
      const updated = db.updateQueueItem(confirmed.id, { platformStage }) || { ...confirmed, platformStage };
      return { ...updated, suppressConfirmedNoAction: true };
    }
    const added = db.addQueueItem({
      workOrderNum: ticket.workOrderNum,
      ...patch,
    });
    if (added) return added;
    const refreshed = db.readQueue();
    return (refreshed.items || []).find(item => item.workOrderNum === ticket.workOrderNum && item.status !== 'done');
  };
}

function buildGoneDecision(ticket, located) {
  const reason = '该工单已不在待商家处理列表，可能已处理、取消、关闭或状态变化；系统未自动判断终态。';
  return {
    action: 'escalate',
    reason,
    confidence: 'low',
    inferredAt: new Date().toISOString(),
    rulesApplied: [{ doc: 'A1-fixed-batch', section: 'gone_from_pending', summary: '固定清单工单从待商家处理列表消失，保留待确认人工复核' }],
    warnings: [reason, located && located.reason].filter(Boolean),
    context: { workOrderNum: ticket && ticket.workOrderNum, goneFromPending: true },
  };
}

const BROWSER_SKIP_LABELS = {
  button_outside_viewport: '处理按钮未进入可视区',
  detail_tab_unconfirmed: '工单详情页未能确认',
  cdp_transport: '浏览器控制连接异常',
};

function isCdpTransportFailure(error) {
  return error.cdpDiagnosticId && ['handshake_error', 'socket_error', 'timeout'].includes(error.cdpFailureKind);
}

function ticketBrowserSkipReason(error, stage, { listTargetId, detailTargetId, detailClosed, autoExecutionEntered }) {
  if (autoExecutionEntered || error.browserRiskSignal || error.accountSessionExpired || error.accountMainStateUntrusted ||
      error.accountStateUntrusted || isRiskControlError(error.message)) return null;
  if (stage === 'open_detail' &&
      ['button_outside_viewport', 'detail_tab_unconfirmed'].includes(error.workOrderBrowserFailure)) {
    return error.workOrderBrowserFailure;
  }
  if (!isCdpTransportFailure(error)) return null;
  // 只接受页面读取或滚轮的连接异常。按下/释放中断时鼠标状态不明，不能打开下一张。
  if (error.cdpMethod !== 'Runtime.evaluate' && error.cdpMouseEvent !== 'mouseWheel') return null;
  if (['locate_on_list', 'open_detail'].includes(stage) && error.cdpTargetId === listTargetId) return 'cdp_transport';
  if (stage === 'process_detail' && detailClosed && error.cdpTargetId === detailTargetId) return 'cdp_transport';
  return null;
}

function buildFailureProcessed(ticket, error, browserSkipReason) {
  const message = (error && error.message) || String(error || '未知错误');
  const reason = `fixed_batch处理失败: ${message}`;
  return {
    status: 'simulated',
    internalStatus: 'fixed_batch_failed',
    collectedData: {
      ticket,
      fixedBatchError: true,
      error: message,
      ...(browserSkipReason ? { browserSkipReason } : {}),
    },
    decision: {
      action: 'escalate',
      reason,
      confidence: 'low',
      inferredAt: new Date().toISOString(),
      rulesApplied: [{ doc: 'A1-fixed-batch', section: 'processing_failed', summary: '固定清单逐单处理失败，写回待确认人工复核' }],
      warnings: [reason],
      context: { workOrderNum: ticket && ticket.workOrderNum, fixedBatchFailed: true },
    },
  };
}

function createBrowserSkipReminder({ db, sendReminder, now = () => new Date().toISOString() }) {
  return ({ account, queueItem, workOrderNum, reason }) => {
    const current = (db.readQueue().items || []).find(item => item.id === queueItem.id);
    if (!current) throw new Error('浏览器异常提醒缺少已保存的工单');
    if (current.browserSkipReminderAt) return 'already_sent';
    const label = account.matchedNote || current.accountNote || '未知店铺';
    const title = `【售后工单待人工】${label} 工单${workOrderNum}：${BROWSER_SKIP_LABELS[reason]}，本轮已跳过，请查看售后系统`;
    if (sendReminder(title) !== true) return 'send_failed';
    const stamp = now();
    db.updateQueueItem(queueItem.id, { browserSkipReminderAt: stamp });
    const saved = (db.readQueue().items || []).find(item => item.id === queueItem.id);
    if (saved?.browserSkipReminderAt !== stamp) throw new Error('浏览器异常提醒去重状态写入后核验失败');
    return 'sent';
  };
}

function createReconcileWaitingRescanAbsences(db) {
  if (!db || typeof db.readQueue !== 'function' || typeof db.deleteQueueItem !== 'function') {
    throw new Error('reconcileWaitingRescanAbsences 缺少 queue 删除数据依赖');
  }
  return async ({ account, snapshot, observedAt = new Date().toISOString() }) => {
    const accountNum = String(account && account.accountNum || '').trim();
    if (!accountNum) throw new Error('等待重查对账缺少 accountNum');
    const currentWorkOrderNums = new Set((snapshot || []).map(ticket => String(ticket && ticket.workOrderNum || '')));
    const candidates = (db.readQueue().items || []).filter(item =>
      item &&
      item.mode === 'live' &&
      item.status === 'waiting' &&
      item.waitingRescan === true &&
      String(item.accountNum || '') === accountNum &&
      !currentWorkOrderNums.has(String(item.workOrderNum || ''))
    );
    if (candidates.length === 0) return [];

    const reconciled = [];
    for (const queueItem of candidates) {
      const deleted = db.deleteQueueItem(queueItem.id);
      if (!deleted) throw new Error(`等待重查缺失项删除失败: ${queueItem.workOrderNum}`);
      reconciled.push({
        workOrderNum: queueItem.workOrderNum,
        queueItemId: queueItem.id,
        status: 'deleted',
        deletedAt: observedAt,
        reasonCode: 'WAITING_RESCAN_MISSING_FROM_48H_LIST',
      });
    }
    return reconciled;
  };
}

function statusForProcessed(processed, queueItem) {
  const decision = processed && processed.decision;
  if (decision && decision.action === 'skip' && decision.manualArchiveOnly === true) return 'simulated';
  if (decision && decision.action === 'skip') return getSkipCompletionStatus(queueItem);
  if (decision && decision.waitingRescan) return 'waiting';
  if (processed && processed.status === 'auto_executed') return 'auto_executed';
  return 'simulated';
}

function buildSimulationPayload({ account, queueItem, ticket, processed, source = 'fixed_batch' }) {
  const now = new Date().toISOString();
  const decision = processed && processed.decision;
  const queueStatus = statusForProcessed(processed, queueItem);
  const sim = {
    id: `${source}-${Date.now()}-${ticket.workOrderNum}`,
    workOrderNum: ticket.workOrderNum,
    queueItemId: queueItem && queueItem.id,
    accountNum: account && account.accountNum,
    accountNote: (account && account.matchedNote) || ticket.accountNote || '',
    mode: 'live',
    source,
    collectedData: processed && processed.collectedData,
    decision,
    createdAt: now,
  };
  if (processed && processed.autoBlockedReason) sim.autoBlockedReason = processed.autoBlockedReason;
  if (processed && processed.execution) sim.execution = processed.execution;
  if (queueStatus === 'auto_executed' || queueStatus === 'done') {
    sim.executedAt = now;
    if (queueStatus === 'auto_executed') sim.autoExecutedAt = now;
  }
  return sim;
}

function createOfflineExchangeReminder({ db, sendReminder, log = () => {}, now = () => new Date().toISOString() }) {
  return ({ account, queueItem, ticket, processed }) => {
    const decision = processed && processed.decision;
    if (!decision || decision.action !== 'escalate' || decision.reasonCode !== 'OFFLINE_EXCHANGE_MANUAL') return null;
    const current = (db.readQueue().items || []).find(item => item.id === queueItem.id);
    if (!current) throw new Error('线下换货提醒缺少已保存的工单');
    if (current.offlineExchangeReminderAt) return { sent: false, skipped: true };
    const status = { signed: '退货已签收', not_signed: '退货尚未签收', unknown: '退货签收状态未确认' }[decision.returnLogisticsStatus] || '退货签收状态未确认';
    const title = `【售后待人工】${account && account.matchedNote || current.accountNote || '未知店铺'} 工单${ticket.workOrderNum}：线下换货，${status}，请打开售后系统人工处理`;
    let sent = false;
    try { sent = sendReminder(title) === true; } catch (error) {
      log(`[预警] 线下换货提醒事项创建失败: ${error.message}`);
    }
    const patch = sent
      ? { offlineExchangeReminderAt: now(), offlineExchangeReminderError: null }
      : { offlineExchangeReminderError: '线下换货提醒事项创建失败，请检查“创建提醒”快捷指令' };
    db.updateQueueItem(queueItem.id, patch);
    const saved = (db.readQueue().items || []).find(item => item.id === queueItem.id);
    if (!saved || Object.entries(patch).some(([key, value]) => saved[key] !== value)) {
      throw new Error('线下换货提醒状态写入后核验失败');
    }
    if (!sent) log(`[预警] ${patch.offlineExchangeReminderError}: ${title}`);
    return { sent, skipped: false };
  };
}

function loadDefaultDependencies() {
  const cdp = require('../../lib/cdp');
  const { openAccountFlow } = require('../../lib/jl/open-account-flow');
  const {
    prepareAfterSaleList,
    assertAfterSaleListReady,
    readCurrentPageSortCheck,
  } = require('./11-prepare-after-sale-list');
  const { clickWorkOrderAction } = require('./12-click-work-order-action');
  const { readShopName } = require('./02-read-shop-name');
  const step10 = require('./10-read-urgent-after-sale-list');
  const { inferDecision } = require('../../lib/infer');
  const { createReminder } = require('../../lib/helpers');
  const { shouldAutoExecute } = require('../../lib/server/after-sales-auto-gate');
  const { fetchAndCacheAlerts } = require('../../lib/jl/alerts');
  const { supplementBaiduLogisticsIfNeeded } = require('../../lib/external-logistics-baidu');
  const { executeTicketDecision } = require('../../lib/jl/execute-decision');
  const db = require('../../lib/server/data');
  const remindOfflineExchange = createOfflineExchangeReminder({
    db, sendReminder: createReminder, log: message => process.stdout.write(`${message}\n`),
  });
  const remindBrowserSkip = createBrowserSkipReminder({ db, sendReminder: createReminder });
  const { createAutoExecutionJournal } = require('../../lib/server/auto-execution-journal');
  const path = require('node:path');
  const {
    saveSessionState: writeSessionState,
    clearSessionState,
  } = require('../../lib/jl-session-state');
  const {
    collectTicketTargetAware,
    resolveUniqueErpTargetId,
  } = require('../../lib/jl/target-aware-collector');
  const { sleep, waitFor } = require('../../lib/wait');

  const readCurrentPage = async targetId => {
    const raw = await cdp.eval(targetId, step10.READ_CURRENT_PAGE_TICKETS_JS);
    return {
      tickets: (raw && raw.tickets) || [],
      loading: Boolean(raw && raw.loading),
      pagination: step10.normalizePaginationState(raw && raw.pagination),
    };
  };
  const sessionStateFile = path.join(__dirname, '../../data/current-session.json');
  const executionJournal = createAutoExecutionJournal();
  const readCircuit = jinglingCircuit.read;
  if (typeof globalThis.__tripCircuitBreaker !== 'function') {
    globalThis.__tripCircuitBreaker = jinglingCircuit.trip;
  }
  return {
    openAccountFlow,
    saveSessionState: accountNum => writeSessionState(sessionStateFile, accountNum),
    invalidateSessionState: () => clearSessionState(sessionStateFile),
    prepareAfterSaleList,
    clickWorkOrderAction,
    logBrowserDiagnostic: cdp.logBrowserDiagnostic,
    captureFailedTarget: cdp.captureFailedTarget,
    remindBrowserSkip,
    tripBrowserRisk: error => jinglingCircuit.trip(error, 'fixed_batch_browser'),
    locateWorkOrder: (targetId, workOrderNum, options = {}) => {
      const abortSignal = options.abortSignal || null;
      const abortableReadCurrentPage = async id => {
        assertNotAborted(abortSignal);
        const page = await readCurrentPage(id);
        assertNotAborted(abortSignal);
        return page;
      };
      const waitForPageWithAbort = createWaitForPage(waitFor, abortSignal);
      const sleepWithAbort = ms => waitAbortable(ms, abortSignal, sleep);
      const pageDependencies = {
        readCurrentPage: abortableReadCurrentPage,
        sleep: sleepWithAbort,
        waitForPage: waitForPageWithAbort,
        abortSignal,
        dispatchMouseEvent: event => cdp.dispatchMouseEvent(targetId, event),
        eval: (id, js) => cdp.eval(id, js),
      };
      const refreshListWithAbort = createRefreshList({
        reload: cdp.reload,
        assertReady: assertAfterSaleListReady,
        readSortCheck: readCurrentPageSortCheck,
        readCurrentPage: abortableReadCurrentPage,
        waitForFn: waitFor,
        sleepFn: sleepWithAbort,
        abortSignal,
      });
      return locateWorkOrderOnFreshList(targetId, workOrderNum, {
        readCurrentPage: abortableReadCurrentPage,
        clickPageOne: id => clickPageOneLikeHuman(id, pageDependencies),
        clickNextPage: id => step10.clickNextPage(id, { abortSignal }),
        waitForPage: waitForPageWithAbort,
        refreshList: refreshListWithAbort,
      }, { abortSignal });
    },
    resolveErpTargetId: requestedTargetId => resolveUniqueErpTargetId({ getTargets: cdp.getTargets }, requestedTargetId),
    readShopName: (targetId, waitMs = 0, options = {}) => readShopName(targetId, waitMs, options),
    cleanupCurrentAccountJlTargets: context => cleanupCurrentAccountJlTargets(context, {
      getTargets: cdp.getTargets,
      closeTarget: cdp.closeTarget,
      readShopName: (targetId, waitMs = 0, options = {}) => readShopName(targetId, waitMs, options),
    }),
    fetchAndCacheAlerts,
    collectDetail: context => collectTicketTargetAware({
      detailTargetId: context.detailTargetId,
      erpTargetId: context.erpTargetId,
      workOrderNum: context.ticket.workOrderNum,
      accountNote: context.account.matchedNote || context.ticket.accountNote || '',
      type: context.ticket.type,
      abortSignal: context.abortSignal,
    }),
    inferDecision: (collectedData, ticket) => inferDecision({ collectedData }, ticket),
    supplementExternalLogistics: (collectedData, decision, context) => supplementBaiduLogisticsIfNeeded(
      collectedData,
      decision,
      { type: context && context.ticket && context.ticket.type }
    ),
    resolveSharedReturnGroup: (collectedData, workOrderNum, sharedReturnContext) =>
      resolveSharedReturnGroupForBatch(
        collectedData,
        db.readSimulations(),
        workOrderNum,
        sharedReturnContext
      ),
    shouldAutoExecute,
    assertBatchAllowed: async () => {
      const circuit = readCircuit();
      return circuit && circuit.tripped
        ? { allowed: false, reason: `风控熔断中: ${circuit.reason || '未知原因'}` }
        : { allowed: true };
    },
    assertAutoExecutionAllowed: createAutoExecutionGate({
      readCircuit,
      executionJournal,
      readSimulations: () => db.readSimulations(),
      hasArchivedRefundApproval: db.hasArchivedRefundApproval,
    }),
    executeDecision: async ({ detailTargetId, ticket, decision }) => {
      return executeTicketDecision({
        targetId: detailTargetId,
        workOrderNum: ticket.workOrderNum,
        type: ticket.type,
        decision,
      });
    },
    reserveAutoExecution: async ({ account, ticket, decision }) => executionJournal.reserve(ticket.workOrderNum, {
      accountNote: account.matchedNote || '',
      decisionAction: decision.action,
    }),
    markPageActionStarted: async ({ ticket }) => executionJournal.markPageActionStarted(ticket.workOrderNum),
    markPageActionSucceeded: async ({ ticket }) => executionJournal.markPageActionSucceeded(ticket.workOrderNum),
    markAutoExecuted: async ({ ticket }) => executionJournal.markExecuted(ticket.workOrderNum),
    ensureQueueItem: createEnsureQueueItem(db),
    reconcileWaitingRescanAbsences: createReconcileWaitingRescanAbsences(db),
    persistOutcome: async ({ account, queueItem, ticket, processed, source = 'fixed_batch' }) => {
      if (!queueItem || !queueItem.id) throw new Error(`工单 ${ticket.workOrderNum} 缺少 queue item，拒绝写回结果`);
      const sim = buildSimulationPayload({ account, queueItem, ticket, processed, source });
      const queueStatus = statusForProcessed(processed, queueItem);
      db.appendSimulation(sim);
      const savedItem = db.updateQueueItem(queueItem.id, {
        status: queueStatus,
        waitingRescan: !!(processed.decision && processed.decision.waitingRescan),
        ...(processed.collectedData && processed.collectedData.ticket && processed.collectedData.ticket.type === '线下换货'
          ? { type: '线下换货' } : {}),
      });
      if (processed.collectedData?.browserSkipReason && savedItem?.status !== queueStatus) {
        throw new Error('浏览器异常工单未保存为待人工');
      }
      remindOfflineExchange({ account, queueItem, ticket, processed });
      return { ...sim, queueStatus };
    },
    closeTarget: cdp.closeTarget,
    getTargets: cdp.getTargets,
    sleep,
    onProgress: async () => {},
  };
}

function resolveSharedReturnGroupForBatch(
  collectedData,
  historicalSimulations,
  workOrderNum,
  sharedReturnContext
) {
  const batchWorkOrderNums = sharedReturnContext && sharedReturnContext.batchWorkOrderNums instanceof Set
    ? sharedReturnContext.batchWorkOrderNums
    : null;
  const collectedDataByWorkOrder = sharedReturnContext &&
    sharedReturnContext.collectedDataByWorkOrder instanceof Map
    ? sharedReturnContext.collectedDataByWorkOrder
    : null;
  if (!batchWorkOrderNums || !collectedDataByWorkOrder) {
    return {
      mode: 'incomplete',
      reason: '重复退货单关联组缺少本轮固定批次采集上下文，禁止使用历史 simulation 推断当前应退数量',
    };
  }

  const freshBatchRecords = [...collectedDataByWorkOrder.entries()].map(([num, data]) => ({
    workOrderNum: num,
    collectedData: data,
  }));
  const freshWorkOrderNums = new Set(freshBatchRecords.map(record => String(record.workOrderNum)));
  return resolveSharedReturnGroup(
    collectedData,
    [...(historicalSimulations || []), ...freshBatchRecords],
    workOrderNum,
    {
      activeWorkOrderNums: batchWorkOrderNums,
      freshWorkOrderNums,
    }
  );
}

async function throwAccountEndStateFailure(cause, context, dependencies) {
  const { accountResult, snapshot, items, targetId, abortSignal } = context;
  assertNotAborted(abortSignal);
  let invalidateError = null;
  if (typeof dependencies.invalidateSessionState !== 'function') {
    invalidateError = new Error('缺少 invalidateSessionState');
  } else {
    try {
      await dependencies.invalidateSessionState();
      assertNotAborted(abortSignal);
    } catch (error) {
      if (isAbortError(error)) throw error;
      invalidateError = error;
    }
  }
  const suffix = invalidateError
    ? `；current-session 作废失败: ${invalidateError.message || invalidateError}`
    : '';

  if (cause && cause.accountSessionExpired === true) {
    const error = new Error(`${cause.message}${suffix}`);
    error.accountSessionExpired = true;
    error.batch = { success: false, account: accountResult, snapshot, items };
    throw error;
  }

  const error = new Error(`账号结束店铺状态不可信: ${(cause && cause.message) || cause || 'unknown'}${suffix}`);
  error.accountStateUntrusted = true;
  if (cause?.browserRiskSignal) error.browserRiskSignal = true;
  error.jlTargetId = (cause && cause.jlTargetId) || targetId || null;
  error.batch = { success: false, account: accountResult, snapshot, items };
  throw error;
}

async function processSingleAccountFixedBatch(accountNum, options = {}) {
  const account = assertAccountNum(accountNum);
  if (options.thresholdHours != null && Number(options.thresholdHours) !== 48) {
    throw new Error('生产处理范围固定为48小时，不允许改写 thresholdHours');
  }
  const dependencies = options.dependencies || loadDefaultDependencies();
  const browserObservation = { attempted: 0, browserFaults: 0, skipped: 0, attemptedAfterSkip: 0, completedAfterSkip: 0 };
  let result = 'completed';
  try {
    return await runFixedBatch(account, options, dependencies, browserObservation);
  } catch (error) {
    result = isAbortError(error) ? 'cancelled' : 'stopped';
    if (error?.batch) error.batch.browserObservation = browserObservation;
    throw error;
  } finally {
    dependencies.logBrowserDiagnostic?.('jl_fixed_batch_browser_observation', {
      accountNum: account, result, ...browserObservation,
    });
  }
}

async function runFixedBatch(account, options, dependencies, browserObservation) {
  const thresholdHours = 48;
  if (typeof options.onTicketProgress === 'function') {
    const origOnProgress = dependencies.onProgress;
    dependencies.onProgress = async (item) => {
      options.onTicketProgress(item);
      if (typeof origOnProgress === 'function') await origOnProgress(item);
    };
  }

  const assertBatchAllowed = async () => {
    assertNotAborted(options.abortSignal);
    if (typeof dependencies.assertBatchAllowed !== 'function') throw new Error('批次熔断安全门未装配');
    const gate = await dependencies.assertBatchAllowed();
    assertNotAborted(options.abortSignal);
    if (!gate || gate.allowed !== true) throw new Error((gate && gate.reason) || '批次安全门拒绝');
  };
  await assertBatchAllowed();

  const accountResult = await dependencies.openAccountFlow(account, {
    abortSignal: options.abortSignal,
  });
  assertNotAborted(options.abortSignal);
  if (!accountResult || !accountResult.success) throw stepError('打开账号失败', accountResult);
  if (typeof dependencies.saveSessionState !== 'function') {
    throw new Error('缺少 saveSessionState，拒绝在账号状态缓存未同步时处理批量工单');
  }
  await dependencies.saveSessionState(account);
  const prepared = await dependencies.prepareAfterSaleList({
    targetId: accountResult.targetId,
    thresholdHours,
    abortSignal: options.abortSignal,
  });
  assertNotAborted(options.abortSignal);
  if (!prepared || !prepared.success) throw stepError('准备售后列表失败', prepared);
  if (!prepared.list || prepared.list.complete !== true) {
    throw new Error(`48小时清单读取不完整: ${(prepared.list && prepared.list.stopReason) || '未确认完整终止条件'}`);
  }
  if (!Number.isSafeInteger(prepared.list.totalCount) || prepared.list.totalCount < 0) {
    throw new Error('48小时清单缺少有效 totalCount，拒绝冻结');
  }

  const urgent = prepared.list && Array.isArray(prepared.list.urgent) ? prepared.list.urgent : [];
  const snapshot = cloneSnapshot(urgent);
  const waitingRescanAbsences = typeof dependencies.reconcileWaitingRescanAbsences === 'function'
    ? await dependencies.reconcileWaitingRescanAbsences({ account: accountResult, snapshot })
    : [];
  assertNotAborted(options.abortSignal);
  for (const absence of waitingRescanAbsences) await reportProgress(dependencies, absence);
  if (typeof dependencies.ensureQueueItem !== 'function' || typeof dependencies.persistOutcome !== 'function') {
    throw new Error('原售后系统数据流写回未装配: ensureQueueItem/persistOutcome 缺失');
  }
  const items = [];
  for (const ticket of snapshot) {
    assertNotAborted(options.abortSignal);
    const workOrderNum = assertWorkOrderNum(ticket.workOrderNum);
    const queueItem = await dependencies.ensureQueueItem({ account: accountResult, ticket: { ...ticket, workOrderNum } });
    if (!queueItem || !queueItem.id) throw new Error(`工单 ${workOrderNum} 缺少原系统 queue item`);
    const suppressConfirmedNoAction = queueItem.suppressConfirmedNoAction === true;
    items.push({
      workOrderNum,
      status: suppressConfirmedNoAction ? 'done' : 'pending',
      ticket: { ...ticket, workOrderNum },
      queueItemId: queueItem.id,
      queueItem,
      suppressConfirmedNoAction,
    });
  }
  for (const item of items) await reportProgress(dependencies, item);
  const processableItems = items.filter(item => !item.suppressConfirmedNoAction);
  const needsErp = processableItems.some(item => !isOfflineExchange(item.ticket.type));
  const erpTargetId = needsErp && typeof dependencies.resolveErpTargetId === 'function'
    ? await dependencies.resolveErpTargetId(options.erpTargetId)
    : (options.erpTargetId || null);
  assertNotAborted(options.abortSignal);
  // 后续工单不能把前一张遗留的标签当成初始状态。
  const beforeBatchTargetIds = processableItems.length
    ? new Set((await dependencies.getTargets()).filter(page => page?.type === 'page').map(targetIdOf))
    : new Set();
  assertNotAborted(options.abortSignal);
  if (processableItems.length && !beforeBatchTargetIds.has(prepared.targetId)) {
    await throwAccountEndStateFailure(new Error('固定批次开始时未找到售后列表主标签页'), {
      accountResult, snapshot, items, targetId: prepared.targetId, abortSignal: options.abortSignal,
    }, dependencies);
  }
  const sharedReturnContext = {
    batchWorkOrderNums: new Set(processableItems.map(item => String(item.workOrderNum))),
    collectedDataByWorkOrder: new Map(),
    batchItemsByWorkOrder: new Map(processableItems.map(item => [String(item.workOrderNum), item])),
  };

  const attemptedAfterSkip = new Set();
  let previousClosedDetail;
  for (const item of processableItems) {
    assertNotAborted(options.abortSignal);
    await assertBatchAllowed();
    browserObservation.attempted++;
    if (browserObservation.skipped) {
      browserObservation.attemptedAfterSkip++;
      attemptedAfterSkip.add(item.workOrderNum);
    }
    item.status = 'processing';
    await reportProgress(dependencies, item);
    let detailTargetId = null;
    let processingError = null;
    let processingStage = 'locate_on_list';
    let secondaryFailure;
    let autoExecutionEntered = false;
    let browserFault = false;

    try {
      const located = await dependencies.locateWorkOrder(prepared.targetId, item.workOrderNum, {
        abortSignal: options.abortSignal,
      });
      assertNotAborted(options.abortSignal);
      item.location = located;
      if (!located || !located.found) {
        if (!located || !located.gone) throw new Error('工单定位结果不可信');
        const goneProcessed = {
          status: 'simulated',
          internalStatus: 'gone_from_pending',
          collectedData: { ticket: item.ticket, listLocation: located },
          decision: buildGoneDecision(item.ticket, located),
        };
        const persisted = await dependencies.persistOutcome({
          account: accountResult,
          queueItem: item.queueItem,
          ticket: item.ticket,
          processed: goneProcessed,
        });
        Object.assign(item, goneProcessed, {
          status: 'gone_from_pending',
          reason: located.reason,
          persistedSimulationId: persisted && persisted.id,
        });
        await reportProgress(dependencies, item);
        continue;
      }

      processingStage = 'open_detail';
      const opened = await dependencies.clickWorkOrderAction(item.workOrderNum, {
        targetId: prepared.targetId,
        abortSignal: options.abortSignal,
      });
      if (!opened || !opened.success || !opened.newTargetId) throw stepError('打开目标工单失败', opened);
      detailTargetId = opened.newTargetId;
      item.detailTargetId = detailTargetId;
      assertNotAborted(options.abortSignal);

      processingStage = 'process_detail';
      const outcome = await processOpenedDetailAndPersist({
        account: accountResult,
        listTargetId: prepared.targetId,
        detailTargetId,
        erpTargetId,
        ticket: item.ticket,
        queueItem: item.queueItem,
        abortSignal: options.abortSignal,
        disableAutoExecute: options.disableAutoExecute === true,
        onAutoExecutionEntered: () => { autoExecutionEntered = true; },
        sharedReturnContext,
        allowSharedReturnDefer: true,
      }, dependencies, { source: 'fixed_batch' });
      const { processed, persisted } = outcome;
      Object.assign(item, processed);
      if (persisted && persisted.queueStatus && processed.status !== 'deferred_shared_return') {
        item.status = persisted.queueStatus;
      }
      item.persistedSimulationId = persisted && persisted.id;
    } catch (error) {
      processingError = error;
      browserFault = Boolean(error.workOrderBrowserFailure || isCdpTransportFailure(error));
      if (!options.abortSignal?.aborted && error.browserRiskSignal) {
        if (!error.browserRiskHandled) dependencies.tripBrowserRisk?.(error);
      } else {
        dependencies.captureFailedTarget?.(error, options.abortSignal);
      }
      if (!isAbortError(error) && !error.browserRiskSignal && !detailTargetId && Array.isArray(error.newTargetIds)) {
        for (const unexpectedTargetId of error.newTargetIds) {
          assertNotAborted(options.abortSignal);
          try {
            await closeAndVerifyDetailTarget(unexpectedTargetId, dependencies, {
              account: accountResult,
              listTargetId: prepared.targetId,
              abortSignal: options.abortSignal,
            });
          } catch (cleanupError) {
            browserFault ||= Boolean(isCdpTransportFailure(cleanupError));
            dependencies.captureFailedTarget?.(cleanupError, options.abortSignal);
            secondaryFailure = { stage: processingStage, cdpDiagnosticId: error.cdpDiagnosticId };
            processingStage = 'cleanup_unexpected_tab';
            processingError = cleanupError;
            break;
          }
        }
      }
    } finally {
      if (detailTargetId && !isAbortError(processingError) && !processingError?.browserRiskSignal && !options.abortSignal?.aborted) {
        try {
          await closeAndVerifyDetailTarget(detailTargetId, dependencies, {
            account: accountResult,
            listTargetId: prepared.targetId,
            abortSignal: options.abortSignal,
          });
          item.detailClosed = true;
          if (!processingError) {
            previousClosedDetail = { workOrderNum: item.workOrderNum, targetId: detailTargetId, closedAtMs: Date.now() };
          }
        } catch (closeError) {
          browserFault ||= Boolean(isCdpTransportFailure(closeError));
          dependencies.captureFailedTarget?.(closeError, options.abortSignal);
          if (processingError) {
            secondaryFailure = { stage: processingStage, cdpDiagnosticId: processingError.cdpDiagnosticId };
          }
          processingStage = 'close_detail';
          processingError = closeError;
        }
      }
    }

    assertNotAborted(options.abortSignal);
    if (processingError) {
      if (isAbortError(processingError)) throw processingError;
      if (browserFault) browserObservation.browserFaults++;
      const candidate = ticketBrowserSkipReason(processingError, processingStage, {
        listTargetId: prepared.targetId, detailTargetId, detailClosed: item.detailClosed, autoExecutionEntered,
      });
      let browserSkipReason = null;
      let continuationBlocked;
      if (candidate) {
        try {
          await assertBatchAllowed();
          await assertCurrentAccountListTarget(prepared.targetId, {
            account: accountResult,
            abortSignal: options.abortSignal,
            requireCleanTabs: true,
            beforeTargetIds: beforeBatchTargetIds,
          }, dependencies);
          browserSkipReason = candidate;
        } catch (error) {
          if (isAbortError(error)) throw error;
          if (error.browserRiskSignal) dependencies.tripBrowserRisk?.(error);
          continuationBlocked = error;
        }
      }
      dependencies.logBrowserDiagnostic?.('jl_fixed_batch_work_order_failed', {
        accountNum: account,
        workOrderNum: item.workOrderNum,
        stage: processingStage,
        listTargetId: prepared.targetId,
        detailTargetId,
        erpTargetId,
        cdpDiagnosticId: processingError.cdpDiagnosticId,
        earlierFailure: secondaryFailure,
        previousClosedDetail,
        browserSkipReason,
        continuationBlocked: continuationBlocked ? {
          error: continuationBlocked.message,
          cdpDiagnosticId: continuationBlocked.cdpDiagnosticId,
        } : undefined,
      });
      const failureProcessed = buildFailureProcessed(item.ticket, processingError, browserSkipReason);
      try {
        const persisted = await dependencies.persistOutcome({
          account: accountResult,
          queueItem: item.queueItem,
          ticket: item.ticket,
          processed: failureProcessed,
        });
        Object.assign(item, failureProcessed, {
          status: 'simulated',
          error: processingError.message,
          persistedSimulationId: persisted && persisted.id,
        });
      } catch (persistError) {
        item.status = 'failed';
        item.error = `${processingError.message}; 写回失败: ${persistError.message}`;
        processingError.persistError = persistError;
      }
      if (browserSkipReason && item.status === 'simulated') {
        browserObservation.skipped++;
        sharedReturnContext.collectedDataByWorkOrder.delete(item.workOrderNum);
        sharedReturnContext.batchItemsByWorkOrder.delete(item.workOrderNum);
        assertNotAborted(options.abortSignal);
        let reminderResult;
        try {
          reminderResult = await dependencies.remindBrowserSkip({
            account: accountResult, queueItem: item.queueItem, workOrderNum: item.workOrderNum, reason: browserSkipReason,
          });
        } catch (error) {
          reminderResult = 'failed';
          item.browserSkipReminderError = error.message;
        }
        dependencies.logBrowserDiagnostic?.('jl_work_order_browser_skipped', {
          accountNum: account, workOrderNum: item.workOrderNum, reason: browserSkipReason,
          reminderResult, reminderError: item.browserSkipReminderError,
        });
        await reportProgress(dependencies, item);
        continue;
      }
      await reportProgress(dependencies, item);
      if (continuationBlocked?.accountSessionExpired || continuationBlocked?.accountMainStateUntrusted) {
        await throwAccountEndStateFailure(continuationBlocked, {
          accountResult, snapshot, items, targetId: prepared.targetId, abortSignal: options.abortSignal,
        }, dependencies);
      }
      processingError.batch = { success: false, account: accountResult, snapshot, items };
      throw processingError;
    }
    if (attemptedAfterSkip.has(item.workOrderNum) && item.status !== 'deferred_shared_return') {
      browserObservation.completedAfterSkip++;
    }
    await reportProgress(dependencies, item);
  }

  // 同一固定批次里的共用退货单必须先采集齐关联组，再统一推理。
  // 第二阶段只复用内存中的采集结果，不重新打开工单，也不允许自动执行。
  const deferredSharedReturnItems = processableItems.filter(item => item.status === 'deferred_shared_return');
  for (const item of deferredSharedReturnItems) {
    assertNotAborted(options.abortSignal);
    await assertBatchAllowed();
    item.status = 'processing';
    await reportProgress(dependencies, item);

    try {
      const replayDependencies = {
        ...dependencies,
        collectDetail: async () => item.collectedData,
      };
      const outcome = await processOpenedDetailAndPersist({
        account: accountResult,
        listTargetId: prepared.targetId,
        detailTargetId: null,
        erpTargetId,
        ticket: item.ticket,
        queueItem: item.queueItem,
        abortSignal: options.abortSignal,
        disableAutoExecute: true,
        autoBlockedReason: '共用退货单关联组回算只生成待人工确认结果',
        sharedReturnContext,
        allowSharedReturnDefer: false,
      }, replayDependencies, { source: 'fixed_batch' });
      const { processed, persisted } = outcome;
      if (processed && processed.status === 'deferred_shared_return') {
        throw new Error(`工单 ${item.workOrderNum} 关联组回算后仍处于等待状态`);
      }
      Object.assign(item, processed);
      if (persisted && persisted.queueStatus) item.status = persisted.queueStatus;
      item.persistedSimulationId = persisted && persisted.id;
    } catch (error) {
      const failureProcessed = buildFailureProcessed(item.ticket, error);
      try {
        const persisted = await dependencies.persistOutcome({
          account: accountResult,
          queueItem: item.queueItem,
          ticket: item.ticket,
          processed: failureProcessed,
        });
        Object.assign(item, failureProcessed, {
          status: 'simulated',
          error: error.message,
          persistedSimulationId: persisted && persisted.id,
        });
      } catch (persistError) {
        item.status = 'failed';
        item.error = `${error.message}; 写回失败: ${persistError.message}`;
        error.persistError = persistError;
      }
      await reportProgress(dependencies, item);
      error.batch = { success: false, account: accountResult, snapshot, items };
      throw error;
    }
    if (attemptedAfterSkip.has(item.workOrderNum)) browserObservation.completedAfterSkip++;
    await reportProgress(dependencies, item);
  }

  let cleanup = null;
  assertNotAborted(options.abortSignal);
  try {
    if (typeof dependencies.cleanupCurrentAccountJlTargets === 'function') {
      cleanup = await dependencies.cleanupCurrentAccountJlTargets({
        account: accountResult,
        listTargetId: prepared.targetId,
        abortSignal: options.abortSignal,
      });
    } else if (typeof dependencies.readShopName === 'function') {
      cleanup = await cleanupCurrentAccountJlTargets({
        account: accountResult,
        listTargetId: prepared.targetId,
        abortSignal: options.abortSignal,
      }, dependencies);
    }
  } catch (cause) {
    if (isAbortError(cause)) throw cause;
    if (cause && (cause.accountMainStateUntrusted === true || cause.accountSessionExpired === true)) {
      await throwAccountEndStateFailure(cause, {
        accountResult,
        snapshot,
        items,
        targetId: prepared.targetId,
        abortSignal: options.abortSignal,
      }, dependencies);
    }
    throw cause;
  }

  try {
    assertNotAborted(options.abortSignal);
    const accountNote = (accountResult && accountResult.matchedNote) || `账号${account}`;
    if (typeof dependencies.fetchAndCacheAlerts !== 'function') {
      throw new Error('首页提醒采集依赖未装配');
    }
    await dependencies.fetchAndCacheAlerts(account, accountNote, {
      abortSignal: options.abortSignal,
    });
    assertNotAborted(options.abortSignal);
  } catch(e) {
    if (isAbortError(e)) throw e;
    console.warn('[step14] fetchAndCacheAlerts 非致命错误:', e.message);
  }

  try {
    assertNotAborted(options.abortSignal);
    await assertFinalAccountShop(prepared.targetId, {
      account: accountResult,
      abortSignal: options.abortSignal,
    }, dependencies);
    assertNotAborted(options.abortSignal);
  } catch (cause) {
    if (isAbortError(cause)) throw cause;
    await throwAccountEndStateFailure(cause, {
      accountResult,
      snapshot,
      items,
      targetId: prepared.targetId,
      abortSignal: options.abortSignal,
    }, dependencies);
  }

  return {
    success: true,
    account: accountResult,
    listTargetId: prepared.targetId,
    initialTotalCount: prepared.list && prepared.list.totalCount,
    erpTargetId,
    snapshot,
    items,
    waitingRescanAbsences,
    cleanup,
    browserObservation,
  };
}

async function runCli(argv, options = {}) {
  const writeLine = options.writeLine || console.log;
  const args = Array.isArray(argv) ? argv.slice(2) : [];
  const disableAutoExecute = options.disableAutoExecute === true || args.includes('--disable-auto-execute');
  const accountNum = args.find(arg => arg && !String(arg).startsWith('--'));
  try {
    const result = await processSingleAccountFixedBatch(accountNum, {
      dependencies: options.dependencies,
      disableAutoExecute,
    });
    writeLine(JSON.stringify(result));
    return 0;
  } catch (error) {
    writeLine(JSON.stringify({ success: false, error: error.message, batch: error.batch || null }));
    return 1;
  }
}

if (require.main === module) {
  runCli(process.argv).then(code => process.exit(code));
}

module.exports = {
  assertAccountNum,
  clickPageOneLikeHuman,
  createWaitForPage,
  createRefreshList,
  createCircuitReader,
  createAutoExecutionGate,
  createReconcileWaitingRescanAbsences,
  locateWorkOrderOnFreshList,
  processOpenedDetail,
  processOpenedDetailAndPersist,
  processSingleAccountFixedBatch,
  closeAndVerifyDetailTarget,
  cleanupCurrentAccountJlTargets,
  assertClosableCurrentAccountDetailTarget,
  assertCurrentAccountListTarget,
  statusForProcessed,
  buildSimulationPayload,
  createEnsureQueueItem,
  createOfflineExchangeReminder,
  createBrowserSkipReminder,
  loadDefaultDependencies,
  resolveSharedReturnGroupForBatch,
  runCli,
  MAX_PAGES,
};
