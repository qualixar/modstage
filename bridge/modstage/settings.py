"""The person's own settings, in ~/.modstage/settings.json. Today one: whether a new run asks or runs in Auto.

Changed only by a press in a panel (or by editing the file): no stage_* tool writes it, so a model cannot turn
its own agents loose. A start that names `ask` or `auto` itself is not affected.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {"autonomy": "ask"}


def _path() -> Path:
    return Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage")) / "settings.json"


def load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        data = {}
    chosen = data.get("autonomy") if isinstance(data, dict) else None
    return {"autonomy": chosen if chosen in ("ask", "auto") else DEFAULTS["autonomy"]}


def save(change: dict) -> dict:
    if change.get("autonomy") not in ("ask", "auto"):
        raise ValueError("autonomy must be ask or auto")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        kept = json.loads(path.read_text())
    except (OSError, ValueError):
        kept = {}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**(kept if isinstance(kept, dict) else {}), "autonomy": change["autonomy"]}, indent=2))
    tmp.replace(path)
    return load()
