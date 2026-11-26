'use strict';
/**
 * op-queue.js - 全局操作队列（串行化所有浏览器操作，防止 CDP 冲突）
 *
 * 所有涉及 Chrome 控制的操作（scan/collect/pipeline/reinfer/execute/open-ticket）
 * 必须通过 enqueue() 入队，由内部调度器严格串行执行。
 */

const { spawn } = require('child_process');
const path = require('path');
const db = require('./data');
const sse = require('./sse');
const { classifySessionFailure } = require('./account-session-status');
const { hasConfirmedReturn, REMIND_HOURS, RESCAN_INTERVAL_HOURS } = require('../constants');
const { extractShippedTrackings, createReminder } = require('../helpers');
const { expireStaleAlerts } = require('../jl/alerts');
const { getTicketPlatformStage } = require('../after-sales-platform-stage');
const { assertLatestSimulationForExecution, canEarlyRejectWarehouseReturn } = require('./simulation-execution-guard');
const { jinglingCircuit } = require('../wait');
const scanHud = require('./scan-hud');
const wanwuState = require('../../wanwu/state');
const { scanWanwu } = require('../../wanwu/scanner');
const {
  totalCount: totalWanwuCount,
  summarizeCounts: summarizeWanwuCounts,
  sendPendingReminder: sendWanwuPendingReminder,
  sendFailureReminder: sendWanwuFailureReminder,
} = require('../../wanwu/reminder');

const fs = require('fs');
const BASE = path.join(__dirname, '../..');
const SESSIONS_DIR = path.join(BASE, '../sessions');
const { assertAccountNum } = require('../../scripts/jl-steps/14-process-single-account-fixed-batch');

// ── 当前账号缓存（仅记录最近一次已由真实页面确认的账号，不作为身份判断依据）──
const SESSION_STATE_FILE = path.join(BASE, 'data/current-session.json');
function saveSessionState(num) {
  try { fs.writeFileSync(SESSION_STATE_FILE, JSON.stringify({ accountNum: num, at: Date.now() })); } catch {}
}
const ACCOUNT_STATUS_FILE = path.join(BASE, 'data/account-status.json');

function readAccountStatus() {
  try { return JSON.parse(fs.readFileSync(ACCOUNT_STATUS_FILE, 'utf8')); } catch(e) { return {}; }
}
function writeAccountStatus(status) {
  fs.writeFileSync(ACCOUNT_STATUS_FILE, JSON.stringify(status, null, 2));
}
function buildAccountAbnormalReminder(num, previous, current) {
  if (!['expired', 'error'].includes(current.status)) return null;
  if (previous.status === current.status && previous.error === current.error) return null;

  const label = current.note || `账号${num}`;
  const detail = current.error || (current.status === 'expired' ? '登录已失效' : '扫描异常');
  return `【售后异常】${label}：${detail}，请打开售后系统处理`;
}

function updateAccountStatus(num, patch) {
  const s = readAccountStatus();
  const prev = s[String(num)] || {};
  const merged = Object.assign({}, prev, patch);
  if ((patch.status === 'ok' && !patch.error) || patch.error === null) {
    delete merged.error;
  }
  s[String(num)] = merged;
  writeAccountStatus(s);
  sse.broadcast('accounts-update', readAccountStatus());

  // lastScan 表示本次确实执行过扫描或打开后台；单纯重读已有异常不重复提醒。
  if (patch.lastScan) {
    const title = buildAccountAbnormalReminder(num, prev, merged);
    if (title && !createReminder(title)) {
      log(`[预警] 店铺异常提醒事项创建失败: ${title}`);
    }
  }
}

function buildA1FixedBatchFailureStatus(op, error, now = () => new Date().toISOString()) {
  if (!op || op.type !== 'a1-fixed-batch' || !op.params || !op.params.accountNum) return null;
  if (error?.jinglingCircuitBlocked) return null;
  const message = ((error && error.message) || String(error || '未知错误')).slice(0, 200);
  return {
    accountNum: op.params.accountNum,
    patch: {
      status: classifySessionFailure(message),
      error: message,
      lastScan: now(),
      note: op.params.accountNote || `账号${op.params.accountNum}`,
    },
  };
}

let counter = 0;
const queue = [];
let running = null;
let lastCompleted = null;
let paused = false;
const trackedProcs = new Set();
let abortController = new AbortController();

const STOP_EVENT_FILE = path.join(BASE, 'data/emergency-stop.json');

function log(msg) { process.stdout.write(`[op-queue] ${msg}\n`); }

function createScanReminderState() {
  return { needsIntercept: false, needsCancelIntercept: false };
}

function getInterceptMark(tracking) {
  const intercept = db.hasIntercept(tracking);
  if (intercept) return intercept;
  const dismissed = db.readDismissed()[tracking];
  return dismissed && dismissed.type === 'intercept' && db.isDismissed(tracking) ? dismissed : null;
}

function updateScanReminderState(state, items, hasIntercept = () => null) {
  for (const item of items || []) {
    const decision = item && item.decision || {};
    const collectedData = item && item.collectedData || {};
    const warnings = decision.warnings || [];
    const trackings = extractShippedTrackings(collectedData);
    const hasNewIntercept = warnings.some(warning => warning.includes('拦截提醒') || warning.includes('退回提醒')) &&
      (trackings.length === 0 || trackings.some(tracking => !hasIntercept(tracking)));
    if (hasNewIntercept) state.needsIntercept = true;

    const needsCancel = decision.action === 'wait_archive' ||
      warnings.some(warning => warning.includes('取消快递拦截'));
    const hasMarkedIntercept = Boolean(collectedData.intercepted) ||
      trackings.some(tracking => Boolean(hasIntercept(tracking)));
    if (needsCancel && hasMarkedIntercept) state.needsCancelIntercept = true;
  }
  return state;
}

function sendScanSummaryReminders(state, sendReminder = createReminder) {
  const results = [];
  if (state.needsIntercept) {
    results.push(sendReminder('【售后待办】有快递需要拦截，请打开售后系统“快递行动”查看'));
  }
  if (state.needsCancelIntercept) {
    results.push(sendReminder('【售后待办】有已取消工单需要取消快递拦截，请打开售后系统查看'));
  }
  return results;
}

async function remindScheduledScanLoginFailure(op, erpTargetId, error) {
  if (op.label !== '定时扫描工单' || error.name === 'AbortError') return;
  assertNotAborted(op);
  const { ErpLoginError, checkLogin } = require('../erp/navigate');
  let captchaVisible = error.captchaVisible;
  if (!(error instanceof ErpLoginError)) {
    // 会话也可能在等待订单页控件时失效。只读确认可见登录界面，避免误报普通页面或连接故障。
    const state = await checkLogin(erpTargetId, 1500).catch(() => null);
    assertNotAborted(op);
    if (!state?.loginFormVisible && !state?.loginModalVisible) return;
    captchaVisible = state.captchaVisible;
  }
  const scheduled = new Date(op.params.scheduledAt || op.createdAt);
  const round = scheduled.toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  const instruction = captchaVisible ? '请手动填写验证码并登录快麦 ERP' : '请手动登录快麦 ERP';
  const sent = createReminder(`【售后异常】${round} 定时扫描因 ERP 登录失败中断，所有店铺均未扫描。${instruction}`);
  log(`[${op.id}] ${round} ERP 登录异常，Mac 提醒${sent ? '已发送' : '发送失败'}`);
}

function buildDeadlineSummaryReminder(queueItems, now = new Date()) {
  const nowMs = now instanceof Date ? now.getTime() : Number(now);
  const urgent = (queueItems || [])
    .map(item => ({ deadlineMs: item.deadlineAt ? Date.parse(item.deadlineAt) : NaN }))
    .filter(({ deadlineMs }) => Number.isFinite(deadlineMs) && deadlineMs > nowMs && deadlineMs - nowMs <= REMIND_HOURS * 3600000)
    .sort((a, b) => a.deadlineMs - b.deadlineMs);
  if (urgent.length === 0) return null;

  const earliestMs = urgent[0].deadlineMs;
  const totalMinutes = Math.max(1, Math.ceil((earliestMs - nowMs) / 60000));
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  const remaining = hours > 0
    ? `${hours}小时${minutes > 0 ? `${minutes}分` : ''}`
    : `${minutes}分钟`;
  const deadline = new Date(earliestMs);
  const pad = value => String(value).padStart(2, '0');
  const deadlineText = `${deadline.getFullYear()}-${pad(deadline.getMonth() + 1)}-${pad(deadline.getDate())} ${pad(deadline.getHours())}:${pad(deadline.getMinutes())}`;

  return `【售后待办】有工单即将超时，最早剩余${remaining}，截止${deadlineText}，请打开售后系统查看`;
}

// ── 公共 API ──────────────────────────────────────────────────────

function enqueue(type, label, params) {
  const op = {
    id: `op-${Date.now()}-${++counter}`,
    type, label,
    params: params || {},
    status: 'queued', result: null,
    createdAt: new Date().toISOString(),
    startedAt: null, doneAt: null,
  };
  queue.push(op);
  log(`入队 [${op.id}] ${label}`);
  broadcast();
  processNext();
  return op;
}

function cancel(id) {
  // 取消排队中的操作
  const idx = queue.findIndex(op => op.id === id && op.status === 'queued');
  if (idx !== -1) {
    queue.splice(idx, 1);
    log(`取消 [${id}]`);
    broadcast();
    return true;
  }
  // 取消正在运行的操作
  if (running && running.id === id) {
    abortController.abort();
    abortController = new AbortController();
    killAllTrackedProcs();
    log(`强制停止运行中操作 [${id}]`);
    broadcast();
    return true;
  }
  return false;
}

function getState() {
  return { running, queued: queue.filter(op => op.status === 'queued'), lastCompleted, paused };
}

// ── 子进程跟踪与清理 ──────────────────────────────────────────────

function killAllTrackedProcs() {
  if (trackedProcs.size === 0) return;
  const procs = [...trackedProcs];
  log(`正在终止 ${procs.length} 个子进程...`);

  // 第一轮：SIGTERM
  for (const proc of procs) {
    try { proc.kill('SIGTERM'); } catch(e) { /* 已退出 */ }
  }

  // 等待 2 秒让进程优雅退出
  const deadline = Date.now() + 2000;
  while (Date.now() < deadline) {
    const alive = procs.filter(p => { try { p.kill(0); return true; } catch(e) { return false; } });
    if (alive.length === 0) { log('所有子进程已退出'); trackedProcs.clear(); return; }
    // busy-wait 太浪费，用同步 sleep 在 Node 不现实，这里依赖短超时
    break;
  }

  // 第二轮到点：SIGKILL 强制
  let forceKilled = 0;
  for (const proc of procs) {
    try { proc.kill('SIGKILL'); forceKilled++; } catch(e) { /* 已退出 */ }
  }
  if (forceKilled > 0) log(`强制终止 ${forceKilled} 个未响应子进程`);
  trackedProcs.clear();
}

function emergencyStop() {
  paused = true;
  const interrupted = running ? { id: running.id, type: running.type, label: running.label, startedAt: running.startedAt } : null;
  const clearedCount = queue.filter(op => op.status === 'queued').length;

  // 清空排队中的操作
  for (let i = queue.length - 1; i >= 0; i--) {
    if (queue[i].status === 'queued') queue.splice(i, 1);
  }

  // 中断当前正在运行的异步操作
  abortController.abort();
  abortController = new AbortController();

  // 终止所有子进程并验证
  killAllTrackedProcs();

  // 写 stop 事件到磁盘，供 server 重启时识别
  writeStopEvent(interrupted, clearedCount);

  log(`紧急停止${interrupted ? '（中断: ' + interrupted.label + '）' : ''}，清除 ${clearedCount} 个排队操作`);
  broadcast();
}

function resume() {
  // 清除 stop 事件标记
  clearStopEvent();
  paused = false; abortController = new AbortController(); log('恢复'); broadcast(); processNext();
}

// ── Stop 事件持久化 ──────────────────────────────────────────────

function writeStopEvent(interrupted, clearedCount) {
  try {
    fs.writeFileSync(STOP_EVENT_FILE, JSON.stringify({
      stoppedAt: new Date().toISOString(),
      interrupted: interrupted || null,
      clearedCount,
      queueEmpty: queue.length === 0,
      runningCleared: running === null || running.status === 'cancelled',
    }, null, 2));
  } catch(e) { log(`写入 stop 事件失败: ${e.message}`); }
}

function clearStopEvent() {
  try { if (fs.existsSync(STOP_EVENT_FILE)) fs.unlinkSync(STOP_EVENT_FILE); } catch(e) {}
}

function readStopEvent() {
  try { return JSON.parse(fs.readFileSync(STOP_EVENT_FILE, 'utf8')); } catch { return null; }
}

// ── Stop 后验证（供 routes 调用，返回验证结果给前端）──────────────

function verifyStopState() {
  const aliveProcs = [];
  // 检查是否有未退出的子进程（通过 pid 检测）
  for (const proc of trackedProcs) {
    try { proc.kill(0); aliveProcs.push(proc.pid); } catch(e) { /* 已退出 */ }
  }
  return {
    queueEmpty: queue.length === 0,
    runningCleared: !running || running.status === 'cancelled',
    aliveProcs: aliveProcs.length > 0 ? aliveProcs : null,
    paused,
    stopRequested: Boolean(paused && running && running._abortSignal && running._abortSignal.aborted),
    allClean: queue.length === 0 && (!running || running.status === 'cancelled') && aliveProcs.length === 0,
  };
}
function isPaused() { return paused; }
function isRunning() { return !!running; }

// ── 内部调度 ──────────────────────────────────────────────────────

function broadcast() { sse.broadcast('op-queue-update', getState()); }

function updateScanHud(op, patch) {
  const sessionId = op && op._scanHudSessionId;
  if (!sessionId) return false;
  try {
    return scanHud.updateSession(sessionId, patch);
  } catch (e) {
    log(`[scan-hud] 状态更新失败: ${e.message}`);
    return false;
  }
}

function finishScanHud(op, outcome, payload = {}) {
  try {
    const sessionId = op && op._scanHudSessionId;
    if (!sessionId) return;
    const result = payload.result || {};
    const error = payload.error;
    const accountErrors = Number(result.accountErrors || 0);
    const processedTickets = Number(result.processedTickets || 0);
    const scanned = Number(result.scanned || 0);

    if (op && op.type === 'wanwu-scan') {
      if (outcome === 'cancelled') {
        scanHud.finishSession(sessionId, {
          phase: 'cancelled',
          status: '万物扫描已停止',
          error: null,
          summary: '未完成本轮读取',
        });
        return;
      }
      if (outcome === 'error') {
        scanHud.finishSession(sessionId, {
          phase: 'error',
          status: '万物扫描异常结束',
          error: error ? String(error.message || error).slice(0, 160) : '未知异常',
          summary: '请根据提醒检查后台',
        });
        return;
      }
      scanHud.finishSession(sessionId, {
        phase: 'done',
        status: result.total > 0 ? `万物扫描完成：发现 ${result.total} 条待办` : '万物扫描完成：无待办',
        detail: result.total > 0 ? '已创建一条汇总提醒。' : '本轮无需人工处理。',
        summary: result.summary || '无待办',
      });
      return;
    }

    if (outcome === 'cancelled') {
      scanHud.finishSession(sessionId, {
        phase: 'cancelled',
        status: '本轮自动扫描已停止',
        error: error ? String(error.message || error).slice(0, 160) : null,
      });
      return;
    }

    if (outcome === 'error') {
      scanHud.finishSession(sessionId, {
        phase: 'error',
        status: '本轮自动扫描因异常结束',
        error: error ? String(error.message || error).slice(0, 160) : '未知异常',
      });
      return;
    }

    scanHud.finishSession(sessionId, {
      phase: accountErrors > 0 ? 'completed_with_errors' : 'done',
      status: accountErrors > 0
        ? `扫描完成，${accountErrors} 个店铺出现异常`
        : '本轮工单自动扫描已完成',
      shopIndex: scanned,
      shopTotal: scanned,
      remainingShops: 0,
      processedTickets,
      accountErrors,
      error: null,
    });
  } catch (e) {
    log(`[scan-hud] 状态窗收尾失败: ${e.message}`);
  }
}

function processNext() {
  if (running || paused) return;
  const next = queue.find(op => op.status === 'queued');
  if (!next) return;
  next.status = 'running'; next.startedAt = new Date().toISOString(); running = next;
  next._abortSignal = abortController.signal;
  log(`开始 [${next.id}] ${next.label}`); broadcast();
  executeOp(next).then(result => {
    next.status = 'done'; next.result = result; next.doneAt = new Date().toISOString();
    finishScanHud(next, 'done', { result });
    log(`完成 [${next.id}] ${next.label}`);
  }).catch(e => {
    if (e.name === 'AbortError' || (e.message || '').includes('操作已被用户停止')) {
      next.status = 'cancelled'; next.result = { error: '操作已被用户停止' }; next.doneAt = new Date().toISOString();
      finishScanHud(next, 'cancelled', { error: e });
      log(`已停止 [${next.id}] ${next.label}`);
    } else {
      next.status = 'error'; next.result = { error: e.message }; next.doneAt = new Date().toISOString();
      finishScanHud(next, 'error', { error: e });
      if (!e.jinglingCircuitBlocked && next.type === 'execute' && next.params && next.params.simId) {
        try { db.updateSimulation(next.params.simId, { executeError: e.message }); } catch {}
      }
      const accountFailure = buildA1FixedBatchFailureStatus(next, e);
      if (accountFailure) {
        try {
          updateAccountStatus(accountFailure.accountNum, accountFailure.patch);
        } catch (statusError) {
          log(`预警 [${next.id}] 账号异常状态写入失败: ${statusError.message}`);
        }
      }
      log(`失败 [${next.id}] ${next.label}: ${e.message}`);
    }
  }).finally(() => {
    running = null; lastCompleted = next;
    const idx = queue.indexOf(next); if (idx !== -1) queue.splice(idx, 1);
    broadcast(); processNext();
  });
}

// ── 中断检查 ──────────────────────────────────────────────────────

function assertNotAborted(op) {
  if (op._abortSignal && op._abortSignal.aborted) {
    const err = new Error('操作已被用户停止');
    err.name = 'AbortError';
    throw err;
  }
}

function waitForAbortableDelay(ms, op) {
  assertNotAborted(op);
  const signal = op && op._abortSignal;
  if (!signal) return new Promise(resolve => setTimeout(resolve, ms));
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', onAbort);
      const error = new Error('操作已被用户停止');
      error.name = 'AbortError';
      reject(error);
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

function isJlPageTarget(target) {
  if (!target || target.type !== 'page' || !target.url) return false;
  try {
    return new URL(target.url).hostname.replace(/^\./, '').endsWith('jlsupp.com');
  } catch {
    return false;
  }
}

function targetIdOf(target) {
  return target && (target.id || target.targetId) || null;
}

async function isolateUntrustedJlTarget(targetId, op, dependencies = {}) {
  const cdp = dependencies.cdp || require('../cdp');
  const wait = dependencies.wait || (ms => waitForAbortableDelay(ms, op));
  assertNotAborted(op);
  const before = await cdp.getTargets();
  assertNotAborted(op);
  const target = (before || []).find(item => targetIdOf(item) === targetId);

  if (target) {
    assertNotAborted(op);
    await cdp.closeTarget(targetId);
    assertNotAborted(op);
    await wait(300);
  }

  const afterClose = await cdp.getTargets();
  assertNotAborted(op);
  const knownTargetStillPresent = targetId
    ? (afterClose || []).some(item => targetIdOf(item) === targetId)
    : false;
  if (knownTargetStillPresent) {
    throw new Error(`异常账号隔离失败：目标 tab 关闭后仍存在: ${targetId}`);
  }
  const remaining = (afterClose || []).filter(isJlPageTarget);
  if (remaining.length > 0) {
    throw new Error(`异常账号隔离失败：关闭后仍有鲸灵 tab: ${remaining.map(targetIdOf).filter(Boolean).join(', ')}`);
  }

  await wait(5000);

  const afterQuiet = await cdp.getTargets();
  assertNotAborted(op);
  const knownTargetReappeared = targetId
    ? (afterQuiet || []).some(item => targetIdOf(item) === targetId)
    : false;
  if (knownTargetReappeared) {
    throw new Error(`异常账号隔离失败：5秒观察期后目标 tab 仍存在: ${targetId}`);
  }
  const reappeared = (afterQuiet || []).filter(isJlPageTarget);
  if (reappeared.length > 0) {
    throw new Error(`异常账号隔离失败：5秒观察期内鲸灵 tab 再次出现: ${reappeared.map(targetIdOf).filter(Boolean).join(', ')}`);
  }

  return { isolated: true, quietMs: 5000 };
}

// ── 执行分派 ──────────────────────────────────────────────────────

const JINGLING_OPERATIONS = new Set(['scan', 'open-account', 'reinfer', 'reprocess-one', 'execute', 'open-ticket', 'a1-fixed-batch']);

async function executeOp(op) {
  if (JINGLING_OPERATIONS.has(op.type)) {
    assertNotAborted(op);
    const circuit = jinglingCircuit.read();
    if (circuit?.tripped) {
      const error = new Error(`风控熔断中: ${circuit.reason || '未知原因'}`);
      error.jinglingCircuitBlocked = true;
      throw error;
    }
  }
  switch (op.type) {
    case 'scan':           return execScan(op);
    case 'wanwu-scan':     return execWanwuScan(op);
    case 'scan-finalize':  return execScanFinalize(op);
    case 'open-account':   return execOpenAccount(op);
    case 'reinfer':        return execReinfer(op);
    case 'reprocess-one':  return execReprocessOne(op);
    case 'execute':        return execExecute(op);
    case 'open-ticket':    return execOpenTicket(op);
    case 'return-inbound': return execReturnInbound(op);
    case 'a1-fixed-batch': return execA1FixedBatch(op);
  }
}

// ── 各类操作实现 ──────────────────────────────────────────────────

function wanwuErrorMessage(error, stopped) {
  if (stopped) return '扫描已停止';
  const message = String(error && error.message || error || '扫描异常');
  if (message.includes('登录')) return '登录异常';
  if (message.includes('风控') || message.includes('captcha')) return '风控异常';
  if (message.includes('标签页')) return '标签页异常';
  return '扫描异常';
}

async function execWanwuScan(op) {
  const previous = wanwuState.readState();
  const lastAttemptAt = new Date().toISOString();
  let current = wanwuState.writeState({
    ...previous,
    status: 'scanning',
    message: '扫描中',
    lastAttemptAt,
    error: null,
  });
  sse.broadcast('wanwu-status', current);

  try {
    const hud = scanHud.createSession({
      mode: 'wanwu',
      countdownSeconds: 10,
      title: '万物定时扫描',
      detail: '请暂存当前工作，并暂时停止鼠标键盘操作。',
    });
    op._scanHudSessionId = hud.sessionId;
    log('万物定时扫描状态窗已启动，10 秒后开始浏览器操作');
  } catch (error) {
    log(`[scan-hud] 万物状态窗启动失败: ${error.message}`);
  }

  await waitForAbortableDelay(10000, op);
  assertNotAborted(op);
  updateScanHud(op, {
    phase: 'running',
    status: '正在打开棒棒糖后台管理',
    detail: '本轮只读取待办数字，完成后自动关闭标签页。',
    progress: 0.15,
  });

  try {
    const result = await scanWanwu({
      assertNotAborted: () => assertNotAborted(op),
      onStage: stage => {
        const stageMap = {
          opening: { status: '正在打开棒棒糖后台管理', detail: '正在等待页面和浏览器自动填充。', progress: 0.2 },
          login: { status: '正在登录万物后台', detail: '只点击一次“登陆”，正在等待首页就绪。', progress: 0.4 },
          reading: { status: '正在读取万物待办', detail: '两次读取间隔 3 秒，结果一致后才确认。', progress: 0.7 },
          closing: { status: '正在关闭万物标签页', detail: '正在核对本次扫描没有留下标签页。', progress: 0.9 },
        };
        if (stageMap[stage]) updateScanHud(op, { phase: 'running', ...stageMap[stage] });
      },
    });
    const total = totalWanwuCount(result.counts);
    const summary = summarizeWanwuCounts(result.counts);
    const shortSummary = summarizeWanwuCounts(result.counts, { limit: 2 });
    current = wanwuState.writeState({
      status: total > 0 ? 'attention' : 'ok',
      message: total > 0 ? shortSummary : '无待办',
      counts: result.counts,
      total,
      summary,
      shortSummary,
      lastAttemptAt,
      lastSuccessAt: result.checkedAt,
      error: null,
    });
    sse.broadcast('wanwu-status', current);
    if (total > 0 && !sendWanwuPendingReminder(result.counts)) {
      log('[预警] 万物待办提醒事项创建失败');
    }
    return { ok: true, total, summary, counts: result.counts, loggedInDuringScan: result.loggedInDuringScan };
  } catch (error) {
    const stopped = error && (error.name === 'AbortError' || String(error.message || '').includes('操作已被用户停止'));
    current = wanwuState.writeState({
      ...wanwuState.readState(),
      status: 'error',
      message: wanwuErrorMessage(error, stopped),
      lastAttemptAt,
      error: String(error && error.message || error).slice(0, 200),
    });
    sse.broadcast('wanwu-status', current);
    if (!stopped && !sendWanwuFailureReminder(error)) {
      log('[预警] 万物异常提醒事项创建失败');
    }
    throw error;
  }
}

// ── 退货入库 ──────────────────────────────────────────────────────

async function execReturnInbound(op) {
  const { processOne, findErpTarget } = require('../../../return-inbound/lib/workflow');
  const { erpNav } = require('../../../return-inbound/lib/navigate');
  const trackingNumbers = op.params.trackingNumbers;
  const total = trackingNumbers.length;

  // targetId 一次获取，整批复用
  let targetId;
  try {
    targetId = await findErpTarget();
  } catch(e) {
    sse.broadcast('ri-error', { error: e.message });
    throw e;
  }

  // 导航到售后工单新版
  const navResult = await erpNav(targetId, '售后工单新版');
  if (!navResult.success) {
    const err = 'ERP导航失败: ' + navResult.error;
    sse.broadcast('ri-error', { error: err });
    throw new Error(err);
  }

  const results = []; // 严格保持输入顺序

  for (let i = 0; i < total; i++) {
    assertNotAborted(op);
    const tracking = trackingNumbers[i];

    // 阶段1: 广播"正在处理"
    sse.broadcast('ri-progress', { total, done: i, current: tracking, phase: 'processing' });

    let status;
    try {
      status = await processOne(targetId, tracking);
    } catch(e) {
      status = '错误:' + e.message;
    }
    results.push({ tracking, status });

    // 阶段2: 广播"已完成本条"（只传 lastResult，不传全量）
    sse.broadcast('ri-progress', {
      total,
      done: i + 1,
      current: tracking,
      phase: 'completed',
      lastResult: { tracking, status },
    });
  }

  // 最终一次性传全量（按输入顺序）
  sse.broadcast('ri-done', { results });
  return { results };
}

function spawnAsync(cmd, args, opts) {
  return new Promise((resolve, reject) => {
    let stdout = '';
    const proc = spawn(cmd, args, { ...opts, stdio: ['ignore', 'pipe', 'inherit'] });
    trackedProcs.add(proc);
    proc.stdout.on('data', d => { stdout += d; });
    proc.on('close', code => { trackedProcs.delete(proc); resolve({ code, stdout }); });
    proc.on('error', err => { trackedProcs.delete(proc); reject(err); });
  });
}

// [removed-2026-06-16] 删除 execCheckSession：刷新状态全链路的一环（多账号连续注入检测=风控红线）。
// 配套删除 routes.js POST /accounts/refresh-status 与前端"刷新状态"按钮。

async function execOpenAccount(op) {
  assertNotAborted(op);
  const { accountNum, accountNote } = op.params;
  // 直接调用 openAccountFlow，与 execExecute/execReprocessOne 共用同一安全链路（2026-07-01 模块化）
  const { openAccountFlow } = require('../jl/open-account-flow');
  const out = await Promise.race([
    openAccountFlow(String(accountNum), { abortSignal: op._abortSignal }),
    new Promise((_, reject) => setTimeout(() => reject(new Error('打开账号超时（90s）')), 90000)),
  ]);
  if (!out || !out.success) {
    const msg = ((out && out.error) || '未知错误').slice(0, 200);
    const status = classifySessionFailure(msg);
    updateAccountStatus(accountNum, {
      status,
      lastScan: new Date().toISOString(),
      error: msg,
      note: accountNote,
    });
    throw new Error(msg);
  }
  saveSessionState(accountNum);
  updateAccountStatus(accountNum, {
    status: 'ok',
    lastScan: new Date().toISOString(),
    error: null,
    note: accountNote,
  });
  return { accountNum, status: 'ok', action: out.action };
}

async function execA1FixedBatch(op) {
  assertNotAborted(op);
  const { processSingleAccountFixedBatch } = require('../../scripts/jl-steps/14-process-single-account-fixed-batch');
  const { accountNum, accountNote } = op.params;
  const note = accountNote || `账号${accountNum}`;
  return processSingleAccountFixedBatch(String(accountNum), {
    thresholdHours: 48,
    abortSignal: op._abortSignal,
    onTicketProgress: (item) => {
      sse.broadcast('ticket-progress', {
        accountNum: String(accountNum),
        note,
        workOrderNum: item.workOrderNum,
        status: item.status,
      });
    },
  });
}


// ── 巡检收尾 ─────────────────────────────────────────────────────

async function execScanFinalize(op) {
  assertNotAborted(op);
  const fs = require('fs');
  const SCAN_STATUS_FILE = path.join(BASE, 'data/scan-status.json');
  try {
    fs.writeFileSync(SCAN_STATUS_FILE, JSON.stringify({
      scanning: false, lastScanAt: new Date().toISOString(), lastResult: null,
    }));
  } catch(e) {}

  await cleanReturnedIntercepts();
  assertNotAborted(op);

  // pending/collected/simulated：无条件重置为 pending
  const allLive = (db.readQueue().items || []).filter(i =>
    ['pending', 'collected', 'simulated'].includes(i.status) && i.mode === 'live'
  );
  for (const item of allLive) {
    if (item.status !== 'pending') db.updateQueueItem(item.id, { status: 'pending' });
  }

  // waiting：节流重置——距上次推理 ≥ RESCAN_INTERVAL_HOURS 才允许
  const waitingItems = (db.readQueue().items || []).filter(i =>
    i.status === 'waiting' && i.mode === 'live'
  );
  let waitingResetCount = 0;
  for (const item of waitingItems) {
    const allSims = db.readSimulations();
    const latestSim = [...allSims].reverse().find(s => s.queueItemId === item.id);
    const lastInferAt = latestSim?.decision?.inferredAt;
    const anchor = lastInferAt || item.collectDoneAt;
    if (!anchor) {
      db.updateQueueItem(item.id, { status: 'pending' });
      waitingResetCount++;
      continue;
    }
    const hoursSince = (Date.now() - new Date(anchor).getTime()) / 3600000;
    if (hoursSince >= RESCAN_INTERVAL_HOURS) {
      db.updateQueueItem(item.id, { status: 'pending' });
      waitingResetCount++;
    }
  }
  if (waitingResetCount) log(`waiting 节流重置: ${waitingResetCount}/${waitingItems.length}`);
  if (allLive.length) sse.broadcast('queue-update', { resetCount: allLive.length });

  const pending = (db.readQueue().items || []).filter(i =>
    i.status === 'pending' && i.mode === 'live'
  );
  // 按账号排序，同账号工单连续处理，减少注入切换次数
  pending.sort((a, b) => (a.accountNum || 0) - (b.accountNum || 0));
  assertNotAborted(op);
  for (const item of pending) {
    const label = `${item.accountNote || '账号' + item.accountNum} | ${item.workOrderNum}`;
    enqueue('reprocess-one', label, { queueItemId: item.id });
  }
  log(`巡检收尾：入队 ${pending.length} 条工单推理（已按账号排序）`);
  return { done: true, pipelineCount: pending.length };
}

async function execScan(op) {
  const { accounts: specifiedAccounts = [] } = op.params;
  const scanReminderState = createScanReminderState();

  if (op.label === '定时扫描工单') {
    try {
      const hud = scanHud.createSession({ countdownSeconds: 10 });
      op._scanHudSessionId = hud.sessionId;
      log('定时扫描状态窗已启动，10 秒后开始浏览器操作');
    } catch (e) {
      log(`[scan-hud] 状态窗启动失败: ${e.message}`);
    }
    await waitForAbortableDelay(10000, op);
    assertNotAborted(op);
    updateScanHud(op, {
      phase: 'running',
      status: '正在准备自动扫描',
      detail: '即将开始操作鲸灵和快麦 ERP。',
    });
  }

  const ACCOUNTS_FILE = path.join(SESSIONS_DIR, 'accounts.json');
  let accountsConfig = {};
  try { accountsConfig = JSON.parse(fs.readFileSync(ACCOUNTS_FILE, 'utf8')); } catch(e) {}
  const statusMap = readAccountStatus();

  let numsToScan = Object.keys(accountsConfig)
    .map(Number)
    .filter(n => {
      const statusOk = (statusMap[String(n)] || {}).status === 'ok';
      const scanOn = accountsConfig[String(n)]?.scanEnabled !== false;
      return statusOk && scanOn;
    })
    .sort((a, b) => a - b);
  if (specifiedAccounts.length > 0) {
    const specified = new Set(specifiedAccounts.map(Number));
    numsToScan = numsToScan.filter(n => specified.has(n));
  }

  const { processSingleAccountFixedBatch } = require('../../scripts/jl-steps/14-process-single-account-fixed-batch');
  const total = numsToScan.length;
  let accountErrors = 0;
  const processedTicketKeys = new Set();

  updateScanHud(op, {
    phase: 'running',
    status: total > 0 ? '正在刷新快麦 ERP' : '没有需要扫描的店铺',
    detail: total > 0 ? '扫描开始前正在校验 ERP 页面状态。' : '本轮没有启用且登录正常的店铺。',
    shopIndex: 0,
    shopTotal: total,
    remainingShops: total,
    shopName: null,
    ticketIndex: 0,
    ticketTotal: 0,
    workOrderNum: null,
    processedTickets: 0,
    accountErrors: 0,
  });

  // ERP 的隐性异常无法仅靠 DOM 提前识别：页面和控件可能看似正常，但查询链路已失效。
  // 因此整轮扫描开始前无条件刷新一次；后续检查只证明登录和基础控件已重新挂载。
  // 刷新失败则整轮 fail-fast，避免每个账号/工单重复产生同一批不可信采集结果。
  if (total > 0) {
    assertNotAborted(op);
    const { resolveUniqueErpTargetId } = require('../jl/target-aware-collector');
    const { prepareErpOrderPage } = require('../erp/search');
    const erpTargetId = await resolveUniqueErpTargetId({ getTargets: require('../cdp').getTargets }, null);
    try {
      await prepareErpOrderPage(erpTargetId, { forceReload: true });
    } catch (error) {
      await remindScheduledScanLoginFailure(op, erpTargetId, error);
      throw error;
    }
    assertNotAborted(op);
    log('定时扫描前 ERP 已刷新，登录和订单页基础控件检查通过');
  }

  // 发 init 事件，前端初始化进度面板
  sse.broadcast('scan-progress', {
    type: 'init',
    accounts: numsToScan.map(n => ({
      num: n,
      note: (accountsConfig[String(n)] || {}).note || (accountsConfig[String(n)] || {}).name || `账号${n}`,
      status: 'pending',
    })),
  });

  for (let i = 0; i < total; i++) {
    assertNotAborted(op);
    const num = numsToScan[i];
    const cfg = accountsConfig[String(num)] || {};
    const note = cfg.note || cfg.name || `账号${num}`;
    const ticketOrder = [];
    const ticketIndexByWorkOrder = new Map();
    let activeWorkOrderNum = null;

    updateScanHud(op, {
      phase: 'running',
      status: `正在切换到 ${note} 店铺`,
      detail: '正在打开店铺并读取 48 小时待处理工单清单。',
      shopIndex: i + 1,
      shopTotal: total,
      remainingShops: total - i - 1,
      shopName: note,
      ticketIndex: 0,
      ticketTotal: 0,
      workOrderNum: null,
      processedTickets: processedTicketKeys.size,
      accountErrors,
      error: null,
    });

    sse.broadcast('scan-progress', { type: 'start', num, note, current: i + 1, total });
    try {
      const result = await processSingleAccountFixedBatch(String(num), {
        thresholdHours: 48,
        abortSignal: op._abortSignal,
        onTicketProgress: (item) => {
          sse.broadcast('ticket-progress', {
            accountNum: String(num),
            note,
            workOrderNum: item.workOrderNum,
            status: item.status,
          });

          const workOrderNum = item && item.workOrderNum ? String(item.workOrderNum) : '';
          if (!workOrderNum) return;

          if (item.status === 'pending' && !ticketIndexByWorkOrder.has(workOrderNum)) {
            ticketOrder.push(workOrderNum);
            ticketIndexByWorkOrder.set(workOrderNum, ticketOrder.length);
            return;
          }

          if (item.status === 'processing') {
            if (!ticketIndexByWorkOrder.has(workOrderNum)) {
              ticketOrder.push(workOrderNum);
              ticketIndexByWorkOrder.set(workOrderNum, ticketOrder.length);
            }
            activeWorkOrderNum = workOrderNum;
            processedTicketKeys.add(`${num}:${workOrderNum}`);
            updateScanHud(op, {
              status: `正在处理 ${note} 店铺工单`,
              detail: '正在读取工单、查询 ERP 并判断处理方式。',
              shopIndex: i + 1,
              shopTotal: total,
              remainingShops: total - i - 1,
              shopName: note,
              ticketIndex: ticketIndexByWorkOrder.get(workOrderNum),
              ticketTotal: ticketOrder.length,
              workOrderNum,
              processedTickets: processedTicketKeys.size,
              accountErrors,
              error: null,
            });
            return;
          }

          if (workOrderNum === activeWorkOrderNum && ticketIndexByWorkOrder.has(workOrderNum)) {
            const statusText = item.status === 'failed'
              ? '当前工单处理异常'
              : item.status === 'waiting'
                ? '当前工单等待后续重查'
                : item.status === 'auto_executed'
                  ? '当前工单已自动处理'
                  : '当前工单处理完成';
            updateScanHud(op, {
              status: statusText,
              ticketIndex: ticketIndexByWorkOrder.get(workOrderNum),
              ticketTotal: ticketOrder.length,
              workOrderNum,
              processedTickets: processedTicketKeys.size,
              accountErrors,
              error: item.error ? String(item.error).slice(0, 160) : null,
            });
          }
        },
      });
      updateScanReminderState(scanReminderState, result && result.items, getInterceptMark);
      const count = (result && result.items ? result.items.length : 0);
      updateAccountStatus(num, { status: 'ok', lastScan: new Date().toISOString(), note });
      sse.broadcast('scan-progress', { type: 'done', num, note, count });
      updateScanHud(op, {
        status: `${note} 店铺处理完成`,
        detail: i < total - 1 ? '10 秒后切换下一个店铺。' : '正在完成本轮扫描汇总。',
        shopIndex: i + 1,
        shopTotal: total,
        remainingShops: total - i - 1,
        shopName: note,
        ticketIndex: ticketOrder.length,
        ticketTotal: ticketOrder.length,
        workOrderNum: null,
        processedTickets: processedTicketKeys.size,
        accountErrors,
        error: null,
      });
    } catch(e) {
      if (e.name === 'AbortError' || (e.message || '').includes('操作已被用户停止')) {
        updateScanHud(op, {
          status: '正在停止自动扫描',
          detail: '已收到停止指令，正在结束当前扫描。',
          error: null,
        });
        throw e;
      }
      accountErrors++;
      updateScanReminderState(scanReminderState, e.batch && e.batch.items, getInterceptMark);
      const isExpired = /登录已失效|login|sso|鲸灵标签页未找到/.test(e.message || '');
      updateAccountStatus(num, {
        status: isExpired ? 'expired' : 'error',
        error: (e.message || '').slice(0, 200),
        lastScan: new Date().toISOString(),
        note,
      });
      sse.broadcast('scan-progress', { type: 'error', num, note, error: (e.message || '').slice(0, 100) });
      const accountStateUntrusted = Boolean(e && e.accountStateUntrusted === true);
      const loginStateUnsettledAfterInjection = (e.message || '').startsWith(
        '打开账号失败: 注入后页面状态异常：页面长时间未形成可信登录态：'
      );
      let detail = i < total - 1 ? '已记录异常，10 秒后继续下一个店铺。' : '已记录异常，正在完成本轮扫描汇总。';
      if (accountStateUntrusted) {
        detail = '账号结束校验失败，正在隔离当前鲸灵页面并停止本轮扫描。';
      } else if (loginStateUnsettledAfterInjection) {
        detail = '注入后迟迟未确认登录态，本轮扫描停止，后续店铺不再扫描。';
      }
      updateScanHud(op, {
        status: `${note} 店铺处理异常`,
        detail,
        shopIndex: i + 1,
        shopTotal: total,
        remainingShops: total - i - 1,
        shopName: note,
        processedTickets: processedTicketKeys.size,
        accountErrors,
        error: String(e.message || '未知异常').slice(0, 160),
      });
      console.error(`[execScan] 账号${num} 失败:`, e.message);

      if (e.browserRiskSignal) throw e;
      if (accountStateUntrusted) {
        try {
          await isolateUntrustedJlTarget(e.jlTargetId, op);
          log(`账号${num} 结束店铺状态不可信：鲸灵 tab 已关闭并完成 5 秒无 tab 隔离，本轮扫描停止`);
        } catch (isolationError) {
          if (isolationError && isolationError.name === 'AbortError') throw isolationError;
          e.message = `${e.message}；${isolationError.message || isolationError}`;
          log(`账号${num} 异常隔离失败：${isolationError.message || isolationError}`);
        }
        throw e;
      }
      if (loginStateUnsettledAfterInjection) throw e;
    }

    // 风控红线：账号之间间隔 ≥10s
    if (i < total - 1) {
      await waitForAbortableDelay(10000, op);
    }
  }

  updateScanHud(op, {
    status: '正在完成本轮扫描汇总',
    detail: accountErrors > 0 ? `本轮有 ${accountErrors} 个店铺出现异常。` : '所有店铺扫描步骤已结束。',
    shopIndex: total,
    shopTotal: total,
    remainingShops: 0,
    shopName: null,
    ticketIndex: 0,
    ticketTotal: 0,
    workOrderNum: null,
    processedTickets: processedTicketKeys.size,
    accountErrors,
    error: null,
  });

  const summaryReminderResults = sendScanSummaryReminders(scanReminderState);
  if (summaryReminderResults.some(result => !result)) {
    log('[预警] 扫描汇总提醒事项创建失败');
  }

  // 到期预警：同一扫描批次只按最早截止工单创建一条汇总提醒
  const queueItems = (db.readQueue().items || []).filter(i =>
    i.mode === 'live' && !['done', 'auto_executed', 'auto_executing'].includes(i.status)
  );
  const deadlineReminder = buildDeadlineSummaryReminder(queueItems);
  if (deadlineReminder && !createReminder(deadlineReminder)) {
    log(`[预警] 到期提醒事项创建失败: ${deadlineReminder}`);
  }

  sse.broadcast('accounts-update', readAccountStatus());

  // 扫描完成后清过期的平台提醒（未扫描账号超过 24h → 清空）
  expireStaleAlerts(numsToScan);

  return {
    ok: true,
    scanned: total,
    accountErrors,
    processedTickets: processedTicketKeys.size,
  };
}

// ── 拦截记录清理 ─────────────────────────────────────────────────

async function cleanReturnedIntercepts() {
  const map = db.readIntercepts();
  const trackings = Object.keys(map);
  if (!trackings.length) return;

  let cleaned = 0;
  for (const tracking of trackings) {
    const rec = map[tracking];
    const age = Date.now() - new Date(rec.executedAt).getTime();
    if (age > db.INTERCEPT_TTL_MS) { db.removeIntercept(tracking); log(`[intercept-clean] ${tracking} 超7天过期，已清除`); cleaned++; }
  }

  const { getTargetIds } = require('../targets');
  const { erpSearch } = require('../erp/search');
  let erpId;
  try { const ids = await getTargetIds(); erpId = ids.erpId; }
  catch(e) { log(`[intercept-clean] 无法获取 ERP target: ${e.message}`); if (cleaned > 0) log(`[intercept-clean] 共清除 ${cleaned} 条过期记录`); return; }

  const remaining = Object.keys(db.readIntercepts());
  for (const tracking of remaining) {
    try {
      const res = await erpSearch(erpId, tracking, { validatePlatformOrderId: false });
      if (!res.success) { log(`[intercept-clean] ERP 查 ${tracking} 失败: ${res.error}`); continue; }
      const rows = res.data && res.data.rows && res.data.rows.rows || [];
      const hasReturned = rows.some(r => hasConfirmedReturn(r.textSnippet));
      if (hasReturned) { db.removeIntercept(tracking); log(`[intercept-clean] ${tracking} ERP显示已退回，已清除`); cleaned++; }
      else log(`[intercept-clean] ${tracking} 未退回，保留`);
    } catch(e) { log(`[intercept-clean] 查询 ${tracking} 异常: ${e.message}`); }
  }
  if (cleaned > 0) log(`[intercept-clean] 共清除 ${cleaned} 条拦截记录`);
  else log(`[intercept-clean] 检查完毕，无需清除`);
}

async function execReinfer(op) {
  assertNotAborted(op);
  const { simId, hint = '' } = op.params;
  const sim = db.getSimulation(simId);
  if (!sim) throw new Error('simulation 未找到: ' + simId);
  // 将用户输入的评价指令写入 queue item，同时清除旧 pipeline 残留的自动 hint
  db.updateQueueItem(sim.queueItemId, { hint: hint || null });
  // 复用 execReprocessOne 的完整 A1 安全链路（openAccountFlow → 定位 → 点击 → 采集 → 推理）
  return execReprocessOne({ params: { queueItemId: sim.queueItemId }, _abortSignal: op._abortSignal });
}

async function processRecheckedOpenedDetail(context, options = {}) {
  const step14 = options.step14 || require('../../scripts/jl-steps/14-process-single-account-fixed-batch');
  const dependencies = options.dependencies || step14.loadDefaultDependencies();
  return step14.processOpenedDetailAndPersist(context, dependencies, { source: 'reprocess' });
}

async function execReprocessOne(op) {
  const { queueItemId } = op.params;

  const queueItem = (db.readQueue().items || []).find(i => i.id === queueItemId);
  if (!queueItem) throw new Error('未找到队列项');
  if (['auto_executed', 'done'].includes(queueItem.status)) {
    return { skipped: true, reason: '已执行完成，跳过重新采集' };
  }

  const accountNum = assertAccountNum(queueItem.accountNum);

  const cdp = require('../cdp');
  const { openAccountFlow } = require('../jl/open-account-flow');
  const { sleep, waitFor } = require('../wait');

  // ── Step 1: 安全打开账号 ──────────────────────────────────────────
  const accountResult = await openAccountFlow(accountNum, { abortSignal: op._abortSignal });
  if (!accountResult || !accountResult.success) {
    throw new Error(`打开账号失败: ${(accountResult && accountResult.error) || '未知错误'}`);
  }
  saveSessionState(accountNum);
  const listTargetId = accountResult.targetId;
  assertNotAborted(op);

  // ── Step 2: 导航到售后列表页并排序（不读全量列表，只做页面准备）───
  const step11 = require('../../scripts/jl-steps/11-prepare-after-sale-list');

  assertNotAborted(op);
  await cdp.navigate(listTargetId, 'https://scrm.jlsupp.com/micro-customer/business/after-sale-list');
  assertNotAborted(op);
  await waitForAbortableDelay(step11.AFTER_NAVIGATION_WAIT_MS, op);
  await step11.assertAfterSaleListReady(listTargetId, {
    abortSignal: op._abortSignal,
    sleep: ms => waitForAbortableDelay(ms, op),
  });
  const { selectOverdueSort } = require('../../scripts/jl-steps/09-select-overdue-sort');
  await selectOverdueSort({ targetId: listTargetId, abortSignal: op._abortSignal });
  await waitForAbortableDelay(step11.AFTER_SORT_WAIT_MS, op);
  await step11.verifySortWithRefreshRecovery(listTargetId, {
    abortSignal: op._abortSignal,
    sleep: ms => waitForAbortableDelay(ms, op),
  });
  assertNotAborted(op);

  // ── Step 3: 定位工单（与执行操作完全一致的寻址逻辑）───────────────
  const step10 = require('../../scripts/jl-steps/10-read-urgent-after-sale-list');
  const step14 = require('../../scripts/jl-steps/14-process-single-account-fixed-batch');
  const { clickWorkOrderAction } = require('../../scripts/jl-steps/12-click-work-order-action');

  const readCurrentPage = async (targetId) => {
    assertNotAborted(op);
    const raw = await cdp.eval(targetId, step10.READ_CURRENT_PAGE_TICKETS_JS);
    assertNotAborted(op);
    return {
      tickets: (raw && raw.tickets) || [],
      loading: Boolean(raw && raw.loading),
      pagination: step10.normalizePaginationState(raw && raw.pagination),
    };
  };
  const waitForPage = step14.createWaitForPage(waitFor, op._abortSignal);
  const abortableSleep = ms => waitForAbortableDelay(ms, op);

  // prepareAfterSaleList 读完后分页可能停在最后一页，先回到第 1 页
  await step14.clickPageOneLikeHuman(listTargetId, {
    readCurrentPage, sleep: abortableSleep, waitForPage, abortSignal: op._abortSignal,
    dispatchMouseEvent: (event) => cdp.dispatchMouseEvent(listTargetId, event),
    eval: (id, js) => cdp.eval(id, js),
  });

  const located = await step14.locateWorkOrderOnFreshList(listTargetId, queueItem.workOrderNum, {
    readCurrentPage,
    clickPageOne: (id) => step14.clickPageOneLikeHuman(id, {
      readCurrentPage, sleep: abortableSleep, waitForPage, abortSignal: op._abortSignal,
      dispatchMouseEvent: (event) => cdp.dispatchMouseEvent(id, event),
      eval: (id, js) => cdp.eval(id, js),
    }),
    clickNextPage: id => step10.clickNextPage(id, { abortSignal: op._abortSignal }),
    waitForPage,
  }, { abortSignal: op._abortSignal });
  if (!located || !located.found) {
    throw new Error(`工单 ${queueItem.workOrderNum} 已不在待处理列表（可能已处理或已关闭）`);
  }
  assertNotAborted(op);

  // 重新采集必须使用本次列表卡片的时效，不能沿用 queue 中的旧截止时间。
  // 平台阶段变化可能把原本 <=48h 的倒计时延长到十几天；此时只刷新本地状态，不打开详情处理。
  const freshState = buildFreshReprocessState(
    queueItem,
    located.ticket,
    accountResult.matchedNote
  );
  const refreshedQueueItem = db.updateQueueItem(queueItem.id, freshState.queuePatch) || {
    ...queueItem,
    ...freshState.queuePatch,
  };
  const processingDependencies = step14.loadDefaultDependencies();
  if (freshState.outside48Hours) {
    const latestSimulation = db.readSimulations()
      .filter(simulation => simulation && simulation.queueItemId === queueItem.id)
      .at(-1) || null;
    const processed = buildOutside48ReprocessProcessed(freshState, latestSimulation);
    const reason = processed.decision.reason;
    const persisted = await processingDependencies.persistOutcome({
      account: accountResult,
      queueItem: refreshedQueueItem,
      ticket: freshState.ticket,
      processed,
      source: 'reprocess_outside_48h',
    });
    log(`[${queueItem.workOrderNum}] ${reason}`);
    return {
      skipped: true,
      reason,
      currentTotalHours: freshState.ticket.totalHours,
      persistedSimulationId: persisted && persisted.id,
    };
  }

  // Step 4: 点击处理按钮，打开详情 tab
  const opened = await clickWorkOrderAction(queueItem.workOrderNum, {
    targetId: listTargetId,
    abortSignal: op._abortSignal,
  });
  if (!opened || !opened.success || !opened.newTargetId) {
    throw new Error(`打开工单失败: ${(opened && opened.error) || '未识别到新标签页'}`);
  }
  const detailTargetId = opened.newTargetId;

  // 等待详情页 Vue 组件完全渲染
  await waitForAbortableDelay(2000, op);
  assertNotAborted(op);

  // ── Step 5: 完整复用扫描工单的采集、推理、自动执行和写回链路 ──
  const ticket = freshState.ticket;
  const erpTargetId = ticket.type === '线下换货' ? null : await processingDependencies.resolveErpTargetId(null);
  try {
    const { processed } = await processRecheckedOpenedDetail({
      account: accountResult,
      listTargetId,
      detailTargetId,
      erpTargetId,
      ticket,
      queueItem: refreshedQueueItem,
      abortSignal: op._abortSignal,
    }, { step14, dependencies: processingDependencies });
    log(`[${queueItem.workOrderNum}] 重新采集推理完成 → ${processed.decision.action}${processed.status === 'auto_executed' ? ' (已自动执行)' : processed.decision.waitingRescan ? ' (等待重查)' : ''}`);
  } finally {
    // 紧急停止后不再为了收尾整洁关闭详情 tab；允许现场原样保留。
    if (!(op._abortSignal && op._abortSignal.aborted)) {
      await step14.closeAndVerifyDetailTarget(detailTargetId, processingDependencies, {
        account: accountResult,
        listTargetId,
        abortSignal: op._abortSignal,
      });
    }
  }

  return { done: true };
}

function canManuallyExecuteWaitingIntercept(queueItem, decision) {
  return Boolean(
    queueItem
    && queueItem.status === 'waiting'
    && decision
    && decision.action === 'reject'
    && decision.waitingRescan === true
    && decision.manualExecutionAllowedWhileWaiting === true
    && decision.reasonCode === 'INTERCEPT_WAITING'
  );
}

function buildFreshReprocessTicket(queueItem, locatedTicket, matchedNote = '') {
  const freshTicket = locatedTicket || {};
  return {
    workOrderNum: queueItem.workOrderNum,
    type: freshTicket.type || queueItem.type,
    accountNote: queueItem.accountNote || matchedNote || '',
    platformStage: getTicketPlatformStage(freshTicket),
    remaining: freshTicket.remaining || null,
    totalHours: freshTicket.totalHours == null ? null : Number(freshTicket.totalHours),
  };
}

function buildFreshReprocessState(queueItem, locatedTicket, matchedNote = '', nowMs = Date.now()) {
  const ticket = buildFreshReprocessTicket(queueItem, locatedTicket, matchedNote);
  if (!Number.isFinite(ticket.totalHours) || ticket.totalHours < 0) {
    throw new Error(`工单 ${queueItem.workOrderNum} 当前倒计时解析失败，停止重新采集`);
  }
  const urgency = ticket.remaining || `${Math.floor(ticket.totalHours)}小时`;
  return {
    ticket,
    outside48Hours: ticket.totalHours > 48,
    queuePatch: {
      type: ticket.type || null,
      platformStage: ticket.platformStage,
      urgency,
      deadlineAt: new Date(nowMs + ticket.totalHours * 3600000).toISOString(),
    },
  };
}

function buildOutside48ReprocessProcessed(freshState, latestSimulation = null, observedAt = new Date().toISOString()) {
  const ticket = freshState.ticket;
  const previousCollectedData = latestSimulation && latestSimulation.collectedData;
  const previousTicket = previousCollectedData && previousCollectedData.ticket;
  const currentTimer = ticket.remaining || `${ticket.totalHours.toFixed(1)}小时`;
  const reason = `当前倒计时为 ${currentTimer}，已超过48小时处理范围；本次不重新采集，达到48小时后系统会重新纳入清单。`;
  return {
    status: 'simulated',
    internalStatus: 'reprocess_outside_48h',
    collectedData: {
      ...(previousCollectedData || {}),
      ticket: {
        ...(previousTicket || {}),
        ...ticket,
      },
      platformStage: ticket.platformStage,
      outside48h: {
        observedAt,
        totalHours: ticket.totalHours,
        source: 'manual_reprocess_list',
      },
    },
    decision: {
      action: 'escalate',
      recommendedActionLabel: '已移出48小时范围',
      reason,
      reasonCode: 'OUTSIDE_48H_DEFERRED',
      confidence: 'high',
      inferredAt: observedAt,
      requiresHumanReview: false,
      autoExecutionBlocked: true,
      humanTriggeredExecutionAllowed: false,
      rulesApplied: [{
        doc: 'INDEX',
        section: '3.1',
        summary: '当前倒计时超过48小时→停止重采，等待重新进入处理范围',
      }],
      warnings: ['此结果只表示暂不处理，不代表平台工单已关闭或已完成。'],
      context: {
        workOrderNum: ticket.workOrderNum,
        outside48Hours: true,
        currentTotalHours: ticket.totalHours,
      },
    },
  };
}

async function execExecute(op) {
  const { simId, rejectReason, rejectDetail, rejectImageUrl, fromBatch, earlyWarehouseReject } = op.params;
  // 提前拒绝沿用待入库分支的既有文案，等待重查说明只用于展示推理结果。
  const warehouseRejectCopy = earlyWarehouseReject ? '仓库暂未收到此件，已反馈快递找件' : null;
  const sim = db.getSimulation(simId);
  if (!sim) throw new Error('simulation 未找到: ' + simId);
  if (sim.executedAt) return { skipped: true, reason: '已执行过' };
  assertLatestSimulationForExecution(sim, db.readSimulations());
  if (sim.decision?.action === 'skip' && sim.decision?.manualArchiveOnly === true) {
    throw new Error('当前无需平台操作，请人工确认后手动归档');
  }
  if (sim.decision?.humanTriggeredExecutionAllowed === false) {
    throw new Error('当前结果不可执行，请先完成必要核验或重新采集');
  }

  const queueItem = (db.readQueue().items || []).find(i => i.id === sim.queueItemId);
  if (!queueItem) return { skipped: true, reason: '队列项不存在' };
  if (earlyWarehouseReject) {
    if (fromBatch || !canEarlyRejectWarehouseReturn(queueItem, sim)) {
      return { skipped: true, reason: '当前工单不符合单笔待入库提前拒绝条件' };
    }
  } else if (queueItem.status === 'waiting' && !canManuallyExecuteWaitingIntercept(queueItem, sim.decision)) {
    return { skipped: true, reason: '当前等待工单无法直接执行' };
  }

  const accountNum = assertAccountNum(queueItem.accountNum);

  const cdp = require('../cdp');
  const { openAccountFlow } = require('../jl/open-account-flow');
  const { sleep, waitFor } = require('../wait');

  // ── Step 1: 安全打开账号 ──────────────────────────────────────────
  const accountResult = await openAccountFlow(accountNum, { abortSignal: op._abortSignal });
  if (!accountResult || !accountResult.success) {
    throw new Error(`打开账号失败: ${(accountResult && accountResult.error) || '未知错误'}`);
  }
  saveSessionState(accountNum);
  const listTargetId = accountResult.targetId;
  assertNotAborted(op);

  // ── Step 2: 导航到售后列表页并排序（不读全量列表，只做页面准备）───
  const step11 = require('../../scripts/jl-steps/11-prepare-after-sale-list');

  assertNotAborted(op);
  await cdp.navigate(listTargetId, 'https://scrm.jlsupp.com/micro-customer/business/after-sale-list');
  assertNotAborted(op);
  await waitForAbortableDelay(step11.AFTER_NAVIGATION_WAIT_MS, op);
  await step11.assertAfterSaleListReady(listTargetId, {
    abortSignal: op._abortSignal,
    sleep: ms => waitForAbortableDelay(ms, op),
  });
  const { selectOverdueSort } = require('../../scripts/jl-steps/09-select-overdue-sort');
  await selectOverdueSort({ targetId: listTargetId, abortSignal: op._abortSignal });
  await waitForAbortableDelay(step11.AFTER_SORT_WAIT_MS, op);
  await step11.verifySortWithRefreshRecovery(listTargetId, {
    abortSignal: op._abortSignal,
    sleep: ms => waitForAbortableDelay(ms, op),
  });
  assertNotAborted(op);

  const { action } = sim.decision;
  let result;

  if (action !== 'approve' && action !== 'reject') {
    throw new Error(`当前决策 ${action || '空'} 没有可执行的平台同意/拒绝动作`);
  }

  {
    // ── approve / reject：物理点击处理按钮，打开详情 tab ─────────────
    const step10 = require('../../scripts/jl-steps/10-read-urgent-after-sale-list');
    const step14 = require('../../scripts/jl-steps/14-process-single-account-fixed-batch');
    const { clickWorkOrderAction } = require('../../scripts/jl-steps/12-click-work-order-action');

    // Step 3: 定位工单（与扫描时寻找工单流程完全一致）
    const readCurrentPage = async (targetId) => {
      assertNotAborted(op);
      const raw = await cdp.eval(targetId, step10.READ_CURRENT_PAGE_TICKETS_JS);
      assertNotAborted(op);
      return {
        tickets: (raw && raw.tickets) || [],
        loading: Boolean(raw && raw.loading),
        pagination: step10.normalizePaginationState(raw && raw.pagination),
      };
    };
    const waitForPage = step14.createWaitForPage(waitFor, op._abortSignal);
    const abortableSleep = ms => waitForAbortableDelay(ms, op);

    // prepareAfterSaleList 读完后分页可能停在最后一页，先回到第 1 页
    await step14.clickPageOneLikeHuman(listTargetId, {
      readCurrentPage, sleep: abortableSleep, waitForPage, abortSignal: op._abortSignal,
      dispatchMouseEvent: (event) => cdp.dispatchMouseEvent(listTargetId, event),
      eval: (id, js) => cdp.eval(id, js),
    });

    const located = await step14.locateWorkOrderOnFreshList(listTargetId, sim.workOrderNum, {
      readCurrentPage,
      clickPageOne: (id) => step14.clickPageOneLikeHuman(id, {
        readCurrentPage, sleep: abortableSleep, waitForPage, abortSignal: op._abortSignal,
        dispatchMouseEvent: (event) => cdp.dispatchMouseEvent(id, event),
        eval: (id, js) => cdp.eval(id, js),
      }),
      clickNextPage: id => step10.clickNextPage(id, { abortSignal: op._abortSignal }),
      waitForPage,
    }, { abortSignal: op._abortSignal });
    if (!located || !located.found) {
      throw new Error(`工单 ${sim.workOrderNum} 已不在待处理列表（可能已处理或已关闭）`);
    }

    // Step 4: 点击处理按钮，打开详情 tab
    const opened = await clickWorkOrderAction(sim.workOrderNum, {
      targetId: listTargetId,
      abortSignal: op._abortSignal,
    });
    if (!opened || !opened.success || !opened.newTargetId) {
      throw new Error(`打开工单失败: ${(opened && opened.error) || '未识别到新标签页'}`);
    }
    const detailTargetId = opened.newTargetId;

    // 等待详情页 Vue 组件完全渲染（waitForNewWorkOrderTarget 只校验了 URL 含工单号，
    // body 可能尚未渲染完成，approveTicket navigate 会再等 3s，但这里多等 2s 更稳妥）
    await waitForAbortableDelay(2000, op);
    assertNotAborted(op);

    let detailClosed = false;
    let interceptTrackingsToRecord = [];
    let interceptAccountNote = '';
    try {
      // Step 5: 在详情 tab 上执行决策
      if (action === 'approve' || action === 'reject') {
        const { executeTicketDecision } = require('../jl/execute-decision');
        // 平台写操作尚未发出时，停止优先；一旦发出则让本次动作完成并写完本地审计记录。
        assertNotAborted(op);
        result = await executeTicketDecision({
          targetId: detailTargetId,
          workOrderNum: sim.workOrderNum,
          type: queueItem.type,
          decision: sim.decision,
          rejectReason: warehouseRejectCopy || rejectReason,
          rejectDetail: warehouseRejectCopy || rejectDetail,
          rejectImageUrl,
        });

        // 拒绝成功后记录具体拦截单号；扫描结束统一提醒，不在这里逐单提醒
        const needsReminder = action === 'reject'
          && (sim.decision.warnings || []).some(w => w.includes('拦截提醒') || w.includes('退回提醒'));
        if (needsReminder) {
          try {
            const cd = sim.collectedData || {};
            interceptTrackingsToRecord = Array.isArray(sim.decision.interceptTrackings) && sim.decision.interceptTrackings.length
              ? [...new Set(sim.decision.interceptTrackings.filter(Boolean).map(String))]
              : extractShippedTrackings(cd);
            interceptAccountNote = queueItem && queueItem.accountNote || '未知账号';
          } catch(e) { log(`提取拦截单号失败（非致命）: ${e.message}`); }
        }
      } else {
        throw new Error(`未知 action: ${action}`);
      }
      if (!result.success) throw new Error(result.error || '执行失败');
      interceptTrackingsToRecord.forEach(tracking => {
        db.addIntercept({ shipTracking: tracking, workOrderNum: sim.workOrderNum, accountNote: interceptAccountNote });
        log(`已记录拦截: ${tracking}`);
      });
    } finally {
      // 紧急停止后不再关闭详情 tab；若平台写操作已经发出，只保留后续本地审计记账。
      if (!(op._abortSignal && op._abortSignal.aborted)) {
        try {
          const { readShopName } = require('../../scripts/jl-steps/02-read-shop-name');
          await step14.closeAndVerifyDetailTarget(detailTargetId, {
            getTargets: cdp.getTargets, closeTarget: cdp.closeTarget, sleep,
            readShopName: (id, waitMs, options) => readShopName(id, waitMs, options),
          }, {
            account: accountResult,
            listTargetId,
            abortSignal: op._abortSignal,
          });
          detailClosed = true;
        } catch(e) { log(`[execute] 关闭详情 tab 失败（非致命）: ${e.message}`); }
      }
    }
  }

  // ── 记录执行结果 ──────────────────────────────────────────────────
  db.appendCase({
    id: `case-${Date.now()}`, workOrderNum: sim.workOrderNum, accountNote: sim.accountNote,
    type: sim.collectedData && sim.collectedData.ticket && sim.collectedData.ticket.type,
    groundTruth: { action, reason: warehouseRejectCopy || sim.decision.reason, source: fromBatch ? 'batch_executed' : 'executed' },
    decision: sim.decision,
    collectedData: sim.collectedData, addedAt: new Date().toISOString(),
  });
  db.updateSimulation(simId, { executedAt: new Date().toISOString() });
  db.updateQueueItem(sim.queueItemId, { status: 'done' });
  // 平台写操作期间收到停止：审计/本地状态已完整落盘后，再把当前队列操作结束为“已停止”。
  assertNotAborted(op);
  return { action, workOrderNum: sim.workOrderNum };
}

async function execOpenTicket(op) {
  const { workOrderNum, accountNum: rawAccountNum } = op.params;
  const accountNum = assertAccountNum(rawAccountNum);

  // A2 安全链路 + 模拟点击（对齐 execExecute 步骤 1-5，2026-07-01）
  const cdp = require('../cdp');
  const { openAccountFlow } = require('../jl/open-account-flow');
  const { sleep, waitFor } = require('../wait');

  const accountResult = await openAccountFlow(accountNum, { abortSignal: op._abortSignal });
  if (!accountResult || !accountResult.success) {
    throw new Error(`打开账号失败: ${(accountResult && accountResult.error) || '未知错误'}`);
  }
  saveSessionState(accountNum);
  const listTargetId = accountResult.targetId;
  assertNotAborted(op);

  // 导航到售后列表页并排序
  const step11 = require('../../scripts/jl-steps/11-prepare-after-sale-list');
  assertNotAborted(op);
  await cdp.navigate(listTargetId, 'https://scrm.jlsupp.com/micro-customer/business/after-sale-list');
  assertNotAborted(op);
  await waitForAbortableDelay(step11.AFTER_NAVIGATION_WAIT_MS, op);
  await step11.assertAfterSaleListReady(listTargetId, {
    abortSignal: op._abortSignal,
    sleep: ms => waitForAbortableDelay(ms, op),
  });
  const { selectOverdueSort } = require('../../scripts/jl-steps/09-select-overdue-sort');
  await selectOverdueSort({ targetId: listTargetId, abortSignal: op._abortSignal });
  await waitForAbortableDelay(step11.AFTER_SORT_WAIT_MS, op);
  await step11.verifySortWithRefreshRecovery(listTargetId, {
    abortSignal: op._abortSignal,
    sleep: ms => waitForAbortableDelay(ms, op),
  });
  assertNotAborted(op);

  // 定位工单
  const step10 = require('../../scripts/jl-steps/10-read-urgent-after-sale-list');
  const step14 = require('../../scripts/jl-steps/14-process-single-account-fixed-batch');
  const { clickWorkOrderAction } = require('../../scripts/jl-steps/12-click-work-order-action');

  const readCurrentPage = async (targetId) => {
    assertNotAborted(op);
    const raw = await cdp.eval(targetId, step10.READ_CURRENT_PAGE_TICKETS_JS);
    assertNotAborted(op);
    return {
      tickets: (raw && raw.tickets) || [],
      loading: Boolean(raw && raw.loading),
      pagination: step10.normalizePaginationState(raw && raw.pagination),
    };
  };
  const waitForPage = step14.createWaitForPage(waitFor, op._abortSignal);
  const abortableSleep = ms => waitForAbortableDelay(ms, op);

  await step14.clickPageOneLikeHuman(listTargetId, {
    readCurrentPage, sleep: abortableSleep, waitForPage, abortSignal: op._abortSignal,
    dispatchMouseEvent: (event) => cdp.dispatchMouseEvent(listTargetId, event),
    eval: (id, js) => cdp.eval(id, js),
  });

  const located = await step14.locateWorkOrderOnFreshList(listTargetId, workOrderNum, {
    readCurrentPage,
    clickPageOne: (id) => step14.clickPageOneLikeHuman(id, {
      readCurrentPage, sleep: abortableSleep, waitForPage, abortSignal: op._abortSignal,
      dispatchMouseEvent: (event) => cdp.dispatchMouseEvent(id, event),
      eval: (id, js) => cdp.eval(id, js),
    }),
    clickNextPage: id => step10.clickNextPage(id, { abortSignal: op._abortSignal }),
    waitForPage,
  }, { abortSignal: op._abortSignal });
  if (!located || !located.found) {
    throw new Error(`工单 ${workOrderNum} 未在待处理列表中找到（可能已处理或已关闭）`);
  }
  assertNotAborted(op);

  // 点击处理按钮打开详情 tab
  assertNotAborted(op);
  const opened = await clickWorkOrderAction(workOrderNum, {
    targetId: listTargetId,
    abortSignal: op._abortSignal,
  });
  if (!opened || !opened.success || !opened.newTargetId) {
    throw new Error(`打开工单失败: ${(opened && opened.error) || '未识别到新标签页'}`);
  }
  assertNotAborted(op);
  await waitForAbortableDelay(2000, op);

  return { opened: true, workOrderNum, accountNum, shopName: accountResult.shopName, detailTargetId: opened.newTargetId };
}

module.exports = {
  enqueue,
  cancel,
  getState,
  isRunning,
  emergencyStop,
  resume,
  isPaused,
  assertNotAborted,
  verifyStopState,
  readStopEvent,
  updateAccountStatus,
  canManuallyExecuteWaitingIntercept,
  buildFreshReprocessTicket,
  buildFreshReprocessState,
  buildOutside48ReprocessProcessed,
  buildA1FixedBatchFailureStatus,
  buildAccountAbnormalReminder,
  createScanReminderState,
  updateScanReminderState,
  sendScanSummaryReminders,
  buildDeadlineSummaryReminder,
  isolateUntrustedJlTarget,
  processRecheckedOpenedDetail,
};
