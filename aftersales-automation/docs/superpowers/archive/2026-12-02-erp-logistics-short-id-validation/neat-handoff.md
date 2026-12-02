# ERP 物流详情入口短单号误判修复归档

归档日期：2026-12-02。现行 ERP 物流详情读取规则仍以 `lib/erp/read-logistics.js` 为准；本归档记录一次误判的根因、局部修复和真实工单验收。

## 问题与根因

工单 `100001796084169119524` 的 ERP 主商品和赠品订单行都能找到正确系统单号及详情链接，但读取物流详情时触发：

`订单详情入口的文字与系统单号属性不一致`

主商品订单行的实时 DOM 证据：

- 订单行系统单号 `sid`：`6128192886863887`
- 短单号详情链接显示文字：`1347305`
- 该链接的 `data-sid`：`6128192886863887`
- 短单号单元格的完整 `innerText`：`1347305 / 日志 / 10 / 合2 / ! / 已退款`

原代码把整个短单号单元格的 `innerText.trim()` 当作短单号白名单，再用完整字符串匹配链接文字。由于单元格还包含日志、数量和状态，`shortIds.includes('1347305')` 返回 false，合法短单号被误判成其他订单入口。系统单号与 `data-sid` 本身没有冲突。

## 修复内容

修改 `lib/erp/read-logistics.js`：

- 短单号白名单改为读取可见 `.trade-cell.trade-shortId` 内可见的 `a[data-name=show_detail_dialog]` 文字。
- 保留原有订单行系统单号定位、链接可见性、`data-sid` 归属校验和冲突拒绝逻辑。
- 不改 ERP 搜索、物流弹窗读取、推理规则或自动执行授权。

修改 `test/erp/search-validation.test.js`：

- 用真实结构的多行单元格文本模拟短单号、日志、数量和状态共存。
- 验证短单号链接仍可打开。
- 保留两种文字与 `data-sid` 真正冲突时必须拒绝的断言。

## 真实工单验收

用户于 2026-12-02 重新采集工单。最新 simulation：

- ID：`reprocess-1796189263116-100001796084169119524`
- 时间：2026-12-02 13:27:43（UTC+08:00）
- 主商品子订单 `777754760`：运单 `YT7659608862985`
- 赠品子订单 `777754761`：运单 `YT7659630711035`

两条运单均写入 `erpLogistics.results`，均有完整物流文本。实时 ERP 复核再次读取到：

- 主商品：2026-12-02 10:27:26，快件已安排退回，原因“发件人要求退回”。
- 赠品：2026-12-02 10:44:15，快件已安排退回，原因“发件人要求退回”。

采集错误列表只有两项预期跳过：仅退款跳过商品明细核对、无退货快递单号跳过 ERP 售后入库查询；没有 ERP 物流详情读取错误。

推理结果为 `action=approve`、置信度 `high`，理由为“主商品和赠品全部ERP行均未发货或物流已退回”。这符合 [当前自动处理授权](../../../automation-policy.md#当前已授权分支) 中“多拍/拍错/不想要 + 仅退款 + 至少有一个发货运单且所有运单均明确未揽收或已退回”的独立授权。

本次重新采集后，系统按该授权分支自动执行了同意退款。队列状态为 `auto_executed`；`auto-execution-journal` 记录 `page_action_succeeded` 和 `auto_executed`。随后实时 ERP 订单行显示“交易关闭”及“已退款”标记。此动作已完成，不得为验证而再次执行。

## 测试与上线

- `node --test test/erp/search-validation.test.js`：16/16 通过。
- `npm test`：652/652 通过。
- LaunchAgent 服务重启：PID 从 `21458` 更换为 `9977`；3457 监听及 API 正常。
- `git diff --check` 通过。
- 修复后真实 ERP 主商品、赠品搜索及两条物流详情均读取成功。

### 独立验证限制

`node test.js l0` 两次均在 CDP 登录态探测处失败，但 target 列表、鲸灵/ERP target 存在检查和 CLI list 均通过。检查代码 `test/runner.js` 的 `runL0()` 使用 `jl.targetId` / `erp.targetId` 调用 CDP；`cdp.getTargets()` 返回的字段实际为 `id`。这是既有 L0 测试探测字段错误，不属于本次 ERP 物流修复，未在本轮扩大修改。修复后真实 ERP CLI 读取已成功。

## 变更范围

- `lib/erp/read-logistics.js`
- `test/erp/search-validation.test.js`
- 本归档文件及 `docs/superpowers/archive/README.md`

未修改业务运行数据、工单队列、自动执行账本、Todo 或其他项目文件。
