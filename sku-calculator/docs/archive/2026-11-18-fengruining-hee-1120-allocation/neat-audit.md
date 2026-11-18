# 丰瑞宁悦希库存分配 NEAT 审查

审查日期为 2026-11-18。范围为库存计算项目及其本次商品匹配交接。批次数字和 Excel 指纹见[归档正文](README.md)。

## 文档职责

| 项目 | 全文审查的活跃文档 | 处理结果 |
| --- | --- | --- |
| 库存计算 | `SKILL.md`、`CLAUDE.md`、`README.md`、`docs/INDEX.md`、`docs/operations.md`、`docs/page-cart-scraping.md`、`tasks/todo.md`、`tasks/lessons.md` | 入口、页面读取、分配规则、待办与历史边界清楚。ERP 原库存、调整口径和交付核验集中在操作手册，单次结果进入批次归档。 |
| 商品匹配 | `AGENTS.md`、`SKILL.md`、`CLAUDE.md`、`README.md`、`docs/INDEX.md`、`docs/matching-stability.md`、`docs/chatgpt-codexpro-operations.md`、`docs/brand-onboarding.md`、`docs/preflight-brand.md`、`tasks/todo.md`、`tasks/lessons.md` | 本轮只补已完成批次的去向。既有 `docs/INDEX.md` 承担匹配操作规则的职责，现役入口仍依赖它。拆分该手册属于商品匹配项目的独立维护。 |

两项目历史 Markdown 均已枚举。回读范围包括归档索引、商品匹配本批次范围、库存交接直接相关的历史与本轮变更，其余历史只登记。项目骨架和工作区项目别名已核对。稳定入口未增加活动流水账。

## 冷启动复核

- **下次业务计算**。从 `SKILL.md` 进入 `tasks/todo.md`，定位曼龄 KGOS 批次并链接商品匹配的当次核查。由商品匹配提供货号和平台规格，库存项目按 `docs/operations.md` 确认满赠目标量，重新读取加购、组合及库存。
- **修改算法或排查异常**。从 `SKILL.md` 的入口表定位 `lib/allocate.js` 和 `docs/operations.md`。零库存保底缺陷的完成条件留在 Todo，单次观测留在归档。
- **追溯交付**。从 `docs/INDEX.md` 进入归档索引，再读取本批次的结果、核验和指纹。商品匹配本批次归档与库存归档可双向定位。

## 归档验证

- 只读复核最终工作簿和本地批次证据。库存项目原有测试 64 项断言全部通过，另用零库存合成输入复现了待办记录的缺陷。
- 本次 Git 归档保存文档、待办及交叉链接，原始 JSON、计算结果和 Excel 继续保存在本地批次目录。
