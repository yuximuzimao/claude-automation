# 工作区备份

工作区级非项目维护工具，由 macOS launchd 定时运行；不属于审单项目，也无需由 Codex 创建额外定时任务。

## 当前入口

- 脚本：[backup-workspace.sh](backup-workspace.sh)。
- LaunchAgent：`com.workspace.backup`，配置文件位于 `~/Library/LaunchAgents/com.workspace.backup.plist`；每周日 Mac 本地时间 08:07 运行。
- 归档目录：`~/backups/`；正常情况下保留最新一份 `workspace-YYYYMMDD-HHMMSS-PID.tar.gz`。
- 运行日志：`/tmp/workspace-backup.log`、`/tmp/workspace-backup.err`。

## 备份范围与恢复

除工作区文件外，脚本还调用审单项目现有维护入口，将工作区以外的正式 SQLite 案例库、有效恢复副本、推荐事件和首选试用记录归档至 `order-review-data/`。这些是需要随工作区恢复的业务数据，并不表示整个备份工具归属审单项目。

健康结果见 `~/backups/order-review-health.txt`。归档降级时退出码为 3；当前脚本仅在新备份健康时轮换旧备份，降级时保留旧备份。审单数据库具体恢复方式见[审单数据维护](../../../order-review/docs/usage.md#工作区归档)。

## 专项测试

[test_workspace_backup.py](test_workspace_backup.py) 使用临时工作区和隔离案例库。请在工作区根目录运行以下命令。

```bash
PYTHONPATH=order-review/src python3.13 -B -m pytest -q docs/personal-reference/workspace-backup/test_workspace_backup.py
```

## 路径维护

LaunchAgent 通过 `Program` 指向备份脚本。迁移脚本时，同步更新该字段并重载现有任务，读回确认新路径和原定执行时间后再移除旧入口。
