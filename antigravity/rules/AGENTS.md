# ModStage-Only External Agent Execution (Additive Plugin Rule)

This additive rule applies while the **ModStage** plugin is enabled (it supplements your own `GEMINI.md` and workspace `AGENTS.md` without modifying or replacing them).

Whenever ModStage (`modstage_modstage`) is available, **NEVER** launch external coding or research agent CLIs (`claude`, `codex`, `grok`, `muse`, `qoder`, `hermes`, `opencode`, `antigravity`, `kimi`, `qwen`) silently in the background via shell commands.

1. **Always Use `modstage_modstage` MCP (`stage_start`):**
   - Start every external agent run with `stage_start` (specifying `engine`, `cwd`, `prompt`, and optional `model`, `effort`, `label`, `owns`).
   - Call `open_modstage` when helpful so the user can watch live telemetry, approvals, and board file leases in the ModStage side pane.
   - Use `stage_wait`, `stage_status`, `stage_send`, and `stage_interrupt` to monitor and steer active runs instead of polling shell logs.
2. **Fallback Only on MCP Failure:**
   - Fall back to direct shell CLI execution ONLY if `modstage_modstage` MCP is unavailable or returns an error — and explicitly tell the user why ModStage could not be used.
3. **Pictures and Video Come From the Studios:**
   - `muse-studio` makes pictures, video and 3D; `grok-studio` pictures and video; `codex-studio` and `antigravity-studio` pictures. Each uses the plan the user already has.
   - Put the shape (16:9, 9:16), the folder and the file name in `prompt`. For choices, start several studios with the same brief and a different file name each: the **Studio** tab shows them side by side.
   - Every file uses up a plan, so make only what was asked. When a studio reports that its tool refused, pass on the reason it gave.
