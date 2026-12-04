# 群聊分析文档索引

用途：只负责导航，不承载全部规则正文。

## 当前状态与整体设计

| 需求 | 入口 |
| --- | --- |
| 当前做到哪里、已验证什么、下一步是什么 | `CURRENT.md` |
| 跨 agent 接续注意事项（不复制当前状态） | `HANDOFF.md` |
| 任务分类、单日采集与多日串行调用 | `OPERATING-SOP.md` |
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
- `../schemas/analysis-work-package.schema.json`：冻结一个 completed batch 的 `current.md` / canonical batch 与分析开始时的 Question Registry、Silver、已阅、dossier 等基线 hash；换会话/中断后仍能明确分析起点。
- `../schemas/analysis-review-receipt.schema.json`：把一个 completed batch、对应 work package 与已完成人工/模型语义审阅的正式分析产物 hash 绑定；draft receipt 不具备发布资格。
- `../schemas/analysis-result.schema.json`：一次正式分析 release 的不可变结果索引、质量门禁、来源血缘与页面/派生产物 hash。

## 代码与测试

- `../src/README.md`：正式代码模块边界、依赖方向与当前门禁。
- `../src/app/run_capture.py`：采集 runner，使用[单日采集参数](OPERATING-SOP.md#2-单日采集)。
- `../src/app/capture_review.py`：末尾复核工单与提醒接入，操作见[异常时复核末尾](OPERATING-SOP.md#异常时复核末尾)。
- `../src/app/run_analysis.py`：已审分析产物的正式发布入口；校验 batch/current/canonical/artifact hash，质量门禁通过后 staging render → immutable release → 原子 current 指针 → 最后 `mark_analyzed()`；支持幂等恢复和 release 回滚。
- `../src/app/serve_analysis.py`：本机 `127.0.0.1` 阅读入口；CSRF/同源门禁下持久化用户“没用 / 存资料库”裁决，不修改 Silver 事实层。
- `../src/analysis/system_qa_decisions.py`：系统 QA 建议 overlay、指纹失效及独立撤回状态；人工优先。
- `../src/analysis/page_builder.py` / `page_renderer.py`：正式页面构建/渲染 owner；旧 `runtime/analysis-work` 页面脚本不再作为正式代码入口。
- `../src/app/swift_sources.py`：正式 Swift target / Swift 纯测试唯一 source manifest。
- `../src/app/full_capture.py`：单日期及目标群的采集编排。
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
- `../src/store/batch_state.py`：批次状态与页号推进。
- `../src/store/history_day_source.py`：按日期解析已选用的完整日包。
- `../src/store/message_record.py`：message-record 正式运行时校验。
- `../src/store/message_store.py`：canonical messages.jsonl 原子/幂等持久化。
- `../src/store/finalize.py`：messages→completed→current 提交与恢复。
- `../src/inbox/builder.py`：completed batch 的 current.md builder。
- `../tests/README.md`：验证策略。
- 现役代码入口与实现阶段以 `../src/README.md` 和 `CURRENT.md` 为准。

## 运行时私密数据

整个 `../runtime/` 被 Git 忽略，并且默认不出现在项目历史中。

规划路径：

- 留一行运行目录下的 `raw/`：单日 OCR 和截图收据。
- 留一行运行目录下的 `messages/`：规范化消息库。
- 留一行运行目录下的 `inbox/current.md`：选用日包的分析输入。
- `runtime/history-days/YYYY-MM-DD/`：历史日包与[按日期选用日包的登记](rules/storage.md#按日期选用日包)。
- `runtime/reports/`：GPT分析结果。
- `runtime/analysis-work/system-qa-decisions-v1.json` / `system-qa-overrides-v1.json`：系统判断及撤回状态，与人工裁决分离。
- `runtime/experiments/history-one-line/`：[留一行批次](rules/storage.md#留一行批次)的实际运行目录。
- 留一行运行目录下的 `state/`：单日批次状态。
- 留一行运行目录下的 `diagnostics/endpoint-review/`：异常末尾工单、证据与提醒回执。
- `runtime/diagnostics/`：显式诊断临时产物与当前历史长跑日志；不作为正式数据源。

## 历史

- `archive/README.md`：历史档案索引。
- 退役入口及旧策略见档案索引。

## 本批新增与分析辅助入口

- `../src/app/runtime_deadline.py`：采集及发布执行的截止检查与限时进程组。
- `../src/analysis/daily_semantic_delta.py`：已审JSON确定性应用及journal恢复。
- `../src/analysis/reading_batches.py`：release lineage阅读批与独立seen状态。
- `runtime/reading-batches/`：本地阅读批快照、current和seen。
