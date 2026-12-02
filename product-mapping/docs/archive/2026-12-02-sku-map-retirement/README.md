# HEE sku-map 退役归档

2026-12-02 将原 `data/products/hee/sku-map.json` 移出品牌现役资料目录，原文件保留在本目录，仅作历史快照。

该文件记录了旧活动中按 `productCode` 汇总的 `platformCode`、SKU 名称和 ERP 绑定信息，共 45 个货号组、89 条 SKU 记录。全工作区检索未发现运行时代码或测试读取它；它只被旧品牌建档 SOP 和历史资料引用。

## 现行替代来源

- **当轮活动范围**：读取本轮 `data/reports/check-{shop}-{date}.json` 的 `products[].productCode` 与各产品下 `skus[].platformCode`。
- **SKU 身份与原图地址**：读取 `data/sku-records.json`，按 `productCode::platformCode` 查找记录；核对 `brand`、`shopName`、`imgUrl`。
- **本地下载图片**：使用 `data/imgs/{productCode}__{platformCode}.jpg`。本地文件与 `sku-records.json` 必须对应同一轮 check。

不再从本归档文件恢复当轮活动范围，也不再为品牌建档维护第二份 SKU 映射表。历史规则快照中的相关描述只说明当时的做法，不构成现行操作要求。
