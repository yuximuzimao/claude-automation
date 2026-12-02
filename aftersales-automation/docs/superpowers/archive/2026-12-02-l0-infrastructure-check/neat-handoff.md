# L0 基础设施检查修复归档

归档日期：2026-12-02。记录测试工具自身的两个缺陷及修复，不涉及售后生产业务逻辑。

## 问题与根因

`node test.js l0` 用于检查 Chrome DevTools Protocol（CDP）连通性、鲸灵/ERP 标签页存在与登录状态，以及售后 CLI `list` 是否可用。

### 1. 标签页 ID 属性取错

`cdp.getTargets()` 返回 Chrome `/json` 的原始 target 对象，标签页标识字段是 `id`。现役 `lib/targets.js` 也一直用 `jl.id` / `erp.id`，并将其保存为 `jlId` / `erpId` 后传给 CDP。

但 `test/runner.js` 的 `runL0()` 误用了 `jl.targetId` 和 `erp.targetId`。两个属性在原始对象中不存在，实际传入 `cdp.eval()` 的值为 `undefined`，因此登录检查无法连接到对应标签页。鲸灵检查异常还会中断同一个 CDP 检查块，导致 ERP 登录检查也被跳过。

修复：将两处读取改为 `jl.id` 和 `erp.id`。保留 Chrome 原始对象结构和 CDP 函数参数命名，不增加适配字段。

### 2. L0 失败未传递进程退出码

`runL0()` 已返回布尔值并打印完整检查结果，但 `test.js` 原先只执行 `await runL0()` 后正常返回。于是即使报告显示“L0 未全过”，Node 进程仍可能以退出码 `0` 结束。

修复：入口改为 `process.exitCode = (await runL0()) ? 0 : 1`。成功返回 0，任一检查失败返回 1；异常仍由现有 `main().catch()` 返回失败码。

## 修改内容

- `test/runner.js`：鲸灵和 ERP 登录检查均使用 Chrome target 对象的 `id`。
- `test.js`：将 `runL0()` 的布尔结果映射为进程退出码。
- `docs/ops-testing.md`：明确 L0 检查范围、成功/失败退出码，以及自动调用方必须检查退出码。
- 本归档文件与 `docs/superpowers/archive/README.md`：记录历史原因和验收结果。

没有修改 `lib/` 生产业务模块、浏览器操作逻辑、账号数据、工单队列或执行账本。

## 验证结果

- 真实环境运行 `node test.js l0`：8 个 Chrome targets；CDP 连通、鲸灵 target、ERP target、鲸灵登录、ERP 登录、CLI `list` 全部通过；进程退出码 0。
- 模拟 target 列表为空：L0 正确报告鲸灵和 ERP target 缺失，并以退出码 1 结束，验证失败结果能够传递给自动调用方。
- `npm test`：652/652 通过，12 个 test suites 全部通过。
- `git diff --check`：通过。

本次只修改测试入口和测试指南，不修改 `lib/`，因此无需重启售后服务。L0 是按需运行的真实浏览器环境检查，不属于 `npm test` 的单元测试集合。

## 当前约定

运行 `node test.js l0` 时，既要查看控制台每项检查结果，也要检查进程退出码。自动化调用方不得只依赖输出文本判断通过。
