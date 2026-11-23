# 鲸灵与 CDP 操作指南

> 适用场景：鲸灵页面异常、CDP 调用、工单详情读取、内部备注、账号 Session 与重新登录。

## 1. CDP 直连能力速查

当前代码通过 `lib/cdp.js` 直接连接自动化 Chrome 的 9222 端口，不经过 HTTP 代理；3456 已由 web-access 使用。业务代码调用模块方法，不拼接 `/eval`、`/screenshot` 等旧代理 URL。

| 方法 | 用途 | 注意 |
|------|------|------|
| `cdp.getTargets()` | 列出标签页并获取 `targetId` | 返回 Chrome `/json` 原始列表 |
| `cdp.eval(targetId, js)` | 在页面执行 JS 并返回值 | JS 字符串直接作为第二参数；默认最长约 125 秒 |
| `cdp.clickAt(targetId, selector)` | 按可见元素坐标发送真实鼠标事件 | 内部先激活目标标签页 |
| `cdp.screenshot(targetId, filePath)` | 截图到本地文件 | 仅用于凭证或陌生布局 |
| `cdp.navigate(targetId, url)` | 导航并等待页面加载 | 鲸灵详情仍须走业务路由规则 |
| `cdp.scroll(targetId, direction)` | 页面滚动 | `direction` 为 `up` / `down` |

### 浏览器异常取证

按工单号在 `server.log` 找 `[browser-diagnostic]` 的 `jl_fixed_batch_work_order_failed` 或 `jl_work_order_open_failed`，再用 `cdpDiagnosticId` 找同一条指令的 `cdp_transport`。固定批次在逐单流程捕获连接异常后另记 `cdp_target_snapshot`。这是一次最多 1 秒的本机 9222 只读取样，随停止信号取消，不访问平台、不等待取样结果才抛错、不重发指令。它只代表取样时的状态，可能已晚于原故障。

| 可能原因 | 从哪些记录判断 |
|---|---|
| Chrome 调试端口不可达、拒绝连接或响应异常 | `target_list_unavailable`，查看本机错误码或调试 HTTP 状态。 |
| 单个标签已关闭、被替换或暂时不可见 | 调试端口可读但 `target_absent`。核对目标 ID 是主列表、当前详情、ERP，还是已关闭的上一张详情。 |
| 目标仍在但握手拒绝，或指令发出后断开、超时或被 Chrome 拒绝 | `target_present`，再看 `opened`、`commandSent`、`kind`、调用位置、关闭码及协议错误码。Chrome 客户端有暴露握手 HTTP 状态时才记录。发出指令不能证明页面或平台已执行。激活标签时如果 Chrome 返回 HTTP 错误，另按目标 ID 和时间查 `cdp_activate_http_error`。 |
| 点击后未观察到详情页、候选页闪退、跳登录、加载未完成或工单号不符 | `identify_new_tab` 记录轮询次数、观察到的候选 ID、首末页面类型、是否在最后一次轮询中存在、DOM 就绪与工单号匹配情况，以及候选读取失败关联的诊断编号。两次轮询之间一闪即逝的标签仍可能漏观测。 |
| 按钮没定位到、滚动容器没移动或到边、按钮位置越界或被遮挡 | 看 `position_button` 的匹配数量、起止按钮坐标、视口、滚动容器偏移和滚轮方向。定位成功后点击或识别新标签失败时，还能看点击前按钮中心是否命中按钮。 |

固定批次对单工单浏览器异常的跳过条件和观测口径见 [队列操作指南](ops-queue.md#81-单工单浏览器异常)。

---

## 2. 鲸灵平台操作技术细节

### 2.1 Vue2 导航（先验证，不在目标页才导航）

```javascript
// 验证是否已在列表页
var isOnList = window.location.href.includes("after-sale-list");
if (!isOnList) {
  var vue = document.querySelector("#app").__vue__;
  vue.$router.push("/business/after-sale-list");
  // 等 2 秒后验证 href.includes("after-sale-list")
}

// 已在列表页后，push 到详情页
vue.$router.push({
  path: "/business/after-sale-detail",
  query: { workOrderNum: "100001774760923825229" }
  // ⚠️ 必须用 workOrderNum，不是 afterSaleId
});
// 等 3 秒后验证
```

#### 售后列表就绪与慢加载判断

- URL 已是 `after-sale-list`、页面标题正常，只能证明路由完成，不能证明微应用列表已经挂载。`Page.navigate` 返回或超时也不等于业务 DOM 就绪。
- A1 Step 11 必须在同一个 `targetId` 上有界轮询，直到同时读到「售后工单」和「待商家处理」再进入排序与清单读取；禁止退回固定等待几秒后立即判错。
- 排序下拉值正确但工单时效顺序不升序时，说明平台当次渲染状态不一致。排序校验必须和清单读取一样从卡片 `.el-timer` 读取倒计时，不能只识别「后自动」文案。Step 11 只允许等待 2 秒后刷新当前已确认的售后列表页一次，等待业务 DOM 重新就绪后复核；不重复点击排序、不重跑账号切换、不重试任何写操作。刷新后排序值丢失或列表仍乱序时继续 fail-closed，也不把它当作 Session 失效。
- 页面加载明显变慢时，先检查整机 CPU、残留测试/CLI 进程和浏览器 target 响应。只有证据指向浏览器存储损坏时才清缓存；不要把清缓存或重新登录当作通用修复。

### 2.2 读取工单详情数据（Vue 组件 orderInfo）

```javascript
(function() {
  function findDeep(vm, depth) {
    if (depth > 10 || !vm) return null;
    if (vm.$data && vm.$data.orderInfo) return vm.$data.orderInfo;
    for (var i = 0; i < (vm.$children || []).length; i++) {
      var r = findDeep(vm.$children[i], depth + 1);
      if (r) return r;
    }
    return null;
  }
  var info = findDeep(document.querySelector("#app").__vue__, 0);
  return JSON.stringify({
    subOrders: (info.subBizOrderDetailDTO || []).map(function(s) {
      return {
        id: s.subBizOrderId,
        sku: s.spuBarcode,
        attr1: s.attribute1,
        afterSaleNum: s.afterSaleNum,
        logistics: s.logisticsStatusDesc
      };
    }),
    gifts: (info.giftSubBizOrderDetailDTO || []).map(function(g) {
      return { id: g.subBizOrderId, sku: g.spuBarcode, attr1: g.attribute1 };
    }),
    mainOrderId: info.bizOrderId
  });
})()
```

### 2.3 鲸灵物流弹窗（多包裹）

```javascript
// 点"查看物流"后等 2 秒
// ⚠️ 弹窗有多个 tab（包裹1、包裹2...），每个 tab 是不同快递单号
var btns = Array.from(document.querySelectorAll("button.el-button--text.el-button--mini"));
btns.find(b => b.textContent.trim() === "查看物流")?.click();

// 读当前 tab
var dialogs = Array.from(document.querySelectorAll(".el-dialog__wrapper"))
  .filter(d => window.getComputedStyle(d).display !== "none");
var dialog = dialogs[dialogs.length - 1];  // 当前实现取最新打开的可见物流弹窗
dialog.innerText  // 包含物流单号和物流节点

// 切换到包裹2
var tab2 = Array.from(dialog.querySelectorAll(".el-tabs__item"))
  .find(t => t.textContent.includes("包裹2"));
tab2?.click();
// 等 1 秒后再读 dialog.innerText
```

**拒绝取证后的关闭边界**：

- `reject.js` 复用 `logistics.js` 的 `closeLogisticsDialog()`，不维护第二套关闭逻辑。
- 主关闭按钮只点击一次；随后每 300ms 只读检查可见弹窗数量，最多等待 5 秒。
- 主关闭超时后才允许使用已配置的固定坐标后备一次，再次只读验证。
- 两种方式都失败时，拒绝流程必须停在打开拒绝表单之前；禁止重试整个拒绝操作。

### 2.4 内部备注操作（三次 eval）

> ⚠️ 严禁点「+新增备注」按钮——会进入「订单备注（供应商）」区域，买家可见

```javascript
// eval 1：点击工单行的「致内部」按钮（用工单号精确定位）
var ticketNum = '100001774954951289846';
var spans = Array.from(document.querySelectorAll('span'));
var ticket = spans.filter(el => el.innerText && el.innerText.trim() === ticketNum)[0];
var ticketY = ticket.getBoundingClientRect().top;
var btns = Array.from(document.querySelectorAll('button'))
  .filter(b => b.innerText.trim() === '致内部' && b.getBoundingClientRect().width > 0);
var btn = btns.reduce((a, b) =>
  Math.abs(b.getBoundingClientRect().top - ticketY) <
  Math.abs(a.getBoundingClientRect().top - ticketY) ? b : a
);
['mousedown','mouseup','click'].forEach(t =>
  btn.dispatchEvent(new MouseEvent(t, {bubbles:true, cancelable:true}))
);

// eval 2（sleep 1s 后）：填写内容
var ta = document.querySelector('textarea[placeholder="添加内部备注"]');
ta.focus();
document.execCommand('selectAll');
document.execCommand('insertText', false, '备注内容');

// eval 3：提交（必须 MouseEvent dispatch，不能用 clickAt + button 选择器）
var addBtn = Array.from(document.querySelectorAll('button'))
  .filter(b => b.innerText.trim() === '添加' && b.getBoundingClientRect().width > 0)[0];
['mousedown','mouseup','click'].forEach(t =>
  addBtn.dispatchEvent(new MouseEvent(t, {bubbles:true, cancelable:true}))
);
```

### 2.5 鲸灵账号 Session、新增与重新登录

**多账号切换缓存**：
- `data/current-session.json` 只记录“最近一次已由真实页面确认成功的账号”，是辅助缓存，不是真实登录态来源。
- 现役 A1 的打开店铺、扫描、重新采集、执行、查看工单都必须通过 `openAccountFlow/readShopName` 读取真实页面确认店铺；禁止因为 `current-session.json` 命中就跳过页面身份校验。旧 `collect.js / pipeline.js / scan-all.js` 不属于现役 A1 入口，不得把它们的缓存跳过模式重新接回正式链路。
- 任一路径确认真实页面已经是目标店铺后，都应同步写入该文件；A1 固定批次在 `openAccountFlow` 成功后、开始读取工单前立即同步。缓存缺失或陈旧可以导致额外页面核验，但绝不能反过来授权平台操作。

**店铺管理状态显示**：
- `hasFile=false`：没有保存 session，显示「添加登录」。
- `hasFile=true + status=unknown`：已有 session 文件但未单账号验证，显示「未扫描」，不显示「重新登录」。
- `status=expired/error`：登录失效或扫描异常，显示「重新登录」。
- 新增或重新登录确认保存成功后写 `ok`。历史或其他流程写入的 `unknown` 只能通过店铺管理“打开后台”的安全编排或 A1 单账号流程验证；批量刷新状态功能已删除，禁止恢复。

**安全切换门禁（2026-06-19）**：
1. `openAccountFlow` 先确定唯一鲸灵 `targetId` 并读取实时店铺名；目标账号已登录时直接复用。
2. 未登录或错号时，只清 jlsupp 子域 Cookie/storage；删除后再次读取，`JSESSIONID/_us` 任一残留都返回失败。
3. 只有 `success === true && verified === true` 才调用 04 注入，并把同一个 `targetId` 传入；禁止重新选择“第一个鲸灵 tab”。
4. 注入后固定导航 `https://scrm.jlsupp.com/micro-customer/business/after-sale-list`，再校验店铺名；禁止 `Page.reload` 继承旧工单详情 URL。
5. 切号/微应用重挂载过程中可能短暂显示「新用户」，或出现“已在鲸灵域但店铺名与登录标志均尚未形成”的空白态。两者都属于瞬时状态，不得视为真实店铺名、错号或未登录。统一由 Step 02 的稳定读取层每 1 秒只读复核、最多额外 8 秒，业务编排只接收可信终态；Step 04 注入后复用同一稳定读取。持续不稳定则明确报错并停止，不清 Cookie、不注入、不靠无限延长固定 sleep 掩盖异常。Step 01 新建登录页同样必须等 URL 真正进入鲸灵域且页面完成加载，不能因为初始 `about:blank` 自身是 `readyState=complete` 就提前判失败。
6. A1 多账号固定批次把账号边界作为安全门：账号工单处理、详情 tab 收尾和首页提醒读取完成后，再只读确认主页面仍是当前店铺。明确掉登录只作废 `current-session.json` 并沿用原 expired 流程；工单未找到、详情 tab 未找到/关闭失败等普通业务或详情错误不触发账号隔离。只有主 tab 缺失、离开可信鲸灵页面、店铺态长期未知或店铺名不匹配等“当前账号身份不可信”情况，才作废 current-session，关闭该次已知异常 target；关闭后先等待 300ms，并同时确认该具体 `targetId` 已消失、没有其他鲸灵 tab，再要求连续 5 秒无任何鲸灵 tab 或原 target 重新出现。无论隔离成功与否都停止整轮扫描，不自动进入下一账号。该 5 秒静默只证明浏览器侧现场已隔离，不视为服务端请求已完成的证明。
7. 紧急停止优先于读取、等待、导航、翻页、关闭 tab 和账号异常隔离：收到停止后不再发起新的浏览器动作，也不为了“收尾整洁”关闭详情页或主 tab，当前现场允许原样保留。鼠标 `mousePressed` 已发出时只补配对的 `mouseReleased`；注入前的本地 Cookie/storage 清理一旦开始则完成本次清理与验证后停止，禁止清到一半留下不确定认证态；单次账号注入子进程已经启动时同样不强杀到半途，返回后立即停止后续动作。唯一例外是退款同意/拒绝等不可逆平台写操作已经实际发出：必须完成该次结果确认和本地执行账本记录，随后立即停止，禁止进入下一业务动作。

注入后登录态超时在扫描中的处理见[队列操作指南](ops-queue.md#72-注入后登录态超时)。

**新增与重新登录的待确认生命周期**：
1. 新增店铺调用 `POST /api/accounts/add` 创建账号并返回账号编号；重新登录调用 `POST /api/accounts/:num/relogin`。后端统一启动 `../sessions/jl.js --auto-save`，等待写入 `../sessions/.relogin-port-<num>`，前端随后显示同一组「确认保存/取消」按钮。
2. 用户登录完成后点「确认保存」：前端调用 `POST /api/accounts/:num/relogin-confirm`，后端请求临时登录进程 `/confirm`，保存 session。
3. 用户点「取消」：前端先进入 `reloginCancelling`，立即把确认/取消按钮禁用并显示「取消中...」，再等待 `POST /api/accounts/:num/relogin-cancel` 返回。只有成功后才能清理 `reloginConfirm` 并恢复「重新登录」；失败时保留确认态，允许再次取消或确认。
4. 用户关闭登录页：`jl.js` 检测浏览器断开，清理 port 文件，不保存 session。若此后确认保存返回「没有待确认的登录会话」，前端退出确认态并恢复「重新登录」，不能永久卡在「确认保存」。
5. 正常操作不需要估算等待秒数：以页面从「取消中...」变回「重新登录」为完成信号；按钮恢复前不要重复点击登录。

**账号配置保存**：
- 保存 session 时必须用 `lib/jl-account-config.js` 合并旧账号配置，保留 `phone/name/note/file` 等字段。
- 仅在首次新增且账号 Session 文件尚不存在时传 `--initialize-phone`；确认保存后从 `accountN.json` 的 storageState 中读取 `https://scrm.jlsupp.com` localStorage 里的 `supplierInfo.supplierMobileList[0]`，仅将有效 11 位值初始化到缺失的 `accounts.json.phone`，供下次重新登录自动填写。认证数据没有可用手机号时不阻断 Session 保存。
- 已有 Session 的普通重新登录不提取、不覆盖手机号。禁止只写登录过程返回的 session 字段；否则会丢 `phone`，下次打开登录页无法自动填入账号。
- 直接维护重新登录自动填写手机号时，只修改 `../sessions/accounts.json` 对应账号的 `phone` 并读回验证；这不是网页操作，不启动 CDP、不运行 `jl add`、不触发登录，也不修改 `accountN.json`。只有用户明确要求立即重新登录或在平台实际修改手机号时，才进入重新登录流程。

### 2.6 首页平台提醒缓存

- 首页提醒由 Step14 在单账号工单处理收尾后调用 `dependencies.fetchAndCacheAlerts` 读取，缓存到 `data/jl-alerts-cache.json`。业务流程禁止在函数尾部临时 `require()` 真实实现，否则单元测试无法替换浏览器和缓存副作用。
- 缓存展示前按 `../sessions/accounts.json` 校验账号是否存在、`note` 是否与当前店铺显示名一致；不存在或名称不匹配的条目直接失效，不能改名后继续沿用，因为提醒内容可能来自另一个真实账号。
- 单元测试 fixture 必须提供 `fetchAndCacheAlerts` 替身。回归时比较缓存文件测试前后的校验值，具体命令见 `docs/ops-testing.md §5`。

---
