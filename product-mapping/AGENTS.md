# Codex 项目入口

遵循根 `AGENTS.md` 的启动顺序。本项目按根目录子项目入口表，固定读取 `SKILL.md`、`CLAUDE.md`、`tasks/todo.md` 和 `docs/INDEX.md`。其中 INDEX 是必读的文件与数据导航；读取 INDEX 不代表要打开它列出的全部文件。

## CodexPro 专属入口

当前由 ChatGPT 通过 CodexPro 操作时，在执行正式业务命令前读取 `docs/chatgpt-codexpro-operations.md`。其他业务分支和专项文档由 `SKILL.md` 按当前任务分流；本文件不重复商品匹配流程或 ERP 操作规则。
