# 2026-11-23 拆分包裹数量键入修复

本次只收口审单浮窗“拆分包裹”中间数字框的键盘输入问题。当前状态见[CURRENT](../../CURRENT.md)，日常操作见[使用指南](../../usage.md#日常使用)。

## 结果与验收边界

2026-11-23，用户在重启后的正式审单浮窗亲测后反馈：“可以了，这次修复不错”。据此，本次数字直接键入问题已通过用户验收。用户未提供具体输入数值或逐项操作记录，不据此推断其逐一验证了所有边界，也不把这次反馈当作ERP拆分或审核成功的证据。

本轮归档不重启浮窗、不访问或操作真实订单、不运行拆分确认、不调整重试策略、不推送。其他并行修改继续保留。

## 根因与最终改动

截图对应的是包裹行 `MIN / − / 数字 / + / MAX` 中间的Entry；“输入后回车”证明先前修改已加载。原正式进程PID92467的工作目录核对为 `/Users/chat/claude/order-review`。

macOS上的 `overrideredirect(True)` 将Tk窗口设置为 `simple`，同时附带 `doesNotCycle`、`noActivates`。正常事件循环及原生隐藏/显示后，点击数字能让Tk出现焦点和光标，但原生窗口 `canBecomeKeyWindow=false`、`isKeyWindow=false`，系统键盘事件不能写入。仅靠隐藏窗口回调测试无法识别此问题。

最终在Aqua平台保留 `simple`、`doesNotCycle`，去除 `noActivates`，保留无边框外观和原有被动显示逻辑。可见离线窗口中，点击数字后原生窗口可接收键盘；被动显示本身不激活应用。

此前未提交的数量编辑修补一并保留：取消450ms自动提交及失焦重建，按回车确认；加减以输入值为基础；尚未确认的输入阻止保存并给出提示。数量上限和保存时剩余商品另成最后一包的语义不变。

代码入口为 `src/order_review/ui.py`；回归入口为 `tests/test_ui_interaction.py`。未改动 `macos_companion.py` 或 `split_runner.py`。

## 分层验证证据

### 可见离线窗口

使用同款 `OrderReviewWindow`、独立假订单及临时案例仓库；读取器返回假数据，ERP执行入口替换为拒绝调用的函数。测试使用CoreGraphics系统鼠标/键盘事件，不使用Entry直接赋值或直接执行回调来证明键盘可用。每次发键前核对前台PID属于测试进程。

- 修复前：Tk已有焦点，原生窗口仍不是键盘窗口；输入2和回车后数字保持0，待分配仍为120。
- 修复后：被动显示时前台仍为Chrome，测试应用未激活、窗口不是键盘窗口；主动点击数字后，测试进程在前台，原生 `canBecomeKeyWindow` 和 `isKeyWindow` 均为true。输入2、回车后待分配为118。
- 多位输入12停留超过450ms仍保留；未确认即保存被阻止；回车后草稿待分配为108。
- 输入20再点加号得到21，减号回到20；121超过上限120被拒绝；空值回车恢复20；MIN/MAX分别清零/取最大量。
- 最终输入12并保存，独立读取临时案例文件得到两个包裹12、108，合计120，与假订单数量一致。
- 测试用finally关闭窗口并取消after任务；测试结束复查没有新增测试进程或窗口残留。

没有创建独立模拟浏览器页，也没有向真实ERP页发送测试输入；以上焦点结论来自前台PID、原生窗口状态和假订单输入结果。

### 自动化回归

修复阶段全部343项通过。为遵守同一进程只创建一个Tk根窗口的约定，两项GUI测试分别独立执行，其余341项在另一进程运行：

```bash
python3.13 -m pytest -q tests/test_ui_interaction.py::test_split_quantity_keeps_edit_until_enter_or_step
python3.13 -m pytest -q tests/test_ui_interaction.py::test_package_buttons_refresh_visible_state_and_enforce_package_rules
python3.13 -m pytest -q --deselect=tests/test_ui_interaction.py::test_split_quantity_keeps_edit_until_enter_or_step --deselect=tests/test_ui_interaction.py::test_package_buttons_refresh_visible_state_and_enforce_package_rules
```

分别为1项、1项、341项通过。隐藏Tk测试只证明输入/草稿规则及窗口样式配置，不替代前述可见窗口系统事件核验和用户验收。本次归档未改代码，复用已完成的验证，不再次启动GUI测试。

## NEAT归档与提交边界

已枚举项目Markdown及历史目录，核对本次涉及的入口、使用说明、CURRENT、待办、历史索引与相关近期归档。按用户限定范围，仅整理这次数量输入修复；没有开展其他领域的全量文档重构，也不宣称已重新全文审计所有无关业务文档。

- CURRENT只保留已验证状态和证据链接，移除“正式浮窗未重启、仍待用户验证”的过期描述。
- 使用说明以回车确认和未确认输入的保存提示为准；SKILL、INDEX及历史索引补归档导航。
- Todo没有本次未完成事项，不追加已完成任务；AGENTS/CLAUDE不写历史流水账。
- 共享文档只暂存本次对应片段；代码与测试仅包含已核对的数量输入修改。基线为 `main` 的 `8b52aabb210eb865153494ab9daf5273c343489d`。
- `split_runner.py`、拆单重试逻辑、装箱页面、批量转异常及其他项目修改均不纳入提交。归档阶段仅检查文档路径、差异格式、暂存范围及非目标文件完整性。
