"""Read-only Antigravity Host Session & Subagent telemetry reader for ModStage.

Reads standard local Antigravity session metadata (`conversation_summaries.db` and
`brain/<conversation_id>/.system_generated/logs/transcript.jsonl`) with an
(mtime_ns, size) cache so 1.6s UI polling costs < 2 ms and burns zero LLM tokens.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

AGY_DATA_DIR = Path(os.environ.get("ANTIGRAVITY_DATA_DIR", Path.home() / ".gemini" / "antigravity"))
_CACHE_LOCK = threading.Lock()
_TRANSCRIPT_CACHE: dict[str, tuple[int, int, dict]] = {}
_SUBAGENT_EVENTS_CACHE: dict[str, tuple[int, int, list[dict]]] = {}
_MAX_TRANSCRIPT_CACHE = 96


def _safe_int(val) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _parse_iso_ts(val: str | None) -> float:
    s = str(val or "").strip()
    if not s:
        return 0.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _context_window_for(model: str, cli_surface: bool = False) -> int | None:
    m = (model or "").lower()
    if "claude" in m:
        return 200_000
    if cli_surface and any(k in m for k in ("hydrogen", "helium", "neon", "carbon", "argon", "[1m]")):
        return 1_048_576
    if "hydrogen" in m or "carbon" in m or "[1m]" in m:
        return 1_000_000
    if "neon" in m or "helium" in m:
        return 512_000
    return None


def _is_orch_pair(m1: str, m2: str) -> bool:
    """True when m1 and m2 form a known Antigravity planner+executor Orchestrator pair (neon/carbon + hydrogen/helium)."""
    a = (m1 or "").lower()
    b = (m2 or "").lower()
    if not a or not b or a == b:
        return False
    a_exec = ("hydrogen" in a) or ("helium" in a)
    b_exec = ("hydrogen" in b) or ("helium" in b)
    a_plan = ("neon" in a) or ("carbon" in a)
    b_plan = ("neon" in b) or ("carbon" in b)
    return (a_exec and b_plan) or (b_exec and a_plan)


def _is_orch_capable(model: str) -> bool:
    m = (model or "").lower()
    return ("hydrogen" in m) or ("helium" in m) or ("neon" in m) or ("carbon" in m)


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


def _extract_subagent_meta(blob: bytes | None) -> dict:
    """Extract subagent role, type_name, and requested_model from raw_summary protobuf bytes."""
    if not blob or not isinstance(blob, (bytes, bytearray)):
        return {}
    fields: dict[str, str] = {}

    def walk(buf: bytes, prefix: str = "", depth: int = 0) -> None:
        i = 0
        n = len(buf)
        while i < n:
            tag = 0
            shift = 0
            while i < n:
                b = buf[i]
                i += 1
                tag |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
                if shift > 35:
                    return
            field_no = tag >> 3
            wire = tag & 7
            if field_no <= 0:
                return
            if wire == 0:
                while i < n and (buf[i] & 0x80):
                    i += 1
                i += 1
            elif wire == 1:
                i += 8
            elif wire == 5:
                i += 4
            elif wire == 2:
                length = 0
                shift = 0
                while i < n:
                    b = buf[i]
                    i += 1
                    length |= (b & 0x7F) << shift
                    if not (b & 0x80):
                        break
                    shift += 7
                    if shift > 35:
                        return
                if length < 0 or i + length > n:
                    return
                chunk = buf[i : i + length]
                i += length
                key = f"{prefix}.{field_no}" if prefix else str(field_no)
                if key in ("17.8.1", "17.8.2", "17.8.12", "17.4.1"):
                    try:
                        s = chunk.decode("utf-8").strip()
                        if s and all(32 <= ord(c) < 127 or ord(c) >= 160 for c in s):
                            fields[key] = s
                            continue
                    except UnicodeDecodeError:
                        pass
                if depth < 2 and length > 2:
                    walk(chunk, key, depth + 1)
            else:
                return

    try:
        walk(bytes(blob))
    except Exception:
        return {}
    return {
        "role": fields.get("17.8.2", ""),
        "type_name": fields.get("17.8.1") or fields.get("17.4.1") or "",
        "requested_model": fields.get("17.8.12", ""),
    }


def _parse_transcript(path: Path) -> dict:
    empty = {
        "last_model": "",
        "active_models": [],
        "context_used": 0,
        "context_window": 1_000_000,
        "context_pct": None,
        "bottleneck_model": "",
        "bottleneck_window": 1_000_000,
        "bottleneck_pct": None,
        "compact_recommended": False,
        "compacted": False,
        "compactions": 0,
        "orchestrator_mode": False,
        "compact_at": 800_000,
        "last_cache_hit_pct": None,
        "session_cache_hit_pct": None,
        "first_step_at": "",
        "last_step_at": "",
        "totals": {"calls": 0, "total_in": 0, "fresh_in": 0, "cache_read": 0, "output": 0},
        "per_model": [],
    }
    try:
        st = path.stat()
    except OSError:
        return empty
    key = str(path)
    is_cli_surface = "/antigravity-cli/" in path.as_posix()
    with _CACHE_LOCK:
        cached = _TRANSCRIPT_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

    by_model: dict[str, dict] = {}
    tot_calls = 0
    tot_fresh = 0
    tot_cache = 0
    tot_out = 0
    last_real_model = ""
    last_fresh = 0
    last_cache = 0
    last_out = 0
    first_ts = ""
    last_ts = ""

    turn_idx = 0
    compactions = 0
    just_compacted = False
    last_checkpoint_out = 0
    # RLE segments within the current post-compaction epoch: [model, count, last_turn_idx]
    epoch_segs: list[list] = []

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

                step_type = str(d.get("type") or "").upper()
                ts = str(d.get("created_at") or "")
                if ts and not first_ts:
                    first_ts = ts
                if ts:
                    last_ts = ts

                if step_type == "USER_INPUT":
                    turn_idx += 1
                    continue

                # CHECKPOINT steps summarize the pre-compaction transcript and may omit input_tokens.
                # Always process CHECKPOINT before token-field filtering so compaction resets context reliably.
                if step_type == "CHECKPOINT":
                    fresh = _safe_int(d.get("input_tokens"))
                    cache_read = _safe_int(d.get("cache_read_tokens"))
                    out_tok = _safe_int(d.get("output_tokens"))
                    if fresh or cache_read or out_tok:
                        tot_calls += 1
                        tot_fresh += fresh
                        tot_cache += cache_read
                        tot_out += out_tok
                    compactions += 1
                    just_compacted = True
                    last_checkpoint_out = out_tok
                    epoch_segs = []
                    continue

                if d.get("input_tokens") is None and d.get("cache_read_tokens") is None:
                    continue

                raw_model = str(d.get("model") or "").strip()
                fresh = _safe_int(d.get("input_tokens"))
                cache_read = _safe_int(d.get("cache_read_tokens"))
                out_tok = _safe_int(d.get("output_tokens"))
                total_in = fresh + cache_read

                tot_calls += 1
                tot_fresh += fresh
                tot_cache += cache_read
                tot_out += out_tok

                if not raw_model or raw_model.lower() == "unknown":
                    continue

                just_compacted = False
                last_real_model = raw_model
                last_fresh = fresh
                last_cache = cache_read
                last_out = out_tok

                if epoch_segs and epoch_segs[-1][0] == raw_model:
                    epoch_segs[-1][1] += 1
                    epoch_segs[-1][2] = turn_idx
                else:
                    epoch_segs.append([raw_model, 1, turn_idx])

                row = by_model.get(raw_model)
                if row is None:
                    row = {
                        "model": raw_model,
                        "calls": 0,
                        "total_in": 0,
                        "fresh_in": 0,
                        "cache_read": 0,
                        "output": 0,
                        "last_context_used": 0,
                        "context_window": _context_window_for(raw_model, cli_surface=is_cli_surface),
                    }
                    by_model[raw_model] = row
                row["calls"] += 1
                row["total_in"] += total_in
                row["fresh_in"] += fresh
                row["cache_read"] += cache_read
                row["output"] += out_tok
                row["last_context_used"] = total_in + out_tok
    except OSError:
        return empty

    # Determine currently active model(s) and live Orchestrator status within the current compaction epoch.
    # Look across the last 2 user turns (with no cap on consecutive executor calls, so long 40+ call
    # Hydrogen stretches keep Neon's 512k bottleneck warning active and turn-start planning never flickers),
    # stopping at any non-Orchestrator model (e.g. Claude Opus) so manual model switches clear immediately.
    active_models: set[str] = {last_real_model} if last_real_model else set()
    orchestrator_mode = False
    if not just_compacted and len(epoch_segs) >= 2 and _is_orch_capable(last_real_model):
        latest_turn = epoch_segs[-1][2]
        min_turn = max(0, latest_turn - 1)
        recent_models: list[str] = []
        for seg_m, _seg_cnt, seg_turn in reversed(epoch_segs):
            if seg_turn < min_turn:
                break
            if not _is_orch_capable(seg_m):
                break
            if seg_m not in recent_models:
                recent_models.append(seg_m)
        pair_partner = next((m for m in recent_models[1:] if _is_orch_pair(last_real_model, m)), None)
        if pair_partner is not None:
            orchestrator_mode = True
            active_models = {last_real_model, pair_partner}

    tot_in = tot_fresh + tot_cache
    last_tot_in = last_fresh + last_cache
    if just_compacted:
        last_ctx_used = last_checkpoint_out
    else:
        last_ctx_used = last_tot_in + last_out
    last_ctx_win = _context_window_for(last_real_model, cli_surface=is_cli_surface)

    known_active = [
        (m, _context_window_for(m, cli_surface=is_cli_surface))
        for m in active_models
        if _context_window_for(m, cli_surface=is_cli_surface) is not None
    ]
    if known_active:
        bn_model, bn_win = min(known_active, key=lambda pair: (pair[1], pair[0]))
    else:
        bn_model = last_real_model
        bn_win = last_ctx_win

    bn_pct = round(min(100.0, 100.0 * last_ctx_used / bn_win), 1) if (bn_win and last_ctx_used) else None
    compact_rec = bool((not just_compacted) and bn_pct is not None and bn_pct >= 75.0)
    compact_at = int(bn_win * 0.80) if bn_win else 0

    per_model = []
    for row in by_model.values():
        ti = row["total_in"]
        cw = row.get("context_window") or 0
        is_active = row["model"] in active_models
        row["active"] = is_active
        row["cache_hit_pct"] = round(100.0 * row["cache_read"] / ti, 1) if ti > 0 else None
        row["last_context_pct"] = (
            round(min(100.0, 100.0 * row["last_context_used"] / cw), 1)
            if (cw and row["last_context_used"])
            else None
        )
        row["current_context_pct"] = (
            round(min(100.0, 100.0 * last_ctx_used / cw), 1)
            if (is_active and cw and last_ctx_used)
            else None
        )
        per_model.append(row)
    per_model.sort(key=lambda r: (not r["active"], -r["calls"]))

    result = {
        "last_model": last_real_model,
        "active_models": sorted(active_models),
        "context_used": last_ctx_used,
        "context_window": last_ctx_win,
        "context_pct": round(min(100.0, 100.0 * last_ctx_used / last_ctx_win), 1) if (last_ctx_win and last_ctx_used) else None,
        "bottleneck_model": bn_model,
        "bottleneck_window": bn_win,
        "bottleneck_pct": bn_pct,
        "compact_recommended": compact_rec,
        "compacted": just_compacted,
        "compactions": compactions,
        "orchestrator_mode": orchestrator_mode,
        "compact_at": compact_at,
        "last_cache_hit_pct": round(100.0 * last_cache / last_tot_in, 1) if last_tot_in > 0 else None,
        "session_cache_hit_pct": round(100.0 * tot_cache / tot_in, 1) if tot_in > 0 else None,
        "first_step_at": first_ts,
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


def _subagent_color(agent_type: str) -> str:
    t = (agent_type or "").lower()
    if "image" in t:
        return "#C084FC"
    if "research" in t:
        return "#38BDF8"
    if "browser" in t:
        return "#F59E0B"
    return "#34D399"


def _safe_transcript_path(cid: str) -> Path | None:
    """Resolve a conversation transcript path strictly confined inside AGY_DATA_DIR/brain."""
    clean = str(cid or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        return None
    try:
        brain_root = (AGY_DATA_DIR / "brain").resolve()
        candidate = (brain_root / clean / ".system_generated" / "logs" / "transcript.jsonl").resolve()
        if not candidate.is_relative_to(brain_root):
            return None
        return candidate
    except OSError:
        return None


def collect_subagents(parent_conversation_id: str, workspace: str = "", limit: int = 50) -> list[dict]:
    """Return Antigravity native subagents spawned under parent_conversation_id."""
    parent_cid = str(parent_conversation_id or "").strip()
    db_path = AGY_DATA_DIR / "conversation_summaries.db"
    if not parent_cid or not db_path.is_file():
        return []
    try:
        con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            rows = con.execute(
                """
                SELECT conversation_id, title, agent_name, status, killed, not_fully_idle,
                       step_count, last_modified_time, workspace_uris, raw_summary
                FROM conversation_summaries
                WHERE parent_conversation_id = ?
                ORDER BY last_modified_time DESC
                LIMIT ?
                """,
                (parent_cid, max(1, min(limit, 100))),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []

    subagents: list[dict] = []
    for cid, title, agent_name, raw_status, killed, not_idle, steps, mtime, ws_json, raw_blob in rows:
        cid = str(cid or "")
        meta = _extract_subagent_meta(raw_blob)
        agent_type = str(agent_name or meta.get("type_name") or "subagent").strip()
        role = str(meta.get("role") or title or agent_type or cid[:8]).strip()
        requested_model = str(meta.get("requested_model") or "").strip()

        ws_cwd = workspace
        if not ws_cwd and ws_json:
            try:
                uris = json.loads(ws_json)
                if isinstance(uris, list) and uris:
                    ws_cwd = _decode_ws_uri(str(uris[0]))
            except ValueError:
                pass

        transcript = _safe_transcript_path(cid)
        tmetrics = _parse_transcript(transcript) if (transcript and transcript.is_file()) else None
        totals = (tmetrics or {}).get("totals") or {}
        actual_model = (tmetrics or {}).get("last_model") or requested_model or agent_type

        if killed:
            status = "error"
            activity = "stopped"
        elif str(raw_status or "").upper() == "CASCADE_RUN_STATUS_RUNNING" or bool(not_idle):
            status = "running"
            activity = "working"
        else:
            status = "done"
            activity = "finished"

        start_ts = _parse_iso_ts((tmetrics or {}).get("first_step_at"))
        end_ts = _parse_iso_ts((tmetrics or {}).get("last_step_at")) or _parse_iso_ts(mtime)
        if not start_ts:
            start_ts = end_ts
        elapsed_s = max(0.0, round((end_ts - start_ts) if (start_ts and end_ts and end_ts >= start_ts) else 0.0, 1))
        step_cnt = _safe_int(steps)

        subagents.append({
            "id": f"sub-{cid}",
            "conversation_id": cid,
            "engine": "antigravity",
            "name": role,
            "agent_type": agent_type,
            "color": _subagent_color(agent_type),
            "model": actual_model,
            "requested_model": requested_model,
            "label": f"{agent_type} · {step_cnt} steps",
            "cwd": ws_cwd or "",
            "host_session_id": parent_cid,
            "status": status,
            "activity": activity,
            "steps": step_cnt,
            "started_at": start_ts,
            "ended_at": end_ts if status != "running" else None,
            "elapsed_s": elapsed_s,
            "usage": {
                "input": int(totals.get("total_in") or 0),
                "cached": int(totals.get("cache_read") or 0),
                "output": int(totals.get("output") or 0),
                "reasoning": 0,
                "context_used": int((tmetrics or {}).get("context_used") or 0),
                "context_window": (tmetrics or {}).get("context_window") if totals.get("calls") else None,
                "cost_usd": None,
            },
            "calls": int(totals.get("calls") or 0),
            "cache_hit_pct": (tmetrics or {}).get("session_cache_hit_pct"),
            "source": "antigravity_subagent",
            "read_only": True,
            "pending": [],
        })
    return subagents


def collect_subagents_for_sessions(
    parent_conversation_ids: list[str],
    workspace: str = "",
    limit: int = 60,
) -> list[dict]:
    """Return Antigravity native subagents across multiple host sessions (for 'All sessions in folder')."""
    clean_ids = [str(cid or "").strip() for cid in parent_conversation_ids if str(cid or "").strip()]
    if not clean_ids:
        return []
    combined: list[dict] = []
    seen: set[str] = set()
    for pcid in clean_ids[:12]:
        for s in collect_subagents(pcid, workspace=workspace, limit=30):
            sid = str(s.get("conversation_id") or s.get("id") or "")
            if sid and sid not in seen:
                seen.add(sid)
                combined.append(s)
    combined.sort(key=lambda s: float(s.get("ended_at") or s.get("started_at") or 0.0), reverse=True)
    return combined[:limit]


def collect_subagent_detail(subagent: dict, after: int = 0) -> dict:
    """Return read-only live/completed transcript events for an Antigravity subagent."""
    cid = str(subagent.get("conversation_id") or "").strip()
    transcript = _safe_transcript_path(cid)
    events: list[dict] = []
    if transcript and transcript.is_file():
        try:
            st = transcript.stat()
            cache_key = str(transcript)
            with _CACHE_LOCK:
                cached = _SUBAGENT_EVENTS_CACHE.get(cache_key)
                if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                    events = cached[2]
                else:
                    cached = None
            if cached is None:
                parsed: list[dict] = []
                seq = 0
                with transcript.open("r", encoding="utf-8", errors="replace") as fh:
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
                        ts = _parse_iso_ts(d.get("created_at"))
                        step_type = str(d.get("type") or "").upper()
                        tcalls = d.get("tool_calls") or []
                        if tcalls and isinstance(tcalls, list):
                            for tc in tcalls:
                                if not isinstance(tc, dict):
                                    continue
                                seq += 1
                                tname = str(tc.get("name") or "tool")
                                raw_args = tc.get("arguments") or tc.get("args") or ""
                                detail = raw_args if isinstance(raw_args, str) else json.dumps(raw_args)
                                parsed.append({
                                    "seq": seq,
                                    "ts": ts,
                                    "kind": "tool",
                                    "text": tname,
                                    "detail": detail[:1200] if detail else None,
                                })
                        thinking = str(d.get("thinking") or "").strip()
                        if thinking:
                            seq += 1
                            first_ln = thinking.splitlines()[0][:180]
                            parsed.append({
                                "seq": seq,
                                "ts": ts,
                                "kind": "thinking",
                                "text": first_ln,
                                "detail": thinking[:1500] if len(thinking) > len(first_ln) else None,
                            })
                        content = str(d.get("content") or "").strip()
                        if content and step_type == "PLANNER_RESPONSE":
                            seq += 1
                            first_ln = content.splitlines()[0][:200]
                            parsed.append({
                                "seq": seq,
                                "ts": ts,
                                "kind": "message",
                                "text": first_ln,
                                "detail": content[:2000] if len(content) > len(first_ln) else None,
                            })
                events = parsed[-300:]
                with _CACHE_LOCK:
                    if len(_SUBAGENT_EVENTS_CACHE) >= _MAX_TRANSCRIPT_CACHE and cache_key not in _SUBAGENT_EVENTS_CACHE:
                        _SUBAGENT_EVENTS_CACHE.pop(next(iter(_SUBAGENT_EVENTS_CACHE)), None)
                    _SUBAGENT_EVENTS_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, events)
        except OSError:
            events = []
    return {
        "run": subagent,
        "events": [e for e in events if e["seq"] > after],
        "partial": "",
        "after": after,
    }


def _cli_conversation_ids() -> set[str]:
    """Return conversation IDs created by headless antigravity-cli so they do not shadow App sessions."""
    if AGY_DATA_DIR.name != "antigravity":
        return set()
    cli_db = AGY_DATA_DIR.parent / "antigravity-cli" / "conversation_summaries.db"
    if not cli_db.is_file():
        return set()
    try:
        con = sqlite3.connect(f"{cli_db.resolve().as_uri()}?mode=ro", uri=True)
        try:
            return {str(r[0]) for r in con.execute("SELECT conversation_id FROM conversation_summaries").fetchall() if r and r[0]}
        finally:
            con.close()
    except sqlite3.Error:
        return set()


def _load_top_level_rows(db_path: Path) -> tuple[list[tuple[str, str, int, str, list[str], bool]], dict[str, int], list[str]]:
    """Load top-level conversations with running state, subagent counts, and discovered workspaces."""
    con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        cols = {str(r[1]) for r in con.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
        status_expr = "COALESCE(status, '')" if "status" in cols else "''"
        idle_expr = "COALESCE(not_fully_idle, 0)" if "not_fully_idle" in cols else "0"
        rows = con.execute(
            f"SELECT conversation_id, title, step_count, last_modified_time, workspace_uris, {status_expr}, {idle_expr} "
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

    home_real = os.path.realpath(str(Path.home()))
    parsed_rows: list[tuple[str, str, int, str, list[str], bool]] = []
    seen_ws: list[str] = []
    for cid, title, steps, mtime, ws_json, raw_status, not_idle in rows:
        try:
            uris = json.loads(ws_json or "[]")
            if not isinstance(uris, list):
                uris = []
        except ValueError:
            uris = []
        ws_paths = [_decode_ws_uri(str(u)) for u in uris if u]
        for wp in ws_paths:
            if wp and wp != home_real and "/.gemini/config/plugins/" not in wp and os.path.isdir(wp) and wp not in seen_ws:
                seen_ws.append(wp)
        is_running = str(raw_status or "").upper() == "CASCADE_RUN_STATUS_RUNNING"
        parsed_rows.append((str(cid), str(title or ""), int(steps or 0), str(mtime or ""), ws_paths, is_running))
    return parsed_rows, sub_counts, seen_ws


def collect_host_telemetry(workspace: str = "", conversation_id: str = "") -> dict:
    """Return read-only Antigravity host session telemetry, optionally filtered by workspace or conversation_id."""
    db_path = AGY_DATA_DIR / "conversation_summaries.db"
    if not db_path.is_file():
        return {"available": False, "reason": "No local Antigravity session database found.", "workspaces": []}

    norm_ws = os.path.realpath(os.path.expanduser(workspace)) if workspace else ""
    try:
        parsed_rows, sub_counts, seen_ws = _load_top_level_rows(db_path)
    except sqlite3.Error as exc:
        return {"available": False, "reason": f"Antigravity session DB unreadable: {exc}", "workspaces": []}

    home_real = os.path.realpath(str(Path.home()))
    host_workspaces = [{"cwd": w, "label": Path(w).name or w} for w in seen_ws[:10]]
    cli_ids = _cli_conversation_ids()

    if norm_ws:
        exact = [r for r in parsed_rows if norm_ws in r[4]]

        def _valid_enclosing_ws(w: str) -> bool:
            return bool(w) and w != home_real and w != os.path.sep and "/.gemini/config/plugins/" not in w

        enclosing = [
            r for r in parsed_rows
            if r not in exact and any(
                _valid_enclosing_ws(w) and (norm_ws.startswith(w + os.sep) or w.startswith(norm_ws + os.sep))
                for w in r[4]
            )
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
        # Prefer currently RUNNING desktop App sessions over IDLE pinned chats and headless CLI children.
        app_rows = [r for r in scoped_rows if r[0] not in cli_ids] or scoped_rows
        running_rows = [r for r in app_rows if r[5]]
        chosen = running_rows[0] if running_rows else app_rows[0]

    recent_sessions = [
        {
            "id": r_cid,
            "short_id": r_cid[:8],
            "title": r_title or r_cid[:8],
            "workspace": Path(r_ws[0]).name if r_ws else "",
            "workspace_path": r_ws[0] if r_ws else "",
            "steps": r_steps,
            "subagents": int(sub_counts.get(r_cid, 0)),
            "running": bool(r_run),
        }
        for r_cid, r_title, r_steps, _rm, r_ws, r_run in scoped_rows[:12]
    ]

    if chosen is None:
        msg = (
            f"No Antigravity host session matched {Path(norm_ws).name}."
            if norm_ws else "No Antigravity host sessions recorded yet."
        )
        return {"available": False, "reason": msg, "workspaces": host_workspaces, "recent_sessions": recent_sessions}

    cid, title, steps, _mtime, ws_paths, _is_running = chosen
    matched_ws = ws_paths[0] if ws_paths else ""
    transcript = _safe_transcript_path(cid)
    metrics = _parse_transcript(transcript) if transcript else _parse_transcript(AGY_DATA_DIR / "brain" / "__missing__")
    subagent_runs = collect_subagents(cid, workspace=matched_ws)
    sub_working = sum(1 for s in subagent_runs if s["status"] == "running")
    sub_finished = sum(1 for s in subagent_runs if s["status"] in ("done", "idle"))

    return {
        "available": True,
        "conversation_id": cid,
        "selected_conversation_id": req_conv,
        "short_id": cid[:8],
        "title": title or cid[:8],
        "running": bool(_is_running),
        "workspace": matched_ws,
        "workspace_label": Path(matched_ws).name if matched_ws else "",
        "subagents": int(sub_counts.get(cid, len(subagent_runs))),
        "subagents_working": sub_working,
        "subagents_finished": sub_finished,
        "subagent_runs": subagent_runs,
        "steps": steps,
        "workspaces": host_workspaces,
        "recent_sessions": recent_sessions,
        **metrics,
    }


def running_conversation_ids(workspace: str = "") -> set[str]:
    """Return currently RUNNING top-level desktop Antigravity conversation IDs."""
    db_path = AGY_DATA_DIR / "conversation_summaries.db"
    if not db_path.is_file():
        return set()
    norm_ws = os.path.realpath(os.path.expanduser(workspace)) if workspace else ""
    try:
        parsed_rows, _sub_counts, _seen_ws = _load_top_level_rows(db_path)
    except sqlite3.Error:
        return set()
    cli_ids = _cli_conversation_ids()
    home_real = os.path.realpath(str(Path.home()))
    out: set[str] = set()
    for cid, _title, _steps, _mtime, ws_paths, is_running in parsed_rows:
        if not is_running or cid in cli_ids:
            continue
        if norm_ws:
            matched = norm_ws in ws_paths or any(
                w and w != home_real and w != os.path.sep and "/.gemini/config/plugins/" not in w
                and (norm_ws.startswith(w + os.sep) or w.startswith(norm_ws + os.sep))
                for w in ws_paths
            )
            if not matched:
                continue
        out.add(cid)
    return out


def active_conversation_id(workspace: str = "") -> str:
    """Return the latest active Antigravity host conversation_id for workspace, or ''."""
    res = collect_host_telemetry(workspace=workspace, conversation_id="")
    return str(res.get("conversation_id") or "") if res.get("available") else ""
