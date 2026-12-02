'use strict';
const path = require('node:path');
const fs = require('node:fs');
const cdp = require('./cdp');
const { sleep, waitFor } = require('./wait');
const { navigateErp } = require('./navigate');
const { selectCorrespondenceShop } = require('./correspondence');
const { chooseSingleProduct } = require('./remap-sku');
const { prepareSuiteProducts, confirmDialog } = require('./copy-as-suite');
const { openMatchRow, rowAction } = require('./match-row');
const { planMatch } = require('./match-scope');
const { safeWriteJson } = require('./utils/safe-write');

const SKU_RECORDS_PATH = path.join(__dirname, '../data/sku-records.json');
const LOG_PATH = path.join(__dirname, '../data/auto-match-log.json');
async function closeResidualDialogsIfOpen(erpId) {
  // 换绑成功后 Element UI 偶尔保留空的「换对应商品」wrapper；必须先关顶层，
  // 再清理可能残留的「选择商品」，否则下一条会把旧弹窗误判为当前弹窗。
  for (const title of ['换对应商品', '选择商品']) {
    const found = await cdp.eval(erpId,
      '(function(){' +
      '  var wanted=' + JSON.stringify(title) + ';' +
      '  var ds=document.querySelectorAll(".el-dialog__wrapper");' +
      '  for(var i=0;i<ds.length;i++){' +
      '    var d=ds[i];' +
      '    if(d.getBoundingClientRect().height<=0)continue;' +
      '    var t=d.querySelector(".el-dialog__title");' +
      '    if(!t||t.innerText.trim()!==wanted)continue;' +
      '    var btns=Array.from(d.querySelectorAll("button"));' +
      '    var cancel=btns.find(function(b){var s=b.querySelector("span");return s&&(s.innerText.trim()==="取消"||s.innerText.trim()==="关闭");});' +
      '    var close=d.querySelector("button.el-dialog__closeBtn,button.el-dialog__headerbtn");' +
      '    if(cancel)cancel.click();else if(close)close.click();else return "no-close";' +
      '    return "clicked";' +
      '  }' +
      '  return "not-found";' +
      '})()'
    );
    if (found === 'no-close') throw new Error(`残留弹窗无法关闭: ${title}`);
    if (found !== 'clicked') continue;

    let gone = false;
    for (let i = 0; i < 30; i++) {
      await sleep(500);
      gone = await cdp.eval(erpId,
        '(function(){' +
        '  var wanted=' + JSON.stringify(title) + ';' +
        '  return !Array.from(document.querySelectorAll(".el-dialog__wrapper")).some(function(d){' +
        '    var t=d.querySelector(".el-dialog__title");' +
        '    return t&&t.innerText.trim()===wanted&&d.getBoundingClientRect().height>0;' +
        '  });' +
        '})()'
      );
      if (gone) break;
    }
    if (!gone) throw new Error(`残留弹窗 15 秒内未关闭: ${title}`);
  }
}

async function writeMatch(erpId, task, shopLabel, catalog) {
  const {record, items, suite, key} = task;
  await closeResidualDialogsIfOpen(erpId);
  const state = await openMatchRow(erpId, record, shopLabel);
  if (state.code) {
    console.log(`[match] ${key} 在 ERP 已绑定 ${state.code}，交由 check 核对`);
    return;
  }
  const act = action => rowAction(erpId, record, shopLabel, action);
  let expectedCode;
  if (suite) {
    if (!state.marked) {
      if (!await act('select')) throw new Error('只允许勾选当前 SKU');
      const opened = await cdp.eval(erpId, `(() => {
        const trigger = [...document.querySelectorAll('button.el-dropdown-selfdefine')].find(b =>
          b.getBoundingClientRect().width > 0 && b.getBoundingClientRect().height > 0 && b.innerText.trim() === '套件处理');
        if (!trigger) return false;
        trigger.setAttribute('data-km-suite-menu', trigger.getAttribute('aria-controls') || '');
        trigger.dispatchEvent(new MouseEvent('mouseenter',{view:window}));
        trigger.click();
        return true;
      })()`);
      if (!opened) throw new Error('未找到套件处理按钮');
      await waitFor(() => act('mark'), {label:'标记目标套件'});
      await waitFor(async () => (await act('state'))?.marked, {label:'回读套件标记'});
    }
    if (!await act('复制为套件')) throw new Error('目标套件行已变化');
    await waitFor(() => cdp.eval(erpId, `[...document.querySelectorAll('.el-dialog__wrapper')].some(d =>
      d.getBoundingClientRect().height > 0 && d.querySelector('.el-dialog__title')?.innerText.trim() === '选择商品')`),
      {label:'等待选择商品弹窗'});
    await prepareSuiteProducts(erpId, items, catalog);
    await confirmDialog(erpId);
  } else {
    if (!await act('换')) throw new Error('目标单品行已变化');
    expectedCode = await chooseSingleProduct(erpId, items[0].name);
  }
  const code = await waitFor(async () => (await act('state'))?.code, {label:'回读绑定 ' + key});
  if (expectedCode && expectedCode !== code) throw new Error(`绑定编码不一致：${code} / ${expectedCode}`);
  console.log(`[match] ${key} → ${code}`);
}

async function main(erpId, options) {
  const records = JSON.parse(fs.readFileSync(SKU_RECORDS_PATH, 'utf8'));
  const previous = fs.existsSync(LOG_PATH) ? JSON.parse(fs.readFileSync(LOG_PATH, 'utf8')) : {};
  const {tasks, log, brand} = planMatch(records, options, previous);
  console.log(`[match] ${options.shop} / ${brand}，本次待处理 ${tasks.length} 条`);
  if (!tasks.length) return;
  await navigateErp(erpId, '商品对应表');
  await closeResidualDialogsIfOpen(erpId);
  const shopLabel = await selectCorrespondenceShop(erpId, options.shop);
  const catalog = {};
  for (const task of tasks) {
    try {
      await writeMatch(erpId, task, shopLabel, catalog);
    } catch (error) {
      const {productCode, platformCode} = task.record;
      log.failed = log.failed.filter(row => row.recordKey !== task.key);
      log.failed.push({recordKey:task.key, productCode, platformCode, error:error.message, time:new Date().toISOString()});
      safeWriteJson(LOG_PATH, log);
      throw new Error(task.key + '：' + error.message);
    }
    log.done.push(task.key);
    log.failed = log.failed.filter(row => row.recordKey !== task.key);
    safeWriteJson(LOG_PATH, log);
  }
  console.log(`[match] 本次已处理 ${tasks.length} 条；整场最终结果请用 check 回读`);
}

module.exports = { main };
