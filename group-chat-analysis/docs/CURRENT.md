# CURRENT — 群聊分析

## 采集恢复点

- `wow-infinite-time` 的 10-26 至 10-28 三个日包已逐日完成重建核验，共 1,087 页、7,074 条。阶段背景与验收记录见[连续采集归档](archive/neat/2026-11-29-bounded-history-capture.md)。
- 扫描前追加完成 10-29（419 页、2,729 条）和 10-30（417 页、2,809 条），均已重建核验并清图。23:58:45 按时释放桌面。10-31 已存页号 0–172，下一页为 173，保留 pending scroll 和 173 张截图。夜间任务从该批次接续。[追加日包核验](../runtime/diagnostics/before-midnight-20261129/verified-days.json) · [每日日耗时](../runtime/diagnostics/before-midnight-20261129/每日用时.md)
- 最近完成语义分析的是 10-21（804 页、5,296 条，已核验页面）。10-22 起的已采日包待分析，见 [Todo](../tasks/todo.md)。本次补采仅涉及这一群，第二群与主增量链独立。

## 已预约的一次性采集

- 上海时间 **2026-11-30 00:40 至 03:10**，任务 `11-30-00-40` 已读回为 ACTIVE、本机项目 `/Users/chat/claude`、`gpt-6.2-sol / high`。窗口在 03:09:50 硬截止，跳过已验证日包，只采集和本机整理。[排期读回](../runtime/diagnostics/scheduled-20261130-0040/schedule-readback.json)。运行后在同目录查看 `window.json` 和 `每日用时.md`。

## 正式页面

- 本机入口 `http://127.0.0.1:8765/`，服务启动方式见 [运行 SOP](OPERATING-SOP.md#5-批次分析与跨项目)。正式基线读回为 **402 个 Silver、1082 条 QA**。人工裁决优先于系统判断，页面行为见 [展示规则](rules/presentation.md)。
- 正式 release 为 `ar1-history-20261021-full-0f5ea33eb048b6a226c5`。「本批新增」指向 `reading-20261021`（34 条，待用户阅读）。已读的 10-19、10-20 两批仍可回看。21 日另有 13 条既有知识补证、8 项暂缓和 4 条无限服专题更新，34 个新问答的原文链接全部读回成功。质量检查 0 错误，沿用 1 项历史来源回填提醒。[21 日发布记录](../runtime/analysis-work/batches/history-20261021-full/timings-and-publication.json)。
