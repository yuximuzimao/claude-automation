# 品牌建档 SOP

> 历史快照：本文件已于 2026-12-03 迁入商品匹配 SOP。仅用于追溯旧流程，不作为现役操作依据。

## 什么时候需要做品牌建档？

- 首次对一个品牌做视觉核查（如 HEE）
- 品牌添加了新产品（对 `features.json` 做增量更新）
- 数据被污染需要重建

## 完整流程（Step 0 → Step 6）

```text
Step 0: 清空旧数据工作区
  - 无需手动清空：check 命令开始时自动清空 data/imgs/ 和 data/reports/
  - 无需手动清空匹配日志：match 会按店铺+待匹配 `productCode + platformCode` 链接集合生成 scope；新活动自动重置，同活动中断重跑保留 done[] 进度
  - 无需手动清空：sku-records.json 由 check 全量重写
  - 只需确保 ERP 和鲸灵 Tab 正常打开

Step 1: 获取当轮数据
  - 跑 node cli.js check --shop <店铺> --brand <品牌目录名>
  - 产出：data/imgs/（当轮 SKU 图片）+ data/reports/check-{shop}-{date}.json + data/sku-records.json
  - check 报告记录当轮货号和 SKU 范围；sku-records 保存链接身份及平台原图 imgUrl

Step 2: 确定当轮货号与 SKU 范围（不另建映射台账）
  - 以本轮 check 报告为范围依据：读取 products[].productCode，以及每个产品下 skus[].platformCode
  - 对每条链接，按 productCode::platformCode 到 data/sku-records.json 查对应记录
  - 核对记录中的 brand、shopName 与报告一致，且 imgUrl 有值；不匹配时停止，不得借用旧活动记录
  - 不再生成或维护 sku-map.json，也不另存一份相同的货号/SKU 映射

Step 3: 整理参考图片
  - 目标：data/products/{brand}/*.jpg（单品标准图，命名=商品中文名）
  - 用 check 报告中的 productCode + platformCode 定位当轮 SKU；从对应 sku-records 记录取得 imgUrl，并使用本地下载图：
    data/imgs/{productCode}__{platformCode}.jpg
  - 从当轮活动链接中选择能清楚展示目标商品的图片，复制并按商品中文名命名
  - 若记录缺失、imgUrl 为空或本地图片不存在，先确认报告与 sku-records 是否来自同一轮；必要时重新执行首次 check，不得回退到旧 sku-map 或凭单字段拼图
  - “不在对应表”的产品：check 报告会标明；这类产品没有对应的 platformCode 记录，需通过 ERP 档案V2 或用户提供的参考图补充

Step 4: 建立/完善 features.json
  - 为需要参与视觉识别的标准 ERP 商品建立条目
  - erpName 必须与 ERP 档案V2 中的商品名称精确一致；当轮报告有 subItems 时，可用 subItems[].name 核对，不能把组合档案的 archiveTitle 一概当作单品名称
  - 颜色 + 特征字段描述视觉识别依据
  - 如有体验装/正装两个版本，分别建条目

Step 5: 交叉验收（Phase Gate — 全部通过才算建档完成）
  - 按 docs/preflight-brand.md 的 7 项门禁执行；SKU 范围、链接身份和图片覆盖均以当轮 check 报告与 sku-records.json 核对
  - 不以 features 条目数等于活动货号数或 SKU 数作为覆盖判据

Step 6: 记录建档时间戳
  - features.json 已有 _meta.lastUpdated 时更新日期；没有 _meta 的历史品牌文件沿用现有结构，不为记录日期强行改造 schema
```

## “不在对应表”产品的图片获取

有些产品活动期间不通过对应表销售（如礼盒整体包装图），需要特殊处理：

1. 确认该产品是否在鲸灵活动中（check 报告显示“不在对应表”）
2. 通过 ERP 档案V2 查询该产品的实物图
3. 或由用户直接提供参考图片

## 长期架构方向（可选，不是当前阻塞项）

现状判断：品牌参考资料已按 `data/products/{brand}/` 隔离；运行态工作区仍是全局单槽：`data/imgs/`、`data/sku-records.json`、`data/reports/`。当前脚本按“一轮只处理一个店铺/品牌”设计，`check` 会自动清空图片/报告并全量重写 `sku-records.json`，所以 KGOS/HEE 多品牌已可用。

只有出现以下需求时才重构：

- 需要并行处理多个品牌/店铺；
- 需要长期保留每个品牌的运行态图片、报告、sku-records；
- 需要在不同品牌之间频繁切换且不能接受 `check` 重跑恢复上下文。

可选目标架构：

```text
data/brands/{brand}/
  imgs/           ← 该品牌 SKU 图片（隔离）
  sku-records.json
  check-report.json
  ref-imgs/       ← 参考图（原 data/products/{brand}/）
```

该架构方向已决定不实施；保留在此仅用于记录历史讨论，不代表当前计划。
