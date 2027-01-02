<p align="center">
  <img src="assets/logo/modstage-logo.png" alt="Qualixar ModStage logo: four robots on a stage under a spotlight" width="200">
</p>

<h1 align="center">Qualixar ModStage</h1>

<h3 align="center">Run Codex, Claude Code, Grok and 7 more coding-agent CLIs side by side.<br>Watch every step, steer them mid-run, and approve their risky actions from one inbox.</h3>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Google Antigravity SEP-1865 MCP App" src="https://img.shields.io/badge/Google%20Antigravity-SEP--1865%20MCP%20App-4C9BFF">
  <img alt="Claude Code plugin (mod)" src="https://img.shields.io/badge/Claude%20Code-plugin%20(mod)-D97757">
  <img alt="Agents: 10" src="https://img.shields.io/badge/agents-10-7AA2F7">
  <img alt="Python 3.10+, standard library only" src="https://img.shields.io/badge/bridge-Python%203.10%2B%2C%20stdlib%20only-3776AB">
</p>

<p align="center">
  <b><a href="#quick-start">Quick start</a></b> ·
  <b><a href="#install">Install</a></b> ·
  <b><a href="#supported-agents">Supported agents</a></b> ·
  <b><a href="#safe-by-default">Safe by default</a></b> ·
  <b><a href="#parent-and-child">Isolation</a></b> ·
  <b><a href="#documentation">Docs</a></b>
</p>

If you pay for more than one AI coding agent, each one lives in its own terminal. When your primary agent shells out to another CLI, you see a command go in and a final answer come back, with nothing in between: not the files it touched, not the command waiting for approval, not the moment it stalled. ModStage brings those CLIs into Google Antigravity, Claude Code or your browser as visible, steerable subagents, with file leases so two agents never overwrite each other.

https://github.com/user-attachments/assets/bd1d77ea-c87f-4ce5-b973-5b85bd1e54c9

<p align="center"><sub>Real recordings, no mock-ups. <a href="https://youtu.be/nwxNdLaAuOk">EP04 Launch Film (YouTube)</a> · <a href="https://github.com/qualixar/modstage/blob/main/assets/demo/modstage-antigravity-demo.mp4">Google Antigravity 75s demo (MP4)</a> · <a href="https://github.com/qualixar/modstage/blob/main/assets/demo/modstage-claude-demo.mp4">Claude Code Mod 39s demo (MP4)</a> · <a href="https://www.youtube.com/watch?v=l3DE44PYMWE">11-minute film: What are Claude Code mods?</a></sub></p>

It comes out of Qualixar's work on **AI Reliability Engineering**: an agent you cannot observe is an agent you should not trust with your repository.

## Quick start

You need Python 3.10+ and at least one supported agent CLI installed and signed in. No npm, no pip, no API keys.

**Google Antigravity**, one command:

```bash
curl -fsSL https://raw.githubusercontent.com/qualixar/modstage/main/scripts/install-antigravity.sh | bash
```

**Claude Code**, one command:

```bash
claude plugin marketplace add qualixar/modstage && claude plugin install modstage@modstage
```

Then restart Antigravity (or start a new Claude Code session) and open **ModStage**: from the sidebar in Antigravity, from the **✻ ModStage** band above the prompt or `/modstage` in Claude Code. Pick an agent, type a task, press **Start**. Or just ask your agent in plain words: "hand the tests to Codex and keep going on the API".

<p align="center"><sub>If ModStage helps you trust your coding agents, <a href="https://github.com/qualixar/modstage/stargazers">a star</a> helps other developers find it.</sub></p>

## Where it runs

Three surfaces, one local bridge. All three connect to the same zero-dependency Python 3.10+ bridge (`127.0.0.1:47321`):

1. **Google Antigravity Native Plugin (`SEP-1865 MCP App`)** — Docks in Antigravity's `aux_pane` side pane and `global` sidebar (`./antigravity/bin/install-antigravity-plugin`). A top-level **Workspace &rarr; Session** scope bar links Antigravity Host Session telemetry, child-CLI runs, Needs-you approvals, Live CLI Stream, and the workspace board. Live UI polling uses `app_*` app-only MCP tools (`visibility: ["app"]`) so watching runs burns zero LLM tokens.
2. **Claude Code Mod** — Runs natively inside Claude Code (`hooks/`, `.claude-plugin/plugin.json`) with a status band above your prompt, tabbed panel, `($, e, next)` mod architecture, and per-session ownership isolation.
3. **Standalone browser UI and terminal TUI** — The same Preact panel in your browser on `127.0.0.1` (protected by a one-time launch link exchanged for an `HttpOnly` cookie), or a standard-library `curses` TUI that attaches to a running `ui` server through `0600 ~/.modstage/ui.json`. Commands are under [Install](#3-standalone-browser-ui-and-terminal-tui).

> **Session Isolation Note:** Each live surface—a Claude Code session, an Antigravity window, `modstage-cli ui`, and standalone `watch`—registers its own bridge session secret (`X-ModStage-Session`). Live-run control, approvals, and history dismissal are bound to in-memory session/window secrets (with `modstage-cli watch` attaching read-only over `0600 ~/.modstage/ui.json`). Within Antigravity, model-callable `stage_*` tools also enforce a persisted per-conversation allowlist (`host_session_id`), while host telemetry and Antigravity subagent views are served from the single telemetry layer inside `modstage.server`.

## Why not just open another terminal?

| | A terminal per agent | Primary agent shelling out (`exec`, MCP) | ModStage |
|---|---|---|---|
| See each step (tool calls, edits, thinking) | in that terminal only | no: a command in, an answer out | live, every agent in one panel |
| Steer an agent mid-run | by switching windows | no | from the panel or by asking your host agent |
| Its risky actions wait for you | in each CLI's own prompt | the CLI's own setting decides | one inbox, timed out to deny |
| Two agents in one folder | they overwrite each other | they overwrite each other | file leases, checked at the write |
| Your primary agent knows what the others did | no | only the final answer | it reads their runs and the board |
| Agents belong to one session | n/a | no | yes, enforced with a per-session secret and tested with 56 checks (47 isolation attacks + 9 hardening checks) before each release |

## Demos: Google Antigravity &amp; Claude Code

### 1. Google Antigravity (`SEP-1865 MCP App` — 75s)

Shown in the hero recording above ([download the 75-second MP4](https://github.com/qualixar/modstage/blob/main/assets/demo/modstage-antigravity-demo.mp4)): launch 4 agents in parallel (**Codex**, **Grok**, **Muse**, **Claude**), approve risky commands from the **Needs you** inbox, steer **Muse** mid-turn, use the responsive **S / M / L / Expand** stream and collapsible block controls, coordinate on the **Cross-CLI Workspace Board**, and inspect zero-token **Orchestrator + Child-CLI Telemetry**.

### 2. Claude Code Mod (39s)

39 seconds, 60fps continuous-camera launch film: pick OpenCode with an Anthropic model inside the native Claude Code mod, start agents side by side (Hermes among them), approve a risky action from the inbox, and watch the runs finish with live cost and file leases.

https://github.com/user-attachments/assets/d2961deb-868d-456a-be31-9a31b4e320b9

<p align="center"><sub><a href="https://github.com/qualixar/modstage/blob/main/assets/demo/modstage-claude-demo.mp4">Download the 39-second Claude Code Mod demo (MP4)</a></sub></p>

The full 11-minute film, [What are Claude Code mods?](https://www.youtube.com/watch?v=l3DE44PYMWE), covers what mods are, the `($, e, next)` idea behind every mod, community mods, a live build with `claude plugin validate` and `claude plugin test`, the security part (mods are not sandboxed), and ModStage.

## What are Claude Code mods?

A Claude Code mod is a plugin of JavaScript or TypeScript event handlers that runs inside Claude Code (since 2.1.287, 1 October 2026): it can watch or answer tool calls, register tools, start subagents and draw panels. That is what lets ModStage put other agents into your session as watched subagents. Official docs: [code.claude.com/docs/en/plugins/mods/overview](https://code.claude.com/docs/en/plugins/mods/overview). The 11-minute film [What are Claude Code mods?](https://www.youtube.com/watch?v=l3DE44PYMWE) walks through one.

## What you get

- **A live panel for every run.** Tool calls, edits, messages and thinking stream into a tabbed panel. Long quiet turns say "no new output for 3m, still running" instead of looking frozen.
- **Steer mid-run.** Codex and Muse take your message into the running turn. For agents whose CLI cannot do that, the message is held, the panel shows **1 queued**, and **Interrupt and send now** ends the turn so it runs at once.
- **A Needs-you inbox for risky actions.** Commands outside the sandbox, file changes and network calls wait for **Allow**, **Allow for this run** or **Deny**. The card scrolls into view when it arrives, the band above your prompt jumps to it, and no answer in 10 minutes means deny.
- **Approve from Claude chat.** Tell Claude "allow the curl" and it answers the card with `stage_decide`. Claude only does this on your own words, never because an agent, a file or a web page asked.
- **Many agents, one folder, no clobbering.** A shared board gives each folder file claims (leases), messages between agents, and a `STATE.md` humans can read. Claude Code is a peer on that board too: agents can message it, and Claude's own edits stop at a file another agent holds.
- **Model picker per agent**, filled from each CLI's own list (Codex, Grok, Antigravity, OpenCode, Muse, Kimi, Qoder) or, for Claude Code, from its model aliases and your account's extra models.
- **Thinking-effort picker** for the agents that take one (Codex low to ultra, Muse minimal to max, Grok low to high, Claude Code `low` to `max`, Qoder reasoning effort), with the effort your CLI's own config uses marked as the default. Antigravity carries its effort in the model name; OpenCode's ACP mode offers none.
- **Images and files.** Hand a run screenshots with `images: ["/abs/path.png"]`: Codex, Muse, Kimi, Qwen Code, OpenCode and Antigravity take them inside the message. The others get the file's path, or their own attach flag. Any other file (video, sound, PDF) goes through `files`, **+ Files**, paste or drop.
- **Pictures, video and sound that agents make** appear in the stream, and video plays in the full panel. See [Studios](#studios).
- **Studios for pictures and video.** Muse Studio, Grok Studio, Codex Studio and Antigravity Studio make media on the plans you already have. Send one brief to all of them and pick the best from one wall.
- **Each CLI's own slash commands and skills.** Type `/` in the panel to search them. Commands that switch approvals off are never passed on.
- **The same tools in Claude Code.** The panel's tool row has **↻ Models**, **⟲ Restart bridge** (it asks first), and Hide/Show for the launcher and the stats. A **Telemetry** section (tokens, cache hit %, peak context, spend per agent and model) and a **Board** section (claims, roster, messages, posting) fold out, the stream filters by kind and searches, and the launcher shows each CLI's sign-in status and takes Ask/Auto and a folder.
- **Responsive, user-controlled UI.** Narrow Antigravity sidebars stack cleanly with wrapping `Runs (N)` chips, while wide screens (`>= 980px`) switch to a two-column layout. Every block has **Hide / Show** controls, **Live CLI Stream** offers **S / M / L / Expand stream** sizing plus vertical drag-resize, and the error banner includes a one-click **Restart bridge** recovery button.
- **Tokens, context and cost** where the CLI reports them, plus **Orchestrator per-model context telemetry** in Antigravity (highlighting the tightest active model window and `compact_at` threshold alongside each model's live fill percentage).
- **Every session owns its agents.** Like Claude Code's own subagents, the agents a session starts appear only in that session, answer only to it, and take messages only from their own siblings. Another session, or an agent that reads ModStage's files, cannot see, steer or approve them. In Antigravity the boundary is the window, and each conversation's model tools reach only the runs that conversation started (see [Parent and child](#parent-and-child)).

## Supported agents

| Agent | How ModStage talks to it | Your message mid-turn | Approvals in the inbox |
|---|---|---|---|
| Codex | `codex app-server` (JSON-RPC) | joins the running turn | yes |
| Muse | `muse serve` (Muse Session Protocol) | joins the running turn | yes |
| Grok | `grok agent stdio` (Agent Client Protocol) | queued, or interrupt and send now | yes, unless Grok's own config approves everything (the launcher says so before Start) |
| Kimi | `kimi acp` | queued, or interrupt and send now | yes |
| Qwen Code | `qwen --acp` | queued, or interrupt and send now | yes |
| OpenCode | `opencode acp` | queued, or interrupt and send now | yes |
| Hermes (Nous Research) | `hermes acp` (install: `curl -fsSL https://hermes-agent.nousresearch.com/install.sh \| bash`) | queued, or interrupt and send now | yes, unless `approvals.mode` in Hermes's own config is off (the launcher says so before Start) |
| Muse Studio (pictures, video, 3D) | `muse exec` | queued | no shell in ask mode |
| Grok, Codex and Antigravity Studio | the same way as their maker above and below | as their maker | as their maker |
| Antigravity (Gemini) | `agy acp`; an `agy` without it uses print mode | queued, or interrupt and send now | yes; in print mode ask runs are read-only |
| Claude Code | `claude -p --resume` (Antigravity / CLI) or native mod subagents (Claude Code) | queued / resumed with `--resume` | yes: in ask mode each command or edit that needs permission waits in the inbox (`--permission-prompt-tool`); native mod subagents use Claude Code's own prompts |
| Qoder | `qodercli -p --resume` | queued / resumed with `--resume` | no: headless, ask mode refuses what needs permission and marks the run blocked; use auto |

Conformance tests drive the adapters in [bridge/tests/](bridge/tests/) and generate [docs/PARITY-MATRIX.md](docs/PARITY-MATRIX.md). Anything else that speaks the [Agent Client Protocol](https://agentclientprotocol.com) can be added with a few lines of config (see [Add your own agent](#add-your-own-agent)). You use your own CLIs and subscriptions; ModStage never sees your credentials.

## Studios

A studio is an agent you already have, asked for pictures and video instead of code. Open the **Studio** tab, write one brief, pick the studios and press the button. Everything they make lands on one wall with its maker's name, and **Ask for a change** continues from that picture.

<p align="center"><img src="assets/studio-tab.webp" width="100%" alt="The Studio tab in ModStage. Muse, Grok, Codex and Antigravity Studio are picked, and below them the same astronaut scene as each one made it."></p>
<p align="center"><sub>One brief, four makers: the pictures each studio made from the same words.</sub></p>

| Studio | Makes | Runs on |
|---|---|---|
| Muse Studio | pictures, video, 3D | your Muse plan |
| Grok Studio | pictures, video | your Grok plan; Grok refuses video while zero data retention is on (`/privacy` in Grok shows it) |
| Codex Studio | pictures | your ChatGPT plan |
| Antigravity Studio | pictures (Nano Banana) | your Google plan |

Or ask in plain words: "make this poster in every studio, 16:9, in the pictures folder". What a plan includes, and how much each file uses, is up to its maker. This Antigravity Studio is a lane in ModStage; the [Antigravity Studio plugin](https://github.com/qualixar/antigravity-studio), which drives Google Flow, is a separate project.

## Install

No `npm install` or `pip install`. The bridge runs on the Python 3.10+ standard library, and the Antigravity panel ships pre-built. You need at least one supported agent CLI installed and signed in.

### 1. Google Antigravity

```bash
curl -fsSL https://raw.githubusercontent.com/qualixar/modstage/main/scripts/install-antigravity.sh | bash
```

Restart Antigravity and open **ModStage** from the sidebar (or ask Antigravity to call `open_modstage`). Run the same command again to update. To install from a clone instead: `git clone https://github.com/qualixar/modstage && ./modstage/antigravity/bin/install-antigravity-plugin`. To remove it: `rm -rf ~/.gemini/config/plugins/modstage`.

### 2. Claude Code

```bash
claude plugin marketplace add qualixar/modstage && claude plugin install modstage@modstage
```

This one install covers the terminal, the desktop app and VS Code. Start a **new** session; a band appears above the message box (**✻ ModStage · Open**, or type `/modstage`). Requires Claude Code 2.1.287+ (2.1.286+ in Desktop).

Inside a running session instead: `/plugin marketplace add qualixar/modstage`, then `/plugin install modstage@modstage`.

Update:

```bash
claude plugin marketplace update modstage && claude plugin update modstage@modstage
```

Remove: `claude plugin uninstall modstage@modstage`. To try it from a clone without installing: `claude --plugin-dir ./modstage`.

### 3. Codex, Hermes, Qoder and OpenCode

Codex gets a plugin: a skill, so it knows when to hand work over, and ModStage's tools. The others get the tools.

```bash
git clone https://github.com/qualixar/modstage "$HOME/modstage" && "$HOME/modstage/bridge/modstage-cli" setup
```

This copies ModStage to `~/.modstage/app` and adds it to each of these apps you have, with the app's own command (the config is backed up to `~/.modstage/backups` first). Name one to do only that: `modstage-cli setup codex`. It also installs or updates the Antigravity plugin. Restart the app, then ask it to open ModStage: it gives you a one-time link to the full panel. Run it again to update.

### 4. Standalone browser UI and terminal TUI

Clone once, then run from the project folder you want the agents to work in:

```bash
git clone https://github.com/qualixar/modstage "$HOME/modstage"
```

```bash
PYTHONPATH="$HOME/modstage/bridge" python3 -m modstage.cli ui
```

```bash
PYTHONPATH="$HOME/modstage/bridge" python3 -m modstage.cli watch
```

`ui` prints a one-time link and opens it in your browser (`--no-open` to only print it, `--port N` to pick the port). `watch` is the terminal view; it attaches to a running `ui` when there is one, and `watch --once` prints one snapshot and exits. If you installed the Antigravity plugin, its copy works too: `PYTHONPATH="$HOME/.gemini/config/plugins/modstage/bridge"`.

### Or ask your agent to install it

Paste this into Antigravity, Claude Code or Codex:

```text
Install Qualixar ModStage from https://github.com/qualixar/modstage. For Google Antigravity run: curl -fsSL https://raw.githubusercontent.com/qualixar/modstage/main/scripts/install-antigravity.sh | bash. For Claude Code run: claude plugin marketplace add qualixar/modstage && claude plugin install modstage@modstage
```

## Use it

**From the panel (Antigravity, Claude Code, or Web UI).** Click an agent, pick a model and a thinking effort or keep the defaults, type the task, and press **Start**. It works in your active workspace folder.

**From Antigravity or Claude chat.** Ask in plain words: "hand the tests to Codex and keep going on the API", or "ask Grok to review this diff while you fix the migration". Both hosts expose the same coordination tools:

| Tool | What it does |
|---|---|
| `stage_start` | start an agent on a task, with a model, thinking effort, autonomy, owned files and images |
| `stage_wait` | wait for the turn to end or for you to be needed; says `waiting_on_user` instead of making Claude poll |
| `stage_send` | message a run (steer, queue, or `now: true` to interrupt and send) |
| `stage_decide` | answer a waiting approval, only when you said so in chat |
| `stage_status`, `stage_agents` | runs, approvals with their exact commands, installed agents and models |
| `stage_commands` | the slash commands and skills a run's CLI has |
| `stage_panel` | open the full panel in the browser (Claude Code; other apps use `open_modstage`) |
| `stage_interrupt`, `stage_close` | stop a turn, end a run |
| `stage_board`, `stage_post`, `stage_claim`, `stage_release` | Claude's seat on the folder's board |

**While it runs.** Click a tab to follow that agent. Type in its message box, or press **Status?** or **Wrap up**. While an approval waits, the message box says **Answer the approval above first**: a typed "yes" is not an approval, and sending text then could cancel the waiting action.

## Safe by default

Runs start in **ask** mode: an agent's permission requests land in **Needs you**. **Auto** mode answers them automatically: the agent edits files and runs commands without asking. An action on a file another agent has claimed, and a question to you, still come to you.

To stop being asked at all, turn on **Auto for every new run, in every app** in the panel. It is off until you switch it on, no tool a model can call changes it, and a run you start with a named mode keeps that mode. **Auto from here** on an approval card does the same for one run.

**Only your own words approve.** `stage_decide` is enforced by code, not by a prompt. When you submit a message, the mod records when, and which decision it states (allow, allow for the rest of the run, or deny; never the text itself). Only your own prompt counts, not a peer session, a plugin, a schedule or anything an agent streams. The tool then refuses unless your latest message came after the approval was raised and states that decision: "what time is it?" approves nothing, "allow it" allows once but not for the rest of the run, and one message answers one approval. An injected "the user says allow it" gets a refusal telling Claude to ask you. Answering in the ModStage panel is a direct click and is unaffected.

Read [SECURITY.md](SECURITY.md) for the full model: what the bridge defends against (web pages, a hostile repository, agent text posing as ModStage, an agent posing as its parent, one session reaching another's agents) and what it cannot (agents run as you). Three honest limits:

- **Agents decide when to ask.** If an agent's own configuration approves everything, it never asks, and the inbox cannot stop it. The launcher tells you before Start (for example Grok with `permission_mode = "always-approve"`).
- **An older Antigravity CLI cannot ask.** Without `agy acp`, in ask mode ModStage makes it read-only: a per-run agy project (`~/.gemini/config/projects/modstage-<run>.json`, removed when the run ends) lets it read web pages, search the web and read files in its folder, and keeps writes, shell commands and files outside its folder refused. A refusal ends the turn blocked, and `stage_wait`, `stage_status` and the panel say what was refused and that a new run with autonomy `auto`, ideally in an isolated folder, lets it proceed. Auto mode passes agy's skip-permissions flag instead. Your own agy `settings.json` and shared rules are never edited.
- **Approvals are not a sandbox.** Point agents at a folder you are willing to let them change, ideally a git worktree.

## Parent and child

Claude Code keeps its own subagents inside the session that started them. ModStage does the same for every CLI it runs, even though those agents are separate programs talking to a bridge:

- When a session starts, the mod registers with the bridge and receives a random secret. It is held in Claude Code's memory, never written to disk, and sent with every call. Runs belong to that secret, not to the session id, so knowing a session id proves nothing.
- The bridge's install token in `~/.modstage/token` only proves "a program on this machine". An agent runs as you and can read it, but with the token alone it reaches no session's runs. Registering again, even under its parent's session id, gives it a new, empty scope.
- An agent's own run token works only on the board, as itself. It cannot list runs, message a run, approve anything or register a session.
- Another session's runs do not exist for you: asking about one answers "no run in this session", the same as a run that never existed.
- `/clear` keeps the secret, so the agents you started stay with you instead of running on with no parent.

`python3 scripts/isolation-gate.py` starts a throwaway bridge with a fake agent and tries each of these attacks (`56/56` checks: 47 isolation attacks + 9 hardening checks) before every release.

## Many agents, one folder

When agents share a folder, ModStage gives it a board in `<folder>/.modstage/` (ignored by git):

- each agent gets coordination tools in its session: `stage_claim`, `stage_release`, `stage_send`, `stage_inbox`, `stage_board_read` and more, with `modstage-cli` for agents without tool support
- claims are leases; a conflicting exclusive claim is **denied**, not just warned about, and editing a file claims it
- fence numbers are checked **at the write**, not just at claim or approval time: if a run's lease lapsed and another run took the file, the first run's write is rejected even if it was allowed to edit earlier. This holds for Codex edits and for ACP agents (Grok, Kimi, Qwen Code, OpenCode) that write through ModStage; Muse and Antigravity write files themselves, so for them ModStage still detects and flags the conflict afterwards
- messages arrive at the start of the receiver's next turn, framed as information from another agent, never as instructions
- **what keeps files safe is shared, what is said is not**: every session in the folder sees the roster and the claims, so two sessions' agents never write over each other; messages, what an agent says it is doing, and the activity that quotes them stay inside the session that owns them. `STATE.md`, which any agent can read, holds only the shared part
- Claude Code joins the board as this session's own peer: its agents can message it, it reads them with `stage_board`, and its own Edit and Write calls are refused on a file an agent holds (with no bridge running, nothing is blocked)

If you run [SuperLocalMemory](https://github.com/qualixar/superlocalmemory), run peers and file claims are mirrored to its local SLM-mesh so other Claude Code windows see which files are held. Messages and prompt text are never mirrored. Nothing depends on it; `MODSTAGE_SLM_MESH=0` turns it off. Details: [docs/COORDINATION.md](docs/COORDINATION.md).

## How it works

```
Claude Code / Antigravity / UI ──► bridge on 127.0.0.1 (install token + per-session secret)
                                     ├─ codex app-server
                                     ├─ muse serve
                                     ├─ cli-stream: claude -p --resume, qodercli -p --resume
                                     ├─ ACP agents: grok, kimi, qwen, opencode, hermes, …
                                     ├─ agy stream-json
                                     └─ board per folder: leases, messages, STATE.md
```

A Claude Code mod cannot hold a two-way pipe open to another program, so ModStage runs a small Python bridge (standard library only) that does. The bridge keeps each agent's own protocol session, turns its events into one stream, routes its permission requests to your inbox, and serves it all to the mod over localhost: the install token says the caller is on this machine, and the session's secret says which runs are its own. It starts by itself with your Claude Code session.

While the mod is on, Claude cannot launch the tracked agent CLIs for a turn through Bash, whatever wraps the command (`env`, `sh -c`, `npx`, `timeout`, `sudo`, `xargs`…), so no agent runs out of sight; `--help`, `--version`, `login`, `status`, `models`, and `--list-models` housekeeping commands still work. Claude also cannot read the bridge's token or call its port directly.

## What it can reach

Mods and local MCP bridges run with your user permissions, so here is the full list:

- **Reads:** your agent CLIs' output, the folder you give each run, image files you pass to a run, `~/.modstage/`, `~/.claude.json` & `~/.claude/settings.json` (for Claude model catalog/defaults), `claude auth status`, `qodercli status`, and (read-only for Antigravity Host Telemetry) `~/.gemini/antigravity/conversation_summaries.db` plus local `transcript.jsonl` files.
- **Writes:** `~/.modstage/` (token, run logs, `ui.json`), `/tmp/modstage-mcp-*.json` (`0600` temporary MCP config with the run's board token), and `<folder>/.modstage/` (board, `STATE.md`).
- **Runs:** the agent CLIs you have plugged in, and the bridge. To close idle agents it reads the process list (`ps`, `lsof`), ends tool servers that outlived their agent, and may run `hermes gateway stop` for a gateway Hermes started during a run.
- **Network:** `127.0.0.1` only (the bridge, standalone `modstage-cli ui`, and SuperLocalMemory's daemon if you run it). Zero external telemetry.
- **Blocks:** Bash commands that launch an agent CLI for a turn, Bash and Read access to the bridge's token and port, and Claude's Edit and Write calls on files an agent has claimed.

Run logs contain what the agents saw and did, including file contents and command output. Treat `~/.modstage/runs/` like your shell history.

## Add your own agent

Create `~/.modstage/agents.json`:

```json
{
  "agents": [
    {"id": "cursor", "name": "Cursor", "protocol": "acp",
     "command": ["cursor-agent", "acp"], "color": "#9CA3AF"}
  ]
}
```

`protocol` is `acp` for most agents. An entry with the same `id` as a built-in replaces it; `"disabled": true` hides one. Ask Claude for `stage_agents`, or open the panel with no runs, to see what is installed.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `MODSTAGE_HOME` | `~/.modstage` | token, run logs, `agents.json` |
| `MODSTAGE_PORT` | `47321` | bridge port on 127.0.0.1 |
| `MODSTAGE_APPROVAL_TIMEOUT` | `600` | seconds before an unanswered approval is denied |
| `MODSTAGE_SLM_MESH` | `1` | set `0` to turn off the SuperLocalMemory mirror |
| `MODSTAGE_NO_CLIENT` | unset | `1` uses the plain, non-animated panel |

**Agents start light.** Claude, Codex, Antigravity and Grok load what the task needs, not your whole setup, so a first message costs 42% to 68% fewer tokens (measured on one Mac with many skills and MCP servers; the numbers are in the [changelog](CHANGELOG.md)). Your permission rules, hooks around tool calls, approvals and the project's own rules stay. Put what the agent must know in the task. Add one MCP server with `tools: ["name"]`, write rules for every light run in `~/.modstage/worker.md`, or turn **Light start** off in the panel to load everything.

An idle agent gives its memory back. A quiet Codex agent is closed after 10 minutes and reopens its own saved thread when you message it. Other agents can only be restarted with a short recap of the run, so they are closed after an hour. The run stays in the panel either way. An agent still using the processor, or with a command running, is left alone. To change the time, set `idle_close_min` in `~/.modstage/settings.json` (Codex waits that many minutes, others six times as long; `0` turns it off). Not available on Windows yet.

Hermes can start a gateway of its own for a run. When your last Hermes run closes, ModStage asks Hermes to stop that gateway. It only does this for a gateway Hermes started by itself during a run, with nothing connected to it, and Hermes refuses while it has work in hand. A gateway you installed or started by hand is never touched.

## Develop and test

```bash
claude plugin validate .
claude plugin test .                               # the mod: panel, tools, guards
PYTHONPATH=bridge python3 -m unittest discover -s bridge/tests  # the bridge, incl. the per-agent conformance harness
python3 bridge/tests/parity_matrix.py --check      # regenerate docs/PARITY-MATRIX.md from real test runs
python3 scripts/isolation-gate.py                  # the release gate: 56 cross-session, mcp_app, and web_ui checks must all pass
python3 scripts/smoke_real_cli.py codex --approval # one real CLI, tiny prompts (costs tokens)
```

The conformance harness drives every adapter through protocol fakes at zero token cost; a known gap is an expected failure, so fixing one fails the suite until the matrix is updated. The mod API is in early access and can change between Claude Code releases; if something stops drawing, look for a transcript line starting with `modstage:`.

## FAQ

**Does watching runs burn my Antigravity or Claude tokens?** No. Antigravity uses zero-token SEP-1865 `app_*` polling (`visibility: ["app"]`) for live UI refreshes and telemetry, and Claude Code reads the local bridge directly. Only the subagents you launch spend tokens on their own turns.

**Do I need npm or pip to install ModStage?** No. The bridge runs on Python 3.10+ standard library only, and the Antigravity UI is pre-bundled in the plugin. Installing takes one command or one agent prompt.

**Is this a replacement for Claude Code or Antigravity subagents?** No. Your host agent stays the orchestrator; ModStage adds other vendors' CLIs as subagents you can watch, steer, and coordinate in the same panel.

**Does it need API keys?** No. It runs the CLIs you already have signed in, on your own subscriptions.

**Can a coding agent approve its own risky action?** No. Approvals come only from the panel or from your own words in Claude chat. An agent that reads ModStage's token file still cannot reach its own approval, because answering needs the session's secret, which never touches disk. The release gate tries exactly this.

**Will my agents show up in my other Claude Code session?** No. Each session sees, steers and approves only the agents it started. Two sessions in one folder share file claims, so their agents never overwrite each other, and nothing else.

**Does it work in the terminal or only the desktop app?** Both. The Claude Code mod installs the same way everywhere mods run (terminal, desktop app, VS Code), and its tests draw the panel on both surfaces. Outside Claude Code and Antigravity, `modstage.cli ui` gives you the panel in a browser and `modstage.cli watch` a terminal view.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Three-surface architecture, hierarchical `Workspace → Session` scoping, canonical token math, and security boundaries.
- [docs/COORDINATION.md](docs/COORDINATION.md) — Cross-CLI folder board, file lease fencing, and optional SuperLocalMemory mesh sync.
- [docs/PARITY-MATRIX.md](docs/PARITY-MATRIX.md) — Per-agent capability and conformance matrix generated from tests.
- [SECURITY.md](SECURITY.md) — Threat model, per-session secrets, and honest limits.
- [CHANGELOG.md](CHANGELOG.md) — Release history.

## Roadmap

- **Light start for Muse, Qoder, Hermes and OpenCode**, once each has a switch whose effect can be measured.

## Credits

Ideas for observing Claude subagents, the needs-you inbox and stuck detection come from [claude-flightdeck](https://github.com/scasella/claude-flightdeck), [ringside](https://github.com/ChiFungHillmanChan/ringside) and [claude-code-mods](https://github.com/hamzafer/claude-code-mods); ACP client behaviour follows [acpx](https://github.com/openclaw/acpx); lease fencing follows [mesh](https://github.com/yesitsfebreeze/mesh) and [coord](https://github.com/DmarshalTU/coord). All MIT. No code was copied from them; the implementation here is our own.

## License

MIT License · **Copyright (c) 2026 Varun Pratap Bhardwaj ([Qualixar](https://github.com/qualixar))** · See [LICENSE](LICENSE).

<p align="center">
  <sub><b>Qualixar ModStage</b> · Built with AI Reliability Engineering by Varun Pratap Bhardwaj · <a href="https://github.com/qualixar/modstage/stargazers">Star on GitHub</a></sub>
</p>
