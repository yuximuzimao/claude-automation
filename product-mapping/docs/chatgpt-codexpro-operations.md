# ChatGPT + CodexPro 执行环境规范

本文件只记录 **ChatGPT 通过 CodexPro 插件操作商品匹配工作区时，与 Codex 直接执行项目的差异**。商品匹配业务流程、ERP 操作规则、售后暂停和异常恢复统一由 [商品匹配 SOP](SOP.md) 负责。

## 1. 正式业务命令由本机 Terminal 运行

ChatGPT + CodexPro 模式下，以下命令必须交给用户本机 Terminal 持续运行，不能由 CodexPro 前台 `bash` 承载业务进程：

- 首次 `node cli.js check --shop <店铺> --brand <品牌>`；
- 复用活动范围的 `node cli.js check --shop <店铺> --reuse-active`；
- `node cli.js match --shop <店铺> [--product <货号> [--platform <平台规格编码>]]`；
- `node cli.js download-products --shop <店铺>`。


CodexPro 只执行一次很短的启动动作，通过 `osascript` 让本机 Terminal 执行：

```bash
cd "$HOME/claude/product-mapping" && <实际 Node 命令>
```

CodexPro 不使用 `nohup`、后台 shell 或持续会话承载上述业务命令。执行端按命令类别固定，不按 SKU 数量或预计耗时临时改变；即使本次只有少量 SKU，也遵守相同规则。

### 可以直接由 CodexPro 执行的工作

- 读取、搜索和编辑项目文件；
- `node --check`、不操作真实 ERP 的快速测试；
- `targets`、`km-read`、`km-archive` 等短只读查询和定向诊断；
- `preview-match`、`verify-table` 等短时间本地生成；
- 已结束任务的一次终态报告审计。

## 2. 本机 Terminal 启动后的交互

1. 命令启动后，ChatGPT 只告知“已在本机 Terminal 启动”，不能把启动成功说成业务完成。
2. 用户自行观察 Terminal。正常运行期间 ChatGPT 不轮询进度。
3. 只有用户明确告知“完成了 / 停了 / 卡住了 / 中断了 / 看下状态”时，ChatGPT 才重新介入。
4. 重新介入时先读取当前 Terminal 的终态或故障输出，不因进程结束或 CodexPro 曾经超时就直接重跑。
5. 如果命令中断或异常，按 [SOP §4.3](SOP.md#43-match-中断保存超时及局部续跑) 检查 ERP 当前状态并恢复；不要在本文件另建一套恢复流程。

## 3. 本地图片进入当前 ChatGPT 视觉通道

CodexPro 的文本读取不能把本地 JPG/PNG/WebP 的图像像素直接交给当前 ChatGPT 视觉模型。需要由当前对话模型识图时，使用以下桥接：

1. 保留每张原图与 `productCode + platformCode` 的对应关系。
2. 生成联系表和 manifest；每格标注 `productCode`、`platformCode` 及 SKU 文案。
3. 优先上传联系表；只有联系表中模糊或无法判断的项目才补充对应原图。
4. 只有用户明确允许后，才把图片文件附加到当前 ChatGPT 输入框。
5. 附件操作前重新枚举 ChatGPT target，按当前 URL 和标题确认目标窗口，不复用旧 `targetId`。
6. 只负责附加文件并核对文件名、数量；不得自动点击发送或模拟 Enter。
7. 用户手动发送后，由当前 ChatGPT 视觉模型识图并写回 recognition。
8. OCR、本地 YOLO 或其他模型只能作为用户明确允许的辅助，不能代替当前对话模型的视觉结论。

`_sandbox/` 中的联系表和上传辅助脚本属于临时工具，不是稳定业务入口。每次附件操作都要重新核对当前 ChatGPT 页面，不假设上次的 DOM 或 target 仍然有效。禁止把图片转成 base64 文本冒充视觉输入。

## 4. CodexPro 插件使用边界

- 打开工作区后持续复用同一个 `workspace_id`。
- 文件内容用 `read`，定位用 `search`，修改用 `edit/write`，审查改动用 `show_changes`。
- CodexPro `bash` 只用于短测试、短只读探针，以及启动本机 Terminal 的瞬时动作；不得在其中持续运行正式业务命令。
- 大型 JSON、DOM 或 base64 不整块返回；先统计，再定向读取。
- 浏览器 target 可能变化；涉及 ChatGPT 附件或关键诊断时，重新枚举并按 URL/标题核对。
