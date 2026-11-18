# SKU 库存计算器 — 当前待办

## 当前批次

- [ ] **丰瑞宁悦希 2026-11-20 活动库存计算**。商品匹配已核对 29 个货号、45 条 SKU。新会话从[本次范围明细](../../product-mapping/docs/archive/2026-11-18-fengruining-hee-1120/scope.md)接手，按[操作手册](../docs/operations.md)确认加购统计口径和满赠配置，读取本次加购、ERP 组合明细及实时库存。
  - 上次读取的鲸灵商家 ID 为 `42012`，开工时按页面回读。共享店铺映射的丰瑞宁 `supplierId` 待登记。如果开工时仍为空，可用 `node cli.js resolve-components --shop 丰瑞宁` 显式指定店铺。

## 按需实现

- [ ] **mergeStock 支持**：允许把两个 ERP 商品名合并为同一 `displayName`。当前动态目录按 ERP 原名分别建列；只有真实活动再次出现同一库存被多个 ERP 名拆分的场景时再实现，不为假设场景预建抽象。

已完成批次和阶段证据统一见 `docs/archive/README.md`；当前算法、数据和ERP规则见 `docs/operations.md`。
