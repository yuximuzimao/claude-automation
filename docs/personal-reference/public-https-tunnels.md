# 本地网站的公网 HTTPS 入口：ngrok 和 Tailscale Funnel

两种方式都能把公网 HTTPS 请求转发给本机的 HTTP 服务。黑苹果上的实际用途是让 ChatGPT 访问 CodexPro。普通网页和 Webhook 也可以用同样的方式发布。

## 黑苹果上的 CodexPro

在新终端中输入下列命令之一，两者共用 `127.0.0.1:8787/mcp`。

| 公网入口 | 启动命令 | 在 ChatGPT 里认哪个地址 |
| --- | --- | --- |
| ngrok | `codexpro` | 本机 ngrok 开发域名，形如 `https://<开发域名>.ngrok-free.dev/mcp` |
| Tailscale Funnel | `codexpro2` | `https://<设备名>.<tailnet>.ts.net/mcp`，黑苹果已核验的插件名为「CodexPro · ts.net 核验」 |

1. **启动或切换。** 保持所选命令的终端窗口运行。切换时，先在原窗口按小写 `q` 释放端口，再运行另一条命令。
2. **复制连接地址。** 看到 `CodexPro ready` 后，在**本次启动的窗口**按小写 `c`。把完整地址粘贴到对应 ChatGPT 插件的「服务器 URL」，保留问号后的鉴权参数。使用这种链接时，ChatGPT 选「无需身份验证」，由 CodexPro 校验链接里的凭据。完整链接仅用于连接，文档只保存无凭据的地址示例。
3. **核实实际走哪条路。** 在 ChatGPT 插件设置中核对**保存的 URL 域名**，再从同一个插件发起一次只读 `server_config` 调用。插件名称可以自定义，两条路都能返回 `authEnabled: true`。这个字段说明后端鉴权已开启，匿名请求应返回 `401`。

**权限随 CodexPro 配置走。** 两个快捷命令定义在 `~/.zshrc`，共用本机启动器 `~/.local/libexec/codexpro-full` 和工作区保存的配置。启动器显式加入 `~/.config/superpowers/worktrees`，并加载保存清单里实际存在的目录。缺失目录恢复后，下次启动会重新纳入。需要复核权限时，用 `server_config` 查看有效目录数、读写模式、Bash、工具集和会话访问范围。[2026-12-03 黑苹果实测与权限核对](../archive/2026-12-03-codexpro-funnel.md)

## 给其他本地网站使用

以已在 `127.0.0.1:3000` 运行的网站为例，先在本机确认页面能打开，再任选一条命令。公网访问会到达这个网站，私有页面需要保留网站自身的登录或鉴权。

| 方案 | 黑苹果上的前台命令 | 访问方式 |
| --- | --- | --- |
| ngrok | `ngrok http http://127.0.0.1:3000` | 使用终端显示的 HTTPS 地址。若要沿用账号分配的固定开发域名，先确认它没有用于其他服务。 |
| Tailscale Funnel | `/Applications/Tailscale.app/Contents/MacOS/Tailscale funnel --https=8443 http://127.0.0.1:3000` | 使用终端显示的 `https://<设备名>.<tailnet>.ts.net:8443`。示例选用空闲的公网端口 8443，可与 CodexPro 的 443 分开。 |

普通网页沿用网站自己的路径，例如 `/`。`/mcp` 是 CodexPro 的接口。以上两个前台隧道都可用 `Ctrl+C` 结束。Funnel 首次使用需要为 tailnet 启用 MagicDNS、HTTPS 证书和 Funnel 权限，首次公网 DNS 生效可能需要约 10 分钟。[ngrok 快速开始](https://ngrok.com/docs/start) · [Funnel 使用说明](https://tailscale.com/docs/features/tailscale-funnel) · [Funnel 命令](https://tailscale.com/docs/reference/tailscale-cli/funnel)

**怎么选。** 按 2026-12-03 核对的官方规则，ngrok 免费版每月有 20,000 个 HTTP 请求。对频繁的小型工具调用，Funnel 是本机已验证的替代入口。它有不可调的带宽限制，官方限制页未列出同类月请求次数上限。Personal 免费套餐适用于非商业用途。[ngrok 免费额度](https://ngrok.com/docs/pricing-limits/free-plan-limits) · [Funnel 限制](https://tailscale.com/docs/features/tailscale-funnel#requirements-and-limitations) · [Tailscale 套餐](https://tailscale.com/pricing)
