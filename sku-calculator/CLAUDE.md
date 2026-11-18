# SKU 库存计算器

项目中文名：库存计算

根据加购数据 + SKU 组合明细 + 仓库库存，自动计算活动库存分配方案，输出 Excel 报告。

## Session 启动（必做，按顺序）

1. 读 `tasks/todo.md` — 确认当前待办和进度
2. 读 `docs/INDEX.md` — 按任务找到唯一规则入口

## 规则文档（渐进式，按需加载）

| 文档 | 加载时机 |
|------|---------|
| `docs/INDEX.md` | 文件与数据导航 |
| `docs/operations.md` | 库存分配的流程、算法、参数、ERP与数据规则 |
| `SKILL.md` | 首次操作时 |
| `docs/page-cart-scraping.md` | 无 Excel、从鲸灵商品数据页读取加购时 |
| `docs/archive/README.md` | 仅在追溯历史批次时 |
| `tasks/lessons.md` | 遇到问题时 |

## 教训沉淀流程

- `tasks/lessons.md` — Session 级新发现，先记这里
- `docs/operations.md §6` 或共享ERP owner — 稳定后迁入，不在两处重复维护

## 相关项目

- `../product-mapping/` — 共享 ERP 操作能力（对应表读取、档案V2查询、CDP通信）
  - ERP 导航：`../product-mapping/lib/navigate.js`
  - 对应表读取：`../product-mapping/lib/correspondence.js`
  - 档案V2查询：`../product-mapping/lib/archive.js`
  - CDP通信：`../product-mapping/lib/cdp.js`
  - 计算用单品目录由本次 ERP 组合明细生成，见 [操作手册](docs/operations.md#5-erp-接入run-full-流程)
- `../aftersales-automation/` — 共享同一套 ERP + 鲸灵系统

## 目录说明

| 目录 | 用途 |
|------|------|
| `README.md` | 人类使用入口与标准流程 |
| `lib/` | 核心模块 |
| `data/` | 运行时数据（除 gift-sku-config.json 手动维护外均为运行时产出） |
| `docs/` | 操作规范、页面抓取流程与历史归档 |
| `tasks/` | 当前待办和未稳定教训，不放历史交接 |
| `test/` | 单元测试 |

## 核心命令

```bash
node cli.js parse <excel文件>     # 解析加购 Excel
node cli.js resolve-components    # 查询 ERP 组合明细（自动展开赠品货号）
node cli.js resolve-stock         # 查询 ERP 库存状态
node cli.js calculate             # 执行库存分配算法（Phase M→G→A-C）
node cli.js report                # 生成 Excel 报告
node cli.js gift-config add <货号> <名称> <数量>  # 添加赠品SKU配置
node cli.js gift-config list      # 列出赠品SKU配置
node cli.js gift-config clear     # 清空赠品SKU配置
```
