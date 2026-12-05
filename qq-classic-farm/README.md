# QQ经典农场辅助

用于维护 QQ / 微信《QQ经典农场》的玩法事实、种子资料、土地坐标和独立操作脚本。当前以 QQ PC 操作为现役范围；微信真机操作封存。

当前状态和唯一种植计划见 [CURRENT](docs/CURRENT.md) 与 `data/operation-plan.json`；用户明确要求或同意、尚未完成的事项见 [Todo](tasks/todo.md)。

## 当前范围

- **QQ：** 保留现有 PC 独立脚本，按用户授权操作；需要时可以继续开发具体功能。
- **微信：** `data/wechat-live-status.txt` 保持 `sealed`。保留代码和资料，不进行真机操作，直到用户明确恢复。
- **旧 Runner：** 已退役并清理，不恢复通用执行器或自恢复续跑；定时与有限续排授权见CURRENT。
- **规划资料：** 保留种子数据库、土地等级与种植规则、收益和经验计算。
- **提醒：** 正式种植后按实种扣库。手工收种按 SKILL 创建提醒，本机定时收种按[定时流程](docs/automation-trial.md)单次续排。

## 当前入口

- Agent 入口与操作边界：`SKILL.md`
- 稳定工作约束：`CLAUDE.md`
- 当前平台状态与最近现场：`docs/CURRENT.md`
- 未完成事项：`tasks/todo.md`
- QQ / 微信统一坐标核对页：工作区根目录 `_sandbox/farm-coordinate-review.html`
- 用户确认的土地中心、四格映射与坐标层：`data/ui-layout.json`
- 用户确认的 UI 点、版本限定样本与候选点：`data/ui-anchors.json`
- 操作分支与收尾：`docs/operation-sop.md`
- 定时收种、接种后补日常与单次续排：[定时流程](docs/automation-trial.md)
- 具体命令、返回值和未实现能力：`docs/execution-tools.md`
- 稳定玩法事实：`docs/gameplay-rules.md`
- 种子资料与已知库存：`docs/seed-catalog.md` / `data/seed-catalog.json`
- 收益、经验、生长阶段与土地升级：`docs/farm-planning-reference.md` / `data/farm-planning-reference.json`
- 唯一种植计划：`data/operation-plan.json`
- 共享 Mac 提醒事项协议：工作区根目录 `docs/reminders.md`
- 历史归档：`docs/archive/README.md`

## 坐标数据边界

QQ / 微信坐标必须区分 `scene`、`fixed_ui` 和未分类的场景内 UI。候选点只有用户明确确认后才进入正式配置。坐标核对期间只标点，不执行收获、种植、施肥、购买、领奖或分享发送等业务动作。

## 独立操作脚本

首页确认器及离线图片测试见[首页检查说明](docs/home-check.md)。基础真机验收已完成，开工前使用确认器；未通过时交Agent诊断。

田内脚本从已打开、无遮挡、土地无偏移的标准农场首页出发。

- `scripts/farm_inventory.py`：QQ仓库捕获与库存校验回写，AI负责逐张读图，见[库存SOP](docs/inventory-sop.md)。
- `scripts/farm_seed_details.py`：盘点或种植遇到陌生格时在本次开仓内采详情，核图后离线建档，见[待核格流程](docs/inventory-sop.md#待核格与新种子)。
- `scripts/farm_sell_crops.py`：QQ 果实批量出售和本地 OCR，调用见[执行工具](docs/execution-tools.md#6-卖作物与升地读数)。
- `scripts/farm_window.py`：打开或关闭小程序。QQ 打开复用现有 Swift 入口。
- `scripts/farm_fertilize_once.py`：检查一键务农和施肥勾选状态，再点普通肥一次；QQ 可选 `--kind organic` 识别有机肥。
- `scripts/farm_harvest_once.py`：识别手形「一键收获」；混种时使用 `--planted-plan`，通过记录校验和成熟前置确认后，按固定点逐个收四格，再点手形按钮。
- `scripts/farm_plant_once.py`：读取唯一计划 `data/operation-plan.json`，逐颗种四格，再按计划补普通种子。
- `scripts/farm_radish_restock.py`：QQ 白萝卜月度补货。按 [白萝卜补货规则](docs/gameplay-rules.md#白萝卜补货) 翻动并识别首格，命中后使用 MAX=99，连续购买 37 次并关闭商店；一次补 3,663 颗，按每天 120 颗可覆盖 30 天并余 63 颗。
- `scripts/farm_radish_xp.py`：QQ 白萝卜种植经验循环。默认 5 轮，每轮种 24 颗，通常施普通肥和有机肥后收获。遇到三按钮工具栏时，按[操作 SOP](docs/operation-sop.md#7-白萝卜成功计数)改等自然成熟。
- `scripts/farm_qq_round.py`：QQ 农场首页就绪后串行执行田内步骤。定时收净后补当日萝卜用 `--daily-radish`，手动指定轮数用 `--radish-rounds`。分支和收尾见[操作 SOP](docs/operation-sop.md#5-脚本组合与收尾)。
- `scripts/farm_share_once.py`：QQ固定联系人分享、领奖并回土地；默认只打印计划，`--execute`执行。发送后按原进程返回农场，流程及验收要求见[玩法规则](docs/gameplay-rules.md#每日首次分享)。定时任务按上述定时流程单独调用。
- `scripts/farm_daily_task_once.py`：独立每日任务领奖工具；仅明确单独请求时使用，例行选择见操作SOP。
- `scripts/farm_daily_fertilizer_reward.py`：领取礼包商城每日免费化肥。
- `scripts/farm_mischief_once.py`：好友种草/放虫，按共享余额结束；默认无输入，`--execute`连续处理至确认共享余额归零，见[专项流程](docs/mischief.md)。
- `scripts/farm_friend_sweep.py`：连续拜访好友；识别到「一键偷取」或「一键务农」后直接点该按钮实际中心，首次无按钮时回家。
- `scripts/farm_hamster_once.py`：标准首页识别仓鼠；加 `--execute` 时命中才购买并关闭奖励。

脚本仍保留平台参数，但微信处于封存状态时不得运行微信真机操作。所有真机操作都必须符合当前 Chat 的授权范围。

调用工作目录、完整参数、默认模式是否会查窗口、成功返回值与异常处理统一见[操作工具与结果判定](docs/execution-tools.md)，不从一个脚本类推另一个脚本的参数。业务分支与日期资格见操作SOP。

缺少本地Swift辅助程序或源码有改动时，只编译对应缺失/变化项；已可用时不每轮重复编译：

```sh
mkdir -p _sandbox
swiftc scripts/window_registry.swift -o _sandbox/farm_window_registry
swiftc scripts/farm_click_batch.swift -o _sandbox/farm_click_batch
swiftc scripts/farm_drag.swift -o _sandbox/farm_drag
swiftc scripts/farm_home_window.swift -o _sandbox/farm_home_window
swiftc scripts/farm_path_drag.swift -o _sandbox/farm_path_drag
swiftc scripts/farm_release_input.swift -o _sandbox/farm_release_input
swiftc scripts/farm_ocr.swift -o _sandbox/farm_ocr
```

按日期与土地状态选择脚本见 [按次操作决策](docs/operation-sop.md)。

## 唯一种植计划

`data/operation-plan.json` 是唯一计划文件，也是 `farm_plant_once.py` 的默认输入。每次种植前按最新已知库存和当前 picker 页槽更新它；不再维护第二份计划或多轮预排计划。微信封存期间其计划保持空，不作为恢复后的现成方案。

计划字段、库存耗尽后的页槽更新及普通入口递减规则，唯一见[操作SOP](docs/operation-sop.md#4-正式种植与耗尽补种)。种植预检使用 `farm_plant_once.py --platform qq --check-plan`；它不执行点击。

## 种植后的库存与提醒

统一遵循 [SKILL 种植后的强制收尾](SKILL.md#种植后的强制收尾)。正常按实际完成操作记账，异常或未知库存变化才清点；手工收菜提醒通过 Mac 快捷指令创建并读回，定时介入时间按[排期规则](docs/automation-trial.md#排期选择规则)计算。
