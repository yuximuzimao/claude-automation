'use strict';

// ── SSE ───────────────────────────────────────────────────────────
const SHIPPED_STATUSES = ['卖家已发货', '交易成功', '交易关闭'];
let es;
function connectSSE() {
  es = new EventSource('/api/events');
  es.addEventListener('connected', () => {
    setConnected(true);
    loadAllLiveTabs();
    loadWanwuStatus();
    // [stopped-2026-06-16] 定时扫描已停，next-scan-label 已从页面摘除，不再调 loadNextScanTime()。
    loadJlAlerts();
    // 重连后恢复队列面板状态（先同步 lastCompletedOpId，避免弹出历史完成通知）
    api('/op-queue').then(state => {
      if (state.lastCompleted) lastCompletedOpId = state.lastCompleted.id;
      renderQueuePanel(state);
    }).catch(() => {});
  });
  es.onerror = () => setConnected(false);
  es.addEventListener('queue-update', () => { loadLive(); loadSim(); if (currentTab === 'action') loadActionList(); else loadActionBadge(); });
  es.addEventListener('simulation-update', () => { loadLive(); loadSim(); if (currentTab === 'stats') loadStats(); if (currentTab === 'action') loadActionList(); else loadActionBadge(); });
  es.addEventListener('feedback-new', () => { if (currentTab === 'stats') loadStats(); });
  es.addEventListener('cases-update', () => { if (currentTab === 'stats') loadStats(); });
  es.addEventListener('insight-ready', () => { if (currentTab === 'stats') loadStats(); showToast('洞察已生成，已刷新统计页'); });
  es.addEventListener('insight-error', (e) => {
    try { const d = JSON.parse(e.data); showToast('洞察生成失败：' + (d.error || '未知错误') + '，请重新生成', 'error'); } catch {}
    if (currentTab === 'stats') loadStats();
  });
  es.addEventListener('pipeline-update', (e) => {
    loadLive();
    try {
      const data = JSON.parse(e.data || '{}');
      if (data.workOrderNum && (data.stage === 'collecting' || data.stage === 'inferring')) {
        pipelineProgress = { workOrderNum: data.workOrderNum, stage: data.stage };
      } else if (data.stage === 'auto_executing') {
        pipelineProgress = { workOrderNum: data.workOrderNum, stage: 'auto_executing' };
      } else if (data.stage === 'auto_executed') {
        pipelineProgress = null;
        showToast(`⚡ 自动同意退款：${data.workOrderNum}`);
      } else if (data.stage === 'done' || data.stage === 'start' || data.stage === 'error') {
        pipelineProgress = null;
      }
    } catch(e) {}
    renderQueuePanel(lastQueueState);
  });
  es.addEventListener('scan-progress', (e) => {
    try {
      const data = JSON.parse(e.data || '{}');
      if (data.type === 'init') {
        scanProgress = { accounts: data.accounts };
      } else if (scanProgress && data.type === 'start') {
        const acc = scanProgress.accounts.find(a => a.num === data.num);
        if (acc) acc.status = 'scanning';
      } else if (scanProgress && (data.type === 'done' || data.type === 'error')) {
        const acc = scanProgress.accounts.find(a => a.num === data.num);
        if (acc) {
          acc.status = data.type === 'done' ? 'done' : 'error';
          if (data.count !== undefined) acc.count = data.count;
        }
      }
    } catch(e) {}
    renderQueuePanel(lastQueueState);
  });
  es.addEventListener('ticket-progress', (e) => {
    try {
      const data = JSON.parse(e.data || '{}');
      if (data.accountNum && data.workOrderNum) {
        if (!ticketProgress[data.accountNum]) {
          ticketProgress[data.accountNum] = { note: data.note, tickets: {} };
        }
        ticketProgress[data.accountNum].tickets[data.workOrderNum] = data.status;
      }
    } catch(e) {}
    renderQueuePanel(lastQueueState);
  });
  es.addEventListener('op-queue-update', (e) => {
    const state = JSON.parse(e.data || '{}');
    // 扫描刚结束（running 从 scan 变为 null）→ 更新首页提醒（此时 server 已读完缓存）
    const wasScan = lastQueueState && lastQueueState.running && lastQueueState.running.type === 'scan';
    const nowIdle = !state.running;
    if (wasScan && nowIdle) setTimeout(() => loadJlAlerts(), 2000); // 延 2s 确保 fetchAndCacheAlerts 完成
    // 清除已不适用的进度状态
    if (!state.running || state.running.type !== 'scan') scanProgress = null;
    if (!state.running || (state.running.type !== 'pipeline' && state.running.type !== 'reinfer')) pipelineProgress = null;
    if (!state.running || (state.running.type !== 'a1-fixed-batch' && state.running.type !== 'scan')) ticketProgress = {};
    renderQueuePanel(state);
  });
  es.addEventListener('accounts-update', () => {
    if (currentTab === 'accounts') loadAccounts();
  });
  es.addEventListener('wanwu-status', (e) => {
    try { renderWanwuStatus(JSON.parse(e.data || '{}')); } catch { loadWanwuStatus(); }
  });
  es.addEventListener('ri-progress', (e) => {
    try { riOnProgress(JSON.parse(e.data || '{}')); } catch {}
  });
  es.addEventListener('ri-done', (e) => {
    try { riOnDone(JSON.parse(e.data || '{}')); } catch {}
  });
  es.addEventListener('ri-error', (e) => {
    try { riOnError(JSON.parse(e.data || '{}')); } catch {}
  });
}

// ── 队列面板 ─────────────────────────────────────────────────────
let lastCompletedOpId = null;
let queuedSimIds = new Set(); // 当前在队列中（running+queued）的 simId 集合
let lastQueueState = {};      // 缓存最新 queue state，供进度事件触发重绘
let scanProgress = null;      // {accounts: [{num, note, status, count?}]}
let ticketProgress = {};      // {accountNum: {note, tickets: {workOrderNum: status}}}
let pipelineProgress = null;  // {workOrderNum, stage}
function renderScanProgress(progress) {
  if (!progress || !progress.accounts || !progress.accounts.length) return '';
  const items = progress.accounts.map(a => {
    const icon = a.status === 'done' ? '✓' : a.status === 'scanning' ? '⟳' : a.status === 'error' ? '✕' : '○';
    const cls = 'oq-acc oq-acc-' + a.status;
    return `<span class="${cls}">${icon} ${h(a.note)}${a.count !== undefined ? ` (${a.count})` : ''}</span>`;
  }).join('');
  return `<div class="oq-scan-accounts">${items}</div>`;
}

function renderQueuePanel(state) {
  lastQueueState = state || {};
  const { running, queued = [], lastCompleted, paused } = state || {};
  setPausedState(!!paused);
  const badge = document.getElementById('op-queue-badge');
  const dropdown = document.getElementById('op-queue-dropdown');
  if (!badge || !dropdown) return;

  // 更新 queuedSimIds（供卡片渲染判断按钮状态）
  queuedSimIds = new Set();
  if (running && running.params && running.params.simId) queuedSimIds.add(running.params.simId);
  queued.forEach(op => { if (op.params && op.params.simId) queuedSimIds.add(op.params.simId); });

  // 刷新已在队列中的卡片按钮文字
  queuedSimIds.forEach(simId => {
    const btn = document.querySelector(`button[onclick="executeSim('${simId}', this)"]`);
    if (btn && !btn.disabled) { btn.disabled = true; btn.textContent = '排队中…'; }
  });
  const queuedCount = queued.length;
  if (running) {
    badge.textContent = `● 处理中${queuedCount > 0 ? ` +${queuedCount}` : ''}`;
    badge.className = 'running';
  } else {
    badge.textContent = '○ 空闲';
    badge.className = '';
  }

  // 完成通知
  if (lastCompleted && lastCompleted.id !== lastCompletedOpId) {
    lastCompletedOpId = lastCompleted.id;
    if (lastCompleted.status === 'done') {
      const r = lastCompleted.result || {};
      if (lastCompleted.type === 'execute' && !r.skipped) {
        const actionCN = DECISION_LABELS[r.action] || '';
        showToast(`✅ 执行完成：${r.workOrderNum || ''} ${actionCN}`);
        loadLive();
      } else if (lastCompleted.type === 'scan') {
        loadLive();
      } else if (lastCompleted.type === 'pipeline' || lastCompleted.type === 'reinfer') {
        loadLive();
      }
    } else if (lastCompleted.status === 'error') {
      const errMsg = (lastCompleted.result && lastCompleted.result.error) || '未知错误';
      showToast(`❌ ${lastCompleted.label}失败：${errMsg.slice(0, 60)}`, 'error');
      loadLive();
    } else if (lastCompleted.status === 'cancelled') {
      if (lastCompleted.type === 'return-inbound' && _riOpId === lastCompleted.id) {
        riOnStopped();
      } else {
        showToast(`⏹️ 已停止：${lastCompleted.label}`);
      }
      loadLive();
    }
  }

  // 渲染下拉内容
  const rows = [];
  if (running) {
    let progressHtml = '';
    if (running.type === 'scan' && scanProgress) {
      progressHtml = renderScanProgress(scanProgress);
    } else if ((running.type === 'pipeline' || running.type === 'reinfer') && pipelineProgress) {
      const stageMap = { collecting: '采集中', inferring: '推理中', auto_executing: '自动执行中' };
      const stageCN = stageMap[pipelineProgress.stage] || pipelineProgress.stage;
      progressHtml = `<div class="oq-pipeline-status"><span class="oq-pipeline-stage">${stageCN}</span><span class="oq-pipeline-num">${h(pipelineProgress.workOrderNum)}</span></div>`;
    }
    // 工单级别进度（a1-fixed-batch 和 scan 都会产生 ticket-progress 事件）
    let tp = null;
    if (running.type === 'a1-fixed-batch') {
      const accountNum = running.params && running.params.accountNum;
      tp = accountNum ? ticketProgress[String(accountNum)] : null;
    } else if (running.type === 'scan') {
      // scan 轮转多账号，取最近一个有数据的账号进度
      const keys = Object.keys(ticketProgress);
      if (keys.length) tp = ticketProgress[keys[keys.length - 1]];
    }
    if (tp && tp.tickets && Object.keys(tp.tickets).length > 0) {
      const TICKET_STATUS_CN = { pending: '等待中', processing: '处理中', collecting: '采集中', inferring: '推理中', auto_executing: '执行中', auto_executed: '已执行', simulated: '已推理', waiting: '待确认', done: '已完成', gone_from_pending: '已消失' };
      const header = running.type === 'scan' && tp.note ? `<span class="oq-ticket-header">${h(tp.note)}</span>` : '';
      const ticketRows = Object.entries(tp.tickets).map(([num, st]) => {
        const stCN = TICKET_STATUS_CN[st] || st;
        const active = ['processing', 'collecting', 'inferring', 'auto_executing'].includes(st);
        return `<span class="oq-ticket oq-ticket-${st}${active ? ' oq-ticket-active' : ''}">${h(num.slice(-8))} <em>${stCN}</em></span>`;
      }).join('');
      progressHtml += `<div class="oq-ticket-list">${header}${ticketRows}</div>`;
    }
    rows.push(`<div class="op-queue-item op-queue-running">
      <span class="oq-dot">●</span>
      <div class="oq-running-body">
        <span class="oq-label">${h(running.label)}</span>
        ${progressHtml}
      </div>
      <span class="oq-status">运行中</span>
      <button class="oq-cancel oq-force-stop" onclick="cancelOp('${running.id}')" title="强制停止">⏹</button>
    </div>`);
  }
  queued.forEach(op => {
    rows.push(`<div class="op-queue-item">
      <span class="oq-dot">○</span>
      <span class="oq-label">${h(op.label)}</span>
      <button class="oq-cancel" onclick="cancelOp('${op.id}')">✕</button>
    </div>`);
  });
  if (!rows.length) {
    rows.push('<div class="oq-empty">队列为空</div>');
  }
  dropdown.innerHTML = rows.join('');
}

function toggleQueuePanel() {
  const dropdown = document.getElementById('op-queue-dropdown');
  if (dropdown) dropdown.classList.toggle('hidden');
}

async function cancelOp(id) {
  try { await fetch('/api/op-queue/' + id, { method: 'DELETE' }); } catch(e) {}
}

// ── 紧急停止 / 恢复 ───────────────────────────────────────────────
async function emergencyStop() {
  const stopBtn = document.getElementById('emergency-stop-btn');
  if (stopBtn) {
    stopBtn.disabled = true;
    stopBtn.textContent = '⏹ 正在停止…';
  }
  try {
    const r = await fetch('/api/emergency-stop', { method: 'POST' });
    const data = await r.json();
    if (data.verify) {
      const v = data.verify;
      if (v.allClean) {
        showToast('⏹️ 已停止：队列清空，进程已终止');
      } else if (v.stopRequested) {
        showToast('⏹️ 已收到停止指令，正在结束当前步骤');
        for (let attempt = 0; attempt < 50; attempt++) {
          await new Promise(resolve => setTimeout(resolve, 200));
          const state = await api('/op-queue');
          if (!state.running) {
            showToast('⏹️ 已停止：当前操作已结束');
            break;
          }
        }
      } else {
        const issues = [];
        if (!v.queueEmpty) issues.push('队列未完全清空');
        if (!v.runningCleared) issues.push('运行中操作未清除');
        if (v.aliveProcs) issues.push(`${v.aliveProcs.length} 个子进程未退出 (PID: ${v.aliveProcs.join(',')})`);
        showToast(`⚠️ 停止不完整：${issues.join('；')}`, 'error');
      }
    }
  } catch(e) {
    showToast('停止请求失败', 'error');
  } finally {
    if (stopBtn) {
      stopBtn.disabled = false;
      stopBtn.textContent = '🛑 紧急停止';
    }
  }
}

async function resumeSystem() {
  try {
    await fetch('/api/resume', { method: 'POST' });
  } catch(e) {}
}

function setPausedState(paused) {
  const stopBtn = document.getElementById('emergency-stop-btn');
  const resumeBtn = document.getElementById('resume-btn');
  const banner = document.getElementById('paused-banner');
  if (stopBtn) stopBtn.classList.toggle('hidden', paused);
  if (resumeBtn) resumeBtn.classList.toggle('hidden', !paused);
  if (banner) banner.classList.toggle('hidden', !paused);
}

document.addEventListener('click', (e) => {
  const panel = document.getElementById('op-queue-panel');
  if (panel && !panel.contains(e.target)) {
    const dropdown = document.getElementById('op-queue-dropdown');
    if (dropdown) dropdown.classList.add('hidden');
  }
});

function setConnected(ok) {
  document.getElementById('connection-status').className = 'conn-dot ' + (ok ? 'connected' : 'disconnected');
}

function renderWanwuStatus(data = {}) {
  const box = document.getElementById('wanwu-status');
  const text = document.getElementById('wanwu-status-text');
  if (!box || !text) return;
  const status = data.scanning ? 'scanning' : (data.status || 'never');
  const allowed = ['never', 'scanning', 'ok', 'attention', 'error'];
  box.className = `wanwu-status ${allowed.includes(status) ? status : 'error'}`;
  text.textContent = status === 'scanning' ? '扫描中' : (data.message || '等待扫描');

  const details = [];
  if (data.lastSuccessAt) details.push(`上次成功：${new Date(data.lastSuccessAt).toLocaleString('zh-CN')}`);
  if (data.nextScanAt) details.push(`下次扫描：${new Date(data.nextScanAt).toLocaleString('zh-CN')}`);
  if (data.error) details.push(`异常：${data.error}`);
  box.title = details.length ? details.join('\n') : '万物尚未扫描';
}

async function loadWanwuStatus() {
  try {
    renderWanwuStatus(await api('/wanwu-status'));
  } catch(e) {
    renderWanwuStatus({ status: 'error', message: '状态异常', error: e.message });
  }
}

// ── Tab ──────────────────────────────────────────────────────────
let currentTab = 'pending';
const liveTabStoreFilters = { pending: 'all', waiting: 'all' };
async function activateTab(tabKey) {
  const btn = document.querySelector(`.tab-btn[data-tab="${tabKey}"]`);
  const tabEl = document.getElementById('tab-' + tabKey);
  if (!btn || !tabEl) return false;

  currentTab = tabKey;
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
  btn.classList.add('active');
  tabEl.classList.add('active');

  let loadTask = Promise.resolve();
  if (['pending', 'auto', 'waiting-tab'].includes(currentTab)) loadTask = loadAllLiveTabs();
  if (currentTab === 'action') loadTask = loadActionList(); else loadActionBadge();
  if (currentTab === 'return-inbound') { /* 无需加载，等用户操作 */ }
  if (currentTab === 'stats') loadTask = loadStats();
  if (currentTab === 'accounts') loadTask = loadAccounts();
  await loadTask;
  return true;
}

document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => activateTab(btn.dataset.tab));
});

// ── API ──────────────────────────────────────────────────────────
async function api(path, opts = {}) {
  const res = await fetch('/api' + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  return res.json();
}

function h(str) {
  return String(str || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function timeAgo(isoStr) {
  if (!isoStr) return '—';
  const diff = Math.floor((Date.now() - new Date(isoStr)) / 1000);
  if (diff < 60) return `${diff}秒前`;
  if (diff < 3600) return `${Math.floor(diff / 60)}分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}小时前`;
  return `${Math.floor(diff / 86400)}天前`;
}

function liveStoreKey(item) {
  const num = Number(item && item.accountNum);
  return Number.isInteger(num) && num > 0 ? String(num) : null;
}

function liveStoreLabel(item) {
  return (item && item.accountNote) || `账号${item && item.accountNum}`;
}

function setLiveStoreFilter(tabKey, value) {
  liveTabStoreFilters[tabKey] = value || 'all';
  loadAllLiveTabs();
}

function updateLiveStoreFilter(tabKey, items) {
  const select = document.getElementById(`${tabKey}-store-filter`);
  if (!select) return 'all';

  const options = new Map();
  (items || []).forEach(item => {
    const key = liveStoreKey(item);
    if (key && !options.has(key)) options.set(key, liveStoreLabel(item));
  });

  const selected = options.has(liveTabStoreFilters[tabKey]) ? liveTabStoreFilters[tabKey] : 'all';
  liveTabStoreFilters[tabKey] = selected;

  const storeOptions = [...options.entries()]
    .sort((a, b) => Number(a[0]) - Number(b[0]))
    .map(([key, label]) => `<option value="${h(key)}"${key === selected ? ' selected' : ''}>${h(label)}</option>`);
  select.innerHTML = `<option value="all"${selected === 'all' ? ' selected' : ''}>全部</option>` + storeOptions.join('');
  select.value = selected;
  return selected;
}

function applyLiveStoreFilter(tabKey, items) {
  const selected = liveTabStoreFilters[tabKey] || 'all';
  if (selected === 'all') return items;
  return (items || []).filter(item => liveStoreKey(item) === selected);
}

function setScopedCount(elementId, shown, total) {
  const el = document.getElementById(elementId);
  if (!el) return;
  el.textContent = shown === total ? String(total) : `${shown}/${total}`;
}

function getLiveBatchScope(tabKey) {
  const selected = liveTabStoreFilters[tabKey] || 'all';
  const body = { statusScope: tabKey === 'waiting' ? 'waiting' : 'pending' };
  if (selected !== 'all') body.accountNum = Number(selected);
  return body;
}

function getLiveScopeLabel(tabKey) {
  const selected = liveTabStoreFilters[tabKey] || 'all';
  if (selected === 'all') return '全部店铺';
  const select = document.getElementById(`${tabKey}-store-filter`);
  const selectedOption = select && select.selectedOptions && select.selectedOptions[0];
  return selectedOption ? selectedOption.textContent : `账号${selected}`;
}


// ── 重新采集推理 ─────────────────────────────────────────────────
async function reinferSim(simId, btn) {
  const hint = (document.getElementById('fi-' + simId) || {}).value || '';
  if (btn) { btn.disabled = true; btn.textContent = '已加入队列'; }
  try {
    await fetch('/api/simulations/' + simId + '/reinfer', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ hint }),
    });
    showToast(hint ? '已加入队列：根据评价重新推理' : '已加入队列：重新采集推理');
  } catch (e) {
    showToast('操作失败：' + e.message, 'error');
    if (btn) { btn.disabled = false; btn.textContent = '重新采集推理'; }
  }
}

// ── 批量执行 ─────────────────────────────────────────────────────
async function batchExecute() {
  const scope = getLiveBatchScope('pending');
  const scopeLabel = getLiveScopeLabel('pending');
  if (!confirm(`确认批量执行「${scopeLabel}」待确认里的同意退款 + 确定性拒绝工单？（排除等待重查和上报人工）`)) return;
  try {
    const res = await api('/simulations/batch-execute', { method: 'POST', body: JSON.stringify(scope) });
    if (res.error) throw new Error(res.error);
    const count = res.count || 0;
    const msg = count > 0
      ? `已将 ${count} 张工单加入执行队列（同意${res.approveCount || 0}张，拒绝${res.rejectCount || 0}张，范围：${scopeLabel}）`
      : `没有待执行的工单（范围：${scopeLabel}）`;
    showToast(msg);
  } catch (e) {
    showToast('批量执行失败：' + e.message, 'error');
  }
}

// ── 批量重来 ─────────────────────────────────────────────────────
async function batchReprocess(tabKey = 'pending') {
  const scope = getLiveBatchScope(tabKey);
  const scopeLabel = getLiveScopeLabel(tabKey);
  const tabLabel = tabKey === 'waiting' ? '等待重查' : '待确认';
  if (!confirm(`确认重新采集推理「${scopeLabel}」${tabLabel}里的实际工单？`)) return;
  try {
    const res = await api('/queue/batch-reprocess', { method: 'POST', body: JSON.stringify(scope) });
    if (res.error) throw new Error(res.error);
    showToast(`批量重来已加入队列：${res.count || 0} 张（范围：${scopeLabel} / ${tabLabel}）`);
  } catch (e) {
    showToast('操作失败：' + e.message, 'error');
  }
}

// ── 下次扫描时间 ──────────────────────────────────────────────────
// ── 平台警示横幅 ──────────────────────────────────────────────────
function getAlertClass(title) {
  if (title.includes('逾期') || title.includes('超时')) return 'overdue';
  if (title.includes('售后') || title.includes('退款') || title.includes('换货')) return 'aftersale';
  if (title.includes('开票') || title.includes('发票')) return 'invoice';
  return 'default';
}

async function loadJlAlerts() {
  try {
    const data = await api('/jl-alerts');
    const trigger = document.getElementById('jl-alerts-trigger');
    const panel = document.getElementById('jl-alerts-panel');
    const countEl = document.getElementById('jl-alerts-count');
    if (!trigger || !panel) return;

    const byAccount = (data && data.byAccount) || {};
    const rows = Object.values(byAccount).filter(a => a.items && a.items.length > 0);
    const totalItems = rows.reduce((s, a) => s + a.items.length, 0);

    if (!rows.length) {
      trigger.className = 'jl-alerts-trigger hidden';
      panel.className = 'jl-alerts-panel hidden';
      return;
    }

    if (countEl) countEl.textContent = totalItems;
    trigger.className = 'jl-alerts-trigger';

    panel.innerHTML = rows.map(a => {
      const chips = a.items.map(item => {
        const cls = getAlertClass(item.title);
        const m = item.content.match(/您有\s*(\d+)\s*笔/);
        const count = m ? ` ×${m[1]}` : '';
        return `<span class="ja-chip ${cls}"><span class="ja-dot"></span>${item.title}${count}</span>`;
      }).join('');
      return `<div class="ja-row"><span class="ja-label">${h(a.note || `账号${a.num}`)}</span><div class="ja-chips">${chips}</div></div>`;
    }).join('');
  } catch(e) {}
}

function toggleJlAlerts() {
  const panel = document.getElementById('jl-alerts-panel');
  const arrow = document.getElementById('jl-alerts-arrow');
  if (!panel) return;
  const isHidden = panel.classList.contains('hidden');
  panel.className = isHidden ? 'jl-alerts-panel' : 'jl-alerts-panel hidden';
  if (arrow) arrow.textContent = isHidden ? '▴' : '▾';
}

// 点击面板外部收起
document.addEventListener('click', e => {
  const panel = document.getElementById('jl-alerts-panel');
  const trigger = document.getElementById('jl-alerts-trigger');
  if (!panel || panel.classList.contains('hidden')) return;
  if (!panel.contains(e.target) && !trigger.contains(e.target)) {
    panel.className = 'jl-alerts-panel hidden';
    const arrow = document.getElementById('jl-alerts-arrow');
    if (arrow) arrow.textContent = '▾';
  }
});

async function loadNextScanTime() {
  try {
    const data = await api('/scan-status');
    const el = document.getElementById('next-scan-label');
    if (!el) return;
    if (data.nextScanAt) {
      const d = new Date(data.nextScanAt);
      const hh = String(d.getHours()).padStart(2, '0');
      const mm = String(d.getMinutes()).padStart(2, '0');
      el.textContent = `下次扫描 ${hh}:${mm}`;
    }
  } catch(e) {}
}

// ── 扫描工单 ─────────────────────────────────────────────────────
async function scanTickets() {
  // 收集本次扫描范围和跳过的店铺
  const data = await api('/accounts');
  if (!data.ok) { showToast('获取账号列表失败', 'error'); return; }
  const accounts = data.accounts || [];
  const toScan = accounts.filter(a => a.hasFile && a.status === 'ok' && a.scanEnabled !== false);
  const skipped = accounts.filter(a => {
    if (!a.hasFile) return false;
    if (a.status !== 'ok') return true;
    if (a.scanEnabled === false) return true;
    return false;
  });

  // 弹窗确认扫描范围
  let msg = '本次扫描范围：\n\n';
  if (toScan.length > 0) {
    msg += '✓ 将扫描 ' + toScan.length + ' 个店铺：\n';
    msg += toScan.map(a => '  ' + a.note + '（账号' + a.num + '）').join('\n');
  } else {
    msg += '（无符合条件的店铺）';
  }
  if (skipped.length > 0) {
    msg += '\n\n✗ 跳过 ' + skipped.length + ' 个店铺：\n';
    msg += skipped.map(a => {
      const reason = a.scanEnabled === false ? '已关闭扫描' : ('session ' + a.status);
      return '  ' + a.note + '（账号' + a.num + '）— ' + reason;
    }).join('\n');
  }
  msg += '\n\n共扫描 ' + toScan.length + ' 个店铺，跳过 ' + skipped.length + ' 个。确认？';

  if (!confirm(msg)) return;

  const btn = document.getElementById('scan-btn');
  btn.disabled = true;
  btn.textContent = '已提交';
  try {
    await fetch('/api/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    showToast('扫描已加入队列，完成后自动处理');
  } catch (e) {
    showToast('提交失败：' + e.message, 'error');
  }
  setTimeout(() => { btn.textContent = '扫描工单'; btn.disabled = false; }, 2000);
}

async function toggleAccountScan(num, currentEnabled) {
  const newValue = !currentEnabled;
  const res = await api('/accounts/' + num, {
    method: 'PATCH',
    body: JSON.stringify({ scanEnabled: newValue }),
  });
  if (res.ok) {
    showToast('账号' + num + ' 扫描已' + (newValue ? '开启' : '关闭'));
    loadAccounts();
  } else {
    showToast('切换失败：' + (res.error || '未知错误'), 'error');
  }
}

function showToast(msg, type = 'info') {
  const el = document.createElement('div');
  el.style.cssText = `position:fixed;bottom:24px;left:50%;transform:translateX(-50%);
    background:${type==='error'?'#dc2626':'#1f2937'};color:#fff;
    padding:10px 18px;border-radius:8px;font-size:13px;
    box-shadow:0 4px 12px rgba(0,0,0,.2);z-index:999;`;
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

// ── 常量 ─────────────────────────────────────────────────────────
const DECISION_LABELS = { approve: '同意退款', reject: '拒绝退款', escalate: '上报人工', pending: '待推理', skip: '已退款归档' };
const DECISION_ICONS  = { approve: '✅', reject: '❌', escalate: '⚠️', pending: '○', skip: '🔄' };

function decisionDisplayLabel(decision) {
  if (!decision) return DECISION_LABELS.pending;
  return decision.recommendedActionLabel || DECISION_LABELS[decision.action] || decision.action || '待推理';
}
const STATUS_CN = {
  pending: '待采集', collecting: '采集中', collected: '已采集',
  inferring: '推理中', simulated: '已推理', confirmed: '已确认', executed: '已执行', done: '已完成',
  waiting: '等待重查', auto_executing: '自动执行中', auto_executed: '已自动执行',
};

// 解析紧急度为分钟数（用于排序，无法解析则 Infinity）
function parseUrgencyMinutes(urgency) {
  if (!urgency) return Infinity;
  let total = 0;
  const dm = urgency.match(/(\d+)天/); if (dm) total += parseInt(dm[1]) * 1440;
  const hm = urgency.match(/(\d+)小时/); if (hm) total += parseInt(hm[1]) * 60;
  const mm = urgency.match(/(\d+)分/); if (mm) total += parseInt(mm[1]);
  return total || Infinity;
}

// 实时倒计时格式化（从 deadlineAt ISO 时间戳计算）
// 显示总小时数，保留1位小数
function formatCountdown(deadlineAt) {
  if (!deadlineAt) return null;
  const diff = new Date(deadlineAt).getTime() - Date.now();
  if (diff <= 0) return { text: '已过期', className: 'urgency-expired' };
  const totalHours = diff / 3600000;
  const text = totalHours.toFixed(1) + 'h';

  let className = 'urgency-safe';
  if (totalHours < 6) className = 'urgency-critical';
  else if (totalHours < 12) className = 'urgency-warning';
  else if (totalHours < 24) className = 'urgency-caution';

  return { text: text, className: className };
}

// ── 实际工单 ─────────────────────────────────────────────────────
// ── 实际工单（三标签页共享数据源）────────────────────────────────
const AUTO_PAGE_SIZE = 10;
let autoPage = 1;

function renderAutoPagination(page, totalPages, total) {
  const start = (page - 1) * AUTO_PAGE_SIZE + 1;
  const end = Math.min(page * AUTO_PAGE_SIZE, total);
  const canPrev = page > 1;
  const canNext = page < totalPages;
  const pageNums = [];
  for (let i = Math.max(1, page - 2); i <= Math.min(totalPages, page + 2); i++) {
    pageNums.push(i);
  }

  return `
<div class="pagination">
  <span class="pagination-info">第 ${start}–${end} 条，共 ${total} 条</span>
  <div class="pagination-btns">
    <button class="pg-btn" onclick="loadAutoPage(1)" ${!canPrev ? 'disabled' : ''}>«</button>
    <button class="pg-btn" onclick="loadAutoPage(${page - 1})" ${!canPrev ? 'disabled' : ''}>‹</button>
    ${pageNums.map(n => `<button class="pg-btn${n === page ? ' pg-active' : ''}" onclick="loadAutoPage(${n})">${n}</button>`).join('')}
    <button class="pg-btn" onclick="loadAutoPage(${page + 1})" ${!canNext ? 'disabled' : ''}>›</button>
    <button class="pg-btn" onclick="loadAutoPage(${totalPages})" ${!canNext ? 'disabled' : ''}>»</button>
  </div>
</div>`;
}

function loadAutoPage(page) {
  autoPage = page;
  return loadAllLiveTabs();
}

function collectSkuPricingPendingRows(pendingItems, simsByQueueItem) {
  const rows = new Map();
  (pendingItems || []).forEach(item => {
    const sims = simsByQueueItem[item.id] || [];
    const latest = sims[sims.length - 1];
    const pending = latest && latest.decision && latest.decision.skuPricingPending;
    if (!pending || !pending.specCode) return;
    const code = String(pending.specCode);
    const existing = rows.get(code);
    if (existing) {
      if (Number(existing.physicalQty) !== Number(pending.physicalQty)) existing.compositionConflict = true;
      return;
    }
    rows.set(code, {
      specCode: code,
      specName: pending.specName || code,
      physicalQty: Number(pending.physicalQty),
      pricedQty: Number(pending.suggestedPricedQty),
      bundledGiftQty: Number(pending.suggestedBundledGiftQty),
      compositionMismatch: Boolean(pending.compositionMismatch),
      compositionConflict: false,
    });
  });
  return [...rows.values()];
}

function renderSkuPricingPanel(pendingItems, simsByQueueItem) {
  const panel = document.getElementById('sku-pricing-panel');
  if (!panel) return;
  const rows = collectSkuPricingPendingRows(pendingItems, simsByQueueItem);
  if (!rows.length) {
    panel.classList.add('hidden');
    panel.innerHTML = '';
    return;
  }

  panel.classList.remove('hidden');
  panel.innerHTML = `
    <div class="sku-pricing-head">
      <label class="sku-pricing-select-all"><input type="checkbox" id="sku-pricing-select-all" onchange="toggleAllSkuPricing(this.checked)"> 全选</label>
      <span class="sku-pricing-title">SKU计价确认</span>
      <button class="btn-primary btn-sm" onclick="confirmSelectedSkuPricing(this)">确认已勾选</button>
    </div>
    <div class="sku-pricing-rows">
      ${rows.map(row => {
        const encodedCode = encodeURIComponent(row.specCode);
        const encodedName = encodeURIComponent(row.specName);
        const rowClass = row.compositionMismatch || row.compositionConflict ? ' sku-pricing-row-error' : '';
        const title = row.compositionConflict
          ? '同一商品编码在当前工单中读取到不同ERP组成，禁止直接保存'
          : (row.compositionMismatch ? '该商品编码本次ERP组成与历史保存值不同，请重新确认数量' : '');
        return `<div class="sku-pricing-row${rowClass}" data-spec-code="${encodedCode}" data-spec-name="${encodedName}" data-physical-qty="${row.physicalQty}" title="${title}">
          <input type="checkbox" class="sku-pricing-check">
          <div class="sku-pricing-name">${h(row.specName)}</div>
          <label>主品 <input class="sku-pricing-number sku-pricing-paid" type="number" min="1" step="1" value="${Number.isFinite(row.pricedQty) ? row.pricedQty : row.physicalQty}"></label>
          <label>赠品 <input class="sku-pricing-number sku-pricing-gift" type="number" min="0" step="1" value="${Number.isFinite(row.bundledGiftQty) ? row.bundledGiftQty : 0}"></label>
        </div>`;
      }).join('')}
    </div>`;
}

function toggleAllSkuPricing(checked) {
  document.querySelectorAll('#sku-pricing-panel .sku-pricing-check').forEach(input => { input.checked = checked; });
}

async function confirmSelectedSkuPricing(btn) {
  const selected = [...document.querySelectorAll('#sku-pricing-panel .sku-pricing-row')]
    .filter(row => row.querySelector('.sku-pricing-check') && row.querySelector('.sku-pricing-check').checked);
  if (!selected.length) {
    showToast('请先勾选需要确认的SKU', 'error');
    return;
  }

  const entries = [];
  for (const row of selected) {
    const specCode = decodeURIComponent(row.dataset.specCode || '');
    const specName = decodeURIComponent(row.dataset.specName || '');
    const physicalQty = Number(row.dataset.physicalQty);
    const pricedQty = Number(row.querySelector('.sku-pricing-paid').value);
    const bundledGiftQty = Number(row.querySelector('.sku-pricing-gift').value);
    if (!Number.isInteger(pricedQty) || pricedQty <= 0 || !Number.isInteger(bundledGiftQty) || bundledGiftQty < 0) {
      showToast(`${specName}：主品/赠品数量必须填写整数`, 'error');
      return;
    }
    if (pricedQty + bundledGiftQty !== physicalQty) {
      showToast(`${specName}：主品+赠品必须等于ERP实际组成 ${physicalQty}`, 'error');
      return;
    }
    entries.push({ specCode, specName, physicalQty, pricedQty, bundledGiftQty });
  }

  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = '确认中…';
  try {
    const result = await api('/sku-pricing/confirm', {
      method: 'POST',
      body: JSON.stringify({ entries }),
    });
    if (result.error) {
      showToast('确认失败：' + result.error, 'error');
      return;
    }
    showToast(`已保存 ${result.savedCount} 个SKU，并更新 ${result.reinferredCount} 张工单`);
    await loadAllLiveTabs();
  } catch (error) {
    showToast('确认失败：' + error.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

async function loadAllLiveTabs() {
  const [queue, sims] = await Promise.all([
    api('/queue?mode=live'),
    api('/simulations?mode=live'),
  ]);

  const items = (queue.items || []).filter(i => i.status !== 'done');

  items.sort((a, b) => {
    const aMs = a.deadlineAt ? new Date(a.deadlineAt).getTime() : Date.now() + parseUrgencyMinutes(a.urgency) * 60000;
    const bMs = b.deadlineAt ? new Date(b.deadlineAt).getTime() : Date.now() + parseUrgencyMinutes(b.urgency) * 60000;
    return aMs - bMs;
  });

  const simsByQueueItem = {};
  (sims || []).forEach(s => {
    if (!simsByQueueItem[s.queueItemId]) simsByQueueItem[s.queueItemId] = [];
    simsByQueueItem[s.queueItemId].push(s);
  });
  Object.values(simsByQueueItem).forEach(arr =>
    arr.sort((a, b) => new Date(a.createdAt) - new Date(b.createdAt))
  );

  function renderItemWithSequence(item, seqNum) {
    const allSims = simsByQueueItem[item.id] || [];
    const latestSim = allSims[allSims.length - 1] || null;
    const prevSims = allSims.slice(0, -1);
    return renderCard(item, latestSim, 'live', prevSims, seqNum);
  }

  function renderItem(item, idx) {
    return renderItemWithSequence(item, idx + 1);
  }

  const AUTO_STATUSES = ['auto_executed', 'auto_executing'];

  // Tab 1: 待确认
  const pendingItems = items.filter(i => i.status !== 'waiting' && !AUTO_STATUSES.includes(i.status));
  renderSkuPricingPanel(pendingItems, simsByQueueItem);
  updateLiveStoreFilter('pending', pendingItems);
  const visiblePendingItems = applyLiveStoreFilter('pending', pendingItems);
  const simCount = pendingItems.filter(i => i.status === 'simulated').length;
  const pendingTabBadge = document.getElementById('pending-tab-count');
  if (pendingTabBadge) pendingTabBadge.textContent = simCount || '';
  setScopedCount('pending-count', visiblePendingItems.length, pendingItems.length);
  const pendingEl = document.getElementById('pending-list');
  if (pendingEl) pendingEl.innerHTML = visiblePendingItems.length
    ? visiblePendingItems.map(renderItem).join('')
    : '<div class="empty-state">当前店铺筛选下暂无待确认工单。</div>';

  // Tab 2: 已自动执行
  function autoProcessingTime(item) {
    const latestSim = simsByQueueItem[item.id]?.at(-1);
    return Date.parse(latestSim?.autoExecutedAt) || Date.parse(latestSim?.executedAt)
      || Date.parse(latestSim?.createdAt) || Date.parse(item.addedAt) || 0;
  }
  const autoItems = items.filter(i => AUTO_STATUSES.includes(i.status))
    .sort((a, b) => autoProcessingTime(b) - autoProcessingTime(a));
  const autoTabBadge = document.getElementById('auto-tab-count');
  if (autoTabBadge) autoTabBadge.textContent = autoItems.length || '';
  const autoCountEl = document.getElementById('auto-count');
  if (autoCountEl) autoCountEl.textContent = autoItems.length;
  const autoEl = document.getElementById('auto-list');
  if (autoEl) {
    if (autoItems.length) {
      const totalPages = Math.max(1, Math.ceil(autoItems.length / AUTO_PAGE_SIZE));
      autoPage = Math.min(Math.max(1, autoPage), totalPages);
      const autoStart = (autoPage - 1) * AUTO_PAGE_SIZE;
      const autoPageItems = autoItems.slice(autoStart, autoStart + AUTO_PAGE_SIZE);
      const cardsHtml = autoPageItems
        .map((item, idx) => renderItemWithSequence(item, autoStart + idx + 1))
        .join('');
      const pagination = renderAutoPagination(autoPage, totalPages, autoItems.length);
      autoEl.innerHTML = pagination + cardsHtml + pagination;
    } else {
      autoPage = 1;
      autoEl.innerHTML = '<div class="empty-state">暂无自动执行工单。</div>';
    }
  }

  // Tab 3: 等待重查
  const waitingItems = items.filter(i => i.status === 'waiting');
  updateLiveStoreFilter('waiting', waitingItems);
  const visibleWaitingItems = applyLiveStoreFilter('waiting', waitingItems);
  const waitingTabBadge = document.getElementById('waiting-tab-count');
  if (waitingTabBadge) waitingTabBadge.textContent = waitingItems.length || '';
  setScopedCount('waiting-count', visibleWaitingItems.length, waitingItems.length);
  const waitingEl = document.getElementById('waiting-list');
  if (waitingEl) waitingEl.innerHTML = visibleWaitingItems.length
    ? visibleWaitingItems.map(renderItem).join('')
    : '<div class="empty-state">当前店铺筛选下暂无等待重查工单。</div>';
}

// 兼容旧调用（SSE handlers 里仍然叫 loadLive）
function loadLive() { return loadAllLiveTabs(); }

// ── 模拟训练 ─────────────────────────────────────────────────────
async function loadSim() {
  const [queue, sims] = await Promise.all([
    api('/queue?mode=sim'),
    api('/simulations?mode=sim'),
  ]);
  const items = queue.items || [];
  document.getElementById('sim-count').textContent = items.length;

  const simMap = {};
  (sims || []).forEach(s => { simMap[s.queueItemId] = s; });

  const el = document.getElementById('sim-list');
  if (!items.length) {
    el.innerHTML = '<div class="empty-state">暂无训练案例。点击「添加案例」投入新工单，或运行 <code>node simulate.js add</code>。</div>';
    return;
  }
  el.innerHTML = items.map(item => renderCard(item, simMap[item.id], 'sim')).join('');
}

function toggleAddForm() {
  document.getElementById('add-form').classList.toggle('hidden');
}

async function submitAdd() {
  const workOrderNum = document.getElementById('f-workOrderNum').value.trim();
  const accountNum = parseInt(document.getElementById('f-accountNum').value) || null;
  const accountNote = document.getElementById('f-accountNote').value.trim();
  const gtVal = document.getElementById('f-groundTruth').value;
  if (!workOrderNum) { showToast('工单号不能为空', 'error'); return; }
  const res = await api('/queue', {
    method: 'POST',
    body: JSON.stringify({
      workOrderNum, accountNum, accountNote: accountNote || `账号${accountNum}`,
      mode: 'sim', source: 'web',
      groundTruth: gtVal ? { action: gtVal, reason: '', source: 'manual' } : null,
    }),
  });
  if (res.error) { showToast('添加失败：' + res.error, 'error'); return; }
  toggleAddForm();
  loadSim();
  showToast('已添加到训练队列');
}

// ── 历史记录（cases.jsonl）────────────────────────────────────────
const HISTORY_PAGE_SIZE = 10;
let historyPage = 1;

async function loadHistory(page) {
  if (page !== undefined) historyPage = page;
  const offset = (historyPage - 1) * HISTORY_PAGE_SIZE;

  const [result, feedbacks] = await Promise.all([
    api(`/cases?limit=${HISTORY_PAGE_SIZE}&offset=${offset}`),
    api('/feedback?limit=500'),
  ]);

  const cases = result.items || [];
  const total = result.total || 0;
  const totalPages = Math.max(1, Math.ceil(total / HISTORY_PAGE_SIZE));

  const countEl = document.getElementById('history-count');
  if (countEl) countEl.textContent = total;

  // 按工单号建立反馈索引（每个工单只取最新一条）
  const fbByNum = {};
  (feedbacks || []).forEach(f => {
    const existing = fbByNum[f.workOrderNum];
    if (!existing || f.createdAt > existing.createdAt) {
      fbByNum[f.workOrderNum] = f;
    }
  });

  const el = document.getElementById('history-list');
  if (!el) return;
  const historySection = el.closest('details[data-stats-section="history"]');
  if (historySection) historySection.dataset.loaded = 'true';
  if (!total) {
    el.innerHTML = '<div class="empty-state">暂无历史记录。执行实际工单后自动归档，或运行 <code>node simulate.js import</code> 导入案例。</div>';
    return;
  }

  const cardsHtml = cases.map(c => renderHistoryCard(c, fbByNum[c.workOrderNum] || null)).join('');
  el.innerHTML = renderPagination(historyPage, totalPages, total) + cardsHtml + renderPagination(historyPage, totalPages, total);
}

function renderPagination(page, totalPages, total) {
  const start = (page - 1) * HISTORY_PAGE_SIZE + 1;
  const end = Math.min(page * HISTORY_PAGE_SIZE, total);
  const canPrev = page > 1;
  const canNext = page < totalPages;

  const pageNums = [];
  for (let i = Math.max(1, page - 2); i <= Math.min(totalPages, page + 2); i++) {
    pageNums.push(i);
  }

  return `
<div class="pagination">
  <span class="pagination-info">第 ${start}–${end} 条，共 ${total} 条</span>
  <div class="pagination-btns">
    <button class="pg-btn" onclick="loadHistory(1)" ${!canPrev ? 'disabled' : ''}>«</button>
    <button class="pg-btn" onclick="loadHistory(${page - 1})" ${!canPrev ? 'disabled' : ''}>‹</button>
    ${pageNums.map(n => `<button class="pg-btn${n === page ? ' pg-active' : ''}" onclick="loadHistory(${n})">${n}</button>`).join('')}
    <button class="pg-btn" onclick="loadHistory(${page + 1})" ${!canNext ? 'disabled' : ''}>›</button>
    <button class="pg-btn" onclick="loadHistory(${totalPages})" ${!canNext ? 'disabled' : ''}>»</button>
  </div>
</div>`;
}

function renderHistoryCard(c, latestFb) {
  const gt = c.groundTruth;
  const gtAction = gt && gt.action;
  const gtSource = gt && gt.source;

  const gtLabel = c.decision && c.decision.recommendedActionLabel
    ? c.decision.recommendedActionLabel
    : DECISION_LABELS[gtAction];
  const gtBadge = gtAction ? `<span class="decision-tag ${gtAction}">${DECISION_ICONS[gtAction]} ${h(gtLabel || gtAction)}</span>` : '';
  const sourceBadge = `<span class="tag tag-type">${gtSource === 'auto_executed' ? '自动处理' : gtSource === 'batch_executed' ? '批量执行' : gtSource === 'executed' ? '手动执行' : gtSource === 'confirmed_no_action' ? '人工确认无需处理' : gtSource === 'manual_handled' ? '手动归档' : gtSource === 'manual' ? '手动录入' : '导入'}</span>`;

  // 反馈（只取最新一条）
  const fbHtml = latestFb ? `
<div class="hist-fb ${latestFb.verdict}">
  <span>${latestFb.verdict === 'positive' ? '✅ 好评' : '❌ 差评'}</span>
  ${latestFb.reason ? `<span style="margin-left:6px">${h(latestFb.reason)}</span>` : ''}
</div>` : '';

  const historyDecision = c.decision || (gt ? {
    action: gt.action,
    reason: gt.reason,
    confidence: null,
    rulesApplied: [],
    warnings: [],
  } : null);
  const historyBody = c.collectedData
    ? renderBody(
        { status: 'done', type: c.type, workOrderNum: c.workOrderNum, accountNote: c.accountNote },
        { collectedData: c.collectedData, decision: historyDecision },
        'history',
      )
    : (gt && gt.reason && gt.reason !== '待确认'
      ? `<p style="font-size:13px;color:var(--gray-600);margin:4px 0">${h(gt.reason)}</p>`
      : '<p style="font-size:13px;color:var(--gray-400);margin:4px 0">该历史记录未保存采集详情</p>');

  return `
<div class="ticket-card">
  <div class="ticket-header">
    <div class="ticket-main-info">
      <div class="ticket-num">${c.workOrderNum}</div>
      <div class="ticket-account">${h(c.accountNote || '—')}</div>
    </div>
    <div class="ticket-meta">
      ${c.type ? `<span class="tag tag-type">${c.type}</span>` : ''}
      ${sourceBadge}
      ${gtBadge}
    </div>
  </div>
  <div class="ticket-body">
    ${historyBody}
    ${fbHtml}
  </div>
</div>`;
}

// ── 卡片渲染（实际工单 + 模拟训练）──────────────────────────────
function renderCard(item, sim, mode, prevSims = [], seqNum = null) {
  // pending 状态不使用旧 sim 的决策（批量重扫时清掉旧标签）
  const activeSim = item.status === 'pending' ? null : sim;
  const action = activeSim && activeSim.decision && activeSim.decision.action || 'pending';
  const actionLabel = activeSim && activeSim.decision
    ? decisionDisplayLabel(activeSim.decision)
    : DECISION_LABELS.pending;
  const decisionTagHtml = activeSim && activeSim.decision
    ? `<span class="decision-tag ${action}">${DECISION_ICONS[action]} ${h(actionLabel || action)}</span>`
    : ['auto_executed', 'auto_executing'].includes(item.status)
      ? ''
      : `<span class="decision-tag pending">${DECISION_ICONS.pending} ${DECISION_LABELS.pending}</span>`;
  const fbStatus = activeSim && activeSim.feedbackStatus || 'pending';
  const statusClass = 'tag-status-' + item.status;

  const fbTagHtml = mode === 'sim' ? `<span class="fb-tag ${fbStatus}">${{positive:'✅ 正确', negative:'❌ 错误', pending:'待判定'}[fbStatus]}</span>` : '';

  return `
<div class="ticket-card" id="card-${item.id}">
  <div class="ticket-header">
    <div class="ticket-main-info">
      <div class="ticket-num">${seqNum != null ? `<span class="seq-num">#${seqNum}</span> ` : ''}<span class="work-order-id">${item.workOrderNum}</span></div>
      <div class="ticket-account">${h(item.accountNote || '—')}</div>
    </div>
    <div class="ticket-meta">
      ${item.type ? `<span class="tag tag-type">${item.type}</span>` : ''}
      <span class="tag tag-${item.mode}">${item.mode === 'live' ? '实际' : '训练'}</span>
      ${(function(){ if (['auto_executed','auto_executing'].includes(item.status)) return ''; var cd = item.deadlineAt ? formatCountdown(item.deadlineAt) : null; if (cd) return '<span class="tag tag-urgency ' + cd.className + '" data-deadline="' + item.deadlineAt + '">\u23f0 ' + cd.text + '</span>'; return item.urgency ? '<span class="tag tag-urgency">\u23f0 ' + item.urgency + '</span>' : ''; })()}
      <span class="tag ${statusClass}">${STATUS_CN[item.status] || item.status}</span>
      ${decisionTagHtml}
      ${fbTagHtml}
    </div>
  </div>
  <div class="ticket-body">
    ${renderBody(item, sim, mode)}
    ${prevSims.length ? renderPrevSims(prevSims) : ''}
    <div class="ticket-actions">
      ${renderActions(item, sim, mode)}
    </div>
  </div>
</div>`;
}

function renderAutoExecCriteria(sim, item) {
  if (!sim || !sim.autoExecutedAt) return '';
  const ticket = (sim.collectedData && sim.collectedData.ticket) || {};
  const ts = new Date(sim.autoExecutedAt);
  const timeStr = `${(ts.getMonth()+1).toString().padStart(2,'0')}-${ts.getDate().toString().padStart(2,'0')} ${ts.getHours().toString().padStart(2,'0')}:${ts.getMinutes().toString().padStart(2,'0')}`;
  const autoErr = sim.autoExecuteError ? `<div class="auto-exec-err">⚠️ 降级原因：${h(sim.autoExecuteError)}</div>` : '';
  return `
<div class="auto-exec-criteria">
  <div class="auto-exec-criteria-title">⚡ 自动执行依据 <span class="auto-exec-time">${timeStr}</span></div>
  <div class="auto-exec-row">✅ 售后原因：${h(ticket.afterSaleReason || '七天无理由退货')}（非商责）</div>
  <div class="auto-exec-row">✅ ${h(sim.decision && sim.decision.reason || '')}</div>
  <div class="auto-exec-row">✅ 无次品 · 无快递冲突 · 无推理警告</div>
  ${autoErr}
</div>`;
}

function renderBody(item, sim, mode) {
  // 采集中/推理中：优先显示进行中状态，不渲染旧数据（刷新页面后状态仍正确）
  if (['collecting', 'inferring'].includes(item.status)) {
    return `<p style="font-size:13px;padding:4px 0;color:var(--gray-400)">${STATUS_CN[item.status]}…</p>`;
  }
  // pending 状态：显示"待采集"，不渲染旧的 sim 数据（批量重扫时清掉旧信息）
  if (item.status === 'pending') {
    return `<p style="font-size:13px;padding:4px 0"><span style="color:var(--gray-400)">待采集…</span></p>`;
  }
  if (!sim || !sim.collectedData) {
    const message = ['auto_executed', 'auto_executing'].includes(item.status)
      ? '执行状态已保留，但推理明细缺失。请先核对历史备份，再决定是否归档。'
      : mode === 'live'
        ? '暂无可显示的采集明细，请使用页面操作重新采集。'
        : '暂无训练采集明细。';
    return `<p style="font-size:13px;padding:4px 0">${message}</p>`;
  }

  const cd = sim.collectedData;
  const ticket = cd.ticket || {};
  const platformStage = cd.platformStage || item.platformStage || null;
  const errors = (cd.collectErrors || []).filter(e => !e.includes('正常')).length;
  const subOrder = ticket.subOrders && ticket.subOrders[0];
  const allSubOrderIds = (ticket.subOrders || []).map(function(s){ return s.id; }).filter(Boolean).join(', ');
  const allGiftIds = (ticket.gifts || []).map(function(g){ return g.id; }).filter(Boolean).join(', ');
  const shipTrackings = new Set();
  const mainSearches = cd.erpSearches?.length ? cd.erpSearches : [cd.erpSearch];
  const giftSearches = cd.giftErpSearches?.length ? cd.giftErpSearches : [cd.giftErpSearch];
  for (const search of [...mainSearches, ...giftSearches]) {
    for (const row of search?.rows?.rows || []) {
      for (const value of [...(row.trackings || []), row.tracking]) {
        const tracking = String(value ?? '').trim();
        if (tracking) shipTrackings.add(tracking);
      }
    }
  }
  const returnTracking = String(ticket.returnTracking || '').trim();
  for (const pkg of cd.logistics?.packages || []) {
    // 只取包裹的单号字段，避免把退货单号或轨迹正文里的号码当作发货运单。
    const match = pkg?.text?.match(/^[ \t]*(?:发货)?物流单号[：:]\s*([A-Za-z0-9][A-Za-z0-9-]*)(?=\s|$)/m);
    if (match && match[1] !== returnTracking) shipTrackings.add(match[1]);
  }

  // ── 售后申请信息块 ────────────────────────────────────────────
  const applyItems = [
    ['售后原因', ticket.afterSaleReason],
    ['申请金额', ticket.amount ? `¥${ticket.amount}` : null],
    ['支付金额', ticket.payAmount ? `¥${ticket.payAmount}` : null],
    ['标签', ticket.tags && ticket.tags.length ? ticket.tags.join('、') : null],
    ['售后说明', ticket.buyerRemark && ticket.buyerRemark !== '无' ? ticket.buyerRemark : null],
    ['凭证图片', ticket.imageCount ? `${ticket.imageCount} 张（需人工查看）` : null],
  ].filter(([, v]) => v);

  const applyHtml = applyItems.length ? `
<div class="apply-info-section">
  <div class="apply-info-title">买家申请信息</div>
  <div class="ticket-summary">
    ${applyItems.map(([l, v]) => `<div class="summary-item"><span class="summary-label">${l}</span><span class="summary-value apply-value">${h(String(v))}</span></div>`).join('')}
  </div>
</div>` : '';

  // ── 工单数据摘要块 ─────────────────────────────────────────────
  const summaryItems = [
    ['子订单号', allSubOrderIds || null],
    ['货号', subOrder && subOrder.sku],
    ['SKU属性', subOrder && subOrder.attr1],
    ['物流状态', subOrder && subOrder.logistics],
    ['赠品', allGiftIds || null],
    ['退货快递', ticket.returnTracking],
    ['发货快递', [...shipTrackings].join(', ')],
    ['历史售后', ticket.afterSaleCount ? `${ticket.afterSaleCount} 次` : null],
    ['平台阶段', platformStage ? (platformStage.raw || '未读取到') : null],
    ['ERP状态', cd.erpSearch && cd.erpSearch.status],
    ['物流包裹', cd.logistics && cd.logistics.packages && `${cd.logistics.packages.length} 个`],
  ].filter(([, v]) => v);

  const summaryHtml = summaryItems.length ? `
<div class="ticket-summary">
  ${summaryItems.map(([l, v]) => `<div class="summary-item"><span class="summary-label">${l}</span><span class="summary-value">${h(String(v))}</span></div>`).join('')}
</div>` : '';

  const decisionHtml = sim.decision ? `
<div class="decision-box ${sim.decision.action}">
  <div class="decision-box-title">${DECISION_ICONS[sim.decision.action]} ${h(decisionDisplayLabel(sim.decision))}
    ${sim.decision.confidence ? `<span class="confidence-indicator ${sim.decision.confidence}" style="margin-left:6px"></span>` : ''}
    ${sim.decision.aiPowered ? `<span class="ai-badge">🤖 AI</span>` : ''}
  </div>
  <div class="decision-box-reason">${h(sim.decision.reason || '')}</div>
  ${sim.decision.manualInstructions?.length ? `
  <ol class="decision-box-instructions">
    ${sim.decision.manualInstructions.map(instruction => `<li>${h(instruction)}</li>`).join('')}
  </ol>` : ''}
  ${sim.decision.rulesApplied && sim.decision.rulesApplied.length ? `
  <div class="rules-list">
    ${sim.decision.rulesApplied.map(r => `<span class="rule-item">📖 ${h(r.doc)} §${h(r.section||'')}：${h(r.summary||'')}</span>`).join('')}
  </div>` : ''}
  ${sim.decision.warnings && sim.decision.warnings.length ? `<div class="warnings">⚠️ ${h(sim.decision.warnings.join('；'))}</div>` : ''}
</div>` : '';

  const errHtml = errors ? `<div class="collect-errors">⚠️ ${errors} 项采集异常</div>` : '';
  const judgmentHtml = mode === 'sim' ? renderJudgment(item, sim) : '';
  const stepsHtml = sim.decision && sim.decision.steps
    ? renderSteps(sim.decision.steps, !!sim.decision.aiPowered)
    : '';

  const autoExecHtml = (item.status === 'auto_executed' || item.status === 'auto_executing') ? renderAutoExecCriteria(sim, item) : '';
  return [autoExecHtml, decisionHtml, applyHtml, summaryHtml, errHtml, stepsHtml, judgmentHtml].filter(Boolean).join('');
}

function renderActions(item, sim, mode) {
  if (mode === 'sim') {
    return `<button class="btn-ghost" style="margin-left:auto" onclick="deleteItem('${item.id}')">删除</button>`;
  }

  // ── auto_executed：布局与「待确认」一致，操作按钮灰化禁用，好评/差评保留可用 ──
  if (item.status === 'auto_executed' || item.status === 'auto_executing') {
    if (sim && sim.decision) {
      const fbStatus = sim.feedbackStatus || 'pending';
      const fbDone = fbStatus !== 'pending';
      const posActive = fbStatus === 'positive';
      const negActive = fbStatus === 'negative';
      return `
<div class="live-actions">
  <div class="feedback-row">
    <button id="fb-pos-${sim.id}"
      class="btn-positive${posActive ? ' btn-fb-active' : ''}"
      onclick="${posActive ? `revokeFeedback('${sim.id}')` : `selectVerdict('${sim.id}','positive')`}"
      ${negActive ? `style="opacity:0.5"` : ''}>${posActive ? '已好评 ✅' : '好评'}</button>
    <button id="fb-neg-${sim.id}"
      class="btn-negative${negActive ? ' btn-fb-active' : ''}"
      onclick="${negActive ? `revokeFeedback('${sim.id}')` : `selectVerdict('${sim.id}','negative')`}"
      ${posActive ? `style="opacity:0.5"` : ''}>${negActive ? '已差评 ❌' : '差评'}</button>
    <button class="btn-ghost" disabled style="opacity:0.4;cursor:not-allowed">重新采集推理</button>
    <button class="btn-ghost" disabled style="opacity:0.4;cursor:not-allowed">标记等待中</button>
    <button class="btn-primary" disabled style="opacity:0.5;cursor:not-allowed">⚡ 已自动同意退款</button>
    <button class="btn-ghost" onclick="archiveManual('${item.id}','${sim.id}')" title="归档到历史记录并从列表中移除">归档</button>
    <button class="btn-ghost" onclick="openTicket('${item.workOrderNum}',${item.accountNum || 'null'},this)">🔍 查看工单</button>
    <button class="btn-ghost" style="margin-left:auto" onclick="deleteItem('${item.id}')">删除</button>
  </div>
  ${!fbDone ? `<div style="margin-top:4px;display:flex;gap:6px;align-items:center">
    <textarea class="feedback-input" id="fi-${sim.id}" rows="2" placeholder="差评时请说明原因（供后续规则优化）"></textarea>
    <button class="btn-ghost" id="fb-submit-${sim.id}" onclick="submitPendingFeedback('${sim.id}','${item.workOrderNum}','${item.id}')" disabled>提交评价</button>
  </div>` : ''}
</div>`;
    }
    return `<div class="live-actions"><button class="btn-ghost" onclick="openTicket('${item.workOrderNum}',${item.accountNum || 'null'},this)">🔍 查看工单</button></div>`;
  }

  // ── live 模式：新操作区 ───────────────────────────────────────
  if (sim && sim.decision) {
    const fbStatus = sim.feedbackStatus || 'pending';
    const fbDone = fbStatus !== 'pending';   // 已评价过
    const posActive = fbStatus === 'positive';
    const negActive = fbStatus === 'negative';
    const executed = !!sim.executedAt;
    const inQueue = !executed && queuedSimIds.has(sim.id);
    const execErr = !executed && sim.executeError;

    const canReinfer = !executed;
    const isWaitingIntercept = item.status === 'waiting'
      && sim.decision.action === 'reject'
      && sim.decision.waitingRescan === true
      && sim.decision.manualExecutionAllowedWhileWaiting === true
      && sim.decision.reasonCode === 'INTERCEPT_WAITING';
    const earlyWarehouseReject = item.status === 'waiting' && sim.canEarlyRejectWarehouseReturn === true;
    const manualArchiveOnly = sim.decision.action === 'skip' && sim.decision.manualArchiveOnly === true;
    const hasPlatformExecutionAction = sim.decision.action === 'approve' || sim.decision.action === 'reject';
    const canExecute = !executed && !manualArchiveOnly && hasPlatformExecutionAction
      && sim.decision.humanTriggeredExecutionAllowed !== false
      && (item.status !== 'waiting' || isWaitingIntercept || earlyWarehouseReject);
    const humanReviewHint = manualArchiveOnly
      ? '⚠️ 请人工确认后归档'
      : ((sim.decision.requiresHumanReview || sim.decision.manualOnly)
          && sim.decision.humanTriggeredExecutionAllowed !== false
        ? '⚠️ 需人工核对后执行'
        : '');
    return `
<div class="live-actions">
  ${execErr ? `<div class="execute-error-bar">⚠️ 执行失败：${execErr}　<button class="btn-ghost btn-sm" onclick="archiveManual('${item.id}','${sim.id}')">手动归档</button></div>` : ''}
  <div class="feedback-row">
    <button id="fb-pos-${sim.id}"
      class="btn-positive${posActive ? ' btn-fb-active' : ''}"
      onclick="${posActive ? `revokeFeedback('${sim.id}')` : `selectVerdict('${sim.id}','positive')`}"
      ${negActive ? `style="opacity:0.5"` : ''}>${posActive ? '已好评 ✅' : '好评'}</button>
    <button id="fb-neg-${sim.id}"
      class="btn-negative${negActive ? ' btn-fb-active' : ''}"
      onclick="${negActive ? `revokeFeedback('${sim.id}')` : `selectVerdict('${sim.id}','negative')`}"
      ${posActive ? `style="opacity:0.5"` : ''}>${negActive ? '已差评 ❌' : '差评'}</button>
    ${canReinfer ? `<button class="btn-ghost" onclick="reinferSim('${sim.id}',this)">重新采集推理</button>` : ''}
    ${!executed && item.status !== 'waiting' ? `<button class="btn-ghost" onclick="markWaiting('${item.id}',this)" title="下次扫描时自动重新采集">标记等待中</button>` : ''}
    ${item.status === 'waiting' ? `<span style="font-size:12px;color:var(--gray-400);padding:0 6px">⏳ ${isWaitingIntercept ? '等待重查，可人工提前拒绝' : '等待下次扫描重查'}</span>` : ''}
    ${!executed && humanReviewHint ? `<span style="font-size:12px;color:var(--orange);padding:0 6px">${humanReviewHint}</span>` : ''}
    ${canExecute ? `<button class="btn-primary" onclick="executeSim('${sim.id}', this${earlyWarehouseReject ? ', true' : ''})" ${inQueue ? 'disabled' : ''}>${inQueue ? '排队中…' : ((isWaitingIntercept || earlyWarehouseReject) ? '▶ 执行操作（提前拒绝）' : '▶ 执行操作')}</button>` : ''}
    ${!executed && manualArchiveOnly ? `<button class="btn-primary" disabled style="opacity:0.45;cursor:not-allowed" title="当前无需平台操作，请人工确认后手动归档">▶ 执行操作</button>` : ''}
    ${!executed ? `<button class="btn-ghost" onclick="archiveManual('${item.id}','${sim.id}')">手动归档</button>` : ''}
    <button class="btn-ghost" onclick="openTicket('${item.workOrderNum}',${item.accountNum || 'null'},this)">🔍 查看工单</button>
    <button class="btn-ghost" style="margin-left:auto" onclick="deleteItem('${item.id}')">删除</button>
  </div>
  <textarea class="feedback-input" id="fi-${sim.id}" rows="3"
    placeholder="${executed ? '备注（仅记录）' : '评价内容或优化指令，点击「重新采集推理」后生效'}"
    ${fbDone && executed ? 'disabled' : ''}></textarea>
  ${!fbDone ? `<div style="margin-top:4px;text-align:right">
    <button class="btn-ghost" id="fb-submit-${sim.id}" onclick="submitPendingFeedback('${sim.id}','${item.workOrderNum}')" disabled>提交评价</button>
  </div>` : ''}
</div>`;
  }

  // 排队中/采集中/推理中：只显示查看+删除
  return `<div class="live-actions"><button class="btn-ghost" onclick="openTicket('${item.workOrderNum}',${item.accountNum || 'null'},this)">🔍 查看工单</button><button class="btn-ghost" style="margin-left:auto" onclick="deleteItem('${item.id}')">删除</button></div>`;
}

// ── 查看工单（注入账号 + 打开详情页）────────────────────────────
async function openTicket(workOrderNum, accountNum, btn) {
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = '已加入队列';
  try {
    await fetch('/api/open-ticket', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workOrderNum, accountNum }),
    });
    showToast('已加入队列：打开工单详情');
  } catch (e) {
    showToast('提交失败: ' + e.message, 'error');
  }
  setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 2000);
}

// ── 已手动处理归档 ───────────────────────────────────────────────
async function markWaiting(queueItemId, btn) {
  btn.disabled = true;
  const orig = btn.textContent;
  btn.textContent = '标记中…';
  const res = await api('/queue/' + queueItemId + '/mark-waiting', { method: 'POST' });
  if (res.error) { showToast('标记失败：' + res.error, 'error'); btn.disabled = false; btn.textContent = orig; return; }
  showToast('已标记为等待重查，下次扫描时自动重新采集');
  loadLive();
}

async function archiveManual(queueItemId, simId) {
  const card = document.getElementById('card-' + queueItemId);
  const isNoAction = Boolean(card && card.querySelector('button[disabled][title*="无需平台操作"]'));
  const promptText = isNoAction
    ? '确认该工单无需平台操作并归档？\n相同阶段后续扫描不会重复进入待确认，阶段变化后会重新出现。'
    : '确认将该工单标记为「已手动处理」并归档到历史记录？\n归档后将从实际工单列表移除。';
  if (!confirm(promptText)) return;
  try {
    const res = await api('/queue/' + queueItemId + '/archive-manual', {
      method: 'POST',
      body: JSON.stringify({ simId }),
    });
    if (res.error) { showToast('归档失败：' + res.error, 'error'); return; }
    showToast(isNoAction ? '已确认无需处理并归档' : '已归档到历史记录');
    loadLive();
  } catch (e) {
    showToast('归档失败：' + e.message, 'error');
  }
}

async function batchArchiveAutoExec() {
  if (!confirm('将所有已自动执行的工单归档到历史记录？')) return;
  try {
    const res = await api('/queue/batch-archive-auto', { method: 'POST' });
    showToast(`已归档 ${res.count} 条到历史记录`);
    loadLive();
  } catch (e) {
    showToast('批量归档失败：' + e.message, 'error');
  }
}

// ── 推理过程展示 ─────────────────────────────────────────────────
function renderSteps(steps, isAI) {
  if (!steps || !steps.length) return '';
  const ICONS = { read: '📖', check: '🔍', branch: '➤' };
  const stepHtml = steps.map(step => {
    if (step.type === 'read') {
      return `<div class="trace-step trace-read"><span class="trace-icon">${ICONS.read}</span><span class="trace-label">${h(step.label)}</span><span class="trace-value">${step.label === '传入数据摘要' ? `<details><summary>展开查看</summary><pre class="trace-json">${h(step.value)}</pre></details>` : h(String(step.value))}</span></div>`;
    }
    if (step.type === 'check') {
      const ok = step.result === true;
      const no = step.result === false;
      return `<div class="trace-step trace-check ${ok ? 'trace-true' : no ? 'trace-false' : ''}"><span class="trace-icon">${ICONS.check}</span><span class="trace-condition">${h(step.condition)}</span><span class="trace-result">${h(String(step.result))}</span></div>`;
    }
    if (step.type === 'branch') {
      return `<div class="trace-step trace-branch"><span class="trace-icon">${ICONS.branch}</span><span class="trace-text">${h(step.text)}</span></div>`;
    }
    return '';
  }).join('');

  return `
<div class="inference-trace">
  <div class="inference-trace-toggle" onclick="this.parentElement.classList.toggle('open')">
    ${isAI ? '🤖 AI' : '📋 规则'}推理过程 (${steps.length} 步)
    <span class="prev-sim-arrow">▶</span>
  </div>
  <div class="inference-trace-list">${stepHtml}</div>
</div>`;
}

// ── 历史推理记录（实际工单重采集后展示前几次结果）─────────────────
function renderPrevSims(prevSims) {
  const ICONS = { approve: '✅', reject: '❌', escalate: '⚠️' };
  const items = [...prevSims].reverse(); // 最近的在前
  return `
<div class="prev-sim-history">
  <div class="prev-sim-toggle" onclick="this.parentElement.classList.toggle('open')">
    历史推理记录 (${items.length} 次)
    <span class="prev-sim-arrow">▶</span>
  </div>
  <div class="prev-sim-list">
    ${items.map(s => {
      const d = s.decision;
      if (!d) return '';
      const fb = s.feedbackStatus;
      const fbTag = fb === 'positive' ? '<span style="color:var(--green)">好评</span>'
                  : fb === 'negative' ? '<span style="color:var(--red)">差评</span>'
                  : '';
      const hint = s.hint || '';
      return `<div class="prev-sim-item">
        <span class="prev-sim-action ${d.action}">${ICONS[d.action]} ${h(decisionDisplayLabel(d))}</span>
        ${d.aiPowered ? '<span class="ai-badge" style="font-size:10px">🤖</span>' : ''}
        <span class="prev-sim-reason">${h(d.reason || '')}</span>
        ${hint ? `<span class="prev-sim-hint">「${h(hint.slice(0, 40))}${hint.length > 40 ? '…' : ''}」</span>` : ''}
        ${fbTag}
      </div>`;
    }).join('')}
  </div>
</div>`;
}

// ── 内嵌判定（模拟训练专用）──────────────────────────────────────
function renderJudgment(item, sim) {
  if (!sim || !sim.decision) return '';
  const fbStatus = sim.feedbackStatus || 'pending';
  if (fbStatus !== 'pending') {
    return `<div class="judgment-done ${fbStatus}">
      <span class="jud-verdict">${fbStatus === 'positive' ? '✅ 已标记为正确' : '❌ 已标记为错误'}</span>
    </div>`;
  }
  const sid = sim.id.replace(/[^a-z0-9]/gi, '_');
  return `
<div class="judgment-inline">
  <div class="jud-fields">
    <textarea id="rem_${sid}" placeholder="备注（可选）：判定理由、改进建议…" rows="2"></textarea>
    <select id="act_${sid}">
      <option value="">正确答案（如有误）</option>
      <option value="approve">应同意退款</option>
      <option value="reject">应拒绝退款</option>
      <option value="escalate">应上报人工</option>
    </select>
    <input id="doc_${sid}" placeholder="规则文档（如 flow-5.1.md）" />
  </div>
  <div class="jud-btns">
    <button class="btn-green" onclick="judgeInline('${sim.id}','${h(item.workOrderNum)}','positive','${sid}')">✅ 判定正确</button>
    <button class="btn-red"   onclick="judgeInline('${sim.id}','${h(item.workOrderNum)}','negative','${sid}')">❌ 判定错误</button>
  </div>
</div>`;
}

async function judgeInline(simId, workOrderNum, verdict, sid) {
  const reason = (document.getElementById('rem_' + sid) || {}).value || '';
  const suggestedAction = (document.getElementById('act_' + sid) || {}).value || null;
  const doc = ((document.getElementById('doc_' + sid) || {}).value || '').trim() || null;
  if (verdict === 'negative' && !reason) { showToast('请填写备注说明错误原因', 'error'); return; }
  await submitFeedback(simId, workOrderNum, verdict, reason || null, suggestedAction, doc ? { doc } : null);
}


// ── 实际工单操作 ──────────────────────────────────────────────────
async function confirmSim(simId) {
  const res = await api('/simulations/' + simId + '/confirm', { method: 'POST' });
  if (res.error) { showToast('确认失败：' + res.error, 'error'); return; }
  showToast('已确认方案'); loadLive();
}

function showExecResult(btn, success, msg) {
  const container = btn && btn.closest('.live-actions');
  if (!container) { showToast(msg, success ? 'info' : 'error'); return; }
  // 移除之前的结果块
  const prev = container.querySelector('.exec-result');
  if (prev) prev.remove();
  const el = document.createElement('div');
  el.className = 'exec-result ' + (success ? 'exec-success' : 'exec-error');
  const text = document.createElement('span');
  text.textContent = (success ? '✅ ' : '❌ ') + msg;
  el.appendChild(text);
  if (!success) {
    const close = document.createElement('button');
    close.className = 'exec-result-close';
    close.textContent = '×';
    close.onclick = () => el.remove();
    el.appendChild(close);
  }
  container.appendChild(el);
}

async function executeSim(simId, btn, earlyWarehouseReject = false) {
  if (!confirm('确认执行此操作？将真正同意/拒绝退款，不可撤销。')) return;
  const originalButtonText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '已加入队列'; }
  try {
    const res = await fetch('/api/simulations/' + simId + '/execute', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(earlyWarehouseReject ? { earlyWarehouseReject: true } : {}),
    });
    if (res.status === 202) {
      showToast('已加入执行队列，完成后自动刷新');
    } else {
      const data = await res.json().catch(() => ({}));
      if (res.status === 409 && data.alreadyQueued) {
        // 已在队列中，按钮保持禁用
        showToast('已在执行队列中，请稍候');
      } else {
        showToast(data.error || `服务器错误 ${res.status}`, 'error');
        if (btn) { btn.disabled = false; btn.textContent = originalButtonText; }
      }
    }
  } catch (e) {
    showToast('请求失败：' + e.message, 'error');
    if (btn) { btn.disabled = false; btn.textContent = originalButtonText; }
  }
}

async function revokeFeedback(simId) {
  await api('/feedback/' + simId, { method: 'DELETE' });
  loadLive();
}

// 选择好/差评（不立即提交，激活提交按钮）
function selectVerdict(simId, verdict) {
  const posBtn = document.getElementById('fb-pos-' + simId);
  const negBtn = document.getElementById('fb-neg-' + simId);
  const submitBtn = document.getElementById('fb-submit-' + simId);
  if (!posBtn || !negBtn) return;

  // 记录选中状态到 DOM
  posBtn.dataset.selected = verdict === 'positive' ? '1' : '';
  negBtn.dataset.selected = verdict === 'negative' ? '1' : '';

  // 更新按钮样式
  posBtn.className = 'btn-positive' + (verdict === 'positive' ? ' btn-fb-active' : '');
  negBtn.className = 'btn-negative' + (verdict === 'negative' ? ' btn-fb-active' : '');
  posBtn.style.opacity = verdict === 'negative' ? '0.5' : '';
  negBtn.style.opacity = verdict === 'positive' ? '0.5' : '';
  posBtn.textContent = verdict === 'positive' ? '已好评 ✅' : '好评';
  negBtn.textContent = verdict === 'negative' ? '已差评 ❌' : '差评';

  // 更新点击事件为取消选择
  posBtn.onclick = verdict === 'positive'
    ? () => clearVerdict(simId)
    : () => selectVerdict(simId, 'positive');
  negBtn.onclick = verdict === 'negative'
    ? () => clearVerdict(simId)
    : () => selectVerdict(simId, 'negative');

  if (submitBtn) submitBtn.disabled = false;
}

function clearVerdict(simId) {
  const posBtn = document.getElementById('fb-pos-' + simId);
  const negBtn = document.getElementById('fb-neg-' + simId);
  const submitBtn = document.getElementById('fb-submit-' + simId);
  if (posBtn) { posBtn.className = 'btn-positive'; posBtn.style.opacity = ''; posBtn.textContent = '好评'; posBtn.onclick = () => selectVerdict(simId, 'positive'); }
  if (negBtn) { negBtn.className = 'btn-negative'; negBtn.style.opacity = ''; negBtn.textContent = '差评'; negBtn.onclick = () => selectVerdict(simId, 'negative'); }
  if (submitBtn) submitBtn.disabled = true;
}

async function submitPendingFeedback(simId, workOrderNum, queueItemId) {
  const posBtn = document.getElementById('fb-pos-' + simId);
  const verdict = posBtn && posBtn.dataset.selected === '1' ? 'positive' : 'negative';
  const submitBtn = document.getElementById('fb-submit-' + simId);
  if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = '提交中…'; }
  const ok = await submitFeedback(simId, workOrderNum, verdict);
  if (ok) loadLive();
}

// ── 反馈（live 模式：好评/差评 读评价内容框；sim 模式由 judgeInline 直接传参）
async function submitFeedback(simId, workOrderNum, verdict, reason = '', suggestedAction = null, ruleImpact = null) {
  // 通过 ID 同时禁用两个按钮
  const posBtn = document.getElementById('fb-pos-' + simId);
  const negBtn = document.getElementById('fb-neg-' + simId);
  const inputEl = document.getElementById('fi-' + simId);
  if (posBtn) posBtn.disabled = true;
  if (negBtn) negBtn.disabled = true;
  // live 模式：若没有传 reason，则从输入框读取
  if (!reason && inputEl) reason = inputEl.value.trim();
  const res = await api('/feedback', {
    method: 'POST',
    body: JSON.stringify({ simulationId: simId, workOrderNum, verdict, reason, suggestedAction, ruleImpact }),
  });
  if (res.error) {
    showToast('提交失败：' + res.error, 'error');
    if (posBtn) posBtn.disabled = false;
    if (negBtn) negBtn.disabled = false;
    return;
  }
  showToast(verdict === 'positive' ? '已标记好评 ✅' : '已标记差评 ❌');
  return true;
}

async function deleteItem(itemId) {
  if (!confirm('确认删除？')) return;
  await api('/queue/' + itemId, { method: 'DELETE' });
  loadLive(); loadSim();
}

function closeModal() { document.getElementById('modal').classList.add('hidden'); }
document.getElementById('modal').addEventListener('click', e => {
  if (e.target === document.getElementById('modal')) closeModal();
});

// ── 统计复盘 ─────────────────────────────────────────────────────
function hasSpecificFeedbackComment(feedback) {
  return Boolean(String(feedback && feedback.reason || '').trim());
}

const STATS_SECTION_STATE_KEY = 'aftersales.stats.section-state.v1';
const STATS_SECTION_DEFAULTS = { branches: true, insights: false, history: false };

function getStatsSectionState() {
  try {
    return { ...STATS_SECTION_DEFAULTS, ...(JSON.parse(localStorage.getItem(STATS_SECTION_STATE_KEY) || '{}') || {}) };
  } catch {
    return { ...STATS_SECTION_DEFAULTS };
  }
}

function isStatsSectionOpen(key) {
  return !!getStatsSectionState()[key];
}

function saveStatsSectionState(key, open) {
  const state = getStatsSectionState();
  state[key] = !!open;
  try { localStorage.setItem(STATS_SECTION_STATE_KEY, JSON.stringify(state)); } catch {}
}

function bindStatsSectionState(root) {
  root.querySelectorAll('details[data-stats-section]').forEach(section => {
    section.addEventListener('toggle', () => {
      const key = section.dataset.statsSection;
      saveStatsSectionState(key, section.open);
      if (key === 'history' && section.open && section.dataset.loaded !== 'true') {
        historyPage = 1;
        loadHistory();
      }
    });
  });
}

async function loadStats() {
  const [stats, pendingInsight, recentInsights, confData] = await Promise.all([
    api('/stats'),
    api('/feedback?uninsighted=1'),
    api('/insights'),
    api('/auto-exec-confidence'),
  ]);
  const el = document.getElementById('stats-content');
  const accuracy = stats.accuracy !== null ? (stats.accuracy * 100).toFixed(1) + '%' : '—';
  const accuracyClass = stats.accuracy === null ? '' : stats.accuracy >= 0.9 ? 'green' : stats.accuracy < 0.7 ? 'red' : '';

  const cardsHtml = `
<div class="stats-grid">
  <div class="stat-card"><div class="stat-number">${stats.processedTotal||0}</div><div class="stat-label">累计处理工单</div><div class="stat-note">实际工单，按工单号去重</div></div>
  <div class="stat-card"><div class="stat-number">${stats.archivedCount||0}</div><div class="stat-label">已归档记录</div><div class="stat-note">与历史记录口径一致</div></div>
  <div class="stat-card"><div class="stat-number">${stats.feedbackCount||0}</div><div class="stat-label">已人工评价</div><div class="stat-note">每张工单只取最新评价</div></div>
  <div class="stat-card"><div class="stat-number ${accuracyClass}">${accuracy}</div><div class="stat-label">人工评价正确率</div><div class="stat-note">${stats.positive||0} 正确 · ${stats.negative||0} 错误</div></div>
</div>`;

  // 反馈洞察：有说明的好评/差评是待处理材料，生成后的洞察记录是已处理结果。
  const visiblePendingInsight = (pendingInsight || []).filter(hasSpecificFeedbackComment);
  const pendingCount = visiblePendingInsight.length;
  const processedCount = (recentInsights || []).length;
  const insightHtml = `
<details class="chart-section stats-section" data-stats-section="insights" ${isStatsSectionOpen('insights') ? 'open' : ''}>
  <summary class="stats-section-summary">
    <span class="stats-section-title">反馈洞察</span>
    <span class="stats-section-meta">待处理 ${pendingCount} 条 · 已处理 ${processedCount} 次</span>
  </summary>
  <div class="stats-section-body">
    <div class="stats-section-note">有具体说明的好评/差评会进入待处理；通过 Claude Code / Codex 汇总后，只保留洞察记录作为已处理结果。</div>
    ${pendingCount > 0 ? `
    <div class="stats-subheading">待处理反馈</div>
    ${visiblePendingInsight.map(f => `
    <div class="feedback-item" style="margin-bottom:6px">
      <div class="fb-icon">${f.verdict==='positive'?'✅':'❌'}</div>
      <div class="fb-content">
        <div class="fb-num">${f.workOrderNum||'—'}</div>
        <div class="fb-reason">${h(f.reason)}</div>
      </div>
    </div>`).join('')}` : '<div class="stats-section-empty">暂无待处理反馈。</div>'}
    ${processedCount > 0 ? `
    <div class="stats-subheading">已处理洞察</div>
    ${(recentInsights||[]).map(ins => `
    <div style="border:1px solid ${ins.failed ? 'var(--red-300,#fca5a5)' : 'var(--gray-200)'};border-radius:6px;padding:8px 12px;margin-bottom:6px;font-size:13px${ins.failed ? ';background:#fff5f5' : ''}">
      <div style="display:flex;justify-content:space-between;align-items:center">
        <span style="color:${ins.failed ? '#dc2626' : 'var(--gray-500)'}">
          ${ins.failed ? '⚠️ 生成失败 · ' : ''}${ins.createdAt}
        </span>
        <div style="display:flex;gap:6px">
          ${ins.failed ? `<span style="font-size:12px;color:var(--gray-400)">生成失败</span>` : `<button class="btn-ghost" style="font-size:12px;padding:2px 8px" onclick="viewInsight('${ins.file}')">查看全文</button>`}
        </div>
      </div>
      ${ins.failed ? '' : `<div style="margin-top:4px;color:var(--gray-700);white-space:pre-wrap">${h(ins.preview)}…</div>`}
    </div>`).join('')}` : ''}
  </div>
</details>`;

  // 最近 30 天售后分支清单（只读，不自动学习）
  const confHtml = confData && Array.isArray(confData.cases)
    ? renderAfterSalesBranches(confData)
    : '';

  const historyHtml = `
<details class="chart-section stats-section" data-stats-section="history" ${isStatsSectionOpen('history') ? 'open' : ''}>
  <summary class="stats-section-summary">
    <span class="stats-section-title">历史记录</span>
    <span class="stats-section-meta">共 <span id="history-count">—</span> 条 · 每页 ${HISTORY_PAGE_SIZE} 条</span>
  </summary>
  <div class="stats-section-body">
    <div id="history-list"><div class="stats-section-empty">展开后加载历史记录。</div></div>
  </div>
</details>`;

  el.innerHTML = cardsHtml + confHtml + insightHtml + historyHtml;
  bindStatsSectionState(el);
  const historySection = el.querySelector('details[data-stats-section="history"]');
  if (historySection && historySection.open) loadHistory();
}

// ── 最近 30 天售后分支清单 ──────────────────────────────────────────
function renderAfterSalesBranches(report) {
  const statusLabels = {
    enabled: '已授权自动',
    candidate: '可评估自动化',
    manual_only: '仅人工',
  };
  const actionLabels = {
    approve: '同意退款',
    reject: '拒绝退款',
    wait: '等待重查',
    escalate: '人工处理',
    skip: '无操作归档',
  };
  const cases = (report.cases || []).filter(item =>
    item.registered !== false && (item.missingFacts || []).length === 0
  );
  const evidenceSort = (a, b) =>
    Number(b.autoSuccessCount || 0) - Number(a.autoSuccessCount || 0)
    || Number(b.positiveCount || 0) - Number(a.positiveCount || 0)
    || Number(a.negativeCount || 0) - Number(b.negativeCount || 0)
    || Number(b.occurrenceCount || 0) - Number(a.occurrenceCount || 0)
    || String(a.branchLabel || '').localeCompare(String(b.branchLabel || ''), 'zh-CN');
  const tiers = {
    enabled: cases.filter(item => item.automationStatus === 'enabled').sort(evidenceSort),
    candidate: cases.filter(item => item.automationStatus === 'candidate').sort(evidenceSort),
    manual_only: cases
      .filter(item => !['enabled', 'candidate'].includes(item.automationStatus))
      .sort(evidenceSort),
  };

  function splitBranchPath(item) {
    const parts = String(item.branchLabel || '')
      .split('/')
      .map(value => value.trim())
      .filter(Boolean);
    if (parts[0] === item.orderType) parts.shift();
    const result = parts.pop() || actionLabels[item.expectedAction] || '人工处理';
    return { conditions: parts, result };
  }

  function renderBranchCard(item, tier) {
    const path = splitBranchPath(item);
    const conditions = path.conditions.length
      ? path.conditions
        .map(value => `<span class="branch-condition">${h(value)}</span>`)
        .join('<span class="branch-arrow">→</span>')
      : '<span class="branch-condition">无额外条件</span>';
    const notes = (item.notes || [])
      .map(note => `${h(note.value)}（${Number(note.count || 0)}）`)
      .join('；');
    return `<article class="branch-card branch-card-${tier}">
      <div class="branch-card-header">
        <div>
          <div class="branch-card-reason">${h(item.afterSaleReason)}</div>
          <div class="branch-card-type">平台工单类型 · ${h(item.orderType)}</div>
        </div>
        <span class="branch-status ${tier}">${statusLabels[tier]}</span>
      </div>
      <div class="branch-path">
        <div>
          <span class="branch-field-label">必须满足</span>
          <div class="branch-conditions">${conditions}</div>
        </div>
        <div class="branch-outcome">
          <span class="branch-field-label">处理结果</span>
          <strong>${h(path.result)}</strong>
        </div>
      </div>
      <div class="branch-metrics">
        <div><span>出现次数</span><strong>${Number(item.occurrenceCount || 0)}</strong></div>
        <div><span>真实自动成功</span><strong>${Number(item.autoSuccessCount || 0)}</strong></div>
        <div><span>好评</span><strong>${Number(item.positiveCount || 0)}</strong></div>
        <div><span>差评</span><strong>${Number(item.negativeCount || 0)}</strong></div>
        <div><span>执行操作</span><strong>${Number(item.manualExecutedCount || 0)}</strong></div>
        <div><span>手动归档</span><strong>${Number(item.manualArchivedCount || 0)}</strong></div>
        <div><span>确认无需处理</span><strong>${Number(item.confirmedNoActionCount || 0)}</strong></div>
      </div>
      ${notes ? `<div class="branch-notes"><span>历史备注</span>${notes}</div>` : ''}
    </article>`;
  }

  const renderCards = (items, tier) => items.map(item => renderBranchCard(item, tier)).join('');
  const enabledHtml = `<section class="branch-tier branch-tier-enabled">
    <div class="branch-tier-heading"><h4>已授权自动</h4><span>${tiers.enabled.length} 个分支</span></div>
    <div class="branch-card-list">${renderCards(tiers.enabled, 'enabled') || '<div class="branch-tier-empty">暂无已授权分支</div>'}</div>
  </section>`;
  const candidateHtml = `<section class="branch-tier branch-tier-candidate">
    <div class="branch-tier-heading"><h4>可评估自动化</h4><span>${tiers.candidate.length} 个分支</span></div>
    <div class="branch-card-list">${renderCards(tiers.candidate, 'candidate') || '<div class="branch-tier-empty">暂无候选分支</div>'}</div>
  </section>`;
  const manualHtml = `<details class="branch-tier branch-tier-manual">
    <summary class="branch-tier-heading"><h4>仅人工</h4><span>${tiers.manual_only.length} 个分支</span></summary>
    <div class="branch-card-list">${renderCards(tiers.manual_only, 'manual_only') || '<div class="branch-tier-empty">暂无仅人工分支</div>'}</div>
  </details>`;
  const validWorkOrders = cases.reduce(
    (sum, item) => sum + Number(item.occurrenceCount || 0),
    0
  );

  return `<details class="chart-section stats-section" data-stats-section="branches" ${isStatsSectionOpen('branches') ? 'open' : ''}>
    <summary class="stats-section-summary">
      <span class="stats-section-title">售后自动化分支（最近30天）</span>
      <span class="stats-section-meta">有效 ${validWorkOrders} 单 · 已授权 ${tiers.enabled.length} · 可评估 ${tiers.candidate.length} · 仅人工 ${tiers.manual_only.length}</span>
    </summary>
    <div class="stats-section-body">
      <div class="branch-section-note">
        最近30天有效工单 ${validWorkOrders} 单（共 ${Number(report.uniqueWorkOrders || validWorkOrders)} 单，按工单去重）· 已合并当前采集 ${Number(report.totalSimulations || 0)} 条和已归档 ${Number(report.recentArchivedCases || 0)} 条记录 · 正常固定分支 ${cases.length} 个。历史会自动刷新，但不会自动学习或自行开放权限。
      </div>
      <div class="branch-overview">
        <div class="branch-overview-card is-enabled"><div class="branch-overview-value">${tiers.enabled.length}</div><div class="branch-overview-label">已授权自动</div></div>
        <div class="branch-overview-card is-candidate"><div class="branch-overview-value">${tiers.candidate.length}</div><div class="branch-overview-label">可评估自动化</div></div>
      </div>
      ${cases.length
        ? enabledHtml + candidateHtml + manualHtml
        : '<div class="branch-tier-empty">最近30天暂无可评估的正常分支。</div>'}
    </div>
  </details>`;
}

function generateInsights(stats) {
  const insights = [];
  if (!stats.feedbackCount) {
    insights.push({ type: '', title: '暂无足够数据', desc: '完成至少 5 次模拟训练判定后，将自动生成洞察分析。' });
    return insights;
  }
  const acc = stats.accuracy;
  if (acc !== null) {
    if (acc >= 0.9) insights.push({ type: 'ok', title: `正确率 ${(acc*100).toFixed(0)}%，表现良好`, desc: '继续积累案例，关注边缘场景。' });
    else if (acc >= 0.7) insights.push({ type: '', title: `正确率 ${(acc*100).toFixed(0)}%，仍有提升空间`, desc: '建议重点审查错误案例对应的规则文档。' });
    else insights.push({ type: 'warn', title: `正确率 ${(acc*100).toFixed(0)}%，需要重点优化`, desc: '运行 node simulate.js feedback-summary 获取规则修订建议。' });
  }
  const ruleEntries = Object.entries(stats.byRule || {});
  if (ruleEntries.length) {
    const worst = ruleEntries.sort((a,b) => b[1].negative/b[1].total - a[1].negative/a[1].total)[0];
    const err = Math.round(worst[1].negative/worst[1].total*100);
    if (err > 20) insights.push({ type: 'warn', title: `「${worst[0]}」错误率 ${err}%`, desc: `共 ${worst[1].total} 次命中，${worst[1].negative} 次判断错误，建议优先修订。` });
  }
  return insights;
}

// ── 洞察操作 ─────────────────────────────────────────────────────
async function generateInsight(btn) {
  btn.disabled = true;
  btn.textContent = '生成中…';
  try {
    const res = await api('/insights/generate', { method: 'POST' });
    if (res.error) { showToast('洞察失败：' + res.error, 'error'); btn.disabled = false; btn.textContent = '生成洞察'; return; }
    showToast(`已提交 ${res.count} 条反馈，洞察生成中，完成后自动刷新…`);
  } catch(e) {
    showToast('请求失败：' + e.message, 'error');
    btn.disabled = false;
  }
}

async function viewInsight(file) {
  const res = await api('/insights/' + encodeURIComponent(file));
  if (!res || res.error) return;
  const win = window.open('', '_blank');
  win.document.write(`<pre style="font-family:sans-serif;padding:20px;white-space:pre-wrap">${res.content.replace(/</g,'&lt;')}</pre>`);
}

// ── 到期预警横幅（header 常驻） ───────────────────────────────────
function formatAbsTime(iso) {
  var d = new Date(iso);
  var mm = String(d.getMonth() + 1).padStart(2, '0');
  var dd = String(d.getDate()).padStart(2, '0');
  var hh = String(d.getHours()).padStart(2, '0');
  var mi = String(d.getMinutes()).padStart(2, '0');
  return mm + '/' + dd + ' ' + hh + ':' + mi;
}

async function refreshDeadlineAlert() {
  var el = document.getElementById('deadline-alert');
  if (!el) return;
  try {
    var res = await fetch('/api/queue?mode=live');
    if (!res.ok) return;
    var data = await res.json();
    var now = Date.now();
    // 只关注活跃中的工单（pending/simulated/waiting/collecting/inferring）
    var active = (data.items || []).filter(function(i) {
      return ['pending', 'simulated', 'waiting', 'collecting', 'inferring'].includes(i.status) && i.deadlineAt;
    });
    // 只显示下次扫描前会超时的工单（≤6小时，与创建提醒逻辑相同）
    var urgent = active.filter(function(i) { return (new Date(i.deadlineAt) - now) <= 6 * 3600000; });

    if (urgent.length === 0) {
      el.className = 'deadline-alert hidden';
      return;
    }

    // 只显示最紧急的一条
    urgent.sort(function(a, b) { return new Date(a.deadlineAt) - new Date(b.deadlineAt); });
    var i = urgent[0];
    var diff = new Date(i.deadlineAt) - now;
    var h = Math.floor(diff / 3600000);
    var m = Math.floor((diff % 3600000) / 60000);
    var remain = h > 0 ? h + '小时' + (m > 0 ? m + '分' : '') : m + '分钟';

    el.className = 'deadline-alert urgent';
    el.innerHTML = '<span class="da-icon">🚨</span><div class="da-text">' +
      '<div class="da-line1">' + (i.accountNote || '工单') + ' 剩余' + remain + '</div>' +
      '<div class="da-line2">截止 ' + formatAbsTime(i.deadlineAt) + '</div>' +
      '</div>';
  } catch(e) {}
}

// ── 快递行动区 ────────────────────────────────────────────────────
function extractBrand(accountNote) {
  if (!accountNote) return '未知';
  const parts = accountNote.split('-');
  return parts.length > 1 ? parts[parts.length - 1] : accountNote;
}

function groupByBrand(items) {
  const map = {};
  items.forEach(item => {
    const brand = item.brand || '未知';
    if (!map[brand]) map[brand] = [];
    map[brand].push(item);
  });
  return map;
}

function normalizeActionTracking(tracking) {
  return String(tracking || '').trim().toUpperCase();
}

function actionDeadlineMs(deadlineAt) {
  const ms = deadlineAt ? new Date(deadlineAt).getTime() : NaN;
  return Number.isFinite(ms) ? ms : Number.POSITIVE_INFINITY;
}

// 同一运单可能同时关联多张售后工单。快递行动按运单执行，因此一条运单只展示一次，
// 同时保留全部关联工单，避免去重后丢失核对入口。
function dedupeActionItems(items) {
  const records = new Map();
  (items || []).forEach(item => {
    const key = normalizeActionTracking(item && item.tracking);
    if (!key) return;

    let record = records.get(key);
    if (!record) {
      record = {
        primary: { ...item, tracking: String(item.tracking).trim() },
        relatedOrders: [],
        relatedKeys: new Set(),
      };
      records.set(key, record);
    } else if (actionDeadlineMs(item.deadlineAt) < actionDeadlineMs(record.primary.deadlineAt)) {
      record.primary = { ...item, tracking: String(item.tracking).trim() };
    }

    const relationKey = `${item.accountNum || ''}:${item.workOrderNum || ''}`;
    if (!record.relatedKeys.has(relationKey)) {
      record.relatedKeys.add(relationKey);
      record.relatedOrders.push({
        workOrderNum: item.workOrderNum,
        queueItemId: item.queueItemId,
        status: item.status,
        accountNum: item.accountNum,
        accountNote: item.accountNote,
        brand: item.brand,
        deadlineAt: item.deadlineAt,
      });
    }
  });

  return Array.from(records.values()).map(record => ({
    ...record.primary,
    relatedOrders: record.relatedOrders,
  }));
}

function renderActionOrderLinks(item) {
  const relatedOrders = item.relatedOrders && item.relatedOrders.length
    ? item.relatedOrders
    : [{ workOrderNum: item.workOrderNum, queueItemId: item.queueItemId }];
  return relatedOrders.map(related => (
    `<button type="button" class="btn-ghost btn-sm" ` +
    `onclick="jumpToActionWorkOrder('${h(related.queueItemId)}')" ` +
    `title="跳转到工单 ${h(related.workOrderNum)}" ` +
    `style="border:0;background:none;padding:0;color:var(--blue);font-family:'SF Mono','Fira Code',monospace;text-decoration:underline;text-underline-offset:2px">` +
    `${h(related.workOrderNum)}</button>`
  )).join('<span style="color:var(--gray-400)">；</span>');
}

// 从 collectedData 中收集所有需拦截的发货快递单号（主订单+赠品，含分包）
function getShipRows(cd, decision) {
  if (Array.isArray(decision && decision.interceptTrackings) && decision.interceptTrackings.length) {
    return [...new Set(decision.interceptTrackings.filter(Boolean).map(String))];
  }
  const result = [];
  const seen = new Set();
  function addFrom(erpData) {
    const rows = (erpData && erpData.rows && erpData.rows.rows) || [];
    rows.forEach(function(row) {
      if (!SHIPPED_STATUSES.includes(row.status)) return;
      const ts = (row.trackings && row.trackings.length) ? row.trackings : (row.tracking ? [row.tracking] : []);
      ts.forEach(function(t) { if (t && !seen.has(t)) { seen.add(t); result.push(t); } });
    });
  }
  addFrom(cd.erpSearch);
  (cd.erpSearches || []).forEach(addFrom);
  addFrom(cd.giftErpSearch);
  (cd.giftErpSearches || []).forEach(addFrom);
  return result;
}

function classifyActionTracking(cd, tracking) {
  const target = String(tracking || '');
  const texts = [
    ...(((cd && cd.erpLogistics && Array.isArray(cd.erpLogistics.results))
      ? cd.erpLogistics.results : [])
      .filter(result => String(result && result.tracking || '') === target)
      .map(result => result.logisticsText || '')),
    ...(((cd && cd.logistics && Array.isArray(cd.logistics.packages))
      ? cd.logistics.packages : [])
      .filter(pkg => {
        const match = String(pkg && pkg.text || '').match(/物流单号[：:]\s*\n?(\S+)/);
        return match && match[1] === target;
      })
      .map(pkg => pkg.text || '')),
  ].filter(Boolean).map(String);
  if (texts.some(text => /退回商家|安排退回|拒收|退件|退回|到达商家仓库/.test(text))) return 'returned';
  if (texts.some(text => /已签收|签收成功|本人签收|代签收|前台签收|放置门口|投递门口|放门口/.test(text))) return 'signed';
  if (texts.some(text => /驿站待取件|已到驿站|驿站自提|到驿站|投递驿站|快递柜|菜鸟驿站|代收点|丰巢/.test(text))) return 'yizhan';
  if (texts.some(text => /未揽收|等待揽收|尚未揽收/.test(text))) return 'not_picked_up';
  if (texts.some(text => /揽收|在途|派件|入站|到达|离开|运输/.test(text))) return 'transit';
  return 'unknown';
}

function getCourierActionsForSimulation(sim, item) {
  const decision = sim && sim.decision;
  const cd = sim && sim.collectedData || {};
  if (!decision) return [];
  const summaries = (decision.rulesApplied || []).map(rule => String(rule && rule.summary || ''));
  const returnWaitSummaries = new Set([
    '未入库+剩余>12h→等待重查',
    '有记录未入库+剩余>12h→等待重查',
    '未入库+剩余≤12h→拒绝',
    '有记录未入库+剩余≤12h→拒绝',
  ]);
  const returnTracking = String(cd.ticket && cd.ticket.returnTracking || '').trim();
  const returnWaitBranch = returnTracking && (decision.reasonCode === 'WAREHOUSE_NOT_RECEIVED'
    || summaries.some(summary => returnWaitSummaries.has(summary)));
  function includeReturnWait(actions) {
    // 旧记录可能缺字段，也可能由旧生成器错误写成空数组；读取时补齐，不重采、不改原数据。
    if (returnWaitBranch && !actions.some(action => action.type === 'return_wait')) {
      actions.push({ type: 'return_wait', tracking: returnTracking, status: 'waiting_receipt', source: 'customer_return' });
    }
    return actions;
  }
  if (Array.isArray(decision.courierActions)) {
    return includeReturnWait(decision.courierActions.map(action => ({
      ...action,
      status: action.status || classifyActionTracking(cd, action.tracking),
    })));
  }

  // 兼容旧 simulation：只从结构化拦截单号/规则码恢复候选，不再读取 reason 文案。
  const reasonCodes = new Set([
    'INTERCEPT_WAITING',
    'INTERCEPT_TIMEOUT',
    'MIXED_SIGNED_INTERCEPTABLE',
    'GIFT_INTERCEPTABLE_AFTER_MAIN_RETURNED',
  ]);
  const explicit = Array.isArray(decision.interceptTrackings)
    ? [...new Set(decision.interceptTrackings.filter(Boolean).map(String))]
    : [];
  const safeApprove = item && item.type === '仅退款'
    && decision.action === 'approve'
    && summaries.includes('全部ERP行逐行核验通过→同意退款');
  const trackings = explicit.length || reasonCodes.has(decision.reasonCode) || safeApprove
    ? (explicit.length ? explicit : getShipRows(cd, decision))
    : [];
  const actions = trackings.map(tracking => ({
    type: 'intercept',
    tracking,
    status: classifyActionTracking(cd, tracking),
    source: 'legacy-fallback',
  }));
  return includeReturnWait(actions);
}

async function loadActionBadge() {
  try {
    const [queue, sims, dismissed] = await Promise.all([
      api('/queue?mode=live'),
      api('/simulations?mode=live'),
      api('/action-dismissed').catch(() => ({})),
    ]);
    const ACTIVE = ['waiting', 'simulated', 'auto_executed', 'auto_executing'];
    const items = (queue.items || []).filter(i => ACTIVE.includes(i.status));
    const simsByQueueId = {};
    (sims || []).forEach(s => { if (!simsByQueueId[s.queueItemId]) simsByQueueId[s.queueItemId] = []; simsByQueueId[s.queueItemId].push(s); });
    const interceptItems = [];
    const returnItems = [];
    for (const item of items) {
      const allSims = simsByQueueId[item.id] || [];
      const sim = allSims[allSims.length - 1];
      if (!sim || !sim.collectedData || !sim.decision) continue;
      const ticket = sim.collectedData.ticket || {};
      const actions = getCourierActionsForSimulation(sim, item);
      actions.forEach(action => {
        if (action.type === 'intercept' && !['returned', 'signed', 'unknown'].includes(action.status)
          && !(dismissed && dismissed[action.tracking])) {
          interceptItems.push({ tracking: action.tracking, status: action.status });
        }
        if (action.type === 'return_wait' && !(dismissed && dismissed[action.tracking])) {
          returnItems.push({ tracking: action.tracking, status: action.status });
        }
      });
    }
    const count = dedupeActionItems(interceptItems).length + dedupeActionItems(returnItems).length;
    const badgeEl = document.getElementById('action-tab-count');
    if (badgeEl) badgeEl.textContent = count || '';
  } catch(e) {}
}

async function dismissSelected(panelType) {
  const panel = document.querySelector(`.action-panel[data-type="${panelType}"]`);
  if (!panel) return;
  const checked = panel.querySelectorAll('.action-cb:checked');
  if (!checked.length) { showToast('请先勾选要标记的快递单号', 'error'); return; }
  const entries = Array.from(checked).map(cb => ({
    tracking: cb.dataset.tracking,
    type: panelType,
    workOrderNum: cb.dataset.won || '',
  }));
  try {
    await api('/action-dismiss', { method: 'POST', body: JSON.stringify({ entries }) });
    showToast(`已标记 ${entries.length} 条为已处理`);
    loadActionList();
  } catch(e) {
    showToast('标记失败：' + e.message, 'error');
  }
}

async function undismiss(tracking, panelType) {
  try {
    await api('/action-dismiss/' + encodeURIComponent(tracking), { method: 'DELETE' });
    loadActionList();
  } catch(e) {
    showToast('取消标记失败：' + e.message, 'error');
  }
}

function toggleBrandSelect(brandKey) {
  const group = document.querySelector(`.action-brand-group[data-brand-key="${CSS.escape(brandKey)}"]`);
  if (!group) return;
  const cbs = group.querySelectorAll('.action-cb');
  const allChecked = Array.from(cbs).every(cb => cb.checked);
  cbs.forEach(cb => { cb.checked = !allChecked; });
}

async function loadActionList() {
  const [queue, sims, dismissed] = await Promise.all([
    api('/queue?mode=live'),
    api('/simulations?mode=live'),
    api('/action-dismissed').catch(() => ({})),
  ]);

  const ACTIVE = ['waiting', 'simulated', 'pending', 'collecting', 'inferring', 'auto_executed', 'auto_executing'];
  const items = (queue.items || []).filter(i => ACTIVE.includes(i.status));

  const simsByQueueId = {};
  (sims || []).forEach(s => {
    if (!simsByQueueId[s.queueItemId]) simsByQueueId[s.queueItemId] = [];
    simsByQueueId[s.queueItemId].push(s);
  });

  const intercepts = [];          // 待拦截（发出包裹在途）
  const returnsWaiting = [];      // 退货待入库（客户寄回但未入库）
  const dismissedIntercepts = []; // 已标记处理的待拦截
  const dismissedReturns = [];    // 已标记处理的退货

  for (const item of items) {
    const allSims = simsByQueueId[item.id] || [];
    const sim = allSims[allSims.length - 1];
    if (!sim || !sim.collectedData) continue;

    const cd = sim.collectedData;
    const ticket = cd.ticket || {};
    const decision = sim.decision;
    const brand = extractBrand(item.accountNote);
    const base = {
      workOrderNum: item.workOrderNum,
      queueItemId: item.id,
      status: item.status,
      accountNote: item.accountNote,
      brand,
      deadlineAt: item.deadlineAt,
      accountNum: item.accountNum,
    };

    for (const action of getCourierActionsForSimulation(sim, item)) {
      const actionItem = { ...base, tracking: action.tracking, courierStatus: action.status, processed: ['auto_executed', 'auto_executing'].includes(item.status) };
      const marked = dismissed && dismissed[action.tracking];
      if (action.type === 'intercept') {
        if (['returned', 'signed', 'unknown'].includes(action.status)) continue;
        if (marked) dismissedIntercepts.push(actionItem);
        else intercepts.push(actionItem);
      } else if (action.type === 'return_wait') {
        if (marked) dismissedReturns.push(actionItem);
        else returnsWaiting.push(actionItem);
      }
    }
  }

  const uniqueIntercepts = dedupeActionItems(intercepts);
  const uniqueReturnsWaiting = dedupeActionItems(returnsWaiting);
  const uniqueDismissedIntercepts = dedupeActionItems(dismissedIntercepts);
  const uniqueDismissedReturns = dedupeActionItems(dismissedReturns);

  const totalCount = uniqueIntercepts.length + uniqueReturnsWaiting.length;
  const badgeEl = document.getElementById('action-tab-count');
  if (badgeEl) badgeEl.textContent = totalCount || '';
  const countEl = document.getElementById('action-count');
  if (countEl) countEl.textContent = totalCount;

  const el = document.getElementById('action-content');
  if (!el) return;

  if (!uniqueIntercepts.length && !uniqueReturnsWaiting.length && !uniqueDismissedIntercepts.length && !uniqueDismissedReturns.length) {
    el.innerHTML = '<div class="empty-state">暂无需要操作的快递单号。</div>';
    return;
  }

  const interceptSubtitle = uniqueIntercepts.some(item => item.courierStatus === 'logistics_unverified')
    ? '请联系快递核实物流或拦截包裹' : '发出的包裹仍在途，需联系快递拦截';
  el.innerHTML = renderActionPanel('🚨 待拦截快递', interceptSubtitle, uniqueIntercepts, 'intercept', uniqueDismissedIntercepts) +
                 renderActionPanel('📦 退货待入库', '客户已寄回，等待仓库拆包入库确认', uniqueReturnsWaiting, 'return', uniqueDismissedReturns);
}

async function jumpToActionWorkOrder(queueItemId) {
  try {
    const queue = await api('/queue?mode=live');
    const item = (queue.items || []).find(candidate => candidate.id === queueItemId);
    if (!item || item.status === 'done') {
      showToast('该工单已移出当前列表，可在统计复盘的历史记录中查看', 'error');
      return;
    }
    if (['auto_executed', 'auto_executing'].includes(item.status)) {
      await activateTab('auto');
      const autoCard = document.getElementById('card-' + queueItemId);
      if (!autoCard) { showToast('工单状态刚刚发生变化，请刷新后重试', 'error'); return; }
      autoCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
      autoCard.style.outline = '3px solid var(--blue)';
      autoCard.style.outlineOffset = '3px';
      setTimeout(() => { autoCard.style.outline = ''; autoCard.style.outlineOffset = ''; }, 1800);
      return;
    }

    const isWaiting = item.status === 'waiting';
    const targetTab = isWaiting ? 'waiting-tab' : 'pending';
    const filterKey = isWaiting ? 'waiting' : 'pending';
    liveTabStoreFilters[filterKey] = 'all';
    await activateTab(targetTab);

    const card = document.getElementById('card-' + queueItemId);
    if (!card) {
      showToast('工单状态刚刚发生变化，请刷新后重试', 'error');
      return;
    }
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const previousOutline = card.style.outline;
    const previousOffset = card.style.outlineOffset;
    card.style.outline = '3px solid var(--blue)';
    card.style.outlineOffset = '3px';
    setTimeout(() => {
      card.style.outline = previousOutline;
      card.style.outlineOffset = previousOffset;
    }, 1800);
  } catch (error) {
    showToast('工单定位失败：' + error.message, 'error');
  }
}

function renderActionPanel(title, subtitle, items, panelType, dismissedItems = []) {
  if (!items.length && !dismissedItems.length) return '';

  const byBrand = groupByBrand(items.length ? items : []);
  const allTrackings = items.map(i => i.tracking);

  const brandSections = Object.entries(byBrand).map(([brand, list]) => {
    const trackings = list.map(i => i.tracking);
    const brandKey = panelType + '-' + brand;
    const rows = list.map(item => {
      const cd = formatCountdown(item.deadlineAt);
      const urgencyHtml = cd ? `<span class="tag tag-urgency ${cd.className}" style="font-size:10px;padding:1px 6px">⏰ ${cd.text}</span>` : '';
      const statusLabel = {
        not_picked_up: '未揽收',
        transit: '在途',
        yizhan: '驿站待取',
        logistics_unverified: '物流待核实',
      }[item.courierStatus] || '';
      const processedLabel = item.processed ? '<span class="tag tag-type">已自动处理</span>' : '';
      return `<div class="action-tracking-row">
        <input type="checkbox" class="action-cb" data-tracking="${h(item.tracking)}" data-won="${h(item.workOrderNum)}">
        <span class="action-tracking-num">${h(item.tracking)}</span>
        <span class="action-wono" style="display:flex;gap:4px;align-items:center;flex-wrap:wrap">${renderActionOrderLinks(item)}</span>
        ${statusLabel ? `<span class="tag tag-type">${statusLabel}</span>` : ''}
        ${processedLabel}
        ${urgencyHtml}
      </div>`;
    }).join('');

    return `
<div class="action-brand-group" data-brand-key="${h(brandKey)}">
  <div class="action-brand-header">
    <input type="checkbox" class="action-brand-cb" onclick="toggleBrandSelect('${h(brandKey)}')" title="全选此品牌">
    <span class="action-brand-name">${h(brand)}</span>
    <span class="action-brand-count">${list.length} 单</span>
    <button class="btn-ghost btn-sm" data-trackings='${JSON.stringify(trackings)}' onclick="copyFromBtn(this)">复制 ${list.length} 条</button>
  </div>
  <div class="action-tracking-list">
    ${rows}
  </div>
</div>`;
  }).join('');

  const dismissedSection = dismissedItems.length ? `
<details class="action-dismissed-section">
  <summary class="action-dismissed-summary">已标记处理 (${dismissedItems.length}) — 点击展开</summary>
  <div class="action-dismissed-list">
    ${dismissedItems.map(item => `
    <div class="action-tracking-row action-tracking-dismissed">
      <span class="action-tracking-num">${h(item.tracking)}</span>
      <span class="action-wono" style="display:flex;gap:4px;align-items:center;flex-wrap:wrap">${renderActionOrderLinks(item)}</span>
      <span style="font-size:11px;color:var(--gray-400);margin-left:4px">${h(item.brand)}</span>
      <button class="btn-ghost btn-sm" style="margin-left:auto;color:var(--blue);font-size:11px" onclick="undismiss('${h(item.tracking)}','${panelType}')">取消标记</button>
    </div>`).join('')}
  </div>
</details>` : '';

  const headerButtons = items.length ? `
    <button class="btn-ghost" style="padding:5px 12px;font-size:12px" onclick="dismissSelected('${panelType}')">✓ 标记已处理</button>
    <button class="btn-primary" style="padding:5px 12px;font-size:12px" data-trackings='${JSON.stringify(allTrackings)}' onclick="copyFromBtn(this)">全部复制 (${items.length})</button>` : '';

  return `
<div class="action-panel" data-type="${panelType}">
  <div class="action-panel-header">
    <div>
      <span class="action-panel-title">${title}</span>
      <span class="action-panel-count">${items.length} 单</span>
    </div>
    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
      <span style="font-size:12px;color:var(--gray-400)">${subtitle}</span>
      ${headerButtons}
    </div>
  </div>
  <div class="action-brand-sections">
    ${brandSections}
  </div>
  ${dismissedSection}
</div>`;
}

function copyFromBtn(btn) {
  try {
    const trackings = JSON.parse(btn.dataset.trackings || '[]');
    doCopy(trackings, btn);
  } catch(e) { showToast('复制失败：数据解析错误', 'error'); }
}

function doCopy(trackings, btn) {
  const text = trackings.join('\n');
  const orig = btn.textContent;
  function onSuccess() {
    btn.textContent = '已复制 ✓';
    setTimeout(() => { btn.textContent = orig; }, 2000);
  }
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(onSuccess).catch(() => fallbackCopy(text, onSuccess));
  } else {
    fallbackCopy(text, onSuccess);
  }
}

function fallbackCopy(text, cb) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
  document.body.appendChild(ta);
  ta.focus(); ta.select();
  try { document.execCommand('copy'); cb(); } catch(e) { showToast('复制失败，请手动复制', 'error'); }
  document.body.removeChild(ta);
}

// ── 初始化 ────────────────────────────────────────────────────────
connectSSE();
// 检查上次是否有紧急停止
fetch('/api/stop-event').then(r => r.json()).then(ev => {
  if (ev && ev.stoppedAt) {
    const t = new Date(ev.stoppedAt).toLocaleString('zh-CN');
    const interrupted = ev.interrupted ? `（中断: ${ev.interrupted.label}）` : '';
    showToast(`⚠️ 上次紧急停止于 ${t} ${interrupted}`, 'error');
  }
}).catch(() => {});
loadAllLiveTabs();
loadWanwuStatus();
loadActionBadge();
refreshDeadlineAlert();
setInterval(refreshDeadlineAlert, 60000);

// 实时倒计时刷新（每 60 秒更新所有 deadline 元素）
setInterval(function() {
  document.querySelectorAll('[data-deadline]').forEach(function(el) {
    var cd = formatCountdown(el.dataset.deadline);
    if (cd) {
      el.textContent = '\u23f0 ' + cd.text;
      el.className = 'tag tag-urgency ' + cd.className;
    }
  });
}, 60000);

// ── 店铺管理 ─────────────────────────────────────────────────────
const reloginPending = new Set();   // 正在启动窗口（等待后端返回 port）
const reloginConfirm = new Set();   // 窗口已打开，等待用户点击"确认保存"
const reloginCancelling = new Set(); // 正在等待后端确认取消完成

async function loadAccounts() {
  const el = document.getElementById('accounts-list');
  if (!el) return;
  const data = await api('/accounts');
  if (!data.ok) { el.innerHTML = `<p style="color:red">加载失败</p>`; return; }
  const accounts = data.accounts || [];
  const expiredCount = accounts.filter(a => a.status === 'expired' || a.status === 'error').length;
  const badge = document.getElementById('accounts-tab-count');
  if (badge) badge.textContent = expiredCount > 0 ? expiredCount : '';

  el.innerHTML = accounts.map(a => {
    const statusKey = !a.hasFile ? 'unknown' : (a.status || 'unknown');
    const statusLabel = { ok: '正常', expired: '登录失效', error: '扫描异常', unknown: '未扫描' }[statusKey] || '未知';
    const isPending = reloginPending.has(a.num);
    const isConfirm = reloginConfirm.has(a.num);
    const isCancelling = reloginCancelling.has(a.num);
    const showReloginBtn = AccountReloginState.shouldShowReloginButton(a);
    const fixedBatchBtn = AccountReloginState.shouldShowA1FixedBatchButton(a)
      ? AccountReloginState.renderA1FixedBatchButton(a.num)
      : '';
    const lastScan = a.lastScan ? new Date(a.lastScan).toLocaleString('zh-CN', { month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit' }) : '—';
    let reloginBtn = '';
    if (showReloginBtn) {
      if (isCancelling) {
        reloginBtn = AccountReloginState.renderCancellingReloginControl();
      } else if (isPending) {
        reloginBtn = `<button class="btn-relogin pending" disabled>启动中...</button>`;
      } else if (isConfirm) {
        reloginBtn = AccountReloginState.renderConfirmReloginControls(a.num);
      } else {
        reloginBtn = `<button class="btn-relogin" onclick="reloginAccount(${a.num})">${!a.hasFile ? '添加登录' : '重新登录'}</button>`;
      }
    }
    return `<div class="account-card status-${statusKey}">
      <div class="account-header">
        <span class="account-num">账号${a.num}</span>
        <span class="account-status-tag ${statusKey}">${statusLabel}</span>
      </div>
      <div class="account-note">${h(a.note || a.name)}</div>
      <div class="account-meta">上次扫描：${lastScan}${a.status === 'ok' && a.count !== undefined ? `　工单：${a.count}` : ''}</div>
      ${a.error ? `<div class="account-error">${h(a.error)}</div>` : ''}
      <div class="account-actions">
        ${a.hasFile ? `<button class="btn-ghost btn-sm" onclick="openAccountStore(${a.num}, '${statusKey}')">打开店铺后台</button>` : ''}
        ${fixedBatchBtn}
        ${reloginBtn}
      </div>
      <div class="account-scan-toggle">
        <span class="scan-toggle-label">🔍 扫描</span>
        <button class="btn-scan-toggle ${a.scanEnabled !== false ? 'on' : 'off'}"
          onclick="toggleAccountScan(${a.num}, ${a.scanEnabled !== false})"
          title="${a.scanEnabled !== false ? '点击关闭扫描' : '点击开启扫描'}">
          ${a.scanEnabled !== false ? '●━━━ 已开启' : '○─── 已关闭'}
        </button>
      </div>
    </div>`;
  }).join('');
}

async function reloginAccount(num) {
  reloginPending.add(num);
  loadAccounts();
  const res = await api(`/accounts/${num}/relogin`, { method: 'POST' });
  reloginPending.delete(num);
  if (!res.ok) {
    showToast(res.error || `账号${num}登录窗口启动失败`);
    loadAccounts();
    return;
  }
  showToast(res.message || `账号${num}登录窗口已打开`);
  reloginConfirm.add(num);
  loadAccounts();
}

async function confirmRelogin(num) {
  reloginConfirm.delete(num);
  loadAccounts();
  const res = await api(`/accounts/${num}/relogin-confirm`, { method: 'POST' });
  if (res.ok) {
    showToast(res.message || `账号${num} session 已保存`);
    setTimeout(loadAccounts, 1000);
  } else {
    showToast(res.error || `账号${num}确认失败`);
    if (AccountReloginState.shouldKeepConfirmAfterError(res)) {
      reloginConfirm.add(num);
    }
    loadAccounts();
  }
}

async function cancelRelogin(num, button) {
  reloginPending.delete(num);
  const res = await AccountReloginState.runReloginCancellation({
    num,
    button,
    cancelling: reloginCancelling,
    confirm: reloginConfirm,
    requestCancel: () => api(`/accounts/${num}/relogin-cancel`, { method: 'POST' }),
  });
  if (res.ignored) return;
  if (!res.ok) {
    showToast(res.error || `账号${num}取消登录失败`);
  } else {
    showToast(res.message || `账号${num}已取消登录保存`);
  }
  loadAccounts();
}

// [removed-2026-06-16] 删除 checkAccountsStatus：刷新状态按钮逻辑（多账号连续注入检测=风控红线）。
// 账号状态改靠扫描工单自然确认 + 店铺管理"重新登录"按钮（单账号人工）。

async function openAccountStore(num, statusKey) {
  const abnormal = statusKey === 'expired' || statusKey === 'error';
  if (abnormal) {
    const label = { expired: '登录失效', error: '扫描异常' }[statusKey] || '异常';
    const okToOpen = confirm(
      `账号${num}当前状态为「${label}」，可能登录已失效。\n\n` +
      `确认仍要打开店铺后台吗？\n` +
      `（若打开后页面要求重新登录，请改用「重新登录」按钮）`
    );
    if (!okToOpen) return;
  }
  const res = await api(`/accounts/${num}/open`, {
    method: 'POST',
    body: JSON.stringify({ confirmed: abnormal }),
  });
  if (res.ok) showToast(res.message || `已打开账号${num}店铺后台`);
  else {
    showToast(res.error || `账号${num}店铺后台打开失败`, 'error');
    loadAccounts();
  }
}

async function runA1FixedBatch(num, btn) {
  const okToRun = confirm(
    `确认处理账号${num}的工单吗？\n\n` +
    `将采集当前48小时内工单，符合自动执行条件的工单会直接执行（同意或拒绝退款），其余写入待确认。`
  );
  if (!okToRun) return;
  const originalText = btn ? btn.textContent : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = '入队中...';
  }
  const res = await api(`/accounts/${num}/a1-fixed-batch`, { method: 'POST' });
  if (res.ok) {
    showToast(res.message || `账号${num}工单处理已入队`);
    api('/op-queue').then(renderQueuePanel).catch(() => {});
  } else {
    showToast(res.error || `账号${num}工单处理入队失败`, 'error');
  }
  if (btn) {
    btn.disabled = false;
    btn.textContent = originalText || '处理工单';
  }
}

async function addNewAccount() {
  const note = prompt('请输入新店铺备注（如：店铺名-品牌）：');
  if (!note || !note.trim()) return;
  const res = await api('/accounts/add', { method: 'POST', body: JSON.stringify({ note: note.trim() }) });
  if (res.ok) {
    showToast(res.message || '新店铺已创建，正在启动登录窗口');
    AccountReloginState.registerCreatedAccountConfirmation(res, reloginConfirm);
    loadAccounts();
  } else {
    showToast(res.error || '创建失败', 'error');
  }
}

// ── 退货入库 ─────────────────────────────────────────────────────

// 存储本次输入顺序（供结果对齐）
let _riInputList = [];
// 存储已完成结果（按输入顺序，tracking → status）
let _riResults = {};
// 当前退货入库队列操作，用于“当前单完成后停止”
let _riOpId = null;
let _riStopRequested = false;
let _riCurrentTracking = null;

async function riRun() {
  const raw = document.getElementById('ri-input').value;
  const list = raw
    .split(/[\n,，\s]+/)
    .map(s => s.trim())
    .filter(Boolean);
  if (list.length === 0) { showToast('请先粘贴快递单号', 'error'); return; }

  _riInputList = list;
  _riResults = {};
  _riOpId = null;
  _riStopRequested = false;
  _riCurrentTracking = null;

  // 禁用按钮
  const btn = document.getElementById('ri-run-btn');
  btn.disabled = true;
  btn.textContent = '处理中...';

  // 显示进度区，隐藏结果区
  const prog = document.getElementById('ri-progress');
  prog.style.display = 'block';
  prog.innerHTML = `<span style="color:#888">正在提交 ${list.length} 个单号...</span>`;
  document.getElementById('ri-results').innerHTML = '';

  try {
    const res = await api('/return-inbound/run', {
      method: 'POST',
      body: JSON.stringify({ trackingNumbers: list }),
    });
    if (!res.ok) {
      showToast(res.error || '提交失败', 'error');
      riResetBtn();
      return;
    }
    _riOpId = res.opId || null;
    const stopBtn = document.getElementById('ri-stop-btn');
    if (stopBtn) stopBtn.disabled = !_riOpId;
    // 后续由 SSE 驱动
  } catch(e) {
    showToast('请求失败: ' + e.message, 'error');
    riResetBtn();
  }
}

function riResetBtn() {
  const btn = document.getElementById('ri-run-btn');
  btn.disabled = false;
  btn.textContent = '开始处理';
  const stopBtn = document.getElementById('ri-stop-btn');
  if (stopBtn) {
    stopBtn.disabled = true;
    stopBtn.textContent = '停止';
  }
  _riOpId = null;
  _riStopRequested = false;
  _riCurrentTracking = null;
}

function riRenderResults() {
  const el = document.getElementById('ri-results');
  if (!el || _riInputList.length === 0) return;

  const rows = _riInputList.map((tracking, i) => {
    let status = _riResults[tracking];
    if (!status) {
      if (tracking === _riCurrentTracking) {
        status = _riStopRequested ? '处理中（本条完成后停止）' : '处理中';
      } else {
        status = '待处理';
      }
    }
    let cls = '';
    if (status === '已入库') cls = 'color:#389e0d';
    else if (status === '未出库无需入库' || status === '待处理') cls = 'color:#888';
    else if (status.startsWith('错误')) cls = 'color:#cf1322';
    else if (status.startsWith('处理中')) cls = 'color:#1677ff';
    return `<tr>
      <td style="color:#bbb;padding:5px 10px;font-size:12px">${i+1}</td>
      <td style="font-family:monospace;font-size:12px;padding:5px 10px">${h(tracking)}</td>
      <td style="padding:5px 10px;font-size:13px;${cls}">${h(status)}</td>
    </tr>`;
  }).join('');

  const copyText = _riInputList.map(t => _riResults[t] || '未处理').join('\n');
  el.innerHTML = `
    <div style="margin-bottom:8px">
      <button onclick="riCopyResults()" class="btn-ghost" style="font-size:12px">复制结果列（粘贴到WPS J列）</button>
    </div>
    <table style="width:100%;border-collapse:collapse;font-size:13px;background:#fff;border-radius:6px;overflow:hidden;box-shadow:0 1px 4px rgba(0,0,0,.06)">
      <thead><tr style="background:#fafafa;color:#666;font-size:12px">
        <th style="padding:7px 10px;text-align:left">#</th>
        <th style="padding:7px 10px;text-align:left">快递单号</th>
        <th style="padding:7px 10px;text-align:left">状态</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <textarea id="ri-copy-buf" style="position:absolute;left:-9999px;opacity:0">${h(copyText)}</textarea>`;
}

async function riStop() {
  if (!_riOpId || _riStopRequested) return;
  _riStopRequested = true;
  const opId = _riOpId;
  const stopBtn = document.getElementById('ri-stop-btn');
  if (stopBtn) { stopBtn.disabled = true; stopBtn.textContent = '停止中...'; }
  riRenderResults();

  try {
    const res = await fetch('/api/op-queue/' + encodeURIComponent(opId), { method: 'DELETE' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || '停止失败');

    const stateRes = await fetch('/api/op-queue');
    const state = await stateRes.json().catch(() => ({}));
    const stillRunning = state.running && state.running.id === opId;
    if (stillRunning) {
      const prog = document.getElementById('ri-progress');
      if (prog) prog.innerHTML += `<div style="margin-top:8px;color:#d48806">已请求停止：当前单完成后不再处理下一条</div>`;
    } else {
      riOnStopped();
    }
  } catch(e) {
    _riStopRequested = false;
    if (stopBtn) { stopBtn.disabled = false; stopBtn.textContent = '停止'; }
    riRenderResults();
    showToast('停止失败：' + e.message, 'error');
  }
}

function riOnStopped() {
  const done = Object.keys(_riResults).length;
  const total = _riInputList.length;
  const prog = document.getElementById('ri-progress');
  if (prog) {
    prog.style.display = 'block';
    prog.innerHTML = `<span style="color:#d48806">已停止：已处理 ${done}/${total}，剩余 ${Math.max(0, total - done)} 条未处理</span>`;
  }
  _riCurrentTracking = null;
  riRenderResults();
  riResetBtn();
}

function riOnProgress(data) {
  const prog = document.getElementById('ri-progress');
  if (!prog) return;
  prog.style.display = 'block';

  const { total, done, current, phase, lastResult } = data;

  // 更新当前条和已完成结果；结果表格随每条 SSE 立即刷新。
  if (phase === 'processing') {
    _riCurrentTracking = current || null;
  } else if (phase === 'completed' && lastResult) {
    _riResults[lastResult.tracking] = lastResult.status;
    if (_riCurrentTracking === lastResult.tracking) _riCurrentTracking = null;
  }

  // 计算汇总
  const inbounded = Object.values(_riResults).filter(s => s === '已入库').length;
  const skipped   = Object.values(_riResults).filter(s => s === '未出库无需入库').length;
  const errored   = Object.values(_riResults).filter(s => s.startsWith('错误')).length;

  let phaseText = phase === 'processing'
    ? `正在处理 <strong>${h(current)}</strong>`
    : `已完成 <strong>${h(current)}</strong>`;

  prog.innerHTML = `
    <div style="margin-bottom:6px">${phaseText}</div>
    <div style="display:flex;gap:16px;font-size:12px;color:#666">
      <span>进度 <strong>${done}/${total}</strong></span>
      <span style="color:#389e0d">已入库 <strong>${inbounded}</strong></span>
      <span style="color:#888">无需入库 <strong>${skipped}</strong></span>
      ${errored > 0 ? `<span style="color:#cf1322">错误 <strong>${errored}</strong></span>` : ''}
    </div>
    <div style="margin-top:8px;background:#e8e8e8;border-radius:4px;height:6px;">
      <div style="background:#4a90e2;border-radius:4px;height:100%;width:${Math.round(done/total*100)}%;transition:width 0.3s"></div>
    </div>`;
  riRenderResults();
}

function riOnDone(data) {
  const { results = [] } = data;
  for (const r of results) _riResults[r.tracking] = r.status;
  _riCurrentTracking = null;

  const prog = document.getElementById('ri-progress');
  const inbounded = results.filter(r => r.status === '已入库').length;
  const skipped   = results.filter(r => r.status === '未出库无需入库').length;
  const errored   = results.filter(r => r.status.startsWith('错误')).length;
  if (prog) {
    prog.innerHTML = `
      <div style="display:flex;gap:16px;font-size:13px">
        <span>✅ 全部完成，共 ${results.length} 单</span>
        <span style="color:#389e0d">已入库 <strong>${inbounded}</strong></span>
        <span style="color:#888">无需入库 <strong>${skipped}</strong></span>
        ${errored > 0 ? `<span style="color:#cf1322">错误 <strong>${errored}</strong></span>` : ''}
      </div>`;
  }
  riRenderResults();
  riResetBtn();
}

function riOnError(data) {
  riResetBtn();
  const prog = document.getElementById('ri-progress');
  if (prog) {
    prog.innerHTML = `<span style="color:#cf1322">❌ 运行失败：${h(data.error || '未知错误')}</span>`;
  }
  showToast('退货入库失败：' + (data.error || '未知错误'), 'error');
}

function riCopyResults() {
  const buf = document.getElementById('ri-copy-buf');
  if (!buf) return;
  // textarea 里存的是 h() 转义过的，需要解码后复制
  const text = buf.value
    .replace(/&amp;/g,'&').replace(/&lt;/g,'<').replace(/&gt;/g,'>');
  navigator.clipboard.writeText(text).then(() => {
    showToast('已复制结果列');
  }).catch(() => {
    buf.style.left = '0';
    buf.style.opacity = '1';
    buf.select();
    document.execCommand('copy');
    buf.style.left = '-9999px';
    buf.style.opacity = '0';
    showToast('已复制结果列');
  });
}

function riClear() {
  _riInputList = [];
  _riResults = {};
  const inp = document.getElementById('ri-input');
  const prog = document.getElementById('ri-progress');
  const res = document.getElementById('ri-results');
  if (inp) inp.value = '';
  if (prog) { prog.style.display = 'none'; prog.innerHTML = ''; }
  if (res) res.innerHTML = '';
  riResetBtn();
}
