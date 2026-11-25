# Review Gate 简化归档（2026-11-14）

> **历史归档 · 不作为现役规则**

## 归档原因

旧版 Review Gate 从“无人监管运行前找出遗漏问题”扩展成了多阶段 Delivery 管理系统。Work、Claim、Candidate、独立风险分类、四角色 Review Plan、模块分包、跨模块依赖图、outside_scope 核查、Verification、Final Check 和 Delivered 状态相互依赖，导致审查材料和流程本身反复阻断群聊分析、QQ 农场等本可继续进行的有监督验证。

这与第一目标不符：Review 应帮助发现真实、可达的问题，不应证明整个工作区没有未解释变化，也不应承担项目测试、交付审批或桌面资源调度。

## 已退役内容

- Work / Claim / Candidate / Prepared / Delivery 状态生命周期及私钥签名。
- 独立风险分类器和代码模式自动分类策略。
- Runtime / Rules / Verification / Navigation 四角色计划。
- 手工 Review Package、外部输入清单、跨模块依赖图和集成 Reviewer。
- 全仓 dirty inventory、outside_scope 依赖证明和并发范围收据。
- 统一二进制资产验证账本、checks.json、Verification / Final Check。
- Critical / Important finding 的自动交付阻断和专用 refutation 记录。
- 旧版 policy.json 与 review_input.py。

这些机制不再属于现役流程，不得从本目录的历史说明中恢复，也不得要求项目继续填写旧格式。

## 保留的有效能力

- 使用独立只读 Codex CLI Reviewer。
- Agent 明确选择实际执行范围，工具只读取所选文件和工作区根规则。
- 审查前后对文件内容、文件模式及 SHA-256 做一致性核对。
- 保存独立审查结果和版本指纹；运行前可检查报告是否过期。
- 审查失败、超时或有 Findings 不自动阻断有监督测试。
- 主 Agent 核实 Findings 后再决定是否修复；不以模型猜测扩大改动。

## 历史材料

- [legacy-review-gate-README.md](legacy-review-gate-README.md)：旧版 255 行操作规范，仅供理解历史设计；其中命令和要求均已失效。
- [legacy-review_input.py](legacy-review_input.py)：旧版角色投影、分包和收据校验实现，不得导入或执行。
- [legacy-policy.json](legacy-policy.json)：旧版风险触发词和分类提示，不再加载。

旧版主程序和测试的已提交基线版本保留在 Git 历史中；此前未提交的实验性 Delivery 补丁未作为现役资产保留。旧版 test_delivery.py 已从现役目录删除，不再参与测试发现。

## 现役入口

唯一现役操作规范： [docs/review-gate/README.md](../../review-gate/README.md)

现役实现： [review_gate.py](../../review-gate/review_gate.py)

现役测试： [test_review_gate.py](../../review-gate/test_review_gate.py)

**本归档不提供兼容层。旧命令、旧 JSON 格式和旧状态字段均不可继续使用。**

## 后续定稿与实测

- [final-policy-and-field-trial.md](final-policy-and-field-trial.md)：记录用户最终确认的“发现问题、提出建议、由用户决定是否处理”原则；包含农场两项已接受风险，以及群聊完整采集链 300 秒超时与按执行单元拆分的实测结论。此文为历史决策记录，现役规则仍只见 docs/review-gate/README.md。
