"""Persistent SQLite history store for ModStage Child-CLI runs.

Stores run summaries, usage, cost, and workspace/session attribution in
`<home>/runs_history.db` (mode 0600, WAL) so completed runs, counts, token
totals, cache-hit %, and event logs survive bridge restarts and plugin reloads
without weakening live per-session HTTP capability isolation.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

_LOCK = threading.Lock()
_SCHEMA_DONE: set[str] = set()
_MAX_HISTORY_ROWS = 500
_BOOT_ID = uuid.uuid4().hex[:12]


def _db_path(base_dir: Path) -> Path:
    return base_dir / "runs_history.db"


def _connect(base_dir: Path) -> sqlite3.Connection:
    base_dir.mkdir(parents=True, exist_ok=True)
    dbp = _db_path(base_dir)
    if not dbp.exists():
        fd = os.open(str(dbp), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    con = sqlite3.connect(str(dbp), timeout=5.0)
    key = str(dbp)
    if key not in _SCHEMA_DONE:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS runs_history (
                id TEXT PRIMARY KEY,
                host_session_id TEXT NOT NULL DEFAULT '',
                engine TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                color TEXT NOT NULL DEFAULT '#8E9AAF',
                steer TEXT NOT NULL DEFAULT 'queue',
                model TEXT,
                effort TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT '',
                cwd TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'done',
                activity TEXT NOT NULL DEFAULT '',
                autonomy TEXT NOT NULL DEFAULT 'ask',
                started_at REAL NOT NULL DEFAULT 0,
                ended_at REAL,
                elapsed_s REAL NOT NULL DEFAULT 0,
                usage_json TEXT NOT NULL DEFAULT '{}',
                events_count INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                final_text TEXT NOT NULL DEFAULT '',
                dismissed INTEGER NOT NULL DEFAULT 0,
                bridge_pid INTEGER NOT NULL DEFAULT 0,
                bridge_boot_id TEXT NOT NULL DEFAULT '',
                owner_surface TEXT NOT NULL DEFAULT 'claude',
                owner_hash TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0
            )
            """
        )
        cols = {r[1] for r in con.execute("PRAGMA table_info(runs_history)").fetchall()}
        if "bridge_pid" not in cols:
            con.execute("ALTER TABLE runs_history ADD COLUMN bridge_pid INTEGER NOT NULL DEFAULT 0")
        if "bridge_boot_id" not in cols:
            con.execute("ALTER TABLE runs_history ADD COLUMN bridge_boot_id TEXT NOT NULL DEFAULT ''")
        if "owner_surface" not in cols:
            con.execute("ALTER TABLE runs_history ADD COLUMN owner_surface TEXT NOT NULL DEFAULT 'claude'")
            con.execute("UPDATE runs_history SET owner_surface = 'antigravity' WHERE COALESCE(host_session_id, '') != ''")
        if "owner_hash" not in cols:
            con.execute("ALTER TABLE runs_history ADD COLUMN owner_hash TEXT NOT NULL DEFAULT ''")
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_runs_history_updated ON runs_history(updated_at DESC)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_runs_history_cwd ON runs_history(cwd)"
        )
        con.commit()
        _SCHEMA_DONE.add(key)
    return con


def save_run(
    base_dir: Path,
    summary: dict,
    final_text: str = "",
    owner_surface: str = "",
    owner_hash: str = "",
) -> None:
    """Upsert a run summary snapshot into runs_history.db."""
    rid = str(summary.get("id") or "").strip()
    if not rid:
        return
    now = time.time()
    usage_json = json.dumps(summary.get("usage") or {})
    surface = owner_surface if owner_surface in ("antigravity", "claude") else (
        "antigravity" if str(summary.get("host_session_id") or "").strip() else "claude"
    )
    ohash = str(owner_hash or "").strip()[:128]
    with _LOCK:
        try:
            con = _connect(base_dir)
            try:
                con.execute(
                    """
                    INSERT INTO runs_history (
                        id, host_session_id, engine, name, color, steer, model, effort,
                        label, cwd, status, activity, autonomy, started_at, ended_at,
                        elapsed_s, usage_json, events_count, error, final_text,
                        bridge_pid, bridge_boot_id, owner_surface, owner_hash, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        host_session_id = CASE WHEN excluded.host_session_id != '' THEN excluded.host_session_id ELSE runs_history.host_session_id END,
                        model = COALESCE(excluded.model, runs_history.model),
                        effort = CASE WHEN excluded.effort != '' THEN excluded.effort ELSE runs_history.effort END,
                        label = CASE WHEN excluded.label != '' THEN excluded.label ELSE runs_history.label END,
                        status = excluded.status,
                        activity = excluded.activity,
                        ended_at = COALESCE(excluded.ended_at, runs_history.ended_at),
                        elapsed_s = excluded.elapsed_s,
                        usage_json = excluded.usage_json,
                        events_count = excluded.events_count,
                        error = excluded.error,
                        final_text = CASE WHEN excluded.final_text != '' THEN excluded.final_text ELSE runs_history.final_text END,
                        bridge_pid = excluded.bridge_pid,
                        bridge_boot_id = excluded.bridge_boot_id,
                        owner_surface = CASE WHEN runs_history.owner_surface != '' THEN runs_history.owner_surface ELSE excluded.owner_surface END,
                        owner_hash = CASE WHEN runs_history.owner_hash != '' THEN runs_history.owner_hash ELSE excluded.owner_hash END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rid,
                        str(summary.get("host_session_id") or ""),
                        str(summary.get("engine") or ""),
                        str(summary.get("name") or summary.get("engine") or ""),
                        str(summary.get("color") or "#8E9AAF"),
                        str(summary.get("steer") or "queue"),
                        summary.get("model"),
                        str(summary.get("effort") or ""),
                        str(summary.get("label") or ""),
                        str(summary.get("cwd") or ""),
                        str(summary.get("status") or "done"),
                        str(summary.get("activity") or ""),
                        str(summary.get("autonomy") or "ask"),
                        float(summary.get("started_at") or now),
                        summary.get("ended_at"),
                        float(summary.get("elapsed_s") or 0.0),
                        usage_json,
                        int(summary.get("events") or 0),
                        summary.get("error"),
                        str(final_text or "")[:16000],
                        os.getpid(),
                        _BOOT_ID,
                        surface,
                        ohash,
                        now,
                    ),
                )
                con.commit()
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def mark_orphans_done(base_dir: Path, force: bool = False) -> None:
    """On bridge startup, settle previously live runs whose owning bridge PID is no longer alive."""
    dbp = _db_path(base_dir)
    if not dbp.is_file():
        return
    now = time.time()
    my_pid = os.getpid()
    with _LOCK:
        try:
            con = _connect(base_dir)
            try:
                live_rows = con.execute(
                    "SELECT id, bridge_pid FROM runs_history WHERE status IN ('starting', 'running')"
                ).fetchall()
                orphan_ids = [
                    rid for rid, bpid in live_rows
                    if force or int(bpid or 0) <= 0 or int(bpid) == my_pid or not _pid_alive(int(bpid))
                ]
                for rid in orphan_ids:
                    con.execute(
                        """
                        UPDATE runs_history
                        SET status = 'done',
                            activity = 'previous session ended',
                            ended_at = COALESCE(ended_at, ?),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (now, now, rid),
                    )
                # Keep table bounded to most recent _MAX_HISTORY_ROWS entries
                con.execute(
                    """
                    DELETE FROM runs_history
                    WHERE id NOT IN (
                        SELECT id FROM runs_history ORDER BY updated_at DESC LIMIT ?
                    )
                    """,
                    (_MAX_HISTORY_ROWS,),
                )
                con.commit()
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            pass


def dismiss_run(base_dir: Path, run_id: str) -> None:
    """Hide an archived run from the Stage panel while keeping telemetry clean if explicitly closed."""
    dbp = _db_path(base_dir)
    if not dbp.is_file() or not run_id:
        return
    with _LOCK:
        try:
            con = _connect(base_dir)
            try:
                con.execute("UPDATE runs_history SET dismissed = 1, updated_at = ? WHERE id = ?", (time.time(), run_id))
                con.commit()
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            pass


def _ro_uri(dbp: Path) -> str:
    return f"{dbp.resolve().as_uri()}?mode=ro"


def get_run_meta(base_dir: Path, run_id: str) -> dict | None:
    """Return ownership & surface metadata for one persisted run row."""
    dbp = _db_path(base_dir)
    if not dbp.is_file() or not run_id:
        return None
    try:
        con = sqlite3.connect(_ro_uri(dbp), uri=True, timeout=2.0)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(runs_history)").fetchall()}
            oh_expr = "owner_hash" if "owner_hash" in cols else "''"
            row = con.execute(
                f"SELECT id, owner_surface, {oh_expr}, host_session_id, bridge_pid, status, dismissed FROM runs_history WHERE id = ?",
                (run_id,),
            ).fetchone()
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return None
    if not row:
        return None
    return {
        "id": str(row[0]),
        "owner_surface": str(row[1] or "claude"),
        "owner_hash": str(row[2] or ""),
        "host_session_id": str(row[3] or ""),
        "bridge_pid": int(row[4] or 0),
        "status": str(row[5] or "done"),
        "dismissed": bool(row[6]),
    }


def list_conv_owners(base_dir: Path, limit: int = 500) -> dict[str, str]:
    """Return {run_id: host_session_id} for persisted Antigravity runs so conversation allowlists survive restarts."""
    dbp = _db_path(base_dir)
    if not dbp.is_file():
        return {}
    try:
        con = sqlite3.connect(_ro_uri(dbp), uri=True, timeout=2.0)
        try:
            rows = con.execute(
                """
                SELECT id, host_session_id
                FROM runs_history
                WHERE owner_surface = 'antigravity' AND COALESCE(host_session_id, '') != ''
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (max(1, min(limit, _MAX_HISTORY_ROWS)),),
            ).fetchall()
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return {}
    return {str(rid): str(hsid) for rid, hsid in rows if rid and hsid}


def list_runs(
    base_dir: Path,
    limit: int = 200,
    include_dismissed: bool = False,
    antigravity_only: bool = False,
) -> list[dict]:
    """Return archived runs newest-last (matching bridge GET /runs order)."""
    dbp = _db_path(base_dir)
    if not dbp.is_file():
        return []
    try:
        con = sqlite3.connect(_ro_uri(dbp), uri=True, timeout=2.0)
        try:
            clauses = []
            if not include_dismissed:
                clauses.append("dismissed = 0")
            if antigravity_only:
                clauses.append("owner_surface = 'antigravity'")
                clauses.append("COALESCE(host_session_id, '') != ''")
                clauses.append("status NOT IN ('starting', 'running')")
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = con.execute(
                f"""
                SELECT id, host_session_id, engine, name, color, steer, model, effort,
                       label, cwd, status, activity, autonomy, started_at, ended_at,
                       elapsed_s, usage_json, events_count, error, final_text
                FROM runs_history
                {where}
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (max(1, min(limit, _MAX_HISTORY_ROWS)),),
            ).fetchall()
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return []

    out: list[dict] = []
    for row in reversed(rows):
        (
            rid, hsid, engine, name, color, steer, model, effort,
            label, cwd, status, activity, autonomy, started_at, ended_at,
            elapsed_s, usage_json, events_count, error, _final_text,
        ) = row
        try:
            usage = json.loads(usage_json or "{}")
            if not isinstance(usage, dict):
                usage = {}
        except ValueError:
            usage = {}
        norm_status = "done" if status in ("starting", "running") else status
        out.append({
            "id": rid,
            "engine": engine,
            "name": name or engine,
            "color": color or "#8E9AAF",
            "steer": steer or "queue",
            "model": model,
            "effort": effort or "",
            "label": label or "",
            "cwd": cwd or "",
            "host_session_id": hsid or "",
            "status": norm_status,
            "activity": activity or "finished",
            "autonomy": autonomy or "ask",
            "started_at": started_at or 0.0,
            "ended_at": ended_at,
            "elapsed_s": round(float(elapsed_s or 0.0), 1),
            "quiet_s": 0,
            "stuck": False,
            "usage": {
                "input": int(usage.get("input") or 0),
                "cached": int(usage.get("cached") or 0),
                "output": int(usage.get("output") or 0),
                "reasoning": int(usage.get("reasoning") or 0),
                "context_used": int(usage.get("context_used") or 0),
                "context_window": usage.get("context_window"),
                "cost_usd": usage.get("cost_usd"),
            },
            "events": int(events_count or 0),
            "error": error,
            "session_id": None,
            "pending": [],
            "blocked": "",
            "queued": 0,
            "waiting_on_user": False,
            "touched": [],
            "owns": [],
            "archived": True,
            "read_only": True,
        })
    return out


def read_run_detail(base_dir: Path, run_id: str, after: int = 0) -> dict | None:
    """Return read-only detail + events from runs_history.db and runs/<id>.jsonl."""
    dbp = _db_path(base_dir)
    if not dbp.is_file() or not run_id:
        return None
    runs = [r for r in list_runs(base_dir, limit=_MAX_HISTORY_ROWS, include_dismissed=True) if r["id"] == run_id]
    if not runs:
        return None
    summary = runs[0]
    events: list[dict] = []
    log_path = base_dir / "runs" / f"{run_id}.jsonl"
    if log_path.is_file():
        try:
            with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(ev, dict) and int(ev.get("seq") or 0) > after:
                        events.append(ev)
        except OSError:
            pass
    return {
        "run": summary,
        "events": events[-500:],
        "partial": "",
        "after": after,
    }
