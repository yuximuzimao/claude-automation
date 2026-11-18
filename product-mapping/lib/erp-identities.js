'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { safeWriteJson } = require('./utils/safe-write');

const IDENTITY_FILE = path.join(__dirname, '../data/products/erp-identities.json');

function readIdentities() {
  let payload;
  try {
    payload = JSON.parse(fs.readFileSync(IDENTITY_FILE, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT') return { schemaVersion: 1, products: [] };
    throw error;
  }
  if (!Array.isArray(payload?.products)) throw new Error('ERP 商品身份资料缺少 products 列表');
  return payload;
}

function readSavedProductCatalog() {
  const catalog = new Map();
  for (const item of readIdentities().products) {
    const name = item?.erpName;
    if (item?.archiveType !== '0' || !name || !Array.isArray(item.specMerchantCodes)) continue;
    for (const code of new Set(item.specMerchantCodes)) {
      if (typeof code !== 'string' || !code || code.includes(',')) continue;
      if (!catalog.has(name)) catalog.set(name, []);
      catalog.get(name).push({ name, code, mainCode: item.mainMerchantCode });
    }
  }
  return catalog;
}

function updateProductIdentities(liveProducts) {
  const existing = readIdentities();
  const current = new Map();
  for (const row of liveProducts) {
    if (row.type !== '0' || !row.mainCode || !row.name || !row.code) continue;
    if (!current.has(row.mainCode)) {
      const item = {
        erpName: row.name,
        shortName: row.shortName,
        mainMerchantCode: row.mainCode,
        specMerchantCodes: [],
        archiveType: row.type,
      };
      if (Number.isSafeInteger(row.createdAt)) item.createdAt = row.createdAt;
      current.set(row.mainCode, item);
    }
    const item = current.get(row.mainCode);
    if (item.erpName !== row.name) throw new Error('ERP 主商家编码对应多个商品名：' + row.mainCode);
    if (!item.specMerchantCodes.includes(row.code)) item.specMerchantCodes.push(row.code);
  }
  if (!current.size) throw new Error('ERP 目录未读到可保存的普通商品规格');

  const previous = new Map(existing.products.map(item => [item.mainMerchantCode, item]));
  let added = 0;
  let updated = 0;
  for (const [code, item] of current) {
    item.specMerchantCodes.sort();
    const old = previous.get(code);
    const merged = { ...old, ...item };
    if (!old) added++;
    else if (JSON.stringify(old) !== JSON.stringify(merged)) updated++;
    previous.set(code, merged);
  }
  if (added || updated || !existing.updatedAt) {
    safeWriteJson(IDENTITY_FILE, {
      ...existing,
      purpose: 'ERP 商品身份资料，供商品匹配预填规格商家编码和审单补全身份。',
      source: '快麦 ERP 商品档案 V2 初始采集，后续由选择商品弹窗实时回读维护。',
      updatedAt: new Date().toISOString(),
      products: [...previous.values()],
    });
  }
  return { read: current.size, added, updated, total: previous.size };
}

module.exports = { readSavedProductCatalog, updateProductIdentities };
