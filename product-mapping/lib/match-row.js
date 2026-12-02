'use strict';
const cdp = require('./cdp');
const { waitFor } = require('./wait');

const { isVisible, isActiveLoadingMask } = require('./erp-dom');

// 在页面内定位一条复合链接。每次操作都重新定位，避免 Vue 重绘后复用旧节点。
function onRow(product, platform, shop, action) {
  const tables = [...document.querySelectorAll('.prod-correspondence-table')].filter(isVisible);
  if (tables.length !== 1) return null;
  const table = tables[0];
  const body = [...table.querySelectorAll('.el-table__body-wrapper')].find(el => isVisible(el) && el.closest('.el-table') === table);
  if (!body) return null;
  const parents = [...body.querySelectorAll('tbody tr.el-table__row')].filter(row =>
    isVisible(row) && !row.closest('.el-table__expanded-cell') && row.cells[6]?.innerText.trim() === product);
  if (parents.length !== 1) return null;
  const parent = parents[0];
  if (action === 'expand') {
    const icon = [...parent.querySelectorAll('.el-table__expand-icon')].find(isVisible);
    if (!icon) return null;
    if (!icon.classList.contains('el-table__expand-icon--expanded')) icon.click();
    return true;
  }
  const cell = parent.nextElementSibling?.cells[0];
  if (!cell?.classList.contains('el-table__expanded-cell') || !isVisible(cell)) return null;
  const candidates = [...cell.querySelectorAll('tbody tr')].filter(r =>
    isVisible(r) && r.cells.length >= 12 && r.cells[5].innerText.trim() === platform);
  if (candidates.length !== 1) return null;
  const row = candidates[0];
  const rowShop = row.cells[7].innerText.trim().replace(/\s+/g, '');
  const shopText = shop.replace(/\s+/g, '');
  if (rowShop !== shopText && !(rowShop.endsWith(shopText) && /^\d+$/.test(rowShop.slice(0, -shopText.length)))) {
    throw new Error('目标规格所在店铺不符：' + rowShop);
  }
  const link = name => [...row.querySelectorAll('a')].find(a => isVisible(a) && a.innerText.trim() === name);
  const field = row.cells[11].querySelector('input');
  const code = field?.value.trim() || '';
  if (!code && (link('解绑') || (!field && row.cells[11].innerText.trim()))) {
    throw new Error('目标行的绑定状态不明确，请回读对应表');
  }
  if (!code && !link('换') && !link('复制为套件')) return null;
  if (action === 'state') return { code, marked: Boolean(link('复制为套件')) };
  if (code) throw new Error('ERP 已绑定 ' + code + '，请回读核查');
  const selected = () => [...table.querySelectorAll('.el-table__expanded-cell tbody tr input[type=checkbox]:checked')]
    .filter(input => input.closest('tr')?.parentElement.tagName === 'TBODY' && input.closest('tr').cells.length >= 12);
  const box = row.querySelector('input[type=checkbox]');
  if (action === 'select') {
    for (const input of selected()) {
      if (!isVisible(input.closest('label') || input)) throw new Error('有不可见的旧勾选');
      if (input !== box) input.click();
    }
    if (!box || box.disabled || !isVisible(box.closest('label') || box)) throw new Error('目标规格不能勾选');
    if (!box.checked) box.click();
    return selected().length === 1 && box.checked;
  }
  if (action === 'mark') {
    if (!box?.checked || selected().length !== 1) throw new Error('标记套件前选中行发生变化');
    // 后台标签的菜单动画可能停在高度 0，只在刚触发按钮绑定的菜单内定位。
    const trigger = [...document.querySelectorAll('button.el-dropdown-selfdefine')].find(b =>
      isVisible(b) && b.innerText.trim() === '套件处理');
    const menuId = trigger?.getAttribute('data-km-suite-menu') || trigger?.getAttribute('aria-controls');
    const menu = menuId && document.getElementById(menuId);
    const entry = menu && [...menu.querySelectorAll('li.el-dropdown-menu__item')].find(e =>
      e.innerText.trim() === '标记套件');
    if (!entry) return null;
    entry.click();
    return true;
  }
  const button = link(action);
  if (!button) throw new Error('目标规格缺少按钮：' + action);
  button.click();
  return true;
}

async function rowAction(erpId, record, shopLabel, action) {
  const args = [record.productCode, record.platformCode, shopLabel, action];
  const result = await cdp.eval(erpId, `(() => {
    ${isVisible.toString()}
    try { return JSON.stringify({value: (${onRow.toString()})(...${JSON.stringify(args)})}); }
    catch (error) { return JSON.stringify({error: error.message}); }
  })()`);
  if (!result || result.error) throw new Error(result?.error || '对应表读取失败');
  return result.value;
}

async function openMatchRow(erpId, record, shopLabel) {
  const searched = await cdp.eval(erpId, `(async () => {
    ${isVisible.toString()}
    ${isActiveLoadingMask.toString()}
    const inputs = [...document.querySelectorAll('.el-input-popup-editor input')].filter(e =>
      isVisible(e) && !e.closest('.el-dialog__wrapper'));
    if (inputs.length !== 1) return false;
    const grid = [...document.querySelectorAll('.prod-correspondence-table')].find(isVisible);
    const store = grid?.__vue__?.store?.states;
    if (!store) return false;
    const before = store.data;
    const input = inputs[0];
    input.value = ${JSON.stringify(record.productCode)};
    input.dispatchEvent(new Event('input', {bubbles:true}));
    for (const type of ['keydown','keyup']) input.dispatchEvent(new KeyboardEvent(type, {key:'Enter',keyCode:13,bubbles:true}));
    const until = Date.now() + 10000;
    let sawLoading = false;
    while (Date.now() < until) {
      const busy = [...grid.querySelectorAll('.el-loading-mask')].some(isActiveLoadingMask);
      if (!busy && (sawLoading || store.data !== before)) return true;
      if (busy) sawLoading = true;
      await new Promise(resolve => setTimeout(resolve, 150));
    }
    return false;
  })()`);
  if (!searched) throw new Error('对应表货号查询未就绪');
  const ready = action => rowAction(erpId, record, shopLabel, action);
  await waitFor(() => ready('expand'), {label:'展开货号 ' + record.productCode});
  return waitFor(() => ready('state'), {label:'读取目标规格 ' + record.platformCode});
}

module.exports = { openMatchRow, rowAction };
