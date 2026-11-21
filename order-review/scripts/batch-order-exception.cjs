#!/usr/bin/env node
'use strict';

const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const { homedir } = require('node:os');
const path = require('node:path');
const { createInterface } = require('node:readline/promises');
const { setTimeout: sleep } = require('node:timers/promises');
const { parseArgs } = require('node:util');
const cdp = require('../../aftersales-automation/lib/cdp');

const ERP_ORIGIN = 'https://erpb.superboss.cc';
const ORDER_ROUTE = '#/tradeNew/manage/';
const REASON = '散单';
const CLOSED = '交易关闭';
const DEFAULT_WORKBOOK = path.join(homedir(), 'Desktop', '异常订单.xlsx');
const STATE_DIR = path.join(homedir(), 'Library', 'Application Support', 'Order Review', 'batch-order-exception');
const LOG = path.join(STATE_DIR, 'progress.log');
const LOCK = path.join(STATE_DIR, '.run.lock');

function readOrderIds(workbook) {
  // 现用表格是单工作表、A 列无表头，按行序读取，保留编号文本。
  const reader = String.raw`
import json, re, sys
from openpyxl import load_workbook

book = load_workbook(sys.argv[1], read_only=True, data_only=False)
try:
    if len(book.worksheets) != 1:
        sys.exit('预期只有一个工作表')
    ids = []
    seen = set()
    for index, (value,) in enumerate(book.worksheets[0].iter_rows(min_col=1, max_col=1, values_only=True), 1):
        if value is None:
            continue
        order_id = str(value).strip()
        if not re.fullmatch(r'[0-9]{9}', order_id):
            sys.exit(f'A{index} 不是完整的九位编号')
        if order_id in seen:
            sys.exit(f'A{index} 的订单号重复')
        ids.append(order_id)
        seen.add(order_id)
    print(json.dumps(ids))
finally:
    book.close()
`;
  const ids = JSON.parse(execFileSync('python3', ['-c', reader, workbook], { encoding: 'utf8' }));
  if (!ids.length) throw new Error('表格 A 列没有订单号');
  return ids;
}

// 在页面内重取行和弹窗，检查与相应点击在同一次调用中完成。
function orderPage(action, id, origin, route, reason, closedStatus) {
  const visible = node => {
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    // 快麦的原生勾选控件有透明样式，仍覆盖在可见的勾选图标上。
    return rect.width > 0 && rect.height > 0 && style.visibility === 'visible';
  };
  const all = (selector, scope = document) => [...scope.querySelectorAll(selector)].filter(visible);
  const label = node => (node.innerText || node.value || '').replace(/[\s\uE000-\uF8FF]/g, '');
  const enabled = node => !node.disabled && !node.matches('.is-disabled, .disabled, [aria-disabled="true"]');
  const fail = message => ({ error: message });

  if (location.origin !== origin || location.hash.split('?')[0] !== route || all('.inner-login-wrapper').length) {
    return fail('当前标签页已离开已登录的快麦 ERP 订单管理页');
  }

  const dialogSelector = '.el-dialog__wrapper, .el-message-box__wrapper, .rc-kmui-com-dlg, [role="dialog"]';
  const visibleDialogs = all(dialogSelector);
  const dialogs = visibleDialogs.filter(dialog => !visibleDialogs.some(other => other !== dialog && other.contains(dialog)));
  const loading = all('.el-loading-mask, .rc-kmui-loading-mask').some(node => getComputedStyle(node).opacity !== '0');
  const searchBoxes = all('input.el-input__inner').filter(input => input.placeholder.includes('系统单号'));
  const searchTypes = all('input[value="mixKey"]');
  const rows = all('.module-trade-list-item');
  const boxesIn = row => all('input.J_Checkbox[data-name="check_select_item"]', row);
  const selectedRows = rows.filter(row => boxesIn(row).some(box => box.checked));
  const summaries = all('.inline-block span').filter(node => /^已勾选[：:]$/.test(label(node)));
  const total = summaries.map(node => label(node.parentElement).match(/订单数[：:]([0-9]+)/)?.[1]);
  const selectedTotal = total.length === 1 && total[0] !== undefined ? Number(total[0]) : null;
  const row = rows.length === 1 ? rows[0] : null;
  const ptid = row && all('.trade-cell.trade-ptid[data-field="ptid"]', row);
  const matched = ptid && ptid.length === 1 && (
    all('span', ptid[0]).some(span => label(span) === id) || label(ptid[0]).split(/[；;]/).includes(id)
  );
  const statusCells = matched ? all('.trade-cell[data-field="exceptionStatus"]', row) : [];
  const status = statusCells.length === 1 ? label(statusCells[0]) : null;
  const hasReason = status !== null && status.split(/[,，;；、]/).includes(reason);
  const tradeCells = matched ? all('.trade-cell[data-field="status"]', row) : [];
  const tradeStatus = tradeCells.length === 1 ? label(tradeCells[0]) : null;
  const boxes = matched ? boxesIn(row) : [];
  const searchReady = searchBoxes.length === 1 && searchTypes.length === 1 && searchTypes[0].checked;
  const targetReady = searchReady && searchBoxes[0].value.trim() === id && status !== null && !!tradeStatus && boxes.length === 1;
  const onlySelected = targetReady && boxes[0].checked && selectedRows.length === 1 && selectedTotal === 1;

  if (action === 'status') {
    return { ready: searchReady && !loading && !dialogs.length, targetReady, status, hasReason, tradeStatus, rows: rows.length,
      dialog: dialogs.length > 0, loading, selected: selectedRows.length, selectedTotal };
  }
  if (action === 'search') {
    if (!searchReady || loading || dialogs.length) return fail('搜索条件未就绪，需保留「系统单号」组合搜索和订单管理页');
    const input = searchBoxes[0];
    // 沿用售后 makeSearchJS 的四合一输入和 Enter。直接替换，避免空值事件触发 ERP 清空查询。
    input.click();
    input.focus();
    input.select();
    if (input.value !== id) document.execCommand('insertText', false, id);
    if (input.value !== id) return fail('未能填入当前订单号');
    for (const type of ['keydown', 'keypress', 'keyup']) {
      input.dispatchEvent(new KeyboardEvent(type, {
        key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true,
      }));
    }
    return { enterSent: true };
  }
  if (!targetReady || loading) {
    if (action === 'select' || action === 'confirm') return { waiting: true, detail: '当前订单列表仍在更新' };
    return fail('页面没有当前编号的唯一有效搜索结果');
  }
  if (tradeStatus === closedStatus) return fail('当前订单已交易关闭');

  if (action === 'confirm') {
    if (!dialogs.length) return { waiting: true, detail: '等待「选择异常」弹窗' };
    const scope = dialogs[0];
    const titles = all('.el-dialog__title', scope).map(label);
    if (dialogs.length !== 1 || titles.length !== 1 || titles[0] !== '选择异常') return fail('打开的弹窗不是「选择异常」');

    const checkedOptions = (selector, type) => all(selector, scope).filter(node =>
      [...node.querySelectorAll(`input[type="${type}"]`)].some(input => input.checked));
    const checkboxes = checkedOptions('label.el-checkbox', 'checkbox');
    const reasons = checkboxes.map(label).filter(value => value !== '自动记住上次勾选的异常');
    const modes = checkedOptions('label.el-radio', 'radio');
    const selectionScope = modes.find(node => label(node) === '处理列表页勾选的订单');
    const buttons = all('.el-dialog__footer button', scope).filter(node => label(node) === '确定' && enabled(node));
    if (reasons.length !== 1 || reasons[0] !== reason || buttons.length !== 1) {
      return { waiting: true, detail: `转异常弹窗尚未呈现唯一的「${reason}」（已勾选 ${reasons.length} 项，可用确定按钮 ${buttons.length} 个）` };
    }
    if (modes.length !== 2 || !modes.some(node => label(node) === '仅新增异常')) return fail('转异常弹窗未选择「仅新增异常」');
    if (!onlySelected || !selectionScope || label(selectionScope.parentElement) !== '处理列表页勾选的订单已勾选1条订单') {
      return fail('点确定前，ERP 未确认只处理列表页勾选的 1 条订单');
    }
    if (hasReason) return fail(`订单已显示「${reason}」，确认前停止`);
    buttons[0].click();
    return { submitted: true };
  }

  if (dialogs.length) return fail('订单页还有打开的弹窗');
  if (action === 'select') {
    if (onlySelected) return { selected: true };
    if (selectedRows.length || (selectedTotal !== null && selectedTotal !== 0) || !enabled(boxes[0])) {
      return fail('订单页有残留勾选，或当前订单不可勾选');
    }
    boxes[0].click();
    return { selected: true };
  }
  if (action === 'open') {
    if (!onlySelected || hasReason) return fail('打开「转异常」前，订单勾选或状态已变化');
    const selector = 'a[data-name="turn_exception"]';
    const buttons = all(selector).filter(node => label(node).includes('转异常') && enabled(node));
    if (buttons.length === 1) {
      buttons[0].click();
      return { opened: true };
    }
    if (buttons.length > 1) return fail('页面有多个可见的「转异常」入口');
    const menus = [...document.querySelectorAll(`${selector}.toolbar-sub_menu_item`)]
      .map(link => link.closest('.toolbar-list-item'))
      .filter(parent => parent && visible(parent))
      .flatMap(parent => all(':scope > .toolbar-menu_item', parent));
    if (menus.length !== 1) return fail('找不到「转异常」入口');
    const rect = menus[0].getBoundingClientRect();
    return { hover: { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 } };
  }
  return fail(`未知步骤 ${action}`);
}

async function runOrders(ids, { page, hover, report, isStopping }) {
  let completed = 0;
  let skipped = 0;
  let submitted = false;
  let step = '检查订单管理页';
  let orderId = ids[0];
  const checkStop = () => {
    if (isStopping()) throw new Error('收到停止指令');
  };
  const waitFor = async (probe, accept, timeout, finishPending = false) => {
    const end = Date.now() + timeout;
    let result;
    do {
      if (!finishPending) checkStop();
      result = await probe();
      if (accept(result)) return result;
      await sleep(200);
    } while (Date.now() < end);
    throw new Error(`等待超时（${JSON.stringify(result)}）`);
  };

  try {
    const initial = await page('status', orderId);
    const resumeDialog = initial.dialog && !initial.loading && initial.targetReady && initial.selected === 1 && initial.selectedTotal === 1;
    if (!initial.ready && !resumeDialog) throw new Error('请打开订单管理，保留组合搜索并关闭弹窗');
    for (const [index, id] of ids.entries()) {
      const position = `${index + 1}/${ids.length}`;
      orderId = id;
      submitted = false;
      checkStop();
      if (resumeDialog && id === ids[0]) {
        report(`${position} ${id} 从已打开的「选择异常」继续`);
      } else {
        step = '搜索';
        let found = id === ids[0] && initial.ready && initial.targetReady ? initial : null;
        if (!found) {
          report(`${position} ${id} 搜索`);
          const result = await page('search', id);
          if (!result.enterSent) throw new Error('订单搜索没有发出回车');
          // 同一订单行在加载和重绘之间可能短暂出现，等列表状态稳定后再勾选。
          let stableSince = 0;
          let lastState;
          found = await waitFor(() => page('status', id), state => {
            if (!state.targetReady || !state.ready) {
              stableSince = 0;
              return false;
            }
            const statusKey = `${state.tradeStatus}|${state.status}`;
            if (!stableSince || lastState !== statusKey) stableSince = Date.now();
            lastState = statusKey;
            return Date.now() - stableSince >= 400;
          }, 12000);
        }
        if (found.tradeStatus === CLOSED) {
          skipped++;
          report(`${position} ${id} 交易关闭，跳过`);
          continue;
        }
        if (found.hasReason) {
          completed++;
          report(`${position} ${id} 已含散单，已核对（${found.status}）`);
          continue;
        }

        step = '勾选订单';
        checkStop();
        await waitFor(() => page('select', id), state => state.selected, 3000);
        await waitFor(() => page('status', id), state =>
          state.ready && state.targetReady && state.selected === 1 && state.selectedTotal === 1, 2000);
        step = '打开转异常';
        checkStop();
        const opened = await page('open', id);
        if (opened.hover) {
          await hover(opened.hover);
          await waitFor(() => page('open', id), state => state.opened, 2000);
        }
      }

      step = '确定转异常';
      // 从发出确定指令到页面读回之间，不确定的结果必须停下来核对。
      await waitFor(async () => {
        submitted = true;
        try {
          const state = await page('confirm', id);
          submitted = state.submitted === true;
          return state;
        } catch (error) {
          if (error.beforeClick) submitted = false;
          throw error;
        }
      }, state => state.submitted, 5000);
      report(`${position} ${id} 已点击确定，等待读回`);

      step = '核验订单异常状态';
      const verified = await waitFor(() => page('status', id), state =>
        state.ready && state.targetReady && (state.hasReason || state.tradeStatus === CLOSED), 15000, true);
      submitted = false;
      if (verified.tradeStatus === CLOSED) {
        skipped++;
        report(`${position} ${id} 提交后复查显示交易关闭，跳过`);
        continue;
      }
      completed++;
      report(`${position} ${id} 已核验散单（${verified.status}）`);
    }
    report(`完成，共 ${ids.length} 条，已核验散单 ${completed} 条，交易关闭跳过 ${skipped} 条`);
  } catch (error) {
    const outcome = submitted ? '。本单确定动作可能已发出，请先在 ERP 核对本单' : '';
    throw new Error(`${orderId} ${step}时停止，已核验散单 ${completed} 条，交易关闭跳过 ${skipped} 条。${error.message}${outcome}`);
  }
}

async function main() {
  const { values } = parseArgs({ options: {
    file: { type: 'string' }, apply: { type: 'boolean' }, first: { type: 'boolean' }, 'from-row': { type: 'string' },
  } });
  const workbook = path.resolve(values.file ?? DEFAULT_WORKBOOK);
  const ids = readOrderIds(workbook);
  if (!values.apply) {
    console.log(`已读取 ${workbook}，共 ${ids.length} 条订单。加 --apply 执行，另加 --first 仅处理首单，或用 --from-row 指定续跑起点。`);
    return;
  }
  const start = Number(values['from-row'] ?? '1');
  if (!Number.isInteger(start) || start < 1 || start > ids.length || (values.first && start !== 1)) {
    throw new Error('续跑起点必须是清单里的订单序号，--first 仅用于首单');
  }
  const batch = values.first ? ids.slice(0, 1) : ids.slice(start - 1);
  if (!process.stdin.isTTY) throw new Error('请在终端中运行，以便人工确认');
  const terminal = createInterface({ input: process.stdin, output: process.stdout });
  let answer;
  try {
    answer = await terminal.question(`清单 ${workbook}，从第 ${start} 条起逐单处理 ${batch.length} 条，首单 ${batch[0]}。输入「散单」开始：`);
  } finally {
    terminal.close();
  }
  if (answer.trim() !== REASON) return;

  fs.mkdirSync(STATE_DIR, { recursive: true, mode: 0o700 });
  const lock = fs.openSync(LOCK, 'wx', 0o600);
  let stopping = false;
  const stop = () => { stopping = true; };
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
  const report = message => {
    console.log(message);
    fs.appendFileSync(LOG, `${new Date().toISOString()} ${message}\n`, { mode: 0o600 });
  };
  try {
    report(`清单 ${workbook}，从第 ${start} 条启动 ${batch.length} 条，首单 ${batch[0]}`);
    const targets = await cdp.getTargets();
    const tabs = targets.filter(target => {
      if (target.type !== 'page' || !URL.canParse(target.url)) return false;
      const url = new URL(target.url);
      return url.origin === ERP_ORIGIN && url.hash.split('?')[0] === ORDER_ROUTE;
    });
    if (tabs.length !== 1) throw new Error(`需要一个已打开的订单管理标签页，当前匹配 ${tabs.length} 个`);
    const tab = tabs[0].id;
    if (!stopping) await cdp.activateTarget(tab);
    await runOrders(batch, {
      page: async (action, id) => {
        const args = [action, id, ERP_ORIGIN, ORDER_ROUTE, REASON, CLOSED].map(value => JSON.stringify(value)).join(', ');
        const result = await cdp.eval(tab, `(${orderPage.toString()})(${args})`, 3000);
        if (!result) throw new Error('未能读取 ERP 页面');
        if (result.error) throw Object.assign(new Error(result.error), { beforeClick: true });
        return result;
      },
      hover: point => cdp.dispatchMouseEvent(tab, { type: 'mouseMoved', ...point }, 3000),
      report,
      isStopping: () => stopping,
    });
  } catch (error) {
    report(error.message);
    process.exitCode = 1;
  } finally {
    process.off('SIGINT', stop);
    process.off('SIGTERM', stop);
    fs.closeSync(lock);
    fs.unlinkSync(LOCK);
  }
}

if (require.main === module) {
  main().catch(error => {
    console.error(error.code === 'EEXIST' ? `已有运行锁 ${LOCK}，请先核对脚本是否仍在运行` : error.message);
    process.exitCode = 1;
  });
}

module.exports = { orderPage, runOrders };
