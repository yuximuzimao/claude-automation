# 存储规则

## 数据等级

### 版本化数据
允许进入 Git：
- 代码；
- Schema；
- 规则；
- 测试fixture（必须人工脱敏/合成）；
- 架构与项目文档。

### 私密运行数据
只允许进入 `runtime/`：
- 群聊原文；
- 群昵称；
- OCR原始结果；
- bbox/confidence；
- 采集锚点；
- 当前分析输入；
- GPT分析报告；
- 诊断截图。

`runtime/` 整体 Git ignore。

## 运行时目录

```text
runtime/
  raw/          # 普通 full / incremental 的 OCR 原始结构化结果
  messages/     # 普通 full / incremental 的规范化消息库
  inbox/        # 普通批次 GPT 待分析输入
    current.md  # 日常分析唯一默认入口
  history-days/ # 单日历史补采；每个 YYYY-MM-DD 子目录都是独立 runtime root
  reports/      # GPT分析结果
  state/        # 普通 full / incremental 的恢复点与完成状态
  diagnostics/  # 临时诊断；常规运行不得长期保留
```

目录可在程序首次运行时创建，不需要通过占位文件进入 Git。

## canonical source

日常 full / incremental 的本地 canonical source 是 `runtime/messages/messages.jsonl`。

单日历史补采每个自然日使用独立 runtime root，默认 canonical 为 `runtime/history-days/YYYY-MM-DD/messages/messages.jsonl`。按日期登记独立批次后，该日从选中的来源读取。后续总历史分析从各日的 completed 来源构建输入。

`runtime/inbox/current.md` 和各 history-day 下的 `inbox/current.md` 都是 completed canonical 的派生物，不反向修改 messages。

### 按日期选用日包

已核验的独立留一行批次可通过 `runtime/history-days/YYYY-MM-DD/selected-source.json` 登记为该日唯一来源。登记前读回目标群、日期、日末证据、连续原始页和消息及收件箱。登记只指向原目录，绑定日期、批次 ID、相对 runtime 路径与消息文件 SHA-256。旧批次和独立源文件保留原位。

选用后连续补采按该目录核验完成状态；下次分析和阅读批使用同一个来源及批次 ID。来源或消息变动时停下复核。日常增量锚点另走其原有接棒流程。

## current.md

`runtime/inbox/current.md` 必须只由 **completed capture batch** 生成。

包含本批全部待分析文字，不能先让 GPT 自己从 raw/OCR碎片里猜消息结构。

建议保留：
- batch_id；
- 抓取时间；
- 群标识；
- 本批消息数；
- 大致时间范围；
- 按群、按时间排序后的正文；
- 可见昵称/稳定本地成员标识。

默认不保留 QQ号等不必要账号标识。

## 批次状态

批次状态使用 `schemas/batch-state.schema.json` 描述，正式运行时保存到 `runtime/state/`。采集必须区分：

- `incomplete`：中途中断/失败，保留批次下一页恢复位置和各群最近页，不得生成正式 current.md；
- `completed`：达到本轮停止条件且规范化/去重完成，可以生成 current.md；
- `analyzed`：GPT 已处理 current.md，但不改变已完成消息，也不能用另一组记录改写现有 current.md。

batch-state 当前唯一支持 schema v4：保留 `pending_capture` / 每群 `capture_complete`，并包含 `batch_kind = capture | incremental` 与每群不可变 `start_anchor`。现存 runtime state 已全部升级为 v4，因此运行时不再保留 v2/v3 自动迁移兼容层；遇到旧 schema 直接拒绝，由人工确认数据来源后处理。唯一页提交顺序仍为 **pending intent → capture side effect → durable 页（截图包或 raw OCR）→ record_page**；`record_page()` 只能消费与 group/page 完全匹配的 pending，随后清空 pending 并推进全 batch 的 `next_page_index`。只有所有群都 `capture_complete=true`，才允许整个 batch completed。

恢复语义：
- `pending current` 且 raw 缺失且没有已保存截图：当前页捕获没有滚动副作用，可以重试同一页；
- pending 对应截图包或 raw 已完整落盘：校验后晋升对应页，不重复 capture；
- Swift 明确以 pre-scroll 专用退出码证明失败发生在发滚轮之前：允许只撤销该 pending，不推进 page_index、不计 NO_CHANGE；
- `pending scroll` 且目标截图包和 raw 均缺失，但没有 pre-scroll 证据：普通 full/incremental 必须保留 incomplete 并停止；history-date 进入同一 runner 内的自动重锚定，不直接消费该 pending；
- history-date 重锚定在 `runtime/.../diagnostics/pending-scroll-recovery/` 写临时 probe/replay。截图模式同时保存各探测页实际送入识字的 PNG，滚动判定不确定时保存前后帧。定位成功后清理临时目录，失败则保留现场至下次同批恢复。探测不推进页号。只有连续两张 probe 唯一匹配连续 durable 页，并逐页回放、最终 current probe 全部重新匹配至最后 durable 页后，才允许 `abort_pending_capture()` 撤销原 pending；
- 撤销 pending 后 state 仍停在原 `next_page_index`，普通 runner 必须从最后 durable 页重新执行一次真实 scroll/capture，失败目标页重新生成正式 raw 后才能 `record_page()`；任何重锚定证据不足都保持原 pending/incomplete；
- 没有 pending 却出现 `next_page_index` 对应 raw：来源无法证明，必须停止，不得猜测晋升。

批次页恢复位置按 `capture-page.schema.json` 的全局 `page_index` 严格递进，不能跳页、重复记录或用新 batch 覆盖未完成 batch；群级保存该群最近页、不可变 `start_anchor` 与最新 completed anchor。incremental batch 开始时 `start_anchor` 默认从上一 completed 尾部复制，整个 batch 生命周期内不得变化；只有本轮 completed 时才允许更新 `last_completed_anchor`。

唯一允许覆盖“下一批 start_anchor 来源”的路径是 `incremental-checkpoint-v1`：它用于独立 history runtime 已经推进到比主运行链更新边界的场景，**绝不修改旧 completed state**。checkpoint 必须绑定当前上一 main completed `batch_id`，逐群保存来源 runtime、来源 batch、来源 state/messages SHA-256 和连续 anchor；正式 incremental 在任何 QQ UI 动作前重新读取并验证来源仍 completed、anchor 等于来源 state 的 `last_completed_anchor` 且等于来源 canonical messages 尾部。只有新 incremental state 尚未创建时才能把通过验证的指定群 anchor 作为 `start_anchor` override；其他群仍从上一 main completed 尾部复制。若来源被改、群集合不匹配或同一 incomplete batch 尝试更换 override，立即停止；若 main batch 已前进，旧 checkpoint 视为已消费/过期并忽略。

状态只保存 batch 标识、状态、时间、pending/页恢复位置和脱敏结构化锚点所需字段；不得保存截图、头像圆圈身份指纹或长期昵称别名。capture-page 的 `dhash512` 是 raw 层短期视口连续性证据，不是成员身份数据。分析失败不得让 completed 消息丢失。

## 生命周期

- 全量及单日的每份 `raw/<batch>/<group>/page-NNNNNN.frame/` 内含 `frame.png` 与 `meta.json`。仅采集目标 QQ 历史窗，临时目录权限 0700；PNG 与收据 fsync 后原子改名，按批次、群、页号、尺寸和 SHA-256 读回才能推进 state。桌面结束后本地 Vision 批量生成同名 raw JSON，沿用截图时间。OCR、消息提交或收件箱写入失败时保留截图；提交及收件箱校验成功后删除。下次从原批次重跑即可继续，已转好的页核验后复用。
- 默认单日采法的滚动候选写入同群原始目录下的 `.scroll-candidates/`。该处不参与页枚举、pending 晋升或正式整理。接缝证明绑定前后两份图片的 SHA-256、页号、请求步长、测得位移及全宽重叠 RGBA 比较结果。候选与证明共同原子晋升后才允许 `record_page`。清理 PNG 前，按页在同群 `seams/page-NNNNNN.json` 留下已绑定的数字凭据；窗口会核验其身份、哈希及相邻凭据的连接。历史批次的旧页可读，不为其追补未取得的接缝证据。
- 截图模式的滚动判断失败时，同群 raw 目录下的 `scroll-failures/page-NNNNNN-<UUID>/` 单独保存 `before.png`（发滚轮前）和 `after.png`（最后一次采样）。`comparison.json` 为「滚动前至最终帧」和「最后两次采样」各记一组采样 MAD 和逐像素差异。尺寸相同时分别统计整窗及聊天区内 RGBA 发生变化的像素数；尺寸不同则记录原始尺寸和无法逐点比较的原因。日志 `SCROLL_FAILURE_EVIDENCE` 给出路径，写入失败会打印 `SCROLL_FAILURE_EVIDENCE_WRITE_FAILED`。恢复与 OCR 只消费正式页。完成消息及收件箱校验后，清理本批诊断 PNG，保留数字记录。
- raw OCR：按 `schemas/capture-page.schema.json` 保存单页 records，至少保留到对应 batch 完成并通过基本验证；后续保留周期可再决定。
- normalized messages：长期本地保留，作为增量锚点与历史复查依据。
- current.md：可覆盖为下一 completed batch，但上一批消息仍在 messages 中。
- reports：默认本地长期保留，除非用户决定清理。

### 留一行对照

`--one-line` 使用独立批次 `history-YYYYMMDD-one-line` 与私密目录 `runtime/experiments/history-one-line/YYYY-MM-DD/`。稳定的新截图及收据原子落盘后才推进页号。默认采法的逐页像素接缝凭据仅属于默认采法。分片保留截图、OCR 和 `one-line-preview.json`，续采时复用已核对的 OCR；预览随分片更新。到头并完成日期及提交校验后生成该批的 messages/state/inbox，按共同生命周期清理运行截图。每次组装同步保存待核片段到该群 raw 目录的 `unresolved-fragments.json`。

留一行复测的自选 runtime 须位于 `runtime/experiments/history-one-line/` 下。用原图确认完整的屏底发言，在批次提交前原子持久化至同群 raw 目录的 `confirmed-bottom-edges.json`。凭据绑定相邻两份 OCR 原始页哈希，确保清图后仍可按相同证据重建。

## 原子性

正式实现时，canonical messages、completed 状态和 current.md 必须避免“写了一半就被视为完成”。错误成本以**completed state 绝不能领先于 canonical messages**为最高优先级。

现役提交顺序固定为：
1. 每次 capture 副作用前先把 `pending_capture` 用临时文件 + file `fsync` + 原子 replace + directory `fsync` 持久化；
2. 单页 raw 同样先 `fsync` 临时文件、原子 move、再 `fsync` 目录，成功后才允许 `record_page` 清 pending/推进页号；
3. 完成批次前先校验全部 message records；
4. 用临时文件 + `fsync` + 原子 replace 更新 `runtime/messages/messages.jsonl`；同一 batch 重试必须幂等，内容不同则拒绝；
5. canonical messages 已持久化并回读校验后，才允许把 batch state 从 `incomplete` 更新为 `completed`；**唯一例外是合法的 0 新消息 incremental batch**：它不写重复旧 anchor records，completed 证据由 durable raw + `start_anchor` 命中 + 原子 state 提供；
6. `current.md` 是可重建派生物，completed 后再原子生成。若崩溃发生在 state completed 与 current.md 之间，正式 runner 先从同批次 durable raw 重新组装并核对 canonical，再写出收件箱（含合法的空 incremental batch）；缺少必要 raw 时停止；非空 batch 若发现 state 已 completed 但 canonical messages 缺失/不一致，视为数据损坏并停止，禁止静默补写。

因此允许短暂存在“messages 已落盘但 state 仍 incomplete”的可恢复窗口；禁止非空 batch 出现“state completed 但 messages 尚未可靠落盘”的伪完成。
