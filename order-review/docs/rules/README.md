# 规则导航

| 问题 | 权威文档 |
|---|---|
| 整体项目流程、三部分功能分工与执行入口 | [项目总SOP](../OPERATING-SOP.md) |
| 原订单、固定组合、历史方案、分包原则、包装证据 | [根本业务规则](../2026-07-23-package-rule-foundation.md) |
| 单组合批量审单设计边界与独立批量工具 | [批量审单 owner](batch-review.md) |
| 装箱辅助用途、结果含义、数据边界与浮窗关系 | [装箱辅助 owner](packing-assistance.md) |
| ERP页面读取、单包审核、混合拆分、逐包核验与结果单普通审核 | [执行关卡](erp-execution.md) |
| 最小安全红线、案例与测试隔离 | [AGENTS](../../AGENTS.md) |

当前状态见[CURRENT](../CURRENT.md)，页面/资料边界见[阶段计划](../2026-09-08-packing-simulator-plan.md)，可选1～N箱算法结构见[算法研究](../2026-09-12-packing-algorithm-research.md)。
纸箱、原箱、规则与证据在 `data/packing-dimensions.json`；单品装箱尺寸、零体积配件与仓库排除项在 `data/packing-product-dimensions.json`。文档示例不能静默覆盖资料版本。
