"""The person's own settings, in ~/.modstage/settings.json. Three: whether a new run asks or runs in Auto, whether it starts light
or with the full setup (setup: worker or full, see worker.py), and how long an idle agent keeps its process
(idle_close_min: Codex waits that long, agents that restart from a recap six times longer; 0 turns closing off).

Changed only by a press in a panel (or by editing the file): no stage_* tool writes it, so a model cannot turn
its own agents loose. A start that names `ask` or `auto` itself is not affected.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {"autonomy": "ask", "idle_close_min": 10, "setup": "worker"}
MAX_IDLE_CLOSE_MIN = 24 * 60  # 0 turns closing off


def _path() -> Path:
    return Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage")) / "settings.json"


def _minutes(value: object) -> bool:
    return type(value) is int and 0 <= value <= MAX_IDLE_CLOSE_MIN


def _stored() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load() -> dict:
    data = _stored()
    chosen, minutes = data.get("autonomy"), data.get("idle_close_min")
    setup = data.get("setup")
    return {"autonomy": chosen if chosen in ("ask", "auto") else DEFAULTS["autonomy"],
            "setup": setup if setup in ("worker", "full") else DEFAULTS["setup"],
            "idle_close_min": minutes if _minutes(minutes) else DEFAULTS["idle_close_min"]}


def save(change: dict) -> dict:
    new = {key: change[key] for key in DEFAULTS if key in change}
    if "autonomy" in new and new["autonomy"] not in ("ask", "auto"):
        raise ValueError("autonomy must be ask or auto")
    if "setup" in new and new["setup"] not in ("worker", "full"):
        raise ValueError("setup must be worker or full")
    if "idle_close_min" in new and not _minutes(new["idle_close_min"]):
        raise ValueError(f"idle_close_min must be a whole number of minutes from 0 to {MAX_IDLE_CLOSE_MIN}")
    if not new:
        raise ValueError("autonomy must be ask or auto, setup worker or full, or idle_close_min a number of minutes")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**_stored(), **new}, indent=2))
    tmp.replace(path)
    return load()
