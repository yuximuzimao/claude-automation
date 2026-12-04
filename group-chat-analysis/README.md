# 群聊分析

一个本地优先的群聊文字采集与分析项目。

第一目标：从官方 QQ 客户端中以只读方式完整采集指定群聊的**文字信息**，整理成稳定的本地分析入口，再由 GPT 通过 CodexPro 读取并筛选有价值内容。

## 核心边界

- 不注入 QQ、不修改 QQ、不读取/解密 QQ 数据库、不获取密钥、不使用 NapCat/LiteLoader。
- 采集阶段不发送消息、不操作输入框，不自动改变群设置。
- 按自然日保存目标窗口截图，随后使用本机 Apple Vision 识别。校验和清理见[存储规则](docs/rules/storage.md)。
- 群聊原文、昵称、采集状态属于本地私密运行数据，不进入 Git。
- GPT 语义分析从选用日包的 `inbox/current.md` 读取文字。
- v1 只保证文字信息。图片、语音、文件、表情内容暂不做语义提取。
- 群友信息是线索，不自动成为其它项目的已验证事实；跨项目写入必须另行核验/确认。

## 稳定入口

- Agent：先读 `SKILL.md`
- 当前状态：`docs/CURRENT.md`
- 文档导航：`docs/INDEX.md`
- 完整运行与任务分类：`docs/OPERATING-SOP.md`
- [单日采集](docs/OPERATING-SOP.md#2-单日采集)及[多日串行调用](docs/OPERATING-SOP.md#3-多日串行调用)
- [异常末尾复核与 Mac 提醒](docs/OPERATING-SOP.md#异常时复核末尾)
- 当前待办：`tasks/todo.md`
- 架构：`docs/ARCHITECTURE.md`
- [按日期选用日包和分析输入](docs/rules/storage.md#按日期选用日包)

项目进度与下一恢复点只以 `docs/CURRENT.md` 和 `tasks/todo.md` 为准。
