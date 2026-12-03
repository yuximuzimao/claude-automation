# 历史档案

本目录只保存已经完成或被后续需求替代的设计、实现计划和界面原型。归档内容用于追溯背景，不是当前实现依据。

当前状态：`../CURRENT.md`；使用入口：`../../README.md`。长期业务约束：`../2026-07-23-package-rule-foundation.md`。

## 2026-12-04 拆后结果单核验与原箱规格补充

- [阶段归档](2026-12-04-split-result-id-verification/neat-handoff.md)记录胶原饮拆分误报的原因、名单匹配、缩短审核等待后的实单结果，以及本轮补充的原箱资料。

## 2026-12-01 审单待办精简与批量审单范围确认

- [阶段归档](2026-12-01-order-review-scope-cleanup/neat-handoff.md)：三项用户待办、已确认完成事项、批量审单现役边界与迁出的历史活动研究。

## 2026-11-30 ERP 拆后来源核验与试用

- [阶段归档](2026-11-30-split-source-verification/neat-handoff.md)记录展开明细的来源号纠正、同款不同子单的回归、三笔正式浮窗实单及耗时。现行流程见[执行关卡](../rules/erp-execution.md#拆后核验与普通审核)。

## 2026-11-29 拆分后普通审核与历史组合筛选

- [阶段归档](2026-11-29-split-audit/neat-handoff.md)记录单 SKU 两包审核的实单回执、提交后菜单收起的隔离复验、保留完整子单的候选筛选与取消编辑。

## 2026-11-26 普通快递推荐进入试用

- [阶段归档](2026-11-26-parcel-recommendation-trial/neat-handoff.md)记录按份分包、保留子单、混装验装参考及 32 笔只读回放结果。

## 2026-11-25 拆后只读取数验收

- [阶段记录](2026-11-25-split-result-read-only-verification/neat-handoff.md)记录两包和五包样本、折叠与未挂载取数、响应字段及逐包对照。

## 2026-11-25 浮窗历史推荐初次核对

- [阶段记录](2026-11-25-package-recommendation-review/neat-handoff.md)记录一例精确历史推荐套用后拆散子订单的复现、人工保存方案和本机草稿位置。

## 2026-11-24 普通快递离线审单与实发复核

- [阶段记录](2026-11-24-offline-parcel-review/README.md)包含陌生组合的处理边界、装箱核验、不同验证分母和本机恢复凭据。

## 2026-11-24 正式案例库迁移到 SQLite

- [迁移记录](2026-11-24-sqlite-migration/neat-handoff.md)收录副本保存耗时、正式切换前后的案例与版本链对账及回退材料。

## 2026-11-23 装箱实验商品选择与数量编辑

- [阶段归档](2026-11-23-packing-experiment-inputs/neat-handoff.md)记录连续加入、数量提交、原箱候选和迟到响应的回归验证。

## 2026-11-23 包裹数量键入修复

- [阶段归档](2026-11-23-package-quantity-input/neat-handoff.md)：macOS原生键盘焦点根因、可见离线窗口核验、343项回归及用户正式浮窗验收。

## 2026-11-22 固定清单批量转异常

- [实跑记录](2026-11-22-batch-order-exception/README.md)记录清单对账、真实 ERP 页面行为和脚本迁移。

## 2026-10-30 逐包复制商品组合公式

- [阶段归档](2026-10-30-package-formula-copy/neat-handoff.md)：每个拆分包裹独立复制公式的最终需求、348项回归和浮窗单实例重启记录。
- [文档盘点](2026-10-30-package-formula-copy/audit-inventory.json)：现役知识全文审查、历史目录登记与本轮处置范围。

## 2026-10-29 拆分入口修复与单条方案删除

- [阶段归档](2026-10-29-split-menu-and-case-deletion/neat-handoff.md)：ERP混合拆分菜单新标识、332项非界面回归与12项定位检查、装箱服务使用后关闭，以及订单772478993单条本地方案和索引的删除验证。
- [文档盘点](2026-10-29-split-menu-and-case-deletion/audit-inventory.json)：活跃知识全文审查、历史目录登记、职责和本轮处置范围。

## 2026-10-28 焕颜水乳3.0身份同步与文档收口

- [NEAT归档](2026-10-28-yuexi-identity-neat/README.md)：当前ERP名称及简称统一为3.0、编码与尺寸沿用、此前332项非界面验证、身份加载契约及本次文档整理边界。
- [整理前CURRENT](2026-10-28-yuexi-identity-neat/previous-current.md)：逐字保存迁出的阶段声明、旧验证流水账和worktree收口记录，只作历史追溯；当前状态仍以 `../CURRENT.md` 为准。

## 2026-10-16 春堂御品产品与纸箱资料定稿

- [NEAT交接](2026-10-16-chuntang-carton-finalization/neat-handoff.md)：春堂御品苹果饮/黄精饮正式商品尺寸、1/3/6盒通用纸箱、采购数量与对应报价、混合六盒几何验证，以及待确认资料转正式的收口记录。
- 当前真值继续以 `../../data/packing-product-dimensions.json`、`../../data/packing-dimensions.json` 和 `../CURRENT.md` 为准；本归档只保留2026-10-16阶段证据。

## 2026-10-11 项目方向与逐环节脚本

- [NEAT交接](2026-10-11-project-direction-and-step-scripts/neat-handoff.md)：三种工具分工、装箱辅助目标、历史资料核对与前置准备/活动执行的区别、完整规则覆盖、赠品分类和逐环节脚本方向。
- `2026-10-11-project-direction-and-step-scripts/audit-inventory.json`：本轮Markdown职责盘点、已读范围、处置与文档校验记录。
- 分类入口进入唯一项目总SOP `../OPERATING-SOP.md`；活动研究当时归入原活动批量 owner（现役入口已更名为 `../rules/batch-review.md`），装箱规则进入`../rules/packing-assistance.md`。当时计划从现有资料与历史子订单核对开始；后续以当前 Todo 为准。本轮未进行真实ERP操作或开发脚本。

## 2026-10-10 悦希活动批量拆单与 SKU 清单发现

- `2026-10-10-yuexi-campaign-batch-automation-neat/neat-handoff.md`：收口 9 月 22 日悦希活动的公式、SKU ID 批量筛选、赠品大促例外、商品对应表隐藏 SKU 数据和跨项目链接身份规则。原始活动资料继续保留在 `data/`；本归档记录阶段结论和后续入口。
- 本阶段的“生成完整133条活动清单”等设想已被2026-10-11方向修正取代；保留只读调查证据，不用其旧排期驱动后续工作。

## 2026-07-10 初始悬浮窗实现

- `2026-07-10-initial-floating-window/implementation-plan.md`：第一版只读悬浮窗的已完成实现计划。

## 2026-07-22 只读原订单视图

- `2026-07-22-read-only-order-view/design.md`：第一阶段完整设计背景和早期页面事实。
- `2026-07-22-read-only-order-view/layout-options.html`：用于确定当前紧凑布局方向的历史视觉原型。

## 2026-07-22 本地包裹方案与精确推荐

- `2026-07-22-package-plan/requirements.md`：已完成的本地包裹编辑、案例保存和精确匹配推荐 v1 需求及完成情况。

## 2026-07-23 包裹根本规则基础实现

- `2026-07-23-package-rule-foundation/neat-handoff.md`：同一订单历史恢复、同订单方案版本、不同订单精确规则自动采用、单包跨分组复用、规则统计与完整回归的阶段收尾记录。
- 长期有效的业务规则仍位于 `../2026-07-23-package-rule-foundation.md`，不得把归档交接文件当作替代规则。
- 该阶段的采用次数语义已于 2026-08-05 废止；精确历史复用不再记录采用关系或次数。

## 2026-07-24 阶段 A 数据与运行安全闭环

- `2026-07-24-stage-a-safety-closure/neat-handoff.md`：单实例、并发写锁、案例校验、滚动备份、损坏恢复、写后回滚、推荐事件隔离、无泄漏回放和降级工作区归档的最终收尾记录。
- 其中记录的案例数量是特定时间点快照；当前数量和成熟度必须以即时 `case_audit` / `case_replay` 为准。

## 2026-07-24 单包订单审核业务对齐

- `2026-07-24-single-package-review-alignment/README.md`：单包订单普通审核的业务前提、列表操作栏与右键方案取舍、多层提交核对、异常停止和分阶段授权。
- `2026-07-24-single-package-review-alignment/erp-page-evidence.md`：真实待审核页只读样本、系统订单号 `uniqueid` / `sid` 对应关系、审核弹窗截图转录和仍缺失的 DOM 事实。
- `2026-07-24-single-package-review-alignment/split-order-future-notes.md`：拆分后当前页识别、两行/三行可能状态、结果订单关联证据、样本采集要求和后续实施门禁。
- 后续实现与最终验收已归档到 `2026-07-28-single-package-audit-v1/`；本目录只解释决策来源。

## 2026-07-27 物流独立标记与单件默认草稿

- `2026-07-27-freight-and-single-item-default/neat-handoff.md`：物流运输决策与普通包裹方案隔离、首批案例迁移、70 件人工复核提醒、提醒文案修复和总数量 1 非套件默认单包草稿的阶段收尾记录。
- 物流案例只提供人工运输决策证据，不证明系统具备箱规、体积或包裹数估算能力。
- “默认草稿仍需确认”已于 2026-08-05 被单件确定性直审取代：除同订单物流例外外，不再保存或确认。

## 2026-07-28 单包普通审核 v1 与等体积口味白名单

- `2026-07-28-single-package-audit-v1/neat-handoff.md`：单包普通审核保护链路、手动/自动刷新双模式、500ms 状态驱动探测、六个等体积规格组和实际使用验证摘要。
- `2026-07-28-single-package-audit-v1/post-v1-roadmap.md`：阶段 A 数据安全与单订单路线的原始推进评审。
- `2026-07-28-single-package-audit-v1/feasibility-audit.md`：进入真实执行前的只读可行性审计。
- `2026-07-28-single-package-audit-v1/execution-plan.md`：单包普通审核 v1 的完整实施、真实样本和验收记录。
- 单包审核已完成实际使用验证；下一阶段拆分订单必须基于新的真实样本另立方案并先做只读采集与 dry-run。

## 2026-07-29 混合拆分 v1

- `2026-07-29-mixed-split-v1/execution-plan.md`：混合拆分的采样、参数映射、执行门禁和结果验证实施记录。
- `2026-07-29-mixed-split-v1/neat-handoff.md`：当时的悬浮窗入口、真实样本结论、两类误停修复和复验清单。
- 本目录记录的 `187 passed` 和“尚待复验”是当时阶段事实，已被下一阶段的真实成功结果取代。

## 2026-07-30 混合拆分并审核闭环

- `2026-07-30-mixed-split-and-audit/neat-handoff.md`：当时的拆分规则、拆分后审核门禁、真实订单成功结论、`195 passed` 回归和内存稳定性遗留项。
- 该归档曾把 `splitResult.success=false` 当作失败，并因虚拟列表取消拆分后逐包明细核验；这两项结论于2026-08-05被后续方案取代。2026-09-17又进一步停用了拆分确认后的结果核验与审核，因此本阶段流程只作历史参考。
- 该阶段完成后转入内存稳定性与历史包裹组合阶段；后续结果见下一节。

## 2026-07-30 内存稳定性与历史包裹组合

- `2026-07-30-memory-and-composition/memory-stability-direction.md`：内存问题的诊断口径、验收边界与后续尺寸模型方向。
- `2026-07-30-memory-and-composition/memory-stability-worklog.md`：重复解析根因、快照缓存修复、前后测量和正式进程重启记录。
- `2026-07-30-memory-and-composition/historical-package-composition.md`：历史包裹模块精确组合的安全门槛、离线回放和完整验证结果。
- `2026-07-30-memory-and-composition/diagnostics/memory-after-cache.json`：显式诊断模式下的 1/5/20 次刷新匿名测量原始结果。
- 连续处理 20 个以上真实订单的硬验收已于 2026-08-05 通过；最终数据已补入工作记录，续接状态以 `../CURRENT.md` 为准。
- 组合文档记录的是第一版限制；后续曾允许同一完整模块重复使用，但 2026-08-29
  已收紧为不得超过单个历史案例实际证明的最高次数。唯一且无冲突的精确组合仍可
  直接进入可编辑草稿，但仍不自动确认或操作 ERP；当前边界见本索引最后一节。

## 2026-08-03 保存方案语义与案例纠正

- `2026-08-03-save-plan-and-case-correction/neat-handoff.md`：三按钮包裹编辑、
  “剩余商品生成最后一包”的保存语义、`7 + 7` 防合并回归、两个错误案例的
  授权删除与正确案例替换，以及当时仍在等待的内存验收状态。
- 2026-08-05 进一步确认：只能复用“空的最后一包”，中间空包不能承接最终余量；连续内存验收也已完成。

## 2026-08-05 拆分结果滚动与确定性直审

- `2026-08-05-split-scroll-and-direct-review/neat-handoff.md`：`SEQ_3_NOT_FOUND`
  根因、ERP 虚拟列表真实滚轮读取、单件非套件直审、精确历史内存复用、无采用
  次数语义、`220 passed` 回归和悬浮窗单实例重启记录。

## 2026-08-06 拆分结果读取稳定性

- `2026-08-06-split-result-stability/neat-handoff.md`：拆分结果对象模型错接的根因与
  修复、读取后滚回第 1 行并等待 `100ms` 的稳定门禁、`221 passed` 回归、正式
  悬浮窗单实例重启，以及下一阶段转向拆分推荐算法精细化的边界。

## 2026-08-12 读取与悬浮窗稳定性

- `2026-08-12-reading-and-window-stability/neat-handoff.md`：Chrome 151 应用脚本
  读取失败回退、同名无窗口进程排除、拆分结果规划层身份转换、Stage Manager
  跨应用伴随窗口、禁止抢场景显示命令、售后确认框主窗口选择、`241 passed`
  回归和用户实际确认。
- 本阶段完成后，界面与读取问题收口；下一阶段只从纸箱和商品数据采集进入拆分
  推荐算法精细化。

## 2026-08-14 纸箱尺寸与三维装箱底座

- `2026-08-14-carton-packing-foundation/neat-handoff.md`：尺寸目录、三维刚性长方体
  求解、保守内径规则、品牌与专用箱边界、历史包裹审计、线上规则优先级和
  `290 passed` 阶段收尾。
- 同目录保留原始数据采集清单、近似推荐方向和完整装箱底座说明，用于追溯本阶段
  的数据来源与设计取舍；当前续接只需先读 `../CURRENT.md`。

## 2026-08-27 拆分审单等待时序

- `2026-08-27-split-transition-wait-timing/neat-handoff.md`：混合拆分并审核四个
  关键节点等待时序细化为 `1s` → `300ms` → `600ms` → `1s`（新增点击主确定后
  `1s` 与核对通过后 `1s` 两段等待、展开结果行等待 `300ms` 改 `600ms`），
  `295 passed` 回归。

## 2026-08-28 拆分结果单向核验与两包实测

- `2026-08-28-split-single-pass-verification/neat-handoff.md`：移除结果核验阶段的
  两次回顶和第 1 条无意义视口定位，改为 `1→N` 单向读取；审核前以已核验的结果
  系统订单号检查当前挂载行，审核提交后才回到新的第 1 条，并确认全部结果订单
  已离开待审核列表。
- 完整自动化回归为 `296 passed`。用户已实际完成一笔较短的两包拆分并审核，确认
  没有多余上下滑动；三个及以上结果行和虚拟列表卸载场景仍待后续真实订单验证。
- 本阶段取代 2026-08-06 归档中的“逐包读取后先滚回第 1 行再审核”做法；旧文档
  保留当时事实，不再作为当前实现依据。
- 2026-09-17 阶段，浮窗将停点收在拆分二次确认后。后续改用同次响应核验结果单，见[拆后普通审核归档](2026-11-29-split-audit/neat-handoff.md)。

## 2026-08-29 历史包裹组合重复证据边界

- `2026-08-29-historical-composition-evidence-boundary/neat-handoff.md`：无花果果冻
  `40` 盒被错误拼成 `25 + 5 + 5 + 5` 的来源、正式案例与推荐事件证据、历史模块
  重复次数上限、界面“历史组合建议”语义和 `294 passed` 回归。
- 当前订单从未保存过完整四包方案；旧算法把只在单个历史方案中最多出现一次的
  `5` 盒尾包重复使用三次。本阶段改为同一模块不得超过单个历史案例实际证明的
  最高次数，没有证据时保持人工判断。
- 多个同时可行的两包方案如何比较、空间是否需要可视化仍未决定，统一留在
  `../CURRENT.md`，不得把本归档解释为已经决定开发 3D 功能。

遇到归档内容与 `AGENTS.md`、根本规则、当前方向或代码事实冲突时，以后者为准。

## 2026-09-09 装箱实验规划与资料收口

- [NEAT交接](2026-09-09-packing-simulator-planning/neat-handoff.md)：本轮确认范围、资料位置、几何验证、求解局限及交接边界。
- `2026-09-09-packing-simulator-planning/audit-inventory.json`：活跃/历史Markdown盘点与处置记录。
- `2026-09-09-packing-simulator-planning/previous-implementation-state.md`：从根本规则移出的过期实现状态原文，不再作为当前依据。
- 该归档中的“模拟器尚未开发”已被2026-09-11阶段取代；当前状态以 `../CURRENT.md` 为准。

## 2026-09-11 装箱实验 P1 页面、资料与实验服务收口

- [NEAT交接](2026-09-11-packing-simulator-p1/neat-handoff.md)：P1本地实验页、商品/包装资料分层、产品原箱手选、现役品牌/配件边界及当时求解器局限的阶段记录。
- `2026-09-11-packing-simulator-p1/audit-inventory.json`：当时跨 `order-review` / `product-mapping` 的活跃知识区盘点与处置快照，保持原始历史内容。
- 该阶段之后已完成算法研究与主干迁移校准；KGOS七条咖啡的商品匹配待补文件、视觉 `productKey` 装箱挂接等旧方案已被后续决策取代。现行身份链、算法架构和运行状态统一以 `../CURRENT.md`、`../2026-09-12-packing-algorithm-research.md` 和源代码为准。

## 2026-09-13 worktree → main 对账收口

- [NEAT交接](2026-09-13-packing-worktree-reconciliation/neat-handoff.md)：P1 worktree 全文件分类、200条ERP身份快照回迁、商品身份链纠正、pending机制退役、3466主干接管和下一轮页面实测入口。
- `2026-09-13-packing-worktree-reconciliation/audit-inventory.json`：本轮保留/废弃项、主干API冒烟计数与回归结果的结构化快照。
- 本阶段之后不再从 `order-review-packing-simulator` worktree 回抄业务事实；当前状态以 `../CURRENT.md` 和 `../tasks/todo.md` 为准。

## 2026-09-17 原箱资料补充与拆分确认停点

- [NEAT交接](2026-09-17-packing-data-and-split-confirm-only/neat-handoff.md)：七条咖啡及多款正式原箱资料、无效尺寸边界、装箱实验交互待办，以及浮窗拆分在二次确认后立即停止的阶段边界。
- `2026-09-17-packing-data-and-split-confirm-only/audit-inventory.json`：本轮活跃知识区、历史抽查和处置结果。
- 当前状态仍以 `../CURRENT.md` 为准；本归档只保存2026-09-17阶段收口证据。

## 2026-09-25 包裹历史商品身份与案例审计

- [NEAT交接](2026-09-25-package-history-identity-and-data-audit/neat-handoff.md)：历史包裹方案改按 ERP 商家编码识别实际商品，平台链接、SKU、规格和活动名称只保留作来源与执行核对；泥膜真实案例验证、正式库完整性审计和浮窗重启结果均在其中。
- `2026-09-25-package-history-identity-and-data-audit/audit-inventory.json`：本轮活跃知识区、历史抽查、记忆与信息架构处置记录。
- 审计发现的两条历史缺失候选已由用户在2026-09-25明确选择忽略，不恢复、不进入待办；除非用户以后重新明确要求，不得据此改写正式案例库。

## 2026-09-27 悦希原箱箱规与装箱服务收口

- [NEAT交接](2026-09-27-yuexi-carton-capacities-and-service-stop/neat-handoff.md)：保湿喷雾2.0、焕颜霜3.0、悦颜霜及慕斯油正装/体验装的正式原箱容量、尺寸边界、主分支合入与3466服务停用结果。
- `2026-09-27-yuexi-carton-capacities-and-service-stop/audit-inventory.json`：本轮活跃知识区、历史抽查、记忆和信息架构处置记录。
- 当前箱规与服务状态仍以 `../CURRENT.md`、根本规则和正式数据为准；本归档只保存阶段证据。
