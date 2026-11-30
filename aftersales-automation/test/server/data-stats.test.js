'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { computeStatsFromData, readCases } = require('../../lib/server/data');

test('历史记录按处理时间跨页倒序，旧记录使用有效执行时间或归档时间', t => {
  const stamp = day => `2026-11-${day}T00:00:00.000Z`;
  const auto = { source: 'auto_executed', action: 'approve' };
  const fixtures = [
    { workOrderNum: 'manual', addedAt: stamp('24') },
    { workOrderNum: 'legacy', addedAt: stamp('27'), groundTruth: auto },
    { workOrderNum: 'missing', addedAt: stamp('23'), groundTruth: auto },
    { workOrderNum: 'stored', addedAt: stamp('27'), processedAt: stamp('21'), groundTruth: auto },
    { workOrderNum: 'active', addedAt: stamp('28'), groundTruth: auto },
  ];
  t.mock.method(fs, 'existsSync', file => path.basename(file) === 'cases.jsonl');
  t.mock.method(fs, 'readFileSync', file => {
    if (path.basename(file) === 'cases.jsonl') return fixtures.map(item => JSON.stringify(item)).join('\n');
    assert.equal(path.basename(file), 'queue.json');
    return JSON.stringify({ items: [{ workOrderNum: 'active', mode: 'live', status: 'waiting' }] });
  });
  const executionJournal = {
    legacy: { status: 'auto_executed', decisionAction: 'approve', executedAt: stamp('22') },
    missing: { status: 'auto_executed', decisionAction: 'approve', executedAt: stamp('28') },
  };
  const first = readCases({ executionJournal, limit: 2 });
  const second = readCases({ executionJournal, limit: 2, offset: 2 });
  assert.equal(first.total, 4);
  assert.deepEqual(first.items.map(item => item.workOrderNum), ['manual', 'missing']);
  assert.deepEqual(second.items.map(item => item.workOrderNum), ['legacy', 'stored']);
});

test('累计处理不受 simulation 裁剪影响，并按工单号去重', () => {
  const result = computeStatsFromData({
    simulations: [{
      id: 'sim-current', mode: 'live', workOrderNum: 'WO-2', createdAt: '2026-09-02T00:00:00.000Z',
      decision: { action: 'approve' },
    }],
    queueItems: [
      { id: 'q-1', mode: 'live', workOrderNum: 'WO-1', status: 'done' },
      { id: 'q-2', mode: 'live', workOrderNum: 'WO-2', status: 'auto_executed' },
      { id: 'q-pending', mode: 'live', workOrderNum: 'WO-3', status: 'pending' },
      { id: 'q-training', mode: 'sim', workOrderNum: 'TRAIN-1', status: 'done' },
    ],
    archivedCases: [
      { id: 'case-1', workOrderNum: 'WO-1', addedAt: '2026-09-01T00:00:00.000Z' },
      { id: 'case-1-repeat', workOrderNum: 'WO-1', addedAt: '2026-09-03T00:00:00.000Z' },
    ],
  });

  assert.equal(result.processedTotal, 2);
  assert.equal(result.archivedCount, 2);
  assert.equal(result.activeCount, 2);
});

test('正确率只用每张工单的最新人工评价计算', () => {
  const result = computeStatsFromData({
    queueItems: [
      { id: 'q-1', mode: 'live', workOrderNum: 'WO-1', status: 'done' },
      { id: 'q-2', mode: 'live', workOrderNum: 'WO-2', status: 'done' },
    ],
    archivedCases: [
      { id: 'case-1', workOrderNum: 'WO-1', addedAt: '2026-09-01T00:00:00.000Z', decision: { action: 'approve' } },
      { id: 'case-2', workOrderNum: 'WO-2', addedAt: '2026-09-01T00:00:00.000Z', decision: { action: 'reject' } },
    ],
    feedbacks: [
      { id: 'fb-1-old', workOrderNum: 'WO-1', verdict: 'negative', createdAt: '2026-09-01T00:00:00.000Z' },
      { id: 'fb-1-new', workOrderNum: 'WO-1', verdict: 'positive', createdAt: '2026-09-02T00:00:00.000Z' },
      { id: 'fb-2', workOrderNum: 'WO-2', verdict: 'negative', createdAt: '2026-09-02T00:00:00.000Z' },
    ],
  });

  assert.equal(result.feedbackCount, 2);
  assert.equal(result.positive, 1);
  assert.equal(result.negative, 1);
  assert.equal(result.accuracy, 0.5);
  assert.deepEqual(result.byAction.approve, { total: 1, positive: 1, negative: 0 });
  assert.deepEqual(result.byAction.reject, { total: 1, positive: 0, negative: 1 });
});
