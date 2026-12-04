# 工作区历史归档

本目录保存工作区级一次性分析、阶段闭合和已退出现役流程的历史材料。当前规则与当前任务不要从这里恢复，应读取实际 `AGENTS.md`、`CLAUDE.md`、各项目 `SKILL.md` / `CURRENT.md` / `tasks/todo.md`。

## 归档索引

- `2026-09-06-agents-skills-instruction-audit/` — 全局 AGENTS / Skills 自主性、批准与完成规则审计；包含最终验证摘要和历史审阅方案。
- `2026-09-13-workbuddy-governance/` — WorkBuddy 记忆、项目入口、Skill 与工作区治理收尾；记录最终架构、清理结果与冷启动验证。
- `2026-10-09-codex-ccswitch-deepseek-harness/` — DeepSeek Harness 与 CC Switch 升级、规则共享、Codex 官方账号/API 切换及 HTTP/HTTPS 连接根因归档；DeepSeek Harness 已于 2026-10-10 卸载，目录仅作历史证据。
- [2026-10-21-mac-reminders/](2026-10-21-mac-reminders/README.md) — 售后系统通知迁移、输入文件对齐小爪工作区、真机接收验证，以及跨项目提醒约定与记忆同步。
- [2026-10-23-codexpro-paged-read/](2026-10-23-codexpro-paged-read/README.md) — 大文件读取参数根因、分段读取修复、7 项回归与用户重启后的实际服务验证；本阶段已结束。
- [2026-11-01-codexpro-0302/](2026-11-01-codexpro-0302/README.md) — 0.30.2 分页补丁兼容、编号区间边界、8 项回归与实机配置核对、快捷启动请求日志，以及本轮 NEAT 审查和售后待办登记。
- [2026-11-06-review-gate-v2-handoff/](2026-11-06-review-gate-v2-handoff/README.md) — Review Gate V2 的阶段交接、三项 Important 修复、63 项回归、独立复审及最终隔离验收；当前操作规则见 `docs/review-gate/README.md`。
- [2026-11-06-review-gate-runtime-boundary/](2026-11-06-review-gate-runtime-boundary/README.md) — Review Gate 触发时点调整：开发阶段免审、首次无人监管运行完整审查、已运行项目只审查影响下一次执行的变更；含实现和回归记录。
- [2026-11-04-agent-autoloop-status-island/](2026-11-04-agent-autoloop-status-island/README.md) — Agent Autoloop 开源分析、共享桌面串行调度、无人监管自动化对抗性审查，以及将 Codex Monitor 扩展为 Status Island 的用户决定、助手建议和下一阶段设计待办。
- [2026-11-05-chatgpt-app-external-chrome/](2026-11-05-chatgpt-app-external-chrome/README.md) — ChatGPT 桌面 App 外部 Chrome Native Messaging 注册、Profile 识别修复，以及 Browser 插件读取/接管/DOM 验证；CUA 备用路径和设置页状态保留为未处理边界。
- [2026-11-06-autoloop-adapter-runtime-design/](2026-11-06-autoloop-adapter-runtime-design/README.md) — Autoloop 适配层与统一桌面调度运行模型的两阶段讨论结论、项目职责边界、队列规则及下一阶段顺序修正。
- [2026-11-09-status-island-dual-device-design/](2026-11-09-status-island-dual-device-design/README.md) — Status Island 双设备部署、登录 / Session 同步与双向 WebSocket 设计；2026-11-26 更新为 Mac mini 单一共享调度器、P/D 双资源锁、严格 FIFO（不跳过队首）、人工插队后发先至及资源授权 / 释放规则；2026-12-02 至 12-04 补充售后入口映射、Mac mini 常驻浏览器、D01–D04 队列控制、B02/B03、C05–C07；停止、异常恢复及售后原样迁移约束见 §12.12。

- [2026-11-11-review-gate-concurrent-scope/](2026-11-11-review-gate-concurrent-scope/README.md) — Review Gate 无关并发范围修复：89 项回归、24 项新增用例、两项独立审查 finding 修复及最终空 findings；保留原农场 blocked 证据，不重置 Work。
- [2026-11-13-scheduling-timezone-standard/](2026-11-13-scheduling-timezone-standard/README.md) — 建立工作区统一定时任务时间规范，复用农场 datetime/zoneinfo 与 next_run_at 读回经验；核验农场现役任务，记录群聊 heartbeat 时区事故与离线边界测试。
- [2026-11-14-review-gate-simplification/](2026-11-14-review-gate-simplification/README.md) — 退役过度复杂的 Work/Claim/Candidate/Delivery 与分包依赖审查体系，保留单次独立只读 Review、文件版本指纹和可选过期检查；最终用户决策、农场接受风险与群聊送审超时实测见 final-policy-and-field-trial.md。
- [2026-11-16-chat-codex-learning-and-system-design.md](2026-11-16-chat-codex-learning-and-system-design.md) — 记录 Chat 与 Codex 的能力差异、教材学习分工，以及需求表达、Prompt / 技术文档编写和系统设计判断之间的关系；不改变现有教材计划。
- [2026-11-20-jinfu-sf-freight-repricing.md](2026-11-20-jinfu-sf-freight-repricing.md) — 锦福仓 1–8 月及 10 月顺丰运费重算，收录逐月价差、报价与计价规则、原账单取数范围及例外。
- [CC 直邮首批核验与次批分日发货](2026-11-27-cc-direct-mail-order-review.md) — 11 月 24–25 日两批的最终核验数量、剔除盒数及次批分日发货安排。
- [黑苹果 CodexPro 公网入口核验](2026-12-03-codexpro-funnel.md) — ngrok 链接误判的纠正、ChatGPT 经 Funnel 的实测、流式响应与两种快捷命令的权限核对。
