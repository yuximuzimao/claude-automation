'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {
  listRecordPending,
  parseNotesToRecognition,
  recognitionType,
  selectVerdictRecords,
} = require('../lib/visual');

test('visual-pending includes both missing recognition and matched links awaiting a verdict', t => {
  const shop = '测试店';
  const checkTime = '2026-12-03T02:00:00.000Z';
  const report = { shop, brand: 'kgos', checkTime, activityId: 'current', products: [] };
  const records = {};
  const add = (productCode, platformCode, erpCode, recognition, status) => {
    records[productCode + '::' + platformCode] = {
      productCode, platformCode, erpCode, recognition, shopName: shop,
      brand: report.brand, activityId: report.activityId, checkedAt: checkTime, scope: 'active-2026-12-03',
    };
    report.products.push({ productCode, skus: [{ platformCode, status }] });
  };
  const recognized = { items: [{ name: '商品', qty: 1 }] };
  add('A', 'shared', 'ERP-A', recognized, '已匹配-待视觉核查');
  add('B', 'shared', 'ERP-B', recognized, '已匹配-待视觉核查');
  add('C', 'new', null, null, '未匹配');
  add('D', 'done', null, recognized, '未匹配');
  add('E', 'legacy', 'ERP-E', recognized, '已匹配-待视觉核查');
  add('F', 'missing-archive', 'ERP-F', recognized, '已匹配-档案未录入');

  const dataDir = path.join(__dirname, '../data');
  const reportsDir = path.join(dataDir, 'reports');
  const filename = 'check-测试店-2026-12-03.json';
  const verdicts = { 'B::shared': { verdict: 'ok' }, legacy: { verdict: 'ok' } };
  const files = new Map([
    [path.join(dataDir, 'sku-records.json'), records],
    [path.join(dataDir, 'visual-verdicts.json'), verdicts],
    [path.join(reportsDir, filename), report],
  ]);
  t.mock.method(fs, 'existsSync', file => file === reportsDir || files.has(file));
  t.mock.method(fs, 'readdirSync', () => [filename, 'check-测试店-分店-2026-12-04.json']);
  t.mock.method(fs, 'readFileSync', file => JSON.stringify(files.get(file)));

  assert.deepEqual(listRecordPending(shop).map(row => row.productCode), ['A', 'C']);
  assert.deepEqual(listRecordPending(shop, 'A').map(row => row.platformCode), ['shared']);
  verdicts['A::shared'] = { verdict: 'ok' };
  assert.deepEqual(listRecordPending(shop, 'A'), []);
  delete verdicts['A::shared'];
  report.activityId = 'other-activity';
  assert.deepEqual(listRecordPending(shop).map(row => row.productCode), ['C']);
});

test('recognition notes preserve spaces inside ERP names and split on semicolons', () => {
  const result = parseNotesToRecognition(
    'HEE悦希悦美水漾光盾防晒精华 30g×3；HEE悦希保湿舒缓面膜 25ml*5片×1'
  );

  assert.deepEqual(result.items, [
    { name: 'HEE悦希悦美水漾光盾防晒精华 30g', qty: 3 },
    { name: 'HEE悦希保湿舒缓面膜 25ml*5片', qty: 1 },
  ]);
  assert.equal(result.type, '组合装');
});

test('duplicate platform codes require productCode before writing a verdict', () => {
  const records = {
    'a::same': { productCode: 'a', platformCode: 'same' },
    'b::same': { productCode: 'b', platformCode: 'same' },
  };

  assert.throws(
    () => selectVerdictRecords(records, 'same'),
    /对应多个商品链接/
  );
  assert.deepEqual(
    selectVerdictRecords(records, 'same', 'b'),
    [records['b::same']]
  );
});

test('one product with quantity greater than one is a suite', () => {
  assert.equal(recognitionType([{ name: '果冻', qty: 1 }]), '单品');
  assert.equal(recognitionType([{ name: '果冻', qty: 3 }]), '组合装');
});
