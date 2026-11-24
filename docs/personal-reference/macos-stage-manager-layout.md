# macOS 台前调度布局

当前机器的精确 Stage Manager 画面成员、窗口标题、坐标和尺寸属于本机桌面快照，保存在本机私有文件 `macos-stage-manager-layout.private.md`，不纳入 Git。

恢复时先核对显示器与逻辑分辨率，再按 Bundle ID 和窗口标题识别成员；窗口标题和缩略图顺序可能随使用变化，不应只依赖历史窗口 ID。精确几何数据仅以本机私有快照为准。
