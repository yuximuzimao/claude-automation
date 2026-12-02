'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { withErpSession } = require('../lib/erp-lock');
const cdp = require('../lib/cdp');
const { rowAction } = require('../lib/match-row');

function node(properties = {}) {
  return {
    getBoundingClientRect: () => ({width: 100, height: 30}),
    classList: {contains: () => false},
    querySelectorAll: () => [],
    closest: () => null,
    ...properties,
  };
}
function linkRow(product, shop) {
  const cells = Array.from({length:12}, () => node({innerText:''}));
  cells[5].innerText = 'shared';
  cells[7].innerText = shop;
  const field = {value:''};
  cells[11].querySelector = () => field;
  const clicks = [];
  const link = node({innerText:'换', click:() => clicks.push(product)});
  const row = node({cells, querySelectorAll: selector => selector === 'a' ? [link] : [], querySelector:()=>null});
  const cell = node({classList:{contains: s => s === 'el-table__expanded-cell'}, querySelectorAll: () => [row]});
  const parent = node({cells:Array.from({length:7}, () => ({innerText:''})),nextElementSibling:{cells:[cell]}});
  parent.cells[6].innerText = product;
  return {parent, row, field, clicks};
}

test('ERP actions select the child of the exact product and reject a stale binding or wrong shop', async t => {
  const a = linkRow('A','7测试店');
  const b = linkRow('B','7测试店');
  const body = node({ querySelectorAll: () => [a.parent,b.parent], closest: () => table });
  const table = node({querySelectorAll: selector => selector === '.el-table__body-wrapper' ? [body] : []});
  const document = {querySelectorAll: () => [table]};
  t.mock.method(cdp,'eval',async (_id,script)=>JSON.parse(vm.runInNewContext(script,{document,getComputedStyle:()=>({visibility:'visible'})})));
  const record={productCode:'B',platformCode:'shared'};
  const act=(action,shop='测试店')=>rowAction('tab',record,shop,action);
  assert.equal((await act('state')).code,'');
  assert.equal(await act('换'),true);
  assert.deepEqual(a.clicks,[]);
  assert.deepEqual(b.clicks,['B']);
  b.field.value='ERP-已保存';
  assert.equal((await act('state')).code,'ERP-已保存');
  await assert.rejects(act('换'),/已绑定/);
  await assert.rejects(act('state','另一店'),/店铺不符/);
  assert.deepEqual(b.clicks,['B']);
});

test('marking a suite uses the bound menu even when its target item has zero height', async t => {
  const { parent, row } = linkRow('A', '测试店');
  const box = node({ checked: true, closest: () => row });
  row.parentElement = { tagName: 'TBODY' };
  row.querySelector = selector => selector.includes('checkbox') ? box : null;
  const body = node({ querySelectorAll: () => [parent], closest: () => table });
  const table = node({ querySelectorAll: selector =>
    selector === '.el-table__body-wrapper' ? [body] : [box] });
  const clicks = [];
  const item = id => node({ innerText: '标记套件',
    getBoundingClientRect: () => ({ width: 120, height: 0 }), click: () => clicks.push(id) });
  const trigger = node({ innerText: '套件处理', getAttribute: name =>
    name === 'data-km-suite-menu' ? 'bound' : 'unrelated' });
  const document = {
    querySelectorAll: selector => selector === '.prod-correspondence-table' ? [table] : [trigger],
    getElementById: id => ({ querySelectorAll: () => [item(id)] }),
  };
  t.mock.method(cdp, 'eval', async (_id, script) =>
    JSON.parse(vm.runInNewContext(script, { document, getComputedStyle: () => ({ visibility: 'visible' }) })));
  const record = { productCode: 'A', platformCode: 'shared' };
  assert.equal(await rowAction('tab', record, '测试店', 'mark'), true);
  assert.deepEqual(clicks, ['bound']);
  box.checked = false;
  await assert.rejects(rowAction('tab', record, '测试店', 'mark'), /选中行发生变化/);
  assert.deepEqual(clicks, ['bound']);
});

test('concurrent ERP commands cannot interleave, including after a failed run', async t => {
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'match-lock-test-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  await assert.rejects(withErpSession(async()=>{
    await assert.rejects(withErpSession(()=>assert.fail('unexpected second writer'),dir),/已有进程/);
    throw new Error('simulated interruption');
  },dir),/simulated interruption/);
  assert.deepEqual(fs.readdirSync(dir),[]);
  assert.equal(await withErpSession(()=>42,dir),42);
});

test('single product accepts the sole ERP specification candidate without extra code verification', async t => {
  const name = '测试精华乳100ml';
  const store = {data:[]};
  const controls = ['精确搜索','商品名称','普通商品'].map(label => node({
    __vue__: {value:label,options:[{label,value:label}]},
  }));
  const header = node({innerText:'商家编码',cellIndex:1,closest:()=>grid});
  const grid = node({__vue__:{store:{states:store}},querySelectorAll:()=>[header]});
  let confirmed = 0;
  const candidate = value => {
    const radio = node({disabled:false,checked:false,isConnected:true,click(){this.checked=true;}});
    return node({cells:[{innerText:'规格'},{innerText:value}],querySelector:()=>radio,closest:()=>grid,radio});
  };
  const sole=candidate('ERP唯一返回的规格');
  let candidates = [sole];
  let expanded=false;
  const expand=node({click(){expanded=true;}});
  const master=node({
    cells:[{innerText:name},{innerText:'main-code'}],
    querySelector:()=>null,querySelectorAll:()=>[expand],
    nextElementSibling:{querySelector:()=>({querySelectorAll:()=>expanded?candidates:[]})},
  });
  const submit=node({innerText:'确 定',click(){confirmed++;}});
  const input=node({dispatchEvent(event){if(event.type==='keyup')store.data=[master];}});
  const dialog=node({
    querySelector:()=>({innerText:'换对应商品'}),
    querySelectorAll(selector){
      if(selector==='.el-table')return [grid];
      if(selector==='.el-select')return controls;
      if(selector.startsWith('input['))return [input];
      if(selector.startsWith('.el-table__body'))return [master];
      if(selector.startsWith('.el-dialog__footer'))return [submit];
      return [];
    },
  });
  const context={document:{querySelectorAll:()=>[dialog]},getComputedStyle:()=>({visibility:'visible'}),
    Event,KeyboardEvent:Event,setTimeout};
  t.mock.method(cdp,'eval',async (_id,script)=>JSON.parse(await vm.runInNewContext(script,context)));
  const {chooseSingleProduct}=require('../lib/remap-sku');
  assert.equal(await chooseSingleProduct('fixture',name),'ERP唯一返回的规格');
  assert.equal(sole.radio.checked,true);
  assert.equal(confirmed,1);

  sole.radio.checked=false;
  candidates = [sole,candidate('第二个规格')];
  await assert.rejects(chooseSingleProduct('fixture',name),/多个可选规格/);
  assert.equal(sole.radio.checked,false);
  assert.equal(confirmed,1);
});
