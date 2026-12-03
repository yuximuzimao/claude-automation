---
name: order-review
description: 审单项目导航：装箱模拟、日常单订单审单、批量审单及独立工具。
---

# 订单审核系统导航

## DO FIRST

1. 读 `AGENTS.md` / `CLAUDE.md` 的安全边界。
2. 读 `tasks/todo.md` 和 `docs/INDEX.md`，按当前任务选择专项文档。
3. 读 `docs/CURRENT.md` 恢复唯一当前状态；不要从历史归档推断实现进度。
4. ERP操作仍按当次当前订单授权；本地装箱模拟不能触发真实业务操作。

## ENTRY MAP

| 任务 | 入口 |
|---|---|
| 项目分类与下一入口 | 总SOP `docs/OPERATING-SOP.md` |
| 普通快递离线审单、陌生组合与实发验箱 | [普通快递离线审单](docs/usage.md#普通快递离线审单)；接续状态见 `docs/CURRENT.md` |
| 正式浮窗的普通快递预览 | [日常使用与规则包安装](docs/usage.md#普通快递建议)；`src/order_review/parcel_preview.py`、`parcel_preview_runtime.py` |
| 按子单分包及历史来源复用 | [多包分配规则](docs/2026-07-23-package-rule-foundation.md#71-平台子订单完整性是多包拆分优先级)；`src/order_review/source_packing.py`、`recommendations.py` |
| 单组合批量审单设计 | `docs/rules/batch-review.md`；具体任务见 `tasks/todo.md` |
| 固定清单批量转异常（独立终端工具） | [专项操作说明](docs/rules/batch-review.md#固定清单批量转异常)；入口 `scripts/batch-order-exception.cjs` |
| 装箱辅助与结果解释 | `docs/rules/packing-assistance.md`；算法/页面技术细节按该owner继续分流 |
| 接手装箱实验/算法 | `docs/OPERATING-SOP.md` → `docs/CURRENT.md` → 按需读 `docs/2026-09-12-packing-algorithm-research.md` / `docs/2026-09-08-packing-simulator-plan.md` |
| 包裹业务规则 | `docs/rules/README.md` → `docs/2026-07-23-package-rule-foundation.md` |
| ERP审核/拆分与读取 | `docs/rules/erp-execution.md`；`src/order_review/audit_runner.py`、`split_runner.py`、`split_response.py`、`split_audit.py`、`erp_reader.py` |
| 拆后核验与现场验收 | [执行关卡](docs/rules/erp-execution.md#拆后核验与普通审核) · [实单证据](docs/archive/2026-12-04-split-result-id-verification/neat-handoff.md) |
| 原单、草稿和推荐 | `package_plan.py`、`package_workflow.py`、`recommendations.py`（均在`src/order_review/`） |
| 尺寸与单箱求解 | 纸箱/规则 `data/packing-dimensions.json`；单品尺寸 `data/packing-product-dimensions.json`；`dimension_catalog.py`、`carton_packing.py` |
| 正式案例、恢复与工作区归档 | [数据与维护命令](docs/usage.md#本地案例数据)；`sqlite_case_repository.py`、`sqlite_maintenance.py`、`case_audit.py`、`case_restore.py` |
| 历史回放 | `case_replay.py`、`packing_case_audit.py` |
| 试用期查哪些新单直接采用了首选 | [实际采用记录](docs/usage.md#推荐事件与离线回放)；`src/order_review/preferred_trial.py` |
| SQLite 保存副本验收 | [离线浮窗及复测命令](docs/usage.md#sqlite-离线副本浮窗) |
| 界面 | 审单浮窗：`src/order_review/ui.py`；装箱实验：`src/order_review/packing_simulator_web.py`、`packing_simulator_service.py`、`packing_simulator_static/` |
| 历史证据 | `docs/archive/README.md` 按阶段查阅；方向修正证据：`docs/archive/2026-10-11-project-direction-and-step-scripts/neat-handoff.md` |

## CORE FLOWS

- 日常审单：读取原订单 → 恢复或编辑本地方案 → 用户逐单点击。单包按普通审核关卡执行，多包按[拆后核验与普通审核](docs/rules/erp-execution.md#拆后核验与普通审核)处理。
- 装箱实验：只读快照/实验副本 → 标准ERP身份与装箱资料 → 指定箱型与约束 → 计算/独立校验 → 展示；历史人工方案只在求解完成后对照。
- 批量审单：进入`docs/rules/batch-review.md`，面向同一 SKU ID 且实际商品组合、数量一致的一批订单；具体筛选与执行方案尚待设计，不把历史活动研究当成现役流程。
- 商品身份：进入 `docs/rules/packing-assistance.md` 的“商品目录与身份来源”，按现役加载契约区分当前确认身份、历史快照和尺寸关联。
- 资料补充：保留完整名称、简称及原始尺寸 → 核实来源与估计轴 → 更新资料 → 读回；不自动扩大白名单。

## FAILURE PATTERNS

- 同一SKU不等于同一固定组合；组合相同比例也不能自动推断为同一套餐。
- 原始活动笔记不等于完整审单规则；装箱几何可放不等于最终应合并发货。
- 几何UNKNOWN不等于装不下；规则支持不等于三维求解成功。
- 完整底面支撑已从几何硬条件拆成稳定性指标；部分支撑方案可以是几何有效结果，但必须展示最低支撑覆盖率并保留实物复核，不能自动升级成运输稳定结论。
- 礼盒内部商品不能与封装礼盒重复计体积；礼袋估计厚度不能标成实测。
- `pendingMappings`是资料收据台账，混有待确认、已转正式和已作废记录；`giftPackingFitChecks`保存实验坐标。两者都不能仅因存在记录就当作加载器已经启用的产品或箱型，正式能力只看现役数组与解析结果。
- 正式案例、原始活动笔记和ERP日志保持事实，不为通过回放或匹配计划改写。

## PATHS

- `AGENTS.md`、`CLAUDE.md`、`README.md`
- `tasks/todo.md`
- `docs/INDEX.md`、`docs/CURRENT.md`、`docs/usage.md`
- `docs/rules/README.md`、`docs/rules/erp-execution.md`
- `docs/OPERATING-SOP.md`
- `docs/rules/batch-review.md`、`docs/rules/packing-assistance.md`
- `scripts/batch-order-exception.cjs`
- `docs/2026-07-23-package-rule-foundation.md`
- `docs/2026-09-08-packing-simulator-plan.md`、`docs/2026-09-12-packing-algorithm-research.md`
- `docs/archive/README.md`、`docs/archive/2026-09-27-yuexi-carton-capacities-and-service-stop/`、`docs/archive/2026-09-25-package-history-identity-and-data-audit/`
- `docs/archive/2026-10-11-project-direction-and-step-scripts/neat-handoff.md`、`docs/archive/2026-10-11-project-direction-and-step-scripts/audit-inventory.json`
- `docs/archive/2026-10-28-yuexi-identity-neat/README.md`、`docs/archive/2026-10-28-yuexi-identity-neat/previous-current.md`
- `docs/archive/2026-10-29-split-menu-and-case-deletion/`
- `docs/archive/2026-10-30-package-formula-copy/`
- `data/packing-dimensions.json`、`data/packing-product-dimensions.json`、`data/replay-problem-set.json`
- `data/packing-campaign-notes-2026-09-08.txt`（未解析原文）
- `data/packing-campaign-split-notes-09-22.md`（9月22日悦希活动分批原文及用户解释）
- `docs/archive/2026-11-24-offline-parcel-review/README.md`
- `docs/archive/2026-11-25-package-recommendation-review/neat-handoff.md`
- `docs/archive/2026-11-29-split-audit/neat-handoff.md`
- `docs/archive/2026-11-30-split-source-verification/neat-handoff.md`
- `docs/archive/2026-12-01-order-review-scope-cleanup/neat-handoff.md`
- `docs/archive/2026-12-04-split-result-id-verification/neat-handoff.md`
- `docs/archive/2026-11-26-parcel-recommendation-trial/neat-handoff.md`
- `docs/archive/2026-11-25-split-result-read-only-verification/neat-handoff.md`
- `src/order_review/`、`tests/`、`pyproject.toml`
- `src/order_review/parcel_preview.py`、`src/order_review/parcel_preview_runtime.py`、`tests/test_parcel_preview.py`
- `src/order_review/source_packing.py` 处理已确认数量约束内的子单分配。
- `src/order_review/preferred_trial.py` 读取真实展示和用户选择的首选试用记录。
- `src/order_review/split_response.py` 从拆分回执定位结果单，`src/order_review/split_audit.py` 读回 ERP 结果单逐包核验并审核。
- `tests/test_order_selection.py` 验证审核与拆单共用的 ERP 勾选关卡。
- `docs/archive/2026-11-23-package-quantity-input/neat-handoff.md`
- `docs/archive/2026-11-23-packing-experiment-inputs/neat-handoff.md`

- `src/order_review/` 中的 `sqlite_case_repository.py`、`sqlite_maintenance.py`、`sqlite_migrate.py` 负责案例存储、运维及 JSON 迁入；`sqlite_trial.py`、`sqlite_trial_data.py` 仅用于离线副本。按钮复测见 `scripts/benchmark-sqlite-save.py`。
