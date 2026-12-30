"""Idle agents give their memory back.

An agent CLI and the tool servers it starts stay in memory after its turn ends (a Codex run: about 700 MB). After
`idle_close_min` quiet minutes the bridge ends that process. The run stays in the panel and the next message starts
it again: Codex reopens its saved thread, other agents get a recap. A recap loses detail, so those wait six times
longer before they are closed.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import Callable

from .run import LIVE, RUNS, Run

BUSY_CPU = 10.0  # percent over the whole family: a quiet agent sits near 0, a render or a build far above
SHELLS = ("sh", "bash", "zsh", "dash", "fish")
LEFTOVER_GRACE_S = 1.0  # short: a bridge restart waits for every close
RECAP_WAIT = 6  # an agent that can only be restarted with a recap waits this many times idle_close_min
CHECK_EVERY_S = 30

Table = dict[int, tuple[int, float, str]]  # pid -> (parent pid, cpu percent, command line)


def table() -> Table:
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pcpu=,command="], capture_output=True, text=True,
                             timeout=10, env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    rows: Table = {}
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            rows[int(parts[0])] = (int(parts[1]), float(parts[2]), parts[3])
    return rows


def tree(pid: int, rows: Table) -> list[int]:
    """Every process started under `pid`, however deep."""
    children: dict[int, list[int]] = {}
    for child, (parent, _, _) in rows.items():
        children.setdefault(parent, []).append(child)
    found, queue = [], [pid]
    while queue:
        for child in children.get(queue.pop(), []):
            found.append(child)
            queue.append(child)
    return found


def busy(pid: int, rows: Table) -> str:
    """Why this agent is still working although its turn ended, or "". A command it left running must survive."""
    below = tree(pid, rows)
    if sum(rows[p][1] for p in [pid, *below] if p in rows) >= BUSY_CPU:
        return "it is still using the processor"
    for child in below:
        words = rows[child][2].split()
        if len(words) > 1 and os.path.basename(words[0]) in SHELLS and words[1] in ("-c", "-lc"):
            return "a command it started is still running"
    return ""


def process_of(adapter: object):
    """The adapter's agent process, when it holds one."""
    return getattr(adapter, "proc", None) or getattr(getattr(adapter, "rpc", None), "proc", None)


def wait_minutes(run: Run, minutes: int) -> int:
    """How long this run must be quiet: `minutes` when its conversation can be reopened exactly."""
    return minutes if run.spec.get("protocol") == "codex-app-server" else minutes * RECAP_WAIT


def due(run: Run, now: float, minutes: int) -> bool:
    """Quiet long enough, owes nothing, and still holds a live process."""
    if minutes <= 0 or run.parked or getattr(run, "closed", False):
        return False
    if run.status in LIVE or run.pending or run.queued:
        return False
    proc = process_of(run.adapter)
    if proc is None or proc.poll() is not None:
        return False
    return now - max(run.ended_at or run.started_at, run.last_activity) >= wait_minutes(run, minutes) * 60


def helpers(adapter: object, rows: Table) -> dict[int, str]:
    """The processes under an agent, noted before it is closed: pid -> command line."""
    proc = process_of(adapter)
    pid = getattr(proc, "pid", None)
    return {p: rows[p][2] for p in tree(pid, rows)} if isinstance(pid, int) else {}


def listening(pid: int) -> bool:
    """True for a process serving a network port: a shared service others may use, not a private helper."""
    try:
        out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-t"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return True  # cannot tell: leave it running
    return bool(out.strip())


def end_leftovers(noted: dict[int, str], grace: float = LEFTOVER_GRACE_S) -> list[int]:
    """Ask helpers that outlived their agent to stop. A pid now showing another command is left alone."""
    if not noted:
        return []
    deadline = time.time() + grace
    while True:
        rows = table()
        alive = [pid for pid, command in noted.items() if pid in rows and rows[pid][2] == command]
        if not alive or time.time() >= deadline:
            break
        time.sleep(0.1)
    ended = []
    for pid in alive:
        if not listening(pid):
            try:
                os.kill(pid, signal.SIGTERM)
                ended.append(pid)
            except OSError:
                pass
    return ended


def park(run: Run, now: float, minutes: int, rows: Table) -> bool:
    """Close a due run's process and keep the run. False when it is not due or still working."""
    if not run.gate.acquire(blocking=False):  # a request is acting on it right now: try again next round
        return False
    try:  # while held, a message arriving waits, then finds the run parked and restarts it
        if not due(run, now, minutes):
            return False
        adapter = run.adapter
        if busy(getattr(process_of(adapter), "pid", 0), rows):
            return False
        noted = helpers(adapter, rows)
        run.parked = True
        run.adapter = None  # its exit callback now sees it is no longer the run's
    finally:
        run.gate.release()
    try:
        adapter.close()
    except Exception as exc:
        run.add("warning", f"could not close the idle agent cleanly: {exc}")
    end_leftovers(noted)
    from . import hermes_gateway  # it reads this module's process table, so it is imported here
    hermes_gateway.release(run, list(RUNS.values()))
    if run.parked:  # a message may have restarted it while the old process was closing
        run.add("status", f"idle for {wait_minutes(run, minutes)} min: closed the agent to free memory. "
                          "Send a message to pick it up again")
        run.set(activity="resting (closed to free memory)")
    return True


def reap(runs: list[Run], minutes: int) -> int:
    """Park every run that is due. Returns how many."""
    now = time.time()
    ready = [r for r in runs if due(r, now, minutes)]
    if not ready:
        return 0
    rows = table()
    return sum(park(r, now, minutes, rows) for r in ready) if rows else 0


def watch(runs: Callable[[], list[Run]], minutes: Callable[[], int]) -> None:
    """Its own loop: closing many agents takes time, and lease renewals must not wait for it."""
    while True:
        time.sleep(CHECK_EVERY_S)
        try:
            reap(runs(), minutes())
        except Exception as exc:  # a failed round is tried again next time
            print(f"modstage: could not close idle agents: {exc}", flush=True)
