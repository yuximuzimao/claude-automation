# Status Island 归档索引

这里保存已经完成或被后续实现取代的阶段材料，不作为当前执行清单。

当前开发规则以 [INDEX.md](../INDEX.md) 为准，长期方向见 [FUTURE.md](../FUTURE.md)，未完成事项见 [tasks/todo.md](../../tasks/todo.md)。

| 日期 | 主题 | 状态 |
|---|---|---|
| 2026-06-01 | [macos-productization](./2026-06-01-macos-productization/implementation-plan.md) | `.app`、LaunchAgent 与刷新运行时已实现 |
| 2026-06-01 | [project-display-names](./2026-06-01-project-display-names/implementation-plan.md) | 项目自有中文名与聚合归因已实现 |
| 2026-06-29 | [macos-blur-window](./2026-06-29-macos-blur-window/implementation-plan.md) | 已被当前 Tk + AppKit 稳定实现吸收 |
| 2026-06-29 | [monitor-capsule-hover](./2026-06-29-monitor-capsule-hover/design.md) | 胶囊与项目弹层已实现，旧配色方案已废弃 |
| 2026-07-10 | [UI、归因与窗口口径](./2026-07-10-ui-attribution-and-window-consistency.md) | UI、长会话归因与滚动 30 天口径阶段记录 |
| 2026-07-17 | [invalid-early-project-candidate](./2026-07-17-invalid-early-project-candidate/design.md) | 无效早期任务名不再阻断真实项目归因 |
| 2026-07-22 | [按轮次归属与 neat 收尾](./2026-07-22-turn-attribution-and-neat-summary.md) | 主目录/CodexPro 工作流按真实项目操作归属，neat 只纠正弱归属 |
| 2026-11-06 | [Autoloop 适配层与桌面调度运行模型](../../../docs/archive/2026-11-06-autoloop-adapter-runtime-design/README.md) | 第 1、2 阶段架构讨论已确认；第 3 阶段任务入口映射待讨论 |
| 2026-11-09 至 12-04 | [Status Island 双设备部署与通信恢复设计](../../../docs/archive/2026-11-09-status-island-dual-device-design/README.md) | 双设备职责、登录 / Session 同步、方案 B WebSocket、心跳 / 重连、离线提醒、指令协议基础语义、Mac mini 常驻浏览器、C01/C02、售后入口映射、D01–D04 队列控制及 C05–C07 已分阶段确认；下一项讨论 C08 |
| 2026-12-02 | [售后映射与全局队列控制 NEAT](./2026-12-02-status-island-aftersales-mapping.md) | 前一轮独立审查前的阶段记录；B02/B03 之后的进展见 2026-12-03 NEAT 和双设备设计 |
| 2026-12-03 | [Status Island 售后映射阶段 NEAT](./2026-12-03-status-island-aftersales-mapping.md) | B02/B03、D04 规则、C05 触发源 / CLI、C06 任务粒度已确认；D04 映射表剩余字段待核对，下一项为 C07 |
| 2026-12-04 | [C07 停止与异常恢复 NEAT](./2026-12-04-status-island-stop-recovery.md) | C07 设计完成；现役业务代码未改，专项检查及迁移验收留待实施；下一项 C08 |
