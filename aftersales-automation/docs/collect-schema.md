# 售后采集数据 Schema（接口合约）

> 现役 `target-aware-collector`、固定批次写回和推理之间的数据合约。字段变更应核对实际生产者与读取方，并同步更新本页。

---

## 顶层结构（`sim.collectedData`）

```js
{
  ticket:         Object | null,   // 必填（read-ticket 失败时为 null，infer 会 escalate）
  platformStage:  Object,          // 必填，售后列表读取到的平台阶段观察；缺失也显式记录
  platformStageAssessment: Object | null, // 可选，命中观察期状态分支时保存原综合推理对照
  erpSearch:      Object | null,   // 第一个主商品子订单结果（旧字段兼容）
  erpSearches:    Object[],        // 全部主商品子订单 ERP 搜索结果
  erpReshipmentVerificationError: string, // 可选，补发排除或跨子订单运单归属核验失败，必须人工核实
  erpLogistics:   Object | null,   // 可选，ERP 发货物流及经核实的原包裹明细
  externalLogistics: Object | null,// 可选，仅退款物流异常时的百度真实页面补证结果
  logistics:      Object | null,   // 可选，鲸灵发货物流
  returnLogistics: Object | null,  // 可选，仅线下换货读取鲸灵退货单签收；见下方说明
  erpAftersale:   Object | null,   // 退货退款/普通换货有 returnTracking 时必填；线下换货不采集
  productMatch:   Object | null,   // 可选，商品对应表结果
  productArchive: Object | null,   // 可选，商品档案V2
  giftErpSearch:  Object | null,   // 第一个赠品子订单结果（旧字段兼容）
  giftErpSearches: Object[],       // 本次采集到的赠品 ERP 搜索结果，按工单类型决定查询范围
  intercepted:    Object | null,   // 可选，已拦截记录
  collectErrors:  string[],        // 必填（可为空数组），各步骤错误信息
}
```

### `platformStage` 字段（售后列表观察）

```js
{
  raw:        string | null, // 列表原始 `商家-*` 文案；未读取到时为 null
  observedAt: string,        // 本次列表读取时间（ISO）
  source:     'after-sale-list',
  readState:  'read' | 'missing',
}
```

该字段对所有进入 48 小时清单的工单保存。默认只用于前端展示和历史复盘，不参与推理。当前只有 `换货 + 商家-待商家二次发货` 命中观察期分支；命中时 `platformStageAssessment.baselineDecision` 保存完整原综合推理，最终决策固定为“无需处理、人工确认后手动归档”。重新采集时以本次列表定位读到的阶段为准，不沿用 queue 旧值。

人工确认归档后，queue 保存 `confirmedNoAction`（案例、阶段、确认时间）。后续扫描若仍是同一阶段，只更新 `platformStage.observedAt` 并跳过重复待确认；阶段变化后该确认自动失效，重新进入正常流程。

---

## `ticket` 字段（read-ticket 采集）

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `workOrderStatus` | string | 是 | 工单状态，如"处理中"/"已退款"/"用户已取消" |
| `afterSaleReason` | string | 是 | 售后原因，如"多拍/拍错/不想要"/"商品漏发" |
| `buyerRemark` | string | 否 | 买家售后说明 |
| `afterSaleType` | string | 否 | 详情页优先读取“售后类别”，缺失才读取“售后类型”；保留原文以补充数值 subBizType |
| `type` | string | 否 | 采集器确认线下换货时保存的标准类型，避免沿用列表中的普通换货 |
| `images` | array | 否 | 买家上传图片列表 |
| `returnTracking` | string | 否 | 退货快递单号（退货退款或已进入退回验收阶段的换货可能有值） |
| `returnTrackingMultiUse` | boolean | 否 | 退货快递是否被多个工单共用 |
| `returnTrackingUsedBy` | string[] | 否 | 共用该快递的其他工单号列表 |
| `subOrders` | array | 是 | 子订单列表（至少1条） |
| `subOrders[].id` | string | 是 | 子订单号（纯数字） |
| `subOrders[].sku` | string | 否 | 商品货号 |
| `subOrders[].attr1` | string | 否 | 规格属性（颜色/尺寸等） |
| `subOrders[].logistics` | string | 否 | 鲸灵子订单物流状态原文，来自 `logisticsStatusDesc`，如「准备发货」 |
| `subOrders[].afterSaleNum` | number | 是 | 申请售后数量（套数） |
| `gifts` | array | 否 | 赠品子订单列表 |
| `gifts[].id` | string | 是 | 赠品子订单号 |

当前只稳定采集工单级售后总金额，不采集每个子订单自己的支付金额。多子订单部分退款无法只靠本 Schema 计算推荐退款金额，必须交给人工核对；不得按商品数量自行均摊。

`returnTrackingMultiUse` 和 `returnTrackingUsedBy` 只来自平台详情提示，禁止通过扫描历史相同退货单号自行补充。关联号优先读取 Vue 物流结构中的 `logisticsUsedWorkOrderNumList`，缺失时读取「多次使用」按钮所引用悬浮层的 `textContent`；`document.body.innerText` 只用于确认页面出现了“多次使用”，不能作为关联号来源。

生产推理会在采集后生成顶层 `sharedReturnGroup`，其业务定义必须服从 `INDEX §3.4.1`。当前模式为 `combined_applications`：`workOrderNums` 只列本轮当前有效关联工单，主商品按每张工单自己的 `afterSaleNum` 累计；`expectedItems` 是本轮当前申请的逐规格应退数量，主子订单号相同也不去重，赠品按 `giftSubBizOrderId` 去重。历史核查仅在平台当前详情明确 `returnTrackingMultiUse=true` 且给出 `returnTrackingUsedBy` 时启用，并且只按平台点名的工单号查询：本轮 48 小时固定批次成员必须使用本轮新采集，尚未采集则返回 `missingWorkOrderNums` 延迟；不在本轮批次的关联号才查历史 simulation。历史记录只有 `decision.action=approve` 且存在 `executedAt` 才写入 `historicalConsumedItems` 并在 `historicalWorkOrders[].consumesReturnQty=true`，表示已经成功退款占用的退货实物；其他历史动作占用为 0。推理使用 `ERP 当前实收 - historicalConsumedItems` 与 `expectedItems` 比较。平台点名的关联工单若本轮 48 小时采集与历史记录都不存在，则 `sharedReturnGroup.mode=incomplete`，reason 必须显示缺失工单号并说明可能为历史记录缺失或特殊重复申请，禁止猜测。赠品去重跨历史已退款占用与本轮当前申请共同生效。

不同子订单合并核验复用严格退回证明：所有「卖家已收到退货」行必须有唯一 `erpOrderId`，`tracking` 必须与当前工单一致，`returnQty` 必须等于本行商品明细的 `qtyGood + qtyBad` 合计。任一条件不满足都不得用这些行凑综合总数。

---

## `erpSearches` / `giftErpSearches` 字段（erp-search 采集）

```js
[
  {
    subOrderId: string,
    rows: {
      rows: [
        {
          sid:               string,   // ERP 系统单号，核验原单物流详情时定位同一行
          platformTradeText: string,   // 平台交易号原文，如 "756292468；756311711"
          platformOrderIds:  string[], // 拆分后的平台子订单号；原单行包含本次搜索号
          status:            string,   // "卖家已发货"/"交易成功"/"待审核"/"待打印快递单"/"待发货"
          tracking:          string,   // 快递单号（可选）
          trackings:         string[], // 多快递单号列表（可选）
        }
      ],
      excludedReshipmentCount: number, // 可选；从结果排除的已标记补发单数量
      originalLogisticsError: string,  // 可选；排除补发后不能核实原单物流时记录
    }
  }
]
```

`erpSearch` 和 `giftErpSearch` 分别保留数组第一项，供旧快照和旧读取路径兼容。新推理必须优先合并数组中的全部子订单、全部行。

仅退款按详情里的真实子订单号查全部主品和赠品。退货退款和普通换货查全部主品和第一个赠品。线下换货跳过 ERP。

详情里的「发货快递」分别读取主品和赠品的搜索结果，各自优先用非空数组，否则用对应的单条记录。页面将各行 `tracking`、`trackings` 和鲸灵发货包裹中明确标注的运单合并去重，有结果才显示。客户的 `ticket.returnTracking` 单列在「退货快递」。快递行动取自下文的 `decision.courierActions`。

ERP 按子订单号搜索时逐行核验“平台交易号”。交易号可用中文或英文分号分隔；含本次搜索号的普通合并行保留为原单行。

快麦订单列表由订单类型生成「补发」标记。只识别订单类型区域内可见且文字恰为「补发」的标记，提示文字可以为空。交易号后缀不证明补发；合单后的补发也可能只沿用其中一个子订单号。确认的补发单及其运单不进入采集结果，只留下排除行数。按运单搜索并明确关闭平台交易号核验的入口保留原有订单范围。

排除补发单时必须确认列表已刷新为当前查询且结果完整。补发运单只在本次采集内存中用于核对同一工单全部主品、赠品子订单的运单归属，不写入采集结果。只对通过验单的原单按 ERP 系统单号定位物流详情，打开前复核可见行的交易号、状态和运单。详情运单须与该原单行一致。证据完整时沿用原有推理和执行门禁；找不到原单、无法区分归属或原单物流核验失败时转人工。

首个 500 毫秒轮询发现列表变化，但普通验单仍失败时，再等 500 毫秒只读复核一次。未被排除的行仍缺少交易号或与本次搜索无关，或触发补发单证据校验失败时，最多恢复页面并重搜一次；重搜仍失败则返回关键采集错误。该重试只限本次 ERP 搜索，不重跑工单。

---

## `erpAftersale` 字段（erp-aftersale 采集）

```js
{
  rows: [
    {
      erpOrderId: string,    // ERP 售后工单号；已收货行必须存在且不得重复
      goodsStatus: string,   // "卖家已收到退货"/"在途"等
      tracking: string,      // ERP 退货单号；必须与鲸灵工单 returnTracking 一致
      returnQty: number,     // 本行实退总数；必须等于明细 qtyGood + qtyBad 合计
      items: [
        {
          name:    string,   // 商品名称
          specCode: string,  // 主商家规格编码；严格核对只认该字段
          qtyGood: number,   // 良品数量
          qtyBad:  number,   // 次品数量
        }
      ]
    }
  ]
}
```

严格退回证明只统计 `goodsStatus` 明确为“卖家已收到退货”的行。任一已收货行缺商品明细、售后工单号重复、退货单号冲突、`returnQty` 与明细合计不一致，或本次采集存在错误时，严格证明判为证据不完整，后续按对应工单流程处理。换货和商责即使严格证明通过，也只能推荐人工同意并禁止扫描中的无人自动执行；人工核对后，只有 `humanTriggeredExecutionAllowed: true` 且动作明确的工单才能使用系统单笔或人工发起的批量执行。

---

## `returnLogistics` 字段（鲸灵退货签收）

线下换货使用单独的 `{ tracking, text, status, warnings }`，不采集原发货物流或 ERP 数据，不生成共用退货商品核验组。

`tracking` 必须与当前工单 `returnTracking` 完全一致；`text` 仅来自退货物流区块或该区块打开的对应运单物流弹窗；`status` 为 `signed`（明确签收）、`not_signed`（明确仍未签收）或 `unknown`（无可确认状态）。

未找到退货区块、无法取得可确认状态时保留 `unknown`，不得读取原发货物流兜底。无查看按钮但区块已有明确状态时直接使用该状态；无退货单号时不采集该字段。页面操作报错则立即停止采集，不把错误伪装成 `unknown`。

## 线下换货提醒状态（queue item）

以下字段保存在 queue item，不属于 `collectedData`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `offlineExchangeReminderAt` | ISO string，缺省不存在 | 快捷指令成功返回后记录；同一 queue item 后续处理据此跳过重复提醒 |
| `offlineExchangeReminderError` | string 或 null | 发送失败保存可执行的排查提示并记录日志；成功后清空，不在失败时写成功时间 |

生产写回先保存 simulation 和队列结果，再发送提醒；发送状态写入后重新读取核验。提醒范围和业务结果以 [flow-5.4 §线下换货](flow-5.4.md#线下换货) 为准。

## 固定批次单工单浏览器异常

| 字段 | 位置 | 说明 |
|---|---|---|
| `browserSkipReason` | `simulation.collectedData` | 通过单工单跳过校验时记录，取值为 `button_outside_viewport`、`detail_tab_unconfirmed` 或 `cdp_transport`。对应决策为 `escalate`。 |
| `browserSkipReminderAt` | queue item | 提醒发送成功后持久化的 ISO 时间。同一 queue item 据此去重。缺失表示尚无成功记录。 |

跳过条件、提醒时机和观测统计见[队列操作指南](ops-queue.md#81-单工单浏览器异常)。

## `logistics` 字段（鲸灵发货物流，logistics 采集）

```js
{
  packages: [
    {
      tab:  string,  // 包裹 tab 名，如“包裹1”；快递单号从 text 解析
      text: string,  // 当前 tab 的物流文本（用于单号提取和关键词检测）
      error?: string,
    }
  ],
  warnings: string[],
  closeErrors: Object[],
}
```

`warnings` / `closeErrors` 记录物流已经读取、但弹窗收尾失败的降级信息。推理仍可使用已采集的 `packages`，不能把关闭失败误报成“物流未读取”。

---

## `erpLogistics` 字段（ERP 发货物流文本）

```js
{
  results: [
    {
      rowIndex: number,
      tracking: string,
      logisticsText: string,  // 完整文本，用物流节点判断未揽收/已发货/已退回
      sid: string,            // 可选。已核实包裹商品明细对应的 ERP 原单系统单号
      shipmentItems: [        // 可选。主品原单行可唯一绑定运单时读取的该包裹商品明细
        { name: string, specCode: string, qty: number },
      ],
    }
  ]
}
```

普通订单逐行读取失败时返回 `{ rowIndex, error }`。详情运单与原单行不一致时，该行还带 `trackingMismatch: true`，并在 `collectErrors` 中注明子订单号和原因。页面明确显示「暂无物流信息」时，作为正常物流文本保存。

旧快照 `{ logisticsText: string }` 继续兼容。退货退款在确认赠品未随本次退货入库或数量不足时，也按赠品 ERP 发货行的运单号读取物流文本，区分已签收、驿站待取、仍在运输和已进入退回链路。

普通退货退款有独立退货单号时，主品物流采集同时读取同一 ERP 原订单展开行的商品规格与数量。只有该行唯一对应详情运单，且商品明细数量之和等于订单行商品总量，才写入 `sid` 与 `shipmentItems`。用途见 [flow-5.1 Step 4d](flow-5.1.md#step-4d部分客户寄回部分原包裹拦截退回)。

---

## `externalLogistics` 字段（百度异常补证，仅退款）

正常采集不生成该字段。只有鲸灵 + ERP 已完成正常物流判断后，原推理仍因某个已发货运单“未确认退回”而准备进入等待重查、拒绝或物流人工分支时，才针对这些尚未确认退回的运单查询真实 Chrome 百度搜索页。

```js
{
  source: 'baidu',
  attemptedAt: string,
  attemptedTrackings: string[],
  skippedTrackings: string[], // SF 开头的顺丰单号：因需额外验证，打开百度前直接跳过
  results: [
    {
      tracking: string,
      source: 'baidu',
      fetchedAt: string,
      logisticsText: string, // 只保存百度搜索结果中的“物流追踪”卡片正文
      status: 'returned' | 'signed' | 'yizhan' | 'transit',
      confirmedReturn: boolean,
    }
  ],
  errors: [
    { tracking: string, error: string }
  ]
}
```

百度补证不是常规第三物流源：已有退回证据的运单不得再次查询；`SF` 开头的顺丰单号不执行百度查询，也不记为查询失败；其他查询失败不写 `collectErrors`、不重试、不改变原推理的安全结论。成功结果只与同一 `tracking` 的 ERP/鲸灵文本合并后复用原 `hasConfirmedReturn()` 等规则，不新增独立退款判定。

---

## `productMatch` 字段

```js
{
  matched:   boolean,   // attr1 是否精确匹配
  specCode:  string,    // 规格商家编码（ERP编码）
  specCodes: [{ code: string }],  // 所有候选编码
}
```

---

## `productArchive` 字段

```js
{
  outerId:    string,   // 商品档案V2返回的主商家编码；普通单品严格核对时作为实际编码
  type:       '0' | '1' | '2', // ERP 原始类型：普通商品/套件/组合装
  subItemNum: number,   // ERP 原值；普通商品通常为 0，套件/组合装大于 0
  title:      string,   // 商品标题
  subItems: [
    {
      name:     string,
      specCode: string,
      qty:      number,
    }
  ]
}
```

业务计算时普通商品 `subItemNum=0` 按 1 件处理；不得为了方便改写采集原值。普通单品 `subItems=[]` 时，严格核对按 `title + outerId + qty=1` 构造应退项。悦希 4 个固定历史例外虽然用条码型编码在档案V2「规格商家编码」字段定位，但查询成功后仍保留 ERP 返回的 `outerId`（`yx002`～`yx005`）作为退货入库核对编码；查询键和最终核对编码不得混用。具体白名单见 `docs/erp-query.md`。

---

## `intercepted` 字段（快递拦截记录）

```js
{
  tracking:     string,  // 已拦截快递单号
  workOrderNum: string,  // 首次创建拦截的工单号
  executedAt:   string,  // 拦截操作时间 ISO 字符串
}
```

## `decision.courierActions` 字段（快递行动引用）

推理分支在需要后续物流处理时输出结构化行动；前端不得再从 `decision.reason` 文案猜测是否需要拦截。

```js
[
  {
    type: 'intercept' | 'return_wait',
    tracking: string,
    status: 'not_picked_up' | 'transit' | 'yizhan' | 'returned' | 'signed' | 'unknown' | 'logistics_unverified' | 'waiting_receipt',
    source: 'branch' | 'customer_return' | 'legacy-fallback'
  }
]
```

- `intercept` 引用发货运单，`return_wait` 引用客户退货运单。`logistics_unverified` 是「物流待核实」的展示状态。行动的适用分支、过滤和去重见[快递行动引用规则](automation-policy.md#快递行动引用规则)。
- 对已在队列、缺失行动字段或保存了空数组的记录，展示时按已知分支补齐。原始推理记录保留。

## `decision.manualInstructions` 字段（人工操作提示）

可选的 `string[]`，由待确认卡片按顺序展示。仅用于向操作人说明步骤，不作为平台操作入参。现役文案规则见 [flow-5.3 Step 3a](flow-5.3.md#step-3a鲸灵准备发货无物流erp-已确认发出)。

---

## `collectErrors` 约定

- 格式：`"<step>: <原因>"`
- step 前缀：`read-ticket`, `erp-search`, `erp-search(gift)`, `logistics`, `product-match`, `product-archive`, `erp-aftersale`, `erp-logistics`
- `read-ticket:` 或 `erp-search:` 前缀 → infer.js 视为关键错误，立即 escalate
- 其余前缀 → infer.js 视为非关键错误，降级处理

---

## 变更规范

1. 采集器或固定批次写回新增、改名或删除字段时，更新本页并核对现役读取方。
2. 推理新增字段依赖时，确认现役采集器产出该字段。已有记录缺失字段时，按对应读取契约验证。
