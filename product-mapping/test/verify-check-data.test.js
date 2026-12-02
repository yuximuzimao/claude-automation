'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { verifyCheckData } = require('../scripts/verify-check-data');
const { imageFileName } = require('../lib/sku-identity');

function fixture() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'verify-check-data-'));
  const imageDir = path.join(root, 'imgs');
  fs.mkdirSync(imageDir, { recursive: true });

  const report = {
    shop: '测试店',
    brand: 'kgos',
    checkTime: '2026-12-03T10:00:00.000Z',
    activityId: 'activity-123',
    products: [{
      productCode: 'P-001',
      skus: [
        { platformCode: 'SKU-001' },
      ],
    }],
  };
  const key = 'P-001::SKU-001';
  const records = {
    [key]: {
      recordKey: key,
      productCode: 'P-001',
      platformCode: 'SKU-001',
      shopName: '测试店',
      brand: 'kgos',
      imgUrl: 'https://example.test/platform.jpg',
      scope: 'active-2026-12-03',
      activityId: 'activity-123',
      checkedAt: report.checkTime,
    },
  };
  fs.writeFileSync(path.join(imageDir, imageFileName('P-001', 'SKU-001')), 'image');
  return { root, imageDir, report, records };
}

test('accepts a complete same-round report, record and local image', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));

  const result = verifyCheckData(data);
  assert.deepEqual(result, { links: 1, missing: [], extraImages: [] });
});

test('reports a missing record and missing local image', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));
  data.records = {};
  fs.unlinkSync(path.join(data.imageDir, imageFileName('P-001', 'SKU-001')));

  const result = verifyCheckData(data);
  assert.equal(result.missing.length, 1);
  assert.deepEqual(result.missing[0].problems, ['缺少 SKU 记录', '缺少本地图片']);
});

test('a check spanning UTC midnight retains its save-date scope and exact batch identity', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));
  const record = data.records['P-001::SKU-001'];
  data.report.checkTime = '2026-12-02T23:59:58.000Z';
  record.checkedAt = data.report.checkTime;
  data.report.scope = record.scope;
  assert.deepEqual(verifyCheckData(data).missing, []);

  // 迁移前的报告没有 scope，命令行传入的是 check 落盘时的原文件名。
  delete data.report.scope;
  data.reportPath = path.join(data.root, 'check-测试店-2026-12-03.json');
  assert.deepEqual(verifyCheckData(data).missing, []);
  record.checkedAt = '2026-12-03T00:01:00.000Z';
  assert.deepEqual(verifyCheckData(data).missing[0].problems, ['不是同一轮 check 记录']);
});

test('reports identity, shop, brand and round mismatches', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));
  const record = data.records['P-001::SKU-001'];
  record.productCode = 'P-OTHER';
  record.shopName = '其他店';
  record.brand = 'hee';
  record.checkedAt = '2026-12-02T10:00:00.000Z';

  const result = verifyCheckData(data);
  assert.deepEqual(result.missing[0].problems, [
    '链接身份不一致',
    '品牌或店铺不一致',
    '不是同一轮 check 记录',
  ]);
});

test('reports an activity SKU with a missing platform specification code', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));
  data.report.products[0].skus[0].platformCode = '';

  const result = verifyCheckData(data);
  assert.equal(result.links, 1);
  assert.deepEqual(result.missing, [{
    productCode: 'P-001',
    platformCode: '',
    skuName: '',
    problems: ['缺少平台规格编码 platformCode'],
  }]);
});

test('reports a missing source image URL', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));
  data.records['P-001::SKU-001'].imgUrl = '';

  const result = verifyCheckData(data);
  assert.deepEqual(result.missing[0].problems, ['缺少原图地址']);
});

test('lists extra JPG files without deleting them', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));
  fs.writeFileSync(path.join(data.imageDir, 'old-campaign.jpg'), 'old');

  const result = verifyCheckData(data);
  assert.deepEqual(result.extraImages, ['old-campaign.jpg']);
  assert.equal(fs.existsSync(path.join(data.imageDir, 'old-campaign.jpg')), true);
});

test('rejects malformed reports and reports missing product codes', t => {
  const data = fixture();
  t.after(() => fs.rmSync(data.root, { recursive: true, force: true }));

  assert.throws(
    () => verifyCheckData({ ...data, report: { products: [] } }),
    /缺少 shop、brand、checkTime 或 activityId/
  );

  data.report.products[0].productCode = '';
  const result = verifyCheckData(data);
  assert.deepEqual(result.missing, [{
    productCode: '',
    platformCode: 'SKU-001',
    skuName: '',
    problems: ['缺少货号 productCode'],
  }]);
});
