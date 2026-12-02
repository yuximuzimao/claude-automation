---
name: product-mapping
description: 快麦 ERP 商品核查与匹配项目入口，提供常用查询、识图回写和独立刷新命令。
skill_dir: product-mapping
entry: cli.js
---

## ENTRY MAP

| 当前任务 | 下一入口 |
|---|---|
| 活动商品核查、识图、匹配写入 | [商品匹配 SOP §3](docs/SOP.md#3-活动商品核查与匹配) |
| 新品牌建档、已有品牌新增商品或修正参考资料 | [商品匹配 SOP §2](docs/SOP.md#2-品牌参考资料建立与维护)；资料合格标准见 [品牌参考资料检查标准](docs/brand-reference-standard.md) |
| ERP 异常、已有绑定问题、中断与续跑 | [商品匹配 SOP §4](docs/SOP.md#4-异常处理与中断恢复) |
| ChatGPT 通过 CodexPro 操作 | [ChatGPT + CodexPro 执行环境规范](docs/chatgpt-codexpro-operations.md) |
| 查找项目文件、数据或代码 | [项目文件索引](docs/INDEX.md) |
| 修改或新增自动化测试 | [测试说明](test/README.md) |

业务流程、操作顺序、判断条件和异常处理以 SOP 为准；本 SKILL 不复制这些正文。

## QUICK COMMANDS

以下只列适合直接调用的高频命令。完整参数以 `node cli.js --help` 为准。

### 查询与识图

```bash
node cli.js targets
node cli.js sku-detail <鲸灵商品ID>
node cli.js jl-products
node cli.js km-read <货号> --shop <店铺>
node cli.js km-archive <编码>
node cli.js visual-pending --shop <店铺> [--product <货号>]
```

识图结果回写：

```bash
node cli.js visual-ok <平台编码> "<商品A×数量；商品B×数量>" [--product <货号>]
node cli.js visual-flag <平台编码> "<商品A×数量；商品B×数量>" [--product <货号>]
```

识图结果的判断、回写格式和异常处理见 [SOP §3.5](docs/SOP.md#35-ai-视觉识别)。

### 独立刷新与诊断

```bash
node cli.js download-products --shop <店铺>
node cli.js fetch-archive-names
node cli.js verify-table
```

- 单独刷新平台商品的适用时机和后续核对流程见 [SOP §3.2](docs/SOP.md#32-首次-check建立活动范围并获取当轮数据)；此处只提供命令入口。

## PROJECT-SPECIFIC CDP PATTERN

本项目的 `lib/cdp.js` 使用 HTTP proxy（`localhost:3456`）执行浏览器操作，与售后项目的 WebSocket CDP 客户端实现不同，不要混用。

新增浏览器操作时复用本项目客户端和目标查找入口：

```js
const cdp = require('./cdp');
const { getErpTargetId } = require('./targets');

async function inspectErp() {
  const erpId = await getErpTargetId();
  return cdp.eval(erpId, 'document.title');
}
```

proxy 不可用时的直连 fallback 仅能获取 Chrome targets；直连模式不支持 `eval`。DOM 可见性、Vue 状态、导航、重试及 Element UI 弹窗规则遵守根 `CLAUDE.md` 和 [商品匹配 SOP](docs/SOP.md)，不要在本文件另建一套操作规范。

## PATHS

只列项目的核心执行入口；完整文件和数据位置见 [docs/INDEX.md](docs/INDEX.md)。

- `cli.js`：CLI 命令入口。
- `lib/check.js`：活动核查编排。
- `lib/visual.js`：视觉识别结果回写。
- `lib/ops/download-products.js`：首次 check 与独立刷新共用的平台商品下载实现。
- `lib/auto-match2.js`：统一 match 写入编排。
- `lib/cdp.js`：本项目专用浏览器客户端。
- `scripts/verify-check-data.js`：首次 check 后核对当轮报告、SKU 记录和本地图片的只读检查。
