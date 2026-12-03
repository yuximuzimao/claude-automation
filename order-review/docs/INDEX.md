# 审单文档与数据索引

入口顺序：项目 `SKILL.md` → `tasks/todo.md` → 本索引；当前状态只见[CURRENT](CURRENT.md)。

| 需要什么 | 去哪里 |
|---|---|
| 项目整体流程、三部分功能分工与现役执行入口 | [项目总SOP](OPERATING-SOP.md) |
| 普通快递离线命令、阶段证据与本机备份 | [操作入口](usage.md#普通快递离线审单) · [阶段归档](archive/2026-11-24-offline-parcel-review/README.md) |
| 浮窗普通快递预览与规则包 | [使用和安装](usage.md#普通快递建议) · [快照适配](../src/order_review/parcel_preview.py) · [本机规则入口](../src/order_review/parcel_preview_runtime.py) |
| 新单首选实际采用情况、逐单记录 | [查询口径和命令](usage.md#推荐事件与离线回放) · [只读查询](../src/order_review/preferred_trial.py) |
| 子单归属与包裹核对优先级 | [分包规则](2026-07-23-package-rule-foundation.md#71-平台子订单完整性是多包拆分优先级) · [数量方案求解](../src/order_review/source_packing.py) |
| 批量审单设计边界及独立工具 | [批量审单](rules/batch-review.md) |
| 固定清单批量转异常 | [操作说明](rules/batch-review.md#固定清单批量转异常) · [脚本](../scripts/batch-order-exception.cjs) |
| 装箱辅助 owner | [packing-assistance](rules/packing-assistance.md) |
| 单箱内核与可选1～N箱技术研究 | [算法研究](2026-09-12-packing-algorithm-research.md) |
| 装箱实验现状与阶段边界 | [CURRENT](CURRENT.md)；[完整计划](2026-09-08-packing-simulator-plan.md) |
| 已确认的业务边界 | [规则路由](rules/README.md)；[根本规则](2026-07-23-package-rule-foundation.md) |
| ERP审核/拆分的精确关卡 | [执行规则](rules/erp-execution.md) |
| 拆后逐包核验与普通审核 | [执行关卡](rules/erp-execution.md#拆后核验与普通审核) · [拆分响应](../src/order_review/split_response.py) · [ERP 结果单读回与审核](../src/order_review/split_audit.py) |
| 结果单名单匹配、缩短等待和五包实单 | [2026-12-04 阶段归档](archive/2026-12-04-split-result-id-verification/neat-handoff.md) |
| 按结果单展开核验的实单与试用耗时 | [2026-11-30 阶段归档](archive/2026-11-30-split-source-verification/neat-handoff.md) |
| 拆后普通审核实单、下拉菜单验证与历史组合筛选 | [阶段归档](archive/2026-11-29-split-audit/neat-handoff.md) |
| 早期按拆分回执读取明细的历史证据 | [2026-11-25 阶段记录](archive/2026-11-25-split-result-read-only-verification/neat-handoff.md) |
| SQLite 正式案例、备份恢复及工作区归档 | [数据维护](usage.md#本地案例数据) · [迁移对账记录](archive/2026-11-24-sqlite-migration/neat-handoff.md) |
| SQLite 离线副本浮窗与按钮验收 | [使用指南](usage.md#sqlite-离线副本浮窗) · [复测脚本](../scripts/benchmark-sqlite-save.py) |
| 浮窗/装箱页面运行、案例恢复、回放 | [使用指南](usage.md) |
| 纸箱、原箱、规则、待补与布局证据 | `../data/packing-dimensions.json` |
| 单品装箱尺寸、零体积配件与仓库排除项 | `../data/packing-product-dimensions.json` |
| 不得自行解释的活动原文 | `../data/packing-campaign-notes-2026-09-08.txt` |
| 9月22日悦希活动组合公式、SKU份数与拆出组合原文 | `../data/packing-campaign-split-notes-09-22.md`（活动原始证据，按需查阅） |
| 历史回放固定问题集 | `../data/replay-problem-set.json` |
| 悦希新品身份和视觉待补 | `../../product-mapping/tasks/todo.md`（以商品匹配当前待办为准，不在审单侧固定数量） |
| ERP 商品身份资料 | `../../product-mapping/data/products/erp-identities.json`（由商品匹配项目维护，装箱目录读取完整名、简称和编码） |
| 2026-11-23包裹数量键入修复 | [阶段归档](archive/2026-11-23-package-quantity-input/neat-handoff.md) |
| 历史阶段 | [档案索引](archive/README.md) |
| 2026-12-01 待办精简与批量审单范围确认 | [阶段归档](archive/2026-12-01-order-review-scope-cleanup/neat-handoff.md) |
| 2026-11-26 普通快递推荐与 32 笔回放 | [阶段归档](archive/2026-11-26-parcel-recommendation-trial/neat-handoff.md) |
| 2026-11-25 浮窗历史推荐与子订单分配对照 | [阶段记录](archive/2026-11-25-package-recommendation-review/neat-handoff.md) |
| 2026-11-23 装箱实验交互 | [阶段档案](archive/2026-11-23-packing-experiment-inputs/neat-handoff.md) |
| 2026-10-30逐包复制组合公式、回归与浮窗重启 | [阶段归档](archive/2026-10-30-package-formula-copy/neat-handoff.md) |
| 2026-10-29拆分入口修复、装箱服务关闭与单条方案删除 | [阶段归档](archive/2026-10-29-split-menu-and-case-deletion/neat-handoff.md) |
| 2026-10-28焕颜水乳3.0身份同步与文档收口 | [NEAT归档](archive/2026-10-28-yuexi-identity-neat/README.md)；[整理前CURRENT](archive/2026-10-28-yuexi-identity-neat/previous-current.md) |
| 2026-10-16春堂御品产品/纸箱资料定稿 | [NEAT归档](archive/2026-10-16-chuntang-carton-finalization/neat-handoff.md) |
| 2026-10-11方向修正与下次资料验证交接 | [NEAT归档](archive/2026-10-11-project-direction-and-step-scripts/neat-handoff.md) |
| 2026-10-10悦希活动批量拆单与 SKU 清单调查 | [NEAT归档](archive/2026-10-10-yuexi-campaign-batch-automation-neat/neat-handoff.md) |
| 2026-09-27悦希原箱箱规与服务收口 | [NEAT归档](archive/2026-09-27-yuexi-carton-capacities-and-service-stop/neat-handoff.md) |
| 2026-09-25包裹历史身份修正与案例审计 | [NEAT](archive/2026-09-25-package-history-identity-and-data-audit/neat-handoff.md) |
| 2026-09-17资料补充与拆分停点收口 | [NEAT](archive/2026-09-17-packing-data-and-split-confirm-only/neat-handoff.md) |
| 前一阶段资料规划 | [2026-09-09 NEAT](archive/2026-09-09-packing-simulator-planning/neat-handoff.md) |
| P1页面/资料/实验服务历史收口 | [2026-09-11 NEAT](archive/2026-09-11-packing-simulator-p1/neat-handoff.md)（现行规则以CURRENT为准） |
| worktree→main最终对账与主干接管 | [2026-09-13 NEAT](archive/2026-09-13-packing-worktree-reconciliation/neat-handoff.md) |

## 数据层次

- 正式原单案例与执行日志在 `~/Library/Application Support/Order Review/`，不因本地实验改写。
- 商品目录、当前确认身份、历史快照及尺寸的加载关系见[装箱辅助 owner](rules/packing-assistance.md#商品目录与身份来源)。
- 包装资料按源尺寸、计算尺寸、来源与估计轴记录。完整名称和简称分开，空格和符号保留。
- `pendingMappings`保存待确认、已转正式和已作废的资料收据，`giftPackingFitChecks`保存实验坐标；当前解析器不会仅凭这些记录自动提升有效商品/箱型，正式能力以现役数组与解析结果为准。
- 活跃计划描述当前边界与后续方向，归档描述已经讨论/验证的历史事实；两者都不能取代当前源数据与业务规则。
