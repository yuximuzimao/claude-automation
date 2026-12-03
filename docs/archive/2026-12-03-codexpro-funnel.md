# 2026-12-03 黑苹果 CodexPro 公网入口核验

在 Intel 黑苹果（macOS 26.3.1）上，Tailscale Personal 套餐和官网 Standalone 1.104.7 的端口转发已通过 ChatGPT 实测。日常启动、切换和普通网站示例见[本地网站的公网 HTTPS 入口](../personal-reference/public-https-tunnels.md)。本次范围仅限黑苹果。

## 确认 ChatGPT 走的是哪条隧道

第一次调用返回了 `authEnabled: true`，但随后查看「CodexPro Funnel 临时测试」的 URL 栏，发现保存的是 ngrok 开发域名。这次调用只验证了 ngrok。

第二次从专用 Funnel 终端复制完整链接，创建「CodexPro · ts.net 核验」。在该插件设置中确认服务器域名为 `.ts.net`、路径为 `/mcp` 后，从同一个插件调用 `server_config`，返回 `authEnabled: true`、`toolMode: full`。调用期间，本机连接表记录到 Tailscale 网络扩展与 `127.0.0.1:8787` 双向传输，没有观察到 ngrok 向该端口传输数据。核验只使用进程及字节计数。

## 独立服务测试

以下为公网 DNS 生效后的最后一轮，目标是仅绑定回环地址、使用独立测试凭据的 HTTP 服务。

| 项目 | 黑苹果直连 | 经 Clash 代理 |
| --- | --- | --- |
| HTTPS GET，新建连接 | 5/5 成功，中位 1.01 秒 | 5/5 成功，中位 1.25 秒 |
| 有凭据 POST / 匿名请求 | `200` / `401` | `200` / `401` |
| 持续 60 秒的 SSE | 13 条逐条到达，首条 1.05 秒 | 13 条逐条到达，首条 1.41 秒 |
| 客户端断开后携带末条事件 ID 重连 | 从第 3 条续收，无缺失或重复 | 从第 3 条续收，无缺失或重复 |

首次发布遇到 DNS 空结果缓存，代理路径早期出现过 TLS 提前关闭和超时，DNS 生效后复测通过。以上是短时测试，长期稳定性和高并发容量未测。连接后新增 `utun4`，IPv4、IPv6 默认出口仍为 `en0`，主 DNS 服务器与安装前一致。临时服务和对应转发在测试结束后已关闭。

## 两个快捷命令的权限

对照原启动脚本和两个入口的启动参数，确认有效目录为 `~/claude`、`~/.codex/skills` 和 `~/.config/superpowers/worktrees`。早期 Funnel 启动漏掉的 worktrees 已补齐。保存清单中当时缺失的项目目录仅在启动时跳过，原清单保留。

用 `codexpro2` 重启后，ChatGPT 从新实例读回 3 个有效目录、`writeMode=workspace`、`bashMode=full`、`toolMode=full`、`codexSessions=metadata`、`inheritEnv=false`、`maxSearchResults=1000`、`authEnabled=true`。ngrok 入口的权限按启动参数核对，本轮权限复核没有重新启动 ngrok。
