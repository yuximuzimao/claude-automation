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
- 诊断截图、滚轮前后证据和临时位置探测。

`runtime/` 整体 Git ignore。

## 运行时目录

```text
runtime/
  experiments/history-one-line/YYYY-MM-DD/  # 留一行批次的 raw、messages、inbox、state
  experiments/history-one-line/<group_key>/YYYY-MM-DD/  # 其它群的留一行日包
  history-days/YYYY-MM-DD/                  # 已有历史日包与日期选用记录
  history-days/<group_key>/YYYY-MM-DD/      # 其它群的日期选用记录
  diagnostics/                             # 私密运行日志与故障证据
  reports/                                 # GPT 分析结果
```

各目录由首次运行或登记创建。历史主批次的 `raw/`、`messages/`、`inbox/`、`state/` 仍可按原路径追溯。

## 按日期选用日包

单日批次的 canonical 是该批 `messages/messages.jsonl`。新采日期按[留一行批次](#留一行批次)读回目录与状态。已登记日期用 `src.store.history_day_source.history_day_source(runtime, day, group_key=GROUP_KEY)` 解析。时光群沿用 `runtime/history-days/YYYY-MM-DD/`，其它群在 `history-days/` 下再加一层 `group_key`。没有登记时，读取返回的默认目录前要核对确有已完成日包。直接运行单日命令不会生成选用记录。

完成新日包后，核对群、日期、日末日志、连续原始页、消息和 inbox，再原子保存该群日期目录下的 `selected-source.json`。字段使用 `schema_version: 1`、`date`、`batch_id`、`capture_runtime`（相对主 `runtime/` 的路径）与 `messages_sha256`（对该批 `messages/messages.jsonl` 计算 SHA-256）。写入后用同一解析器读回目录和批次 ID，并确认批次状态中的群与消息哈希匹配。已登记的完整来源和旧目录中的证据按原批次保留。

后续采集检查、分析及阅读批使用相同的选用目录和批次 ID。源状态或消息哈希不一致时先核对现场。

## current.md

该日选用批次的 `inbox/current.md` 只由已完成的 canonical 派生。历史主批次的收件箱仍归其原批次。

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

批次状态使用 `schemas/batch-state.schema.json` 描述，保存到该批运行目录的 `state/batch-state.json`。采集必须区分：

- `incomplete`：采集中断、失败，或截图已采完、等待处理。保留批次恢复位置，正式收件箱在日包提交后生成；
- `completed`：达到本轮停止条件且规范化/去重完成，可以生成 current.md；
- `analyzed`：GPT 已处理 current.md，但不改变已完成消息，也不能用另一组记录改写现有 current.md。

batch-state 当前唯一支持 schema v4：保留 `pending_capture` / 每群 `capture_complete`，并包含 `batch_kind = capture | incremental` 与每群不可变 `start_anchor`。留一行批次使用 `capture`。唯一页提交顺序仍为 **pending intent → capture side effect → durable 页（截图包或 raw OCR）→ record_page**；`record_page()` 只能消费与 group/page 完全匹配的 pending，随后清空 pending 并推进全 batch 的 `next_page_index`。只有所有群都 `capture_complete=true`，才允许整个 batch completed。

恢复语义：
- 只采集到末尾时，批次仍为 `incomplete`，同时 `capture_complete=true`、`pending_capture=null`。保存截图与收据，等待[离线处理](../OPERATING-SOP.md#只采集与离线处理)后登记日包来源；
- `pending current` 且 raw 缺失且没有已保存截图：当前页捕获没有滚动副作用，可以重试同一页；
- pending 对应截图包或 raw 已完整落盘：校验后晋升对应页，不重复 capture；
- Swift 明确以 pre-scroll 专用退出码证明失败发生在发滚轮之前：允许只撤销该 pending，不推进 page_index、不计 NO_CHANGE；
- `pending scroll` 且目标截图包和 raw 均缺失，但没有 pre-scroll 证据：同一 runner 按[滚动恢复规则](capture.md#post-scroll-捕获失败恢复)核对位置；
- 单日重锚定在 `runtime/.../diagnostics/pending-scroll-recovery/` 写临时 probe/replay。截图模式同时保存各探测页实际送入识字的 PNG，滚动判定不确定时保存前后帧。定位成功后清理临时目录，失败保留现场。清 pending 的位置证据见[采集规则](capture.md#post-scroll-捕获失败恢复)；
- 撤销 pending 后 state 仍停在原 `next_page_index`，采集 runner 必须从最后 durable 页重新执行一次真实 scroll/capture，失败目标页重新生成正式 raw 后才能 `record_page()`；任何重锚定证据不足都保持原 pending/incomplete；
- 没有 pending 却出现 `next_page_index` 对应 raw：来源无法证明，必须停止，不得猜测晋升。

无法自动续采时，脚本输出原状态路径、已存页、滚轮证据与 `diagnostics/scroll-pause/` 下的临时截图路径。判断与继续方式见[异常复核](../OPERATING-SOP.md#异常时复核末尾)。保存最后一屏时须先落盘，再一次写入页号、清除 pending 并标记该群采集完成。已落盘的待采页可在相同命令重进时直接提交。

批次页恢复位置按 `capture-page.schema.json` 的 `page_index` 严格递进。同一未完成批次保留原页号、群和批次身份。

状态只保存 batch 标识、状态、时间、pending/页恢复位置和脱敏结构化锚点所需字段；不得保存截图、头像圆圈身份指纹或长期昵称别名。capture-page 的 `dhash512` 是 raw 层短期视口连续性证据，不是成员身份数据。分析失败不得让 completed 消息丢失。

## 生命周期

- 单日采集的每份 `raw/<batch>/<group>/page-NNNNNN.frame/` 内含 `frame.png` 与 `meta.json`。仅采集目标 QQ 历史窗，临时目录权限 0700；PNG 与收据 fsync 后原子改名，按批次、群、页号、尺寸和 SHA-256 读回才能推进 state。桌面结束后本地 Vision 批量生成同名 raw JSON，沿用截图时间。OCR、消息提交或收件箱写入失败时保留截图；提交及收件箱校验成功后删除。下次从原批次重跑即可继续，已转好的页核验后复用。
- 截图模式的滚动判断失败时，同群 raw 目录下的 `scroll-failures/page-NNNNNN-<UUID>/` 单独保存 `before.png`（发滚轮前）和 `after.png`（最后一次采样）。`comparison.json` 为「滚动前至最终帧」和「最后两次采样」各记一组采样 MAD 和逐像素差异。尺寸相同时分别统计整窗及聊天区内 RGBA 发生变化的像素数；尺寸不同则记录原始尺寸和无法逐点比较的原因。日志 `SCROLL_FAILURE_EVIDENCE` 给出不确定滚动的路径，`END_CHECK_EVIDENCE` 给出仅局部动画的原位证据；写入失败会打印 `SCROLL_FAILURE_EVIDENCE_WRITE_FAILED`。恢复与 OCR 只消费正式页。完成消息及收件箱校验后，清理本批诊断 PNG，保留数字记录。
- raw OCR：按 `schemas/capture-page.schema.json` 保存单页 records，至少保留到对应 batch 完成并通过基本验证；后续保留周期可再决定。
- normalized messages：长期本地保留，用于历史复查与分析来源核验。
- current.md：随各自日包保留，可从该批原始 OCR 和 canonical 重建。
- reports：默认本地长期保留，除非用户决定清理。

### 留一行批次

时光群的 `--one-line` 沿用 `history-YYYYMMDD-one-line` 和 `runtime/experiments/history-one-line/YYYY-MM-DD/`。其它群使用 `history-YYYYMMDD-<group_key>-one-line` 和 `runtime/experiments/history-one-line/<group_key>/YYYY-MM-DD/`。分片保留截图、OCR 和 `one-line-preview.json`，续采时复用已核对的 OCR；预览随分片更新。到头并完成日期及提交校验后生成该批的 messages/state/inbox，按共同生命周期清理运行截图。每次组装同步保存待核片段到该群 raw 目录的 `unresolved-fragments.json`。

留一行复测的自选 runtime 须与该群正常的日期目录同级。用原图确认完整的屏底发言，在批次提交前原子持久化至同群 raw 目录的 `confirmed-bottom-edges.json`。凭据绑定相邻两份 OCR 原始页哈希，确保清图后仍可按相同证据重建。

## 原子性

正式实现时，canonical messages、completed 状态和 current.md 必须避免“写了一半就被视为完成”。错误成本以**completed state 绝不能领先于 canonical messages**为最高优先级。

现役提交顺序固定为：
1. 每次 capture 副作用前先把 `pending_capture` 用临时文件 + file `fsync` + 原子 replace + directory `fsync` 持久化；
2. 单页 raw 同样先 `fsync` 临时文件、原子 move、再 `fsync` 目录，成功后才允许 `record_page` 清 pending/推进页号；
3. 完成批次前先校验全部 message records；
4. 用临时文件 + `fsync` + 原子 replace 更新本批的 `messages/messages.jsonl`；同一 batch 重试必须幂等，内容不同则拒绝；
5. canonical messages 已持久化并回读校验后，才允许把 batch state 从 `incomplete` 更新为 `completed`；
6. `current.md` 是可重建派生物，completed 后再原子生成。若崩溃发生在 state completed 与 current.md 之间，正式 runner 先从同批次 durable raw 重新组装并核对 canonical，再写出收件箱；缺少必要 raw 时停止；非空 batch 若发现 state 已 completed 但 canonical messages 缺失/不一致，视为数据损坏并停止，禁止静默补写。

因此允许短暂存在“messages 已落盘但 state 仍 incomplete”的可恢复窗口；禁止非空 batch 出现“state completed 但 messages 尚未可靠落盘”的伪完成。
