# Changelog

All notable changes to ModStage are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). Until 1.0.0, minor versions may change behaviour; the release notes say when.

## 0.4.0 - 2027-01-02

### Added

- **Grok Studio, Codex Studio and Antigravity Studio, beside Muse Studio.** Each one is the agent you already have, asked for pictures and video instead of code. It uses that agent's sign-in, models and light start, so there is nothing to set up.

  | Studio | Pictures | Video | 3D |
  |---|---|---|---|
  | Muse Studio | yes | yes | yes |
  | Grok Studio | yes | yes, when Grok's zero data retention is off | no |
  | Codex Studio | yes | no | no |
  | Antigravity Studio | yes | no | no |

- **A Studio tab in the panel.** Write one brief, pick as many studios as you like, and every picture and clip lands on one wall, each with the name of its maker. Ask for a change under any of them, or filter by pictures, video or 3D.
- A studio whose tool is missing, refused or at its limit says why. It is told never to draw with code or join stills to pass as a video.
- The wall shows finished files only: an agent's own check frames, copies of the same file and files it deleted again stay off it. A studio that waits for your answer says so.
- Grok Studio asks for clips in 720p unless you name another size.
- The Claude Code, Codex and Antigravity plugins each tell their agent about the studios, so "make this poster in every studio" works in all three.

### Changed

- The launcher lists coding agents and studios apart.

## 0.3.0 - 2027-01-02

### Added

- **Light start: an agent no longer pays for your whole setup before it does any work.** An agent in ModStage is a subagent with one task, but its CLI loaded everything your own app loads: every skill name, every MCP server, memory and long rules, sent again on every turn. New runs of Claude, Codex, Antigravity and Grok now start with what the task needs. The first "hi" on one Mac with a large setup:

  | Agent | Before | Light | Less |
  |---|---|---|---|
  | Grok | 102,900 tokens | 32,500 | 68% |
  | Claude | 57,800 | 21,700 | 62% |
  | Antigravity | 30,500 | 13,500 | 56% |
  | Codex | 32,000 | 18,400 | 42% |

  - **Your protections stay:** permission rules, the hooks around tool calls (a guard against deletes, for example) and approvals. Your sign-in is used where it is, never copied. If a light start cannot be prepared safely, the run starts in full and says why.
  - **Still there:** the project's own rules and skills, and the agent's file, shell and web tools.
  - **Left out:** your personal skill lists, memory, plugins and other MCP servers. The agent is told where your skills are and can read one when it needs it.
  - `tools: ["name"]` on `stage_start` gives a run one MCP server by name, from any app here. An unknown name is refused.
  - `~/.modstage/worker.md` holds your own short rules for every light run.
  - **Light start** in the panel turns it off for all new runs, and `setup: "full"` for one run.
  - Muse, Qoder, Hermes, OpenCode, Kimi and Qwen Code start as before. Muse's first message is mostly its own instructions, and the others have no switch whose effect we could measure.
- **A ModStage plugin for Codex.** `modstage-cli setup codex` now installs a plugin with a skill, so Codex knows when to use ModStage, and its MCP server. A Codex without plugins gets the MCP server alone, as before.

### Changed

- **Open in Claude Code shows the full panel** beside the conversation in the desktop app, the same one Antigravity has. Pressing it again brings that tab back instead of opening another.
- An agent working alone in a folder no longer spends turns on the shared board. Its edits still claim their files.
- Codex, Hermes, Qoder and OpenCode get each ModStage answer once. They used to get it twice, in words and as data.

### Fixed

- **Open did nothing in Claude Code when the ModStage tab was behind another tab.** Opening a pane that is already open does not bring it forward.

### Upgrading

- New runs start light. If you relied on an agent in ModStage having your memory or MCP servers, name them in `tools`, or turn Light start off.
- A bridge that is already running keeps the old code. After updating, restart it from the panel, or restart your computer.

## 0.2.5 - 2026-12-31

### Fixed

- **A Hermes run no longer leaves a Hermes gateway behind.** Hermes starts a gateway of its own when a run needs one and, with a chat bot configured, keeps it up for good (about 700 MB with its tool servers). When the last Hermes run is closed, or closed for being idle, ModStage now asks Hermes to stop that gateway.
  - Only a gateway Hermes started by itself during a ModStage run. A gateway you installed or started by hand is never touched.
  - It is left alone while another program is connected to it, and Hermes refuses to stop it while it has work in hand.
  - If your chat bot was only answering because a ModStage run had started the gateway, it goes quiet when that run closes. Run `hermes gateway install` to keep the bot always on.

### Upgrading

- A bridge that is already running keeps the old code. After updating, restart it from the panel, or restart your computer.

## 0.2.4 - 2026-12-31

### Added

- **An idle agent no longer holds its memory.** A finished agent used to stay loaded until you closed it, together with every tool server it had started (about 700 MB for a Codex run with a large tool setup). Now the bridge closes the process of a quiet agent. The run stays in the panel, and your next message starts it again.
  - Codex is closed after 10 minutes and reopens its own saved thread.
  - Other agents can only be restarted with a short recap of the run, so they are closed after an hour.
  - An agent still using the processor, or with a command running, is left alone.
  - Set `idle_close_min` in `~/.modstage/settings.json` to change the time, or `0` to turn it off.

### Fixed

- **Closing a run takes its helpers with it.** A tool server that outlived its agent is now ended. A process serving a network port is left running, because others may be using it.
- A turn that Codex starts by itself (while it works on a goal) now shows the run as working.

### Upgrading

- A bridge that is already running keeps the old code. After updating, restart it from the panel, or restart your computer.

## 0.2.3 - 2026-12-25

### Changed

- **Antigravity subagents use 85% (~891K) of Gemini 4's 1M context window by default.** Without `AGY_CLI_AUTO_COMPACT_OVERRIDE`, `agy acp` and headless `agy` compact Gemini Carbon, Neon, Helium and Hydrogen at Google's 512K server ceiling even while reporting a 1,048,576-token window. ModStage now passes `AGY_CLI_AUTO_COMPACT_OVERRIDE=85%` to Antigravity runs when you have not set your own override in the environment. Muse, Codex, Claude, Grok, Hermes, Qoder, Kimi, Qwen Code and OpenCode are untouched.

### Fixed

- **Antigravity ACP runs show their context window from the start, and telemetry recognises Gemini Helium.** `agy acp` omits `totalContextTokens` on `session/new` before the first turn, leaving `context_window` empty until a turn ran. ModStage now seeds 1,048,576 tokens for Gemini models and 200,000 for Claude models inside Antigravity at session start, and updates Antigravity host and CLI telemetry to recognise Gemini Helium and Neon/Carbon + Helium Orchestrator pairs.

## 0.2.2 - 2026-12-22

### Fixed

- **Closing a run stops its work.** For Hermes, Grok, Kimi, Qwen Code, OpenCode and Antigravity, Close ended only the process ModStage had started. Hermes works in a gateway of its own, so its turn went on after the run was gone. Close now cancels the turn first, and drops messages still waiting to be sent.

## 0.2.1 - 2026-12-22

### Security

- **Codex, Hermes, Qoder and OpenCode no longer see the panel's own tools.** 0.2.0 listed them there, and served the panel page with its key as a resource, so an app that shows resources to its model could have let the model answer an approval or switch Auto on. Those apps now get only the tools meant for a model, and open the panel from its link. Claude Code and Antigravity are unchanged. If you ran `modstage-cli setup` from 0.2.0, update and run it again.

### Fixed

- `modstage-cli setup` leaves an Antigravity plugin that is linked to a checkout as it is, instead of reporting a failure.

## 0.2.0 - 2026-12-22

### Added

- **Auto for every new run, in every app.** One switch in the panel (Claude Code's tool row, Antigravity, the browser) sets what a run gets when nobody names a mode. It starts off; only you can change it from a panel, and no tool a model can call touches it. **Auto from here** on an approval card switches one run and allows what it was waiting for. In Auto, agents edit files and run commands without asking. A file another agent claimed and a question to you still wait; a question in an Auto run waits one minute, then the agent goes on without an answer.
- **ModStage in Codex, Hermes, Qoder and OpenCode.** `modstage-cli setup` adds it with each app's own `mcp add`, after a backup of the config, and updates Antigravity too. Ask the app to open ModStage and it gives you a one-time link to the full panel.
- **The full panel from Claude Code.** **Full panel ↗**, or asking Claude to open it (`stage_panel`), opens the browser panel for this session, where video plays and the page scrolls normally.
- **Hermes's whole command list.** Over ACP Hermes names 14 commands. ModStage now lists everything it serves, its skills, and the skills you switched off to keep its prompt short: those start from their `SKILL.md`.
- **Pictures, video and sound that agents make are shown.** Until now ModStage dropped them without a word: Codex could make an image and the run showed only its closing sentence. Every agent's media now appears in the stream (video plays and seeks in the panel), with a **Media** filter and **Copy path**, and `stage_wait` / `stage_status` list the files. Media arrives either through the CLI's protocol or as a path in its output; a path counts only when the file was written after the run started and its bytes are media.
- **Muse Studio, a new agent for images, video and 3D on your Muse plan.** `muse serve`, which the Muse agent uses, has no media tools; `muse exec` does. Follow-ups keep the session ("now animate it"), and each turn says how much of the plan is used. In Ask mode it has no shell.
- **Hand any file to any agent.** `files` on `stage_start` and `stage_send`, and **+ Files**, paste or drop in the panel: video, sound, PDFs and large images. A CLI that takes no image inside a message (Grok, Antigravity, Claude, Qoder) now gets the file's path, or its own attach flag, instead of a refusal.
- **Antigravity asks you.** ModStage now runs it through `agy acp`: each command or edit that needs permission waits in Needs you, pictures go inside the message, and Interrupt stops the turn instead of the process. An older `agy` without `acp` keeps the read-only print mode.
- **Agents' questions reach you.** A question from Codex or Muse, or a form from a tool server, shows as a card with its choices, a box to type in, and Skip. Nothing answers for you, Auto runs included, and an answer that does not fit is sent back to you. A request for a secret is refused.
- **Codex can use your own tool servers.** Its "allow this tool?" request was declined unseen; it is now an ordinary approval, with the arguments shown.
- **Slash commands.** Type `/` in the panel to search what the run's own CLI has, skills included (`/compact`, `/review`, `/goal`, `/model`...), or use `stage_commands` and send `/name arguments` with `stage_send`. Commands that switch approvals off, such as Grok's `/always-approve`, are never passed on.
- `MODSTAGE_TRACE=<folder>` writes each CLI's protocol messages to a private file, for bug reports. It holds whole conversations and is off by default.

### Changed

- **A CLI signed in to a plan no longer sees its own vendor's API key.** Codex (`OPENAI_API_KEY`, `CODEX_API_KEY`), Muse (`META_API_KEY`) and Grok (`XAI_API_KEY`, `GROK_CODE_XAI_API_KEY`) could bill the API although you pay for a plan. The run says when a key was held back. To pass it on, set `"api_keys": "keep"` for that agent in `~/.modstage/agents.json`.

### Fixed

- **Errors say why.** A CLI's own reason was cut off: Grok's empty balance read "Internal error". It now reads "usage balance exhausted".
- Restarting the bridge with several agents open could fail because the old one still held the port while it closed them one by one. It closes them together now.
- A step type ModStage does not know from Codex is named in the stream instead of dropped.

## 0.1.4 - 2026-12-22

### Fixed

- **Qoder keeps your own MCP servers.** ModStage started `qodercli` with `--strict-mcp-config`, so a Qoder run saw only ModStage's tools and lost the servers set up in `~/.qoder/settings.json`. ModStage's server is now added to them. In Ask mode Qoder still refuses any tool its own settings do not allow.

## 0.1.3 - 2026-12-17

### Fixed

- **Headless Claude Code can ask you again ([#23](https://github.com/qualixar/modstage/issues/23)).** A `claude -p` run in Ask mode (the Claude agent in Antigravity, `modstage-cli` and the bridge's `claude` engine) had no way to raise an approval: an action that needed permission was refused, Claude asked for it in its reply, the run showed "Turn done · Ready to reply" with nothing in Needs you, and the only way on was a new run in Auto. ModStage now starts it with `--permission-prompt-tool`, so each command or edit that needs permission waits in **Needs you** with its exact command or file, like every other agent: **Allow**, **Allow for this run** (the same shell command again, or the same tool) or **Deny**. Several requests at once all reach the inbox. A write to a file another run holds is refused at once, the unanswered-approval timeout still denies, and stopping or closing the run denies what is still waiting. The permission tool is served only to that run's own ModStage MCP server, and the run token only lets the run ask about itself: the answer still comes from you.
- **Antigravity multi-tab session tracking & run visibility.** `active_conversation_id()` now prefers currently `CASCADE_RUN_STATUS_RUNNING` top-level desktop App sessions over newer `IDLE` pinned chats and ignores headless `antigravity-cli` child sessions; `stage_start`, `stage_status`, `stage_wait`, `stage_send`, `stage_interrupt`, and `stage_close` accept `host_session_id` only when independently verified as currently `RUNNING` in `conversation_summaries.db`, preventing runs from disappearing into other sessions or refusing `stage_wait` when multiple Antigravity tabs run concurrently.
- **Auto scope no longer goes blank when concurrent chats run, and SCOPE dropdowns stay linked.** In `Auto` mode, ModStage now keeps focus on sessions with live working or Needs-you runs rather than letting a newer idle/empty conversation blank the Stage; the left `SCOPE` dropdown now displays the resolved active folder first (`<folder> (auto)`) with an explicit `All workspaces` option below, the session dropdown shows the resolved Auto session title and live running indicator (`●`), project switches reset to `Auto · latest active` for that folder, session picks keep the workspace dropdown aligned, and pane visibility/focus changes trigger an immediate refresh.
- **Antigravity model list no longer truncated at 16.** Raised `MAX_MODELS` from `16` to `32` in `bridge/modstage/registry.py` so all 20 `agy models` entries (including `claude-opus-5-5-high` and `claude-sonnet-5-5-{low,medium,high}`) appear in `stage_agents` and the ModStage UI dropdown without altering OpenCode's per-provider cap.
- **Manual smoke script session registration (`scripts/smoke_real_cli.py`).** Updated `smoke_real_cli.py` to register a session via `POST /sessions`, attach `X-ModStage-Session`, fail non-zero when `--approval` surfaces nothing, and isolate a throwaway project-level `ask: ["Bash(*)"]` rule for `claude --approval` so live approval checks pass even when user settings pre-allow `Bash(*)`.

### Changed

- Headless `claude` runs are labelled "asks first" again (Qoder still "refuses risky steps": `qodercli -p` has no prompt tool). The "N action(s) blocked in ask mode; restart with auto" warning is gone for Claude; Qoder keeps it.

## 0.1.2 - 2026-12-15

### Fixed

- **The pane scrolls again on the Claude Code desktop.** On Claude Code 2.1.345 a plugin pane that holds pictures jumps back while you scroll it. A separate test mod with no ModStage code (`scripts/scroll-repro`) scrolled well with text rows and text boxes, jumped once a row of pictures was added, and scrolled again once they were removed. ModStage 0.0.20 jumps on that version too. ModStage's desktop panes now draw no pictures.
- **Other causes of redraws and jumps removed on the way:** the pane no longer listens to scrolling, never scrolls itself, writes nothing when a poll brings nothing new, ignores width changes the size of a scrollbar, and ends with some blank room. On the desktop the task box no longer takes the keyboard by itself.
- **The Board no longer lists long-gone Claude sessions as "working".** Other Claude sessions quiet for over 10 minutes are folded into one line.
- **Telemetry fits any width.** A narrow pane gets two lines per agent instead of cut-off columns. Claude Code's own subagents show "–" for tokens instead of a misleading 0, because Claude Code gives mods no token counts for them, and they no longer pull the cache hit and spend down.

### Changed

- **Text look on the Claude Code desktop.** The logo, the robots and the drawn tiles and card titles are replaced by the text forms the terminal already uses. The agent picker is a row of plain buttons, with the task box under it.
- **Telemetry, Board and Debug open in tabs of their own** beside the main pane, each with its own ✕ Close. Their data is read only while they are in use.
- **The launcher and the stream can be hidden and shown** from the tool row, and closed from their own card.

### Added

- **Debug tab:** counters for draws, presses, polls, reported widths and scroll positions, for bug reports. The footer names the version that is running.

### Removed

- **↓ Latest**, and the automatic jumps to new output and to a new approval. A new approval still raises a toast and shows at the top of the pane.

## 0.1.1 - 2026-12-11

### Fixed

- **Telemetry that says why it is empty (Claude Code panel).** A session only ever sees runs it started, while the Board lists every agent that ever joined the folder, so Telemetry could read "0 runs" next to a busy Board. Telemetry now adds one quiet line naming the agents of other sessions (or Antigravity) that were active on the folder's board in the last 24 hours and are not counted. It reads the roster with a new read-only `board_peek` operation: opening Telemetry no longer joins the board or adds a row the Antigravity panel would list, and it writes nothing (a board no bridge is holding is opened immutable: no WAL files, no migration, no keeper sweep). Ownership is unchanged.
- **Counters:** a run that failed is counted in FINISHED instead of appearing in no tile (the tile and its alt text say "N failed"); a run the person stopped, and a Claude subagent that was aborted, count as finished, as Antigravity already showed a stopped run ("Paused · Ready to reply").
- **Launcher:** an empty agent list at start is asked for again on the next poll, not a minute later.
- **Scrolling (Claude Code panel):** opening Telemetry or Board stops the pane following the transcript's end, so new output no longer pulls it away (closing the section does not turn following back on; scrolling to the end or selecting a run does).
- **Scrolling (Antigravity panel):** `overflow-x: hidden` on both `html` and `body` made two nested scroll containers (now only `html`); no height is taken from the viewport any more in the Antigravity host (`100vh` floors made the frame, which the host sizes to the page, grow on each resize and never shrink; the browser-tab view keeps them); the inner scrollers no longer pass their wheel on to the page at their ends.
- **Antigravity tiles:** RUNNING is WORKING and COMPLETED is FINISHED, as in the Claude Code panel. FINISHED counts every run that is not working or waiting on you: completed, ready for the next message (idle or paused), and failed; the line under it says how many of those are ready or failed. The classification moved to `classify.ts` and the counting to `kpi.ts`, both tested with the panel's real `classifyRun`.
- **Both surfaces together:** `scripts/isolation-gate.py` now runs a Claude Code session and an Antigravity window against one bridge and one folder (own runs only, telemetry never counts the other surface, shared board without the other's words, no cross-close, no cross-dismiss, archived runs stay on their surface).

### Added

- **Additive Antigravity plugin rule (`antigravity/rules/AGENTS.md`):** Instructs Antigravity to route external CLI agents (`claude`, `codex`, `grok`, `muse`, `qoder`, `hermes`, `opencode`, `kimi`, `qwen`) through `modstage_modstage` (`stage_start`) instead of hidden background shell runs; copied into `$dest/rules/` by `antigravity/bin/install-antigravity-plugin` without touching users' existing `GEMINI.md` or workspace `AGENTS.md`.
- **Claude Code panel catches up with the Antigravity panel.** A tool row with **↻ Models** (asks every agent CLI for its models and sign-in again), **⟲ Restart bridge** (asks first: it ends every agent the bridge runs), **Hide launcher** and **Hide stats**. A **Telemetry** section counts this session's runs, Claude subagents included: tokens, cache hit %, peak context, spend, and one row per agent and model. A **Board** section shows the folder's agents, claims, recent activity and messages for this session, and posts to one agent or all of them. The run's stream gets filter chips (Messages, Tools, Edits, Thinking, Problems) and a search box.
- **Launcher:** each agent shows whether its CLI is signed in and the command that signs it in; **Ask / Auto** and the working folder can be picked before Start (a new run starts in Ask again).
- **Run card:** cache hit % beside the cached tokens.
- `bridge/bridge.sh --restart` stops the bridge recorded in `bridge.pid` (only when that process is `modstage.server`) and starts a fresh one.

### Changed

- **Close run** asks once more before it ends the agent; a Claude subagent's tab still closes at once.
- Headless `claude` and `qoder` runs are labelled "refuses risky steps" instead of "asks first", in the panel and in what Claude reads.

## 0.1.0 - 2026-12-07

### Added

- **Google Antigravity Plugin + SEP-1865 MCP App** (`antigravity/` + `bridge/modstage/mcp_app.py`): docks natively in Antigravity's Side Pane (`aux_pane`) and Sidebar (`global`) with zero-token `app_*` live polling, per-workspace/per-conversation (`host_session_id`) hierarchical scoping, UI nonce verification (`ms-nonce`), and child-CLI + host telemetry.
- **Claude Code & Qoder CLI Print-Stream Adapter** (`bridge/modstage/cli_stream.py`): runs `claude -p --output-format stream-json --verbose` and `qodercli -p --output-format stream-json` with `--resume`, `0600` `--strict-mcp-config`, dynamic model/auth discovery, and canonical token accounting.
- **Standalone CLI Surfaces**: `modstage-cli ui` (localhost browser panel with one-time launch token exchanged for an `HttpOnly; SameSite=Strict` cookie) and `modstage-cli watch` (stdlib `curses` TUI that attaches to a running `ui` via `0600 ~/.modstage/ui.json`, with `--once` snapshot mode).

### Changed & Fixed

- **Canonical Inclusive Token Accounting**: `acp.py` and `stream_json.py` (`agy`) now normalize `input` to include cached tokens (`fresh + cache_read`), matching `codex.py`, `muse.py`, and `cli_stream.py`.
- **Registry Probe Caching**: `/agents` (`registry.doctor()`) is cached for 30 s with lock-protected recomputation and invalidated on `POST /agents/refresh`.
- **Guard & Claude Mod Isolation**: `hooks/guard.ts` blocks `qodercli`, `modstage-cli ui`, and `modstage.web_ui`, while allowing read-only `status` and `--list-models`; `hooks/register.tsx` activates nested-run dormancy when `MODSTAGE_RUN_TOKEN` is set and avoids `claude` engine-id collisions.

## 0.0.20 - 2026-10-20

### Added

- Hermes (Nous Research) is a built-in agent, started over ACP (`hermes acp`).

### Changed

- OpenCode's model picker shows only providers you have set up, newest models first, capped per provider instead of overall, and refreshes when OpenCode's auth or config changes.

## 0.0.19 - 2026-10-19

### Fixed

- **The band above the prompt respects the row budget.** Asked for in the listing review: the engine tells the band area how many rows it has (`maxRows`). With none, ModStage's band steps aside and every other mod's band stays; with one or two rows it draws one compact row (title, counts, Open) without a chip per run; with more it draws the full band. It always sits below the other mods' bands (0.0.15 stopped it from hiding them). Tests cover no room, little room, plenty of room, nothing downstream, and the survey passthrough, on the desktop and the terminal.
- The run chips in the band use each agent's own colour.

## 0.0.18 - 2026-10-19

### Fixed

- **The pane could not be scrolled while a run was streaming (P1).** Two causes. 0.0.17 drew the head's pictures in frames (`isInteractive`) so they would animate, and a frame swallows the mouse wheel; every picture is an ordinary image again (the animation is CSS, as in 0.0.16), and a test fails if any picture is ever framed. And the follow-the-output rule counted "one row short of the end" as still at the end, so one wheel notch up was undone by the next poll: any scroll up now ends following at once and cancels a pending snap to the end, a rest anywhere but the very end does too, and picking an agent in the launcher stops following so the pane is never pulled away from it.
- **The logo was missing.** The panel's picture scrub does not draw an embedded bitmap, so 0.0.17's header showed a blank tile. The logo is now redrawn as vector shapes (the four robots and the sound waves) and drawn from the same colours as the README's.
- **A failed send never leaves a trace.** Enter pressed twice quickly no longer sends twice (the second press is ignored while the first is running); a message to a Claude subagent that fails to send is no longer shown in its transcript as sent; the box is emptied only when the bridge took the message, and a box that was sent is empty again.
- **An agent colour from `~/.modstage/agents.json` can no longer reach any picture unchecked** (the robots, the picker, the card titles, pills and gauges); 0.0.16 guarded the head only.
- **Pictures fit the pane.** Card titles are as wide as the card's inside (they were 26 px short); a pane that does not report its width falls back to a sane width instead of the minimum.

### Changed

- **Start an agent is a row of robots.** On the desktop each agent is its own robot (ringed in its colour when picked, asleep and grey when its CLI is not installed) over a button with its name, instead of a row of grey buttons. The card titles of Start an agent and the message box carry a small robot in the agent's colour, and the message box is edged in the agent's colour.
- The robot tile beside the run card is vertically centred; long notes (an agent's permission note) wrap over two lines instead of being cut; the header's "stalled" counter moves in 10-second steps so it does not redraw every second.

## 0.0.17 - 2026-10-19

### Changed

- **The panel's own logo, and robots in its style.** The header carries ModStage's real logo (the four robots from the README) instead of a mark invented for 0.0.16, and each agent's robot is redrawn in the logo's family: a flat, rounded head in the agent's colour with a navy outline, round eyes and an antenna ball. Working: the eyes look left and right and the ball beats. Waiting on you: wide eyes and an amber ball. Idle: a smile and a blink. Ended: eyes closed. Failed: crossed eyes and a red ball.
- **The lower cards match the head.** Needs you, Start an agent and the message box open with the same vector title row as the head (an icon tile in the card's colour, the title, a dim line, a rule). Labels (agent, model, effort) sit at the top of their row instead of floating in the middle of wrapped chips. The run tabs are one line each: the agent's coloured mark, its name as a button (filled when selected) and the task in dim text, in place of the checkbox-like badge.
- **No duplicate buttons on the desktop.** The engine's text box already carries its own Send or Start button there, so ModStage's second Start and Send buttons are gone on the desktop (the terminal keeps them). The long hint under each box is gone on the desktop too.

### Fixed

- **Animation runs, and keeps running.** The engine draws a plain vector picture as a still image; only a picture drawn in a frame (`isInteractive`) animates. The animated pictures of the head now ask for the frame. (Superseded in 0.0.18: a frame swallows the mouse wheel and the pane stopped scrolling; every picture is an image again.) The head is also split into separate pictures, because a picture that changes restarts its animation: the robot's picture now depends only on the agent, its state and the card's height, so it keeps animating while the numbers beside it change; elapsed time moves in 15 s and 30 s steps instead of every second; and pulses live only in pictures that stay constant. Tests cover each of these.

### Known limits

- The engine's text box on the desktop is a single line with its own Send button: the `rows` setting (a taller box) is not applied there, as screenshots of 0.0.16 showed. Pasted text is kept whole. Attaching an image is not possible from a mod's text box.

## 0.0.16 - 2026-10-19

### Fixed

- **The desktop head never ran text into a neighbour.** At the narrowest panes the header, the stat tiles and the run card now stack or shorten instead of overlapping; the bridge's problem line is shown on the desktop too; a custom agent's colour that is not a plain hex value is ignored instead of reaching the drawing. A test parses every drawn text at seven widths and fails on any overlap or overflow.

### Changed

- **A new look for the panel, built from soft cards.** On the desktop the head is now one vector picture sized to the pane: a header card (wordmark, live state, one aligned cell per agent that has runs), four stat tiles (working, needs you, finished, spend), and the selected run's card with the agent's mark, a state pill, chips, the folder, a context gauge and token and cost use. It animates with CSS alone, so the 10-frames-a-second redraw of the old head is gone on the desktop. The terminal keeps its text drawing and gets the same four tiles. Look and layout were shaped after the screens of claude-mods, claude-flightdeck and Control-Room-Mod (all MIT; credited in THIRD-PARTY-NOTICES.md).
- **Every agent has its own colour,** and no two look alike: Claude coral, Codex blue, Muse violet, Grok amber, Antigravity teal, Kimi pink, Qwen green, OpenCode slate. The bridge and the panel use the same table, and tests fail if two agents ever come within reach of each other or the two tables drift apart.
- **The robots are more mature.** A squared head with a visor, an antenna and a neck, in the agent's colour. Working: a light sweeps the visor. Waiting on you: amber eyes. Idle: eyes that blink. Ended: eyes closed. Failed: crossed eyes. Every loop shares one 2.4 s beat so they stay in step. The terminal has the same mark in text, 9 columns wide in every state (it used to change width as its arms swung).
- **Everything lines up.** Inbox, launcher and message box are cards with one padding and a shared label column (agent, model, effort), so controls sit in the same columns. Needs-you comes first, then the head, then the launcher.
- **A click is felt, and never overstated.** A pressed button says what it is doing (Allowing…, Starting…, Sending…, Interrupting…, Closing…) while the bridge has not answered, then what it did (✓ Allowed, ✓ Started, ✓ Sent…) for a moment, and ignores a second press meanwhile. An approval you answer leaves a confirming line (✓ Allowed, ✓ Allowed for this run, ✓ Denied) for 1.8 s after its card is gone. An action the bridge refused or that failed never shows a ✓: its button simply returns and the error shows as before. Found by an independent review before release, which showed the first version claiming "✓ Allowed" for an approval the bridge had refused.
- **Stronger text boxes.** The task box and the message box are several lines tall and full width, with a Start and a Send button next to Enter, and a half-written message survives a redraw or a switch to another tab, is emptied only once the bridge has taken it (a send that fails keeps your text), and is dropped when the session ends. Pasted text stays whole. (Attaching an image is not possible from a mod's text box today; that needs a change in the engine's API or a path-based attach in the bridge.)

## 0.0.15 - 2026-10-18

### Fixed

- **ModStage hid every other mod's band above the prompt.** Its band never asked the mods beneath it for theirs, so while ModStage was installed, context-bar, token-weather, cache-tax's keep-warm row and any other mod that draws above the prompt showed nothing. ModStage is an add-on and must not replace what a person already runs: its band now takes the shared place above the prompt (a Box keyed `band:modstage`, in the `bands` column the community band mods already use), below the bands the other mods draw, and a failing mod beneath it cannot take it down. A survey still hides ModStage's band, and only that. Regression tests mount a second mod's band under ModStage on desktop and terminal and fail on 0.0.14. Reported by a user running context-bar and token-weather beside ModStage.

## 0.0.14 - 2026-10-18

### Added

- **Thinking effort, per run.** The launcher shows the levels each agent and model takes, with the default your CLI's own config uses marked, and `stage_start` takes `effort`. Codex (low to ultra, from its own model list; Codex reports the effort it applied and the run shows it), Muse (minimal to max, from its per-model `variants`) and Grok (`--effort`, accepted by the CLI; Grok's service was failing every run on the day this was checked, so its effect was not observed) apply it. Observed live: Codex reported the applied effort, and Muse used 30 thinking tokens at `minimal` against 1.2k at `max` on the same question. Until now ModStage never sent one, so every Codex run used whatever `model_reasoning_effort` your config says (medium here) however hard the task. An effort an agent cannot take is refused with what it does offer, never silently ignored: Antigravity carries its effort in the model name (High, Medium, Low) and OpenCode's ACP mode advertises no effort setting (checked live), so neither offers chips.
- **Thinking tokens are shown** on the run card and in `stage_status` / `stage_wait`, so the effect of an effort is visible: the same question cost Muse 30 thinking tokens at `minimal` and 1.2k at `max`.
- `stage_agents` lists each agent's levels and default.

### Fixed

- **One message could still approve two actions when a reply was lost.** If the bridge applied a `stage_decide` but its reply never arrived, the user's message was released and could then approve a second, different action. A request whose outcome is unknown (connection lost, or a 5xx) now keeps the message spent and tells Claude plainly that it could not confirm the result; the user answers again in a new message. Only a definite refusal from the bridge (a 4xx) or a failure before anything was sent gives the message back. Reported in review on the awesome-claude-code-mods listing; regression tests reproduce it on 0.0.13 and fail there.
- **Only a message that IS a decision counts as one.** `stage_decide` used to read a decision out of any message that contained the right words, so "allow it just this once, not for the rest of this run" passed `allow_session`, "never allow that" passed `allow`, and "should I allow it? what does it do?" passed `allow`. A decision is now a message that consists of a decision ("allow it", "yes allow the pip install", "no, don't run that", "allow it for the rest of this run", "deny the curl"); questions, negations, conditions, a second instruction and extra words decide nothing. **Allowing needs an explicit verb** (allow, approve, accept): a bare "yes", "ok", "sure" or "go ahead" can answer any question Claude asked, and an agent can steer Claude into asking one, so it no longer approves anything. Denying stays easy ("no", "deny it").
- **A message answers only the approval it was sent for.** It is bound, when the user sends it, to the one approval waiting, or, when it names an action ("allow the pip install"), to the one it names, and to nothing otherwise. So "allow the pip install" can no longer approve a different run's `rm` (even when the `rm` is the only one waiting), and a message the bridge refused (the panel answered first, the approval timed out) can no longer be reused on another approval. With several approvals waiting, "allow it" names none and Claude is told to ask which. A slow bridge never holds your prompt (the lookup gives up after 1.5 s and binds to nothing), and a newer message is never overwritten by an older one. A message that names an action must name that approval and nothing else ("allow codex nah", "allow pip install later", "allow it once for the run" answer nothing). Found by an independent adversarial review of the whole approval path (three rounds, the last with 30,888 generated phrases, none of which reaches the bridge carrying a decision the text does not state), after two upstream review rounds on the same gate.
- **Muse's edits showed no diff.** Muse's edit tool takes `find` and `replace`, which the diff builder did not know. Found by running the real CLI.
- **Codex could not reach the coordination board.** Its sandboxed shell cannot reach the local bridge, so when it chose `modstage-cli` instead of the board tools, the claim failed. Codex is now told to use the board tools only (the shell fallback stays for agents whose shell can reach the bridge).

## 0.0.13 - 2026-10-18

### Fixed

- **The black gap between the run's card and the tabs.** The animated head was given a fixed 16 rows while its content used about 12. It now takes the height of what it draws; nothing in it depends on the room it is given, which is what made the old stage unmount.

### Added

- **Every agent now shows what it did in full, not a short cut of it.** Edits show the change as a diff (Codex, Grok, Kimi, Qwen Code, OpenCode, Muse, Antigravity and Claude subagents); a command is shown whole (it was cut at 160 to 200 characters); a tool call's other arguments are listed; command and tool output reaches the panel up to 4,000 characters (it was cut at 1,500); Codex MCP and dynamic tool results are recorded, which they were not before; reasoning shows up to 3,000 characters (was 1,200).
- **Claude reads the same detail.** `stage_status` and `stage_wait` summarise each step by what came of it (`edited a.py (+3 -1)`, a result's last line), and take `detail: true` to include the full detail of each step, fenced as the agent's own words.
- Two new rows in the parity matrix (tool input and output in full; edits show what changed), checked for every agent against its own protocol shapes. The diff fields of Codex and the ACP agents follow each protocol as documented and are marked as not yet confirmed against the real CLIs.

### Known limits

- A Codex command's output appears when the command ends, not while it runs.

## 0.0.12 - 2026-10-18

### Fixed

- **0.0.11 squeezed the panel to a few rows you could not scroll.** The stage was given a fixed height worked out from an estimate of the pane's size; in a pane where that estimate came out small, the run's card was cut off and the transcript was gone. The stage no longer has a computed height at all: the card and the transcript take the room they need and the whole pane scrolls.

### Added

- **The run's transcript scrolls like a terminal.** It is drawn in the pane body, so the mouse wheel, arrow keys and Page Up/Down move through it. Messages wrap in full (they were cut at 400 characters), a tool call's result expands to its whole output and an edit to its diff (`▸ N lines` / `▾ collapse`), and `↑ N earlier events` pages back through the run's history (up to 1,000 events kept in the panel). New output is followed while you are at the bottom and stops following when you scroll up; scroll back to the end to follow again.
- Only the animated title bar and robot card stay in the animated region, at a fixed size; everything you read is ordinary pane content.

## 0.0.11 - 2026-10-18

### Fixed

- **Approvals can no longer push the stage past the engine's size limit.** The stage received every run whole, including each waiting approval's full detail (up to 4,000 characters) and file lists; a few approvals across several agents passed the 100,000-character limit and the engine refused to draw the pane. The stage now receives only what it draws, capped.
- **The animated stage no longer vanishes when an approval arrives.** Its height followed its own measured region, so the approval card above it shrank the region, which shrank the content, until the engine unmounted it ("changed its own size after each of 3 draws") and the panel showed a hole until it was reopened. The pane now gives the stage a fixed height computed from its own size and the cards around it, and if the engine ever unmounts the stage anyway, the pane draws it from the plugin and says why.
- **The start panel no longer stacks the "not installed" buttons flush under the installed ones.** Installed and missing agents now share one wrapping row, so the gaps between buttons are the same everywhere.

## 0.0.10 - 2026-10-18

### Fixed

- **One message can no longer approve two actions.** Two `stage_decide` calls made at the same time both saw the user's message as unused and each sent a decision. The message is now reserved in one step before anything is sent, so exactly one call goes through. If the send fails, the message is given back only while it is still the one that was spent. Found in review of the awesome-list submission (karanb192/awesome-claude-code-mods#309); new tests cover two approvals at once and a retry after a failed send.
- **The Bash guard no longer reads a quoted `|` as a pipe, and lets `command -v` through.** `grep -E "muse|grok"` and `command -v grok` were refused as if they started an agent. Real launches after `&&`, `;` or a real pipe are still refused.

### Added

- **A missing agent CLI tells you how to install it.** The start panel now shows every agent as a button; one that is not installed answers the click with the install line instead of doing nothing. The setup list, `stage_agents` and the "not installed" error carry the same line. Each install URL or package was checked live before it went in: Codex, Qwen Code and OpenCode by npm package, Muse, Grok and Antigravity by installer script, Kimi by its project page.

## 0.0.9 - 2026-10-17

### Fixed

- **`stage_board` names this session's own board peer.** Registering a session now returns its peer id alongside the key, so Claude sees "you are claude-<id>" instead of a placeholder.
- **The bridge guard no longer blocks text that only mentions the bridge.** Heredoc bodies (text being written to a file) and header names on their own are not bridge calls, so writing or searching ModStage's own code works again. Reading the token file and calling the bridge port from Bash are still refused.

## 0.0.8 - 2026-10-17

A full session-isolation audit, run as two independent reviews plus live attacks against a test bridge, found that a ModStage agent could act as its own parent and that one session's agents could reach another's. Every finding, from critical to low, is fixed here. `scripts/isolation-gate.py` now runs all 37 attacks against a real bridge before each release.

### Security

- **Runs belong to a session secret, not a session id (critical).** An agent runs as you, so it could read `~/.modstage/token`, learn its parent's session id from its own run summary, and approve its own permission request. The bridge now issues each Claude Code session a random secret (`POST /sessions`). The mod holds it in host memory, never on disk, and sends it as `X-ModStage-Session`. Runs, approvals, the inbox and Claude's board seat belong to the secret's hash. Re-registering a known session id gives a new, empty scope. Run summaries no longer carry the owner.
- **No "see every run" over HTTP (critical).** A caller that named no session (an old mod copy, or anyone holding the install token) used to see and control every run. Now every `/runs`, `/inbox` and `/claude/*` call needs a registered session; the install token alone reaches nothing. Another session's run answers 404, the same as a run that does not exist.
- **Agents can no longer message or wake another session's agents (high).** Board messages, `all`, wakes, handoffs and digests reach only the sender's own session's runs and its Claude peer. A message to another session's run is refused.
- **The board keeps each session's words to itself (high).** Every session in a folder still shares the roster and the claims, so agents never write over each other. Messages, threads, what an agent says it is doing, and log lines that quote them are visible only to their own session. `STATE.md` holds only the shared part, and the route that dumped every board is gone. Existing `board.db` files are migrated in place.
- **Ownerless runs belong to no one (medium).** They used to be drivable by any session that knew their id.
- **The install token cannot act as a run on the board (medium).** Only the run's own token can.
- **Nothing private goes to the SLM mesh (medium).** Only peers (engine and run id) and file locks are mirrored; messages and prompt text no longer are.
- **The decide gate needs a stated decision (medium).** Any message used to open it ("what time is it?" passed an `allow_session` on `curl … | sh`). Now the user's latest message must state that decision (allow, allow for the rest of the run, or deny), and one message answers one approval. The prompt's text is no longer kept in `$.state`, only the decision it states.
- **`/clear` no longer orphans runs (medium).** The session's secret stays with the process, so its agents stay attached. The old conversation's Claude subagent tabs, feed and stale hook-envelope id are cleared.
- **Claude peer ids use 16 hex characters of the scope (low).** They used 8 characters of the session id, and two sessions sharing a prefix shared an inbox.
- **No counts of other sessions' runs (low).** They are gone from listings, the panel and `stage_status`, and `/health` reports no run count.
- **The Bash guard covers every engine and wrapper (low).** It tokenizes the command and peels off `env`, `sudo`, `timeout`, `nice`, `xargs`, `npx`/`bunx`, `sh -c` and backticks. It now covers all seven CLIs (Codex, Muse, Grok, Antigravity, Kimi, Qwen Code, OpenCode). Help, version and housekeeping commands still pass, and heredoc text is no longer mistaken for a command. Bash and Read access to the bridge's token and port is refused.
- **One board per real folder (low).** `/tmp` and `/private/tmp`, or a linked folder, now share leases.
- **An empty session id fails closed.** When `$.session.id()` gives nothing, the mod uses the `session_id` from the classic hook envelope. With neither, it refuses to start a run rather than leave it ownerless.

### Fixed

- Stale per-session development copies of the mod (`~/.claude/dev-mods/<session>/modstage`) shadowed the installed plugin in some sessions and sent no session id. They are removed. If a session still shows other sessions' runs, start a new session.

Tests: the bridge suite and `claude plugin test .` cover every item above, and `python3 scripts/isolation-gate.py` checks them live (37/37).

## 0.0.7 - 2026-10-17

### Fixed

- **Muse runs start again.** Muse 1.4.10 refuses to start when its MCP setting references an environment variable it was not given ("secret leaves need exactly one whole-value `${VAR}` naming a set variable"). Since 0.0.3 the ModStage tools setting referenced `${PYTHONPATH}` and `${PYTHONSAFEPATH}`, which ModStage deliberately keeps out of agent environments, so every Muse run failed at start with "muse serve exited with code 2". The setting now references only the `MODSTAGE_*` variables Muse is given; the tool server keeps its shadowing protection through the safe launcher plus Python's `-P` (3.11+).
- **A failed Muse start says why.** The run log now carries Muse's last error lines after "muse serve exited with code N".

Tests: `bridge/tests/test_muse_args.py` (every reference names a variable Muse is given; a live `muse serve` accepts the setting).

## 0.0.6 - 2026-10-17

### Fixed

- **Agent model lists stay current.** The bridge outlives Claude Code sessions, so a list fetched when it started went stale when an agent's plan or catalog changed (a Muse subscription switch showed old models and the wrong default). Now every Claude Code session start asks every installed agent CLI (Codex, Muse, Grok, Antigravity, Kimi, Qwen Code, OpenCode) for its models again, and a list older than 10 minutes is fetched again in the background whenever it is read. Readers keep the old list until the new one arrives.
- **The agent's own config names the default.** Where the CLI's config sets a model (Codex, Muse, Antigravity, Kimi, Qwen Code, OpenCode), that is the default shown, ahead of the catalog's own pick. Antigravity's display label is matched to its model id.

### Added

- **`stage_start` checks the model.** A model id the agent does not list is refused with the ids it does offer; on a miss the bridge asks the CLI once more first, so a model added since the last fetch still starts. Agents that list no models (Qwen Code) take any id as before. Long lists are checked whole; only the listing shown is capped at 16.
- **Muse contributor ids fold into their model.** When Muse lists a model twice (plain and `-contributor`, the same model with your content usable for product improvement), ModStage shows it once and names the contributor id beside it; both ids start.

Tests: `bridge/tests/test_model_refresh.py`, `tests/models-refresh.test.ts`.

## 0.0.5 - 2026-10-17

### Added

- **Stale writes are rejected at the write.** The bridge checks a run's fence on every write it can intercept: Codex file changes (autonomous Codex runs now use approval policy `untrusted` so each edit comes through the bridge) and ACP `fs/write_text_file`, which ModStage now serves for Grok, Kimi, Qwen Code and OpenCode (`fs/read_text_file` too, both limited to the run's folder). A run whose lease lapsed and was taken over by another run is refused even if it was allowed to edit earlier; both runs get a conflict line. "Allow for this run" on a file edit is no longer carried forward for Codex, so each edit is checked. Muse and Antigravity are unchanged: they write files themselves, so conflicts are still detected afterwards. Test: `bridge/tests/test_write_fence.py`.

## 0.0.4 - 2026-10-17

### Security

- **`stage_decide` now needs the user to have spoken, enforced by code.** The mod records when you last submitted a message (only your own prompt counts: not a peer session, a plugin, a schedule or a task notification) and refuses to answer an approval unless you sent one after that approval was raised. Agent output, `stage_wait` results and file contents cannot satisfy the check; the refusal tells Claude to ask you to confirm in your own message. The ModStage panel is unaffected. The check proves you sent a message after the request, not what it said.

### Fixed

- **`PYTHONPATH` and `PYTHONSAFEPATH` no longer leak into the agent process environment.**

## 0.0.3 - 2026-10-17

### Fixed

- **The band above the message box now matches the panel.** It showed only the newest five runs, so earlier Codex and Muse runs vanished from it, and it marked ended runs ✓ like runs waiting for Claude. Both now use one set of marks (✓ waiting, ○ ended, ✗ failed, ◼ interrupted, ✻ working); the band lists working runs first, then waiting, failed and ended ones, and says "+N more" when some do not fit.
- **The panel header shows who is actually running.** It always read "codex · muse · grok", whatever ran. It now shows one dot per agent that has runs, in that agent's colour with a count: the dot pulses while one of its runs works, and turns ○ when all of its runs have ended. The empty-panel hint and the `/modstage` description no longer name only three agents, and the panel knows all eight agents' colours.

## 0.0.2 - 2026-10-17

### Fixed

- **Antigravity research in ask mode no longer stops at the first web read.** Headless agy cannot ask, and since agy began asking before every URL read, an ask run refused `read_url_content` and ended blocked. Each ask run now gets a ModStage-owned, read-only agy project (removed when the run ends): web pages, web search and files in its folder are allowed; writes, shell commands and files outside its folder are refused. A refusal names the refused step and says to restart with autonomy `auto`, ideally in an isolated folder, in `stage_wait`, `stage_status`, the run card and the message box. `stage_start` and `stage_agents` explain this before a run starts.

## 0.0.1 - 2026-10-17

First public release.

### Added

- **Eight agents in one Claude Code panel:** Codex (`app-server`), Muse (`serve`), Grok, Kimi, Qwen Code and OpenCode (Agent Client Protocol), Antigravity (stream-json print mode), and Claude Code's own subagents. Live tool calls, edits, messages and thinking per run, with tokens, context and cost where the CLI reports them.
- **Steering:** messages join a running turn on Codex and Muse; for the other agents a message is held and shown as queued, and **Interrupt and send now** ends the turn so it runs at once.
- **Needs-you inbox:** agents' permission requests wait for Allow, Allow for this run or Deny; the card scrolls into view on arrival, the band's "needs you" button jumps to it, and no answer in 10 minutes is a deny. The message box refuses free text while an approval waits.
- **Claude Code tools:** `stage_start`, `stage_wait` (reports `waiting_on_user`, can wait through approvals), `stage_send` (with images and `now`), `stage_decide` (answer an approval only on the user's own words), `stage_status`, `stage_agents`, `stage_interrupt`, `stage_close`.
- **Per-session runs:** each Claude Code session sees and controls only the runs it started.
- **Coordination board per folder:** file claims as leases with denied conflicts, messages between agents framed as information, `STATE.md`, `modstage-cli`, and an optional mirror to SuperLocalMemory's local mesh.
- **Claude as a board peer:** `stage_board`, `stage_post`, `stage_claim`, `stage_release`; agents can message Claude, and Claude's own Edit and Write stop at files an agent has claimed.
- **Model pickers** from each CLI's own list, including Muse (`model/list`), Kimi (its configured aliases) and OpenCode (ACP config option); a model a CLI's flag ignores is set through ACP.
- **Images** for Codex, Muse, Kimi, Qwen Code and OpenCode; Grok and Antigravity refuse with a reason.
- **Honest states:** Antigravity's headless refusals are shown and the run marked blocked; a turn where a CLI reports nothing is flagged; long quiet turns show "still running".
- **Conformance harness** (`bridge/tests/`) driving every adapter through protocol fakes, and `docs/PARITY-MATRIX.md` generated from it; `scripts/smoke_real_cli.py` for real CLIs.

### Security

- Localhost-only bridge with a per-install token (0600, in a 0700 folder) checked before any request body is read; bodies capped; socket timeouts.
- Python started inside an agent's folder never imports from that folder; board files refuse symlinks and are written without following links.
- Agent-written text is flattened or fenced before Claude reads it. See [SECURITY.md](SECURITY.md).
