'use strict';
const cdp = require('./cdp');
const { isVisible, isActiveLoadingMask } = require('./erp-dom');

// 由 match 在精确定位的未绑定行打开“换对应商品”后调用。
async function chooseSingleProduct(erpId, name) {
  const result = await cdp.eval(erpId, `(async () => {
    const name = ${JSON.stringify(name)};
    ${isVisible.toString()}
    ${isActiveLoadingMask.toString()}
    const wait = async (read, label) => {
      const end = Date.now() + 10000;
      while (Date.now() < end) {
        const value = read();
        if (value) return value;
        await new Promise(resolve => setTimeout(resolve, 150));
      }
      throw new Error(label);
    };
    try {
      const dialog = await wait(() => [...document.querySelectorAll('.el-dialog__wrapper')].find(d =>
        isVisible(d) && d.querySelector('.el-dialog__title')?.innerText.trim() === '换对应商品'), '未打开换对应商品弹窗');
      const controls = [...dialog.querySelectorAll('.el-select')].filter(isVisible);
      for (const [index, label] of ['精确搜索','商品名称','普通商品'].entries()) {
        const select = controls[index]?.__vue__;
        const option = select?.options?.find(o => o.label === label);
        if (!option) throw new Error('未找到换绑查询条件：' + label);
        if (select.value !== option.value) {
          select.$emit('input', option.value);
          select.$emit('change', option.value);
          await select.$nextTick();
        }
        if (select.value !== option.value) throw new Error('换绑查询条件未生效：' + label);
      }
      const input = [...dialog.querySelectorAll('input[placeholder="商品名称"]')].find(isVisible);
      if (!input) throw new Error('未找到商品名称输入框');
      const grid = [...dialog.querySelectorAll('.el-table')].find(isVisible);
      const store = grid?.__vue__?.store?.states;
      if (!store) throw new Error('商品列表未就绪');
      const before = store.data;
      const codeOf = row => {
        const table = row.closest('.el-table');
        const header = [...table.querySelectorAll('th')].find(th =>
          th.closest('.el-table') === table && isVisible(th) && th.innerText.trim() === '商家编码');
        return header && row.cells[header.cellIndex]?.innerText.trim();
      };
      input.value = name;
      input.dispatchEvent(new Event('input', {bubbles:true}));
      for (const type of ['keydown','keyup']) input.dispatchEvent(new KeyboardEvent(type,{key:'Enter',keyCode:13,bubbles:true}));
      let sawLoading = false;
      const master = await wait(() => {
        if ([...dialog.querySelectorAll('.el-loading-mask')].some(isActiveLoadingMask)) {
          sawLoading = true;
          return null;
        }
        if (!sawLoading && store.data === before) return null;
        const rows = [...dialog.querySelectorAll('.el-table__body tbody tr.el-table__row')].filter(row =>
          isVisible(row) && !row.closest('.el-table__expanded-cell') && [...row.cells].some(c => c.innerText.trim() === name));
        if (rows.length > 1) throw new Error('多个同名普通商品：' + name);
        return rows[0];
      }, '未精确命中普通商品：' + name);
      let row = master;
      let radio = row.querySelector('input[type=radio]');
      if (!radio) {
        const expand = [...master.querySelectorAll('.el-table__expand-icon')].find(isVisible);
        if (!expand) throw new Error('商品缺少规格选项：' + name);
        if (!expand.classList.contains('el-table__expand-icon--expanded')) expand.click();
        row = await wait(() => {
          const cell = master.nextElementSibling?.querySelector('td.el-table__expanded-cell');
          const candidates = [...cell?.querySelectorAll('tr.el-table__row') || []].filter(r =>
            isVisible(r) && r.querySelector('input[type=radio]'));
          if (candidates.length > 1) throw new Error('ERP 返回多个可选规格，无法按唯一候选继续：' + name);
          return candidates[0];
        }, '未找到目标商品的可选规格：' + name);
        radio = row.querySelector('input[type=radio]');
      }
      const code = codeOf(row);
      if (!code) throw new Error('换绑规格编码未核实：' + name);
      if (radio.disabled || !isVisible(radio.closest('label') || radio)) throw new Error('规格不可选：' + code);
      if (!radio.checked) radio.click();
      await wait(() => radio.isConnected && radio.checked, '规格勾选未生效');
      const buttons = [...dialog.querySelectorAll('.el-dialog__footer button.el-button--primary')]
        .filter(b => isVisible(b) && !b.disabled && b.innerText.replace(/\\s/g,'') === '确定');
      if (buttons.length !== 1) throw new Error('换绑确定按钮不唯一');
      buttons[0].click();
      return JSON.stringify({code});
    } catch (error) { return JSON.stringify({error:error.message}); }
  })()`);
  if (!result?.code) throw new Error(result?.error || '单品换绑失败');
  return result.code;
}

module.exports = { chooseSingleProduct };
