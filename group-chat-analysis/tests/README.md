# 测试策略

项目测试分三层，不能混成“一个全量测试脚本”。

## 1. 纯确定性单元测试

可用合成/脱敏 fixture，覆盖：

- Swift `capture-step` / `open-history` / `select-history-date` typecheck、正文区/MAD/dhash/Schema 纯函数回归；
- 窗口准备复用：实时几何一致跳过写入/布局等待，变化则设置并读回；读取/写入/等待/读回/SCK 失败立即传播，复用路径不绕过 SCK（注入依赖，不操作 QQ）；
- 安全切群纯门禁：左侧会话唯一候选、目标头部复核、`聊天记录` tooltip 精确确认；
- 日期筛选纯逻辑：目标日期合法性、Sunday-first 日历行列、跨月偏移；Swift 日期选择器必须 typecheck；
- bbox 视觉行/消息/fragment 重建与媒体 OCR unknown 降级；
- 时间文本解析；
- 相邻屏最长连续重叠；
- OCR轻微差异下的受控锚点匹配；
- 不同真实重复消息不能被误删；
- 保守发送者匹配：相似昵称不归并、一侧昵称缺失不破坏性去重；
- `message_type` / `timestamp_text` 兼容性与两条最小重叠强锚点；
- capture 页“新→旧”到最终消息“旧→新”的方向转换；
- batch-state v4：`pending_capture`、每群 `capture_complete`、`batch_kind/start_anchor`、旧 schema 拒绝、页恢复点、状态转换和连续锚点门禁；
- 唯一 runner 的 pending/raw reconcile、stray raw 拒绝、普通 full/incremental 的 pending scroll 硬停，以及 history-date 自动 rewind→双 durable 连续重锚定→逐页 replay→清 pending→重读失败页的故障注入；history-date CLI 的稳定默认 batch/runtime/页预算、目标日期 finalization 审计，以及 background 仍复用正式 runner/后台 PID 检查；
- incremental：连续 anchor 停止/裁剪、重复 anchor 取最早匹配、双群新 batch 重开历史窗口、分片续跑不重开、0/1 新消息、历史边界先于 anchor 硬停、completed 本地重建；
- canonical messages 原子/幂等提交与 messages→completed→current 崩溃恢复；
- current.md 构建顺序；
- message-record 校验与 Schema 结构真值同步。

这类测试应该可重复、无需启动 QQ。

默认单日采法的候选准入、对重复/局部位移的拒绝、崩溃前后页槽以及清图后的接缝审计见 `test_frame_admission.py`。留一行对照的边缘组装、精确去重、分片预览和五次日末确认见 `test_assemble.py`、`test_runtime_runner.py`。画面关系的反例见 `test_pending_scroll_recovery.py`。Swift 纯测试入口可用 `--replay-endpoint <已存截图包> <失败图对目录> <确认帧PNG>` 离线核对真实的末端或范围扩展。

单日采集循环的离线故障注入见 `test_inline_scroll_recovery.py`。通过正式入口模拟截图进程状态码、离线识字和滚轮，核对基准消息库及收件箱、旧截图进程关闭、新进程重读、同页恢复上限、末端连续计数和失败现场保留。

截图重定位的合成反例见 `test_pending_scroll_recovery.py`，覆盖上下偏移、相邻页共有正文、反向和跳页、重复画面、空白及局部相同内容。真实图对与留一页接续验证保存在本机诊断目录，入口见 CURRENT。

截图模式的故障注入见 `test_saved_frames.py`，覆盖旧 raw 与新截图混用、截图提交后中断、离线 OCR 提交后重跑、校验和损坏、孤立截图及同 runtime 互斥。

## 2. 本地采集适配器测试

只在用户当前 Mac/QQ 环境运行，验证：

- 正确识别 QQ/目标群；
- 聊天区定位；
- AX 设置/读回后 SCK 窗口几何真正稳定；
- 窗口级捕获（不使用整屏裁剪 fallback）；
- `dhash512` 同视口/异视口距离校准，滚动前连续性门禁；
- 滚轮只影响消息区；
- 图像变化检测、“变化后回到 baseline”拒绝及 `<=3px` SCK 尺寸漂移；
- Vision OCR；
- 不发生任何聊天写操作；
- 日期筛选连续跨日期/跨月切换后，筛选字段和聊天区日期都能由 OCR 精确复核，任一次失败即停。

这不是 CI 真值；QQ UI 更新后要按实时环境重新验证。

## 3. 端到端 dry-run

用一个目标群的小范围历史：

`capture → normalize → store → current.md`

成功标准至少包括：

- 只从唯一 `run_capture.py` 入口推进 state；
- 没有其它应用/其它群内容；
- 消息方向正确；
- 相邻屏重复消除；
- 同文真实重复不被错误吞掉；
- 中断时保持 incomplete，pending/raw 语义可确定恢复或明确停止；
- completed 才生成 current.md，缺失 current 可纯本地重建且不触碰 QQ；
- analyzed 不覆盖已完成消息；
- runtime 文件确实不被 Git 跟踪。

GPT分析属于后续独立验收，不用“摘要看起来不错”代替采集完整性验证。

## 4. 分析质量门禁（只读；不触碰 QQ）

- `python3 -m unittest tests.test_analysis_quality tests.test_analysis_cluster_proposals tests.test_source_anchor_apply tests.test_atomic_claim_queue -v`：coverage 状态、孤儿引用、外部证据、缺失原文锚点、重复 ID、来源审核后精确多段引用、语义错误 quarantine、原子命题 work-lane 路由、聚类提案不吞旧知识和非链式合并等合成回归。
- `python3 -m src.analysis.quality --report runtime/analysis-work/data-quality-baseline-v1.json`：全量结构/来源校验和输入 hash；只含 `PASS_WITH_WARNINGS` 不能当作已具备正式发布资格。
- `python3 -m src.analysis.source_anchor_backfill`：只为历史缺锚点卡生成 canonical 原文候选；必须经过语义复核后才能写 verified overlay。
- `python3 -m src.analysis.atomic_claim_queue`：把全部未完成候选按 high-anchor / medium-review / direct-retrieval / semantic-rebuild 分流；旧 Topic Card 仅作 hint。
- `python3 -m src.analysis.cluster_proposals`：对未 full 且未被 semantic quarantine 的候选做相似度召回和保守聚类提案，同时用历史人工 Silver 做非独立校准；**不更新 Silver/Gold/已阅**。
- `tests/test_question_registry_store.py`：stable current registry 的 bootstrap/幂等、单调新增、旧 question/claim 不可丢失/换簇、canonical question revision history、stale previous hash 门禁。
- `tests/test_analysis_runner.py`：work package 起点 hash、receipt 防篡改、质量/渲染失败隔离、immutable release、原子发布、重复执行、发布后状态写失败恢复及 rollback。
- `tests/test_incremental_checkpoint.py` + `tests/test_incremental_capture.py`：独立 history runtime → 下一批逐群 checkpoint 的来源 hash/canonical tail/base-batch 门禁、一次性失效、两群不同 anchor 混合裁剪，以及 checkpoint 损坏时 **QQ UI 零触碰**。
- `tests/test_review_decision_store.py` + `tests/test_analysis_review_server.py`：只允许正式 queue Silver 的用户裁决持久化、幂等/改判、历史 card-only 决策保留，以及 localhost/CSRF/Origin 门禁。
- 正式自动合并仍必须另外通过独立留出集的语义 precision/recall、错误合并、混合卡 full 误判、动态信息失真等验收；见 `docs/ANALYSIS-DATA-QUALITY-SOP.md`。


- `test_system_qa_decisions.py`：系统指纹失效、重复/时效校验、撤回独立持久化、旧页指纹拒绝及真实renderer JavaScript人工优先契约。

- `test_reading_batches.py`：真实lineage新增差集、三日完整切换、旧批留存、seen独立与父Silver冻结上下文。
- `test_capture_window.py`：窗口起止、跳过已完成日期、局部恢复、单页配置约束及售后避让；与阅读批试验共同覆盖已登记独立日包的补采跳过、来源哈希与阅读血缘。
- `test_runtime_deadline.py`：时钟回拨、子孙进程组截止保留 pending、过期发布拒绝。
