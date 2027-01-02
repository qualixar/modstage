---
name: modstage
description: Open ModStage, or hand work to Claude, Antigravity, Grok, Muse or another agent and steer it. Also a second opinion, or pictures and video from its studios.
---

# ModStage

ModStage runs the person's other coding agents beside you. They see every step and can take over. Use its MCP tools (server `modstage`), never the agents' own commands in your shell.

**Open it.** Call `open_modstage`, then open the link it gives in the browser beside this chat, if you have one. Otherwise give the person the link. It works once; call again for a new one.

**Hand off a task.**
1. `stage_agents` once, to see who is installed and which models they have.
2. `stage_start` with `engine`, `cwd` and a complete `prompt`. The agent starts light: it does not know this chat, the person's memory or their other tools. Put the goal, the files, the limits and what done looks like in the prompt.
3. Name an MCP server in `tools` only if the task needs it. Use `setup: "full"` only for long, open-ended work.
4. `stage_wait` for the answer, `stage_send` to steer, `stage_close` when you have what you need.

**Make pictures and video.** Studios use the person's own plans: `muse-studio` (pictures, video, 3D), `grok-studio` (pictures, video), `codex-studio` and `antigravity-studio` (pictures).
- Say what to make, its shape (16:9, 9:16), and the folder and file name in `prompt`.
- For choices, start several studios with the same brief and a different file name each. Everything they make shows on the **Studio** tab of the panel.
- Each file uses up the person's plan: make only what was asked. If a studio says its tool refused, pass on its reason; do not draw the picture with code.

**Rules.**
- Leave `autonomy` out. The person has set whether agents ask first.
- When a run waits on the person, say what it is waiting for and stop. Never answer an approval yourself.
- Check an agent's work before you call it done: read the change and run the test.
- Claim files with `stage_claim` before you edit in a folder where agents work.
