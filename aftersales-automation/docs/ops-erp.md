# ERP 操作与登录排查

> 适用场景：ERP 页面导航、登录恢复、订单物流弹窗和拒绝退款凭证上传。

## 1. ERP 页面导航（顶部固定标签法）

```javascript
// Step 0：前置检查，已在目标页则跳过
var targetHash = "#/tradeNew/manage/";  // 替换为目标页 hash
var currentRoute = window.location.hash.split('?', 1)[0];
if (currentRoute !== targetHash) {
  var li = Array.from(document.querySelectorAll("li.fix-tab"))
    .find(el => el.textContent.trim() === "订单管理");  // 替换为目标页名
  li.click();
  // 等 2 秒后验证 hash 的路由部分等于 targetHash；允许保留 ?from=trade&tid=... 等页面上下文参数
}
```

**四个常用页面**：
| 页面 | 标签文字 | hash | document.title |
|------|---------|------|----------------|
| 订单管理 | `订单管理` | `#/tradeNew/manage/` | `快麦ERP--订单管理` |
| 售后工单新版 | `售后工单新版` | `#/aftersale/sale_handle_next/` | `快麦ERP--售后处理` |
| 商品档案V2 | `商品档案V2` | `#/prod/parallel_next/` | `快麦ERP--商品档案V2` |
| 商品对应表 | `商品对应表` | `#/prod/prod_correspondence_next/` | `快麦ERP--商品对应表` |

> ⚠️ **禁止**：`/navigate` 直接跳转任何 ERP 功能页面（会被重定向到首页或登录页）

ERP 的 Hash 路由可能附带查询参数，例如从订单详情进入售后页后出现 `#/aftersale/sale_handle_next/?from=trade&tid=...`。导航校验只比较 `?` 之前的完整路由，参数不代表跳错页面；但不同路由和相似前缀仍必须拒绝。

## 2. ERP 登录状态检测与恢复

**检测方法**（`checkLogin()` 在 `lib/erp/navigate.js`）：

```javascript
// 任意一条为 true 则判定未登录
url.includes('login')
|| !title.includes('快麦ERP--')
|| !!document.querySelector('.inner-login-wrapper')  // session 超时弹窗
```

**恢复机制（`recoverLogin()` 在 `lib/erp/navigate.js`）**：

```
Phase 1: 凭据注入（injectCredentials，确定性）
  注入三字段：
    #login-company（公司名，用 id=login-company 定位）
    input[name="userName"]（账号）
    input[type="password"]（密码）
  注入方式：nativeInputValueSetter + dispatchEvent('input'/'change')
  凭据来源：优先 env vars（ERP_COMPANY/ERP_USERNAME/ERP_PASSWORD），
           无 env vars 时用硬编码 fallback（~/.claude/settings.json env 块配置可选）
  注入后读回验证（value.length > 0），失败则抛错

  ⚠️ Chrome 自动填充在 CDP headless 模式下完全不触发（2026-05-13 测试确认：reload 等 20s 三字段全空）
  ⚠️ cdp.clickAt(input) 会触发表单重置清除内容，登录页禁止点击任何输入框

Phase 2: 点登录按钮 → 等协议弹窗（.rc-kmui-com-dlg）→ 点同意（input.rc-btn-ok）
  checkLogin() 确认 loggedIn: true → 成功
  否则 → 抛出登录错误，由调用入口处理
```

**熔断器**（`data/erp-circuit-breaker.json`）：
- 经 `erpNav()` 调用时，连续 3 次认证失败（`classifyErpError()` 返回 true）→ `state: 'open'`
- 熔断冷却 15 分钟 → `state: 'half_open'` → 允许一次探测
- 熔断中任何 `erpNav()` 调用立即返回熔断错误，不重试

**检查入口**：
- 售后服务启动时校验 ERP 登录状态。实际操作遇到会话过期时，由操作入口调用 `checkLogin()` 和 `recoverLogin()`。
- 查定时扫描时，在 `server.log` 按操作 ID 核对入队、失败和 Mac 提醒发送结果。扫描前的 ERP 登录检查直接走 `forceReloadErpPage()`，健康文件可能保留上次启动或熔断的状态。

**异常提醒**：

- 启动时 ERP 校验失败、或连续三次认证失败开启熔断时，`alertErpDown()` 调用共享提醒入口；发送与失败处理见 [工作区提醒说明](../../docs/reminders.md)。
- 定时扫描在第一家店铺开始前因 ERP 登录失败中断时，每个受影响的轮次立即创建一条 Mac 提醒，沿用五分钟后的通知时间。提醒注明原定日期和时间、所有店铺均未扫描，以及需要手动登录快麦 ERP。能确认图形验证码可见时，提醒也会提示手动填写。队列日志记录该轮发送结果；手动扫描、用户停止及普通订单页故障不触发这条提醒。
- 完整密码登录页的 `[erp-login]` 日志记录填写凭据前和登录结果检查时图形验证码是否可见。判据为输入框和验证码图片同时可见。排查时对照这两条时间记录，不读取验证码内容、不为取证额外登录。
- 从异常恢复时只更新健康状态和日志，不另建恢复成功待办。
- 启动校验还依赖所需浏览器标签页；未取得鲸灵页面也会报告 `CDP target 未就绪`。先核对页面是否打开，不据此直接判定账号失效或重新登录。

**ERP 健康状态文件**（`data/erp-health.json`，读合并写，不会覆盖丢字段）：
```json
{
  "status": "up",
  "lastOkTime": "ISO",
  "lastFailTime": "ISO",
  "lastAlertTime": "ISO",
  "failReason": "...",
  "consecutiveAuthFail": 0
}
```

> 凭据来源优先级：env vars（`ERP_COMPANY`/`ERP_USERNAME`/`ERP_PASSWORD`）→ 硬编码 fallback（代码内已内置）。env vars 不配置也能正常工作，配置后可覆盖默认凭据。

## 3. ERP 订单详情弹窗（查物流）

```javascript
// ⚠️ 严禁点 a[data-name=logistics_info]——会开快递公司过滤面板，完全无用
// ✅ 正确：点 show_detail_dialog 打开订单详情弹窗
var row = rows[N];  // N = 目标行序号（0-based）

// 确认已展开（未展开则先点）
var isExpanded = !!row.querySelector(".module-trade-list-item-row2");
if (!isExpanded) {
  row.querySelector(".J_Trigger_Show_Orders").click();  // 等 2 秒
}

// 打开详情弹窗
var link = row.querySelector("a[data-name=show_detail_dialog][data-sid]");
link.click();  // 等 2 秒

// 验证弹窗已打开：等待 .el-dialog__wrapper.trade-detail-dialog 可见且含 h3.sub-title
// Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog'))
//   .filter(d => d.getBoundingClientRect().width > 0)[0].querySelector('h3.sub-title')

// 读运单号：找 .list-title 中文字为"运单号:"的元素，读其 nextElementSibling
// 读物流文本：找含 h3.sub-title 且 innerText 包含"物流信息"的 .box 容器
var dialog = Array.from(document.querySelectorAll('.el-dialog__wrapper.trade-detail-dialog'))
  .filter(function(d){ return d.getBoundingClientRect().width > 0; }).slice(-1)[0];
var trackingEl = Array.from(dialog.querySelectorAll('.list-title'))
  .find(function(el){ return el.innerText.trim() === '运单号:'; });
var tracking = trackingEl && trackingEl.nextElementSibling
  ? trackingEl.nextElementSibling.innerText.trim() : '';
var logBox = Array.from(dialog.querySelectorAll('.box'))
  .find(function(b){ var h3 = b.querySelector('h3.sub-title'); return h3 && h3.innerText.includes('物流信息'); });
var logisticsText = logBox ? logBox.innerText : '';

// 关闭弹窗：点 .el-dialog__closeBtn（每次关一层，循环直到全部消失）
// 验证：.el-dialog__wrapper.trade-detail-dialog 可见数量归零
```

**多包裹优化（同一次搜索处理所有行）：**
```
搜主子订单号 → 展开所有行 → 行1: show_detail_dialog → 读物流 → 关闭 → 行2: ... → 全部处理完
再搜赠品子订单号（如有）→ 同上
⚠️ 禁止搜一次只看一行就切出去再搜
```

工单采集中，订单列表存在明确标记的补发单时，只按已核实的原单系统单号读取详情。验单、物流归属和失败处置见[采集合约](collect-schema.md#erpsearches--gifterpsearches-字段erp-search-采集)。

## 4. 图片上传（拒绝退款凭证）

当前生产入口是 `lib/jl/reject.js` 的 `rejectTicket()`，统一通过 `lib/cdp.js` 直连 Chrome 9222，不再使用 3456 HTTP 代理。正常操作只调用：

```bash
node cli.js reject <工单号> <原因> "<详情文案>" [图片URL]
```

未传图片 URL 时，模块按固定顺序执行：打开鲸灵物流弹窗 → 截图并裁剪 → 确认弹窗关闭 → 上传至鲸灵 CDN → 把 URL 注入 `WorkOrderStateForm` → 提交拒绝。关闭物流弹窗失败时必须在打开拒绝表单前停止。

当前 `rejectTicket()` 只能截取鲸灵物流弹窗。若鲸灵没有物流、凭证必须来自 ERP，不得上传“暂无信息”截图，也不得复用当前执行入口；先按 `tasks/todo.md` 的独立分支保持不可执行。

> ⚠️ **禁止**：DataTransfer 设置 file input / 开本地 HTTP 服务器 / 设置 XHR/fetch 全局拦截器（会导致堆栈溢出）

---
