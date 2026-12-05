# 历史设计归档

本目录只保存已完成或已被后续方案取代的设计、计划与交接，供追溯使用，不作为当前实施依据。

- `2026-06-a1/`：A1 固定清单、安全账号入口、店铺筛选与 journal recovery 的历史计划和阶段交接。
- `2026-07-existing-fixes/`：ERP 全行验单、无退货单号、多退/共享退货单、驿站与提醒汇总等前置修复的完成记录。
- `2026-07-branch-automation/`：固定最小分支登记、统计与自动执行门禁的历史设计。
- `2026-07-branch-automation-ui/`：固定最小分支统计页的设计、两轮实现计划和自动化优先展示完成记录。
- `2026-07-add-store-confirm-phone/`：新增店铺确认保存与首次手机号初始化的已完成设计和实施计划。
- `2026-08-after-sales-corrections/`：共用退货单关联组、商责退货申请推荐和等待重查清单对账的完成交接。
- `2026-08-scan-status-hud/`：定时扫描 10 秒预告、实时进度浮窗、异常/停止终态和焦点验证的完成交接。
- `2026-09-return-inbound-stability/`：退货入库冷启动/后台标签页稳定性、逐条结果展示和单条边界软停止的完成交接；真实稳定性仅待下一次正常批次自然观察。
- `2026-09-aftersales-maintenance/`：「无需处理」视觉状态、悦希档案V2查询与核对、ERP Hash 路由、顺丰百度补证过滤，以及退货退款未发货赠品排除等维护项的完成交接。
- `2026-09-wanwu-scan/`：万物心选 07:00/15:00 只读巡检、顶部状态与提醒，以及鲸灵平台提醒测试隔离和“测试店铺”缓存污染修复的完成交接。
- `2026-09-erp-next-compat/`：ERP 商品档案V2新版路由、查询入口、表格数据源与子商品链接兼容；真实编码验证、487/487 回归及安全重启记录。
- `2026-09-auto-execution-history/`：已自动执行分页、统计口径修正、历史明细恢复归档，以及未归档 simulation 保护的完成交接。
- `2026-09-courier-action-navigation/`：快递行动按运单号去重、关联工单完整展示，以及从工单号定位到“待确认/等待重查”卡片的完成交接。
- `2026-10-return-refund-rule-sync/`：退货退款赠品退回人工执行、48 小时缺失项自动删除、已收货同规格跨行汇总与赠品缺失物流摘要，以及对应活跃规则文档同步的完成交接。
- `2026-10-partial-refund-sku-pricing/`：单主子订单部分退货金额辅助、买赠 SKU 计价确认/复用、确认后基于已采集数据本地重推理，以及多主子订单金额采集后续边界的完成交接。
- `2026-10-jl-new-user-transition/`：鲸灵切号过程中“新用户”过渡态误判修复，改为等待真实店铺名后再执行原有账号匹配。
- `2026-10-jl-account-boundary-stop-safety/`：鲸灵多账号扫描账号边界、紧急停止最高优先级、异常 target 实际消失校验，以及 current-session 仅作辅助缓存的完成交接。
- [2026-10 线下换货人工分支与专属提醒](2026-10-offline-exchange/neat-handoff.md)：独立类型、退货签收核验、ERP 零采集、人工提醒持久去重，以及 602 项测试与安全重启证据。
- [2026-10-21 Mac 提醒事项统一迁移](../../../../docs/archive/2026-10-21-mac-reminders/README.md)：售后通知迁移、小爪共享输入修复、用户接收验证与跨项目提醒约定归档。
- [2026-11 Agent Autoloop 接入售后操作队列](2026-11-agent-autoloop-migration/neat-handoff.md)：现有操作映射、Autoloop 源码机制、停止/失联安全差异、九项逐项讨论清单和五阶段迁移路线；仅完成审查，未实施。
- [2026-11-09 浏览器异常诊断与单工单续扫](2026-11-browser-failure-diagnostics/neat-handoff.md)：异常证据、设计取舍、独立审查、回归及服务上线记录。
- [2026-11-17 仅退款发货物流补传人工分支](2026-11-unreported-shipment/neat-handoff.md)，记录独立识别、待确认卡片、历史样本离线验收及重启结果。
- [2026-11-23 鲸灵注入后空白页与扫描停止](2026-11-jl-injection-blank-page/neat-handoff.md)，记录两次故障、网络线索、本地恢复与回归验证。
- [2026-11-23 ERP 补发单排除与历史反馈复盘](2026-11-23-erp-reshipment-and-feedback/neat-handoff.md)，记录补发识别依据、本地验证、上线边界及反馈处置。
- [2026-11-24 工单详情发货运单与仅退款核查](2026-11-24-shipment-tracking/neat-handoff.md)，记录历史工单的显示差异、仅鲸灵有运单的对照测试和服务加载结果。
- [2026-11-26 定时扫描遇到 ERP 登录失败时漏提醒](2026-11-26-erp-scan-reminder/neat-handoff.md)，记录两轮中断、验证码出现时机的取证边界、离线回归和服务重启验证。
- [2026-11-27 退货待入库工单的单笔提前拒绝](2026-11-27-warehouse-early-reject/neat-handoff.md)，记录等待卡片、单笔执行校验和重启后的面板验证。
- [2026-11-27 拒收仅退款、快递行动与 ERP 物流核验](2026-11-27-refusal-refund-and-erp-logistics/neat-handoff.md)，记录拒收首笔自动退款、253 单复盘和 ERP 详情入口的实测。
- [2026-11-30 ERP 搜索等待与工单排序](2026-11-30-aftersales-processing-order/neat-handoff.md)，记录默认订单复现、曼龄案例重跑结果和处理时间跨页验证。
- [2026-12-01 退货退款的客户寄回与原包裹退回核对](2026-12-01-mixed-return-intercept/neat-handoff.md)，记录两路退回的工单回放、验证范围和服务重载结果。
- [2026-12-02 ERP 物流详情入口短单号误判修复](2026-12-02-erp-logistics-short-id-validation/neat-handoff.md)，记录短单号提取误判、主品/赠品物流真实复核、自动执行账本及回归验证。
- [2026-12-02 L0 基础设施检查修复](2026-12-02-l0-infrastructure-check/neat-handoff.md)，记录 Chrome target ID 字段误用、L0 失败退出码修正和真实/模拟验证。
- [2026-12-05 ERP 补发标记漏识别修复](2026-12-05-erp-reshipment-badge/neat-handoff.md)，记录页面提示属性为空导致的验单失败，以及排除补发、采集原单和核对原单物流的真实样本。

当前生效口径：[自动处理授权与统计口径](../../automation-policy.md)。仍待实施的问题见[待处理问题台账](../../../tasks/todo.md)；退货入库专项待实测见 `../../../../return-inbound/tasks/todo.md`。
