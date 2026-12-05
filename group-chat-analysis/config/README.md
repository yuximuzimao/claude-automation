# 本机配置

本目录只保存可版本化的配置说明/示例。

真实目标群名、窗口偏好等本机配置写入：

`config/local.json`

该文件已被项目 `.gitignore` 忽略。

当前最小结构：

```json
{
  "window": {"x": 0, "y": 0, "width": 1200, "height": 800},
  "scroll_pixels": 630,
  "groups": [
    {
      "group_key": "stable-local-key",
      "history_title": "聊天记录窗口的精确标题"
    }
  ]
}
```

`history_title` 填 QQ 群全名，供主窗头部和历史窗核验。成员数由 QQ 界面动态显示，配置只填写群名。现用群和 key 见[单日采集](../docs/OPERATING-SOP.md#2-单日采集)。

现役「留一行」按[采集规则](../docs/rules/capture.md#滚动)从实际正文区计算步长。`scroll_pixels` 仍是配置格式中的旧字段。
