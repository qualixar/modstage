"""Hermes's whole command list. Over ACP it advertises 14 commands but serves far more, and answers the ones it does
not serve with a reason. So ModStage reads the registry with Hermes's own Python: its commands, its skills, and the
skills switched off in its config to keep its prompt short, which are started by naming their file.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time

from . import commands
from .registry import _hermes_home

TTL_S = 600
_SCRIPT = r"""
import json
rows = []
try:
    from hermes_cli.commands import COMMAND_REGISTRY
    rows += [[c.name, c.description, c.args_hint, ""] for c in COMMAND_REGISTRY if not c.cli_only and not c.gateway_only]
except Exception: pass
seen = {r[0] for r in rows}
try:
    from agent.skill_commands import get_skill_commands
    for key, s in get_skill_commands().items():
        if key.lstrip("/") not in seen: rows.append([key.lstrip("/"), s.get("description", ""), "", ""])
except Exception: pass
seen = {r[0] for r in rows}
try:
    from tools.skills_tool import _skill_catalog
    for e in _skill_catalog(skip_disabled=True):
        name = str(e.get("name") or "")
        if name and name not in seen:
            seen.add(name)
            rows.append([name, str(e.get("description") or (e.get("frontmatter") or {}).get("description") or ""), "", str(e.get("path") or "")])
except Exception: pass
print("MODSTAGE" + json.dumps(rows))
"""
_cache: dict = {"at": 0.0, "rows": []}
_lock = threading.Lock()


def catalog() -> list[dict]:
    """commands.entry rows; one with `path` is a skill Hermes has switched off. [] when Hermes's install is not readable."""
    with _lock:
        if _cache["rows"] and time.time() - _cache["at"] < TTL_S:
            return _cache["rows"]
        root = _hermes_home() / "hermes-agent"
        python = next((p for p in (root / "venv/bin/python", root / ".venv/bin/python") if p.is_file()), None)
        if python is None:
            return []
        try:
            out = subprocess.run([str(python), "-c", _SCRIPT], cwd=root, capture_output=True, text=True, timeout=40,
                                 stdin=subprocess.DEVNULL).stdout
            rows = json.loads(out.rsplit("MODSTAGE", 1)[1])
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            return []
        _cache["rows"] = [commands.entry(n, d, h, **({"path": p} if p else {})) for n, d, h, p in rows]
        _cache["at"] = time.time()
        return _cache["rows"]


def expand(run, name: str, args: str) -> str | None:
    """The text that starts a switched-off skill, or None when Hermes serves /name itself."""
    path = next((c.get("path") for c in run.commands if c["name"] == name), "")
    return f"Read {path} in full and follow it.\n\nTask: {args or 'use this skill now'}" if path else None
