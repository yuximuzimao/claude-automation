# 群聊分析项目 SOP：任务分类与运行

用途：这是本项目唯一的任务分类与运行 SOP。先判断当前工作属于哪一类，再进入对应 owner；这里不复制 OCR、去重、存储或分析细节。

## 1. 分类表

| 分类 | 定义 | 唯一下一步 |
| --- | --- | --- |
| `DAILY_CAPTURE` | 采集一个目标群的一个完整自然日。例行采集与漏采日期使用同一命令，多日按日期串行调用。 | [单日采集](#2-单日采集) |
| `BOUNDED_DIAGNOSTIC` | 用独立批次验证窗口、OCR、滚动或几何。 | [采集诊断](#4-采集诊断) |
| `CAPTURE_RECOVERY` | incomplete、pending/raw 冲突、视口不确定、completed 后派生物缺失。 | [恢复原则](#6-恢复原则) |
| `NORMALIZATION_CONTRACT` | OCR block 如何重建消息、日期、顺序、fragment、媒体占位或跨页去重。 | `rules/normalization.md`。 |
| `STORAGE_CONTRACT` | batch state、canonical messages、current.md、原子提交或私密数据生命周期。 | `rules/storage.md`。 |
| `ANALYSIS_BATCH` | 对 completed `current.md` 做一次正式分析。 | `rules/analysis.md`。 |
| `ANALYSIS_DESIGN` | 修改分类、价值、可信度、页面、长期追踪、黑话等分析契约。 | 语义边界读 `rules/analysis.md`；Silver→QA 页面展示、置信度与审核粒度读 `rules/presentation.md`。 |
| `PROMOTION` | 把群聊候选交给魔兽或其它项目核验/保存。 | `rules/analysis.md`；用户确认后进入目标项目自己的 SKILL/SOP。 |
| `AUTOMATION` | 定时采集、定时分析、失败告警或无人值守编排。 | 采集走[单日采集](#2-单日采集)及[多日串行调用](#3-多日串行调用)。排期与独立审查遵循工作区的[排期规则](../../docs/scheduling.md)和[独立审查规则](../../docs/review-gate/README.md)。 |
| `PRIVACY_OR_SAFETY` | 权限、QQ 操作范围、模型暴露、Git 私密数据或禁止技术路线。 | `rules/privacy-and-safety.md`。 |
| `ARCHITECTURE_MIGRATION` | 模块边界、Schema owner 或唯一入口需要改变。 | `ARCHITECTURE.md`，单独制定迁移计划。 |

一条请求包含多类工作时先拆开；采集/数据完整性优先于依赖它的分析。分类后不要继续从本 SOP 猜实现细节。

## 2. 单日采集

每次采一个群的一个完整自然日。例行任务选最近一个已结束的自然日，补漏或初次建立历史时传入对应的过往日期。手动和 Dot 等调度执行者都在项目根目录前台调用同一条命令。

| 简称 | QQ 群全名 | `--group-key` |
| --- | --- | --- |
| 时光群 | 魔兽世界无限+时光服玩家群 | `wow-infinite-time` |
| 无限群 | 魔兽世界2无限组队总群 | `wow-infinite-2` |

未指定群的例行采集覆盖两个群。未指定日期时，从[当前日期覆盖](CURRENT.md#日包覆盖和下一补采日期)按群找最早一个尚未完成桌面采集的已结束自然日。首次采集某群时，默认从最近一个已结束的自然日开始。读回该群的选用记录与批次状态，跳过已确认日末、等待处理的日期，按原批次继续已有断点。每次指令默认每群采一天。补采按用户指定的群和日期范围执行。

需要打开历史窗口时，执行 Agent 先用桌面工具点选目标群。Codex 用 `cua.getApp("QQ")` 读取官方 QQ 主窗口的辅助功能树，找到左侧会话列表中唯一对应的群名，再点击该会话行并读回聊天头部。群助手入口则先进入群助手再查找。脚本负责[核验头部全名、打开历史记录和选择日期](rules/capture.md#允许的控制动作)。找不到唯一会话行或脚本报群名不匹配时，停在当前群。已经留有采集页的批次按[恢复原则](#6-恢复原则)继续历史窗，离线处理无需点选。

```bash
python3 -m src.app.run_capture \
  --history-date YYYY-MM-DD \
  --group-key GROUP_KEY \
  --one-line \
  --max-new-pages 1000
```

`--one-line` 是现役采法的必传参数。启动时按上面的完整命令传参。旧多日窗口入口已[退役归档](archive/2026-12-04-retired-capture/README.md)。`--one-line` 只支持前台调用，调度执行者应等待该命令返回。

执行前读回[当前日期覆盖](CURRENT.md#日包覆盖和下一补采日期)和[该群该日的批次状态](rules/storage.md#按日期选用日包)。新日期使用命令默认分配的批次和目录。该群该日若已有未完成的留一行批次，沿用原目录与命令续采。仅有旧采法断点时，从该日期起点新建留一行批次，旧页和断点保留原位。

滚动与落盘按[采集规则](rules/capture.md#滚动)执行。每屏稳定后先保存截图，执行者按下节监控。读到 `DESKTOP_RELEASED` 后立即告诉用户桌面可用，并说明当天是否已采到尾。普通单日命令随后继续处理，最终等待 `DONE ... status=completed` 并读回日包。达到页预算时可以返回 `status=incomplete`，按同一日期和批次续采。

完成核对包括目标群和日期、连续页号、[日末证据](rules/capture.md#停止条件)、日期审计、`pending_capture=null`、同一批次的 messages 和 inbox。按[存储规则](rules/storage.md#按日期选用日包)登记并读回已完成日包。

### 等待进程和接收暂停

每次启动或续采都保留本次进程会话和一份独立的本机日志。将 `capture_log` 设为 `runtime/diagnostics/` 下本次运行的文件，设置 `umask 077` 后用 `2>&1 | tee "$capture_log"` 同时显示和保存输出。使用管道时设置 `pipefail`，保留原命令的退出码。只采集时可沿用带截止时间的执行器及其独立日志。采集后直接进入 OCR 时保留实时输出，以便在进程退出前处理 `DESKTOP_RELEASED`。

Codex 启动后直接等待该进程会话，用 `write_stdin` 的空输入和约 20 秒的等待上限接收输出。进程退出时等待会提前返回。会话仍在运行时，接着等待同一会话。收到用户指令时先处理指令。跳过定时睡眠和反复 `tail` 日志。命令退出后立即处理退出码和终态。若命令输出已重定向，收到退出事件后立即读取该次日志。

### 只采集与离线处理

- 「只采集不处理」在同一单日命令上加 `--capture-only`。窗口定位、日期及工具栏校验仍可使用必要的界面 OCR。滚动异常按[截图恢复规则](rules/capture.md#post-scroll-捕获失败恢复)核对。离线聊天 OCR、分片预览和日包组装全部延后。
- `DESKTOP_RELEASED` 后立即告知用户可使用桌面。`DONE ... status=captured` 表示当日截图已采完、待处理。明确要求只采集时，在这一步停下，等用户授权处理。
- 处理已采完的日期时，用同一单日命令改传 `--process-only`。它要求当天已确认日末，只读取已保存的截图，在后台完成离线 Vision OCR、跨屏组装、去重、日期审核和日包提交。它不启动或操作 QQ。发布到分析页面另走[分析入口](#5-批次分析与跨项目)。

### 异常时复核末尾

**正在采集时，脚本停下并交给大模型复核，大模型只判断当天是否到尾，以及该不该继续翻页。** 本次异常处置期间禁止修改权威单日采集脚本 `src/app/run_capture.py` 及其采集适配器。脚本的开发或修订单独安排。

补载与小幅推进由脚本正常保存并继续。滚轮后位置未能核实，或者连续五次未推进且日末仍因局部动图无法确认时，脚本可能交给模型复核。计数和自动收尾条件见[采集规则](rules/capture.md#停止条件)。

1. 收到退出码 22 和 `CAPTURE_PAUSED` 后，读回这次运行的群、日期、待采页和停止原因。用下面的命令一次汇总本地凭证。它会列出候选滑块位置、正文变化范围、固定日期栏和后续观察差异。用滑块下缘与画面高度对照判断是否贴底。正文按从上到下四等分编号，第四段是底部。滑块候选为空或有多个时，结合正文和现场判断。
2. 同群同日画面显示正文仍在推进、底部补出新内容，或当前可见还有内容可翻时，直接用 `--continue-from PAGE` 原位继续。只判断还要不要翻，跳过逐屏接缝证明、重复比图及回到当天起点。
3. 五次滚轮的凭证都显示正文位置和底部未变，滑块持续在底部，且变化局限于同一处动图时，用 `--finish-at PAGE` 收尾。仅凭一次无变化、单张图的滑块位置或 MAD 数值无法确认到尾。
4. 本地凭证缺失、冲突或不足时，原位只读核对一次 QQ 当前的同群同日画面，再选择继续或收尾。仍无法判断时保留断点并报告。截图和 OCR 的使用范围见[隐私边界](rules/privacy-and-safety.md#模型边界)。

```bash
python3 -m src.app.inspect_capture_pause "$capture_log"
```

复盘分别记下等待工具收到暂停、发起续采和下一屏落盘的时点。比较同一段的等待与判断耗时，避免把工具等候记为模型判断。

确认当天还没到尾时，沿用原批次、原目录及原采集模式，在同一单日命令追加输出中的待采页号。只采集模式示例：

```bash
python3 -m src.app.run_capture \
  --history-date YYYY-MM-DD \
  --group-key GROUP_KEY \
  --one-line --capture-only --max-new-pages 1000 \
  --continue-from PAGE
```

- `--continue-from PAGE`：脚本核验断点与当前群、日期，当前画面已推进时先保存新屏，还在上一屏时直接按正常步长翻页。
- QQ 被向日葵等应用的弹窗夺走前台焦点时，若证据显示还没到尾，由同一条 `--continue-from PAGE` 命令切回目标历史窗口并继续原批次。脚本核验群、日期和窗口，符合条件即恢复翻页。
- `--finish-at PAGE`：确认到尾时，用此参数替换 `--continue-from PAGE`。脚本收尾时保留仍未存下的最后一屏。读回 `status=completed` 或 `status=captured` 后，再进入下一个已授权日期。
- 相同断点再次调用未带续采或收尾参数的命令，会返回同一停止证据。
- 只采集场景在两条命令上都保留 `--capture-only`，截图收尾后等待独立处理。

## 3. 多日串行调用

调度执行者按授权日期从早到晚依次执行[单日命令](#2-单日采集)。同一日期涉及两群时，先时光群，后无限群。启动前按群读回日期选用记录及留一行批次状态，跳过已核验完成的群和日期。每次只启动一个采集进程，等命令返回并核验结果后，再点选下一个群或继续下一日。

用户要求先采完再统一处理时，逐日用 `--capture-only`，每次读回 `status=captured`、连续截图收据和日末证据。下一日仍占用桌面时，进度说明中告知用户。最后一天释放桌面后，先告知用户桌面可用，再逐日用 `--process-only` 生成并登记所有待处理日包。

当日等待复核、中断、失败或返回 incomplete 时停在该日，按[异常复核](#异常时复核末尾)或[恢复原则](#6-恢复原则)处理。允许继续的分片也只续同一天。任务有截止时间时，由调度执行者按授权窗口管理起止和桌面互斥，逐日记录批次、结果及停止原因。

## 4. 采集诊断

采集入口与诊断适配器的验证方式见[测试说明](../tests/README.md)。需要小范围真机取样时，复用单日命令，降低 `--max-new-pages` 并按[存储规则](rules/storage.md#留一行批次)指定独立的 `--runtime-root`。未完成取样只留作诊断。内部 Swift 文件由 runner 编排。

## 5. 批次分析与跨项目

completed 后进入[分析规则](rules/analysis.md)。以[实际选用日包](rules/storage.md#按日期选用日包)的 `inbox/current.md` 为文字输入。报告和页面由主 runtime 保存。跨项目候选须经用户确认再进入目标项目独立核验。

准备工单运行 `python3 -m src.app.run_analysis --capture-runtime <实际选用目录> --batch-id <来源批次ID> --prepare-work`。审阅和发布继续传入同一个目录和批次 ID。发布规则见[批次分析 SOP](rules/analysis.md#批次分析-sop)。

单日 release 成功后，以发布 JSON 返回的 run ID 更新阅读批：

```bash
python3 -m src.analysis.reading_batches --reading-batch-id reading-YYYYMMDD \
  --run-id <run-id> --expected-day YYYY-MM-DD
python3 -m src.app.serve_analysis
```

第二条用于启动本机阅读服务。若 8765 已有该项目服务，在项目根目录只重建阅读页：

```bash
python3 -c 'from pathlib import Path; from src.app.serve_analysis import ReviewApp; ReviewApp(Path.cwd()).rebuild()'
```

从已有服务读回首页与 `/api/reading-batches`。核对 current 指向本日阅读批、新增 QA 数量与冻结基线差集一致，旧批仍可回看。展示口径见 `rules/presentation.md`。

每批留存采集页数、消息数、采集命令墙钟、语义分析起止、发布及阅读页刷新耗时。缺独立计时的阶段只记可由原始时间戳还原的区间，并标明两端事件与中断包含情况。

## 6. 恢复原则

- incomplete 时，以原日期、群和留一行批次重进[单日命令](#2-单日采集)。先读回[批次状态](rules/storage.md#批次状态)。
- 页已完整落盘时先核验原页。滚动已发出且目标页缺失时，由同一个 runner 按[滚动恢复规则](rules/capture.md#post-scroll-捕获失败恢复)尝试从当前现场续采。证据不足或入口无法继续时保留原断点。
- completed 后缺 `current.md` 时，沿用原批次在本机重建，使用现存原始 OCR。分析失败只重试分析。

未完成的运行验收与调度事项见 [Todo](../tasks/todo.md)。
