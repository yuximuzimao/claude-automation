'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { matchesErpRoute } = require('../../lib/erp/navigate');

test('ERP 同一路由允许保留页面附带的查询参数', () => {
  assert.equal(
    matchesErpRoute(
      '#/aftersale/sale_handle_next/?from=trade&tid=766654801',
      '#/aftersale/sale_handle_next/'
    ),
    true
  );
});

test('ERP 查询参数兼容不放宽到其他页面', () => {
  assert.equal(
    matchesErpRoute('#/tradeNew/manage/?tid=766654801', '#/aftersale/sale_handle_next/'),
    false
  );
  assert.equal(
    matchesErpRoute('#/aftersale/sale_handle_next_extra/?tid=766654801', '#/aftersale/sale_handle_next/'),
    false
  );
});

test('定时扫描在账号循环前无条件刷新一次 ERP', () => {
  const source = fs.readFileSync(
    require.resolve('../../lib/server/op-queue'),
    'utf8'
  );
  const execScanSource = source.slice(source.indexOf('async function execScan(op)'));
  const readinessIndex = execScanSource.indexOf(
    "await prepareErpOrderPage(erpTargetId, { forceReload: true })"
  );
  const accountLoopIndex = execScanSource.indexOf('for (let i = 0; i < total; i++)');

  assert.notEqual(readinessIndex, -1, '缺少扫描前 ERP readiness');
  assert.notEqual(accountLoopIndex, -1, '缺少账号扫描循环');
  assert.ok(readinessIndex < accountLoopIndex, 'ERP readiness 必须发生在账号循环之前');
});

test('首店前登录失败按原定轮次提醒，发送失败仍保留原始错误', async t => {
  const { setImmediate: waitForQueue } = require('node:timers/promises');
  const navigate = require('../../lib/erp/navigate');
  const hud = require('../../lib/server/scan-hud');
  const reminders = [];
  let failure = new navigate.ErpLoginError('ERP登录失败，请手动登录后重试', true);
  let loginPage = null;
  const readFile = fs.readFileSync.bind(fs);
  t.mock.method(fs, 'readFileSync', (file, ...args) => {
    if (String(file).endsWith('/sessions/accounts.json')) return '{"3":{"scanEnabled":true}}';
    if (String(file).endsWith('/data/account-status.json')) return '{"3":{"status":"ok"}}';
    return readFile(file, ...args);
  });
  t.mock.method(fs, 'writeFileSync', () => assert.fail('不应写工单或账号状态'));
  t.mock.method(hud, 'createSession', () => ({ sessionId: 'test-hud' }));
  t.mock.method(hud, 'updateSession', () => {});
  t.mock.method(hud, 'finishSession', () => {});
  t.mock.method(require('../../lib/wait').jinglingCircuit, 'read', () => ({ tripped: false }));
  t.mock.method(require('../../lib/jl/target-aware-collector'), 'resolveUniqueErpTargetId', async () => 'test-erp');
  t.mock.method(require('../../lib/erp/search'), 'prepareErpOrderPage', async () => { throw failure; });
  const probe = t.mock.method(navigate, 'checkLogin', async () => loginPage);
  const enterShop = t.mock.method(require('../../scripts/jl-steps/14-process-single-account-fixed-batch'),
    'processSingleAccountFixedBatch', () => assert.fail('不应开始切店'));
  t.mock.method(require('../../lib/helpers'), 'createReminder', title => {
    reminders.push(title);
    return reminders.length === 1;
  });
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const opQueue = require('../../lib/server/op-queue');
  async function run(label, scheduledAt) {
    const op = opQueue.enqueue('scan', label, { scheduledAt });
    t.mock.timers.tick(10_000);
    await waitForQueue();
    assert.equal(op.status, failure.name === 'AbortError' ? 'cancelled' : 'error');
    if (op.status === 'error') assert.equal(op.result.error, failure.message);
  }
  await run('定时扫描工单', '2026-11-26T00:00:00Z');
  assert.deepEqual(reminders, ['【售后异常】2026/11/26 08:00 定时扫描因 ERP 登录失败中断，所有店铺均未扫描。请手动填写验证码并登录快麦 ERP']);
  failure = new navigate.ErpLoginError('登录恢复失败');
  await run('定时扫描工单', '2026-11-26T04:00:00Z');
  assert.equal(reminders[1], '【售后异常】2026/11/26 12:00 定时扫描因 ERP 登录失败中断，所有店铺均未扫描。请手动登录快麦 ERP');
  await run('扫描工单');
  failure = Object.assign(new Error('操作已被用户停止'), { name: 'AbortError' });
  await run('定时扫描工单', '2026-11-26T08:00:00Z');
  assert.equal(probe.mock.callCount(), 0);
  failure = new Error('mixKey radio 不存在');
  await run('定时扫描工单', '2026-11-26T08:00:00Z');
  assert.equal(reminders.length, 2);
  loginPage = { loginModalVisible: true };
  await run('定时扫描工单', '2026-11-26T16:00:00Z');
  assert.match(reminders[2], /2026\/11\/27 00:00.*请手动登录快麦 ERP/);
  assert.equal(reminders.length, 3);
  assert.equal(enterShop.mock.callCount(), 0);
});
