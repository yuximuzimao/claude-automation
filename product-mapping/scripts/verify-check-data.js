'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { imageFileName } = require('../lib/sku-identity');

function verifyCheckData({ report, records, imageDir, reportPath }) {
  if (!report || typeof report !== 'object' || !Array.isArray(report.products)) {
    throw new Error('核查报告格式无效：缺少 products 数组');
  }
  if (!report.shop || !report.brand || !report.checkTime || !report.activityId) {
    throw new Error('核查报告缺少 shop、brand、checkTime 或 activityId');
  }
  if (!records || typeof records !== 'object' || Array.isArray(records)) {
    throw new Error('sku-records.json 格式无效');
  }

  const checkDate = String(report.checkTime).slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(checkDate) || Number.isNaN(Date.parse(report.checkTime))) {
    throw new Error('核查报告 checkTime 无效');
  }
  // 旧报告没有 scope，原始文件名与记录使用同一个落盘日期。
  const reportName = reportPath && /^check-(.+)-(\d{4}-\d{2}-\d{2})\.json$/.exec(path.basename(reportPath));
  const scopeDate = reportName && reportName[1] === report.shop ? reportName[2] : checkDate;
  const expectedScope = report.scope ?? 'active-' + scopeDate;
  if (!/^active-\d{4}-\d{2}-\d{2}$/.test(expectedScope)) throw new Error('核查报告 scope 无效');

  const links = [];
  for (const product of report.products) {
    const productCode = String(product?.productCode || '').trim();
    for (const sku of Array.isArray(product?.skus) ? product.skus : []) {
      const platformCode = String(sku?.platformCode || '').trim();
      const identityProblems = [];
      if (!productCode) identityProblems.push('缺少货号 productCode');
      if (!platformCode) identityProblems.push('缺少平台规格编码 platformCode');
      if (identityProblems.length) {
        links.push({
          productCode,
          platformCode,
          skuName: String(sku?.skuName || '').trim(),
          identityProblems,
        });
      } else {
        links.push({ productCode, platformCode });
      }
    }
  }

  const missing = [];
  const expectedImages = new Set();

  for (const { productCode, platformCode, skuName, identityProblems } of links) {
    if (identityProblems) {
      missing.push({ productCode, platformCode, skuName, problems: identityProblems });
      continue;
    }
    const problems = [];
    const key = productCode + '::' + platformCode;
    const record = records[key];
    const filename = imageFileName(productCode, platformCode);
    expectedImages.add(filename);

    if (!record) {
      problems.push('缺少 SKU 记录');
    } else {
      if (record.productCode !== productCode || record.platformCode !== platformCode) {
        problems.push('链接身份不一致');
      }
      if (record.brand !== report.brand || record.shopName !== report.shop) {
        problems.push('品牌或店铺不一致');
      }
      if (
        record.scope !== expectedScope ||
        record.activityId !== report.activityId ||
        record.checkedAt !== report.checkTime
      ) {
        problems.push('不是同一轮 check 记录');
      }
      if (!record.imgUrl) problems.push('缺少原图地址');
    }

    if (!fs.existsSync(path.join(imageDir, filename))) {
      problems.push('缺少本地图片');
    }
    if (problems.length) missing.push({ productCode, platformCode, problems });
  }

  const actualImages = fs.existsSync(imageDir)
    ? fs.readdirSync(imageDir, { withFileTypes: true })
      .filter(entry => entry.isFile() && entry.name.toLowerCase().endsWith('.jpg'))
      .map(entry => entry.name)
    : [];
  const extraImages = actualImages.filter(name => !expectedImages.has(name));

  return { links: links.length, missing, extraImages };
}

function main() {
  const reportArgument = process.argv[2];
  if (!reportArgument || reportArgument === '--help') {
    console.error('用法：node scripts/verify-check-data.js <本轮首次 check 报告路径>');
    process.exitCode = reportArgument === '--help' ? 0 : 2;
    return;
  }

  const projectRoot = path.resolve(__dirname, '..');
  const reportPath = path.resolve(process.cwd(), reportArgument);
  const report = JSON.parse(fs.readFileSync(reportPath, 'utf8'));
  const records = JSON.parse(fs.readFileSync(path.join(projectRoot, 'data/sku-records.json'), 'utf8'));
  const result = verifyCheckData({
    report,
    reportPath,
    records,
    imageDir: path.join(projectRoot, 'data/imgs'),
  });

  console.log(JSON.stringify({ report: reportPath, ...result }, null, 2));
  if (result.missing.length || result.extraImages.length) process.exitCode = 1;
}

if (require.main === module) {
  try {
    main();
  } catch (error) {
    console.error('[verify-check-data] ' + error.message);
    process.exitCode = 1;
  }
}

module.exports = { verifyCheckData };
