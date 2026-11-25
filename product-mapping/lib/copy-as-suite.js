'use strict';
/**
 * 复制为套件：在「选择商品」弹窗批量精确查询规格，逐行勾选、填数量，最后确定
 *
 * 调用时机：mark-suite 完成后（目标行已出现「复制为套件」按钮）
 *
 * 用法：node lib/copy-as-suite.js <店铺> <货号> <platformCode> <子品JSON>
 * 子品JSON示例：'[{"name":"KGOS益生菌固体饮料 2g*15","qty":6},{"name":"KGOS手提保温壶","qty":1}]'
 *
 * ⚠️ 红线：
 *   1. 点击「复制为套件」前必须确认目标行存在该按钮（mark-suite 已完成）
 *   2. 回读每行保存的数量，提交前核对全部子品、种类数和总件数
 *   3. 确定按钮：找所有 .el-dialog__footer，取 getBoundingClientRect().height > 0 的那个
 *      不能用文字匹配（innerText 有时带空格）
 */
const cdp = require('./cdp');
const { navigateErp } = require('./navigate');
const { sleep } = require('./wait');
const { readSavedProductCatalog, updateProductIdentities } = require('./erp-identities');

// JS 表达式：找标题匹配且可见（height > 0）的弹窗 wrapper
const FIND_SELECT_DIALOG =
  'Array.from(document.querySelectorAll(\'.el-dialog__wrapper\')).find(function(d){' +
  'var t=d.querySelector(\'.el-dialog__title\');' +
  'return t&&t.innerText.trim()===\'选择商品\'&&d.getBoundingClientRect().height>0;})';

const FIND_REBIND_DIALOG =
  'Array.from(document.querySelectorAll(\'.el-dialog__wrapper\')).find(function(d){' +
  'var t=d.querySelector(\'.el-dialog__title\');' +
  'return t&&t.innerText.trim()===\'换对应商品\'&&d.getBoundingClientRect().height>0;})';

async function clickCopyAsSuite(erpId, platformCode) {
  const r = await cdp.eval(erpId, `(function(){
    var expCells = document.querySelectorAll('.el-table__expanded-cell');
    for(var c=0;c<expCells.length;c++){
      var rows = expCells[c].querySelectorAll('tbody tr');
      for(var i=0;i<rows.length;i++){
        var tds = rows[i].querySelectorAll('td');
        if(tds.length>=6 && tds[5].innerText.trim()===${JSON.stringify(platformCode)}){
          var links = Array.from(rows[i].querySelectorAll('a'));
          var btn = links.find(function(a){ return a.innerText.trim() === '复制为套件'; });
          if(!btn) return JSON.stringify({error:'复制为套件 not found', btns: links.map(function(a){return a.innerText;})});
          btn.click();
          return JSON.stringify({clicked:'复制为套件'});
        }
      }
    }
    return JSON.stringify({error:${JSON.stringify(platformCode)} + ' not found in expanded cells'});
  })()`);
  return r;
}

function isVisible(element) {
  const { width, height } = element.getBoundingClientRect();
  return width > 0 && height > 0;
}

function isActiveLoadingMask(mask) {
  if (!isVisible(mask)) return false;
  return !(mask.classList.contains('el-loading-fade-leave-active') && getComputedStyle(mask).opacity === '0');
}

function pickerRow(item) {
  return {
    key: item.key,
    name: item.title?.trim(),
    code: String(item.skuOuterId || item.outerId || '').trim(),
    outerId: String(item.outerId ?? ''),
    mainCode: String(item.mainOuterId || item.outerId || '').trim(),
    shortName: item.shortTitle?.trim() || '',
    createdAt: item.created,
    type: String(item.type),
    qty: item.num,
  };
}

function setInput(input, value) {
  input.value = value;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
}

function setSelect(select, value) {
  select.$emit('input', value);
  select.$emit('change', value);
  return select.$nextTick();
}

async function waitInPicker(read, label) {
  const end = Date.now() + 12000;
  while (Date.now() < end) {
    const result = read();
    if (result) return result;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(label);
}

async function inProductPicker(erpId, action, ...args) {
  const helpers = [isVisible, isActiveLoadingMask, pickerRow, setInput, setSelect, waitInPicker]
    .map(helper => helper.toString()).join('\n');
  const result = await cdp.eval(erpId, `(async function(){
    ${helpers}
    try {
      const dialog = ${FIND_SELECT_DIALOG};
      if (!dialog) throw new Error('选择商品弹窗不可见');
      const table = [...dialog.querySelectorAll('.el-table')].find(isVisible);
      const body = table && [...table.querySelectorAll('.el-table__body-wrapper')]
        .find(wrapper => isVisible(wrapper) && wrapper.closest('.el-table') === table);
      const pager = [...dialog.querySelectorAll('.el-pagination')].find(isVisible);
      const store = table?.__vue__?.store?.states;
      const item = table?.__vue__?.$parent;
      if (!store || !body || !pager?.__vue__ || !item) throw new Error('选择商品表格或分页控件未就绪');
      const value = await (${action.toString()})(
        {dialog, body, pager, store, item}, ...${JSON.stringify(args)}
      );
      return JSON.stringify({value});
    } catch (error) {
      return JSON.stringify({error: error.message});
    }
  })()`);
  if (!result || result.error) throw new Error(result?.error || '操作选择商品弹窗失败');
  return result.value;
}

function fetchPickerPage(erpId, operation, codes = []) {
  return inProductPicker(erpId, async ({dialog, pager, store}, operation, codes) => {
    const pagination = pager.__vue__;
    const previousPage = pagination.internalCurrentPage;
    const previousRows = store.data;
    const queryButton = label => [...dialog.querySelectorAll('button')]
      .find(button => isVisible(button) && button.innerText.trim() === label);
    let control;
    if (operation === 'query') {
      const input = label => [...dialog.querySelectorAll('input')]
        .find(field => isVisible(field) && field.placeholder === label);
      const type = input('商品类型')?.closest('.el-select')?.__vue__;
      const spec = input('规格商家编码');
      const widget = spec?.closest('.common-query-widget');
      const exact = [...widget?.querySelectorAll('.el-select') || []].find(isVisible)?.__vue__;
      const ordinary = type?.options.find(option =>
        ['普通商品', '普通商品(包含组合/加工)'].includes(option.label)
      );
      const precise = exact?.options.find(option => ['精准搜索', '精确搜索'].includes(option.label));
      const main = input('主商家编码');
      const name = input('商品名称');
      if (!ordinary || !precise || !main || !name) throw new Error('普通商品或规格商家编码查询控件缺失');
      if (type.value !== ordinary.value) await setSelect(type, ordinary.value);
      if (exact.value !== precise.value) await setSelect(exact, precise.value);
      if (type.value !== ordinary.value || exact.value !== precise.value) {
        throw new Error('普通商品或规格精准筛选未生效');
      }
      if (pagination.internalPageSize < codes.length) {
        const size = [...pager.querySelectorAll('.el-select')].find(isVisible)?.__vue__;
        const capacity = size?.options.map(option => Number(option.value)).sort((a, b) => a - b)
          .find(value => value >= codes.length);
        if (!capacity) throw new Error('当前每页可显示的最大规格数不足：' + codes.length);
        await setSelect(size, capacity);
        await waitInPicker(() => pagination.internalPageSize >= codes.length
          && store.data !== previousRows
          && ![...dialog.querySelectorAll('.el-loading-mask')].some(isActiveLoadingMask), '修改每页显示数量后，商品列表未完成刷新');
      }
      if (main.value) setInput(main, '');
      if (name.value) setInput(name, '');
      setInput(spec, codes.join(','));
      control = queryButton('查询');
    } else if (operation === 'next') {
      control = [...pager.querySelectorAll('button.btn-next')].find(isVisible);
    } else {
      control = queryButton('清空条件');
    }
    if (!control || control.disabled) throw new Error('商品列表查询或翻页按钮不可用');
    const beforeClick = store.data;
    control.click();
    const expectedPage = operation === 'next' ? previousPage + 1 : 1;
    return waitInPicker(() => {
      const { internalPageSize: size, internalCurrentPage: page, total } = pagination;
      const busy = [...dialog.querySelectorAll('.el-loading-mask')].some(isActiveLoadingMask);
      if (busy || store.data === beforeClick || page !== expectedPage) return null;
      if (store.data.length !== Math.min(size, Math.max(0, total - (page - 1) * size))) return null;
      return { page, size, total, items: store.data.map(pickerRow) };
    }, '商品查询或翻页未完成：第 ' + expectedPage + ' 页');
  }, operation, codes);
}

async function loadProductCatalog(erpId) {
  await fetchPickerPage(erpId, 'clear');
  let page = await fetchPickerPage(erpId, 'query');
  const { total, size } = page;
  const products = page.items.slice();
  while (products.length < total) {
    page = await fetchPickerPage(erpId, 'next');
    if (page.total !== total || page.size !== size) throw new Error('商品目录分页总数发生变化');
    products.push(...page.items);
  }
  if (products.length !== total || new Set(products.map(product => product.key)).size !== total) {
    throw new Error('ERP 商品目录存在缺页或重复的规格');
  }
  const catalog = new Map();
  for (const product of products) {
    if (product.type !== '0' || !product.name || !product.key || !product.code) continue;
    if (!catalog.has(product.name)) catalog.set(product.name, []);
    catalog.get(product.name).push(product);
  }
  return catalog;
}

async function refreshSuiteProductCatalog(erpId) {
  const catalog = await loadProductCatalog(erpId);
  const { read, added, updated } = updateProductIdentities([...catalog.values()].flat());
  console.log(`  ERP 商品目录已回读：${read} 种，身份资料新增 ${added} 条、更新 ${updated} 条`);
  return catalog;
}

async function fillProductRow(erpId, product, index) {
  return inProductPicker(erpId, async ({body, store, item}, product, index) => {
    const fresh = pickerRow(store.data[index] || {});
    if (fresh.key !== product.key || fresh.code !== product.code || fresh.name !== product.name || fresh.type !== '0') {
      throw new Error('规格结果已变化：' + product.name);
    }
    const readRow = () => {
      const rows = [...body.querySelectorAll('tr.el-table__row[data-row="' + index + '"]')].filter(isVisible);
      if (rows.length !== 1) return null;
      const row = rows[0];
      const cells = [...row.cells].filter(isVisible).map(cell => cell.innerText.trim());
      if (!cells.includes(product.name) || !cells.includes(fresh.outerId)) {
        throw new Error('显示行的完整商品名或商家编码不符：' + product.name);
      }
      const region = body.getBoundingClientRect();
      const rect = row.getBoundingClientRect();
      return rect.top >= region.top - 1 && rect.bottom <= region.bottom + 1 ? row : null;
    };
    if (!readRow()) {
      const rowHeight = body.scrollHeight / store.data.length;
      body.scrollTop = (index + 0.5) * rowHeight - body.clientHeight / 2;
      body.dispatchEvent(new Event('scroll', { bubbles: true }));
    }
    const row = await waitInPicker(readRow, '滚动后未找到目标规格行：' + product.code);
    const checkbox = [...row.querySelectorAll('input[type=checkbox]')]
      .find(input => !input.disabled && isVisible(input.closest('label') || input));
    if (!checkbox) throw new Error('目标规格不能勾选：' + product.name);
    if (!checkbox.checked) checkbox.click();
    const amount = await waitInPicker(() => {
      const selectedRow = readRow();
      return selectedRow && [...selectedRow.querySelectorAll('input[role=spinbutton]')].find(isVisible);
    }, '未找到目标规格自己的数量框：' + product.name);
    amount.focus();
    setInput(amount, String(product.qty));
    amount.blur();
    await waitInPicker(() => item.multipleSelection.some(row => {
      const selected = pickerRow(row);
      return selected.key === product.key && selected.name === product.name
        && selected.code === product.code && Number(selected.qty) === product.qty;
    }), '选中规格的数量未写入：' + product.name);
  }, product, index);
}

function readSelection(erpId) {
  return inProductPicker(erpId, ({dialog, item}) => {
    const counts = dialog.innerText.match(/已选择商品[：:]\s*(\d+)\s*已选择商品总数[：:]\s*(\d+)/);
    if (!counts) throw new Error('未找到已选择商品的种类数和总件数');
    return {
      kinds: Number(counts[1]),
      total: Number(counts[2]),
      items: item.multipleSelection.map(pickerRow),
    };
  });
}

function planSuiteProducts(products, catalog) {
  const planned = new Map();
  const unresolved = [];
  for (const item of products) {
    const candidates = catalog.get(item.name) || [];
    const product = candidates[0];
    if (candidates.length !== 1 || product.code.includes(',') || planned.has(product.code)) {
      unresolved.push(item.name);
    } else {
      planned.set(product.code, { ...product, qty: item.qty });
    }
  }
  return { planned, unresolved };
}

async function querySuiteProducts(erpId, planned) {
  const codes = [...planned.keys()];
  const results = await fetchPickerPage(erpId, 'query', codes);
  if (results.total !== codes.length || results.items.length !== codes.length
    || new Set(results.items.map(row => row.code)).size !== codes.length
    || results.items.some(row => {
      const product = planned.get(row.code);
      return !product || row.type !== '0' || row.name !== product.name
        || (product.mainCode && row.mainCode !== product.mainCode)
        || (product.key && row.key !== product.key);
    })) {
    return null;
  }
  return results.items.map(row => ({ ...row, qty: planned.get(row.code).qty }));
}

async function prepareSuiteProducts(erpId, products, runCatalog = {}) {
  if (!products.length || products.some(item => !item.name || !Number.isSafeInteger(item.qty) || item.qty <= 0)) {
    throw new Error('套件缺少商品或正整数数量');
  }
  runCatalog.products ??= readSavedProductCatalog();
  let { planned, unresolved } = planSuiteProducts(products, runCatalog.products);
  let matches = unresolved.length ? null : await querySuiteProducts(erpId, planned);
  if (!matches) {
    const reason = unresolved.length
      ? '缺少唯一的已保存商品规格：' + unresolved.join('、')
      : '已保存规格的查询结果与商品明细不一致';
    console.log(`  ${reason}，回读 ERP 商品目录`);
    runCatalog.products = await refreshSuiteProductCatalog(erpId);
    ({ planned, unresolved } = planSuiteProducts(products, runCatalog.products));
    if (unresolved.length) throw new Error('ERP 目录未找到唯一普通商品规格：' + unresolved.join('、'));
    matches = await querySuiteProducts(erpId, planned);
    if (!matches) throw new Error('刷新目录后的精准查询结果仍与待选明细不一致');
  }
  const expectedByCode = new Map(matches.map(row => [row.code, row]));

  // 列表 watcher 完成后清空历史勾选，底部计数和选择数据必须同时归零。
  await inProductPicker(erpId, async ({item}) => {
    item.clearSelection();
    item.updateCheckRows([]);
    await item.$nextTick();
  });
  const cleared = await readSelection(erpId);
  if (cleared.kinds || cleared.total || cleared.items.length) throw new Error('清空商品选择失败');
  for (const [index, product] of matches.entries()) {
    await fillProductRow(erpId, product, index);
    console.log(`  规格 ${product.code} ${product.name}×${product.qty}，已回读数量`);
  }

  const selected = await readSelection(erpId);
  const total = products.reduce((sum, item) => sum + item.qty, 0);
  if (selected.kinds !== matches.length || selected.total !== total || selected.items.length !== matches.length
    || new Set(selected.items.map(row => row.code)).size !== matches.length
    || selected.items.some(row => {
      const product = expectedByCode.get(row.code);
      return !product || row.type !== '0' || row.name !== product.name
        || row.key !== product.key || Number(row.qty) !== product.qty;
    })) {
    throw new Error(`已选套件明细不一致：种类 ${selected.kinds}/${matches.length}，总件数 ${selected.total}/${total}`);
  }
  return { kinds: selected.kinds, total: selected.total, items: selected.items };
}

async function confirmDialog(erpId) {
  // 找所有 footer，取 getBoundingClientRect().height > 0 的那个，点 el-button--primary
  const r = await cdp.eval(erpId,
    `(function(){var w=${FIND_SELECT_DIALOG};` +
    `if(!w)return JSON.stringify({error:'dialog not found'});` +
    `var footers=Array.from(w.querySelectorAll('.el-dialog__footer'));` +
    `var vf=footers.find(function(f){return f.getBoundingClientRect().height>0;});` +
    `if(!vf)return JSON.stringify({error:'no visible footer'});` +
    `var btn=vf.querySelector('button.el-button--primary');` +
    `if(!btn)return JSON.stringify({error:'primary button not found'});` +
    `btn.click();return JSON.stringify({clicked:true});` +
    `})()`,
  );
  if (r && r.error) throw new Error(r.error);
  // ERP 保存成功后的关闭时间会随页面负载波动，不能用固定 2 秒做一次性判断。
  // 最多轮询 60 秒；「选择商品」关闭或「换对应商品」出现都表示确认已被接收。
  let confirmState = null;
  for (let attempt = 0; attempt < 120; attempt++) {
    await sleep(500);
    confirmState = await cdp.eval(erpId,
      `(function(){` +
      `var select=Array.from(document.querySelectorAll('.el-dialog__wrapper')).find(function(w){` +
      `  return (w.querySelector('.el-dialog__title')||{}).innerText==='选择商品';` +
      `});` +
      `var rebind=${FIND_REBIND_DIALOG};` +
      `return JSON.stringify({selectClosed:!select||select.getBoundingClientRect().height===0,rebindAppeared:!!rebind});` +
      `})()`,
    );
    if (confirmState && (confirmState.selectClosed || confirmState.rebindAppeared)) break;
  }
  if (!confirmState || (!confirmState.selectClosed && !confirmState.rebindAppeared)) {
    throw new Error('点确定后弹窗 60 秒内未关闭');
  }

  // 检查是否出现「换对应商品」弹窗（已有同比例套件时触发）
  const r3 = await cdp.eval(erpId,
    `(function(){var w=${FIND_REBIND_DIALOG};` +
    `if(!w)return JSON.stringify({appeared:false});` +
    `var rows=Array.from(w.querySelectorAll('tbody tr'));` +
    `var info=rows.slice(0,3).map(function(r){return r.innerText.replace(/\\t+/g,' ').trim().substring(0,80);});` +
    `return JSON.stringify({appeared:true,rows:info});` +
    `})()`,
  );
  console.log('[换对应商品 check]', r3);

  if (r3 && r3.appeared) {
    // 点 radio 选中第一条，再点确定
    const r4 = await cdp.eval(erpId,
      `(function(){var w=${FIND_REBIND_DIALOG};` +
      `var radio=w.querySelector('input[type=radio].el-radio__original');` +
      `if(!radio)return JSON.stringify({error:'radio not found'});` +
      `radio.click();` +
      `var label=radio.closest('.el-radio');` +
      `if(label)label.click();` +
      `return JSON.stringify({selected:true});` +
      `})()`,
    );
    console.log('[换对应商品 select]', r4);
    if (r4 && r4.error) throw new Error(r4.error);
    await sleep(300);

    const r5 = await cdp.eval(erpId,
      `(function(){var w=${FIND_REBIND_DIALOG};` +
      `var footers=Array.from(w.querySelectorAll('.el-dialog__footer'));` +
      `var vf=footers.find(function(f){return f.getBoundingClientRect().height>0;});` +
      `if(!vf)return JSON.stringify({error:'no visible footer'});` +
      `var btn=vf.querySelector('button.el-button--primary');` +
      `if(!btn)return JSON.stringify({error:'no primary btn'});` +
      `btn.click();return JSON.stringify({clicked:btn.innerText.trim()});` +
      `})()`,
    );
    console.log('[换对应商品 confirm]', r5);
    if (r5 && r5.error) throw new Error(r5.error);
    await sleep(2000);
    console.log('[换对应商品] 已换绑已有套件商品');
    return { mode: 'rebind' };
  }

  return { mode: 'new' };
}

async function main(erpId, shopName, productCode, platformCode, products) {
  // 被 cli.js 调用时传参，否则从命令行读
  if (!shopName) {
    [shopName, productCode, platformCode] = process.argv.slice(2, 5);
    products = JSON.parse(process.argv[5] || '[]');
  }
  if (!erpId) erpId = '075D3D5770F69781F17A14C418D00338';
  if (!products || !products.length) {
    console.error('用法: node copy-as-suite.js <店铺> <货号> <platformCode> \'[{"name":"...","qty":N}]\'');
    process.exit(1);
  }

  console.log(`[copy-as-suite] 店铺=${shopName} 货号=${productCode} SKU=${platformCode}`);
  console.log(`[copy-as-suite] 子品 ${products.length} 个:`, products.map(p => `${p.name}×${p.qty}`).join(', '));

  // Step1: 导航到商品对应表（必须 reload，防脏数据）
  await navigateErp(erpId, '商品对应表');
  await sleep(2000);

  // Step2: 点店铺
  const r1 = await cdp.eval(erpId, `(function(){
    var spans = Array.from(document.querySelectorAll('span'));
    var t = spans.find(function(s){ return s.innerText.trim().includes(${JSON.stringify(shopName)}) && s.className.includes('el-tooltip'); });
    if(!t) return JSON.stringify({error:${JSON.stringify(shopName)} + ' not found'});
    t.click(); return JSON.stringify({clicked:${JSON.stringify(shopName)}});
  })()`);
  console.log('[shop]', r1);
  if (r1 && r1.error) throw new Error(r1.error);
  await sleep(2000);

  // Step3: 刷新列表（空搜索回车）
  await cdp.eval(erpId,
    '(function(){' +
    '  var inputs = Array.from(document.querySelectorAll("input[type=text],input:not([type])"));' +
    '  var inp = inputs.find(function(i){ return (i.placeholder||"").includes("请输入商家编码"); });' +
    '  if(!inp) return;' +
    '  inp.value="";' +
    '  inp.dispatchEvent(new Event("input",{bubbles:true}));' +
    '  inp.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",keyCode:13,bubbles:true}));' +
    '  inp.dispatchEvent(new KeyboardEvent("keyup",{key:"Enter",keyCode:13,bubbles:true}));' +
    '})()'
  );
  await sleep(3000);

  // Step4: 展开货号行（精确匹配 tds[6]）
  const r3 = await cdp.eval(erpId, `(function(){
    var rows = Array.from(document.querySelectorAll('.el-table__body-wrapper .el-table__body tbody tr.el-table__row'));
    var target = rows.find(function(r){ var tds=r.querySelectorAll('td'); return tds[6]&&tds[6].innerText.trim()===${JSON.stringify(productCode)}; });
    if(!target) return JSON.stringify({error:${JSON.stringify(productCode)} + ' row not found'});
    var expand = target.querySelector('.el-table__expand-icon:not(.el-table__expand-icon--expanded)');
    if(!expand) return JSON.stringify({error:'expand icon not found'});
    expand.click(); return JSON.stringify({expanded:${JSON.stringify(productCode)}});
  })()`);
  console.log('[expand]', r3);
  if (r3 && r3.error) throw new Error(r3.error);
  await sleep(2000);

  // Step5: 点「复制为套件」
  const r4 = await clickCopyAsSuite(erpId, platformCode);
  console.log('[copy-as-suite btn]', r4);
  if (r4 && r4.error) throw new Error(r4.error);
  await sleep(1500);

  // Step6: 批量查询规格，逐行填写并核对总数
  await prepareSuiteProducts(erpId, products);

  // Step7: 点确定（可见 footer 的 primary 按钮）
  await confirmDialog(erpId);
  console.log(`[done] ${platformCode} 套件子品配置完成，共 ${products.length} 种商品`);
}

if (require.main === module) { main().catch(e => { console.error('[ERROR]', e.message); process.exit(1); }); }
module.exports = { main, prepareSuiteProducts, confirmDialog, refreshSuiteProductCatalog };
