'use strict';
const { parseArgs } = require('node:util');
const { recordKey } = require('./sku-identity');
const { requireRecordBrand, assertSameBrand } = require('./brand-scope');
const { resolveItems } = require('./utils/resolve-items');

function parseMatchOptions(args) {
  const names = ['shop', 'brand', 'product', 'platform', 'limit'];
  const options = Object.fromEntries(names.map(name => [name, { type: 'string', multiple: true }]));
  const { values } = parseArgs({ args, options, strict: true });
  const result = {};
  for (const [name, inputs] of Object.entries(values)) {
    if (inputs.length !== 1 || !inputs[0].trim() || inputs[0].trim().startsWith('--')) {
      throw new Error('参数必须有唯一的有效值：--' + name);
    }
    result[name] = inputs[0].trim();
  }
  if (!result.shop) throw new Error('match 必须指定 --shop');
  if (result.platform && !result.product) throw new Error('--platform 必须同时指定 --product');
  if (result.limit && (!/^[1-9]\d*$/.test(result.limit) || !Number.isSafeInteger(Number(result.limit)))) {
    throw new Error('--limit 必须是正整数');
  }
  result.limit = result.limit ? Number(result.limit) : Infinity;
  return result;
}

function planMatch(raw, options, previous) {
  const { shop, product, platform, limit = Infinity } = options;
  if (platform && !product) throw new Error('单条 SKU 必须同时指定货号');
  const records = raw.skus ? Object.values(raw.skus).map(r => ({
    shopName: raw.shopName, productCode: raw.productCode, brand: raw.brand, ...r,
  })) : Object.values(raw);
  const activity = records.filter(r => r?.shopName === shop && r.scope !== 'history');
  const brand = requireRecordBrand(activity, shop);
  if (options.brand) assertSameBrand(options.brand, brand, 'sku-records');
  const key = r => recordKey(r.productCode, r.platformCode);
  if (new Set(activity.map(key)).size !== activity.length) throw new Error('活动中有重复商品链接');
  const selected = activity.filter(r => (!product || r.productCode === product) && (!platform || r.platformCode === platform));
  if (!selected.length) throw new Error('指定的货号或规格不在本店活动范围');
  const eligible = activity.filter(r => !r.erpCode && r.recognition?.items?.length);
  // 保持既有日志格式。局部选择和 --limit 只改变本次执行清单。
  const scope = shop + ':' + eligible.map(key).sort().join(',');
  const activityId = activity[0].activityId;
  const checkedAt = activity[0].checkedAt;
  if (activity.some(r => r.activityId !== activityId || r.checkedAt !== checkedAt)) {
    throw new Error('同店活动记录来自不同批次，请重新 check');
  }
  const sameActivity = activityId
    ? activityId === previous.activityId && previous.scope?.startsWith(shop + ':') && previous.brand === brand
    : previous.scope === scope;
  const log = sameActivity ? { ...previous, scope } : { scope, done: [], failed: [] };
  if (activityId) {
    if (sameActivity && checkedAt !== previous.checkedAt) {
      // ERP 刚回读过，重新变成未绑定的链接也要能正常处理。
      const bound = new Set(activity.filter(r => r.erpCode).map(key));
      const pending = new Set(eligible.map(key));
      log.done = log.done.filter(k => bound.has(k));
      log.failed = log.failed.filter(row => pending.has(row.recordKey));
    }
    log.brand = brand;
    log.activityId = activityId;
    log.checkedAt = checkedAt;
  }
  const done = new Set(log.done);
  const tasks = [];
  for (const record of selected) {
    if (record.erpCode || done.has(key(record))) continue;
    if (!record.recognition?.items?.length) throw new Error('请先完成识图：' + key(record));
    const items = resolveItems(record.platformCode, record.recognition.items, brand);
    if (items.some(item => !item.name || !Number.isSafeInteger(item.qty) || item.qty <= 0)) {
      throw new Error('匹配商品或数量无效：' + key(record));
    }
    const suite = items.length > 1 || items[0].qty > 1;
    tasks.push({record, key: key(record), items, suite});
  }
  tasks.sort((a, b) => Number(b.suite) - Number(a.suite));
  return { tasks: tasks.slice(0, limit), log, brand };
}

module.exports = { parseMatchOptions, planMatch };
