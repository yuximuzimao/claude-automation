# 技术排查入口

> 日常处理工单无需通读。先按问题类型打开对应文档；仍无法定位时再看本页速查。

## 1. 按问题查文档

| 遇到的问题 | 打开文档 |
|---|---|
| 鲸灵页面、CDP、工单详情、备注、账号切换 | [ops-jingling.md](ops-jingling.md) |
| 浏览器连接、按钮越界或详情页识别失败，需查某张工单的日志 | [浏览器异常取证](ops-jingling.md#浏览器异常取证) |
| ERP 导航、登录恢复、物流弹窗、图片上传 | [ops-erp.md](ops-erp.md) |
| 修改代码后的分步测试与验收 | [ops-testing.md](ops-testing.md) |
| 新增提醒、提醒没收到或提醒发送失败 | [工作区提醒说明](../../docs/reminders.md) |
| 队列卡住、紧急停止、停止后恢复 | [ops-queue.md](ops-queue.md) |

## 2. 常见问题速查

| 现象 | 原因 | 解决 |
|------|------|------|
| eval 入参格式错误或返回空 | 把旧 HTTP 代理请求体当作页面脚本，或脚本未返回结果 | 使用 `cdp.eval(targetId, jsCode)`，核对目标 tab 和脚本返回值；直连调用不使用 HTTP `Content-Type` |
| ERP 导航后仍在原页面 | 登录已掉线 | 先执行登录检测，已掉线走 [ERP 登录恢复](ops-erp.md#2-erp-登录状态检测与恢复) |
| 商品对应表搜索结果为空 | 店铺过滤器未切换 | 确认 getErpShop() 返回值正确，重新执行 product-match |
| 商品档案V2 DOM 行数不完整或旧 `dataList` 为空 | 新版使用可见表格的 Vue store，不再提供旧 `sv.dataList` | 按 [ERP 查询指南](erp-query.md#已知坑位商品查询) 从 `.el-table.__vue__.store.states.data` 读取完整当前页数据 |
| 特殊悦希商品后再查普通商品时档案V2 `dataList 为空` | 上一轮「规格商家编码」残留，与本轮「主商家编码」叠加 | 查询前清空另一字段；固定例外和编码口径见 [erp-query.md](erp-query.md#查询字段选择与清场2026-09-10) |
| 鲸灵备注弹窗关闭了但未保存 | 用了错误的按钮点击方式 | 必须用 MouseEvent dispatch（mousedown+mouseup+click），不能用 clickAt+button |
| ERP 搜索后无结果 | 用了主订单号而非子订单号 | 永远用子订单号（纯数字） |
| ERP 搜索返回其他订单 | 搜索结果尚未替换旧列表，或查询链路仍在显示默认订单 | 按 [ERP 订单采集合约](collect-schema.md#erpsearches--gifterpsearches-字段erp-search-采集) 等待、逐行验单和恢复页面 |
| 套件辨识错误 | 靠商品名猜套件 | 必须查档案V2 subItemNum 字段 |
| 新增店铺登录后没有「确认保存」 | 新增入口没有进入统一登录确认态，或未返回新账号编号 | 检查 `/accounts/add` 是否返回 `num`，以及前端是否把该账号写入 `reloginConfirm` |
| 店铺管理一直显示「确认保存」 | 一次性登录窗口已关闭或无待确认 port 文件 | 点「取消」并等「取消中...」结束；仍不恢复时再检查 `/relogin-cancel` 响应和 `.relogin-port-<num>` |
| 旧版扫描后工单消失 | legacy `scan-all.js` 曾依赖 `data/current-session.json` 判断是否跳过注入 | 历史问题仅供追溯；现役 A1 必须读取真实页面确认店铺，缓存只在确认成功后同步 |
| 鲸灵 URL 正确但提示不是售后列表，或加载异常缓慢 | 路由已完成，但微应用列表 DOM 尚未挂载；也可能是本机 CPU 被残留进程占满 | Step 11 等待业务 DOM 就绪；先按 [售后列表就绪与慢加载判断](ops-jingling.md#售后列表就绪与慢加载判断) 排查，不先清缓存或重新登录 |
| 排序下拉正确但工单时效顺序错误 | 平台当次列表渲染状态不一致 | Step 11 等 2 秒后只刷新当前列表页一次并复核，不重复点排序；仍错误则安全停止，不按 Session 失效处理 |
| 提醒“倒计时解析失败，停止冻结48小时清单” | 旧代码按“后自动…”等文案白名单找倒计时，平台新增 `后供应商处理超时`、`后流转至客服` 就会漏读 | Step 10 必须从卡片 `.el-timer` 组件读取倒计时，不按后缀文案筛选；数字主体仍须严格解析，失败继续触发安全门禁 |
| `waitFor 超时: 等待售后列表第2页刷新` | 固定清单处理期间，自动处理或客户取消使待处理列表缩页；平台底部总数还可能保持旧值，导致脚本等待已经不存在的第2页 | Step 14 只刷新当前售后列表一次，重新确认页面就绪、排序和稳定分页后从第1页定位当前工单；固定批次清单不重算。刷新后仍异常则停止，不循环刷新 |
| 已处理的反馈仍显示在“待洞察” | 手动修复规则后没有给 feedback 写入 `insightedAt` | 按下节精确归档对应反馈 ID，并读回验证可见待洞察数量 |
| 平台提醒出现“测试店铺” | 单元测试漏注入 `fetchAndCacheAlerts`，读取真实鲸灵页并污染生产缓存 | Step14 只调用注入依赖；缓存按 `accounts.json` 校验账号和店铺名，不匹配项自动失效；测试隔离见 [ops-testing.md](ops-testing.md#5-单元测试隔离) |

---

## 3. 反馈洞察归档

统计页只把“有具体说明且没有 `insightedAt`”的反馈显示为待洞察。Claude Code / Codex 完成分析并落实规则或代码后，要显式关闭这条反馈状态；归档只增加时间标记，不删除 `data/feedback.jsonl` 中的原文。

先只读列出页面可见的待洞察反馈：

```bash
node -e "const db=require('./lib/server/data'); console.log(db.readFeedback({uninsighted:true}).filter(f=>String(f.reason||'').trim()).map(f=>({id:f.id,workOrderNum:f.workOrderNum,reason:f.reason})))"
```

核对问题确实已经处理后，用明确 ID 归档并读回验证：

```bash
node -e "const db=require('./lib/server/data'); const ids=['fb-...']; db.markFeedbackInsighted(ids); const pending=db.readFeedback({uninsighted:true}).filter(f=>String(f.reason||'').trim()); console.log({archived:ids,pending:pending.map(f=>f.id)})"
```

操作边界：

- 只归档已经完成分析并落实处理的反馈；仍待确认的问题继续保留。
- 不删除反馈，不改 `verdict`、`reason` 或 simulation 状态。
- 不要为了让 `uninsighted` 后端总数归零而批量标记没有说明的普通反馈；页面本来就不把它们列为待洞察。
- 写入后必须重新读取，确认目标 ID 已有 `insightedAt`，并确认页面可见待洞察数量符合预期。

---

## 4. 关键 URL 速查

| 系统 | 页面 | URL |
|------|------|-----|
| 鲸灵 | 售后工单列表 | `https://scrm.jlsupp.com/micro-customer/business/after-sale-list` |
| 鲸灵 | 售后工单详情 | Vue Router push `workOrderNum={工单号}` |
| ERP | 订单管理 | `https://erpb.superboss.cc/index.html#/tradeNew/manage/` |
| ERP | 售后工单新版 | `https://erpb.superboss.cc/index.html#/aftersale/sale_handle_next/` |
| ERP | 商品对应表 | `https://erpb.superboss.cc/index.html#/prod/prod_correspondence_next/` |
| ERP | 商品档案V2 | `https://erpb.superboss.cc/index.html#/prod/parallel_next/` |
| 鲸灵图片上传 | API | `https://seller-portal.jlsupp.com/base-service/imgUpload` |

---

## 5. 跨系统技术红线

- `[∞/永久保留]` **#1 导航参数**：鲸灵详情页导航必须用 `workOrderNum`，禁止用 `afterSaleId`
- `[∞/永久保留]` **#2 Vue Router 导航**：禁止直接 URL 跳转鲸灵详情页（组件数据为空），必须先回列表再 router.push
- `[∞/永久保留]` **#3 ERP 用子订单号**：ERP 搜索永远用子订单号（纯数字），禁止用主订单号
- `[∞/永久保留]` **#4 ERP radio 点击**：ERP 切「四合一/mixKey」必须用 clickAt 真实点击，禁止 JS 赋值 radio.checked
- `[∞/永久保留]` **#8 搜索框填值**：禁止直接 `input.value = "xxx"` 后搜索；必须用 `execCommand("insertText")` + Enter，且填值和 Enter 在同一 eval 里。Enter 不是本次异常的根因，不改成点击搜索按钮。
- `[∞/永久保留]` **#10 禁止全局拦截器**：严禁设置全局 fetch/XHR 拦截器——会导致堆栈溢出，页面无法恢复
- `[∞/永久保留]` **#11 eval 不 await**：CDP eval 超时 120s，不能在 eval 里 await 长时间 XHR，异步请求不在 eval 里等待
- `[∞/永久保留]` **#14 ERP 导航方式**：禁止用 /navigate 跳转任何 ERP 功能页面（会被重定向），必须用顶部 `li.fix-tab` 标签导航
- `[∞/永久保留]` **#16 ERP 弹窗判断**：ERP 订单详情弹窗是 `.el-dialog__wrapper.trade-detail-dialog`（标准 el-dialog 子类），用 `getBoundingClientRect().width > 0` 判断可见；`.js-logistics-container` 和 `.box-nav.box-toogle-el` 从未存在于生产DOM，禁止使用。运单号读 `.list-title[innerText="运单号:"].nextSibling`，物流文本读含 `h3.sub-title[includes("物流信息")]` 的 `.box` 容器；关闭弹窗用 `.el-dialog__closeBtn` 循环关直到可见数归零。**等待弹窗必须检测内容加载完成**：`h3.sub-title` 存在仅代表骨架渲染，内容区仍显示"暂无数据"（innerText <500 字符）；条件改为 `hasH3 && !(text.includes('暂无数据') && text.length < 500)`；timeout 15s，interval 800ms
- `[∞/永久保留]` **#17 订单行展开状态**：禁止用 `trade-icon-close/plus` class 判断展开状态（与状态无关）；正确用 `.module-trade-list-item-row2` 是否存在
- `[∞/永久保留]` **#18 识别字段必须多场景验证**：任何识别/判断字段，必须多订单、多场景对比验证后才能写入规则，一次测试不算验证
- `[∞/永久保留]` **#19 CDP eval 调用格式**：当前无 HTTP eval 代理；统一调用 `cdp.eval(targetId, jsCode)`，第二参数直接传 JS 字符串，禁止把 `{targetId, code}` JSON 当作脚本传入。
- `[∞/永久保留]` **#26 ERP 物流入口**：禁止点 `a[data-name=logistics_info]`（打开快递公司过滤面板）；直接点 `show_detail_dialog`；同次搜索所有行一次性处理完，不重复搜索
- `[∞/永久保留]` **#34 截图需滚动**：截图前先 `window.scrollBy(0, el.getBoundingClientRect().top - 20)` 让内容贴近视口顶；内容超出视口时分段截图+PIL垂直拼接
- `[∞/永久保留]` **#41 ERP 登录与扫描前刷新**：ERP 可能处于“页面能切标签、控件也可见，但查询链路已失效”的隐性异常，目前没有可靠 DOM 规律可以提前识别。每次定时扫描开始前必须无条件 reload 一次；刷新后再检测 `.inner-login-wrapper`、恢复登录、进入订单管理，并确认可见“系统单号”搜索框和 `mixKey` 已重新挂载。基础控件检查不代表深层健康，最终仍以搜索结果逐行验单为准。
- `[∞/永久保留]` **#43 current-session 不能作为现役账号身份授权**：旧 `scan-all.js / collect.js / pipeline.js` 曾依赖该缓存判断是否跳过注入，因此出现缓存与真实 tab 不一致后读错/读空工单。现役 A1 必须通过 `openAccountFlow/readShopName` 读取真实页面确认店铺；`current-session.json` 只在确认成功后同步，缓存命中不得跳过页面校验。
- `[∞/永久保留]` **#44 重新登录取消必须等后端收口**：点击取消后用 `reloginCancelling` 锁住确认/取消并显示「取消中...」；只有 `/relogin-cancel` 成功才清理 `reloginConfirm`、恢复「重新登录」，失败或请求抛错必须保留确认态。禁止先恢复按钮再异步取消，否则用户再次登录会让旧进程失去可追踪入口。`unknown + hasFile` 是保存但未验证，不等于登录失败。
- `[∞/永久保留]` **#45 ERP 搜索结果逐行验单**：每行“平台交易号”须归属于当前子订单。列表等待、补发排除及单次恢复以 [ERP 订单采集合约](collect-schema.md#erpsearches--gifterpsearches-字段erp-search-采集) 为准。

---
