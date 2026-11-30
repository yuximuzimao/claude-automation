# CURRENT — 群聊分析

## 采集恢复点

- `wow-infinite-time` 的 10-26 至 10-28 三个日包已逐日完成重建核验，共 1,087 页、7,074 条。阶段背景与验收记录见[连续采集归档](archive/neat/2026-11-29-bounded-history-capture.md)。
- 10-29、10-30 日包均已完成。10-31 的已保存范围为页号 0–275，待核的滚动为页号 276。276 个正式截图包仍在原日包，语义分析未开始。[10-31 断点](../runtime/history-days/2026-10-31/state/batch-state.json) · [追加日包核验](../runtime/diagnostics/before-midnight-20261129/verified-days.json)
- 最近完成语义分析的是 10-21（804 页、5,296 条，已核验页面）。10-22 起的已采日包待分析，见 [Todo](../tasks/todo.md)。本次补采仅涉及这一群，第二群与主增量链独立。

## 最近一次夜间窗口

- 11 月 30 日 00:40 的单次任务已结束，当次新增 103 页，下一次触发为空。页号 276 的修复已通过离线验证，尚待真机续采核验。[窗口结果](../runtime/diagnostics/scheduled-20261130-0040/window.json) · [阶段归档](archive/neat/2026-11-30-capture-continuity.md)

## 正式页面

- 本机入口 `http://127.0.0.1:8765/`，服务启动方式见 [运行 SOP](OPERATING-SOP.md#5-批次分析与跨项目)。正式基线读回为 **402 个 Silver、1082 条 QA**。人工裁决优先于系统判断，页面行为见 [展示规则](rules/presentation.md)。
- 正式 release 为 `ar1-history-20261021-full-0f5ea33eb048b6a226c5`。「本批新增」指向 `reading-20261021`（34 条，待用户阅读）。已读的 10-19、10-20 两批仍可回看。21 日另有 13 条既有知识补证、8 项暂缓和 4 条无限服专题更新，34 个新问答的原文链接全部读回成功。质量检查 0 错误，沿用 1 项历史来源回填提醒。[21 日发布记录](../runtime/analysis-work/batches/history-20261021-full/timings-and-publication.json)。
