# SKU 库存计算器 — 当前待办

## 按需实现

- [ ] **丰瑞宁商家映射**：共享店铺映射的 `supplierId` 待登记。2026-11-18 回读鲸灵「合肥丰瑞宁贸易有限公司」的商家 ID 为 `42012`。登记前可使用 `node cli.js resolve-components --shop 丰瑞宁` 显式指定店铺。
- [ ] **零库存子品的保底预扣**。核对并修复 `lib/allocate.js` 的零库存处理，确保含零库存子品的 SKU 在保底预扣前归零，并验证同物料的普通销售与满赠均不超库存。复现与本次交付边界见[丰瑞宁悦希归档](../docs/archive/2026-11-18-fengruining-hee-1120-allocation/README.md#核验)。
- [ ] **mergeStock 支持**：允许把两个 ERP 商品名合并为同一 `displayName`。当前动态目录按 ERP 原名分别建列；只有真实活动再次出现同一库存被多个 ERP 名拆分的场景时再实现，不为假设场景预建抽象。

已完成批次和阶段证据统一见 `docs/archive/README.md`；当前算法、数据和ERP规则见 `docs/operations.md`。
