# 商品匹配文档与数据索引

这里只回答文件、资料和工具在哪里；业务流程与操作规则见 SOP。

## 入口及规则文档

| 文件 | 内容 |
| --- | --- |
| [SKILL.md](../SKILL.md) | 项目一级入口、快捷技能 |
| [CLAUDE.md](../CLAUDE.md) | 项目长期原则与安全边界 |
| [AGENTS.md](../AGENTS.md) | Codex 启动入口 |
| [README.md](../README.md) | 项目概览 |
| [SOP.md](SOP.md) | 业务分流、品牌资料维护、活动商品核查与匹配、异常恢复 |
| [品牌参考资料检查标准](brand-reference-standard.md) | 可见商品参考图、视觉特征和不可见配件的资料要求 |
| [ChatGPT + CodexPro 操作](chatgpt-codexpro-operations.md) | ChatGPT 特定运行环境与图片桥接 |
| [当前待办](../tasks/todo.md) | 当前未完成事项 |

## 业务资料与数据

| 资料 | 路径 |
| --- | --- |
| 品牌参考图、视觉特征 | `data/products/{brand}/`（`kgos/`、`hee/`、`chuntangyupin/`、`ritekoko/`）；各品牌 `features.json` |
| 悦希不可见配件 | `data/products/hee/accessories.json` |
| ERP 商品身份资料 | `data/products/erp-identities.json` |
| 当前活动 SKU 记录 | `data/sku-records.json` |
| 当前活动平台图片 | `data/imgs/` |
| 核查报告、预览与诊断表 | `data/reports/` |
| 匹配进度及失败记录 | `data/auto-match-log.json` |
| 视觉判断记录 | `data/visual-verdicts.json` |
| 鲸灵账号与店铺对应资料 | 根目录 `sessions/accounts.json` |
| KGOS 真实主图语料（历史资料，270 张） | [已停止维护的 product-detect 数据集资料](../../product-detect/docs/dataset-quality.md)；仅作历史来源查阅，不是现役训练规范 |

## 代码与测试位置

| 内容 | 路径 |
| --- | --- |
| CLI 命令入口 | `cli.js` |
| 活动核查 | `lib/check.js`、`lib/compare.js` |
| 视觉记录、预览和诊断 | `lib/visual.js`、`lib/preview-match.js`、`lib/verify-table.js` |
| 活动写入范围与统一匹配 | `lib/match-scope.js`、`lib/auto-match2.js`、`lib/match-row.js` |
| 套件及单品绑定 | `lib/copy-as-suite.js`、`lib/remap-sku.js` |
| ERP 平台商品刷新、对应表、档案及导航 | `lib/ops/download-products.js`、`lib/correspondence.js`、`lib/archive.js`、`lib/fetch-archive-names.js`、`lib/navigate.js`、`lib/erp-dom.js` |
| 平台图片及数据读取 | `lib/ops/read-table-rows.js`、`lib/ops/platform-image.js`、`lib/sku-identity.js` |
| 鲸灵商品与规格 | `lib/jl-products.js`、`lib/jl-sku-detail.js` |
| 品牌、商品身份与配件 | `lib/brand-scope.js`、`lib/erp-identities.js`、`lib/utils/resolve-items.js` |
| 浏览器连接及 ERP 并发保护 | `lib/cdp.js`、`lib/targets.js`、`lib/erp-lock.js` |
| 当轮活动数据完整性检查 | `scripts/verify-check-data.js`（只读检查报告、SKU 记录和本地图片） |
| 测试说明、入口与测试文件 | `test/README.md`、`test/run.js`、`test/` |

## 历史资料

[商品匹配归档索引](archive/README.md)：已完成活动的范围、核查证据与阶段变更。
