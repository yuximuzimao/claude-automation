'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync, spawnSync } = require('node:child_process');
const path = require('node:path');
const { parseMatchOptions, planMatch } = require('../lib/match-scope');

const options = { shop: '测试店', brand: 'kgos' };
function record(productCode, platformCode, qty = 1) {
  return {
    shopName: options.shop, brand: options.brand, productCode, platformCode, erpCode: null,
    activityId: '活动1', checkedAt: '读取1', recognition: {items: [{name:'样品',qty}]},
  };
}
function fixture() {
  const rows = [record('A','shared'), record('A','two',2), record('B','shared',3), record('B','bound')];
  rows[3].erpCode = '已绑定';
  return Object.fromEntries(rows.map(r=>[r.productCode+'::'+r.platformCode,r]));
}

test('match accepts exact links and rejects malformed selectors instead of widening the write', () => {
  assert.deepEqual(parseMatchOptions(['--shop','测试店','--product','A','--platform','shared','--limit','1']),
    {shop:'测试店', product:'A', platform:'shared', limit:1});
  for (const args of [['--platform','shared'],['--product',' '],['--limit','-1'],['--limit','2x'],
    ['--product','A','--product','B'],['--platfrom','shared'],['--product'],['A']]) {
    assert.throws(()=>parseMatchOptions(['--shop','测试店',...args]));
  }
});

test('whole shop, product and single link share the queue and preserve suite-first limit order', () => {
  const rows=fixture();
  const plan=(scope={})=>planMatch(rows,{...options,...scope},{});
  assert.deepEqual(plan().tasks.map(t=>t.key),['A::two','B::shared','A::shared']);
  assert.deepEqual(plan({product:'A',limit:1}).tasks.map(t=>t.key),['A::two']);
  assert.deepEqual(plan({product:'A',platform:'shared'}).tasks.map(t=>t.key),['A::shared']);
  assert.deepEqual(plan({product:'B',platform:'bound'}).tasks,[]);
  assert.throws(()=>plan({product:'B',platform:'two'}),/不在本店/);
  assert.throws(()=>plan({brand:'hee'}),/品牌不一致/);
  rows['A::shared'].recognition=null;
  assert.throws(()=>plan({product:'A'}),/先完成识图/);
  assert.deepEqual(plan({product:'B'}).tasks.map(t=>t.key),['B::shared']);
});

test('narrowing, widening and rereading an activity preserve verified progress', () => {
  const rows=fixture();
  const first=planMatch(rows,{...options,product:'A',platform:'two'},{});
  first.log.done.push('A::two');
  first.log.failed.push({recordKey:'B::shared',error:'选品中断'});
  const rest=planMatch(rows,options,first.log);
  assert.deepEqual(rest.tasks.map(t=>t.key),['B::shared','A::shared']);
  assert.deepEqual(rest.log.failed,first.log.failed);
  rows['A::two'].erpCode='ERP2';
  for(const row of Object.values(rows))row.checkedAt='读取2';
  const refreshed=planMatch(rows,options,rest.log);
  assert.deepEqual(refreshed.log.done,['A::two']);
  assert.deepEqual(refreshed.log.failed,first.log.failed);
  rows['A::two'].erpCode=null;
  for(const row of Object.values(rows))row.checkedAt='读取3';
  assert.deepEqual(planMatch(rows,options,refreshed.log).log.done,[]);
  for(const row of Object.values(rows))row.activityId='另一场';
  assert.deepEqual(planMatch(rows,options,first.log).log.failed,[]);
});

test('resume accepts pre-upgrade flat records and logs for the original entire scope', () => {
  const rows=fixture();
  for(const row of Object.values(rows)){delete row.activityId;delete row.checkedAt;}
  const log={scope:'测试店:A::shared,A::two,B::shared',done:['B::shared'],failed:[]};
  assert.deepEqual(planMatch(rows,{...options,product:'B'},log).tasks,[]);
});

test('removed commands exit locally and CLI help exposes the unified selector', () => {
  const cli=path.join(__dirname,'../cli.js');
  const help=execFileSync(process.execPath,[cli,'--help'],{encoding:'utf8'});
  assert.match(help,/match --shop.*--product.*--platform/);
  assert.doesNotMatch(help,/cli\.js (?:mark-suite|match-one|match-batch)\b/);
  for(const cmd of ['mark-suite','match-one','match-batch']){
    const r=spawnSync(process.execPath,[cli,cmd],{encoding:'utf8'});
    assert.equal(r.status,1);assert.match(r.stderr,/未知命令/);
  }
});
