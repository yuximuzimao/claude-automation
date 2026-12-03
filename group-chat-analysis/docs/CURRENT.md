# CURRENT — 群聊分析

## 日包覆盖和下一补采日期

以下覆盖快照核对的是 `wow-infinite-time`，统计范围为 2026-09-13 至 2026-11-29。

| 状态 | 日期（含首尾） | 数量 |
| --- | --- | ---: |
| 已采、已分析 | 2026-09-13 至 2026-10-21 | 39 日 |
| 已采、待下次统一分析 | 2026-10-22 至 2026-11-02 | 12 日、4,247 屏、26,804 条 |
| 待补采 | 2026-11-03 至 2026-11-29 | 27 日 |

2026-09-25 至 2026-10-04 的数据在早期补采目录中，已计入历史分析。逐日期核验与各日包路径见[日期清单](../runtime/diagnostics/history-reconcile-20261130-v686dig3/date-coverage.json)。

### 已选用的留一行日包

| 日期 | 选用批次目录，相对项目根 | 页数 | 消息 |
| --- | --- | ---: | ---: |
| 2026-10-31 | `runtime/experiments/history-one-line/2026-10-31-recheck2/` | 236 | 1,288 |
| 2026-11-01 | `runtime/experiments/history-one-line/2026-11-01-rootfix/` | 208 | 1,074 |
| 2026-11-02 | `runtime/experiments/history-one-line/2026-11-02/` | 405 | 2,150 |

三天均已登记按日期选用的来源。验证过程见[阶段归档](archive/neat/2026-11-30-one-line-history-day-validation.md)。

下一待采日期为 **2026-11-03**。2026-12-04 的旧批次保留了前 8 屏，页号 8 仍 pending（第 9 屏）。该日尚无完成的留一行批次。恢复采集走[单日入口](OPERATING-SOP.md#2-单日采集)。[旧批次停点](../runtime/diagnostics/dot-serial-20261204/2026-11-03/window.json)

## 正式页面

- 本机入口 `http://127.0.0.1:8765/`，服务启动方式见 [运行 SOP](OPERATING-SOP.md#5-批次分析与跨项目)。正式基线读回为 **402 个 Silver、1082 条 QA**。人工裁决优先于系统判断，页面行为见 [展示规则](rules/presentation.md)。
- 正式 release 为 `ar1-history-20261021-full-0f5ea33eb048b6a226c5`。「本批新增」指向 `reading-20261021`（34 条，待用户阅读）。已读的 10-19、10-20 两批仍可回看。21 日另有 13 条既有知识补证、8 项暂缓和 4 条无限服专题更新，34 个新问答的原文链接全部读回成功。质量检查 0 错误，沿用 1 项历史来源回填提醒。[21 日发布记录](../runtime/analysis-work/batches/history-20261021-full/timings-and-publication.json)。
