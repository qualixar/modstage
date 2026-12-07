"""Read-only Antigravity Host Session telemetry reader for ModStage.

Reads standard local Antigravity session metadata (`conversation_summaries.db` and
`brain/<conversation_id>/.system_generated/logs/transcript.jsonl`) with an
(mtime_ns, size) cache so 1.6s UI polling costs < 1 ms and burns zero LLM tokens.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import urllib.parse
from pathlib import Path

AGY_DATA_DIR = Path(os.environ.get("ANTIGRAVITY_DATA_DIR", Path.home() / ".gemini" / "antigravity"))
_CACHE_LOCK = threading.Lock()
_TRANSCRIPT_CACHE: dict[str, tuple[int, int, dict]] = {}
_MAX_TRANSCRIPT_CACHE = 64


def _safe_int(val) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _context_window_for(model: str) -> int:
    m = (model or "").lower()
    if "hydrogen" in m or "carbon" in m or "[1m]" in m:
        return 1_000_000
    if "neon" in m:
        return 512_000
    if "claude" in m:
        return 200_000
    return 1_000_000


def _decode_ws_uri(uri: str) -> str:
    if uri.startswith("file://"):
        parsed = urllib.parse.urlparse(uri)
        path = urllib.parse.unquote(parsed.path)
    else:
        path = uri
    try:
        return os.path.realpath(path)
    except OSError:
        return path


def _parse_transcript(path: Path) -> dict:
    empty = {
        "last_model": "",
        "context_used": 0,
        "context_window": 1_000_000,
        "context_pct": None,
        "bottleneck_model": "",
        "bottleneck_window": 1_000_000,
        "bottleneck_pct": None,
        "compact_recommended": False,
        "orchestrator_mode": False,
        "compact_at": 800_000,
        "last_cache_hit_pct": None,
        "session_cache_hit_pct": None,
        "last_step_at": "",
        "totals": {"calls": 0, "total_in": 0, "fresh_in": 0, "cache_read": 0, "output": 0},
        "per_model": [],
    }
    try:
        st = path.stat()
    except OSError:
        return empty
    key = str(path)
    with _CACHE_LOCK:
        cached = _TRANSCRIPT_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

    by_model: dict[str, dict] = {}
    tot_calls = 0
    tot_fresh = 0
    tot_cache = 0
    tot_out = 0
    last_model = ""
    last_fresh = 0
    last_cache = 0
    last_out = 0
    last_ts = ""

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                if d.get("input_tokens") is None and d.get("cache_read_tokens") is None:
                    continue
                model = str(d.get("model") or "unknown")
                fresh = _safe_int(d.get("input_tokens"))
                cache_read = _safe_int(d.get("cache_read_tokens"))
                out_tok = _safe_int(d.get("output_tokens"))
                total_in = fresh + cache_read

                tot_calls += 1
                tot_fresh += fresh
                tot_cache += cache_read
                tot_out += out_tok

                last_model = model
                last_fresh = fresh
                last_cache = cache_read
                last_out = out_tok
                last_ts = str(d.get("created_at") or "")

                row = by_model.get(model)
                if row is None:
                    row = {
                        "model": model,
                        "calls": 0,
                        "total_in": 0,
                        "fresh_in": 0,
                        "cache_read": 0,
                        "output": 0,
                        "last_context_used": 0,
                        "context_window": _context_window_for(model),
                    }
                    by_model[model] = row
                row["calls"] += 1
                row["total_in"] += total_in
                row["fresh_in"] += fresh
                row["cache_read"] += cache_read
                row["output"] += out_tok
                row["last_context_used"] = total_in + out_tok
    except OSError:
        return empty

    per_model = []
    for row in by_model.values():
        ti = row["total_in"]
        row["cache_hit_pct"] = round(100.0 * row["cache_read"] / ti, 1) if ti > 0 else None
        per_model.append(row)
    per_model.sort(key=lambda r: r["calls"], reverse=True)

    tot_in = tot_fresh + tot_cache
    last_tot_in = last_fresh + last_cache
    last_ctx_used = last_tot_in + last_out
    last_ctx_win = _context_window_for(last_model)
    known_models = [r for r in per_model if r["model"] != "unknown" and r.get("context_window")]
    if known_models:
        bn = min(known_models, key=lambda r: r["context_window"])
        bn_model = bn["model"]
        bn_win = bn["context_window"]
    else:
        bn_model = last_model
        bn_win = last_ctx_win
    bn_pct = round(min(100.0, 100.0 * last_ctx_used / bn_win), 1) if (bn_win and last_ctx_used) else None
    compact_rec = bool(bn_pct is not None and bn_pct >= 75.0)
    distinct_windows = {r["context_window"] for r in known_models if r.get("context_window")}
    orchestrator_mode = len(distinct_windows) >= 2
    compact_at = int(bn_win * 0.80) if bn_win else 0
    for row in per_model:
        cw = row.get("context_window") or 0
        row["current_context_pct"] = (
            round(min(100.0, 100.0 * last_ctx_used / cw), 1)
            if (cw and last_ctx_used and row["model"] != "unknown")
            else None
        )
    result = {
        "last_model": last_model,
        "context_used": last_ctx_used,
        "context_window": last_ctx_win,
        "context_pct": round(min(100.0, 100.0 * last_ctx_used / last_ctx_win), 1) if (last_ctx_win and last_ctx_used) else None,
        "bottleneck_model": bn_model,
        "bottleneck_window": bn_win,
        "bottleneck_pct": bn_pct,
        "compact_recommended": compact_rec,
        "orchestrator_mode": orchestrator_mode,
        "compact_at": compact_at,
        "last_cache_hit_pct": round(100.0 * last_cache / last_tot_in, 1) if last_tot_in > 0 else None,
        "session_cache_hit_pct": round(100.0 * tot_cache / tot_in, 1) if tot_in > 0 else None,
        "last_step_at": last_ts,
        "totals": {
            "calls": tot_calls,
            "total_in": tot_in,
            "fresh_in": tot_fresh,
            "cache_read": tot_cache,
            "output": tot_out,
        },
        "per_model": per_model,
    }
    with _CACHE_LOCK:
        if len(_TRANSCRIPT_CACHE) >= _MAX_TRANSCRIPT_CACHE and key not in _TRANSCRIPT_CACHE:
            oldest = next(iter(_TRANSCRIPT_CACHE))
            _TRANSCRIPT_CACHE.pop(oldest, None)
        _TRANSCRIPT_CACHE[key] = (st.st_mtime_ns, st.st_size, result)
    return result


def collect_host_telemetry(workspace: str = "", conversation_id: str = "") -> dict:
    """Return read-only Antigravity host session telemetry, optionally filtered by workspace or conversation_id."""
    db_path = AGY_DATA_DIR / "conversation_summaries.db"
    if not db_path.is_file():
        return {"available": False, "reason": "No local Antigravity session database found.", "workspaces": []}

    norm_ws = os.path.realpath(os.path.expanduser(workspace)) if workspace else ""
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT conversation_id, title, step_count, last_modified_time, workspace_uris "
                "FROM conversation_summaries "
                "WHERE COALESCE(parent_conversation_id, '') = '' "
                "ORDER BY last_modified_time DESC LIMIT 200"
            ).fetchall()
            sub_counts = dict(
                con.execute(
                    "SELECT parent_conversation_id, COUNT(*) FROM conversation_summaries "
                    "WHERE COALESCE(parent_conversation_id, '') != '' GROUP BY parent_conversation_id"
                ).fetchall()
            )
        finally:
            con.close()
    except sqlite3.Error as exc:
        return {"available": False, "reason": f"Antigravity session DB unreadable: {exc}", "workspaces": []}

    home_real = os.path.realpath(str(Path.home()))
    parsed_rows = []
    seen_ws: list[str] = []
    for cid, title, steps, mtime, ws_json in rows:
        try:
            uris = json.loads(ws_json or "[]")
        except ValueError:
            uris = []
        ws_paths = [_decode_ws_uri(str(u)) for u in uris if u]
        for wp in ws_paths:
            if wp and wp != home_real and "/.gemini/config/plugins/" not in wp and os.path.isdir(wp) and wp not in seen_ws:
                seen_ws.append(wp)
        parsed_rows.append((str(cid), str(title or ""), int(steps or 0), str(mtime or ""), ws_paths))

    host_workspaces = [{"cwd": w, "label": Path(w).name or w} for w in seen_ws[:10]]

    if norm_ws:
        exact = [r for r in parsed_rows if norm_ws in r[4]]
        enclosing = [
            r for r in parsed_rows
            if r not in exact and any(norm_ws.startswith(w + os.sep) or w.startswith(norm_ws + os.sep) for w in r[4])
        ]
        scoped_rows = exact + enclosing
    else:
        scoped_rows = parsed_rows

    req_conv = str(conversation_id or "").strip()
    chosen = None
    explicit_miss = False
    if req_conv and req_conv != "__all__":
        chosen = next((r for r in scoped_rows if r[0] == req_conv), None)
        if chosen is None:
            chosen = next((r for r in parsed_rows if r[0] == req_conv), None)
        if chosen is None:
            explicit_miss = True
    if chosen is None and not explicit_miss and scoped_rows:
        chosen = scoped_rows[0]

    recent_sessions = [
        {
            "id": r_cid,
            "short_id": r_cid[:8],
            "title": r_title or r_cid[:8],
            "workspace": Path(r_ws[0]).name if r_ws else "",
            "workspace_path": r_ws[0] if r_ws else "",
            "steps": r_steps,
        }
        for r_cid, r_title, r_steps, _rm, r_ws in scoped_rows[:12]
    ]

    if chosen is None:
        msg = (
            f"No Antigravity host session matched {Path(norm_ws).name}."
            if norm_ws else "No Antigravity host sessions recorded yet."
        )
        return {"available": False, "reason": msg, "workspaces": host_workspaces, "recent_sessions": recent_sessions}

    cid, title, steps, _mtime, ws_paths = chosen
    matched_ws = ws_paths[0] if ws_paths else ""
    transcript = AGY_DATA_DIR / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
    metrics = _parse_transcript(transcript)

    return {
        "available": True,
        "conversation_id": cid,
        "selected_conversation_id": req_conv,
        "short_id": cid[:8],
        "title": title or cid[:8],
        "workspace": matched_ws,
        "workspace_label": Path(matched_ws).name if matched_ws else "",
        "subagents": int(sub_counts.get(cid, 0)),
        "steps": steps,
        "workspaces": host_workspaces,
        "recent_sessions": recent_sessions,
        **metrics,
    }


def active_conversation_id(workspace: str = "") -> str:
    """Return the latest active Antigravity host conversation_id for workspace, or ''."""
    res = collect_host_telemetry(workspace=workspace, conversation_id="")
    return str(res.get("conversation_id") or "") if res.get("available") else ""
