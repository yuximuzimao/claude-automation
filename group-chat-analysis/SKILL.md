# 群聊分析 SKILL.md

## DO FIRST

1. 读 `tasks/todo.md`，确认当前尚未完成事项。
2. 读 `docs/INDEX.md`，只做导航。
3. 涉及当前实现阶段、已验证能力或下一恢复点时，读 `docs/CURRENT.md`。
4. 例行采集、历史漏采和多日调用都从[单日采集](docs/OPERATING-SOP.md#2-单日采集)进入。其它操作先按 `docs/OPERATING-SOP.md` 分类，再读对应 owner。
5. 规则目录见 `docs/rules/README.md`。涉及整体数据流或模块边界时读 `docs/ARCHITECTURE.md`。

## ENTRY MAP

| 文件 | 用途 | 何时读 |
| --- | --- | --- |
| `README.md` | 人类快速理解项目 | 需要项目概览时 |
| `CLAUDE.md` | 稳定目标、安全边界、Session规则 | 每次进入项目 |
| `tasks/todo.md` | 唯一当前待办 | 每次进入项目 |
| `docs/INDEX.md` | 文档/数据导航 | 每次进入项目 |
| `docs/CURRENT.md` | 当前开发阶段与已验证事实 | 继续当前工作时 |
| `docs/HANDOFF.md` | 跨 agent 接续注意事项；不复制当前状态清单 | 跨 agent 接续工作时 |
| `docs/OPERATING-SOP.md` | 唯一任务分类与完整运行 SOP | 采集、恢复、分析、跨项目候选或自动化时 |
| `docs/ARCHITECTURE.md` | 稳定模块边界与数据流 | 设计/实现跨模块功能时 |
| `docs/rules/README.md` | 长期规则 owner 目录 | SOP 已完成分类、需要查看 owner 清单时 |
| `docs/rules/presentation.md` | Silver → QA 展示、置信度、时效性与 QA 级审核契约 | 改知识展示/页面审核粒度时 |
| `schemas/capture-page.schema.json` | 单页原始OCR捕获的数据契约 | 改capture输出/normalize输入时 |
| `schemas/message-record.schema.json` | 单条规范化消息的数据契约 | 改消息结构/存储/去重时 |
| `schemas/batch-state.schema.json` | 可恢复批次状态与页恢复契约 | 改恢复点/批次状态时 |
| `schemas/analysis-work-package.schema.json` | completed batch + 分析起始知识基线的冻结输入契约 | 改 daily 分析起点/恢复时 |
| `schemas/analysis-review-receipt.schema.json` | completed batch、work package 与已审分析产物的发布收据契约 | 改分析发布门禁时 |
| `schemas/analysis-result.schema.json` | immutable analysis release 的结果索引契约 | 改正式分析结果时 |
| `src/README.md` | 代码模块职责与依赖方向 | 开始实现或调整模块时 |
| `src/app/run_capture.py` | 唯一采集 runner。执行参数只读[单日采集 SOP](docs/OPERATING-SOP.md#2-单日采集) | 改采集/恢复 CLI 时 |
| `src/app/inspect_capture_pause.py` | 从本地采集日志汇总断点图像变化 | 按[异常复核](docs/OPERATING-SOP.md#异常时复核末尾)查看暂停凭证时 |
| `src/app/runtime_deadline.py` | 采集与发布共用的截止检查及限时进程组 | 改运行截止或取消边界时 |
| `src/analysis/daily_semantic_delta.py` | 已审语义JSON的来源验证、备份journal与确定性应用 | 单日语义产物应用，不代替模型判断 |
| `src/analysis/reading_batches.py` | 真实release新增QA阅读批、历史及独立已看完 | 本批新增视图与连续日包合批 |
| `src/app/run_analysis.py` | 已审语义产物的正式发布 runner；工单 hash、质量门禁、staging render、immutable release、原子发布、`analyzed` 推进与回滚 | 改分析发布/恢复时 |
| `src/app/serve_analysis.py` | 仅监听 `127.0.0.1` 的阅读页面入口；把“没用 / 存资料库”写入正式 reviewed semantic state | 改页面裁决持久化时 |
| `src/analysis/system_qa_decisions.py` | 独立系统 QA 建议、内容指纹失效与可撤回 override；不写用户已阅 | 改偏自动化归档与判断差异时 |
| `src/analysis/page_builder.py` / `page_renderer.py` | 正式 Gold/页面构建与渲染；运行数据仍来自 `runtime/` | 改页面投影时 |
| `src/app/full_capture.py` | 目标群及日期的采集编排 | 改单日编排时 |
| `src/app/capture-step.swift` | 截图会话、离线 OCR 和单步诊断 | 改桌面/后台执行边界时 |
| `src/capture/SavedFrame.swift` / `src/app/saved_frames.py` | PNG 原子写入、截图收据、工作进程和恢复校验 | 改两阶段采集时 |
| `src/app/open-history.swift` | 核验已点选的群并打开聊天记录窗口 | 改群点选后交接时 |
| `src/app/select-history-date.swift` | history-date 模式内部日期定位 CLI 适配器 | 改日期定位时 |
| `src/capture/ConversationSwitcher.swift` | 已选群头部核验、聊天记录 tooltip 和同名窗口门禁 | 改 QQ 群选择后的核验时 |
| `src/capture/HistoryDateSelector.swift` | 日期筛选、月份导航、日期格计算与双重 OCR 复核 | 改 QQ 日期筛选逻辑时 |
| `src/capture/QQWindowInputGuard.swift` | 开历史、选日期与采集滚动的输入点位保护 | 改点击、滚轮或长图滚动区命中校验时 |
| `src/capture/` | AX/SCK/Vision/变化检测/dhash/raw 写入 | 改 QQ 捕获与滚动时 |
| `src/normalize/page_reconstruct.py` | 单页 bbox→消息/fragment/media unknown | 改几何重建时 |
| `src/normalize/assemble.py` | 同群多页组装与 Schema records | 改跨页组装时 |
| `src/normalize/overlap.py` | 相邻页保守去重与 capture→聊天顺序转换 | 改跨页去重/顺序时 |
| `src/store/batch_state.py` | 单日批次的页状态、完成状态与原子写入 | 改恢复点/状态机时 |
| `src/store/history_day_source.py` | 解析按日期选用的日包及核验消息哈希 | 核对已采日期与分析来源时 |
| `src/store/message_record.py` | message-record 正式运行时校验 | 改消息持久化契约时 |
| `src/store/message_store.py` | canonical messages.jsonl 原子/幂等持久化 | 改消息库时 |
| `src/store/finalize.py` | messages→completed→current 提交/恢复 | 改完成顺序时 |
| `src/inbox/builder.py` | completed batch → current.md | 改分析输入生成时 |
| `tests/README.md` | 验证层级与测试边界 | 写/跑测试时 |

## CORE FLOWS

### 采集
`官方 QQ → 定位目标群和日期 → 留一行滚动 → 保存稳定截图 → 离线 Apple Vision OCR`

分阶段执行走[只采集与离线处理](docs/OPERATING-SOP.md#只采集与离线处理)。

### 规范化与持久化
`候选消息 → 几何重建 → 跨屏组装 → 时间顺序整理 → 本地私密消息存储 → 生成 current.md`

### GPT 分析
`选用日包的 inbox/current.md → CodexPro读取 → GPT筛选/归类/摘要 → runtime/reports/ → 必要时用户确认后再进入其它项目`

## FAILURE PATTERNS

- 不因为 Accessibility 读不到正文就升级到注入、Hook、数据库解密或抓密钥。
- 不把截图/OCR临时结果当永久知识。
- 单句文本相同不足以确定消息身份。屏边组装和去重见[规范化规则](docs/rules/normalization.md#屏边组装与去重)。
- 不把聊天群里的说法直接写进魔兽或其它项目的正式规则。
- 不把实时浮窗、自动回复、输入框回填等 Jev 功能带入本项目。
- 不让 GPT 决定滚动次数、重试策略、去重状态机等确定性控制逻辑。
- 临时截图的路径、离线处理和清理条件见 `docs/rules/storage.md`。

## PATHS

| 路径 | 职责 |
| --- | --- |
| `src/` | 正式代码；模块边界见 `src/README.md` |
| `schemas/` | 版本化数据契约 |
| `docs/rules/` | 跨批次长期规则 |
| `docs/OPERATING-SOP.md` | 项目唯一任务分类与运行 SOP |
| `docs/archive/README.md` | 历史方案及阶段归档索引，按需加载 |
| `tasks/` | 当前待办（只保留 `todo.md`；临时教训不建空壳文件） |
| `tests/` | 确定性逻辑、采集适配器与回归验证 |
| `runtime/` | 私密运行数据；整个目录不进 Git |
| 选用日包的 `inbox/current.md` | 当前分析输入 |
| `runtime/reports/` | GPT分析结果，本地私密 |
| `runtime/experiments/history-one-line/` | 留一行批次；完整日包的选用关系见[存储规则](docs/rules/storage.md#按日期选用日包) |
