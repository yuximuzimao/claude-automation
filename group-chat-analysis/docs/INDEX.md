# 群聊分析文档索引

用途：只负责导航，不承载全部规则正文。

## 当前状态与整体设计

| 需求 | 入口 |
| --- | --- |
| 当前做到哪里、已验证什么、下一步是什么 | `CURRENT.md` |
| 跨 agent 接续注意事项（不复制当前状态） | `HANDOFF.md` |
| 项目任务分类与完整运行 SOP | `OPERATING-SOP.md` |
| 理解整体模块/data flow | `ARCHITECTURE.md` |
| 当前待办 | `../tasks/todo.md` |

## 永久规则

任务先从 `OPERATING-SOP.md` 分类；`rules/README.md` 只查看规则 owner 目录。

| 主题 | 文档 |
| --- | --- |
| QQ窗口定位、滚动、截图/窗口捕获、Apple Vision OCR | `rules/capture.md` |
| 运行时数据、文件生命周期、GPT稳定分析入口 | `rules/storage.md` |
| OCR结果重建消息、排序、跨屏去重 | `rules/normalization.md` |
| GPT筛选、Silver语义边界、跨项目写入边界 | `rules/analysis.md` |
| Silver → QA 展示、置信度、时效性、QA级审核 | `rules/presentation.md` |
| 权限、隐私、安全禁止路径 | `rules/privacy-and-safety.md` |

## 数据契约

- `../schemas/capture-page.schema.json`：单页窗口级捕获 + Apple Vision OCR 的原始输出；页级元数据与 OCR blocks 分离。
- `../schemas/message-record.schema.json`：Normalize 后的单条规范化消息。
- `../schemas/batch-state.schema.json`：可恢复批次的状态、页恢复位置和每群已完成连续锚点；不包含截图、头像指纹或昵称别名。
- `../schemas/incremental-checkpoint.schema.json`：独立 history runtime 比主运行链更新时，给**下一批** incremental 提供一次性逐群 start-anchor override；绑定 base batch、来源 state/messages hash 与连续 anchor，不允许改写旧 completed batch。
- `../schemas/analysis-work-package.schema.json`：冻结一个 completed batch 的 `current.md` / canonical batch 与分析开始时的 Question Registry、Silver、已阅、dossier 等基线 hash；换会话/中断后仍能明确分析起点。
- `../schemas/analysis-review-receipt.schema.json`：把一个 completed batch、对应 work package 与已完成人工/模型语义审阅的正式分析产物 hash 绑定；draft receipt 不具备发布资格。
- `../schemas/analysis-result.schema.json`：一次正式分析 release 的不可变结果索引、质量门禁、来源血缘与页面/派生产物 hash。

## 代码与测试

- `../src/README.md`：正式代码模块边界、依赖方向与当前门禁。
- `../src/app/run_capture.py`：唯一正式采集入口；固定页数诊断、`--full`、`--incremental`、`--history-date` 单日历史补采及其 `--background` 长跑启动；history-date pending-scroll 恢复也由同一 runner 内部完成。
- `../src/app/manage_incremental_checkpoint.py`：只读已完成独立 runtime，创建/查看下一批 incremental 的一次性逐群 checkpoint；本身不操作 QQ。
- `../src/app/run_analysis.py`：已审分析产物的正式发布入口；校验 batch/current/canonical/artifact hash，质量门禁通过后 staging render → immutable release → 原子 current 指针 → 最后 `mark_analyzed()`；支持幂等恢复和 release 回滚。
- `../src/app/serve_analysis.py`：本机 `127.0.0.1` 阅读入口；CSRF/同源门禁下持久化用户“没用 / 存资料库”裁决，不修改 Silver 事实层。
- `../src/analysis/system_qa_decisions.py`：系统 QA 建议 overlay、指纹失效及独立撤回状态；人工优先。
- `../src/analysis/page_builder.py` / `page_renderer.py`：正式页面构建/渲染 owner；旧 `runtime/analysis-work` 页面脚本不再作为正式代码入口。
- `../src/app/swift_sources.py`：正式 Swift target / Swift 纯测试唯一 source manifest。
- `../src/app/full_capture.py`：两群首次全量与单日补采编排，包含局部恢复与绑定断点的同日起点恢复。
- `../src/app/incremental_capture.py`：两群每日增量、历史窗口刷新与上一 completed anchor 停止。
- `../src/app/capture-step.swift`：桌面截图会话、后台 OCR 与单步 current/scroll/rewind。
- `../src/capture/SavedFrame.swift` / `../src/app/saved_frames.py`：暂存 PNG 及其收据、会话协议和完整性校验。
- `../src/app/open-history.swift`：内部安全打开目标群聊天记录窗口。
- `../src/app/select-history-date.swift`：history-date 模式内部日期定位适配器。
- `../src/capture/ConversationSwitcher.swift`：会话 OCR 定位、目标复核、`聊天记录` tooltip 与历史窗口标题门禁。
- `../src/capture/QQWindowInputGuard.swift`：开历史与选日期共用的鼠标点位保护。
- `../src/capture/`：AX/SCK/Vision、正文区域、滚动和末端检测、视口指纹与捕获文件写入。
- `../src/normalize/page_reconstruct.py`：单页 bbox→视觉行→消息/fragment/media unknown。
- `../src/normalize/assemble.py`：同群连续 capture pages → Schema message records。
- `../src/normalize/overlap.py`：相邻页保守去重与 capture 页方向转换。
- `../src/normalize/incremental.py`：上一 completed anchor 匹配、裁剪与新增消息重编号。
- `../src/store/batch_state.py`：可恢复 batch/state；新 incremental 批次创建时支持已验证的逐群 start-anchor override，进入 incomplete 后 start_anchor 仍不可变。
- `../src/store/incremental_checkpoint.py`：checkpoint 的来源 hash/canonical tail/base-batch 校验与一次性生效 owner。
- `../src/store/message_record.py`：message-record 正式运行时校验。
- `../src/store/message_store.py`：canonical messages.jsonl 原子/幂等持久化。
- `../src/store/finalize.py`：messages→completed→current 提交与恢复。
- `../src/inbox/builder.py`：completed batch 的 current.md builder。
- `../tests/README.md`：验证策略。
- 现役代码入口与实现阶段以 `../src/README.md` 和 `CURRENT.md` 为准。

- [单日候选页准入与接缝测试](../tests/test_frame_admission.py)。

## 运行时私密数据

整个 `../runtime/` 被 Git 忽略，并且默认不出现在项目历史中。

规划路径：

- `runtime/raw/`：普通 full / incremental 的原始 OCR 批次。
- `runtime/messages/`：普通 full / incremental 的规范化消息库。
- `runtime/inbox/current.md`：日常 GPT/CodexPro 唯一默认分析入口。
- `runtime/history-days/YYYY-MM-DD/`：单日历史补采独立 runtime root；各日自带 raw/messages/inbox/state。
- `runtime/reports/`：GPT分析结果。
- `runtime/analysis-work/system-qa-decisions-v1.json` / `system-qa-overrides-v1.json`：系统判断及撤回状态，与人工裁决分离。
- `runtime/experiments/`：私密离线评估脚本、输入指纹、逐条预测及报告；当前实验状态见 CURRENT，不供页面正式裁决读取。
- `runtime/state/`：普通 full / incremental 的采集恢复状态。
- `runtime/diagnostics/`：显式诊断临时产物与当前历史长跑日志；不作为正式数据源。

## 历史

- `archive/README.md`：历史档案索引。
- 历史文档只能用于考古，不得覆盖 CURRENT 或 rules。

## 本批新增与分析辅助入口

- `../src/app/run_capture_window.py`：连续历史日包窗口、起止时刻、日包回执和用时。
- `../src/app/runtime_deadline.py`：采集及发布执行的截止检查与限时进程组。
- `../src/analysis/daily_semantic_delta.py`：已审JSON确定性应用及journal恢复。
- `../src/analysis/reading_batches.py`：release lineage阅读批与独立seen状态。
- `runtime/reading-batches/`：本地阅读批快照、current和seen。
