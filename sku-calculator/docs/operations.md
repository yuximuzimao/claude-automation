# 库存计算操作手册

## §1 核心算法规则

**Phase M — SKU 保底预扣**。先按原始库存检查普通 SKU，包括零加购组合。组合中用量大于 0 的子品只要有一项库存为 0、为负或缺失，整组保底即为 0，其他子品也不预扣。其余有组合明细的 SKU 按 `coldFixed`（默认 5 件）先于赠品预扣。单品库存不足以覆盖所有保底时，按比例缩减使用该单品的 SKU。

**Phase G — 赠品预扣**：赠品最多占单品库存的 `(1 - reserve)`（默认 80%），超出时等比例缩减所有使用该单品的赠品 SKU。受限单品保证正常 SKU 至少分到 stock × reserve（默认 20%）。

**Phase 0 — 预处理**。保底与赠品预扣完成后，对剩余库存应用 `reserve`。有加购的 SKU 若有必用子品的剩余可用量为 0，只保留已预扣的保底量。其余有加购的 SKU 进入 Phase A，零加购 SKU 在 Phase C 取回保底量。

**Phase A — 迭代"耗尽即锁定"**：每轮找最紧约束单品（`min(R[j] / D[j])`），锁定所有使用该单品的 SKU 并扣减库存，不影响其余 SKU。库存充足时建议库存可远超加购数。

**Phase B — 整数化 + LRM 回填**：floor 取整后按余数降序逐条 +1，每次立即扣减（防止组合超卖）。

**Phase C — cold SKU 保底**：零加购 SKU 取 Phase M 预扣值（无需额外分配）。

## §2 输出格式

三层：
1. SKU 明细行（货号 + 变体名 + 建议库存 + 加购数 + 当次发现的单品列）
2. 汇总行（合计 / 云仓库存 / 剩余库存 / 余量达标行）
3. 瓶颈分析 sheet（缩放系数 k + 瓶颈单品 + 各单品利用率）

输出为带联动公式的 xlsx：普通 SKU 建议库存（蓝色）可编辑，赠品 SKU 建议库存（绿色）为固定值 + 【满赠】标签。改动后总占用/剩余/达标自动重算。瓶颈分析 sheet 含赠品数量。

## §3 数据文件规范

**`data/` 整个目录都是本地运行区，已加入工作区 `.gitignore`。** 下表列出标准运行文件：`gift-sku-config.json`需要人工维护，其余常规由本次命令或页面读取流程生成。多活动副本及当次人工输入放在`data/batches/`，按批次归档定位；不得把历史副本作为下一轮输入。赠品配置也不提交Git，下一轮必须按当次活动重新确认。

| 文件 | 说明 | 生成命令 | 清空时机 |
|------|------|----------|---------|
| `data/gift-sku-config.json` | **手动维护**：满赠SKU固定分配配置 | `cli.js gift-config add` 或直接编辑 | 手动 |
| `data/product-columns.json` | 本次活动涉及的单品目录（ERP原名即displayName，按发现顺序排列） | `resolve-components` | 每次 resolve-components 开始时清空 |
| `data/sku-components.json` | SKU 组合明细（SKU → 各单品用量，含赠品SKU） | `resolve-components` | 每次 resolve-components 开始时清空 |
| `data/warehouse-stock.json` | 云仓库存（displayName → 数量） | `resolve-stock` | 每次 resolve-stock 开始时清空 |
| `data/cart-adds.json` | 本次加购数据（解析自鲸灵 Excel） | `parse` | 每次 parse 覆盖 |
| `data/allocation-result.json` | 分配结果（赠品SKU 标记 isGift） | `calculate` | 每次 calculate 覆盖 |

**多活动与当次库存调整**。不同活动分别保留输入、组合、ERP 原库存、参与计算的库存、结果和报告。指定增减量时，从本次 ERP 原库存按实体单品调整一次。指定库存总量时，直接用指定值。按修订保留原数、调整口径、计算库存和对应报告。具体数量归当次归档。

**页面加购数据**：鲸灵商品数据页无法导出 Excel 时，按 `docs/page-cart-scraping.md` 读取当前 SKU 明细并直接生成 `cart-adds.json`。必须记录页面时间范围、实时商家 ID、支付剔除项，并在写入后校验总数、唯一 key 和供应商一致性；不能把上次页面快照留给下一轮。

## §4 可配置参数

- `--reserve 0.2` — 库存余量比例（默认0.2即20%）
- `--cold-fixed 5` — 普通 SKU 在 Phase M 的目标保底件数，默认 5 件。实际可分件数见[核心算法规则](#1-核心算法规则)。
- `data/gift-sku-config.json` — 满赠SKU固定分配。支持两种格式：
  - **原始格式**（推荐）：`{"giftSkus": [{"huohao": "...", "fixedAllocation": N}]}`，只需货号，`resolve-components` 自动从对应表展开所有 SKU
  - **完整格式**：`{"giftSkus": [{"huohao": "...", "skuName": "...", "fixedAllocation": N}]}`，`resolve-components` 运行后自动写入
  - `calculate` 自动读取，`cli.js gift-config add/list/clear` 辅助维护

按活动商品标题识别满赠时，用当次商品范围核对门槛、货号和规格。若标题标明某档限量，同一档各规格的分配量合计不得超过该限量。用户指定各规格等量并按固定步长递减时，将候选量从高到低写入 `data/gift-sku-config.json`，用 `node cli.js calculate` 试算。读回 `data/allocation-result.json`，确认每条满赠 SKU 的实际分配等于候选量，且各档限量、Phase G 单品占用和[分配结果核验](#5-erp-接入run-full-流程)都通过，再生成最终报告。起始量、步长和各档数量由当次活动确认。

## §5 ERP 接入（run-full 流程）

执行前先查看 [当前待办](../tasks/todo.md)。调用只读模块也必须遵守同一授权与完成校验，历史批次的一次性脚本不能代替正式入口。

ERP 与售后共用标签页。实际查询前先获得本次用户授权，手动停止售后 LaunchAgent。两条 ERP 读取命令串行完成后，手动恢复 LaunchAgent，并验证 3457 端口和 `/health`。

**正确步骤顺序**（resolve-components 必须先于 resolve-stock）：

```
parse --supplier-id <商家ID> → resolve-components → resolve-stock → calculate → report
```

**供应商ID验证**：`parse --supplier-id <id>` 会校验 Excel 中所有行的「供应商id」列是否与目标商家ID一致，任一不匹配立即中止。商家ID在鲸灵商家后台右上角可查（新供应商接入时需实时读取，不凭记忆）。

**店铺名自动推导**：`resolve-components` 自动从 `cart-adds.json _meta.supplierId` → 查共享模块 `../aftersales-automation/lib/erp/shop-map.js`（`getErpShopBySupplierId()`） → 得 ERP 店铺名。无需手动传 `--shop`。`--shop` 参数仅用于显式覆盖自动推导结果。

**反向验证硬门禁**：resolve-components 后若 `matchedSkus < totalSkus`，CLI内置检查会停止并列出未匹配 SKU。进入计算前还须读回本次每个SKU的非空组合明细，确认`resolvedSkus = totalSkus`，不能只用对应表匹配成功数充当明细完整证据。

`resolve-stock` 依赖 `resolve-components` 生成的 `product-columns.json`，用来把 ERP 商品名映射到计算用的 `displayName`。

**分配结果核验**。`calculate` 完成后，读取 `data/allocation-result.json`，从 `skuDetails` 的建议库存与单品用量复算各单品占用。复算值应等于 `totalDemand`，且均在 `_warehouseStock` 内。出现超分配时暂停交付，定位对应单品和 SKU。`reserve` 作用于预扣后的库存，Excel 的余量达标行则按计算库存总量核对。

模块依赖：
- `../product-mapping/lib/correspondence.js` + `../product-mapping/lib/archive.js` → 组合明细
- `../product-mapping/lib/cdp.js` → 库存状态页读取
- `../aftersales-automation/lib/erp/shop-map.js` → 供应商ID→店铺名映射（共享模块）
- 支持任意店铺（无需手动维护单品目录，ERP 原名自动成为 displayName）

## §6 已知坑位

- **缓存库存页可能仍停在末页**：`query-stock.js`在开始读取前回到第1页，并按当前可见分页确认每页页码、预期条数及内容已更新。每页条数也只读取可见选择器；下一页不存在或禁用时立即停止。不能只把循环次数当作真实页码，也不能以最终条数相等代替逐页验证。

- 共享ERP的子品字段与弹窗规则由商品匹配项目维护：子品数量语义见 [ERP技术读取规范](../../product-mapping/docs/INDEX.md#子品明细读取)，后台弹窗关闭诊断见 [档案回读稳定性](../../product-mapping/docs/matching-stability.md#311-档案回读必须精确命中查询编码)。本项目不再复制一套定义。

- **resolve-components 和 resolve-stock 必须顺序执行**：两者共用同一个 ERP tab，不能并行（ERP 浏览器操作互斥）
- **product-columns.json 是临时产出**：每次 resolve-components 清空重建，不同店铺不相互污染
- **店铺名不能设默认值**：2026-05-22 事故——resolve-components 默认 shop=澜泽，但数据是共途的，读了错误店铺对应表。修复：店铺名从 `supplierId → shop-map.js` 自动推导，推导失败时报错不静默
- **新供应商接入第一步**：在 `aftersales-automation/lib/erp/shop-map.js` 对应条目补充 `supplierId` 字段
- **mergeStock 场景**：旧的 KGOS 配置里有将两个 ERP 名合并到同一 displayName 的模式（如玉米片两种口味），动态目录不支持这种合并；如需合并，未来可在 resolve-components 后加一个手动配置覆盖步骤
- **多项目 ERP 浏览器互扰**（2026-05-23 事故）：`aftersales-automation` 与 `sku-calculator` 共享同一 Chrome ERP tab，售后系统的 DOM 操作会破坏 resolve-components 的 Vue 状态（对应表`展开: 20/0`、档案V2 全量 `count=-1`）。跑 sku-calculator 前先停售后 server；失败后手动刷新对应表和档案V2两个页面
- **加购 SKU 变体名含平台后缀导致全量 0 匹配**（2026-06-23 L9）：鲸灵平台规格列格式为 `规格名;KGOS`，corrIndex 构建时去分号，但原匹配代码漏掉去分号，导致全部未命中。诊断信号：所有 ⚠️ 中 key 格式为 `货号::…;KGOS`。修复：`resolve-components.js` 匹配前加 `.replace(/;.*$/, '')`
- **resolve-stock pageSize 硬编码导致翻页重复读取**（2026-06-23 L10）：ERP 库存状态页每页条数设为 200 时，硬编码 `PAGE_SIZE=50` 会导致翻 4 页每次读全量（如 181×4=724）。诊断信号：读取条数 = 期望条数 × 整数倍。修复：运行时读 `.el-pagination .el-select .el-input__inner` 的 value，fallback 50
- **库存页隐藏分页节点会导致总数=0或翻页无效**（2026-09-16 茗瑞实测）：页面可同时存在隐藏分页（如“共0条记录”）和可见分页（如“共192条记录”）；直接 `querySelector('.el-pagination__total')` 或 `querySelector('button.btn-next')` 会命中隐藏节点。读取总数和点击下一页都必须遍历候选并用 `getBoundingClientRect()` 选择可见节点；否则会出现总数超时或每页重复读取 50 条。`lib/query-stock.js` 已按此修复。
- **ERP 库存状态页已迁移到新版路由**（2026-09-21 悦希实测）：旧 `#/stock/newstatu/` 会触发导航校验失败，当前页面为 `#/stock/newstatu_next/`。新版仍使用 Element UI 表格，Vue store 中商品名=`title`、实际可用数=`availableStock`，原库存读取核心逻辑可继续复用；`product-mapping/lib/navigate.js` 的“库存状态”路由已更新到新版，`query-stock.js` 不再保留无用旧 hash 常量。
