# 操作工具与结果判定

本页只维护现役工具的调用契约；做哪项动作由[操作SOP](operation-sop.md)决定，当前批次/授权见CURRENT。以下命令的工作目录统一为 `/Users/chat/claude/qq-classic-farm`，通过当前Agent的终端执行工具调用（Codex为`functions.exec → tools.exec_command`）。命令中的占位参数必须从指定来源取得，不照抄占位词。

## 1. 使用前提

- Python入口统一使用`python3.13`。本页`--execute`命令有实际操作，仅在对应授权与前置状态满足时调用。阅读SOP、检查参数或文档审计不执行这些命令。
- `--check-plan`才是明确离线校验。不要笼统把“不带--execute”称为完全离线：部分预检仍查窗口/截图；下表区分它们。
- Swift辅助程序缺失时先按[README构建清单](../README.md#独立操作脚本)编译。报编译/依赖错误时停在准备阶段，不改用通用桌面工具临时拼动作。
- 返回码非0先保留完整JSON/标准错误和已完成步骤，并按工具契约分类。farm_process时间查询的allowed_start=false加next_allowed_start是正常否定结果，未来排期按automation-trial继续选择时间；不能因此中断已经完成种植后的收尾。动作失败/工具自身异常才走停止分支。返回0也要区分预检、跳过与真正执行；`plan_ok_no_click`不等于已种植，`skipped_no_planting`不能扣种子。
- Codex 终端调用保留完整结果，包括 `session_id`、退出码和输出。返回会话编号表示命令仍在执行，用 `write_stdin` 对同一会话读取直至退出，不能在等待期间再次执行原命令。若最终回执无法恢复，先用当前窗口登记、首页准备和必要的截图核实现场。仅在本轮开窗前已确认无农场、当前唯一目标已出现且首页准备和实时画面均确认是本批田地时，可从开窗后的步骤接续。实际失败、目标冲突、遮挡、登录或安全提示按既有停止规则处理。
- 页面动作由已有脚本内部完成；正常退出按项目口径记完成，不加每步截图。异常诊断才用第4节。平台封存与业务授权不由工具预检替代。

## 2. 开关、首页与田内入口

先定义实际参数：`PLANTED`为CURRENT登记的已校验完整实种文件绝对路径；`FIELD`为按当前实种与当前时间判定的`tail/mature/empty`；`ROUNDS`为当天尚未成功完成的萝卜轮数0–5。执行工具在每条命令返回后检查结果，不把下表整段当成批处理顺序。

| 操作 | 具体调用 | 成功证据/限制 |
| --- | --- | --- |
| 读取窗口 | `./_sandbox/farm_window_registry --platform qq` | 只读；JSON.platform=qq、windows提供当前身份和几何。枚举成功不等于页面可操作 |
| 打开QQ农场 | `python3.13 scripts/farm_window.py open --platform qq --execute` | 返回0且status为`farm_opened`或`farm_window_already_present`；之后仍须首页检查 |
| 开工首页准备 | `python3.13 scripts/farm_home_check.py --live --prepare` | 返回0、ready_for_input=true；激活已有农场、等待5秒、截图检查。标准更新公告的识别、关闭及停止条件见[首页确认器](home-check.md#真机入口) |
| 恢复作物图鉴升级弹层 | `python3.13 scripts/farm_home_check.py --live --dismiss-crop-atlas-upgrade` | 已有标准前台窗口且获得恢复授权时使用。关闭与放行条件见[首页确认器](home-check.md#作物图鉴升级恢复) |
| 关闭QQ农场 | `python3.13 scripts/farm_window.py close --platform qq --execute` | 返回0且`farm_closed`，脚本已回读窗口消失；安全关闭边界见第4节 |
| 整轮收种 | `python3.13 scripts/farm_qq_round.py --field-state "$FIELD" --radish-rounds "$ROUNDS" --harvest-plan "$PLANTED" --execute` | `qq_round_actions_sent`、`completed_stages`、`seed_selections` 和汇总 `level_up_dismissals`。定时收净轮用 `--daily-radish` 代替固定轮数。QQ 专用，无 `--platform`。空田省略 `--harvest-plan`。例行日常单独调用 |
| 只执行正式种植 | `python3.13 scripts/farm_plant_once.py --platform qq --execute` | 输入唯一data/operation-plan.json；按名称从实时仓库顺序确定页槽。`planting_clicks_sent_unverified`及seed_selections表示动作已发出，skipped不算种植。停止与实种记录见[操作SOP§4](operation-sop.md#4-正式种植与耗尽补种) |
| 普通肥一次 | `python3.13 scripts/farm_fertilize_once.py --platform qq --kind ordinary --execute` | `fertilizer_click_sent`。内部含必要的一键务农和勾选处理。QQ 回执的 `level_up_dismissals` 记录前置务农已关闭的升级提示。只有符合 SOP 阶段和当季条件才调用 |
| QQ有机肥一次 | `python3.13 scripts/farm_fertilize_once.py --platform qq --kind organic --execute` | 同上；用于萝卜循环或操作SOP§2已授权的提前一阶段双肥，不额外增加次数 |
| 按实种收获 | `python3.13 scripts/farm_harvest_once.py --platform qq --planted-plan "$PLANTED" --mature-confirmed --execute` | `harvest_click_sent_unverified`；mature-confirmed表示调用方已核实成熟或施肥成功后等待2.2秒，不是绕过前置的通用开关 |
| 关闭待处理的蜜薯奖励 | `python3.13 scripts/farm_harvest_once.py --platform qq --planted-plan "$PLANTED" --dismiss-sweet-potato-reward --execute` | 仅用于已确认收获、活动奖励仍停留时。从标准前台窗口识别标题和蜜薯图标，单击后确认标题消失，确认奖励消失后再查升级。成功回执为 `sweet_potato_reward_dismissed`，`level_up_dismissals` 是本次恢复关闭的升级次数。正式接种前核实空田和首页。 |
| 纯普通田收获 | `python3.13 scripts/farm_harvest_once.py --platform qq --ordinary-only --execute` | 同上；只有明确没有四格且已成熟才用，不能省略实种记录来猜普通田 |
| 萝卜剩余轮数 | `python3.13 scripts/farm_radish_xp.py --rounds "$ROUNDS" --execute` | 独立入口只接受1–5，0轮直接跳过；`radish_rounds_sent`，读取completed_rounds/daily_completed_rounds/seeds_consumed和计数文件，不按请求轮数盲记成功 |
| 萝卜月度补货 | `python3.13 scripts/farm_radish_restock.py --purchases 37 --execute` | `radish_restock_clicks_sent`、completed_purchases及quantity_each；默认37×99。失败结果不保证含已购次数，不能估计部分数量后重跑 |
| 校验下一批计划 | `python3.13 scripts/farm_plant_once.py --platform qq --check-plan` | 离线，`plan_ok_no_click`；校验种子名必填、计划结构与布局，真实库存和目标种子由现场读取核对，见操作SOP§4 |
| 校验完整实种记录 | `python3.13 scripts/farm_harvest_once.py --platform qq --planted-plan "$PLANTED" --check-plan` | 离线，`planted_record_ok_no_click`；记录必须是已完成事实，不能以未来计划冒充 |

整轮脚本只做田内动作；它不自动写完整实种文件、不扣JSON库存、不发提醒、不检查仓鼠、不关闭小程序，也不续排任务。这些由Agent按操作SOP及各owner接续；缺一项不能称完整收尾。

故障时从收获子回执的 `ordinary_click_sent` 核对一键收获是否已发出。蜜薯奖励的点击、关闭确认和升级次数在收获与整轮回执中含义一致，见[活动收获奖励](events/2026-qq-sweet-potato.md#收获奖励)。

### QQ前台准备（必须先于开农场）

适用前提：QQ应用已经运行、用户已授权本轮操作、启动时间检查允许，且没有已知的其它任务正在使用桌面。不得因为QQ不在前台就要求用户手动切换。

| 当前情况 | 固定操作 |
| --- | --- |
| QQ已运行，但没有窗口显示在当前桌面（例如隐藏或最小化） | 执行下面的应用级恢复/激活命令；不依赖可见窗口取PID，不点击Dock或侧边缩略图 |
| QQ窗口在桌面，但不是最前面的应用 | 同样执行下面的命令，把QQ切到前台；不直接点击被遮挡的农场入口 |

两种情况使用同一入口，不需要模型猜测当前属于哪一种。通过终端执行一次：

```sh
osascript -e 'if application "/Applications/QQ.app" is not running then error "QQ_NOT_RUNNING"' -e 'tell application "/Applications/QQ.app" to activate'
```

该命令先确认QQ正在运行，再请求系统激活QQ；不模拟账号内点击，不启动登录流程。命令非0立即停止，不自动重试；QQ未运行时交用户打开并完成登录。返回0只证明激活请求已发出，不证明农场可以操作。

随后串行调用本节表中的开窗命令，再调用首页prepare；必须检查每条返回结果。开窗脚本会按已核实PID再次激活并等待5秒，然后先点击QQ主窗口标题栏空白区（窗口宽度中点、顶部向下16逻辑像素）将该窗口置前，再点击农场入口；两次点击均执行身份、前台和遮挡检查。农场入口只点一次，随后由 `farm_window.py` 通过只读窗口登记轮询 12 秒，查到唯一标准农场窗口即返回成功，超时报 `STANDARD_FARM_WINDOW_NOT_FOUND`。只有开窗成功且首页prepare返回`ready_for_input=true`才进入田内。应用激活后若窗口仍无法恢复，或出现`QQ_PROCESS_NOT_UNIQUE`、窗口/遮挡异常、登录/安全提示，立即停止，不重复激活、不重开、不猜坐标。命令成功不得绕过后续检查。

## 3. 日常与仓鼠入口

各项先依据CURRENT当天完成记录决定是否调用；固定日常顺序见操作SOP。没有统一--platform约定，不从一个脚本类推另一个。

| 操作 | 具体调用 | 完成判定与失败边界 |
| --- | --- | --- |
| 免费化肥 | `python3.13 scripts/farm_daily_fertilizer_reward.py --platform qq --execute` | `daily_clicks_sent_unverified`、`clicks_sent`。正常回执的 5 次是整条点击链：打开商城、切礼品页、点一次免费领取、关闭奖励弹窗、返回农场。脚本没有独立验证到账或回到首页 |
| 首次分享并领奖 | `python3.13 scripts/farm_share_once.py --execute` | `share_actions_sent_unverified`、completed_steps；脚本含领取文字/奖励识别。是否执行及当天是否已完成以 CURRENT 和当前授权为准 |
| 已发送只补领取 | `python3.13 scripts/farm_share_once.py --claim-only --execute` | 只限已确认发送、领取中断的情况，从正常首页开始；检查completed_steps，不能把仅领取当新发送 |
| 分享面板已打开，只补领取 | `python3.13 scripts/farm_share_once.py --claim-open-panel --execute` | 只限已确认发送且仍停在分享面板；验证面板和「领取」后直接领取。成功的 `completed_steps` 为 `claim`、`dismiss_reward`、`close_share` |
| 好友全扫 | `python3.13 scripts/farm_friend_sweep.py --platform qq --execute` | 返回0、`return_home_click_sent`、reason=no_action；`stopped_return_home_click_sent`或非0不是扫完，不重放已完成交互 |
| 种草/放虫 | `python3.13 scripts/farm_mischief_once.py --execute` | 返回0、status=completed、reason=shared_quota_exhausted、shared_remaining=0；具体流程与识别边界见[mischief](mischief.md)。stopped_returned_home只表示停止后已发返回动作 |
| 每日任务独立请求 | `python3.13 scripts/farm_daily_task_once.py --platform qq --execute` | `daily_clicks_sent_unverified`；仅用户单独请求且前置已满足。固定好友互动与领取点击，不是动态任务书OCR读取工具，不用于确认全部任务状态 |
| 本轮末尾仓鼠 | `python3.13 scripts/farm_hamster_once.py --platform qq --execute` | `hamster_not_detected`表示未买；连续三帧未命中时输出采样 RGB 和末帧路径，可直接核对画面。只复检可省略 `--execute`，命中返回 `hamster_detected_no_click`。`merchant_reward_seen_dismiss_clicked`且inventory_refresh_required=true必须转库存核对。脚本不识别所获商品/数量、不更新seed-catalog |

分享失败先看send_attempted与completed_steps；send_attempted=true表示已尝试发送，不能因后续失败重发。以上失败均先暂停后续业务动作。定时轮按[现场接续](automation-trial.md#异常时的现场接续)核实能否继续，需退出时按第4节处理。根据回执和现场核对已完成动作。

## 4. 异常看图与安全退出

**已具备的项目入口优先使用，不以`cua.getState()`发现桌面作为例行前置。** 查询当前窗口用第2节registry；恢复现有农场用`farm_home_check.py --live --prepare`。需要看图时，用本节限定窗口截图，再用当前Agent的图片查看工具（Codex为`functions.exec → tools.view_image`）读取绝对路径图片。通用界面工具超时不证明这些本地工具失效；禁止重复超时调用，也不在未知画面上接续业务动作。

以下命令只截取当前农场窗口。窗口助手核对身份、焦点和遮挡，截图前后比对窗口。可取证首页、仓库或其它面板，无需通过首页视觉分类。需要打开仓库并逐页盘点时用 [库存入口](#5-库存核对入口)。

```sh
python3.13 - <<'PY'
import json, subprocess
from pathlib import Path
from datetime import datetime
import sys
sys.path.insert(0, str(Path.cwd() / 'scripts'))
from farm_capture import capture_window
from farm_geometry import WindowFrame
from PIL import Image

def probe():
    p = subprocess.run(['./_sandbox/farm_home_window', '--check'],
                       capture_output=True, text=True, timeout=10, check=True)
    state = json.loads(p.stdout)
    if state['state'] != 'window_ready':
        raise ValueError(state)
    return state
before = probe()
layout = json.loads(Path('data/ui-layout.json').read_text())
frame = WindowFrame(before['owner'], before['title'], **before['frame'])
shot = capture_window(frame, 'qq', layout)
if probe() != before:
    raise ValueError('WINDOW_CHANGED_DURING_CAPTURE')
out = Path('../_sandbox') / ('qq-farm-diagnostic-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.png')
Image.fromarray(shot.rgb).save(out)
print(out.resolve())
PY
```

截图失败记录具体错误，不以历史图片代替当前画面。看图只是证据，不代表已有对应恢复动作。通用遮罩关闭、任意弹窗取消、移动窗口到空白区域目前没有统一已验收脚本；遇到时按本节停止、取证并报告，不能把“先关闭/先移动”当作已有自动步骤，更不能猜坐标点空白。

安全退出：核实后不满足 [automation-trial 的接续条件](automation-trial.md#异常时的现场接续)时关闭农场。若registry显示没有农场，记录已关闭；若仍存在且能确认标准窗口和标题栏关闭控件可用，使用第2节close一次，以farm_closed收尾。缩略窗原因已核清时先用已有prepare恢复，再关闭。身份不明、登录/安全提示、遮挡、关闭失败时不再试点，报告“窗口仍开/关闭未核实”。不能因为只读工具失败就直接宣称窗口关闭，也不为关闭而重跑开场/业务链。

## 5. 库存核对入口

现役完整调用见[库存核对SOP](inventory-sop.md)：`python3.13 scripts/farm_inventory.py capture --execute`从首页进入仓库、完整截图并回首页；Agent用`tools.view_image`逐张读取，写完整observations后调用`farm_inventory.py apply --manifest ... --observations ... --execute`校验并回写。不是单靠脚本自动OCR，不能省略读图。

该入口已完成两种起始状态的现场验收和数量回写；原基础工具由脚本内部复用，不再让定时Agent现拼点击/拖动。扫描定位陌生种子后，在同一次开仓内采详情并辨别占地，Agent 核图后用 `farm_seed_details.py` 建档；命令及玩家资料交叉核对见[待核格流程](inventory-sop.md#待核格与新种子)。完整参数、pending处理、成功字段及限制以inventory-sop为唯一owner。

## 6. 卖作物与升地读数

在 QQ 自己农场首页、窗口已就绪时串行执行。先按 [构建清单](../README.md#独立操作脚本) 编译 `farm_ocr`，识别使用 macOS Vision 本地 OCR。

| 用途 | 调用 | 判据 |
| --- | --- | --- |
| 批量出售后读数 | `python3.13 scripts/farm_sell_crops.py --execute` | 返回 0、`sale_complete`、两页结果、精确余额、等级和 `eligible_plots`（最多两项：最低编号金地升紫晶、最低编号紫晶升蓝晶） |
| 真机预览 | `python3.13 scripts/farm_sell_crops.py --preview` | 打开仓库并核对两页按钮，读货币和等级，关闭面板。回执为 `inspection_complete`，预览不会出售 |
| 只读余额与等级 | `python3.13 scripts/farm_sell_crops.py --balances-only` | 打开并关闭货币总览，不开仓库。返回 `inspection_complete` |

从仓库「果实」页开始，核对当前页签及正常仓库视图。识别到「批量出售」后打开面板，同时识别「已勾选」「总收入」「取消」和唯一「确认」才发出一次确认。无批量出售按钮时跳过该页。回页检查同一页签、正常仓库操作恢复以及确认面板消失。活动果实可能留存。随后处理「超变果实」并关仓库。点首页右上金币图案展开「货币总览」，读精确金币、金豆豆及首页等级，再关总览返回首页。总览和货币名称确认后，整窗 OCR 未读出严格整数时只放大对应数字区域重读，继续要求唯一精确整数。没有参数时只返回 `plan_ok_no_click`。

每次操作的 `audit_file` 位于工作区 `_sandbox/qq-farm-sale-run-*/audit.json`。逐页阶段在确认点击前和回页后落盘，整体超时或取消后读回。`tabs` 中的 `confirmation_attempted` 表示确认可能已发出，顶层同名字段保留最后一次尝试的页签。无法识别出售确认时查看 `dialog_sample`。出现 `ocr_error` 时按 `currency_close` 核对是否已关总览，`close_error` 单独记录关闭故障。左键释放失败另记为 `cleanup_error`，已落盘的原始原因保留。无法识别总览时不发关闭点击。按本页 §4 安全退出，禁止重放出售链。

两页无货跳过、有货确认和真实回仓库均已真机验过。成交差额与实读余额一致，数字区域重读已通过真机截图回放和只读真机验证。提醒按 [共享提醒流程](../../docs/reminders.md#终端调用与读回) 创建和核验，升地判断见 [操作 SOP](operation-sop.md#检测到升级后卖作物与核对升地)。
