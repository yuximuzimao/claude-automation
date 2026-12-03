# Codex Rules for Claude Workspace

本目录是从 Claude Code 工作流演进来的业务自动化工作区。Codex 在这里工作时，必须尊重既有 `CLAUDE.md` / `SKILL.md` 规则，不把它们当作普通说明文件。

## 启动顺序

进入 `[workspace:ws_cf6c701a0778888530eb4ae9]` 或任一子项目时：

1. 先读取根`AGENTS.md`和根`CLAUDE.md`。**CodexPro若要切换到具体子项目或`[allowed-root]/...`，必须先以`[workspace:ws_cf6c701a0778888530eb4ae9]`为workspace打开一次。** 外置worktree不在根目录祖先链上，禁止假设工作区总规则会自动继承。
2. 先按资料归属执行统一查找与写入路由：已有项目优先，用户用中文项目名、简称或业务词描述任务时，先查 `docs/project-aliases.md` 定位目录，再按项目入口读取；项目内稳定经验归入该项目唯一 Owner。
   用户提到「非项目」或「非项目工具与经验」，或任务不属于现有项目、项目资料未覆盖所需经验时，先查 `docs/personal-reference/INDEX.md`；新增非项目工具与经验统一归属 `docs/personal-reference/` 并补索引。当前状态只进 CURRENT，未完成事项只进 Todo，历史阶段只进对应 archive/NEAT；索引未命中后才扩大搜索范围。
3. 进入子项目后先读该项目`SKILL.md`，再按SKILL需要读项目`CLAUDE.md`、Todo、INDEX、CURRENT或专项SOP。根CLAUDE已定义的工作区共识不得在子项目重复一份。
4. 若旧项目缺`SKILL.md`，先读现有`CLAUDE.md/README/CURRENT`恢复最小上下文，同时明确标记“项目骨架不合规”；本次若涉及结构性维护，按`docs/new-project-template.md`补齐骨架。
5. 禁止在有`SKILL.md`的项目里先用大范围 grep/glob 搜索业务逻辑再回来读SKILL。SKILL是一级导航；存在语义歧义时继续进入项目专项SOP，不在SKILL猜分支。

提醒接入与排查先读 `docs/reminders.md`；定时任务按 `docs/scheduling.md` 转换并读回核验；工具支持 `durable: true` 时创建 cron 必须显式设置；跨项目提醒约定以 `[home]/AGENTS.md`「提醒与通知」为准。

## 工作区红线

- 真实业务系统写操作必须人工确认：退款、拒绝、入库、匹配写入、批量修改、提交确认、账号登录都属于高影响操作。
- ERP 操作必须串行；同一浏览器 session、同一 tab、同一账号登录流程禁止并行。
- 截图只作为补充证据，网页操作优先用 DOM 状态和真实数据源确认。
- 所有图片生成与图片编辑默认禁用连续意图：只允许依据用户当前消息中的明确执行命令调用一次，禁止继承上一轮的生图/编辑意图。普通分析、反馈、确认、讨论和“继续”只能文字回复；每次调用后立即恢复讨论模式。
- 禁止在本工作区使用 `scripts/image_gen.py`、OpenAI Images API、`OPENAI_API_KEY` 或任何 CLI/API 备用生图路径。内置生图工具不可用时不得自动降级。

浏览器可见性、实时数据源、Element UI 弹窗和鲸灵报错处理等跨工具红线，统一遵守根 `CLAUDE.md`，本文件不重复定义。

## 项目主力工作方式

- 默认个人本地使用：只写解决问题所需的最少代码，不加推测性功能，不为一次性使用建抽象；除非是大型或高风险任务，不套用上线标准和完整设计流程。
- 流程从简不等于逻辑从简；仍要弄清输入、状态、边界、失败方式和写入影响。售后、审单、ERP 写操作等高风险业务必须严格验证。
- 修改前先理解项目入口、数据流、运行时副作用和风控边界。
- 代码能确定的事不要交给模型判断；模型适合分类、摘要、起草和非结构化提取，不适合决定重试、路由、状态码或确定性变换。
- 小修直接做；文件数量只用于判断是否需要先给计划，不再单独触发 worktree。只有大范围/高风险结构改造、跨稳定项目共享代码、需要保留主分支持续运行并行试验、或项目/用户明确要求隔离时，才优先使用 worktree；实验期项目、固定事实/数据回写、容易验证回滚的局部修改通常直接在当前主工作区完成。
- 修改后必须验证，但**验证范围必须服务当前目标**：先明确本轮真正要保护的契约，再选择相关测试/CLI/dry-run。历史快照测试、固定文案/步骤数/对象数量等不能自动升级为当前真值；测试与用户当前指令、实时状态或现役规则冲突时，先判断测试是否过时，禁止为了“跑绿”把正确的新状态改回旧快照。
- **已完成/已验证资产默认冻结。** 用户只授权文本、局部对象或某类同类问题时，只改授权范围；检查中发现其它结构性疑点先报告并请求确认。除非用户明确授权“同类全部修正/重构/重算”，不得因为审计或测试顺手扩大修改范围。
- **历史策略不得驱动现役实现。** 已被新规则覆盖的阶段方案、旧优先级、旧脚本和旧结论只能用于考古；不得被当前默认入口、builder、审计或测试继续读取为决策依据。若历史派生结论已经复制/硬编码进现役实现，视为架构缺陷，应从当前权威规则/数据重新推导并清除旧依赖。
- 写入后读回确认，尤其是 `data/` 以外的配置、规则、文档、计划、cron 或运行脚本。
- 不提交运行时数据：`data/`、`*.log`、`_sandbox/`、`_exports/`、`.server.lock` 默认不进 commit。
- 无人监管自动化的 Review 触发条件与职责边界，统一遵守根 `CLAUDE.md`「无人监管自动化的独立审查」；执行方法见 `docs/review-gate/README.md`。

## 子项目入口

中文名和触发词只维护在 `docs/project-aliases.md`；本表列出各子项目的常用入口文件，不代表全部必须逐份加载。进入项目后先读 `SKILL.md`，其余文件按项目 SKILL 的分流要求读取。

| 子项目 | 入口文件 |
| --- | --- |
| `aftersales-automation/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md` |
| `product-mapping/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md` |
| `product-detect/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md` |
| `sku-calculator/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md` |
| `return-inbound/` | `SKILL.md`、`tasks/todo.md` |
| `sessions/` | `CLAUDE.md` |
| `transfer/` | `SKILL.md`、`CLAUDE.md` |
| `lkwj/` | `SKILL.md` |
| `douyin-workout/` | `SKILL.md` |
| `codex-monitor/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md` |
| `order-review/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md`；状态见 `docs/CURRENT.md` |
| `product-ad-studio/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md` |
| `wow-quest-route/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md`；当前状态再按SKILL读 `docs/verified-routes/CURRENT.md` |
| `group-chat-analysis/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md`；当前状态按SKILL读 `docs/CURRENT.md` |
| `kk-event-minesweeper/` | `SKILL.md`、`README.md`；项目已完成且默认不维护 |
| `qq-classic-farm/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md`；当前状态见 `docs/CURRENT.md` |
| `personal-profile/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md`；当前简历/求职状态见 `docs/CURRENT.md` |
| `software-engineering-study/` | `SKILL.md`、`CLAUDE.md`、`tasks/todo.md`、`docs/INDEX.md`；当前学习状态见 `docs/CURRENT.md` |

## Codex / Claude Code 协作

- 本工作区仍保留 Claude Code 项目规则；Codex 不应覆盖或稀释这些规则。
- **独立执行时**，按本次任务读取项目入口和现役状态即可；不要求追踪另一个 Agent 的会话，不必读取或创建 `docs/HANDOFF.md` / `docs/codex-handoff/inbox.json`。
- **跨 Agent 接力时**（用户要求继续另一 Agent 的工作，或明确要求双方协作），再读取 `docs/HANDOFF.md`、根目录 `docs/codex-handoff/inbox.json`，并检查 `git status` / `git log --oneline -5`，确认对方留下的现场和未提交边界。
- 只有需要另一 Agent 接手未完成工作时，才更新 `docs/HANDOFF.md` 或登记 inbox；独立完成的任务不必制造交接材料。
- `codex-plugin-cc` 适合做审查和救援：普通审查用 `/codex:review`，挑战设计和风险假设用 `/codex:adversarial-review`。
- 审查和修复分阶段进行。审查阶段只报告问题；修复阶段再改代码。
- `AGENTS.md` / `CLAUDE.md` / 项目 `SKILL.md` 是开工前的预防性入口；`neat-freak` 是阶段收尾兜底，必须全文审查当前活跃知识并反向审计项目是否偏离这些结构规范，包括职责混装、渐进式加载失效、重复权威、旧入口残留和Git忽略误伤。历史archive完整枚举但不默认全文重读，只检查archive索引、本轮有变更的历史文件和当前任务明确需要回溯的最近历史。

### Codex ↔ Claude Code 协作

只有实际需要跨 Agent 审查、补测或接手时，才使用协作收件箱；独立执行不读取、不创建交接材料。发起、收件、归档和状态流转统一遵守 [协作协议](docs/codex-handoff/README.md)。

## 项目结构与文档维护

- **工作区级项目结构、SKILL/SOP/Owner/README/INDEX/Todo/CURRENT/Archive职责、渐进式披露、现役/历史二分和无兼容层原则，唯一以根`CLAUDE.md §项目结构与文档职责`为准。** 本AGENTS只补Codex启动/工具差异，不维护第二套同义定义。
- 长期项目初始化/升级按根`CLAUDE.md` + `docs/new-project-template.md`执行；模板只负责搭骨架，不得覆盖根规则。
- 任何文件新增、删除、移动、重命名，按项目SKILL/INDEX实际职责更新导航；是否需要更新哪些入口由当前项目结构决定，不机械复制路径表。
- 修改`.gitignore`时必须检查匹配范围；只忽略根目录使用`/name/`。至少验证一个应该被忽略和一个不应被忽略的样本。项目文档被ignore时视为异常，不能靠`git add -f`作为长期方案。
- 跨项目影响必须同时检查上下游文档，特别是`aftersales-automation`、`product-mapping`、`sku-calculator`、`return-inbound`之间共享的 ERP / 鲸灵能力。

## 新项目 / 旧项目升级

- 用户提出“新项目/从零/初始化/scaffold”时，先执行 `docs/new-project-template.md`；只有代码目录、没有入口文档/别名/AGENTS登记/Git边界检查，不算初始化完成。
- 初始化结束前必须更新 `docs/project-aliases.md` 和本文件“子项目入口”表，并做一次空上下文冷启动：从SKILL开始，确认不靠聊天记忆也能找到当前状态、规则和核心入口。
- 旧项目不要求一次性全仓迁移；但只要本次任务涉及目录、入口、规则架构、归档结构等结构性维护，就先做骨架合规检查并补缺失入口。

## 历史上下文边界

- 不在 `AGENTS.md` 内粘贴大段记忆导出或会话摘要；这会快速过期，并稀释启动规则。
- 需要历史背景时，优先查项目自己的 `SKILL.md` / `CLAUDE.md` / `docs/INDEX.md` / `tasks/todo.md` / `CURRENT.md` / `docs/HANDOFF.md`，再按需使用记忆检索工具。
- 历史经验一旦稳定影响长期操作，应迁入对应唯一owner；当前状态只进CURRENT；不要把大段历史继续堆在AGENTS/CLAUDE/INDEX/lessons里。
