# CURRENT — 群聊分析

## 日包覆盖和下一补采日期

以下覆盖快照核对的是 `wow-infinite-time`，统计范围为 2026-09-13 至 2026-12-03。

| 状态 | 日期（含首尾） | 数量 |
| --- | --- | ---: |
| 已采、已分析 | 2026-09-13 至 2026-10-21 | 39 日 |
| 已采、待下次统一分析 | 2026-10-22 至 2026-12-03 | 43 日、11,093 屏、63,769 条 |

2026-09-25 至 2026-10-04 的数据在早期补采目录中，已计入历史分析。11 月 30 日核验的日包路径见[当日覆盖快照](../runtime/diagnostics/history-reconcile-20261130-v686dig3/date-coverage.json)。

### 已选用的留一行日包

| 日期 | 选用批次目录，相对项目根 | 页数 | 消息 |
| --- | --- | ---: | ---: |
| 2026-10-31 | `runtime/experiments/history-one-line/2026-10-31-recheck2/` | 236 | 1,288 |
| 2026-11-01 | `runtime/experiments/history-one-line/2026-11-01-rootfix/` | 208 | 1,074 |
| 2026-11-02 | `runtime/experiments/history-one-line/2026-11-02/` | 405 | 2,150 |
| 2026-11-03 | `runtime/experiments/history-one-line/2026-11-03/` | 392 | 2,192 |
| 2026-11-04 | `runtime/experiments/history-one-line/2026-11-04/` | 394 | 2,152 |
| 2026-11-05 | `runtime/experiments/history-one-line/2026-11-05/` | 386 | 2,083 |
| 2026-11-06 | `runtime/experiments/history-one-line/2026-11-06/` | 266 | 1,419 |
| 2026-11-07 | `runtime/experiments/history-one-line/2026-11-07/` | 294 | 1,645 |
| 2026-11-08 | `runtime/experiments/history-one-line/2026-11-08/` | 207 | 1,046 |
| 2026-11-09 | `runtime/experiments/history-one-line/2026-11-09/` | 206 | 1,148 |
| 2026-11-10 | `runtime/experiments/history-one-line/2026-11-10/` | 279 | 1,514 |
| 2026-11-11 | `runtime/experiments/history-one-line/2026-11-11/` | 187 | 990 |
| 2026-11-12 | `runtime/experiments/history-one-line/2026-11-12/` | 128 | 632 |
| 2026-11-13 | `runtime/experiments/history-one-line/2026-11-13/` | 145 | 788 |
| 2026-11-14 | `runtime/experiments/history-one-line/2026-11-14/` | 117 | 638 |
| 2026-11-15 | `runtime/experiments/history-one-line/2026-11-15/` | 130 | 627 |
| 2026-11-16 | `runtime/experiments/history-one-line/2026-11-16/` | 256 | 1,514 |
| 2026-11-17 | `runtime/experiments/history-one-line/2026-11-17/` | 210 | 1,164 |
| 2026-11-18 | `runtime/experiments/history-one-line/2026-11-18/` | 229 | 1,250 |
| 2026-11-19 | `runtime/experiments/history-one-line/2026-11-19/` | 180 | 1,012 |
| 2026-11-20 | `runtime/experiments/history-one-line/2026-11-20/` | 218 | 1,175 |
| 2026-11-21 | `runtime/experiments/history-one-line/2026-11-21/` | 173 | 934 |
| 2026-11-22 | `runtime/experiments/history-one-line/2026-11-22/` | 148 | 783 |
| 2026-11-23 | `runtime/experiments/history-one-line/2026-11-23/` | 351 | 1,958 |
| 2026-11-24 | `runtime/experiments/history-one-line/2026-11-24/` | 319 | 1,727 |
| 2026-11-25 | `runtime/experiments/history-one-line/2026-11-25/` | 398 | 2,198 |
| 2026-11-26 | `runtime/experiments/history-one-line/2026-11-26/` | 184 | 999 |
| 2026-11-27 | `runtime/experiments/history-one-line/2026-11-27/` | 214 | 1,146 |
| 2026-11-28 | `runtime/experiments/history-one-line/2026-11-28/` | 125 | 606 |
| 2026-11-29 | `runtime/experiments/history-one-line/2026-11-29/` | 68 | 308 |
| 2026-11-30 | `runtime/experiments/history-one-line/2026-11-30/` | 157 | 832 |
| 2026-12-01 | `runtime/experiments/history-one-line/2026-12-01/` | 186 | 983 |
| 2026-12-02 | `runtime/experiments/history-one-line/2026-12-02/` | 186 | 921 |
| 2026-12-03 | `runtime/experiments/history-one-line/2026-12-03/` | 113 | 581 |

上述日包均已登记按日期选用的来源。2026-11-19 至 2026-12-03 的 15 日先完成截图采集，再完成离线 OCR、组装和来源验收。正式日包已准备好，待用户统一安排分析和页面发布。[本轮归档](archive/neat/2026-12-04-staged-capture-and-history-packages.md)

时光群下一待采日期为 **2026-12-04**，按完整自然日采集。[单日入口](OPERATING-SOP.md#2-单日采集)

### 无限群

2026-09-13 至 2026-09-17 已确认日末，共保存 3,580 屏。2026-09-18 已续采收尾并核验 2,260 份截图收据，其中包含较早续采时重读的画面。2026-09-19 和 2026-09-20 均已确认日末，分别核验 791 和 708 份截图收据。这八天均只完成截图采集，待独立处理。下一待采日期为 **2026-09-21**。

当前权威入口为[单日采集](OPERATING-SOP.md#2-单日采集)。2026-12-05 的验收范围与真机结果见[归档](archive/neat/2026-12-05-dual-group-and-loading-progress.md)。

## 正式页面

- 本机入口 `http://127.0.0.1:8765/`，服务启动方式见 [运行 SOP](OPERATING-SOP.md#5-批次分析与跨项目)。正式基线读回为 **402 个 Silver、1082 条 QA**。人工裁决优先于系统判断，页面行为见 [展示规则](rules/presentation.md)。
- 正式 release 为 `ar1-history-20261021-full-0f5ea33eb048b6a226c5`。「本批新增」指向 `reading-20261021`（34 条，待用户阅读）。已读的 10-19、10-20 两批仍可回看。21 日另有 13 条既有知识补证、8 项暂缓和 4 条无限服专题更新，34 个新问答的原文链接全部读回成功。质量检查 0 错误，沿用 1 项历史来源回填提醒。[21 日发布记录](../runtime/analysis-work/batches/history-20261021-full/timings-and-publication.json)。
