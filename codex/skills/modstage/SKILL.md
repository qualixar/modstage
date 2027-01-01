---
name: modstage
description: Open ModStage, or hand work to Claude, Antigravity, Grok, Muse or another agent and watch and steer it. Also for a second opinion or a parallel task.
---

# ModStage

ModStage runs the person's other coding agents beside you. They see every step and can take over. Use its MCP tools (server `modstage`), never the agents' own commands in your shell.

**Open it.** Call `open_modstage`, then open the link it gives in the browser beside this chat, if you have one. Otherwise give the person the link. It works once; call again for a new one.

**Hand off a task.**
1. `stage_agents` once, to see who is installed and which models they have.
2. `stage_start` with `engine`, `cwd` and a complete `prompt`. The agent starts light: it does not know this chat, the person's memory or their other tools. Put the goal, the files, the limits and what done looks like in the prompt.
3. Name an MCP server in `tools` only if the task needs it. Use `setup: "full"` only for long, open-ended work.
4. `stage_wait` for the answer, `stage_send` to steer, `stage_close` when you have what you need.

**Rules.**
- Leave `autonomy` out. The person has set whether agents ask first.
- When a run waits on the person, say what it is waiting for and stop. Never answer an approval yourself.
- Check an agent's work before you call it done: read the change and run the test.
- Claim files with `stage_claim` before you edit in a folder where agents work.
