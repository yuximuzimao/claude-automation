# QQ种子库存核对

现役入口为 `scripts/farm_inventory.py`。脚本负责仓库截图、离线读取种子顺序和校验回写。库存数量及正式入账仍按第 3 节读图核对。

所有命令在`/Users/chat/claude/qq-classic-farm`运行，通过Agent终端工具执行；图片用`functions.exec → tools.view_image`逐张读取输出的绝对路径，不使用通用cua.getState作前置。当前只处理QQ；仓库读取不收获、种植、出售或购买。

## 1. 何时调用

- 正常按成功种植记账的轮次不扫描仓库。
- 仓鼠末尾购买后，或CURRENT/pending明确要求核库时调用。已获授权的购买后刷新不用再次询问。
- 小程序必须已经打开；主入口从正常自己农场首页开始。`capture`内部会激活已有农场并做首页检查，不负责打开/关闭小程序。
- 出现`recheck_order_after_reopen`时，下一次新打开小程序后先盘点核对顺序，再开始田内操作。`--after-reopen`必须对应这次真实重开，不为清标记而随意添加。

## 2. 捕获完整列表

```sh
python3.13 scripts/farm_inventory.py capture --execute
```

返回0且`status=inventory_capture_complete`，读取manifest绝对路径和views数组。正常流程会打开仓库→种子，核对仓库标题和选中页签；向顶部滚动直至内容稳定，再逐段向下（重叠部分用于去重），底部滚动不再变化后保存确认图；关闭仓库并检查回到首页。最多12次顶部滚动、20个向下视图；任何动作失败即停，不自动重试，不把达到上限算读完。

默认输出工作区`_sandbox/qq-inventory-日期时间/`。manifest包括首尾确认、每张图片及SHA256、盘点前catalog指纹、捕获时间和warehouse_closed。没有完整manifest不进入apply。

只有当前确实已经在种子页的开发/人工恢复场景才用`capture --already-open --execute`；这不是绕过页面检查的开关。`--output-dir`可指定新的空目录，已有目录拒绝覆盖。没有`--execute`仅返回计划，不查询窗口。

### 离线读取种子顺序

```sh
python3.13 scripts/farm_inventory.py recognize --manifest /本次绝对路径/manifest.json
```

- 输入为一批 `capture` 的完整截图清单，可以回放历史批次。命令校验截图指纹和首尾，然后自动定位格子，按彩色图标核对相邻截图的重叠行并去重，使用 `assets/ui/warehouse/seed-icons/` 的 QQ 仓库实拍模板识别名称。图标文件名与种子档案对应，裁图来源和坐标见模板目录的 `sources.json`。
- `entries` 按仓库顺序返回种植栏的 `page`、`slot`、`page_items`，附带原截图序号和裁图范围。全部确认时返回 0 和 `warehouse_order_confirmed`。遇到低分、接近的候选或重复身份时，原格仍保留，`name=null`，附原因及前两个候选，返回 2 和 `warehouse_order_needs_review`。重叠关系无法唯一确定或底部确认不符时返回 2 和 `stopped`，不输出推测的页槽。
- 输出只供离线核对种子顺序。正式库存的数量读取和写回按第 3、4 节执行。

单独排查裁图时，用 `python3.13 scripts/farm_inventory.py locate --image <截图路径>`。接受 603×1111 截图或其 2 倍截图，输出格子中心、图标裁剪范围 `icon_rect` 和检测到的截断边缘 `clipped_edges`。滚动边缘截断的图标应从相邻视图补齐。

## 3. AI读图与观察文件

1. 逐张调用图片查看工具读取manifest.views中所有图片及bottom_confirmation。顶部/底部由脚本确认，名称与数量以本批画面为准，可以用离线顺序结果辅助核对。
2. 按仓库从上到下、从左到右排序。相邻截图重复行只计一次；最后一屏继续滚动的重复确认不重复加数量。空格不是数量0条目。参考`seed-catalog.json`的名称/图片匹配身份，但数量必须从本次截图取得，不能把旧数量复制为新观察。
3. 数量或重叠关系不清时保留本次证据。名称未确认时按下方「待核格与新种子」逐格取详情。身份未核清前保留原格位，观察文件保持未完成。
4. 用终端Python/json或文件编辑工具在本次输出目录写`observations.json`。格式如下，entries必须填完整有库存条目，不是只列差额：

```json
{
  "complete": true,
  "reviewed_views": [0, 1, 2],
  "confirmed_absent_names": [],
  "entries": [
    {"name": "实际完整种子名称", "quantity": 123}
  ]
}
```

reviewed_views按本次manifest真实索引填写；上例的3个索引不是固定屏数。confirmed_absent_names只用于旧有库存、本次完整读取确认已不存在的条目；缺失项未明确列出会拒绝，不能自动把漏读当耗尽。

### 待核格与新种子

**触发。** 完整盘点先运行 §2 的 `recognize`。返回 2 时读取 JSON 的 `status`。`warehouse_order_needs_review` 已经定位待核格，取全部 `name=null` 的条目；`stopped` 表示连顺序都未核清，先处理原报错。已识别但上次库存为零的种子可直接按 §4 实读入账。「新」角标、候选名和旧库存数量均不能确定身份。若种植脚本内部先报告 `QQ_WAREHOUSE_ORDER_NEEDS_REVIEW`，从那次捕获的 manifest 定位格子，先保留原田内步骤的完成回执，按操作 SOP 选择可接续的步骤。

**取详情。** 使用本次完整捕获的 manifest，从自己农场首页串行执行：

```sh
python3.13 scripts/farm_seed_details.py --manifest "$MANIFEST" --execute
```

无未知项返回 `no_unresolved_seeds`。否则脚本重新进入仓库种子页，按整行图标与列定位每个待核格，核对绿色选框与下方详情图标，保存完整原图、数量所在格位、品质色条、时间和指纹。关仓回首页后生成 `seed_details_captured` 回执，包含 `report`、各格图片、详情 OCR 辅助文字和待填写的 `observations`。种植脚本自己发现陌生格时已经调用相同入口，优先读取未落种段回执的 `seed_details`，从填表接续。脚本明确停止时保全已采图片，按执行工具 §4 处理。离线回放去掉 `--execute` 即可，只输出识别结果。

**四色和占地。** 按用户确认的 QQ 规则，金色占 2×2 四格，粉色（紫色）、蓝色和白色各占一格。脚本取格子底部横条中央，与选中绿框、“新”角标和种子图案分开；截断行优先从重叠屏补取，可读时返回 `card_grade` 和 `plots`。同一个图标画的是金色果实，也须以卡片品质条判定。文字和数量只从已选格及对应详情读取。

**核实与建档。**

1. 用图片工具逐张读 `details[].image`。在回执所列的观察文件填完整名称、所选格数量、基础成熟时间、可收季数、每季经验、产量、收入、种子单价及果实单价；保留原单位，界面不显示的值留 JSON null。高置信标题会预填，仍对图核对；若 OCR 写错字，在该行的 `title_correction` 记下原图文字及差异。数量和名称必须能从本次画面唯一核对。价格缺失不耽误身份核实。
2. 对首次建档的种子，用详情全名、QQ经典农场和当期活动名查玩家原帖、带图图鉴或阶段实测。比较同版本、同作物的占地、基础成熟时长和季数，注明作者所用土地与加成。能核实的在该行补 `player_reference`，包含 `name`（与本格完整名一致）、`url`（原文）、`finding`（该来源实际支持的字段与条件），明确写出生长占地时可附数字 `plots`。例行种同一作物复用档案。查不到可信同版本来源时使用已确定的真机详情和色条；相互矛盾时记录差异，账号的实拍值优先。色条不清时可用明确的同版本同名占地资料补核；仍不清的仅留待核字段。不用外部经验数、价格或数量覆盖本账号实读。可从[玩家维护的作物图鉴](https://jsq.kekit.vip/plants)查起。
3. 逐格填完后按回执里的两个绝对路径执行离线建档。工具按完整名复用或新建档案、裁展示图与 QQ 模板，回放原清单，检查全库识别及新旧位置，再写回对应 QQ 观察。首次出现数量保存在首次观察中，实际已知库存由下一步统一更新。

```sh
python3.13 scripts/farm_seed_details.py --register "$REPORT" --observations "$DETAIL_OBSERVATIONS" --execute
```

4. 收到 `seed_details_registered` 后重新执行 §2 捕获完整仓库，确认所有格子均识别，再按 §3 和 §4 读本批数量、回写和读回。详情观察表与全库盘点观察文件格式不同。重开核序按 §4 区分本轮是否真实重开过小程序。已完成核库后从[操作 SOP](operation-sop.md#4-正式种植与耗尽补种)核对唯一计划，按 CURRENT 的活动优先级与实际可用数接续。新种子的首季、再生及阶段时刻按规划底表与当前游戏证据计算；只有总成熟时长时沿用已有缺阶段回退规则，不凭空拆阶段或按色条推断季数。
5. 若在田内动作中途发现新种子，先保留 `completed_stages`、萝卜计数及各段 `actions_sent`。若收获已成功、首次萝卜选种尚未发出，核清空田后用 `farm_radish_xp.py --rounds 5 --execute` 按当天计数补剩余轮次，再用 `farm_plant_once.py --platform qq --execute` 接正式种植；若萝卜已完成且正式种植首段未发出，只执行后者。完成后按实种回执记账、补当日日常及单次续排。耗尽补种已落地的部分与已收获季次不重放。缺少可靠的部分种植接续入口时，记录实际已种数量和待补地块，安全关窗。

## 4. 写回与读回

```sh
python3.13 scripts/farm_inventory.py apply --manifest /本次绝对路径/manifest.json --observations /本次绝对路径/observations.json --execute
```

若这批捕获来自小程序本次重新打开、用于确认新种子重排，追加`--after-reopen`。主控Agent负责真实重开事实，脚本不自动推断。捕获超过1小时、图片指纹变动、catalog已被其它流程改动、漏读视图、重名/非正整数/未知种子、未确认缺失等均拒绝，不写库存。

apply使用`data/.inventory-apply.lock`的非阻塞文件锁，在锁内重查数据指纹并完成写回；已有提交占用时返回INVENTORY_APPLY_BUSY，不自动重试。这只保护库存文件提交，不是桌面互斥。新种子的重开核序义务先写pending，再改数量；后续写入中断不会因数量已变正而丢失待核要求。

成功输出`inventory_applied`、changes、entries、total_quantity、pending_remaining。实际值覆盖旧值，不在实读值上再叠加同一轮增减；同步seed-catalog.json与文档QQ表和最近盘点时间，微信内容不变。新增已建档种子若尚未重开确认则保留recheck_order_after_reopen标记；已核清且无待确认顺序则清除QQ待核标记。相同manifest和观察文件再次apply返回inventory_already_applied，不重复写入；已更改的观察不得靠重复apply冒充成功。

apply只更新库存/顺序，不生成种植计划、不扣未来库存，也不改实种记录。完成后按operation-sop§4重新核对唯一计划，尤其是耗尽/新增引起的页槽变化；确认计划后才允许后续田内操作或安排下一轮。

## 5. 结束与异常

成功capture已关闭仓库、回到农场首页；本轮其它动作已完成时，按工具文档调用farm_window.py close并确认farm_closed。若库存核对是开工前置，核验完可按已授权任务继续，不重复开场。

失败时保留本次目录和pending，不盲目重扫或清标记。部分截图不等于全量读取；数据/文档写入中断不重复叠加差额，先核对实际文件。未知界面/焦点/截图失败按execution-tools§4取证与安全退出。采集图片仅限本轮，未来轮次须重新捕获。

现场验收记录见[阶段归档](archive/neat/2026-11-12-continuous-farm-trial.md)，返回值/异常用例测试见`tests/test_inventory.py`。只有用户明确要求验收或保留的未验证自然场景才列入 Todo；其他未验证边界不自动登记，也不以既往样本保证所有新品或未来主题。
