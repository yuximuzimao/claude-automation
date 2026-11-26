'use strict';
const path = require('path');
const fs = require('fs');

// ── 单实例锁（防止多个 server.js 进程同时运行导致重复扫描）─────────
const LOCK_FILE = path.join(__dirname, 'data/.server.lock');

function cleanupLock() { try { fs.unlinkSync(LOCK_FILE); } catch(e) {} }

try {
  const existingPid = fs.readFileSync(LOCK_FILE, 'utf8').trim();
  // 检查旧进程是否仍在运行
  try {
    process.kill(Number(existingPid), 0); // signal 0 = 只检查不发送
    console.error(`[server] 已有实例运行中 (PID ${existingPid})，退出`);
    process.exit(1);
  } catch(e) { /* 旧进程不存在，继续 */ }
} catch(e) { /* lock 文件不存在，继续 */ }
fs.writeFileSync(LOCK_FILE, String(process.pid));

// 确保 lock 文件在所有退出路径上被清理
process.on('exit', cleanupLock);
process.on('SIGINT', () => { cleanupLock(); process.exit(0); });
process.on('SIGTERM', () => { cleanupLock(); process.exit(0); });
process.on('SIGHUP', () => { cleanupLock(); process.exit(0); });

// ===== 铁律：服务器启动/重启禁止触发任何平台页面操作 =====
// - 禁止 CDP eval/clickAt/navigate/reload/dispatchMouseEvent
// - 禁止 HTTP 请求鲸灵/ERP 页面
// - 禁止 spawn jl.js / cli.js 等会操作浏览器的子进程
// - 启动只做：Express 绑定端口 + 数据文件清理 + 残留状态重置
// 页面操作仅在用户通过 API/前端手动触发时，经 op-queue 串行调度执行。

// ── 全局崩溃防护（防止 uncaughtException/unhandledRejection 杀死进程）────
const CRASH_LOG = path.join(__dirname, 'data/crash.log');
function logCrash(type, err) {
  const ts = new Date().toISOString();
  const msg = `[${ts}] ${type}: ${err && err.stack ? err.stack : err}\n`;
  try { fs.appendFileSync(CRASH_LOG, msg); } catch(e) {}
  console.error(msg);
}

process.on('uncaughtException', (err) => {
  logCrash('uncaughtException', err);
  // 致命异常：清理锁后退出，由外部进程管理器重启
  cleanupLock();
  process.exit(1);
});

process.on('unhandledRejection', (reason, promise) => {
  logCrash('unhandledRejection', reason);
  // unhandledRejection 通常不是致命的，记录但不退出
  // Node.js 默认行为在 v15+ 会杀死进程，覆盖为仅记录
  console.error('未处理的Promise拒绝（已捕获，进程继续运行）:', reason);
});

// 自动从 Claude Code 设置注入 API 配置（若 env 未手动设置）
(function injectClaudeEnv() {
  const needsKey = !process.env.ANTHROPIC_API_KEY && !process.env.ANTHROPIC_AUTH_TOKEN;
  const needsUrl = !process.env.ANTHROPIC_BASE_URL;
  if (!needsKey && !needsUrl) return;
  try {
    const os = require('os'), fs = require('fs'), path = require('path');
    const settingsPath = path.join(os.homedir(), '.claude', 'settings.json');
    const settings = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
    const env = settings.env || {};
    if (needsKey && env.ANTHROPIC_AUTH_TOKEN) {
      process.env.ANTHROPIC_AUTH_TOKEN = env.ANTHROPIC_AUTH_TOKEN;
      console.log('[server] 已从 Claude 设置注入 ANTHROPIC_AUTH_TOKEN');
    }
    if (needsUrl && env.ANTHROPIC_BASE_URL) {
      process.env.ANTHROPIC_BASE_URL = env.ANTHROPIC_BASE_URL;
      console.log('[server] 已从 Claude 设置注入 ANTHROPIC_BASE_URL');
    }
  } catch(e) { /* settings 不存在或格式错误，跳过 */ }
})();

const express = require('express');
const routes = require('./lib/server/routes');
const opQueue = require('./lib/server/op-queue');
const { SCAN_HOURS } = require('./lib/constants');
const { retainSimulationLines } = require('./lib/server/simulation-retention');
const { getNextWanwuScanAt } = require('./wanwu/schedule');

const PORT = process.env.PORT || 3457;
const SESSIONS_DIR = path.join(__dirname, '../sessions');
const ACCOUNTS_FILE = path.join(SESSIONS_DIR, 'accounts.json');

const app = express();
app.use(express.json());
app.use(express.static(path.join(__dirname, 'public')));
app.use('/api', routes);
app.get('/health', (req, res) => res.json({ ok: true, ts: new Date().toISOString() }));

// ── 自动扫描 ──────────────────────────────────────────────────────

let skipNextScan = false;

app.post('/api/skip-next-scan', (req, res) => {
  skipNextScan = true;
  console.log('[auto-scan] 下次扫描已标记跳过');
  res.json({ ok: true, message: '下次扫描将被跳过' });
});

// 定时扫描由 execScan 统一处理（2026-06-30），2026-07-01 删除废弃的 execScanAccount
function runAutoScan(scheduledAt) {
  if (skipNextScan) {
    skipNextScan = false;
    console.log('[auto-scan] 本次扫描已跳过（手动标记）');
    return;
  }
  console.log('[auto-scan] 开始定时扫描');
  opQueue.enqueue('scan', '定时扫描工单', { accounts: [], scheduledAt });
}

// 精确到点的定时调度（8/12/16/20）
let scanTimer = null;
let wanwuScanTimer = null;

// 定时调度框架（2026-06-30 恢复）：每天按 SCAN_HOURS 整点触发。
function scheduleNextScan() {
  // 先清除可能残留的旧 timer，防止多次调用叠加（resumeScan 连续触发时重复入队根因）
  if (scanTimer) { clearTimeout(scanTimer); scanTimer = null; }
  const now = new Date();
  const h = now.getHours(), m = now.getMinutes(), s = now.getSeconds();
  // 只找严格大于当前小时的下一个整点（当前整点不重复触发）
  let nextHour = SCAN_HOURS.find(hour => hour > h);
  let daysAhead = 0;
  if (nextHour === undefined) { nextHour = SCAN_HOURS[0]; daysAhead = 1; }

  const next = new Date(now);
  next.setDate(next.getDate() + daysAhead);
  next.setHours(nextHour, 0, 0, 0);

  const ms = next.getTime() - now.getTime();
  console.log(`[auto-scan] 下次: ${next.toLocaleString('zh-CN')}（${Math.round(ms / 60000)} 分钟后）`);
  app.locals.nextScanAt = next.toISOString();

  scanTimer = setTimeout(() => {
    scanTimer = null;
    if (!opQueue.isPaused()) runAutoScan(next.toISOString());
    scheduleNextScan();
  }, ms);
}

function runAutoWanwuScan() {
  console.log('[wanwu-auto-scan] 开始定时扫描');
  opQueue.enqueue('wanwu-scan', '万物定时扫描', {});
}

function scheduleNextWanwuScan() {
  if (wanwuScanTimer) { clearTimeout(wanwuScanTimer); wanwuScanTimer = null; }
  const now = new Date();
  const next = getNextWanwuScanAt(now);
  const ms = next.getTime() - now.getTime();
  console.log(`[wanwu-auto-scan] 下次: ${next.toLocaleString('zh-CN')}（${Math.round(ms / 60000)} 分钟后）`);
  app.locals.nextWanwuScanAt = next.toISOString();

  wanwuScanTimer = setTimeout(() => {
    wanwuScanTimer = null;
    if (!opQueue.isPaused()) runAutoWanwuScan();
    scheduleNextWanwuScan();
  }, ms);
}

// stopScan/resumeScan：/emergency-stop 暂停定时调度，/resume 恢复
app.locals.stopScan = () => {
  if (scanTimer) { clearTimeout(scanTimer); scanTimer = null; }
  if (wanwuScanTimer) { clearTimeout(wanwuScanTimer); wanwuScanTimer = null; }
  app.locals.nextScanAt = null;
  app.locals.nextWanwuScanAt = null;
};
app.locals.resumeScan = () => {
  scheduleNextScan();
  scheduleNextWanwuScan();
};

app.listen(PORT, async () => {
  console.log(`黑总专属售后系统已启动: http://localhost:${PORT}`);

  // ===== ERP 启动闸门：先校验登录，再开放工单队列 =====
  const { checkLogin, recoverLogin, updateErpHealth, alertErpDown } = require('./lib/erp/navigate');
  const { getTargetIds } = require('./lib/targets');
  let startupErpId = null;
  try {
    for (let i = 0; i < 3; i++) {
      try { ({ erpId: startupErpId } = await getTargetIds()); break; }
      catch { await new Promise(r => setTimeout(r, 1000)); }
    }
    if (!startupErpId) throw new Error('CDP target 未就绪（Chrome 可能未启动）');
    const status = await checkLogin(startupErpId);
    if (!status.loggedIn) {
      console.log('[startup] ERP 未登录，尝试恢复...');
      await recoverLogin(startupErpId);
    }
    updateErpHealth({ status: 'up', lastOkTime: new Date().toISOString(), consecutiveAuthFail: 0 });
    console.log('[startup] ERP 登录校验通过');
  } catch (e) {
    console.error('[startup] ERP 登录校验失败:', e.message);
    updateErpHealth({ status: 'down', failReason: e.message, lastFailTime: new Date().toISOString() });
    alertErpDown(e.message);
  }

  // ── 启动时数据清理 ────────────────────────────────────────────────
  startupDataCleanup();

  // 恢复定时扫描（2026-06-30）：runAutoScan 走 execScan 新路径，遵守 scanEnabled 开关。
  scheduleNextScan();
  scheduleNextWanwuScan();

  // 启动时补齐老账号 scanEnabled 字段（一次性迁移）
  (() => {
    try {
      if (fs.existsSync(ACCOUNTS_FILE)) {
        const accounts = JSON.parse(fs.readFileSync(ACCOUNTS_FILE, 'utf8'));
        let migrated = 0;
        for (const [num, acct] of Object.entries(accounts)) {
          if (acct && acct.scanEnabled === undefined) {
            acct.scanEnabled = true;
            migrated++;
          }
        }
        if (migrated > 0) {
          fs.writeFileSync(ACCOUNTS_FILE, JSON.stringify(accounts, null, 2));
          console.log(`[startup] 补齐 ${migrated} 个账号 scanEnabled = true`);
        }
      }
    } catch(e) { /* 非致命 */ }
  })();

  // 启动时检查上次是否被紧急停止
  const opQueue = require('./lib/server/op-queue');
  const stopEvent = opQueue.readStopEvent();
  if (stopEvent && stopEvent.stoppedAt) {
    const stoppedTime = new Date(stopEvent.stoppedAt).toLocaleString('zh-CN');
    const interrupted = stopEvent.interrupted;
    console.log(`[startup] ⚠️ 检测到上次紧急停止事件（${stoppedTime}）`);
    if (interrupted) console.log(`[startup] ⚠️ 被中断的操作: ${interrupted.label} (${interrupted.type})`);
    console.log(`[startup] ⚠️ 队列已清空 (清除 ${stopEvent.clearedCount || 0} 个排队项)，系统处于暂停状态`);
  }

  // 启动时清理残留状态：collecting/collected/inferring（上次进程崩溃留下的）重置为 pending。
  const db = require('./lib/server/data');
  const stale = (db.readQueue().items || []).filter(i =>
    ['collecting', 'collected', 'inferring'].includes(i.status) && i.mode === 'live'
  );
  for (const item of stale) {
    db.updateQueueItem(item.id, { status: 'pending' });
  }
  if (stale.length > 0) console.log(`[startup] 重置 ${stale.length} 条残留状态工单为 pending（纯手动模式，不自动处理）`);
});

// ── 启动时数据清理 ────────────────────────────────────────────────────
// simulations.jsonl: 保留最新 500 条，并额外保护所有未归档工单引用的明细
// queue.json: 清理 30 天前的 done 条目
function startupDataCleanup() {
  const SIM_FILE = path.join(__dirname, 'data/simulations.jsonl');
  const SIM_MAX = 500;
  const QUEUE_KEEP_DAYS = 30;

  // 1. Trim simulations.jsonl
  try {
    const lines = fs.readFileSync(SIM_FILE, 'utf8').split('\n').filter(l => l.trim());
    if (lines.length > SIM_MAX) {
      const db = require('./lib/server/data');
      const activeQueueItemIds = new Set((db.readQueue().items || [])
        .filter(item => item && item.status !== 'done')
        .map(item => String(item.id)));
      const retained = retainSimulationLines(lines, activeQueueItemIds, SIM_MAX);
      const tmp = `${SIM_FILE}.tmp`;
      fs.writeFileSync(tmp, retained.lines.join('\n') + '\n');
      fs.renameSync(tmp, SIM_FILE);
      console.log(
        `[cleanup] simulations.jsonl: ${lines.length} → ${retained.lines.length} 条`
        + `（最新 ${SIM_MAX} + 保护未归档旧明细 ${retained.protectedOlderCount} 条）`
      );
      if (retained.malformedOlderCount > 0) {
        console.warn(`[cleanup] simulations.jsonl: 保留 ${retained.malformedOlderCount} 条无法解析的旧数据供人工排查`);
      }
    }
  } catch (e) {
    if (e.code !== 'ENOENT') console.error('[cleanup] simulations.jsonl 清理失败:', e.message);
  }

  // 2. Clean old done items from queue.json
  try {
    const db = require('./lib/server/data');
    const q = db.readQueue();
    const cutoff = Date.now() - QUEUE_KEEP_DAYS * 24 * 60 * 60 * 1000;
    const before = (q.items || []).length;
    q.items = (q.items || []).filter(i => {
      if (i.status !== 'done') return true;
      const ts = i.doneAt || i.executedAt || i.updatedAt || i.createdAt;
      return ts ? new Date(ts).getTime() > cutoff : true; // 无时间戳保留
    });
    if (q.items.length < before) {
      fs.writeFileSync(path.join(__dirname, 'data/queue.json'), JSON.stringify(q, null, 2));
      console.log(`[cleanup] queue.json: 清理 ${before - q.items.length} 条 30 天前的 done 记录，剩余 ${q.items.length} 条`);
    }
  } catch (e) {
    console.error('[cleanup] queue.json 清理失败:', e.message);
  }
}
