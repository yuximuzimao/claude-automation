# Codex Local Config Preference

Codex startup should stay lightweight in `/Users/chat`.

- `.codex/config.toml` intentionally has no external MCP servers configured.
- `features.apps = false` intentionally disables the empty `codex_apps` startup channel.
- Re-enable `openaiDeveloperDocs` only when OpenAI API documentation is needed, and disable it again after the task if it is not a durable requirement.
- OpenClaw is fully uninstalled as of 2026-06-02: `/Users/chat/.openclaw` was deleted, and `/Users/chat/.zshrc` has no OpenClaw completion source. Do not treat `.openclaw` as an available local config directory.

## Codex plugin SessionEnd timeout warning

If startup prints `clamping SessionEnd hook timeout to 3s in .../hooks/hooks.json`, the installed `codex-plugin-cc` declares a 5-second `SessionEnd` timeout while Codex allows at most 3 seconds. Change only the warning's installed-cache file to `"timeout": 3`; keep `SessionStart` at 5 and do not disable `SessionEnd`, because it cleans up broker sessions and jobs. Keep the marketplace checkout clean so upgrades continue to work. Full diagnosis, commands, verification, and upgrade caveat: `/Users/chat/claude/docs/codex-plugin-hook-timeout.md`.
