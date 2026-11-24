# Claude/Codex Handoff Protocol

When the user asks to save a plan for Claude, ask Claude to audit, or hand work to Claude, Codex must create a shared handoff in the active project:

- Full text: `docs/codex-handoff/{project}-{action}.md`
- Inbox: append one object to the `pending` array in `docs/codex-handoff/inbox.json`
- Inbox fields: at least `id`, `project`, `action`, `file`, `summary`, `from:"codex"`, `timestamp`, and `status:"unread"`
- User-facing close: `可以让 Claude Code 查看 docs/codex-handoff/ 里的协作请求`

Claude Code reads `inbox.json` on SessionStart and only injects a short notification if `pending` entries exist. Claude Code can also send requests back through the same inbox using `from:"claude"`. Codex does not directly call Claude; shared files are the coordination channel.
