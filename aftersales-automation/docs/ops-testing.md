# 技术测试指南

> 适用场景：修改 CLI、采集、ERP 或物流逻辑后的分步验证。完整单元测试仍使用 `npm test`。

`npm test` 必须同时覆盖 `test/*.test.js` 和 `test/**/*.test.js`。不要把脚本改回只跑递归 glob；部分 shell/Node glob 组合会静默漏掉 `test/` 根目录用例。

> 框架入口：`node test.js`，代码在 `test/schemas.js` + `test/runner.js`

## 1. 触发时机（以下情况必须跑）

- 修改了 `lib/` 任意文件或 `cli.js` 之后
- 某个 CLI 步骤连续出错 ≥2 次
- 新增了 CLI 命令（必须先写 schema，再上线）

## 2. 步骤速查

| 步骤ID | 对应命令 | 说明 |
|--------|---------|------|
| JL-1 | `list` | 读工单列表 |
| JL-2 | `read-ticket <工单号>` | 读工单详情 |
| JL-5 | `logistics <工单号>` | 读鲸灵物流（flow-5.3 核心） |
| PM-1 | `product-match <货号> [attr1]` | 商品对应表 |
| PA-1 | `product-archive <specCode>` | 商品档案V2 |
| ERP-1 | `erp-search <子订单号>` | ERP搜索订单 |
| ERP-2 | `erp-logistics <行号>` | ERP物流详情 |
| ERP-3 | `erp-aftersale <退货单号>` | ERP售后入库 |
| JL-3 | `reject`（预检，不提交） | 拒绝退款 |
| JL-4 | `approve`（预检，不提交） | 同意退款 |

**ERP 行号说明**：`erp-logistics <行号>` 使用页面可见行位置，从 `0` 开始。混入补发单时，`erp-search` 输出会排除补发行，输出位置不能直接传给 `erp-logistics`。原单物流核验使用现役工单采集入口和[采集合约](collect-schema.md#erpsearches--gifterpsearches-字段erp-search-采集)。本地回归覆盖 `test/erp/search-validation.test.js` 与 `test/jl/target-aware-collector.test.js`。

## 3. 典型用法

```bash
# 1. 修改了任何代码前，先跑基础设施检查
node test.js l0

# 2. 修改了 logistics.js → 验证 JL-5
node test.js step JL-5 <工单号>

# 3. 修改了 erp-search 相关 → 验证 ERP-1 + ERP-2
node test.js step ERP-1 <子订单号>
node test.js step ERP-2 <子订单号>

# 4. 数据链路验证（步骤间衔接，需有退货快递单号的工单）
node test.js chain <工单号>

# 5. 全量稳定性测试（各只读步骤跑10次，约30分钟）
node test.js all <工单号>
```

`node test.js l0` 会检查 CDP 连通、鲸灵/ERP 标签页存在与登录状态，以及 CLI `list` 可用性。全部通过时进程退出码为 `0`；任一检查失败时退出码为 `1`。自动调用方必须同时检查退出码，不能只看控制台摘要。

## 4. 验收标准

- 规则、分类、过滤或统计修改前，先从当前消费端数据列出预期的工单/运单清单、数量、排除原因和跳转目标；修改后逐项对照实际输出。数据因正常业务变化时重新读取并解释差额，禁止只报测试总数。
- 界面验收必须执行生产渲染函数，至少核对明细、数量/徽章、关联工单跳转及空态；源代码正则只能辅助检查接线，不能代替运行验证，更不能用注释补出断言要求的调用文本。
- 新字段涉及已有记录时，覆盖字段缺失、空数组和旧规则标识的兼容。验证现有工单无需重新采集或业务操作就能恢复展示，测试及只读回算不得写入生产数据。
- **单步骤**：≥ 9/10 次成功
- **全量**：所有步骤均 ≥ 9/10
- **新命令上线前**：至少跑对应 step × 3次 + 相关 chain 一遍

## 5. 单元测试隔离

单元测试只能使用模拟依赖，禁止触发真实平台或修改生产运行状态：

- CDP、页面读取、登录、提醒和 `data/` 写入函数必须通过依赖注入进入业务编排；测试 fixture 必须显式提供替身。
- 禁止在被测函数尾部临时 `require()` 带副作用模块，这会绕过 fixture。默认生产依赖统一在 `loadDefaultDependencies()` 装配，业务流程只调用 `dependencies.*`。
- 涉及现有生产缓存的回归，测试前后必须比较文件校验值；发生变化即视为测试失败，即使断言全部通过。
- 测试临时文件只放系统临时目录，并在 `finally` 中清理；浏览器测试还要按本次精确 `targetId` 验证零新增标签页。

平台提醒专项回归：

```bash
shasum data/jl-alerts-cache.json
node --test test/jl/alerts-cache.test.js test/jl/process-single-account-fixed-batch.test.js
shasum data/jl-alerts-cache.json
```

两次校验值必须一致。

## 6. 提醒事项回归

```bash
node --test test/helpers-reminder.test.js test/erp/notification.test.js test/server/erp-scan-readiness.test.js test/server/scan-reminder-state.test.js test/wanwu/reminder.test.js
```

覆盖五分钟后提醒、ERP 异常转待办、快捷指令失败处理，以及扫描和万物提醒汇总。ERP 用例比较登录提交前后的验证码可见状态，并从队列入口核对首次失败按原定轮次提醒、发送失败保留原错误、用户停止与普通页面故障不会误报。提醒发送使用模拟依赖。修改共享模块后仍须执行 `npm test`。

真机接入、输入位置一致性和实际落地确认统一见 [工作区提醒说明](../../docs/reminders.md)。

## 7. 线下换货回归

```bash
node --test test/jl/after-sale-type.test.js test/jl/read-urgent-after-sale-list.test.js test/jl/return-tracking-links.test.js test/jl/target-aware-collector.test.js test/jl/logistics-close-timeout.test.js test/jl/process-single-account-fixed-batch.test.js test/infer/exchange-return-manual.test.js test/server/after-sales-branch-history.test.js
```

覆盖类别优先识别、ERP 零采集、退货运单独立核验、三种签收状态固定人工、旧换货阶段不覆盖、结果保存后提醒、持久去重及发送失败记录。全部使用模拟页面和提醒依赖；真实样本观察只按 `tasks/todo.md` 在正常扫描自然发生时核对，不为验证主动重采工单或创建测试提醒。

## 8. 浏览器异常诊断与单工单续扫

```bash
node --test test/jl/click-work-order-action.test.js test/jl/process-single-account-fixed-batch.test.js test/server/a1-fixed-batch-op-queue.test.js
```

用模拟浏览器和提醒依赖验证诊断关联、原动作不重试、跳过后继续、提醒去重、停止与熔断边界。全量回归前后核对工单队列、账号状态、会话缓存、首页提醒缓存、simulation、执行账本和熔断状态文件。真实提醒落地与后续工单处理结果，只在[待办](../tasks/todo.md#生产观察不主动触发真实业务)记录的自然样本中核对。

同一组测试也通过操作队列验证[注入后登录态超时](ops-queue.md#72-注入后登录态超时)：切店前发生相近报错时仍继续，命中指定错误后队列异常结束，剩余店铺未打开、状态未被写入异常。

## 9. 鲸灵准备发货、无物流，ERP 已确认发出的人工分支

```bash
node --test test/infer/refund-only-unreported-shipment.test.js
```

使用合成数据回归 [仅退款人工分支](flow-5.3.md#step-3a鲸灵准备发货无物流erp-已确认发出)，通过实际卡片渲染函数核对人工状态、ERP 运单、三步提示及执行入口。经用户明确要求复核历史工单时，只在本地读取已归档采集结果并离线推理、渲染，无需入队、重采、访问鲸灵或写回工单。

## 10. 客户寄回与原包裹退回合并核对

```bash
node --test test/infer/refund-return-mixed-intercept.test.js test/jl/target-aware-collector.test.js test/erp/search-validation.test.js
```

用合成数据验证[退货退款 Step 4d](flow-5.1.md#step-4d部分客户寄回部分原包裹拦截退回)的单票计数、同规格超量、原运单明确退回、证据不足时回到原退货规则，以及成功结果的人工执行门禁。需要回放历史工单时，以离线核验结果说明当时证据和新版字段来源。
