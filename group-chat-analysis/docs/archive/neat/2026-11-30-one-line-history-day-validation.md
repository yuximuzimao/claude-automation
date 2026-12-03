# 2026-11-30 留一行整日真机对照

用实际待补采的 2026-10-31 验证留一行方案。独立批次从日期起点开始，逐屏识字，边缘发言组装后精确去重。运行和数据边界见[运行 SOP](../../OPERATING-SOP.md#2-单日采集)。本归档保存真机证据，当前进展见 [CURRENT](../../CURRENT.md#已选用的留一行日包)。

## 采集与到头

- 共 **236 屏、1,286 条消息记录**，可辨认时刻范围为 00:00 至 23:59。原始页编号连续，日期审计通过，重新组装与消息库一致，收件箱计数相符，`pending_capture=null`，状态为 completed。该批 raw 下的截图已清理，私密诊断保留核验副本。[整日核验](../../../runtime/diagnostics/one-line-full-20261031-udn3xp9f/whole-day-verification.json)
- 留一行页号 232 和默认采法已存页号 275 显示同一位置。准备采页号 233 时，正文原位且滚动条当时尚未显示扩展；首张恢复探测看到滑块由 960–973 变为 950–966，正文仍在原位。原批次此前也在这一视口遇到历史扩展。自动重定位未确认原位，保留 pending。[首次停点](../../../runtime/diagnostics/one-line-full-20261031-udn3xp9f/capture.log) · [滑块复核](../../../runtime/diagnostics/one-line-full-20261031-udn3xp9f/thumb-comparison.json)
- 监督者使用已存图、日期及 OCR 逐页核对后恢复原断点。核实 231、232 页后，由原运行器清理该 pending，独立批次续采 233–235 页，随后连续五次返回 `NO_CHANGE`。人工对照恢复是本次验收的一部分。原默认批次仍保留待核页号 276。[恢复核验](../../../runtime/diagnostics/one-line-full-20261031-udn3xp9f/assisted-replay-final.json) · [末端日志](../../../runtime/diagnostics/one-line-full-20261031-udn3xp9f/resume-verified.log)

## 消息核对

- 组装新增 16 条跨屏发言，合并 110 次精确重复观测，另存 299 个待核片段。片段可能是头部、正文或同一发言的多次观测。
- 从原批次可用前缀抽查 75 屏，74 屏对齐到新批。413 条可对应的参考发言中，356 条三字段一致，51 条在相同位置有对应记录。另有 1 条像素与 OCR 行均齐全、却未形成完整记录，4 条对应像素齐全但 OCR 行有差异且无完整记录，1 条证据不足。抽查覆盖原批次已保存的前缀，结果用于识别遗漏类型，不外推整日消息完整率。[抽查汇总](../../../runtime/diagnostics/one-line-full-20261031-udn3xp9f/prefix-message-audit-summary.json)

本次验证了受监督的整日采集可达 QQ 边界，也复现了延迟加载后的恢复和普通发言组装缺口。该次结果保留作对照。

## 修复后同日复测

- 首次重跑只增加等待，仍在页号 233 未确认扩展。独立取样显示滚动块由长约 13 像素变为约 16 像素，正文仍原位。复核定位到原有动画区域的个别像素在发轮前两张图里恰好相同，严格逐像素校验因此拒绝。同一个位置的早期取样和已经回退的图继续被拒绝。[离线复核](../../../runtime/diagnostics/one-line-recheck-lAg8bRRO/native-recovery-offline-after-refinement.json)
- 再跑在页号 177 发滚轮前触发指针保护，直接续原页。页号 233 等待后由原位截图自动判定历史扩展，未进入回退恢复。之后采完最后三屏并连续五次确认到头。独立批次完成，共 236 屏、1,288 条记录。[复测日志](../../../runtime/diagnostics/one-line-recheck-lAg8bRRO/capture-verified-recovery.log)
- 屏底凭据确认三处完整发言，包括前次抽查发现的页号 226。清理截图后，从原始 OCR 和持久化凭据重新组装，与已提交消息库一致。复测保留 296 个待核片段；相同前缀抽查仍有 4 条对应画面齐全但 OCR 有差异且无完整记录的样本。[产物核验](../../../runtime/diagnostics/one-line-recheck-lAg8bRRO/final-recheck-verification.json) · [抽查汇总](../../../runtime/diagnostics/one-line-recheck-lAg8bRRO/final-prefix-message-audit-summary.json)

## 11-01 跨日期验证

- 第一次试跑在待核页号 207 返回滚动不确定。保存的截图证实正文仍在原位，稍后滚动块从 `960..<973` 变为 `957..<973`。当时的主流程要求两个边沿都向上移，未覆盖下沿留在原位的形态。恢复入口另受固定日期栏 OCR 尾部句点阻断，后续从头重跑也在开跑前复现了同一日期识别问题。[首次停点核验](../../../runtime/diagnostics/one-line-day-20261101-lnnwg75p/stop-verification.json) · [开跑前日期拒绝](../../../runtime/diagnostics/one-line-rootfix-20261101-mx1m9cqg/capture.log)
- 修复后从同日起点重跑。保存的页号 206 与旧试跑末页位于同处，页号 207 又出现 `960..<973 → 957..<973`，正常翻页在原位确认扩展后继续。随后五次确认到头，全程未进入 pending 恢复或回滚。[翻页日志](../../../runtime/diagnostics/one-line-rootfix-20261101-mx1m9cqg/capture-after-date-fix.log)
- 该独立批次落盘 **208 屏、1,074 条记录**，原始 OCR 复组装与消息库一致。保留 327 个待核片段。此轮验证针对正常采集不中断和可重建性，正式采用状态见 [CURRENT](../../CURRENT.md#已选用的留一行日包)。[整日核验](../../../runtime/diagnostics/one-line-rootfix-20261101-mx1m9cqg/root-cause-validation.json)

## 11-02 首次运行与日期归并

- 同版留一行采法在 2026-11-02 首次完成整日采集，共 405 屏、2,150 条记录。页号 401 的一次无变化随下一次成功读页而清零，最终连续五次确认到头。未进入恢复或回滚，原始 OCR 可重建已存消息，另存 507 个待核片段。[首次运行核验](../../../runtime/diagnostics/one-line-day-20261102-zmmsj71r/verification.json)
- 2026-11-30 核对已结束的自然日。早期补采目录补全了 2026-09-25 至 2026-10-04 的存放路径，历史分析产物覆盖 39 天。每个日期核对完整状态、连续原始页、消息序列、日期和收件箱。[日期核对](../../../runtime/diagnostics/history-reconcile-20261130-v686dig3/date-coverage.json)
- 对 2026-10-31 至 2026-11-02 各选一份完整独立来源，保留原文件和旧断点。独立来源的登记规则见[存储规则](../../rules/storage.md#按日期选用日包)。此次盘点后，12 天待下次统一分析，27 天待补采，下一日起点为 2026-11-03。当前日期覆盖见 [CURRENT](../../CURRENT.md#日包覆盖和下一补采日期)。
- 读回三天的选用来源、页数、消息数和下次分析输入。现有三份正式 release 的阅读血缘校验通过。全项目 410 项回归通过。逐日清单、选用记录和测试日志均保存在本机私密 runtime。
