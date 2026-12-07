# ModStage Architecture

Qualixar ModStage applies **AI Reliability Engineering** to multi-agent coding: instead of firing blind shell commands and hoping agents don't overwrite each other, every CLI run is observable, steerable, lease-checked on writes, and isolated per session.

## 1. Three Surfaces, One Local Bridge

All three user-facing surfaces share a single zero-dependency Python 3.10+ HTTP bridge bound strictly to `127.0.0.1:47321`:

| Surface | Entry Point | Transport & UI |
|---|---|---|
| **Google Antigravity Native Plugin** | `antigravity/bin/modstage-mcp-app` | SEP-1865 MCP App (`ui://modstage/panel.html`, `aux_pane` + `global`) with Preact UI and zero-token `app_*` polling |
| **Claude Code Mod** | `hooks/register.tsx` | Native Claude Code mod (`($, e, next)`), status band, tabbed pane, and `guard.ts` edit/bridge guards |
| **Standalone Browser & Terminal** | `modstage-cli ui` / `modstage-cli watch` | Localhost Web UI (`web_ui.py` with per-launch nonce + strict CSP) and stdlib `curses` TUI (`tui.py`) |

- **Coming Next — OpenAI Codex Host Plugin:** Native Codex host integration so Codex can orchestrate all 10 CLIs over the same ModStage bridge, workspace board, and telemetry layer.

## 2. Hierarchical `Workspace → Session` Scope

In Antigravity and `modstage-cli ui`, the top scope bar enforces a clean hierarchy:

1. **Workspace (`#wsSel`)** scopes the active folder (`All workspaces` or a specific project root).
2. **Session (`#sessionSel`)** filters child-CLI runs (`host_session_id`), Needs-you approvals, and telemetry to `Auto · latest active`, `All sessions in folder`, or any pinned Antigravity session.
3. **Cross-CLI Board** coordinates file leases (`claims.py` / `board.py`) and peer messages across agents working in the selected workspace folder.

## 3. Canonical Token & Cache Telemetry

- **Child-CLI Runs (`_usage_totals`)**: Canonical inclusive `input` (`cached <= input`). `cache_hit_pct = 100 * cached / input`. Adapters for `codex`, `claude`/`qoder` (`cli_stream.py`), `muse`, `acp`, and `stream_json` (`agy`) all normalize to inclusive `input`.
- **Antigravity Host Session (`antigravity_telemetry.py`)**: Reads local `conversation_summaries.db` and `brain/<id>/.system_generated/logs/transcript.jsonl` read-only with an `(mtime_ns, size)`-keyed bounded cache (64 entries, zero LLM tokens). Transcript `input_tokens` is exclusive of `cache_read_tokens`, so `total_in = input_tokens + cache_read_tokens`.

## 4. Security & Isolation Model

- **Bridge Token (`~/.modstage/token`, `0o600`)** + **Per-Session Secret (`X-ModStage-Session`)**: Stored as SHA-256 owner hashes in memory; knowing a session ID never grants access to another session's runs.
- **Per-Run Board Token (`X-ModStage-Run-Token`)**: Agents can only update their own board status and claims; they cannot read or approve another session's inbox.
- **UI-Only Approvals**: `stage_decide` is refused on the MCP App; approvals must be clicked by the user (`app_decide`) or decided explicitly in Claude chat.
- Verified before every release with `scripts/isolation-gate.py` (**37/37** adversarial checks).
