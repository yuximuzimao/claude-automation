# 鲸灵售后自动化

项目中文名：鲸灵售后自动化

## Session 启动（必做，按顺序）

1. **读 `SKILL.md`** — 运行时上下文入口，禁止跳过。禁止先 grep / glob / smart_search 再回来读
2. 读 `tasks/todo.md` — 确认当前待办和进度
3. 只有处理真实工单时才运行 `node cli.js list` 获取实时列表；文档、单测和静态审查不得为此主动访问平台
4. 读 `docs/INDEX.md` — 处理规则，按需加载（SKILL.md 的 DO FIRST 会告诉你看什么）

## 规则文档（渐进式，按需加载）

| 文档 | 加载时机 |
|------|---------|
| `docs/INDEX.md` | **每次必读**：错误处理、红线、工单路由、通用规范 |
| `docs/flow-5.1.md` | 工单类型 = 退货退款 |
| `docs/flow-5.2.md` | 工单类型 = 仅退款（未发货） |
| `docs/flow-5.3.md` | 工单类型 = 仅退款（已发货） |
| `docs/flow-5.4.md` | 工单类型 = 普通换货或线下换货，按对应小节分流 |
| `docs/erp-query.md` | 涉及退货核验，需查商品对应表/档案V2 |
| `docs/ops-tech.md` | 技术排查总入口（再按鲸灵、ERP、测试、队列分流） |
| `../docs/reminders.md` | 新增提醒、维护提醒发送或排查未收到提醒时；统一提醒约定的接入入口 |
| `docs/automation-policy.md` | 当前自动执行授权、执行前证明与统计口径 |

> 工单类型确认后只加载对应 flow 文档，不全量加载。

## 进入工作前确认（开工前过一遍，详细规则见 `docs/INDEX.md §1.2`）

- ERP 命令必须 `&&` 串行，禁止 `&` 并行
- 赠品子订单号禁止推算，必须从 `giftSubBizOrderDetailDTO.subBizOrderId` 读取
- 截图只用于上传凭证，禁止截图判断操作结果
- 鲸灵行为操作报错即停（maxRetries=0，域名自动识别）；被动等待（导航）最多重试 1 次（共执行 2 次）。风控信号 → 全局熔断持久化到 `data/circuit-breaker.json`，需人工 `node cli.js reset-circuit`。本条描述现役机制；状态岛迁移须遵守[双设备设计 §12.12](../docs/archive/2026-11-09-status-island-dual-device-design/README.md#1212-c07-停止异常恢复与售后迁移约束2026-12-04) 的原样搬迁、专项检查与已批准适配边界，迁移实施前不改变现有熔断或操作逻辑。
- `data/current-session.json` 只记录最近一次已由真实页面确认成功的鲸灵账号，不能作为当前店铺身份依据。现役 A1 的打开店铺、扫描、重新采集、执行、查看工单都必须通过 `openAccountFlow/readShopName` 读取真实页面确认；禁止因为缓存命中就跳过身份校验。真实页面确认成功后再同步该缓存。
- 安全切换账号必须经过 `openAccountFlow`：清理后 `verified === true` 才能注入；注入必须绑定同一个 `targetId`，随后固定导航售后列表，禁止 `Page.reload` 继承旧工单详情 URL。
- 平台拒绝原因是“工单类型 × 业务分支”的已确认枚举，禁止为了复用而跨分支统一成一个常量。推理说明与平台写入字段必须分层；安全关键分支由 `decision` 提供唯一写入值，执行层禁止被路由参数覆盖，字段缺失时 fail-closed。
- 单元测试中的浏览器、平台读取、提醒和生产缓存写入必须依赖注入；禁止测试直接调用真实 CDP 或写 `data/`。测试前后应核对相关生产状态文件未变化。

## 相关项目

商品匹配核查（`../product-mapping/`）与本项目操作**同一套 ERP 和鲸灵**：

| 我需要参考 | 去哪里找 |
|-----------|---------|
| ERP 对应表/档案V2 操作规范 | `../product-mapping/docs/SOP.md §3.2.2、§3.2.4` |
| el-table Vue state 恢复问题（clearSelection vs DOM click） | `../product-mapping/docs/SOP.md §3.7.4` |
| 多层嵌套 dialog 确定按钮查找（getBoundingClientRect） | `../product-mapping/docs/SOP.md §3.7.4` |
| 对应表图片列 class 动态变化（懒加载处理方式） | `../product-mapping/docs/SOP.md §3.2.3` |

## Git 存档规则

归档、暂存和推送遵循[工作区 Git 规则](../docs/git.md)。暂存按本次明确的文件或差异范围执行，尤其要区分历史未提交改动与本轮变更。

## 代码生效铁律

**修改 `lib/` 下任何决策逻辑文件后，必须执行 `/aftersales-restart` 重启 server**。
原因：server 启动时加载模块到内存，不重启新逻辑不生效。当前定时扫描已恢复，由 `server.js` `scheduleNextScan` → `opQueue scan` 触发，并遵守账号 `scanEnabled`；真实处理入口仍由用户点击“处理工单”或队列操作触发，所有浏览器操作必须经 op-queue 串行。

触发文件清单（任一即触发）：`lib/infer.js` · `lib/constants.js` · `lib/server/pipeline.js` · `lib/server/relogin-session.js` · `lib/jl/*.js` · `lib/jl-session-state.js` · `lib/jl-account-config.js` · `lib/erp/*.js`

## 反馈洞察归档

统计页的洞察由 Claude Code / Codex 手动处理。规则或代码处理完成后，必须调用 `lib/server/data.js` 的 `markFeedbackInsighted(ids)` 给对应反馈写入 `insightedAt`，再读回确认“有具体说明且未洞察”的数量已经减少；禁止删除反馈原文，也不要为了清零后端计数批量标记没有说明的普通反馈。操作命令见 `docs/ops-tech.md §3`。

## 单元测试

| 测试 | 命令 | 何时必跑 |
|------|------|----------|
| 推理回归 | `node test/flow-test.js` | 改 `lib/infer.js` 后 |
| JL 账号/会话/重登 | `node --test test/jl/account-config.test.js test/jl/session-state.test.js test/server/relogin-session.test.js test/server/relogin-session-launcher.test.js` | 改 `lib/jl-account-config.js` / `lib/jl-session-state.js` / `lib/server/relogin-session.js` / `lib/server/routes.js` 后 |
| 全量回归 | `npm test` | 改账号切换、CDP、A1 编排或共享模块后 |

**注意**：`node --test` 不接受目录路径，必须逐文件列出。
