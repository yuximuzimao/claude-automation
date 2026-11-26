'use strict';

const { classifySimulation } = require('./after-sales-branch-history');

function latestSimulationForQueue(simulations, queueItemId) {
  const targetQueueId = queueItemId == null ? '' : String(queueItemId);
  if (!targetQueueId) return null;
  return [...(simulations || [])].reverse().find(simulation =>
    simulation && String(simulation.queueItemId || '') === targetQueueId
  ) || null;
}

function assertLatestSimulationForExecution(simulation, simulations) {
  const latest = latestSimulationForQueue(simulations, simulation && simulation.queueItemId);
  if (!simulation || !latest || String(latest.id || '') !== String(simulation.id || '')) {
    throw new Error('该工单已有更新的核验结果，历史结论不可执行，请刷新后使用最新结果');
  }
  return simulation;
}

// 只为单张等待工单的按钮判断资格，直接读取面板已有的核验结果。
function canEarlyRejectWarehouseReturn(item, sim) {
  const decision = sim?.decision;
  if (item?.status !== 'waiting' || item.type !== '退货退款' || sim?.mode !== 'live'
      || sim.executedAt || decision?.action !== 'reject' || decision.waitingRescan !== true
      || decision.humanTriggeredExecutionAllowed === false || decision.manualExecutionAllowedWhileWaiting === false) return false;
  const { ticket, erpAftersale } = sim.collectedData || {};
  const tracking = ticket?.returnTracking;
  if (!tracking || erpAftersale?.tracking !== tracking || !Array.isArray(erpAftersale.rows)) return false;
  if (!erpAftersale.rows.every(row => row?.tracking === tracking && typeof row.goodsStatus === 'string' && row.goodsStatus.trim()
      && !row.goodsStatus.includes('卖家已收到退货'))) return false;
  return classifySimulation(sim, item).branchId === 'refund_return.not_received.wait';
}

module.exports = { latestSimulationForQueue, assertLatestSimulationForExecution, canEarlyRejectWarehouseReturn };
