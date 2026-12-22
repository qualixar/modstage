"""The full panel for one session, opened from any app.

The panel is a small web server of its own (web_ui). The bridge starts one per session that asks, hands it that
session's key on stdin (never on the command line or in the environment, where other programs can read them), and
asks it for a fresh one-time link each time. It ends with the bridge.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading

from .coordination import safe_python

_open: dict[str, subprocess.Popen] = {}
_lock = threading.Lock()


def open_for(session_key: str, cwd: str, bridge_url: str) -> str:
    with _lock:
        proc = _open.get(session_key)
        if proc is None or proc.poll() is not None:
            proc = subprocess.Popen([sys.executable, *safe_python("modstage.web_ui")], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
            _open[session_key] = proc
            first = {"session_key": session_key, "cwd": cwd, "bridge_url": bridge_url}
        else:
            first = {"cwd": cwd}
        try:
            proc.stdin.write(json.dumps(first) + "\n")
            proc.stdin.flush()
            url = proc.stdout.readline().strip()
        except (OSError, ValueError):
            url = ""
        if not url.startswith("http://127.0.0.1:"):
            _open.pop(session_key, None)
            proc.kill()
            raise ValueError("the panel did not start")
        return url


def stop_all() -> None:
    for proc in list(_open.values()):
        proc.kill()
