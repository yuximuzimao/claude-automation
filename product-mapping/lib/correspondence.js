'use strict';
/**
 * WHAT: 商品对应表全量读取（下载平台商品+读SKU映射+图片URL）
 * WHERE: check 流程 step 1.2/1.3 → 此模块
 * WHY: 对应表是 SKU 匹配的唯一数据源，读取不全会导致匹配遗漏
 * ENTRY: lib/check.js: readAllCorrespondence()
 */
const cdp = require('./cdp');
const { sleep } = require('./wait');
const { navigateErp } = require('./navigate');
const { recordKey } = require('./sku-identity');
const { readVisiblePlatformImageSrc } = require('./ops/platform-image');
const { downloadProducts, selectCorrespondenceShop } = require('./ops/download-products');

function attachImageUrlsByLink(products, imgMap) {
  for (const product of products) {
    for (const sku of product.skus) {
      const key = recordKey(product.productCode, sku.platformCode);
      if (imgMap[key]) sku.imgUrl = imgMap[key];
    }
  }
  return products;
}

/**
 * 纯读取：读取对应表数据（不触发平台商品下载）。
 * 假设调用方已 navigateErp 到商品对应表页面。
 * 副作用：点击店铺、空搜索、展开所有行、滚动页面。
 * @private
 */
async function _readCorrData(erpId, shopName) {
  await selectCorrespondenceShop(erpId, shopName);

  // 重置搜索筛选条件：清空 select 过滤（精确搜索→默认第一项）+ 清空搜索输入框
  // 必要性：navigateErp 在 session 新鲜时跳过 reload，前次 read-skus 的精确搜索/平台商家编码筛选会残留
  await cdp.eval(erpId,
    '(function(){' +
    // 重置 select[4]（搜索方式）+ select[5]（搜索字段）为第一个选项（最宽松，覆盖全量）
    '  var sels=Array.from(document.querySelectorAll(".el-select")).filter(function(s){' +
    '    return !s.closest(".el-dialog__wrapper");' +
    '  });' +
    '  [4,5].forEach(function(idx){' +
    '    var sel=sels[idx];' +
    '    if(!sel) return;' +
    '    var vm=sel.__vue__;' +
    '    if(!vm) return;' +
    '    var opts=vm.options||[];' +
    '    if(opts.length>0){vm.$emit("input",opts[0].value);vm.$emit("change",opts[0].value);}' +
    '  });' +
    '})()'
  );
  await sleep(800);

  // select 重置会异步重建输入框；必须等重建后重新查询 DOM，再清空并触发全量搜索
  await cdp.eval(erpId,
    '(function(){' +
    '  var editor=document.querySelector(".el-input-popup-editor");' +
    '  if(!editor) return;' +
    '  var inp=editor.querySelector("input");' +
    '  if(!inp) return;' +
    '  inp.value="";' +
    '  inp.dispatchEvent(new Event("input",{bubbles:true}));' +
    '  inp.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",keyCode:13,bubbles:true}));' +
    '  inp.dispatchEvent(new KeyboardEvent("keyup",{key:"Enter",keyCode:13,bubbles:true}));' +
    '})()'
  );
  await sleep(2000);

  // 强制回到第 1 页，避免沿用匹配阶段留下的分页状态
  const pageReset = await cdp.eval(erpId,
    '(function(){' +
    '  var pager=document.querySelector(".el-pagination .el-pager");' +
    '  if(!pager)return "no-pager";' +
    '  var active=pager.querySelector("li.active");' +
    '  if(active&&active.innerText.trim()==="1")return "already-first";' +
    '  var first=Array.from(pager.querySelectorAll("li.number")).find(function(li){return li.innerText.trim()==="1";});' +
    '  if(!first)return "first-not-found";' +
    '  first.click();return "clicked-first";' +
    '})()'
  );
  if (pageReset === 'clicked-first') await sleep(2500);
  if (pageReset === 'no-pager' || pageReset === 'first-not-found') {
    throw new Error(`对应表分页重置失败: ${pageReset}`);
  }

  const paginationInfo = await cdp.eval(erpId,
    '(function(){' +
    '  var p=document.querySelector(".el-pagination");' +
    '  var pager=p&&p.querySelector(".el-pager");' +
    '  var active=pager&&pager.querySelector("li.active");' +
    '  var vm=p&&p.__vue__;' +
    '  var total=vm&&Number.isFinite(Number(vm.total))?Number(vm.total):0;' +
    '  var pageSize=vm&&Number.isFinite(Number(vm.internalPageSize))?Number(vm.internalPageSize):0;' +
    '  if(!total){var t=p&&p.querySelector(".el-pagination__total");var m=t&&t.innerText.match(/(\\d+)/);total=m?parseInt(m[1]):0;}' +
    '  return JSON.stringify({current:active?parseInt(active.innerText):0,total:total,pageSize:pageSize||20});' +
    '})()'
  );
  if (!paginationInfo || paginationInfo.current !== 1 || paginationInfo.total <= 0) {
    throw new Error(`对应表分页状态异常: ${JSON.stringify(paginationInfo)}`);
  }
  const totalPages = Math.ceil(paginationInfo.total / paginationInfo.pageSize);
  console.error(`[corr] 分页已重置：共${paginationInfo.total}条，每页${paginationInfo.pageSize}条，${totalPages}页`);

  // 翻页循环读取全部数据（对应表每页 20 条，共可能 70+ 条）
  const allData = [];
  const imgMap = {}; // productCode::platformCode -> imgUrl，跨页累积
  let page = 1;

  while (true) {
    // ── 展开当前页所有行 ──────────────────────────────────────────────────────
    await cdp.eval(erpId,
      'var icons=document.querySelectorAll(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody > tr.el-table__row .el-table__expand-icon:not(.el-table__expand-icon--expanded)");' +
      'for(var i=0;i<icons.length;i++) icons[i].click();'
    );
    await sleep(2000);

    // 补展开（防漏）
    const expandedCount = await cdp.eval(erpId,
      '(function(){return document.querySelectorAll(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody > tr.el-table__row .el-table__expand-icon--expanded").length;})()'
    );
    const mainCount = await cdp.eval(erpId,
      '(function(){' +
      '  var tb=document.querySelector(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody");' +
      '  if(!tb) return 0;' +
      '  var rows=tb.children;var n=0;' +
      '  for(var i=0;i<rows.length;i++){if(rows[i].classList.contains("el-table__row"))n++;}' +
      '  return n;' +
      '})()'
    );
    if (expandedCount < mainCount) {
      await cdp.eval(erpId,
        'var icons=document.querySelectorAll(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody > tr.el-table__row .el-table__expand-icon:not(.el-table__expand-icon--expanded)");' +
        'for(var i=0;i<icons.length;i++) icons[i].click();'
      );
      await sleep(1500);
    }
    console.error(`[corr] 第${page}页 展开: ${expandedCount}/${mainCount}`);

    // ── 读取当前页文字数据 ─────────────────────────────────────────────────────
    const pageResults = await cdp.eval(erpId,
      '(function(){' +
      '  var mainTbody=document.querySelector(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody");' +
      '  if(!mainTbody) return JSON.stringify([]);' +
      '  var children=mainTbody.children;' +
      '  var results=[];var lastCode="";' +
      '  for(var i=0;i<children.length;i++){' +
      '    var row=children[i];' +
      '    if(row.classList.contains("el-table__row")){' +
      '      var tds=row.querySelectorAll("td");' +
      '      lastCode=tds[6]?tds[6].innerText.trim():"";' +
      '    } else {' +
      '      var expCell=row.querySelector(".el-table__expanded-cell");' +
      '      if(!expCell||!lastCode) continue;' +
      '      var tables=expCell.querySelectorAll("table");' +
      '      var tbl=null;' +
      '      for(var t=0;t<tables.length;t++){' +
      '        var srs=tables[t].querySelectorAll("tbody tr");' +
      '        if(srs.length>0&&srs[0].querySelectorAll("td").length>11){tbl=tables[t];break;}' +
      '      }' +
      '      if(!tbl) continue;' +
      '      var skus=[];' +
      '      var srs2=tbl.querySelectorAll("tbody tr");' +
      '      for(var s=0;s<srs2.length;s++){' +
      '        var sc=srs2[s].querySelectorAll("td");' +
      '        if(sc.length<12) continue;' +
      '        var ei=sc[11].querySelector("input");' +
      '        var en=sc[10].querySelector("input");' +
      '        skus.push({skuName:sc[4].innerText.trim(),platformCode:sc[5].innerText.trim(),erpCode:ei?ei.value:"",erpName:en?en.value:"",imgUrl:""});' +
      '      }' +
      '      if(lastCode) results.push({productCode:lastCode,skus:skus});' +
      '    }' +
      '  }' +
      '  return JSON.stringify(results);' +
      '})()'
    );
    const pageData = Array.isArray(pageResults) ? pageResults : [];
    allData.push(...pageData);
    console.error(`[corr] 第${page}页: ${pageData.length}条，累计${allData.length}条`);

    // ── 滚动收集当前页图片（懒加载）─────────────────────────────────────────
    // 收集单次：扫描全部展开行，回填 imgMap
    // 只读取 td[3] 中可见的 img；图片尚未加载时回退到可见 el-image 的 Vue src。
    const collectImgs = async () => {
      const batch = await cdp.eval(erpId,
        '(function(){' +
        '  var expCells=document.querySelectorAll(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody > tr > td.el-table__expanded-cell");' +
        '  var map={};' +
        '  var readVisiblePlatformImageSrc = ' + readVisiblePlatformImageSrc.toString() + ';' +
        '  for(var i=0;i<expCells.length;i++){' +
        '    var expRow=expCells[i].closest("tr");' +
        '    var mainRow=expRow?expRow.previousElementSibling:null;' +
        '    var mainTds=mainRow?mainRow.querySelectorAll("td"):[];' +
        '    var productCode=mainTds[6]?mainTds[6].innerText.trim():"";' +
        '    if(!productCode)continue;' +
        '    var rows=expCells[i].querySelectorAll("tbody tr");' +
        '    for(var j=0;j<rows.length;j++){' +
        '      var tds=rows[j].querySelectorAll("td");' +
        '      if(tds.length<6) continue;' +
        '      var pCode=tds[5]?tds[5].innerText.trim():"";' +
        '      if(!pCode) continue;' +
        '      var imageKey=productCode+"::"+pCode;' +
        '      var imgSrc=readVisiblePlatformImageSrc(tds[3]);' +
        '      if(imgSrc) map[imageKey]=imgSrc;' +
        '    }' +
        '  }' +
        '  return JSON.stringify(map);' +
        '})()'
      );
      if (batch && typeof batch === 'object') {
        let newCount = 0;
        for (const [k, v] of Object.entries(batch)) {
          if (!imgMap[k]) { imgMap[k] = v; newCount++; }
        }
        if (newCount > 0) process.stderr.write(`+${newCount}`);
      }
    };

    // 第一轮：逐步滚动触发懒加载。scrollHeight 每步重取（图片撑开行高后页面变长）
    const IMG_STEPS = 14;
    for (let i = 0; i <= IMG_STEPS; i++) {
      const sh = await cdp.eval(erpId, 'document.body.scrollHeight');
      await cdp.eval(erpId, `window.scrollTo(0, ${Math.floor(sh * i / IMG_STEPS)})`);
      await sleep(1000);
      await collectImgs();
    }
    process.stderr.write('\n');

    // 第二轮：确定性补抓——对本页仍缺 src 的展开行，定向滚到该行并等 src 变 http
    // 判据是「图加载完」，不是「时间到」，根治最后一页时序竞态
    for (let attempt = 0; attempt < 4; attempt++) {
      const missingOnPage = await cdp.eval(erpId,
        '(function(){' +
        '  var expCells=document.querySelectorAll(".el-table.prod-correspondence-table > .el-table__body-wrapper > .el-table__body > tbody > tr > td.el-table__expanded-cell");' +
        '  var miss=[];' +
        '  var readVisiblePlatformImageSrc = ' + readVisiblePlatformImageSrc.toString() + ';' +
        '  for(var i=0;i<expCells.length;i++){' +
        '    var rows=expCells[i].querySelectorAll("tbody tr");' +
        '    for(var j=0;j<rows.length;j++){' +
        '      var tds=rows[j].querySelectorAll("td");' +
        '      if(tds.length<6) continue;' +
        '      var pCode=tds[5]?tds[5].innerText.trim():"";' +
        '      if(!pCode) continue;' +
        '      var ok=!!readVisiblePlatformImageSrc(tds[3]);' +
        '      if(!ok){' +
        '        var rect=rows[j].getBoundingClientRect();' +
        '        miss.push({pCode:pCode, top:rect.top+window.scrollY});' +
        '      }' +
        '    }' +
        '  }' +
        '  return JSON.stringify(miss);' +
        '})()'
      );
      const miss = Array.isArray(missingOnPage) ? missingOnPage : [];
      if (miss.length === 0) break;
      process.stderr.write(`[补图]第${page}页缺${miss.length}张，第${attempt + 1}轮 `);
      for (const m of miss) {
        await cdp.eval(erpId, `window.scrollTo(0, ${Math.max(0, Math.floor(m.top - 200))})`);
        await sleep(1200);
      }
      await collectImgs();
      process.stderr.write('\n');
    }

    // ── 按总条数计算的准确页数翻页（btn-next 在末页可能不禁用）────────────────
    if (page >= totalPages) break;

    // 翻到下一页
    await cdp.eval(erpId, '(function(){var btn=document.querySelector("button.btn-next");if(btn&&!btn.disabled)btn.click();})()')
    await sleep(2500); // 等新页渲染
    page++;
    const currentPage = await cdp.eval(erpId,
      '(function(){var a=document.querySelector(".el-pagination .el-pager li.active");return a?parseInt(a.innerText):0;})()'
    );
    if (currentPage !== page) {
      throw new Error(`对应表翻页失败：期望第${page}页，实际第${currentPage}页`);
    }
  }

  // ── 合并图片 URL 回数据 ────────────────────────────────────────────────────
  const totalSkus = allData.reduce((n, p) => n + p.skus.length, 0);
  console.error(`[corr] 全部读取: ${allData.length}条产品, ${totalSkus} SKU, 图片${Object.keys(imgMap).length}张`);
  attachImageUrlsByLink(allData, imgMap);

  const missing = allData.flatMap(p => p.skus).filter(s => !s.imgUrl);
  if (missing.length > 0) {
    console.error(`[corr] ⚠️ 仍有 ${missing.length} 个SKU无图片:`);
    missing.slice(0, 5).forEach(s => console.error(`  - ${s.skuName} (${s.platformCode})`));
  }

  return allData;
}

/**
 * 读取对应表（含下载刷新）：通过共享 download-products 模块刷新平台商品，再读取数据。
 * 首次 check 使用；后置 check 应调用 readCorrWithoutDownload。
 */
async function readAllCorrespondence(erpId, shopName) {
  await downloadProducts(erpId, shopName);
  console.error('[corr] 页面就绪');
  return _readCorrData(erpId, shopName);
}

/**
 * 只读对应表（不触发下载）：navigate + 读取数据。
 * 后置 check 或只读核查复用现有活动范围时使用。
 */
async function readCorrWithoutDownload(erpId, shopName) {
  await navigateErp(erpId, '商品对应表');
  return _readCorrData(erpId, shopName);
}

/**
 * 查询特定货号的对应关系（不触发下载）
 */
async function readCorrespondence(erpId, shopName, productCode) {
  const all = await readCorrWithoutDownload(erpId, shopName);
  return all.find(r => r.productCode === productCode) || null;
}

module.exports = {
  selectCorrespondenceShop,
  readAllCorrespondence,
  readCorrWithoutDownload,
  readCorrespondence,
  attachImageUrlsByLink,
};
