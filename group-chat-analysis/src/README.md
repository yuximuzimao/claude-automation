# 正式代码模块边界

本文件只定义现役代码职责，避免实验代码与正式实现混在一起。

## 当前正式模块

```text
src/
  app/          # 唯一 Python runner + 内部 Swift 适配器
  capture/      # QQ窗口准备、日期定位、SCK捕获、Vision OCR、变化检测、raw写入
  normalize/    # 单页消息重建、fragment保留、跨页保守去重/顺序转换
  store/        # message-record、canonical messages、batch/state、finalize
  inbox/        # completed/analyzed batch → current.md
  analysis/     # Silver/已阅/dossier/质量门禁/正式页面与 release 契约
```

当前已有：

- `app/run_capture.py`：采集 runner，推进页状态和 pending，编排截图、离线 OCR、组装与提交。执行参数见[单日采集](../docs/OPERATING-SOP.md#2-单日采集)。
- `app/swift_sources.py`：所有正式 Swift target 与 Swift 纯测试共用的唯一 source manifest；生产编译和测试不得各自手写依赖列表。
- `app/full_capture.py`：安排新日包开窗和日期定位、同批重进、桌面释放与批次完成。
- `app/pending_scroll_recovery.py`：比对连续两张恢复探测图与已存页的正文重叠及纵向位置；仅有 OCR 的批次匹配 dHash 和同位置正文。PNG 由采集 Python 环境的 Pillow 在本机读取。
- `app/select-history-date.swift`：`run_capture --history-date` 的内部日期定位适配器；需要时先安全打开目标群历史窗口，再应用日期筛选并 OCR 双重复核，不维护第二套采集状态机。
- `capture/SavedFrame.swift` 与 `app/saved_frames.py`：截图和收据一并持久化，桌面释放后离线生成原有 raw OCR。
- `app/capture-step.swift`：单日采集的常驻截图会话及离线识字入口，也支持内部单步 current/scroll/rewind capture；不维护恢复状态。rewind 复用正常滚动稳定门禁，只把滚轮方向改为较新方向，probe 结果只供 Python 重锚定验证。
- `app/capture_review.py`：绑定待采页的异常复核证据和裁决、提醒去重与回执。运行方式见[异常末尾复核](../docs/OPERATING-SOP.md#异常时复核末尾)。
- `app/open-history.swift`：安全打开指定群的聊天记录窗口；只调用经过视觉/位置/标题多重门禁的切群适配器。
- `capture/ConversationSwitcher.swift`：主 QQ 左侧会话 OCR 唯一定位 → 选中后头部复核 → `聊天记录` tooltip 精确确认 → 历史窗口标题精确匹配；任一门禁失败即停止。
- `capture/QQWindowInputGuard.swift`：开历史、选日期与滚轮的点位保护；滚轮核对实际接收鼠标的窗口，长图无文字时加验 QQ 滚动区。
- `capture/WindowPreparation.swift`：唯一同标题 AXWindow，设置/读回几何，再等待唯一同标题 SCK frame 稳定；无鼠标拖窗 fallback。
- `capture/VisionTextRecognizer.swift`：唯一底层 Vision OCR owner；统一识别语言、候选抽取和 `.down` 180° bbox 映射。会话切换、日期选择、正文采集各自保留自己的业务门禁，不再各写一套 `VNRecognizeTextRequest`。
- `capture/HistoryDateSelector.swift`：日期筛选适配器。筛选按钮/日期字段/收起按钮使用窗口相对固定位置；月份箭头从 OCR 月份标题动态定位；日期格按目标年月计算行列；选中后必须同时 OCR 验证筛选字段和聊天区日期。
- `capture/QQHistoryCapture.swift` / `ChangeDetector.swift`：窗口级 SCK、共享 Vision OCR、正文安全滚轮、有限 MAD 稳定门禁；MAD 仅容忍 `<=3px` SCK 尺寸漂移。
- `capture/VisualFingerprint.swift`：`dhash512` 视口连续性门禁，当前阈值 20；只用于发滚轮前确认仍停留在上一 durable raw 对应视口。
- `capture/CaptureModels.swift` / `RawPageWriter.swift`：capture-page v2 数据结构与 raw 原子写入。
- `normalize/page_reconstruct.py`：正文区、视觉行、消息头/正文、页边缘 fragment、system、媒体 OCR unknown 降级；原始单页上→下新→旧，完整候选输出旧→新。
- `normalize/assemble.py` / `overlap.py`：按同群连续页号组装。现役屏边发言的处理见[规范化规则](../docs/rules/normalization.md#屏边组装与去重)。
- `store/message_record.py`：从正式 Schema 读取字段/枚举/const 真值并校验。
- `store/message_store.py`：canonical `messages.jsonl` 的 fsync + 原子 replace、同 batch 幂等重试与冲突拒绝。
- `store/batch_state.py`：批次状态写入 owner，校验 pending、群和页号，原子推进已落盘页的恢复位置。
- `store/history_day_source.py`：解析[按日期选用的日包](../docs/rules/storage.md#按日期选用日包)和历史默认目录。
- `store/finalize.py`：按 `messages durable → state completed → current.md` 提交。
- `inbox/builder.py`：只从 completed/analyzed 的 canonical records 生成 current.md，非法或不一致输入不得覆盖旧文件。
- `app/run_analysis.py`：**正式分析发布 runner**。语义审阅仍由模型/人工完成，但发布状态机完全确定性：review receipt 精确绑定 completed batch、`current.md`、canonical batch 和分析产物 hash；随后质量门禁 → staging render → immutable release → 原子 current 指针 → 最后 `mark_analyzed()`。失败只留 run manifest，不碰 canonical；重复执行幂等；发布指针已切但状态写失败可向前恢复；历史 release 可显式回滚。
- `analysis/analysis_release.py`：review receipt / release hash、原子 JSON、release current 指针与回滚完整性门禁。
- `analysis/page_builder.py` / `page_renderer.py`：正式 Gold/阅读页面构建 owner；Silver 事实层保持不变，页面可 overlay QA 展示投影。
- `analysis/knowledge_display_projection.py`：Silver→QA 展示投影的正式校验/overlay owner；负责 QA id、置信度、生命周期、时间节点、semantic fingerprint 与全 Silver 覆盖门禁。
- `analysis/review_decision_store.py`：Silver 级用户“没用 / 存资料库”持久写入逻辑；只允许正式 queue Silver，写 reviewed semantic decisions/state，不修改 Silver 事实层。
- `analysis/display_review_decision_store.py`：QA 级用户裁决 owner；独立保存 `discard / knowledge / archive`，拒绝 `time_bound → knowledge`，并按 QA semantic fingerprint 过滤 stale 决策。
- `app/serve_analysis.py`：仅监听 `127.0.0.1` 的正式本机阅读入口；同源 + CSRF 门禁同时持久化 Silver 级与 QA 级裁决。

待验收事项见 [Todo](../tasks/todo.md)。

## 依赖方向

目标依赖方向：

`app → capture → normalize → store → inbox`

app 只负责编排；底层模块通过明确数据结构传递，不允许：

- capture 调用 GPT；
- normalize 操作 QQ；
- store 判断消息价值；
- inbox 修改 canonical messages；
- 任一模块直接写魔兽或其它项目。

## 运行边界

启动、跨日编排与断点处理见[运行 SOP](../docs/OPERATING-SOP.md)。Swift 适配器不维护批次状态。原始消息的组装契约见[规范化规则](../docs/rules/normalization.md)，页提交及批次原子性见[存储规则](../docs/rules/storage.md)。

- `analysis/system_qa_decisions.py`：只校验/投影模型给出的QA去向，按内容指纹失效，人工优先；独立撤回不写用户已阅。

- `app/runtime_deadline.py`：采集和发布共用的运行截止检查与限时进程组。
- `analysis/daily_semantic_delta.py`：模型JSON的来源与完整性校验、应用journal；不会自行分类。
- `analysis/reading_batches.py`：真实release新增QA批次、历史与已看完状态，与人工裁决独立。
