# QQ 土地等级状态源收口（2026-12-01）

## 结论

当前 QQ 每块地的等级唯一以 `data/ui-layout.json → platforms.qq.land_grades` 为准。该字段用 `purple_cells`、`gold_cells` 等网格坐标记录等级，格号按 `plot = 4*u + v + 1` 换算。

现役消费者为 `scripts/farm_sell_crops.py::eligible_plots()`：它读取该字段，构造 24 块地的当前等级，再与 `data/farm-planning-reference.json → land_upgrades` 的逐块升级门槛和费用比较。因此这份地图不是可随意删除的旧资料。当前 QQ 数据为 9 块紫晶地、15 块金地。

当前 `farm-planning-reference.json → land_upgrades` 只保存每块地各等级的升级门槛和费用，不记录账号当前等级；不能拿它代替当前地块状态。土地中心、坐标层也继续由 `ui-layout.json` 管理。

## 退役的重复快照

旧 `plot_policy.grade_state` 是 2026-11-06 的逐地块快照，`latest_update` 只记录 2026-11-08 微信 11 号地升级。它没有被现役代码读取；检索到的引用仅为本数据文件、Todo 和历史归档。其 QQ 07 号地仍记为 gold，与用户 2026-11-09 确认的升级事实冲突；它也没有记录 2026-11-22 的 08 号地和 2026-11-23 的 09 号地确认来源。即使旧表中 08、09 的值恰好为 purple，也不能替代这些后续确认事实。

该字段已从现役 `ui-layout.json` 移除，避免未来维护者误把它当作第二份权威状态。原快照在此留作历史追溯：

- 旧 QQ 快照：purple 为 01–06、08–09；gold 为 07、10–24。
- 旧微信快照：purple 为 01–11；gold 为 12–24。
- 旧状态迁移规则：gold → purple → blue。
- 旧记录的最新更新：微信 11 号地于 2026-11-08 升为 purple。

## 后续维护规则

1. 用户确认某块地升级后，只更新 `ui-layout.json → platforms.qq.land_grades` 对应格子，并同步其中的确认来源。
2. 不再建立第二份逐地块等级表；不从旧截图、历史快照或等级门槛反推当前等级。
3. `CURRENT.md` 可记录当前总数和最近一次升级作为摘要，但不是逐地块状态的替代来源。
