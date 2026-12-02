# 商品匹配历史归档

这里保存单次实战证据、已退役脚本、被替代的经验快照和阶段性复盘。

## 使用规则

- 归档只用于追溯“当时发生了什么”，不能覆盖当前代码和活跃规则。
- 当前操作以 `../../CLAUDE.md`、`../../SKILL.md`、`../SOP.md` 和 `../INDEX.md` 为准。
- 历史结论与当前页面实测冲突时，以当前实测和结果验证为准，并更新活跃文档。

## 目录

| 归档 | 内容 |
|---|---|
| `2026-04-21-lanze-check/` | 早期澜泽人工核查明细；旧豆包试验与平台编码只作历史证据 |
| `2026-07-25-lanze-match/` | 澜泽 64 SKU 匹配、九类业务故障修复、自动核对结果、旧 lessons 快照，以及 ChatGPT + CodexPro 操作层记录 |
| `2026-07-28-baihao-hee-match/` | 百浩/悦希 57 个商品链接核对，重复 platformCode 复合身份、人工修正边界及菜单/确认状态修复 |
| `2026-08-24-mingrui-kgos-match/` | 茗瑞/KGOS 67 SKU 全量匹配、益生菌2.0、链接级图片身份补全及 67/67 最终验收 |
| `2026-08-31-hee-new-products/` | 悦希 6 个缺图新品和当时的跨项目待补设计；该阶段额外建立的结构化待补文件已于2026-09-13退役；该阶段的待办记录仅作历史证据 |
| `2026-09-01-mingrui-kgos-refresh/` | 茗瑞/KGOS 8 商品 19 SKU 活动更新；新增匹配 6 条，最终 19 条均已绑定；完整最终 check 受 180 秒前台上限中断，归档明确保存 16/19 完整报告 + 最后 3 项定向回读的证据边界 |
| `2026-09-21-hengyuan-hee-922/` | 悦希 9.22 蘅圆 48 货号 / 94 SKU 全量识图、原图绑定纠错、自动匹配与 94/94 final check；保存可供同活动跨店复用的 recognition 快照 |
| `2026-09-22-hee-922-maoye-handoff/` | 悦希 9.22 懋业第二店铺最终归档；一次性固定 48 货号 / 94 SKU 范围，36 个待匹配全部完成，final check 94/94，记录 CodexPro 长任务边界与 remap 误报现象 |
| `2026-09-22-erp-next-compat/` | ERP 新版商品档案V2/库存状态兼容完成记录；三项目最小修正、真实编码验证、库存 193/193 与售后 487/487 回归 |
| [2026-11-18 丰瑞宁悦希 11 月 20 日活动](2026-11-18-fengruining-hee-1120/README.md) | 29 个货号、45 条 SKU 已核验的 ERP 用量明细，含复制套件批量精准搜索和已保存编码优先的验证 |
| [2026-11-22 自动批量匹配 v1](2026-11-22-auto-match-v1/auto-match.js) | 初代批量匹配源码，原位于 `lib/auto-match.js`。正式批量匹配由 v2 接替。 |
| [2026-11-23 曼玲 KGOS 11 月 24 日活动](2026-11-23-manling-kgos-1124/README.md) | 16 个货号、52 个 SKU 的最终 ERP 核查，含 8 个满赠规格和库存计算交接入口 |
| [2026-12-02 SKU Map 退役](2026-12-02-sku-map-retirement/README.md) | HEE 旧 `sku-map.json` 历史快照及退役原因；现行活动范围和图片来源改为 check 报告 + `sku-records.json` |
| [`2026-12-02 统一 match 入口改造`](2026-12-02-unified-match-entry/README.md) | 统一 match 写入入口的实现交接记录及离线验证证据；现行操作见 SOP §3.7、§4.3 |
| [`2026-12-03 品牌建档 SOP 退役`](2026-12-03-brand-onboarding-sop-retirement/README.md) | 旧品牌建档流程快照；现役流程已合并至 `docs/SOP.md §2` |
| [`2026-12-03 匹配稳定性手册退役`](2026-12-03-matching-stability-retirement/README.md) | 旧稳定性手册完整快照；现役规则已合并至 `docs/SOP.md §3.2、§3.7、§4` |
| [`2026-12-03 文档重构与统一 match 收尾`](2026-12-03-product-mapping-docs-and-match-unification/README.md) | 文档职责重构、统一 match 旧功能对齐、独立复审及 48 项自动化测试证据 |
