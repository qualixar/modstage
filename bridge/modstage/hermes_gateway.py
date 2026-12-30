"""Hermes starts a gateway of its own when a client finds none, and keeps it up while a chat bot is configured.

A run ModStage started must not leave it behind. Only a gateway Hermes started by itself (`gateway run --idle-exit`)
that appeared while a ModStage Hermes run was open, with nobody connected, is stopped. It is stopped with Hermes's
own `gateway stop` without the force flag, so Hermes refuses while it has work in hand.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading

from . import idle
from .run import Run

SELF_STARTED = ("gateway run", "--idle-exit")  # services and gateways started by hand carry no --idle-exit

_lock = threading.Lock()
_before: dict[str, set[int]] = {}  # run id -> gateways already running when its agent started
_ours: set[int] = set()  # gateways that appeared during a Hermes run of ours and are still up


def self_started(rows: idle.Table) -> dict[int, str]:
    """pid -> command of the gateways Hermes started itself (not the shell or launcher wrapping one)."""
    found = {}
    for pid, (_, _, command) in rows.items():
        program = os.path.basename(command.split(" ", 1)[0]).lower()
        if program.startswith(("python", "hermes")) and all(mark in command for mark in SELF_STARTED):
            found[pid] = command
    return found


def remember(run: Run) -> None:
    """Before a Hermes agent starts: note the gateways that are not its doing."""
    if run.engine != "hermes":
        return
    running = set(self_started(idle.table()))
    with _lock:
        _before.setdefault(run.id, running)


def forget_all() -> None:
    with _lock:
        _before.clear()
        _ours.clear()


def release(run: Run, runs: list[Run]) -> None:
    """After a Hermes agent closed: stop the gateway it left, once no other Hermes run is open."""
    with _lock:
        before = _before.pop(run.id, None)
    if before is None:
        return
    current = self_started(idle.table())
    with _lock:
        _ours.update(set(current) - before)
        _ours.intersection_update(current)
        if any(r is not run and r.engine == "hermes" and r.adapter is not None for r in runs):
            return
        targets = sorted(_ours)
    for pid in targets:
        if not attached(pid):
            _stop(run, current[pid])


def _sockets(pid: int, state: str) -> list[str] | None:
    """The process's TCP sockets in `state` as lsof names them, or None when that cannot be read."""
    try:
        out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", f"-sTCP:{state}", "-Fn"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return [line[1:] for line in out.splitlines() if line.startswith("n")]


def attached(pid: int) -> bool:
    """True when another program is connected to the gateway (a terminal chat, a desktop app), or it cannot be told."""
    listening, established = _sockets(pid, "LISTEN"), _sockets(pid, "ESTABLISHED")
    if listening is None or established is None:
        return True
    ports = {name.rsplit(":", 1)[-1] for name in listening}
    pairs = {tuple(name.split("->", 1)) for name in established if "->" in name}
    return any(local.rsplit(":", 1)[-1] in ports and (remote, local) not in pairs for local, remote in pairs)


def _stop(run: Run, command: str) -> None:
    """Ask Hermes to stop it, without waiting: closing a run and restarting the bridge must stay quick."""
    program = shutil.which(run.spec["command"][0])
    if not program:
        return
    words = command.split()
    profile = ["--profile", words[words.index("--profile") + 1]] if "--profile" in words[:-1] else []
    try:
        child = subprocess.Popen([program, *profile, "gateway", "stop"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        run.add("warning", f"could not stop the Hermes gateway this run started: {exc}")
        return
    threading.Thread(target=child.wait, daemon=True).start()
    run.add("status", "asked Hermes to stop the gateway it started for this run")
