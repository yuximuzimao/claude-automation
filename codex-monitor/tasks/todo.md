# Status Island 待办

## 当前状态

- 当前稳定版本已覆盖：Codex/Claude Code 本地 JSONL 读取、滚动 30 天聚合、5 小时/周限额、项目 Top 10、Tk 浮窗、项目弹层、`.app` wrapper、LaunchAgent 和后台刷新。
- 2026-07-10 完成前景视觉修正、`order-review` 长会话归因修复和冷启动 30 天口径统一；阶段记录见 `docs/archive/2026-07-10-ui-attribution-and-window-consistency.md`。
- 当前 UI 继续使用 Tkinter 前景 + 独立 AppKit 磨砂 backing window。用户已确认现有视觉版本明显改善，本阶段不再继续微调材质。
- 2026-07-22 完成 Codex 按轮次归属、真实工作树唯一映射、子代理父项目继承和 neat 单项目收尾纠正；从主目录启动不再要求一个窗口固定一个项目。
- 2026-07-22 继续完成新版嵌套 `exec` 路径、项目自声明历史路径和 Claude 单项目确认区间回填；`voice-retrieval` 已显示为“语音取回”，旧 `phone-voice-paste` 用量随项目迁移。
- 最新验证：`python3.13 -m unittest discover -s tests -v` 114/114 通过；`python3.13 -m compileall app tests main.py`、`git diff --check` 和真实 `--smoke-aggregate` 通过；真实“其他”由本轮优化前约 16.4% 降至约 11.7%。
- 2026-11-04：项目确认在保留现有用量统计和限额倒计时的基础上扩展为桌面状态岛；初始方向与开源研究见 `../../docs/archive/2026-11-04-agent-autoloop-status-island/README.md`。
- 2026-11-06：已完成并确认第 1 阶段“适配层”和第 2 阶段“统一桌面调度运行模型”的架构讨论；尚未安装 Autoloop、修改代码或改变生产运行方式。原阶段结论见 `../../docs/archive/2026-11-06-autoloop-adapter-runtime-design/README.md`。
- 2026-11-09：已确认 Status Island 双设备部署方向和售后人工 / 自动操作边界；当时初版采用两台设备各自队列。2026-11-26 根据实际使用方式修订为 Mac mini 唯一共享调度器和队列，黑苹果不设独立调度器，只查看同一队列并提交人工插队操作。详细结论见 `../../docs/archive/2026-11-09-status-island-dual-device-design/README.md` §11。
- 2026-11-12 至 2026-11-13：已确定双设备通信采用方案 B：黑苹果主动建立与 Mac mini 的长期双向 WebSocket 连接；黑苹果桥接服务采用用户级 LaunchAgent，在 macOS 用户登录后自动启动，独立于售后网页运行，睡眠 / 关机断线、唤醒后重连。2026-11-26 已修正登录方向：黑苹果网页先申请资源锁，Mac mini 授权后创建并返回 `operation_id`；黑苹果本地调用 `jl.js`，保存后主动交付认证信息和执行结果，Mac mini 同步完成后解锁。用户关闭登录窗口后按约定明确点击「取消」，窗口关闭本身不释放资源锁。WebSocket Ping/Pong 初始参数为 30 秒间隔、60 秒心跳失效超时；超时从最后一次有效心跳起计算，约 60 秒判定失效。详细记录见双设备设计归档 §8、§10。
- 2026-11-17 至 2026-11-20：已确认跨设备指令协议基础语义：`operation_id` 管一次业务操作，`command_id` 管单条指令；发送方先持久化再发送，接收方持久化后回复接收成功，发送方收到并持久化回复后才标记已接收；执行确认与接收确认分离；重复、乱序、迟到消息按原 ID 和合法状态转换处理。12 个通信实例、3 个额外边界及 8 个执行中断实例保留为后续设计 / 验收参考；其中 Session 保存中断只沿用现有逻辑，不新增专门恢复测试。另已确认 Session 文件按店铺独立、未知认证信息不向 Mac mini 同步、店铺级冻结，以及 Mac mini 桌面未清理时暂停本机整个执行队列。详细结论见双设备设计归档 §9。

## 未处理问题

- [ ] **P1：第 3 阶段——售后剩余任务入口与触发源映射（当前）**
  - 当前进度：售后入口第一轮只读盘点及双设备职责边界已确认；双向 WebSocket、LaunchAgent、心跳 / 重连、离线提醒和跨设备指令协议基础语义已确认。2026-11-26 已修正登录方向、新增店铺同步和取消约定，并完成 Mac mini 单一共享调度器、P/D 双资源锁、资源管理器 / 调度器职责、插队规则及资源通知 / 原子授权模型。
  - 重连核对规则：每次实际重连都检查未完成指令、运行中任务和队列；Mac mini 的 `server_instance_id` 变化或状态证据缺口时再执行完整快照核对。
  - 下一项讨论：按既定顺序继续完成售后剩余入口与触发源映射；不提前展开农场、群聊的具体接入方案。
  - 资源模型在入口映射 / 调度内核验证时再确认的细节：
    - [ ] 队列首项因资源不可用而等待时，是否允许越过它调度后续资源可用的任务。
    - [ ] 多个插队任务同时等待时的相互先后顺序。
  - 剩余事项：指令协议的具体消息结构、持久化实现与测试；长期离线提醒的持久化、补发和去重实现；登录桥接的实现与设备重启等异常恢复；售后剩余入口映射。
  - 登录桥接实施时，按已确认的黑苹果发起、Mac mini 授权、黑苹果本地执行并主动交付结果的方向核验以下场景；不再设计 Mac mini 向黑苹果发送桌面操作指令。
    - [ ] **本地启动与中断恢复。** 对照 `sessions/jl.js` 核对黑苹果收到 `operation_id` 授权后，本地桥接服务如何启动、如何确认浏览器启动，以及桥接重启后如何认领原操作。见[归档 §9.5](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#95-执行中断与恢复边界)。
    - [ ] **认证信息交付。** 核验黑苹果完成本地 Session 保存和账号配置更新后，如何把与原 `operation_id` 对应的最小认证信息和最终结果交付给 Mac mini，以及 Mac mini 如何确认保存后解锁。见[归档 §8.3](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#83-已确认的正常恢复路径)和[§9.4](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#94-指令状态与业务操作状态的职责)。
    - [ ] **新增店铺同步。** 核验 Mac mini 创建权威店铺记录后发送本地 `jl.js` 所需信息，黑苹果保存并确认的流程；新增本身不启动登录、不申请鲸灵资源锁。见归档 §3.1.1、§10.2。
    - [ ] **鲸灵平台锁与认证同步。** 实施登录收尾时，核对黑苹果何时完成本地平台操作、Mac mini 何时完成认证信息同步，以及同步未完成时哪些店铺和任务实际受影响。见[归档 §3.5](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#35-鲸灵平台资源锁)、[§8.4](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#84-资源锁释放规则)和[§9.8](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#98-session-文件隔离与账号级异常)。
  - Mac mini 桌面清理不单独抽象为下一项议题；以单项目流程 / 队列中的一项操作为迁移单位，在具体迁移时确定该操作的桌面前置条件、结束后状态和核验方式。此前售后、QQ 农场示例仅用于解释范围，不是最终实现要求。
    - [ ] **桌面队列暂停条件。** 迁移具体操作时，按实际窗口和进程行为核验哪些残留属于预期终态、哪些会影响下一项桌面操作，再确定该操作触发全队列等待的判据。见[归档 §9.9](../../docs/archive/2026-11-09-status-island-dual-device-design/README.md#99-异常隔离范围与桌面队列)。
  - 售后入口确认完成后，再按既定顺序逐个讨论其他项目。本轮不提前展开农场、群聊的具体接入方案。
  - 本阶段只做入口映射与讨论，不安装 Autoloop、不修改生产入口。
  - 第 3 阶段完成后，再讨论停止 / 失联 / 恢复 / 崩溃安全；随后确定项目状态反馈协议和逐项目验收；最后进入 Status Island 产品形态与 UI 技术选型。
  - 双设备设计与详细恢复点见 `../../docs/archive/2026-11-09-status-island-dual-device-design/README.md`；此前两阶段结论见 `../../docs/archive/2026-11-06-autoloop-adapter-runtime-design/README.md`。

- [ ] **P1：统计准确性继续观察**
  - 已修复共享目录误投票、整段 session 单项目误归属、无效任务名抢占、工作树临时名、子代理不继承父项目和 neat 收尾无法回填未知用量。
  - 已补充嵌套本地工具参数、项目自声明旧路径、Claude 单项目确认区间回填；继续观察真正的跨项目/纯讨论会话、第三方 CodexPro/Skills 工具维护和 Claude Code 工作区根会话。无法形成唯一证据时仍归入“其他”，不回退为中心化硬编码或名称前缀猜测。

- [ ] **P2：日志规模增长后的性能与增量索引**
  - 触发条件：近 30 天重算明显变慢、LaunchAgent 空闲 CPU 异常、手动刷新卡顿，或 smoke aggregate 耗时不可接受。
  - 处理方向：设计增量索引/缓存，避免每次刷新重复解析已处理 JSONL；继续保持 UI 主线程不做 JSONL 读取或全树扫描。

- [ ] **P2：文档职责对齐**
  - NEAT 检查发现：根 `CLAUDE.md` 将 `docs/INDEX.md` 定义为纯文件/数据导航；但本项目 `docs/INDEX.md` 当前还承载 reader、聚合、UI、已知坑位等详细规则，项目 `CLAUDE.md` / `SKILL.md` 又将其定义为规则权威入口，存在结构契约冲突。
  - 后续单独整理：将详细规则迁入按职责划分的 owner 文档，`docs/INDEX.md` 恢复导航职责，并同步项目 `CLAUDE.md`、`SKILL.md`、`tasks/lessons.md` 和链接。不要与本轮双设备通信设计讨论混在一起。

## 后续可能优化

- **UI 技术选型（Status Island 设计子项）**
  - 下一阶段在产品交互设计后，对比继续扩展 Tkinter + AppKit 与 `NSPanel + SwiftUI/AppKit`；不预设重写。
  - 保留现有 Python reader / 聚合 / 归因 / 限额逻辑。若决定迁移，先做原型并满足 `docs/FUTURE.md` 中的成本与验收边界。

- **HTTP quota（暂缓）**
  - 当前继续使用本地 `payload.rate_limits`，不读取 `.codex/auth.json`，不请求内部 quota 接口。
