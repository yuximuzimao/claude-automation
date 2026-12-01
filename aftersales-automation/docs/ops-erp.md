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

使用 `node cli.js erp-logistics <行号>` 检查当前可见订单行，或用 `node cli.js erp-logistics-all` 检查全部行。工单采集直接传入当次 ERP 搜索得到的行，以系统单号定位并复核平台交易号、订单状态和运单。

1. 在目标行内找可见的 `a[data-name=show_detail_dialog]`。优先点击文字等于系统单号的链接，链接带有系统单号属性时核对其归属。行未展开且缺少可见入口时，点一次展开并等待对应链接出现。对于需要读取单运单包裹明细的主品原单，目标行未展开时也先展开一次。列表中的「物流」打开的是快递公司筛选。
2. 在本次打开的订单详情中读取「物流信息」。有轨迹节点或明确显示「暂无物流信息」时，再核对弹窗内运单号与原单是否一致。入口缺失、物流未加载或单号不符分别报告读取错误。
3. 用可见的关闭按钮关闭详情，确认弹窗消失后再读下一行。后台标签的关闭动画停滞时激活该标签并复核。出现多个可见详情、无法确定归属时保留现场并报告错误。普通订单逐行返回结果，排除补发单时所有原单行都须通过核验，见[ERP 采集合约](collect-schema.md#erpsearches--gifterpsearches-字段erp-search-采集)。

发货包裹的商品明细来自同一个 ERP 订单展开行。采集器核对详情运单后、关闭弹窗前，按系统单号回读规格编码与数量。采集条件与输出见[ERP 发货物流字段](collect-schema.md#erplogistics-字段erp-发货物流文本)。

## 4. 图片上传（拒绝退款凭证）

当前生产入口是 `lib/jl/reject.js` 的 `rejectTicket()`，统一通过 `lib/cdp.js` 直连 Chrome 9222，不再使用 3456 HTTP 代理。正常操作只调用：

```bash
node cli.js reject <工单号> <原因> "<详情文案>" [图片URL]
```

未传图片 URL 时，模块按固定顺序执行：打开鲸灵物流弹窗 → 截图并裁剪 → 确认弹窗关闭 → 上传至鲸灵 CDN → 把 URL 注入 `WorkOrderStateForm` → 提交拒绝。关闭物流弹窗失败时必须在打开拒绝表单前停止。

当前 `rejectTicket()` 只能截取鲸灵物流弹窗。若鲸灵没有物流、凭证必须来自 ERP，不得上传“暂无信息”截图，也不得复用当前执行入口；先按 `tasks/todo.md` 的独立分支保持不可执行。

> ⚠️ **禁止**：DataTransfer 设置 file input / 开本地 HTTP 服务器 / 设置 XHR/fetch 全局拦截器（会导致堆栈溢出）

---
