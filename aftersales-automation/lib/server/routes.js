'use strict';
/**
 * WHAT: Express API 路由
 * WHERE: server.js → 注册为 /api 前缀
 * WHY: HTTP 接口层，所有业务逻辑在 lib/ 下，此处只做参数解析和调用转发
 * ENTRY: server.js: app.use('/api', routes)
 */
const express = require('express');
const fs = require('fs');
const http = require('http');
const { spawnSync } = require('child_process');
const path = require('path');
const db = require('./data');
const sse = require('./sse');
const opQueue = require('./op-queue');
const cdp = require('../cdp');
const jlAlerts = require('../jl/alerts');
const { withLegacyRefundTrackingActions } = require('../infer');
const { resolveManualArchiveOutcome } = require('../after-sales-platform-stage');
const { summarizeHistory } = require('./after-sales-branch-history');
const { getAccountOpenGuard, normalizeAccountStatus } = require('./account-session-status');
const { createA1FixedBatchRouteHandler, validateSessionFile } = require('./a1-fixed-batch-entry');
const {
  shouldInitializePhoneForAccount,
  startReloginSession,
} = require('./relogin-session');
const {
  parseBatchExecuteRequest,
  parseBatchReprocessRequest,
  selectExecutableSimulations,
  selectReprocessQueueItems,
} = require('./live-batch-scope');
const { assertLatestSimulationForExecution, canEarlyRejectWarehouseReturn } = require('./simulation-execution-guard');
const { confirmSkuPricingAndReinfer } = require('./sku-pricing-confirmation');
const wanwuState = require('../../wanwu/state');

const router = express.Router();
const CLI = path.join(__dirname, '../../cli.js');
const BASE = path.join(__dirname, '../..');
const AUTO_EXECUTION_JOURNAL_PATH = path.join(BASE, 'data/auto-execution-journal.json');

function readAutoExecutionJournal() {
  try {
    return JSON.parse(fs.readFileSync(AUTO_EXECUTION_JOURNAL_PATH, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT') return {};
    throw error;
  }
}

// 构建归档 case 数据（archive-manual 和 batch-archive-auto 共用）
function buildCasePayload(id, queueItem, sim, source) {
  const decision = sim && sim.decision;
  const addedAt = new Date().toISOString();
  return {
    id,
    workOrderNum: queueItem.workOrderNum,
    accountNote: queueItem.accountNote,
    type: queueItem.type || (sim && sim.collectedData && sim.collectedData.ticket && sim.collectedData.ticket.type) || '',
    groundTruth: {
      action: (decision && decision.action) || (source === 'auto_executed' ? 'approve' : 'escalate'),
      reason: (decision && decision.reason) || (source === 'auto_executed' ? '自动处理归档' : '手动处理归档'),
      source,
    },
    decision: decision || null,
    collectedData: sim && sim.collectedData,
    addedAt,
    processedAt: source === 'auto_executed' ? sim?.autoExecutedAt || sim?.executedAt : addedAt,
  };
}
const SESSIONS_DIR = path.join(BASE, '../sessions');
const ACCOUNTS_FILE = path.join(SESSIONS_DIR, 'accounts.json');
const ACCOUNT_STATUS_FILE = path.join(BASE, 'data/account-status.json');

// ── 紧急停止 / 恢复 ───────────────────────────────────────────────

router.post('/emergency-stop', (req, res) => {
  opQueue.emergencyStop();
  if (req.app.locals.stopScan) req.app.locals.stopScan();
  // 验证停止结果
  const verify = opQueue.verifyStopState();
  res.json({ ok: true, paused: true, verify });
});

router.post('/resume', (req, res) => {
  opQueue.resume();
  if (req.app.locals.resumeScan) req.app.locals.resumeScan();
  res.json({ ok: true, paused: false });
});

router.get('/stop-event', (req, res) => {
  const event = opQueue.readStopEvent();
  res.json(event || { none: true });
});

// ── Open Ticket（注入账号 + 打开工单详情）────────────────────────
router.post('/open-ticket', (req, res) => {
  const { workOrderNum, accountNum } = req.body;
  if (!workOrderNum) return res.status(400).json({ error: 'workOrderNum required' });
  const label = `查看工单 ${workOrderNum}`;
  const op = opQueue.enqueue('open-ticket', label, { workOrderNum, accountNum });
  res.status(202).json({ ok: true, opId: op.id });
});

// ── Queue ─────────────────────────────────────────────────────────

router.get('/queue', (req, res) => {
  const queue = db.readQueue();
  if (req.query.mode) {
    queue.items = queue.items.filter(i => i.mode === req.query.mode);
  }
  res.json(queue);
});

router.post('/queue', (req, res) => {
  const { workOrderNum, accountNum, accountNote, mode, source, type, urgency, groundTruth } = req.body;
  if (!workOrderNum) return res.status(400).json({ error: 'workOrderNum required' });

  // 校验 accountNum 与 accountNote 匹配，防止跨店铺注入
  if (accountNum) {
    try {
      const accounts = JSON.parse(require('fs').readFileSync(ACCOUNTS_FILE, 'utf8'));
      const expectedNote = accounts[String(accountNum)] && accounts[String(accountNum)].note;
      if (expectedNote && accountNote && expectedNote !== accountNote) {
        return res.status(400).json({ error: `账号${accountNum}对应店铺为「${expectedNote}」，与提交的「${accountNote}」不一致` });
      }
    } catch(e) { /* accounts 文件不存在，跳过校验 */ }
  }

  const item = db.addQueueItem({ workOrderNum, accountNum, accountNote, mode: mode || 'sim', source: source || 'web', type, urgency, groundTruth });
  if (!item) return res.status(409).json({ error: '工单号已存在且未完成' });
  res.json(item);
});

router.delete('/queue/:id', (req, res) => {
  const ok = db.deleteQueueItem(req.params.id);
  if (!ok) return res.status(404).json({ error: '未找到' });
  res.json({ ok: true });
});

// ── Simulations ───────────────────────────────────────────────────

router.get('/simulations', (req, res) => {
  const filter = {};
  if (req.query.mode) filter.mode = req.query.mode;
  if (req.query.status) filter.status = req.query.status;
  if (req.query.limit) filter.limit = parseInt(req.query.limit);
  const simulations = db.readSimulations(filter);
  if (filter.mode === 'live') {
    const waiting = new Map(db.readQueue().items.filter(item => item.status === 'waiting').map(item => [item.id, item]));
    for (const sim of simulations) {
      if (canEarlyRejectWarehouseReturn(waiting.get(sim.queueItemId), sim)) sim.canEarlyRejectWarehouseReturn = true;
    }
  }
  res.json(simulations.map(withLegacyRefundTrackingActions));
});

router.get('/simulations/:id', (req, res) => {
  const sim = db.getSimulation(req.params.id);
  if (!sim) return res.status(404).json({ error: '未找到' });
  res.json(withLegacyRefundTrackingActions(sim));
});

router.post('/sku-pricing/confirm', (req, res) => {
  try {
    const result = confirmSkuPricingAndReinfer(req.body && req.body.entries);
    res.json({
      ok: true,
      savedCount: result.saved.length,
      reinferredCount: result.reinferred.length,
      reinferred: result.reinferred,
    });
  } catch (error) {
    res.status(400).json({ error: error.message });
  }
});

// 重新采集+推理（含评价内容 hint）
router.post('/simulations/:id/reinfer', (req, res) => {
  const sim = db.getSimulation(req.params.id);
  if (!sim) return res.status(404).json({ error: '未找到' });
  const hint = (req.body.hint || '').trim();
  const label = hint ? `AI改进 ${sim.workOrderNum}` : `重新采集推理 ${sim.workOrderNum}`;
  const op = opQueue.enqueue('reinfer', label, { simId: sim.id, hint });
  res.status(202).json({ ok: true, opId: op.id, hint: !!hint });
});

// 批量执行（拆成多条 execute 入队，逐一串行）
router.post('/simulations/batch-execute', (req, res) => {
  let scope;
  try {
    scope = parseBatchExecuteRequest(req.body || {});
  } catch (e) {
    return res.status(400).json({ error: e.message });
  }

  const sims = db.readSimulations({ mode: 'live' });
  const queue = db.readQueue();
  const toExec = selectExecutableSimulations({
    simulations: sims,
    queueItems: queue.items || [],
    scope,
  });

  let approveCount = 0, rejectCount = 0;
  for (const sim of toExec) {
    const action = sim.decision.action;
    if (action === 'approve') approveCount++;
    else if (action === 'reject') rejectCount++;
    const actionLabel = { approve: '同意退款', reject: '拒绝退款' }[action] || action;
    opQueue.enqueue('execute', `执行 ${sim.workOrderNum} ${actionLabel}`, { simId: sim.id, fromBatch: true });
  }
  res.status(202).json({
    ok: true,
    count: toExec.length,
    approveCount,
    rejectCount,
    scopeAccountNum: scope.accountNum,
    statusScope: scope.statusScope,
  });
});

// 批量重来（每条工单单独入队，前端可见每条进度）
router.post('/queue/batch-reprocess', (req, res) => {
  let scope;
  try {
    scope = parseBatchReprocessRequest(req.body || {});
  } catch (e) {
    return res.status(400).json({ error: e.message });
  }

  const queue = db.readQueue();
  const items = selectReprocessQueueItems(queue.items || [], scope);
  for (const item of items) {
    db.updateQueueItem(item.id, { status: 'pending', hint: null });
    opQueue.enqueue('reprocess-one', `${item.workOrderNum} 采集推理`, { queueItemId: item.id });
  }
  res.status(202).json({
    ok: true,
    count: items.length,
    scopeAccountNum: scope.accountNum,
    statusScope: scope.statusScope,
  });
});

// 单条工单重新采集+推理（reset → pending → reprocess-one 入队）
router.post('/queue/:id/reprocess', (req, res) => {
  const queue = db.readQueue();
  const queueItem = (queue.items || []).find(i => i.id === req.params.id);
  if (!queueItem) return res.status(404).json({ error: '未找到队列项' });
  if (queueItem.status === 'done') return res.status(400).json({ error: '已完成工单不能重新处理' });
  db.updateQueueItem(req.params.id, { status: 'pending', hint: null });
  const label = `${queueItem.accountNote || '账号' + queueItem.accountNum} | ${queueItem.workOrderNum}`;
  const op = opQueue.enqueue('reprocess-one', label, { queueItemId: req.params.id });
  res.status(202).json({ ok: true, opId: op.id });
});

// 手动标记「等待重查」（客服主观决策，下次扫描时重新采集推理）
router.post('/queue/:id/mark-waiting', (req, res) => {
  const queue = db.readQueue();
  const queueItem = (queue.items || []).find(i => i.id === req.params.id);
  if (!queueItem) return res.status(404).json({ error: '未找到队列项' });
  if (queueItem.status === 'done') return res.status(400).json({ error: '已完成工单不能标记等待' });
  db.updateQueueItem(req.params.id, { status: 'waiting' });
  res.json({ ok: true });
});

// 已手动处理归档（escalate 或用户已手动处理的工单）
router.post('/queue/:id/archive-manual', (req, res) => {
  const queue = db.readQueue();
  const queueItem = (queue.items || []).find(i => i.id === req.params.id);
  if (!queueItem) return res.status(404).json({ error: '未找到队列项' });

  // 幂等：已归档的工单可能被用户双击或重试触发，直接返回避免重复写入
  if (queueItem.status === 'done') return res.json({ ok: true, dedup: true });

  const simId = req.body.simId;
  const sim = simId ? db.getSimulation(simId) : null;
  if (simId && (!sim || sim.queueItemId !== queueItem.id)) {
    return res.status(400).json({ error: '归档记录与当前工单不匹配' });
  }
  const archivedAt = new Date().toISOString();
  const { confirmedNoAction, source } = resolveManualArchiveOutcome({
    queueStatus: queueItem.status,
    decision: sim && sim.decision,
    platformStage: sim && sim.collectedData && sim.collectedData.platformStage,
    archivedAt,
  });

  db.appendCase(buildCasePayload(`case-${Date.now()}`, queueItem, sim, source));

  db.updateQueueItem(queueItem.id, { status: 'done', confirmedNoAction });
  if (sim) db.updateSimulation(sim.id, { archivedAt });

  sse.broadcast('cases-update', {});
  res.json({ ok: true });
});

// 执行实际工单操作（live 专用）→ 入队串行执行
router.post('/simulations/:id/execute', (req, res) => {
  const sim = db.getSimulation(req.params.id);
  if (!sim) return res.status(404).json({ error: '未找到' });
  if (sim.mode !== 'live') return res.status(400).json({ error: '仅 live 工单支持 execute' });
  if (!sim.decision) return res.status(400).json({ error: '尚未有决策结果' });
  if (sim.executedAt) return res.status(409).json({ error: '已执行' });

  const queueItem = (db.readQueue().items || []).find(item => item.id === sim.queueItemId);
  if (!queueItem) return res.status(404).json({ error: '队列项不存在' });
  try {
    assertLatestSimulationForExecution(sim, db.readSimulations());
  } catch (error) {
    return res.status(409).json({ error: error.message });
  }
  if (sim.decision.action === 'skip' && sim.decision.manualArchiveOnly === true) {
    return res.status(400).json({ error: '当前无需平台操作，请人工确认后手动归档' });
  }
  if (!['approve', 'reject'].includes(sim.decision.action)) {
    return res.status(400).json({ error: '当前结果没有可执行的平台同意/拒绝动作' });
  }
  if (sim.decision.humanTriggeredExecutionAllowed === false) {
    return res.status(400).json({ error: '当前结果不可执行，请先完成必要核验或重新采集' });
  }
  const earlyWarehouseReject = req.body?.earlyWarehouseReject === true;
  if (earlyWarehouseReject) {
    if (!canEarlyRejectWarehouseReturn(queueItem, sim)) {
      return res.status(409).json({ error: '当前工单不符合待入库提前拒绝条件，请刷新' });
    }
  } else if (queueItem.status === 'waiting' && !opQueue.canManuallyExecuteWaitingIntercept(queueItem, sim.decision)) {
    return res.status(400).json({ error: '当前等待工单不支持此执行请求' });
  }

  // 防重复入队：同 simId 已在队列（running 或 queued）则直接返回
  const qstate = opQueue.getState();
  const alreadyQueued = (
    (qstate.running && qstate.running.params && qstate.running.params.simId === sim.id) ||
    qstate.queued.some(op => op.params && op.params.simId === sim.id)
  );
  if (alreadyQueued) return res.status(409).json({ error: '已在队列中', alreadyQueued: true });

  const actionLabel = sim.decision.recommendedActionLabel
    || { approve: '同意退款', reject: '拒绝退款', escalate: '上报人工' }[sim.decision.action]
    || sim.decision.action;
  const { rejectReason, rejectDetail, rejectImageUrl } = req.body;
  const op = opQueue.enqueue('execute', `执行 ${sim.workOrderNum} ${actionLabel}`, {
    simId: sim.id, rejectReason, rejectDetail, rejectImageUrl,
    ...(earlyWarehouseReject ? { earlyWarehouseReject: true } : {}),
  });
  res.status(202).json({ ok: true, opId: op.id });
});

// ── Feedback ──────────────────────────────────────────────────────

router.get('/feedback', (req, res) => {
  const filter = {};
  if (req.query.verdict) filter.verdict = req.query.verdict;
  if (req.query.limit) filter.limit = parseInt(req.query.limit);
  if (req.query.withReason === '1') filter.withReason = true;
  if (req.query.uninsighted === '1') filter.uninsighted = true;
  res.json(db.readFeedback(filter));
});

router.post('/feedback', (req, res) => {
  const { simulationId, workOrderNum, verdict, reason, suggestedAction, ruleImpact } = req.body;
  if (!simulationId || !verdict) return res.status(400).json({ error: 'simulationId + verdict required' });
  const fb = db.appendFeedback({ simulationId, workOrderNum, verdict, reason, suggestedAction, ruleImpact });
  res.json(fb);
});

router.delete('/feedback/:simId', (req, res) => {
  db.revokeFeedback(req.params.simId);
  res.json({ ok: true });
});

// 批量归档已自动执行的工单（此时才写入 cases.jsonl，保证历史记录只有一条）
router.post('/queue/batch-archive-auto', (req, res) => {
  const queue = db.readQueue();
  const autoItems = (queue.items || []).filter(i => i.status === 'auto_executed');
  if (autoItems.length === 0) return res.json({ ok: true, count: 0 });

  // 构建 queueItemId → 最新 live sim 的 Map，避免循环内重复扫描
  const sims = db.readSimulations();
  const simByQueueId = new Map();
  sims.forEach(s => {
    if (s.mode !== 'live' || !s.queueItemId) return;
    const cur = simByQueueId.get(s.queueItemId);
    if (!cur || new Date(s.createdAt || 0) > new Date(cur.createdAt || 0)) simByQueueId.set(s.queueItemId, s);
  });

  for (const item of autoItems) {
    const sim = simByQueueId.get(item.id);
    db.appendCase(buildCasePayload(`case-${Date.now()}-${item.id}`, item, sim, 'auto_executed'));
    db.updateQueueItem(item.id, { status: 'done' });
    if (sim) db.updateSimulation(sim.id, { archivedAt: new Date().toISOString() });
  }
  sse.broadcast('cases-update', {});
  res.json({ ok: true, count: autoItems.length });
});

// ── 售后分支历史（只读）────────────────────────────────────────────

router.get('/auto-exec-confidence', (req, res) => {
  try {
    const queue = db.readQueue();
    const archivedCases = db.readCases({ limit: Number.MAX_SAFE_INTEGER }).items;
    res.json(summarizeHistory({
      simulations: db.readSimulations(),
      feedbacks: db.readFeedback(),
      queueItems: queue.items || [],
      archivedCases,
      journal: readAutoExecutionJournal(),
    }));
  } catch (error) {
    res.status(500).json({ error: `售后分支历史读取失败: ${error.message}` });
  }
});

router.post('/auto-exec-confidence/recalculate', (req, res) => {
  res.status(410).json({ error: '旧置信重算已停用；当前分支统计会在读取时按最近30天实时计算' });
});

// ── Action Dismiss ────────────────────────────────────────────────

router.post('/action-dismiss', (req, res) => {
  const { entries } = req.body; // [{ tracking, type, workOrderNum }]
  if (!Array.isArray(entries) || !entries.length) return res.status(400).json({ error: 'entries required' });
  db.addDismissed(entries);
  res.json({ ok: true, count: entries.length });
});

router.get('/action-dismissed', (req, res) => {
  res.json(db.readDismissed());
});

router.delete('/action-dismiss/:tracking', (req, res) => {
  db.removeDismissed(decodeURIComponent(req.params.tracking));
  res.json({ ok: true });
});

// ── Cases ─────────────────────────────────────────────────────────

router.get('/cases', (req, res) => {
  const filter = { executionJournal: {} };
  try {
    filter.executionJournal = readAutoExecutionJournal() || {};
  } catch (error) {
    console.warn('[cases] 无法读取旧工单的自动执行时间:', error.message);
  }
  if (req.query.limit) filter.limit = parseInt(req.query.limit);
  if (req.query.offset) filter.offset = parseInt(req.query.offset);
  res.json(db.readCases(filter));
});

// ── Stats ─────────────────────────────────────────────────────────

router.get('/stats', (req, res) => {
  res.json(db.computeStats());
});

// ── Scan（op-queue A1 固定清单入口；不走旧 scan-all.js）──────────────

const SCAN_STATUS_FILE = path.join(BASE, 'data/scan-status.json');

// 平台警示缓存（内存，重启清空，有效期 2 小时）
let _jlAlertsCache = null; // 向后兼容旧引用，实际用 jlAlerts 模块

router.get('/jl-alerts', async (req, res) => {
  // 只返回缓存，不主动导航（导航只在扫描收尾时做，避免干扰正在运行的操作）
  const cache = jlAlerts.getCache();
  if (cache) return res.json({ ...cache, cached: true });
  res.json({ items: [], fetchedAt: new Date().toISOString() });
});

router.get('/pipeline-status', (req, res) => {
  res.json({ running: opQueue.isRunning() });
});

router.get('/scan-status', (req, res) => {
  try {
    const data = fs.existsSync(SCAN_STATUS_FILE)
      ? JSON.parse(fs.readFileSync(SCAN_STATUS_FILE, 'utf8'))
      : { scanning: false, lastScanAt: null, lastResult: null };
    // scanning 状态从队列动态读取（比文件更可靠）
    data.scanning = !!(opQueue.getState().running && opQueue.getState().running.type === 'scan') ||
                    !!(opQueue.getState().queued.some(op => op.type === 'scan'));
    data.nextScanAt = req.app.locals.nextScanAt || null;
    res.json(data);
  } catch(e) {
    res.json({ scanning: false, lastScanAt: null, lastResult: null });
  }
});

router.get('/wanwu-status', (req, res) => {
  const data = wanwuState.readState();
  const queueState = opQueue.getState();
  data.scanning = !!(queueState.running && queueState.running.type === 'wanwu-scan') ||
                  queueState.queued.some(op => op.type === 'wanwu-scan');
  if (data.scanning) {
    data.status = 'scanning';
    data.message = '扫描中';
  }
  data.nextScanAt = req.app.locals.nextWanwuScanAt || null;
  res.json(data);
});

router.post('/scan', (req, res) => {
  const nums = (req.body && req.body.accounts) || [];
  const op = opQueue.enqueue('scan', '扫描工单', { accounts: nums });
  res.status(202).json({ ok: true, opId: op.id });
});

// ── Op Queue（操作队列状态 + 取消）───────────────────────────────

router.get('/op-queue', (req, res) => {
  res.json(opQueue.getState());
});

router.delete('/op-queue/:id', (req, res) => {
  const ok = opQueue.cancel(req.params.id);
  if (!ok) return res.status(409).json({ error: '操作不存在或已在执行中，无法取消' });
  res.json({ ok: true });
});

// ── Reviews（复盘笔记 CRUD）───────────────────────────────────────

const REVIEWS_PATH = path.join(BASE, 'data/reviews.jsonl');

// ── Insights（AI洞察）─────────────────────────────────────────────

const INSIGHTS_DIR = path.join(BASE, 'data/insights');
const MAX_INSIGHT_BATCH = 30;  // 单次最多分析30条，防止 token 溢出

// 洞察生成锁（防止并发重复生成）
let insightLock = false;

// 获取最近洞察列表
router.get('/insights', (req, res) => {
  if (!fs.existsSync(INSIGHTS_DIR)) return res.json([]);
  const files = fs.readdirSync(INSIGHTS_DIR)
    .filter(f => f.endsWith('.md'))
    .sort().reverse().slice(0, 10);
  const list = files.map(f => {
    const content = fs.readFileSync(path.join(INSIGHTS_DIR, f), 'utf8');
    const failed = content.includes('⚠️ 洞察生成失败') || content.includes('（无输出）');
    return { file: f, createdAt: f.replace('insight-', '').replace('.md', ''), preview: content.slice(0, 200), failed };
  });
  res.json(list);
});

// 获取单条洞察全文
router.get('/insights/:file', (req, res) => {
  const p = path.join(INSIGHTS_DIR, req.params.file);
  if (!fs.existsSync(p)) return res.status(404).json({ error: '未找到' });
  res.json({ content: fs.readFileSync(p, 'utf8') });
});

// 重置失败洞察
router.post('/insights/reset-failed', (req, res) => {
  const { ids } = req.body || {};
  if (ids && ids.length) {
    db.unmarkFeedbackInsighted(ids);
    return res.json({ ok: true, reset: ids.length });
  }
  const pending = db.readFeedback({ uninsighted: true });
  res.json({ ok: true, pending: pending.length });
});

// 触发洞察生成
router.post('/insights/generate', (req, res) => {
  if (insightLock) return res.status(409).json({ error: '洞察生成进行中，请稍后再试' });

  const all = db.readFeedback({ uninsighted: true });
  if (!all.length) return res.status(400).json({ error: '没有待洞察的反馈' });

  // 只取差评（好评 93% 空点击，无分析价值）
  const neg = all.filter(f => f.verdict === 'negative');
  const batch = neg.slice(0, MAX_INSIGHT_BATCH);
  const remaining = all.length - batch.length;

  // 组装 prompt（跳过 sim 为 null 的反馈，不阻塞整批）
  const lines = [];
  const validIds = [];
  for (let i = 0; i < batch.length; i++) {
    const f = batch[i];
    const sim = db.getSimulation(f.simulationId);
    if (!sim || !sim.decision) continue;  // sim 已删除/无决策，跳过
    validIds.push(f.id);
    const cd = sim.collectedData || {};
    const ticket = cd.ticket || {};
    const action = sim.decision.action || '未知';
    const reason = sim.decision.reason || '';
    const confidence = sim.decision.confidence || '';
    const errs = (cd.collectErrors || []).filter(e => !e.includes('跳过（非退货退款类型正常）'));
    const errSummary = errs.length ? `采集异常(${errs.length}): ${errs.map(e => e.split(':')[0]).join(', ')}` : '采集正常';
    const steps = (sim.decision.steps || []).filter(s => s.type === 'branch').map(s => s.text).join(' → ');
    lines.push(`${i+1}. [${f.verdict === 'negative' ? '❌差评' : '✅好评'}] ${f.workOrderNum}
   类型: ${ticket.subOrders ? ticket.subOrders.length : '?'}子订单 | ${ticket.afterSaleReason || '未知'} | ${confidence}
   结论: ${action} — ${reason}
   ${steps ? '路径: ' + steps : ''}
   ${errSummary}
   人工: ${f.reason || '(无)'}`);
  }

  if (!lines.length) return res.status(400).json({ error: '所有待洞察反馈对应的 simulation 已失效' });

  const batchNote = remaining > 0 ? `（剩余 ${remaining} 条下次分析）` : '';

  const prompt = `你是售后工单AI推理系统的规则优化助手。

## 数据
${batch.length} 条差评${batchNote}：

${lines.join('\n\n')}

## 分析要求

1. **差评问题**：哪些推理逻辑错了？根因是什么？（具体场景×判断错误）
2. **规则建议**：针对发现的问题，具体怎么改规则/改代码？

输出：
- 直接分析，不要标题行/元数据行/原始数据罗列
- 使用 ## 二级标题组织
- 每个发现标注涉及工单号`;

  insightLock = true;
  res.json({ ok: true, count: batch.length, remaining });

  (async () => {
    try {
      if (!fs.existsSync(INSIGHTS_DIR)) fs.mkdirSync(INSIGHTS_DIR, { recursive: true });
      const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      const outFile = path.join(INSIGHTS_DIR, `insight-${ts}.md`);

      const claudeBin = path.join(path.dirname(process.execPath), 'claude');
      const result = spawnSync(claudeBin, ['-p', prompt], {
        timeout: 120000, encoding: 'utf8', cwd: BASE, env: { ...process.env },
      });
      const content = (result.stdout || '').trim();

      if (!content || result.status !== 0) {
        const errMsg = (result.stderr || '').trim() || `退出码 ${result.status}`;
        fs.writeFileSync(outFile, `# 洞察报告 ${ts}\n\n> ⚠️ 洞察生成失败：${errMsg}\n\n可点击"重新生成"重试。\n`);
        sse.broadcast('insight-error', { file: path.basename(outFile), error: errMsg });
        console.error('[insight] 生成失败:', errMsg);
        return;
      }

      // 先标记 feedback，再写洞察文件（标记成功但文件写入失败 → 安全：feedback
      // 已被标记，下次不会重复分析；可通过 reset-failed 回滚）
      db.markFeedbackInsighted(validIds);
      fs.writeFileSync(outFile, `# 洞察报告 ${ts}\n\n${content}\n`);

      // 清理历史失败记录文件
      try {
        const failedFiles = fs.readdirSync(INSIGHTS_DIR).filter(f => {
          if (!f.endsWith('.md')) return false;
          const c = fs.readFileSync(path.join(INSIGHTS_DIR, f), 'utf8');
          return c.includes('⚠️ 洞察生成失败') || c.includes('（无输出）');
        });
        failedFiles.forEach(f => fs.unlinkSync(path.join(INSIGHTS_DIR, f)));
        if (failedFiles.length) console.log('[insight] 已清除失败记录:', failedFiles.join(', '));
      } catch (e) { console.error('[insight] 清除失败记录出错:', e.message); }

      sse.broadcast('insight-ready', { file: path.basename(outFile) });
    } catch (e) {
      console.error('[insight]', e.message);
      sse.broadcast('insight-error', { error: e.message });
    } finally {
      insightLock = false;
    }
  })();
});


router.get('/reviews', (req, res) => {
  if (!fs.existsSync(REVIEWS_PATH)) return res.json([]);
  const lines = fs.readFileSync(REVIEWS_PATH, 'utf8').split('\n').filter(Boolean);
  res.json(lines.map(l => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean).reverse());
});

router.post('/reviews', (req, res) => {
  const { title, content } = req.body;
  if (!content) return res.status(400).json({ error: 'content required' });
  const review = { id: `rv-${Date.now()}`, title: title || '复盘', content, createdAt: new Date().toISOString() };
  fs.appendFileSync(REVIEWS_PATH, JSON.stringify(review) + '\n');
  res.json(review);
});

router.delete('/reviews/:id', (req, res) => {
  if (!fs.existsSync(REVIEWS_PATH)) return res.status(404).json({ error: '未找到' });
  const lines = fs.readFileSync(REVIEWS_PATH, 'utf8').split('\n').filter(Boolean);
  const filtered = lines.filter(l => { try { return JSON.parse(l).id !== req.params.id; } catch { return true; } });
  fs.writeFileSync(REVIEWS_PATH, filtered.join('\n') + (filtered.length ? '\n' : ''));
  res.json({ ok: true });
});

// ── SSE ───────────────────────────────────────────────────────────

router.get('/events', (req, res) => {
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.flushHeaders();
  res.write('event: connected\ndata: {}\n\n');
  sse.addClient(res);
});

// ── 账号管理 ──────────────────────────────────────────────────────

router.get('/accounts', (req, res) => {
  try {
    const accounts = JSON.parse(require('fs').readFileSync(ACCOUNTS_FILE, 'utf8'));
    let statusMap = {};
    try { statusMap = JSON.parse(require('fs').readFileSync(ACCOUNT_STATUS_FILE, 'utf8')); } catch(e) {}
    const list = Object.keys(accounts).sort((a, b) => Number(a) - Number(b)).map(num => {
      const a = accounts[num];
      const hasFile = require('fs').existsSync(path.join(SESSIONS_DIR, a.file));
      const st = normalizeAccountStatus(statusMap[num] || {});
      return { num: Number(num), name: a.name, note: a.note, hasFile, scanEnabled: a.scanEnabled !== false, ...st };
    });
    res.json({ ok: true, accounts: list });
  } catch(e) {
    res.status(500).json({ error: e.message });
  }
});

router.post('/accounts/add', async (req, res) => {
  const note = (req.body && req.body.note || '').trim();
  if (!note) return res.status(400).json({ error: 'note is required' });
  try {
    const fs = require('fs');
    const accounts = JSON.parse(fs.readFileSync(ACCOUNTS_FILE, 'utf8'));
    const nums = Object.keys(accounts).map(Number).sort((a, b) => a - b);
    const newNum = nums.length > 0 ? nums[nums.length - 1] + 1 : 1;
    accounts[String(newNum)] = {
      file: `account${newNum}.json`,
      name: `账号${newNum}`,
      note,
      scanEnabled: true,
    };
    fs.writeFileSync(ACCOUNTS_FILE, JSON.stringify(accounts, null, 2));
    await startReloginSession({
      num: newNum,
      sessionsDir: SESSIONS_DIR,
      initializePhone: true,
    });
    res.json({ ok: true, num: newNum, message: `已创建账号${newNum}「${note}」，请在弹出的浏览器中完成登录` });
  } catch(e) {
    res.status(500).json({ error: e.message });
  }
});

router.post('/accounts/:num/relogin', async (req, res) => {
  const num = parseInt(req.params.num, 10);
  if (!num) return res.status(400).json({ error: 'invalid num' });

  try {
    const accounts = JSON.parse(fs.readFileSync(ACCOUNTS_FILE, 'utf8'));
    const initializePhone = shouldInitializePhoneForAccount({
      account: accounts[String(num)],
      sessionsDir: SESSIONS_DIR,
    });
    await startReloginSession({ num, sessionsDir: SESSIONS_DIR, initializePhone });
    res.json({ ok: true, message: `账号${num}登录窗口已打开，登录成功后点击"确认保存"` });
  } catch (e) {
    res.status(500).json({ ok: false, error: e.message });
  }
});

router.post('/accounts/:num/relogin-confirm', async (req, res) => {
  const num = parseInt(req.params.num, 10);
  if (!num) return res.status(400).json({ error: 'invalid num' });

  const portFile = path.join(SESSIONS_DIR, `.relogin-port-${num}`);
  const fsSync = require('fs');
  if (!fsSync.existsSync(portFile)) {
    return res.status(404).json({ ok: false, error: '没有待确认的登录会话，请重新点击"重新登录"' });
  }

  const port = parseInt(fsSync.readFileSync(portFile, 'utf8').trim(), 10);
  try {
    await new Promise((resolve, reject) => {
      const req2 = http.request(
        { hostname: '127.0.0.1', port, path: '/confirm', method: 'POST', timeout: 10000 },
        r2 => { r2.resume(); r2.on('end', resolve); }
      );
      req2.on('error', reject);
      req2.end();
    });

    // session 已保存，设为正常状态（可直接处理工单）
    const accounts = JSON.parse(require('fs').readFileSync(ACCOUNTS_FILE, 'utf8'));
    const note = accounts[String(num)] ? (accounts[String(num)].note || accounts[String(num)].name) : `账号${num}`;
    opQueue.updateAccountStatus(num, { status: 'ok', error: null, note });

    res.json({ ok: true, message: `账号${num} session 已保存` });
  } catch (e) {
    res.status(500).json({ ok: false, error: `确认失败: ${e.message}` });
  }
});

router.post('/accounts/:num/relogin-cancel', async (req, res) => {
  const num = parseInt(req.params.num, 10);
  if (!num) return res.status(400).json({ error: 'invalid num' });

  const portFile = path.join(SESSIONS_DIR, `.relogin-port-${num}`);
  const fsSync = require('fs');
  if (!fsSync.existsSync(portFile)) {
    return res.json({ ok: true, message: `账号${num}没有待确认的登录会话` });
  }

  const port = parseInt(fsSync.readFileSync(portFile, 'utf8').trim(), 10);
  try {
    await new Promise(resolve => {
      const req2 = http.request(
        { hostname: '127.0.0.1', port, path: '/cancel', method: 'POST', timeout: 3000 },
        r2 => { r2.resume(); r2.on('end', resolve); }
      );
      req2.on('error', resolve);
      req2.on('timeout', () => { req2.destroy(); resolve(); });
      req2.end();
    });
  } finally {
    if (fsSync.existsSync(portFile)) fsSync.unlinkSync(portFile);
  }

  res.json({ ok: true, message: `账号${num}已取消登录保存，可重新登录` });
});

// PATCH /api/accounts/:num — 修改账号配置（目前支持 scanEnabled 开关）
router.patch('/accounts/:num', (req, res) => {
  const num = parseInt(req.params.num, 10);
  if (!num) return res.status(400).json({ error: 'invalid num' });
  const fsSync = require('fs');
  let accounts;
  try {
    accounts = JSON.parse(fsSync.readFileSync(ACCOUNTS_FILE, 'utf8'));
  } catch (e) {
    return res.status(500).json({ error: `读取账号配置失败: ${e.message}` });
  }
  const account = accounts[String(num)];
  if (!account) return res.status(404).json({ error: `账号${num}不存在` });

  const { scanEnabled } = req.body || {};
  if (typeof scanEnabled === 'boolean') {
    account.scanEnabled = scanEnabled;
    try {
      fsSync.writeFileSync(ACCOUNTS_FILE, JSON.stringify(accounts, null, 2));
    } catch (e) {
      return res.status(500).json({ error: `写入账号配置失败: ${e.message}` });
    }
    return res.json({ ok: true, num, scanEnabled: account.scanEnabled });
  }
  return res.status(400).json({ error: 'scanEnabled 必须为 boolean' });
});

// [removed-2026-06-16] 删除 POST /accounts/refresh-status：它为每个账号入队 check-session 逐个注入检测，
// = 多账号短时连续登录，踩"禁止同时多 session 登录"风控红线。后台状态改靠扫描工单自然确认 +
// 店铺管理"重新登录"按钮（单账号人工）。check-session op 同步删除。

router.post('/accounts/:num/open', (req, res) => {
  const num = parseInt(req.params.num, 10);
  if (!num) return res.status(400).json({ error: 'invalid num' });
  const fsSync = require('fs');
  let accounts;
  try {
    accounts = JSON.parse(fsSync.readFileSync(ACCOUNTS_FILE, 'utf8'));
  } catch (e) {
    return res.status(500).json({ ok: false, error: `读取账号配置失败: ${e.message}` });
  }
  const account = accounts[String(num)];
  if (!account) return res.status(404).json({ ok: false, error: `账号${num}不存在` });
  if (!fsSync.existsSync(path.join(SESSIONS_DIR, account.file))) {
    return res.status(404).json({ ok: false, error: `账号${num} session 文件不存在，请重新登录` });
  }

  let statusMap = {};
  try { statusMap = JSON.parse(fsSync.readFileSync(ACCOUNT_STATUS_FILE, 'utf8')); } catch(e) {}
  const note = account.note || account.name || `账号${num}`;
  const guard = getAccountOpenGuard(statusMap[String(num)] || {});
  // 异常状态默认拦截；前端已弹窗人工确认（confirmed:true）时放行，
  // 避免「错号被误标异常 → 按钮+后端双重锁死、无法自助恢复」。
  const confirmed = req.body && req.body.confirmed === true;
  if (!guard.ok && !confirmed) {
    opQueue.updateAccountStatus(num, { status: guard.status, error: guard.error, note });
    return res.status(409).json({ ok: false, error: guard.error, needConfirm: true });
  }

  const op = opQueue.enqueue('open-account', `打开账号${num}「${note}」店铺后台`, {
    accountNum: num,
    accountNote: note,
  });
  res.status(202).json({ ok: true, opId: op.id, message: `账号${num}打开后台已入队` });
});

router.post('/accounts/:num/a1-fixed-batch', createA1FixedBatchRouteHandler({
  readAccounts: () => JSON.parse(fs.readFileSync(ACCOUNTS_FILE, 'utf8')),
  readAccountStatus: () => JSON.parse(fs.readFileSync(ACCOUNT_STATUS_FILE, 'utf8')),
  validateSessionFile: ({ accountNum, file }) => validateSessionFile({ accountNum, file, sessionsDir: SESSIONS_DIR }),
  opQueue,
}));

// ── 退货入库 ──────────────────────────────────────────────────────

router.post('/return-inbound/run', (req, res) => {
  const raw = req.body && req.body.trackingNumbers;
  if (!Array.isArray(raw) || raw.length === 0) {
    return res.status(400).json({ error: '无单号' });
  }
  const trackingNumbers = raw.map(s => String(s).trim()).filter(Boolean);
  if (trackingNumbers.length === 0) {
    return res.status(400).json({ error: '单号为空' });
  }
  const op = opQueue.enqueue(
    'return-inbound',
    `退货入库 ${trackingNumbers.length}单`,
    { trackingNumbers }
  );
  res.status(202).json({ ok: true, opId: op.id, count: trackingNumbers.length });
});

module.exports = router;
