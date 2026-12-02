'use strict';

/**
 * 商品平台数据刷新唯一入口。
 * 首次 check 与独立 download-products 命令共用本模块；
 * 是否刷新由调用场景决定，不按时间缓存跳过用户明确要求的刷新。
 */
const cdp = require('../cdp');
const { sleep } = require('../wait');
const { navigateErp } = require('../navigate');

async function selectCorrespondenceShop(erpId, shopName) {
  if (typeof shopName !== 'string' || !shopName.trim()) {
    throw new Error('读取商品对应表必须指定店铺');
  }
  const selected = await cdp.eval(erpId, `(() => {
    const shopName = ${JSON.stringify(shopName)};
    const candidates = [...document.querySelectorAll('.el-tree-node span.el-tooltip')].filter(el => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && getComputedStyle(el).visibility !== 'hidden'
        && !el.closest('.el-dialog__wrapper') && el.innerText.trim().includes(shopName);
    });
    const exact = candidates.filter(el => el.innerText.trim() === shopName);
    const matches = exact.length > 0 ? exact : candidates;
    if (matches.length === 0 || (shopName && matches.length !== 1)) return null;
    const shop = matches[0];
    shop.click();
    return shop.innerText.trim();
  })()`);
  if (!selected) throw new Error(`商品对应表左侧未能唯一定位店铺「${shopName}」`);
  await sleep(1500);
  return selected;
}

/**
 * 触发 ERP「下载平台商品」：选左侧店铺 → 打开弹窗 → 全量下载 → 核验店铺后确认
 * 必须在 navigateErp('商品对应表') 之后调用
 * @param {string} erpId
 * @param {string} shopName
 */
async function downloadPlatformProducts(erpId, shopName) {
  if (!shopName?.trim()) throw new Error('下载平台商品必须指定店铺');
  console.error('[corr] 触发「下载平台商品」...');

  // 前置清理：关闭页面上可能残留的旧下载弹窗（避免干扰新对话框检测）。
  // 进度弹窗可能没有“取消”/headerbtn，需通过 Vue visible 状态关闭。
  await cdp.eval(erpId,
    '(function(){' +
    '  var ds=document.querySelectorAll(".el-dialog__wrapper");' +
    '  for(var i=0;i<ds.length;i++){' +
    '    var el=ds[i];' +
    '    if(el.getBoundingClientRect().height<=0) continue;' +
    '    var btns=Array.from(el.querySelectorAll("button"));' +
    '    var cancel=btns.find(function(b){return b.innerText.trim()==="取消";});' +
    '    if(cancel){cancel.click();continue;}' +
    '    var closeBtn=el.querySelector(".el-dialog__headerbtn");' +
    '    if(!closeBtn){' +
    '      var closeBtns=Array.from(el.querySelectorAll("button.el-dialog__closeBtn"));' +
    '      closeBtn=closeBtns.find(function(b){return b.getBoundingClientRect().width>0;});' +
    '    }' +
    '    if(closeBtn){closeBtn.click();continue;}' +
    '    var vm=el.__vue__;' +
    '    if(vm){' +
    '      vm.$emit("update:visible",false);' +
    '      vm.$emit("close");' +
    '      var p=vm.$parent;' +
    '      for(var j=0;j<10&&p;j++){' +
    '        if(typeof p.dialogVisible!=="undefined"){p.dialogVisible=false;break;}' +
    '        if(typeof p.visible==="boolean"){p.visible=false;break;}' +
    '        p=p.$parent;' +
    '      }' +
    '    }' +
    '  }' +
    '})()'
  );
  await sleep(1500);

  const selectedShop = await selectCorrespondenceShop(erpId, shopName);
  console.error(`[corr] 左侧店铺: ${selectedShop}`);

  // 按优先级尝试多种按钮文字
  const clicked = await cdp.eval(erpId,
    '(function(){' +
    // 只在 button 里找，避免误点同名 <div>（如 .download-commodity）
    '  var candidates=["下载平台商品","下载商品","同步平台商品","同步商品"];' +
    '  var all=Array.from(document.querySelectorAll("button"));' +
    '  for(var ci=0;ci<candidates.length;ci++){' +
    '    var t=all.find(function(el){' +
    '      return el.innerText&&el.innerText.trim()===candidates[ci]&&el.getBoundingClientRect().width>0;' +
    '    });' +
    '    if(t){t.click();return "clicked:"+candidates[ci];}' +
    '  }' +
    '  var texts=all.filter(function(el){' +
    '    return el.getBoundingClientRect().width>0&&el.innerText&&el.innerText.trim().length>0&&el.innerText.trim().length<20;' +
    '  }).map(function(el){return el.innerText.trim();}).filter(function(v,i,a){return a.indexOf(v)===i;}).slice(0,40);' +
    '  return "NOT_FOUND:"+texts.join("|");' +
    '})()'
  );

  if (typeof clicked === 'string' && clicked.startsWith('NOT_FOUND:')) {
    throw new Error(`未找到「下载平台商品」按钮。页面可见元素: ${clicked.replace('NOT_FOUND:', '')}`);
  }
  console.error(`[corr] ${clicked}`);
  await sleep(3000);

  // 选择「全量下载」—— 实际是 el-radio（不是 el-checkbox，改用 el-radio 选择器）
  await cdp.eval(erpId,
    '(function(){' +
    '  var ds=document.querySelectorAll(".el-dialog__wrapper");' +
    '  var d=null;for(var i=0;i<ds.length;i++){if(ds[i].getBoundingClientRect().height>0&&ds[i].querySelector(".el-select")){d=ds[i];break;}}' +
    '  if(!d)return;' +
    '  var radios=Array.from(d.querySelectorAll(".el-radio"));' +
    '  var target=radios.find(function(el){return el.innerText&&el.innerText.includes("全量");});' +
    '  if(!target)return;' +
    '  var rb=target.querySelector("input[type=radio]");' +
    '  if(rb&&!rb.checked){rb.click();return;}' +
    '  if(target.__vue__&&!target.__vue__.isChecked){target.click();}' +
    '})()'
  );
  await sleep(300);

  // 下载方式切换后，在点确认的同一次 DOM 操作中核验弹窗只选中目标店铺。
  const confirmResult = await cdp.eval(erpId, `(() => {
    const visible = el => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && getComputedStyle(el).visibility !== 'hidden';
    };
    const dialog = [...document.querySelectorAll('.el-dialog__wrapper')].find(el =>
      visible(el) && [...el.querySelectorAll('.el-select')].some(visible)
    );
    if (!dialog) return '未找到下载配置弹窗';
    const select = [...dialog.querySelectorAll('.el-select')].find(visible)?.__vue__;
    if (!select || !Array.isArray(select.options)) return '无法读取弹窗店铺选项';
    const label = ${JSON.stringify(selectedShop)};
    const target = select.options.filter(option => option.label?.trim() === label);
    const values = Array.isArray(select.value) ? select.value : [select.value];
    if (target.length !== 1 || values.length !== 1 || values[0] !== target[0].value) {
      const shops = values.map(value => select.options.find(option => option.value === value)?.label || value);
      return '弹窗须仅选中「' + label + '」，当前选择：' + (shops.filter(Boolean).join('、') || '无');
    }
    const fullDownload = [...dialog.querySelectorAll('.el-radio')].find(el =>
      visible(el) && el.innerText.trim() === '全量下载'
    );
    if (!fullDownload?.classList.contains('is-checked')) return '弹窗未选中全量下载';
    const button = [...dialog.querySelectorAll('.el-button--primary')].find(visible);
    if (!button || button.disabled) return '未找到可用的下载确认按钮';
    button.click();
    return 'clicked:' + button.innerText.trim();
  })()`);
  console.error(`[corr] 确认按钮: ${confirmResult}`);
  if (typeof confirmResult !== 'string' || !confirmResult.startsWith('clicked:')) {
    throw new Error(`下载确认按钮操作失败: ${confirmResult}`);
  }
  console.error('[corr] 已确认，等待下载完成...');

  // 店铺选择弹窗可能保持打开；只以独立进度弹窗消失作为下载完成。
  for (let i = 0; i < 120; i++) {
    await sleep(1000);
    const done = await cdp.eval(erpId,
      '(function(){var ds=document.querySelectorAll(".el-dialog__wrapper");for(var i=0;i<ds.length;i++){if(ds[i].getBoundingClientRect().height>0&&ds[i].querySelector(".el-progress"))return false;}return true;})()'
    );
    if (done) {
      console.error(`[corr] 下载完成（${i + 1}s）`);
      await cdp.eval(erpId,
        '(function(){' +
        '  var ds=document.querySelectorAll(".el-dialog__wrapper");' +
        '  for(var i=0;i<ds.length;i++){' +
        '    var el=ds[i];if(el.getBoundingClientRect().height<=0)continue;' +
        '    var btns=Array.from(el.querySelectorAll("button"));' +
        '    var cancel=btns.find(function(b){var r=b.getBoundingClientRect();return r.width>0&&b.innerText.trim()==="取消";});' +
        '    if(cancel){cancel.click();continue;}' +
        '    var title=el.querySelector(".el-dialog__title");' +
        '    if(title&&title.innerText.includes("校验结果")){' +
        '      var ok=btns.find(function(b){return b.getBoundingClientRect().width>0;});if(ok)ok.click();' +
        '    }' +
        '  }' +
        '})()'
      );
      await sleep(500);
      return;
    }
    await cdp.eval(erpId,
      '(function(){' +
      '  var ds=document.querySelectorAll(".el-dialog__wrapper");' +
      '  for(var i=0;i<ds.length;i++){' +
      '    var el=ds[i];if(el.getBoundingClientRect().height<=0)continue;' +
      '    var title=el.querySelector(".el-dialog__title");' +
      '    if(title&&title.innerText.includes("校验结果")){' +
      '      var btns=Array.from(el.querySelectorAll("button"));' +
      '      var ok=btns.find(function(b){return b.getBoundingClientRect().width>0;});if(ok)ok.click();' +
      '    }' +
      '  }' +
      '})()'
    );
    if ((i + 1) % 10 === 0) console.error(`[corr] 下载中...（${i + 1}s）`);
  }
  throw new Error('下载平台商品超时（120s），请检查 ERP 网络');
}

async function downloadProducts(erpId, shopName) {
  if (typeof shopName !== 'string' || !shopName.trim()) {
    throw new Error('下载平台商品必须指定店铺');
  }
  await navigateErp(erpId, '商品对应表');
  await downloadPlatformProducts(erpId, shopName);
  return { ok: true };
}

module.exports = { downloadProducts, selectCorrespondenceShop };
