# 群聊分析项目 SOP：任务分类与运行

用途：这是本项目唯一的任务分类与运行 SOP。先判断当前工作属于哪一类，再进入对应 owner；这里不复制 OCR、去重、存储或分析细节。

## 1. 分类表

| 分类 | 定义 | 唯一下一步 |
| --- | --- | --- |
| `ROUTINE_INCREMENTAL` | 从上一 completed anchor 之后采集新增消息。 | `rules/capture.md` + `rules/storage.md`；正式入口 `python3 -m src.app.run_capture --incremental --batch-id <id>`。 |
| `FIRST_FULL_CAPTURE` | 建立普通全量基线，按配置串行采集全部目标群到 QQ 历史边界。 | `rules/capture.md` + `rules/storage.md`；正式入口 `python3 -m src.app.run_capture --full --batch-id <id>`。 |
| `HISTORY_DAY_BACKFILL` | 对一个目标群补采某个自然日的完整可见历史。 | `rules/capture.md` + `rules/storage.md`；只用 `run_capture --history-date`，见下文。 |
| `HISTORY_ONE_LINE_EVALUATION` | 独立验证留一行采法，支持分片和整日真机对照。 | [留一行对照](#留一行对照)，按需进入采集、规范化与存储规则。 |
| `BOUNDED_DIAGNOSTIC` | 固定少量页验证窗口、OCR、滚动或几何，不建立正式全量/增量语义。 | `rules/capture.md` + `tests/README.md`。 |
| `CAPTURE_RECOVERY` | incomplete、pending/raw 冲突、视口不确定、completed 后派生物缺失。 | `rules/storage.md`；涉及 QQ 视口再读 `rules/capture.md`。 |
| `NORMALIZATION_CONTRACT` | OCR block 如何重建消息、日期、顺序、fragment、媒体占位或跨页去重。 | `rules/normalization.md`。 |
| `STORAGE_CONTRACT` | batch state、canonical messages、current.md、原子提交或私密数据生命周期。 | `rules/storage.md`。 |
| `ANALYSIS_BATCH` | 对 completed `current.md` 做一次正式分析。 | `rules/analysis.md`。 |
| `ANALYSIS_DESIGN` | 修改分类、价值、可信度、页面、长期追踪、黑话等分析契约。 | 语义边界读 `rules/analysis.md`；Silver→QA 页面展示、置信度与审核粒度读 `rules/presentation.md`。 |
| `PROMOTION` | 把群聊候选交给魔兽或其它项目核验/保存。 | `rules/analysis.md`；用户确认后进入目标项目自己的 SKILL/SOP。 |
| `AUTOMATION` | 定时采集、定时分析、失败告警或无人值守编排。 | 先读 `rules/capture.md` 和 `rules/storage.md`；排期及首次无人监管独立审查遵循工作区的[排期规则](../../docs/scheduling.md)及[独立审查规则](../../docs/review-gate/README.md)。 |
| `PRIVACY_OR_SAFETY` | 权限、QQ 操作范围、模型暴露、Git 私密数据或禁止技术路线。 | `rules/privacy-and-safety.md`。 |
| `ARCHITECTURE_MIGRATION` | 模块边界、Schema owner 或唯一入口需要改变。 | `ARCHITECTURE.md`，单独制定迁移计划。 |

一条请求包含多类工作时先拆开；采集/数据完整性优先于依赖它的分析。分类后不要继续从本 SOP 猜实现细节。

## 2. 唯一正式采集入口

所有正式采集都从：

```bash
python3 -m src.app.run_capture ...
```

进入。`capture-step.swift`、`open-history.swift`、`select-history-date.swift` 都只是该入口内部调用的适配器，不维护第二套 batch/state 流程。

普通 `--full` / `--incremental` 默认每轮最多新增 20 页；达到预算只在本页已 durable、`pending_capture=null` 的安全点返回 incomplete。继续时使用同一 batch id。

## 3. 单日历史补采

按日补采时，从 [CURRENT](CURRENT.md#日包覆盖和下一补采日期) 的首个待补日期顺序推进。已选用独立来源的日期按[存储规则](rules/storage.md#按日期选用日包)读回。单日命令为：

```bash
python3 -m src.app.run_capture \
  --history-date YYYY-MM-DD \
  --group-key wow-infinite-time
```

需要像长跑 check 一样启动后立即返回时，加 `--background`。它只负责 detached 启动同一个正式 runner，不建立第二套采集逻辑；启动器检查已登记的后台 PID。同一批次有独占锁，多日任务统一由下面的单个窗口入口串行运行。

`--history-date` 自带以下约束：

1. 自动进入单群 full-capture 语义，不需要另外写 `--full`；
2. 默认 batch id 为 `history-YYYYMMDD-full`；
3. 默认 runtime 为 `runtime/history-days/YYYY-MM-DD/`，和日常增量/首次全量分开；
4. 默认允许单次新增最多 1000 页，适合受监督的整日长跑；每一页仍严格执行 pending → 翻页 → 截图与收据落盘 → record_page，任何安全门禁失败立即停；
5. 第一页前由内部日期适配器安全打开/抬起目标历史窗口，选择目标日期，并同时 OCR 验证筛选字段和聊天区日期；
6. 已有正式页时优先在当前视口恢复；局部证据不足时，限时窗口可按下节的条件从同日第 0 页重新核对；
7. 以连续五次独立 `NO_CHANGE` 确认 QQ 当天当前可取的历史边界；
8. finalization 前必须确认 canonical 中已恢复出的 `message_date` / 绝对时间没有落到目标日期之外，否则拒绝 completed。

看到 `DESKTOP_RELEASED` 后可以立即使用桌面。此时原命令继续在后台按页识字、重建消息并生成 current.md，结束标志是 `DONE ... status=completed`。分片停止时 state 仍为 incomplete，原批次续跑。若只需验证少量页，用固定页数诊断的 `--defer-ocr` 参数走同一条截图路径，并指定独立 runtime。

一天是否完整不要求第一条必须恰好 `00:00`、最后一条必须恰好 `23:59`；当天凌晨或午夜附近本来可能没有发言。完整的机器证据是：目标日期选择已验证、页状态连续、连续五次 `NO_CHANGE`、finalization 日期审计通过、state 为 completed 且 `pending_capture=null`。

补历史时按日期逐日推进；每一天都只由日期定位、durable raw、五次 `NO_CHANGE` 和 finalization 日期审计共同确定完成状态。

### 留一行对照

前台运行 `python3 -m src.app.run_capture --history-date YYYY-MM-DD --group-key wow-infinite-time --one-line`。每次默认最多采 20 页；验证整日时可加 `--max-new-pages 1000`，达到页数预算后用同一命令续采。同一日期复测可用 `--runtime-root runtime/experiments/history-one-line/YYYY-MM-DD-recheck` 指定新的独立目录。批次身份及文件位置见[存储规则](rules/storage.md#留一行对照)。

达到预算时释放桌面，逐屏识字并更新预览，状态保持 incomplete。真正到头后须经过本节的五次边界确认和日期审计，再用该批的原始页、消息库与待核片段检查普通发言是否完整。完成核验的独立批次可按[存储规则](rules/storage.md#按日期选用日包)登记为该日来源。翻页与残片处理分别见[采集规则](rules/capture.md#滚动)和[规范化规则](rules/normalization.md#留一行对照)。

### 连续日期与限时运行

在项目根目录运行单个窗口控制器。下例中的占位参数由当次授权替换。`--after` 是已验证的基线日，`--through` 最晚取运行时当地昨天。`--not-before` 与 `--until` 传入带时区的完整日期时间。

```bash
/usr/bin/caffeinate -di python3 -u -m src.app.run_capture_window \
  --after <基线日> --through <最后允许日> \
  --not-before <起点ISO时间> --until <截止ISO时间> \
  --log-dir runtime/diagnostics/<本次窗口>
```

控制器从基线后的第一天核对磁盘状态，跳过已校验日包，保持一次只有一个日期操作 QQ。输出在指定目录的 `window.json`、`attempts.jsonl`、各次命令日志与 `每日用时.md`。PNG 已清、消息及收件箱核验通过才计入完成；截止前 45 秒停开新段。子进程继承 `GCA_DEADLINE_UTC`，外层独立计时器在截止时终止它的进程组。售后占用桌面或连续 120 秒无页号、OCR 或命令进展时退出，负责本次任务的 Agent 立即读日志与实时队列。

异常恢复沿用第 6 节。确认原因解除后，用同一参数和日志目录继续。对有充分图对证据的模糊滚动，可按[采集规则](rules/capture.md#post-scroll-捕获失败恢复)生成只缩短滚动距离的临时配置，给窗口命令追加 `--repair-page <历史日期> <当前pending页号> <配置路径>`。已知开窗错误会先只读核对群及接收窗口，确认已恢复时最多重新进入一次。对有滚动断点的失败，若故障前帧与已存页原位相符、末两帧正文静止且前后帧有唯一向历史方向的正文位移，窗口可自动用半步长试读一次；失败即交监督者诊断。所有短步调整只用于锁内再次核实的缺失页，一页后回到默认配置；同一窗口拒绝重复尝试同一页的同一步长。若该次短步确认只扩展了范围或未移动，记录零新增，交还正常步长继续该页；这次短步不计入日界确认。定时运行还需按工作区排期规则核验实际触发时间、模型和思考深度。

窗口以子进程的类型化结果分流。退出码 21 专指覆盖关系尚未证明。符合现有短步证据时可先尝试短步；仍不能找回且日期起点、末页和同一 scroll 断点均可验证时，至多再启动一次 `run_capture --history-date <日期> --group-key <群> --reacquire-date-origin <pending页号>`。控制器在发出该请求前持久化尝试标记；在原时限内逐页复核已存前缀才可续采。此方式只重新定位到同一天，不越过缺口采下一天。权限、错误日期、窗口身份、售后占用、磁盘异常或截止沿用各自的停止边界。

## 4. 日常增量

新批次运行：

```bash
python3 -m src.app.run_capture --incremental --batch-id <batch_id>
```

每个新 incremental batch 必须重新安全打开目标群历史窗口刷新 QQ 快照；已有 durable 页的同一未完成 batch 恢复时不重开。命中上一 completed 的连续 `start_anchor` 后停止并只提交 anchor 之后的新消息。

如果某一群经过**独立 history-date 补采**已经拥有比主运行链更新、且已 completed 的可靠尾部 anchor，禁止手改旧 main batch。先执行 `python3 -m src.app.manage_incremental_checkpoint --source-runtime <独立runtime> --group-key <group>` 创建一次性 checkpoint。它必须与当前上一 main completed batch id 精确绑定，并在下一批 incremental 开始前复核来源 state/messages hash、completed anchor 与 canonical tail；任一不一致都在打开 QQ 前硬停。checkpoint 只覆盖指定群的新 batch `start_anchor`，其他群仍沿用上一 main completed anchor；新批次一旦创建，start_anchor 继续按原规则不可变。上一 main batch 已变化时旧 checkpoint 自动失效。

输出 `status=incomplete` 时继续同一命令；输出 `status=completed` 后 canonical messages、state 和 `runtime/inbox/current.md` 才可进入分析。

## 5. 批次分析与跨项目

completed 后进入 `rules/analysis.md`。日常分析只读 `runtime/inbox/current.md`，不从 raw OCR 重猜消息；报告/页面保存到 `runtime/reports/`。群聊内容只生成跨项目候选，用户确认后再进入目标项目独立核验。

分析已经拆成“语义生产”和“确定性发布”两层。语义判断仍由 GPT/Codex 按 analysis owner 完成，任何相似度/召回 proposal 都不能自动晋升；确定性状态机统一从 `python3 -m src.app.run_analysis` 进入。一个 completed batch 先用 `--prepare-work` 冻结 `current.md + canonical + 当前 Question Registry/Silver/已阅/dossier` 起点 hash，语义审阅完成后用 `--prepare-review` 生成 draft receipt 并由审阅者显式改成 `reviewed_analysis_ready`，最后才允许正式发布。发布顺序固定为质量门禁 → staging render → immutable release → 原子 current 指针 → `mark_analyzed()`；任一步失败都不得重新采集或提前推进 analyzed。

单日历史包用同一发布入口 `python3 -m src.app.run_analysis --capture-runtime <实际选用目录> --batch-id <来源批次ID> --prepare-work`。默认日包分别用 `runtime/history-days/YYYY-MM-DD` 和 `history-YYYYMMDD-full`；已选择独立来源时，按 [CURRENT](CURRENT.md#留一行对照) 指向的实际目录和其中 state 的批次 ID。后续 `--prepare-review` 与正式发布均带相同来源。知识产物、工单和 release 仍在主 runtime，日包和主增量各自保留消息库。工单绑定实际来源与输入 hash。成功以质量门禁、immutable release 和该来源的 analyzed 状态为准；失败保留 completed 源数据。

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

- incomplete：继续原 batch，不删除 runtime、不另起 batch 猜测恢复。
- `pending current + raw 缺失`：可重试当前页，因为没有滚动副作用。
- pending 对应截图包或 raw 已 durable：校验后晋升，不重复捕获。
- 明确的 pre-scroll rejection：允许清 pending 后重试。
- `pending scroll + 截图包及 raw 均缺失`：普通 full/incremental 仍停止且不再次滚动。history-date 由同一 runner 进入自动 `CAPTURE_RECOVERY`，不把故障现场屏直接当目标页。
- history-date `CAPTURE_RECOVERY`：运行中收到滚动位置不确定信号或启动时读到该断点，均由当前命令自动回退找回连续两页，逐页回放至最后已存页，从该位置重新读取失败页。PNG 正文存在整体位移时的定位依据、只含 OCR 的批次及停止条件见[采集规则](rules/capture.md#post-scroll-捕获失败恢复)。
- 任一 probe 无法形成唯一连续锚点、回放页不匹配、窗口/滚动门禁失败或 OCR 无法形成足够证据时，保持 incomplete 并停止；不得用“当前看起来像下一屏”、单条 OCR、单次 dHash 或时间文本猜测晋升。
- completed 但 `current.md` 缺失：原模式重跑，必须纯本地重建，不触碰 QQ。
- 分析失败：只重跑分析，不修改 completed canonical，不重新采集。

## 7. 当前仍未自动化

- 每日新增消息的语义生产编排仍需在真实 incremental batch 上继续验证：Atomic Claim → stable Question Registry assignment/bootstrap → Silver routing/authoring/publication → dossier `silent_support / visible_update` → reviewed receipt；确定性发布 runner、正式结果结构、页面裁决持久化已经建立；
- 每日无人值守调度。

这些只以 `tasks/todo.md` 作为未完成事项真源。
