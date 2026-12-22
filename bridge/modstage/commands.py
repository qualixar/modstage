"""Slash commands: `/compact`, `/review`, a skill's `/name`, sent to a run the way its CLI takes them.

Each adapter fills run.commands with what its CLI says it has. ACP agents, Claude and Qoder take the typed text
itself; Codex and Muse have a protocol call for each one (see their `command`).
"""

from __future__ import annotations

import re

_COMMAND = re.compile(r"/([A-Za-z][\w:.\-]*)(?:\s+(.*))?", re.S)  # "/Users/x" is a path, not a command

# Commands that take the person's approval step away, or trust code that then runs by itself. A message to a run may
# come from another agent, so none of these is ever passed on; Auto is chosen by the person when the run starts.
LOOSENS = {"always-approve", "yolo", "auto-approve", "approval-mode", "approvals", "permissions", "allowed-tools",
           "sandbox", "sandbox-add-read-dir", "hooks", "hooks-trust", "hooks-add", "trust", "add-dir"}
MAX = 500


def parse(text: str) -> tuple[str, str] | None:
    """(name, arguments) when the whole message is a slash command, else None."""
    m = _COMMAND.fullmatch(text.strip())
    return (m.group(1), (m.group(2) or "").strip()) if m else None


def refusal(name: str) -> str:
    if name.lower().rsplit(":", 1)[-1] in LOOSENS:
        return (f"/{name} changes what the agent may do without asking, so ModStage does not pass it on. "
                "Start a run in Auto, or use the CLI itself.")
    return ""


def merge(first: list[dict], more: list[dict]) -> list[dict]:
    """Both lists, the first one's entry kept for a name in both."""
    names = {c["name"] for c in first}
    return first + [c for c in more if c["name"] not in names]


def entry(name: str, description: object = "", hint: object = "", **more) -> dict:
    return {"name": str(name).lstrip("/"), "description": " ".join(str(description or "").split())[:200],
            "hint": str(hint or "")[:80], **more}


def listing(run, search: str = "", limit: int = MAX) -> list[dict]:
    """The run's commands a person may use, those whose name starts with `search` first."""
    want = search.lower().lstrip("/").strip()
    rows = [c for c in run.commands if not refusal(c["name"])]
    if want:
        rows = [c for c in rows if want in c["name"].lower() or want in c["description"].lower()]
        rows.sort(key=lambda c: (not c["name"].lower().startswith(want), want not in c["name"].lower()))
    return [{k: c[k] for k in ("name", "description", "hint")} for c in rows[:limit]]
