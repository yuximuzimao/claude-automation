# 商品匹配

本项目核查鲸灵活动商品与快麦 ERP 的对应关系，依据活动商品图片和 ERP 商品身份完成单品、套件匹配，并维护可复用的品牌参考资料。

## 项目入口

- [SKILL.md](SKILL.md)：Agent 任务入口、常用命令和项目专属开发知识。
- [CLAUDE.md](CLAUDE.md)：项目目标、安全边界和跨项目职责。
- [业务操作 SOP](docs/SOP.md)：品牌建档、活动核查、视觉识别、匹配写入和异常恢复。
- [文档与数据索引](docs/INDEX.md)：项目文档、数据和代码的位置。
- [品牌参考资料检查标准](docs/brand-reference-standard.md)：可见商品视觉资料和不可见配件的资料要求。
- [ChatGPT + CodexPro 执行环境规范](docs/chatgpt-codexpro-operations.md)：ChatGPT 通过 CodexPro 操作本项目时的特殊限制。

## CLI

需要 Node.js 18 或更高版本。查看当前可用命令及参数：

```bash
node cli.js --help
```

## 历史归档

[商品匹配历史归档](docs/archive/README.md)保存已完成活动的实战证据和阶段变更，只用于追溯，不替代现行规则。
