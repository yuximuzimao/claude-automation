# Codex Local Skills

As of 2026-06-02, `/Users/chat/.codex/skills` includes these locally installed KKKKhazix skills from `https://github.com/KKKKhazix/khazix-skills`:

- `neat-freak`: Trigger on `/neat`, `/sync`, `整理一下`, `同步一下`, `收尾`, or similar end-of-session knowledge cleanup requests.
- `hv-analysis`: Trigger when the user asks for 横纵分析, deep research, product/company/concept/person research, competitive analysis, or wants to systematically understand something.
- `khazix-writer`: Trigger when the user asks for公众号长文, 写稿子, 按卡兹克风格写, or to turn materials into a long-form article.
- `aihot`: Trigger when the user asks for current AI news, AI HOT, AI 日报, AI 热点, recent OpenAI/Anthropic/Google releases, AI papers, model/product releases, or AI industry updates. It uses the public `aihot.virxact.com` API and requires a browser-like User-Agent for `/api/public/*`.
- `storage-analyzer`: Trigger when the user asks about disk/storage cleanup, 存储分析, 磁盘满了, C 盘满了, 清理空间, or what is taking space. Its scan phase is read-only; destructive cleanup actions require explicit user confirmation.

Do not duplicate this inventory into `/Users/chat/AGENTS.md`; that file should stay focused on durable behavior rules rather than installed-skill history.
