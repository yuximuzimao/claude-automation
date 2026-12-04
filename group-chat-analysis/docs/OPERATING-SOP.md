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

用户在群聊分析中说「开始采集」或「开始补采」且未指定日期时，从[当前日期覆盖](CURRENT.md#日包覆盖和下一补采日期)找最早一个尚未完成桌面采集的日期，并读回该日的选用记录与批次状态。已确认日末、等待处理的日期跳过，已有采集中断点的日期继续原批次。覆盖连续到统计末日时，从紧接的自然日继续查找。每次指令默认只采一天。

```bash
python3 -m src.app.run_capture \
  --history-date YYYY-MM-DD \
  --group-key wow-infinite-time \
  --one-line \
  --max-new-pages 1000
```

`--one-line` 是现役采法的必传参数。启动时按上面的完整命令传参。旧多日窗口入口已[退役归档](archive/2026-12-04-retired-capture/README.md)。`--one-line` 只支持前台调用，调度执行者应等待该命令返回。

执行前读回[当前日期覆盖](CURRENT.md#日包覆盖和下一补采日期)和[该日批次状态](rules/storage.md#按日期选用日包)。新日期使用命令默认分配的批次和目录。该日若已有未完成的留一行批次，沿用原目录与命令续采。仅有旧采法断点时，从该日期起点新建留一行批次，旧页和断点保留原位。

滚动与落盘按[采集规则](rules/capture.md#滚动)执行。每屏稳定后先保存截图。监控命令输出，读到 `DESKTOP_RELEASED` 后立即告诉用户桌面可用，并说明当天是否已采到尾。请在等待 OCR 和组装结果前先发这条消息。普通单日命令随后继续处理，最终等待 `DONE ... status=completed` 并读回日包。达到页预算时可以返回 `status=incomplete`，按同一日期和批次续采。

完成核对包括目标群和日期、连续页号、[日末证据](rules/capture.md#停止条件)、日期审计、`pending_capture=null`、同一批次的 messages 和 inbox。按[存储规则](rules/storage.md#按日期选用日包)登记并读回已完成日包。

### 只采集与离线处理

- 「只采集不处理」在同一单日命令上加 `--capture-only`。窗口定位、日期及工具栏校验仍可使用必要的界面 OCR。滚动异常按[截图恢复规则](rules/capture.md#post-scroll-捕获失败恢复)核对。离线聊天 OCR、分片预览和日包组装全部延后。
- `DESKTOP_RELEASED` 后立即告知用户可使用桌面。`DONE ... status=captured` 表示当日截图已采完、待处理。明确要求只采集时，在这一步停下，等用户授权处理。
- 处理已采完的日期时，用同一单日命令改传 `--process-only`。它要求当天已确认日末，只读取已保存的截图，在后台完成离线 Vision OCR、跨屏组装、去重、日期审核和日包提交。它不启动或操作 QQ。发布到分析页面另走[分析入口](#5-批次分析与跨项目)。

### 异常时复核末尾

采集命令返回 22 并输出 `AWAITING_CAPTURE_REVIEW` 时，启动命令的 Agent 读回该行的 `request` 文件及其中列出的本地证据。先核对目标群、日期、已保存页和当前断点。比较滚轮前后和原位采样中的滑块、正文分段与位置。模型或人工只判断是否到尾，提交一句具体依据。截图和 OCR 的使用范围见[隐私边界](rules/privacy-and-safety.md#模型边界)。

从项目根再次执行同一单日命令，并附上实际工单 ID、判断和理由：

```bash
python3 -m src.app.run_capture \
  --history-date YYYY-MM-DD \
  --group-key wow-infinite-time \
  --one-line --max-new-pages 1000 \
  --endpoint-review-id REVIEW_ID \
  --endpoint-verdict VERDICT \
  --endpoint-reason '可核对的观察依据'
```

- `end`：有证据表明已到当天末尾。脚本校验工单与原图，按已存页收尾。只采集任务提交这一裁决时保留 `--capture-only`，收尾后仍待离线处理。
- `continue`：证据表明后面仍有可采内容。脚本优先核验并提交已出现的新屏，否则先确认或找回最后已存页，再同向读下一屏。位置仍无法确认时保留工单，改用 `uncertain` 交人工。
- `uncertain`：证据不足。脚本保留断点，调用[工作区 Mac 提醒入口](../../docs/reminders.md)，每个待采页只提交一次。再次进入时继续使用原工单。提醒结果为 `verified` 时已有回执，`unverified`、`failed` 或 `sending` 时查看回执排查。

没有裁决的重进只会返回待复核工单。手动和 Dot 都使用同一协议。Agent 提交后等待命令返回，按日包完成检查验收。

## 3. 多日串行调用

调度执行者按授权日期从早到晚依次执行[单日命令](#2-单日采集)。启动前读回日期选用记录及留一行批次状态，跳过已核验完成的日期。每次只启动一个采集进程，等命令返回并核验该日完成再启动下一日。

用户要求先采完再统一处理时，逐日用 `--capture-only`，每次读回 `status=captured`、连续截图收据和日末证据。下一日仍占用桌面时，进度说明中告知用户。最后一天释放桌面后，先告知用户桌面可用，再逐日用 `--process-only` 生成并登记所有待处理日包。

当日等待复核、中断、失败或返回 incomplete 时停在该日，按[末尾复核](#异常时复核末尾)或[恢复原则](#6-恢复原则)处理。允许继续的分片也只续同一天。任务有截止时间时，由调度执行者按授权窗口管理起止和桌面互斥，逐日记录批次、结果及停止原因。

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
- 页已完整落盘时先核验原页。滚动已发出且目标页缺失时，由同一个 runner 按[滚动恢复规则](rules/capture.md#post-scroll-捕获失败恢复)找回原位置。位置不明或重读失败时保留原断点并停止。
- completed 后缺 `current.md` 时，沿用原批次在本机重建，使用现存原始 OCR。分析失败只重试分析。

未完成的运行验收与调度事项见 [Todo](../tasks/todo.md)。
