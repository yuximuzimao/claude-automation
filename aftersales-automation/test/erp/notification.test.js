'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {
  buildErpDownReminder,
  alertErpDown,
} = require('../../lib/erp/navigate');

test('ERP 登录异常使用提醒事项文案', () => {
  assert.equal(
    buildErpDownReminder('连续3次认证失败，已熔断'),
    '【ERP异常】连续3次认证失败，已熔断，请打开售后系统检查 ERP 登录状态',
  );
});

test('ERP 登录异常通过创建提醒依赖发送，不触发系统通知', () => {
  const reminders = [];
  const result = alertErpDown('启动校验失败', title => {
    reminders.push(title);
    return true;
  });

  assert.equal(result, true);
  assert.deepEqual(reminders, [
    '【ERP异常】启动校验失败，请打开售后系统检查 ERP 登录状态',
  ]);
});

test('完整登录页用可见输入框和图片区分提交前后出现的图形验证码', async t => {
  const vm = require('node:vm');
  const { setImmediate: settle } = require('node:timers/promises');
  const { checkLogin, recoverLogin, ErpLoginError } = require('../../lib/erp/navigate');
  const field = visible => ({ getBoundingClientRect: () => ({ width: visible ? 80 : 0, height: 24 }) });
  let submitted = 0;
  const document = {
    title: '登录',
    querySelectorAll(selector) {
      switch (selector) {
        case 'input[type=password]':
        case 'input[type="password"]': return [field(true)];
        case '#login-validatecode': return [field(false), field(true)];
        case '#validatecode-img': return [field(submitted > 0)];
        case 'button': return [{ textContent: '登录', click: () => { submitted++; } }];
        default: return [];
      }
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  t.mock.method(require('../../lib/cdp'), 'eval', async (_id, script) => {
    if (script.includes('pwdMatch')) return { ok: true, pwdMatch: true };
    return vm.runInNewContext(script, { document, window: { location: { href: 'https://erp.test/login' } },
      getComputedStyle: () => ({ visibility: 'visible' }) });
  });
  const logs = t.mock.method(console, 'log', () => {});
  t.mock.timers.enable({ apis: ['setTimeout'] });
  assert.equal((await checkLogin('test')).captchaVisible, false);
  const result = assert.rejects(recoverLogin('test'), e => e instanceof ErpLoginError && e.captchaVisible);
  for (let i = 0; i < 5; i++) {
    await settle();
    t.mock.timers.tick(8_000);
  }
  await result;
  assert.equal(submitted, 1);
  assert.deepEqual(logs.mock.calls.map(call => call.arguments[0].split('Z ')[1]), [
    '填写凭据前：图形验证码未见', '登录结果检查：未登录，图形验证码可见',
  ]);
});
