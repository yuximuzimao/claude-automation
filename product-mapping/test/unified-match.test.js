'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

test('scoped runs use one executor, verify live rows and resume after a save timeout', async t => {
  const shop = '测试店';
  const records = {};
  const live = new Map();
  const events = [];
  let log;
  let current;
  let interrupt = true;
  const fixture = (productCode, platformCode, qty) => {
    const key = productCode + '::' + platformCode;
    records[key] = {
      productCode, platformCode, shopName: shop, brand: 'kgos', activityId: 'campaign',
      checkedAt: 'first', scope: 'active-test', recognition: {items: [{name: productCode, qty}]},
    };
    live.set(key, {code:'', marked:false});
  };
  fixture('A','repeat',1);
  fixture('B','repeat',2);
  fixture('C','with-bag',1);
  fixture('D','existing-mark',2);
  live.get('D::existing-mark').marked = true;

  const data = path.join(__dirname,'../data');
  const read = fs.readFileSync;
  t.mock.method(fs,'readFileSync',(file,...args) => {
    if (file === path.join(data,'sku-records.json')) return JSON.stringify(records);
    if (file === path.join(data,'auto-match-log.json')) return JSON.stringify(log);
    if (file === path.join(data,'products/kgos/accessories.json')) {
      return JSON.stringify({rules:{'with-bag':{accessories:[{erpName:'礼袋',qty:1}]}}});
    }
    return read(file,...args);
  });
  const exists = fs.existsSync;
  t.mock.method(fs,'existsSync',file => file === path.join(data,'auto-match-log.json') ? Boolean(log) : exists(file));
  t.mock.method(require('../lib/utils/safe-write'),'safeWriteJson',(file, value) => {
    assert.equal(file,path.join(data,'auto-match-log.json'));
    log = structuredClone(value);
  });
  t.mock.method(require('../lib/navigate'),'navigateErp',async () => {});
  t.mock.method(require('../lib/correspondence'),'selectCorrespondenceShop',async () => shop);
  t.mock.method(require('../lib/cdp'),'eval',async (_id, script) => {
    if (script.includes('no-close')) return 'not-found';
    return true;
  });
  const rows = require('../lib/match-row');
  t.mock.method(rows,'openMatchRow',async (_id, r, label) => {
    assert.equal(label,shop);
    current = r.productCode+'::'+r.platformCode;
    events.push('read '+current);
    return live.get(current);
  });
  t.mock.method(rows,'rowAction',async (_id,r,label,action) => {
    assert.equal(current,r.productCode+'::'+r.platformCode);
    assert.equal(label,shop);
    const state = live.get(current);
    if (action === 'state') return state;
    assert.equal(state.code,'');
    events.push(action+' '+current);
    if (action === 'mark') state.marked = true;
    return true;
  });
  const picker = require('../lib/copy-as-suite');
  t.mock.method(picker,'prepareSuiteProducts',async (_id,items) => {
    if (current === 'C::with-bag') assert.deepEqual(items,[{name:'C',qty:1},{name:'礼袋',qty:1}]);
  });
  t.mock.method(picker,'confirmDialog',async () => {
    events.push('save '+current);
    live.get(current).code = 'ERP-suite';
    if (interrupt) {
      interrupt = false;
      throw new Error('模拟保存后超时');
    }
  });
  t.mock.method(require('../lib/remap-sku'),'chooseSingleProduct',async (_id,name) => {
    assert.equal(name,'A');
    live.get(current).code = 'ERP-A';
    return 'ERP-A';
  });
  const {main} = require('../lib/auto-match2');
  const options={shop, brand:'kgos'};
  await assert.rejects(main('fixture',{...options,product:'B',platform:'repeat'}),/保存后超时/);
  assert.deepEqual(log.done,[]);
  assert.equal(log.failed[0].recordKey,'B::repeat');
  await main('fixture',{...options,product:'A',platform:'repeat'});
  assert.deepEqual(log.done,['A::repeat']);
  await main('fixture',options);
  assert.deepEqual(new Set(log.done),new Set(Object.keys(records)));
  assert.deepEqual(log.failed,[]);
  assert.equal(events.filter(event=>event==='save B::repeat').length,1);
  assert.ok(!events.includes('mark D::existing-mark'));
  assert.ok(events.includes('save C::with-bag'));
});
