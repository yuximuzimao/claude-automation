'use strict';
const { getTargetIds, getErpTargetId } = require('./lib/targets');
const { ok, fail } = require('./lib/result');
const { ensureAftersalesPaused, resumeAftersales, withErpSession } = require('./lib/erp-lock');

const [,, cmd, ...args] = process.argv;

async function main() {
  if (cmd === 'check' && args.includes('--skip-download')) {
    throw new Error('check --reuse-active 默认不下载，首次 check 默认下载；需要单独刷新平台商品时运行 download-products --shop <店铺>');
  }
  if (cmd === 'check' && args.some(arg => /^--(?:product|platform)(?:=|$)/.test(arg))) {
    throw new Error('check 核对整场活动；定向读取用 km-read，定向匹配用 match --product');
  }
  // 解析参数
  const opts = {};
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--shop') opts.shop = args[++i];
    else if (args[i] === '--brand') opts.brand = args[++i];
    else if (args[i] === '--product') opts.product = args[++i];
    else if (!opts._cmd) opts._cmd = args[i];
  }

  if (!cmd || cmd === '--help') {
    console.log(`用法:
  node cli.js targets                         — 检查浏览器标签页连通性
  node cli.js sku-detail <spuId>              — 读取鲸灵单个商品的 SKU 明细
  node cli.js jl-products                     — 抓取鲸灵活动商品列表
  node cli.js km-read <货号> --shop <店铺>     — 查商品对应表
  node cli.js km-archive <编码>               — 查商品档案V2
  node cli.js check --shop <店铺> --brand <品牌> — 首次完整核查（品牌必填，先刷新平台商品）
  node cli.js check --shop <店铺> --reuse-active — 后置核查（复用活动范围，不下载平台商品）
  node cli.js visual-pending --shop <店铺> [--product <货号>] — 查看当轮待识图链接
  node cli.js visual-ok <平台编码> "<商品A×N；商品B×N>" [--product <货号>]   — 记录识图确认
  node cli.js visual-flag <平台编码> "<商品A×N；商品B×N>" [--product <货号>] — 记录识图不符
  node cli.js match-test "<SKU名>" "<识图描述>" — 测试 SKU名 vs 识图结果比对
  node cli.js fetch-archive-names             — 读取档案V2普通商品全列表（含简称）
  node cli.js download-products --shop <店铺>   — 单独强制刷新平台商品（只需 ERP tab，不运行完整 check）
  node cli.js preview-match                       — 匹配前最终明细核对表（AI识图+自动配件，不展示 ERP 当前档案）
  node cli.js verify-table                        — 匹配后异常兜底核对表
  node cli.js match --shop <店铺> [--brand <品牌>] [--product <货号> [--platform <平台规格编码>]] [--limit N] — 在已确认的活动中写入待匹配项`);
    process.exit(0);
  }

  if (cmd === 'targets') {
    const ids = await getTargetIds();
    console.log(JSON.stringify(ok(ids), null, 2));
    return;
  }

  // ── 不需要浏览器连接的命令 ──
  if (cmd === 'preview-match') {
    const { main: previewMain } = require('./lib/preview-match');
    const result = previewMain();
    console.log(`✅ 生成完成: ${result.path}`);
    console.log(`   已匹配 ${result.matched} 项 | 待匹配 ${result.unmatched} 项`);
    require('child_process').exec(`open "${result.path}"`);
    return;
  }

  if (cmd === 'verify-table') {
    const { main: verifyMain } = require('./lib/verify-table');
    const result = verifyMain();
    console.log(`✅ 生成完成: ${result.path}`);
    console.log(`   共 ${result.skuCount} 个 SKU`);
    require('child_process').exec(`open "${result.path}"`);
    return;
  }

  if (cmd === 'visual-pending') {
    const { listRecordPending } = require('./lib/visual');
    const pending = listRecordPending(opts.shop, opts.product);
    if (!pending.length) {
      console.log('✅ 无待视觉核查项');
    } else {
      console.log(`⚠️  待视觉核查 ${pending.length} 项:\n`);
      pending.forEach((item, i) => {
        console.log(`[${i + 1}] ${item.productCode} | ${item.skuName}`);
        console.log(`    platformCode: ${item.platformCode}`);
        console.log(`    erpName: ${item.erpName}`);
        console.log(`    imgPath: ${item.imgPath || '无本地图片'}`);
        console.log('');
      });
    }
    return;
  }

  if (cmd === 'visual-ok' || cmd === 'visual-flag') {
    const platformCode = args[0];
    const notes = args[1] || '';
    if (!platformCode) {
      console.error(`用法: node cli.js ${cmd} <平台编码> "<识图描述>" [--product <货号>]`);
      process.exit(1);
    }
    const { recordVerdict } = require('./lib/visual');
    const { matchSku } = require('./lib/match');
    const fs = require('fs');
    const path = require('path');
    // 从报告里找该 platformCode 的完整 SKU 对象
    let skuObj = null;
    const reportDir = path.join(__dirname, 'data/reports');
    const files = fs.existsSync(reportDir)
      ? fs.readdirSync(reportDir).filter(f => f.endsWith('.json')).sort()
      : [];
    if (files.length) {
      const report = JSON.parse(fs.readFileSync(path.join(reportDir, files[files.length - 1]), 'utf8'));
      skuObj = report.products
        .flatMap(p => p.skus.map(s => ({ ...s, productCode: p.productCode })))
        .find(s =>
          s.platformCode === platformCode &&
          (!opts.product || s.productCode === opts.product)
        ) || null;
    }
    const verdict = cmd === 'visual-ok' ? 'ok' : 'mismatch';
    let matchDetail = '';
    if (notes && skuObj) {
      const r = matchSku(skuObj, notes);
      matchDetail = r.detail;
    }
    const saved = recordVerdict(platformCode, verdict, notes, matchDetail, opts.product || null);
    console.log(JSON.stringify(ok({ productCode: opts.product || null, platformCode, ...saved }), null, 2));
    return;
  }

  if (cmd === 'match-test') {
    const skuName = args[0];
    const visionText = args[1];
    if (!skuName || !visionText) {
      console.error('用法: node cli.js match-test "<SKU名>" "<识图描述>"');
      process.exit(1);
    }
    const { matchSku } = require('./lib/match');
    const result = matchSku(skuName, visionText);
    console.log(JSON.stringify(ok(result), null, 2));
    return;
  }

  // ── 只需 ERP tab 的命令（不调用 getTargetIds，避免鲸灵 tab 未开时报错） ──
  if (cmd === 'download-products') {
    if (!opts.shop) { console.error('用法: node cli.js download-products --shop <店铺>'); process.exit(1); }
    await ensureAftersalesPaused();
    const cdp = require('./lib/cdp');
    const { downloadProducts } = require('./lib/ops/download-products');
    const targets = await cdp.getTargets();
    const erp = targets.find(t => t.url && t.url.includes('superboss.cc'));
    if (!erp) { console.error('ERP tab 未找到，请确认快麦 ERP 已在浏览器中打开'); process.exit(1); }
    const erpId = erp.targetId || erp.id;
    await downloadProducts(erpId, opts.shop);
    console.log(JSON.stringify(ok({ done: true })));
    return;
  }

  // match 只操作 ERP，对已确认的 sku-records 执行写入；不应被无关的鲸灵 tab 阻塞
  if (cmd === 'match') {
    const { parseMatchOptions } = require('./lib/match-scope');
    const options = parseMatchOptions(args);
    await ensureAftersalesPaused();
    const erpId = await getErpTargetId();
    const { main: matchMain } = require('./lib/auto-match2');
    await matchMain(erpId, options);
    return;
  }

  // 匹配后的 check 可复用已确认活动范围，只需 ERP tab
  if (cmd === 'check' && args.includes('--reuse-active')) {
    if (!opts.shop) { console.error('用法: node cli.js check --shop <店铺> --reuse-active'); process.exit(1); }
    await ensureAftersalesPaused();
    const erpId = await getErpTargetId();
    const { runCheck } = require('./lib/check');
    const result = await runCheck(null, erpId, opts.shop, {
      reuseActiveScope: true,
      brand: opts.brand,
    });

    const skuTotal = (result.products || []).reduce((sum, product) => sum + ((product.skus || []).length), 0);
    const summary = result.summary || {};
    const complete = skuTotal > 0
      && summary.notInCorr === 0
      && summary.recognitionDone === skuTotal
      && summary.comparisonMatch === skuTotal
      && summary.comparisonMismatch === 0
      && summary.comparisonPending === 0
      && summary.pendingVisualReview === 0
      && summary.unmatchedAwaitingMatch === 0;

    if (complete) {
      await resumeAftersales();
      console.error('[check] 完成门禁全部通过，售后系统已自动恢复');
    } else {
      console.error('[check] 尚未达到最终完成门禁，售后系统保持停止');
    }

    console.log(JSON.stringify(result, null, 2));
    return;
  }

  if (cmd === 'km-read') {
    if (!args[0] || args[0].startsWith('--') || !opts.shop) throw new Error('用法: km-read <货号> --shop <店铺>');
    const { readCorrespondence } = require('./lib/correspondence');
    const record = await readCorrespondence(await getErpTargetId(), opts.shop, args[0]);
    console.log(JSON.stringify(record, null, 2));
    return;
  }

  if (!['sku-detail', 'jl-products', 'km-archive', 'check', 'fetch-archive-names'].includes(cmd)) {
    throw new Error('未知命令：' + cmd + '，请查看 --help');
  }
  // ── 其他命令需要两个浏览器标签页 ID ──
  const { jlId, erpId } = await getTargetIds();

  switch (cmd) {
    case 'sku-detail': {
      const spuId = args[0];
      if (!spuId) { console.error('用法: node cli.js sku-detail <spuId>'); process.exit(1); }
      const { getSkuDetails } = require('./lib/jl-sku-detail');
      const result = await getSkuDetails(jlId, spuId);
      console.log(JSON.stringify(result, null, 2));
      break;
    }
    case 'jl-products': {
      const { listActiveProducts } = require('./lib/jl-products');
      const result = await listActiveProducts(jlId);
      console.log(JSON.stringify(result, null, 2));
      break;
    }
    case 'km-archive': {
      const code = args[0];
      if (!code) { console.error('用法: node cli.js km-archive <编码>'); process.exit(1); }
      const { queryArchive, initArchiveComp } = require('./lib/archive');
      await initArchiveComp(erpId);
      const result = await queryArchive(erpId, code);
      console.log(JSON.stringify(result, null, 2));
      break;
    }
    case 'check': {
      if (!opts.shop || !opts.brand) {
        console.error('用法: node cli.js check --shop <店铺名> --brand <品牌>');
        process.exit(1);
      }
      await ensureAftersalesPaused();
      const { runCheck } = require('./lib/check');
      const result = await runCheck(jlId, erpId, opts.shop, {
        brand: opts.brand,
      });
      console.log(JSON.stringify(result, null, 2));
      break;
    }
    case 'fetch-archive-names': {
      const { main: fetchMain } = require('./lib/fetch-archive-names');
      await fetchMain(erpId);
      break;
    }
    default:
      console.error(`未知命令: ${cmd}`);
      process.exit(1);
  }
}

const usesErp = ['match', 'check', 'download-products', 'km-read', 'km-archive', 'fetch-archive-names'].includes(cmd);
(usesErp ? withErpSession(main) : main()).catch(e => {
  console.error(JSON.stringify(fail(e)));
  process.exit(1);
});
