"""Single unified telemetry layer for ModStage (served by modstage.server).

Owns ALL host telemetry, Antigravity subagent tracking, surface-safe persisted
run-history merging, workspace -> session scoping, and environment inspection
in one place so every surface (Antigravity MCP App, Web UI, TUI, CLI) reads
the exact same source of truth and bridge restarts refresh telemetry cleanly.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

from . import antigravity_telemetry, history

GEMINI_CFG_DEFAULT = Path(os.environ.get("GEMINI_CONFIG_DIR", Path.home() / ".gemini" / "config"))


def norm_cwd(cwd: str | None) -> str:
    raw = cwd or ""
    if not raw:
        return ""
    try:
        return os.path.realpath(os.path.expanduser(raw))
    except OSError:
        return raw


def in_workspace(run_cwd: str | None, norm_ws: str) -> bool:
    """True when run_cwd is norm_ws or a subfolder beneath it."""
    if not norm_ws:
        return True
    rc = norm_cwd(run_cwd)
    return bool(rc) and (rc == norm_ws or rc.startswith(norm_ws + os.sep))


def _strip_sensitive_fields(obj):
    """Defensively strip owner, board_token, and pending approval IDs from telemetry payloads."""
    if isinstance(obj, list):
        return [_strip_sensitive_fields(x) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("owner", "board_token"):
                continue
            if k in ("pending", "inbox", "scoped_inbox") and isinstance(v, list):
                out[k] = [
                    {pk: pv for pk, pv in item.items() if pk != "id"}
                    if isinstance(item, dict)
                    else item
                    for item in v
                ]
            else:
                out[k] = _strip_sensitive_fields(v)
        return out
    return obj


def usage_totals(runs: list[dict]) -> dict:
    """Compute canonical inclusive token, cache-hit %, context, and per-model breakdowns."""
    tot_in = 0
    tot_cached = 0
    tot_out = 0
    tot_reason = 0
    win_ctx_used = 0
    win_ctx_size = 0
    peak_ctx_pct: float | None = None
    known_costs: list[float] = []
    by_model: dict[tuple[str, str], dict] = {}

    for r in runs:
        u = r.get("usage") or {}
        r_cached = max(0, int(u.get("cached") or 0))
        r_input = max(r_cached, int(u.get("input") or 0))
        r_uncached = max(0, r_input - r_cached)
        r_out = max(0, int(u.get("output") or 0))
        r_reason = max(0, int(u.get("reasoning") or 0))
        r_ctx_used = max(0, int(u.get("context_used") or 0))
        r_ctx_win = int(u.get("context_window") or 0) or None
        r_cost = u.get("cost_usd")

        tot_in += r_input
        tot_cached += r_cached
        tot_out += r_out
        tot_reason += r_reason
        if r_ctx_win:
            win_ctx_used += r_ctx_used
            win_ctx_size += r_ctx_win
            pct = round(min(100.0, 100.0 * r_ctx_used / r_ctx_win), 1)
            peak_ctx_pct = pct if peak_ctx_pct is None else max(peak_ctx_pct, pct)
        if r_cost is not None:
            known_costs.append(float(r_cost))

        eng = str(r.get("engine") or "unknown")
        mdl = str(r.get("model") or "default")
        key = (eng, mdl)
        row = by_model.get(key)
        if row is None:
            row = {
                "engine": eng,
                "name": str(r.get("name") or eng),
                "color": r.get("color") or "#8E9AAF",
                "model": mdl,
                "runs": 0,
                "input": 0,
                "cached": 0,
                "uncached": 0,
                "output": 0,
                "reasoning": 0,
                "context_used": 0,
                "context_window": r_ctx_win,
                "cost_usd": 0.0,
                "_has_cost": False,
            }
            by_model[key] = row
        row["runs"] += 1
        row["input"] += r_input
        row["cached"] += r_cached
        row["uncached"] += r_uncached
        row["output"] += r_out
        row["reasoning"] += r_reason
        if r_ctx_win:
            row["context_used"] = max(row["context_used"], r_ctx_used)
            row["context_window"] = max(row["context_window"] or 0, r_ctx_win)
        if r_cost is not None:
            row["cost_usd"] = round(row["cost_usd"] + float(r_cost), 4)
            row["_has_cost"] = True

    per_model = []
    for row in by_model.values():
        has_cost = row.pop("_has_cost")
        if not has_cost:
            row["cost_usd"] = None
        row["cache_hit_pct"] = round(100.0 * row["cached"] / row["input"], 1) if row["input"] > 0 else None
        per_model.append(row)

    cache_hit_pct = round(100.0 * tot_cached / tot_in, 1) if tot_in > 0 else None
    return {
        "input": tot_in,
        "uncached": max(0, tot_in - tot_cached),
        "cached": tot_cached,
        "output": tot_out,
        "reasoning": tot_reason,
        "cache_hit_pct": cache_hit_pct,
        "context_used": win_ctx_used,
        "context_window": win_ctx_size or None,
        "peak_context_pct": peak_ctx_pct,
        "cost_usd": round(sum(known_costs), 4) if known_costs else None,
        "cost_complete": bool(runs) and len(known_costs) == len(runs),
        "per_model": per_model,
    }


def scope_runs(
    all_runs: list[dict],
    norm_ws: str,
    conversation_id: str | None,
    host_session: dict,
) -> tuple[list[dict], list[dict], str, str, str]:
    """Filter runs strictly by Workspace (including subfolders) -> Session hierarchy and annotate child_runs."""
    ws_runs = [r for r in all_runs if in_workspace(r.get("cwd"), norm_ws)] if norm_ws else list(all_runs)
    req_conv = str(conversation_id or "").strip()
    active_host_id = str(host_session.get("conversation_id") or "") if host_session.get("available") else ""

    counts: dict[str, int] = {}
    for r in ws_runs:
        hsid = str(r.get("host_session_id") or "").strip()
        if hsid:
            counts[hsid] = counts.get(hsid, 0) + 1
    for rs in host_session.get("recent_sessions") or []:
        if isinstance(rs, dict) and rs.get("id"):
            rs["child_runs"] = int(counts.get(str(rs["id"]), 0))

    if req_conv == "__all__":
        scoped_runs = ws_runs
        session_mode = "all"
    elif req_conv:
        scoped_runs = [r for r in ws_runs if str(r.get("host_session_id") or "") == req_conv]
        session_mode = "pinned"
    elif active_host_id:
        scoped_runs = [r for r in ws_runs if str(r.get("host_session_id") or "") in (active_host_id, "")]
        session_mode = "auto"
    else:
        scoped_runs = ws_runs
        session_mode = "auto"

    return ws_runs, scoped_runs, active_host_id, session_mode, req_conv


def merge_surface_runs(
    live_runs: list[dict],
    home_dir: Path,
    *,
    owner_surface: str,
    merge_history: bool = True,
) -> list[dict]:
    """Merge persisted Antigravity runs ONLY for authenticated Antigravity surfaces.

    Claude Code sessions strictly see only their own live runs (never archived runs
    from other sessions or from Antigravity).
    """
    clean_live = [_strip_sensitive_fields(r) for r in live_runs if isinstance(r, dict)]
    if not merge_history or owner_surface != "antigravity":
        return clean_live
    archived = history.list_runs(home_dir, antigravity_only=True)
    if not archived:
        return clean_live
    live_ids = {str(r.get("id") or "") for r in clean_live}
    merged = [
        _strip_sensitive_fields(r)
        for r in archived
        if isinstance(r, dict) and str(r.get("id") or "") not in live_ids
    ]
    merged.extend(clean_live)
    return merged


def collect_environment(
    cwd: str,
    gemini_cfg: Path | None = None,
    *,
    slm_state: str = "",
    slm_note: str = "",
) -> dict:
    """Zero-token local environment inspection (instruction files, MCP servers, plugins, skills, SLM)."""
    cfg = gemini_cfg or Path(os.environ.get("GEMINI_CONFIG_DIR", str(GEMINI_CFG_DEFAULT)))
    rule_files: list[Path] = []
    if cwd:
        root = Path(cwd)
        for name in ("GEMINI.md", "CLAUDE.md", "AGENTS.md"):
            p = root / name
            if p.is_file():
                rule_files.append(p)
        for sub in (root / ".agents" / "rules", root / ".claude" / "rules"):
            if sub.is_dir():
                rule_files.extend(sorted(x for x in sub.glob("*.md") if x.is_file()))
    rule_bytes = 0
    for rf in rule_files:
        try:
            rule_bytes += rf.stat().st_size
        except OSError:
            pass

    mcp_names: list[str] = []
    mcp_cfg = cfg / "mcp_config.json"
    if mcp_cfg.is_file():
        try:
            data = json.loads(mcp_cfg.read_text(encoding="utf-8"))
            mcp_names = sorted((data.get("mcpServers") or {}).keys())
        except (OSError, ValueError):
            pass

    plugins_dir = cfg / "plugins"
    plugin_names = sorted(p.name for p in plugins_dir.iterdir() if p.is_dir()) if plugins_dir.is_dir() else []

    skills_dir = cfg / "skills"
    skill_count = sum(1 for p in skills_dir.iterdir() if p.is_dir()) if skills_dir.is_dir() else 0

    slm = {"state": slm_state, "note": slm_note or ""} if slm_state else {}
    return {
        "instructions": {
            "count": len(rule_files),
            "files": [p.name for p in rule_files[:12]],
            "bytes": rule_bytes,
            "est_tokens": rule_bytes // 4,
        },
        "mcp_servers": {"count": len(mcp_names), "names": mcp_names[:20]},
        "plugins": {"count": len(plugin_names), "names": plugin_names[:20]},
        "skills": {"count": skill_count},
        "slm": slm,
    }


def build_snapshot(
    live_runs: list[dict],
    home_dir: Path,
    *,
    owner_surface: str,
    workspace: str = "",
    conversation_id: str = "",
    cwd: str = "",
    default_cwd: str = "",
    gemini_cfg: Path | None = None,
    slm_state: str = "",
    slm_note: str = "",
    merge_history: bool = True,
    host_telemetry_fn: Callable[..., dict] | None = None,
    subagents_for_sessions_fn: Callable[..., list[dict]] | None = None,
) -> dict:
    """Build the canonical single-layer telemetry + scoped runs + host subagents snapshot."""
    norm_ws = norm_cwd(workspace) if workspace else ""
    scope_label = (Path(norm_ws).name or norm_ws) if norm_ws else "All workspaces"
    req_conv_raw = str(conversation_id or "").strip()

    all_runs = merge_surface_runs(
        live_runs,
        home_dir,
        owner_surface=owner_surface,
        merge_history=merge_history,
    )

    if owner_surface == "antigravity":
        collect_host = host_telemetry_fn or antigravity_telemetry.collect_host_telemetry
        host_session = collect_host(norm_ws, conversation_id=req_conv_raw)
    else:
        host_session = {"available": False, "reason": "not an Antigravity session"}

    ws_runs, scoped_runs, active_host_id, session_mode, req_conv = scope_runs(
        all_runs, norm_ws, req_conv_raw, host_session,
    )

    if owner_surface == "antigravity" and host_session.get("available"):
        if session_mode == "all":
            recent_ids = [
                str(rs.get("id") or "")
                for rs in (host_session.get("recent_sessions") or [])
                if isinstance(rs, dict) and rs.get("id")
            ]
            collect_many = subagents_for_sessions_fn or antigravity_telemetry.collect_subagents_for_sessions
            host_subagents = collect_many(recent_ids, workspace=norm_ws, limit=60)
        else:
            host_subagents = list(host_session.get("subagent_runs") or [])
    else:
        host_subagents = []

    host_ws = str(host_session.get("workspace") or "") if host_session.get("available") else ""
    work_cwd = norm_ws or host_ws or (norm_cwd(cwd) if cwd else "") or default_cwd

    env = collect_environment(
        work_cwd,
        gemini_cfg=gemini_cfg,
        slm_state=slm_state,
        slm_note=slm_note,
    )
    agg = usage_totals(scoped_runs)
    per_model = agg.pop("per_model")
    target_conv = req_conv if (req_conv and req_conv != "__all__") else active_host_id
    session_other_ws_count = 0
    if norm_ws and target_conv:
        session_other_ws_count = sum(
            1
            for r in all_runs
            if not r.get("archived")
            and str(r.get("host_session_id") or "") == target_conv
            and not in_workspace(r.get("cwd"), norm_ws)
        )
    scope_meta = {
        "workspace": norm_ws,
        "label": scope_label,
        "session_id": active_host_id if session_mode != "all" else "",
        "selected_session_id": req_conv,
        "session_title": str(host_session.get("title") or "") if host_session.get("available") else "",
        "session_mode": session_mode,
        "run_count": len(scoped_runs),
        "workspace_run_count": len(ws_runs),
        "session_other_workspace_count": session_other_ws_count,
        "subagent_count": len(host_subagents),
    }

    telemetry = {
        "scope": scope_meta,
        "host_session": host_session,
        **env,
        "aggregate": agg,
        "per_model": per_model,
    }
    return {
        "cwd": work_cwd,
        "workspace": norm_ws,
        "active_session_id": active_host_id,
        "selected_session_id": req_conv,
        "runs": all_runs,
        "scoped_runs": scoped_runs,
        "host_subagents": host_subagents,
        "telemetry": telemetry,
    }


def read_detail(
    target_id: str,
    home_dir: Path,
    *,
    owner_surface: str,
    after: int = 0,
    workspace: str = "",
    conversation_id: str = "",
    host_telemetry_fn: Callable[..., dict] | None = None,
    subagents_for_sessions_fn: Callable[..., list[dict]] | None = None,
    subagent_detail_fn: Callable[..., dict] | None = None,
) -> dict | None:
    """Read read-only detail for an Antigravity host subagent or archived Antigravity run.

    Live runs owned by the caller are handled directly by server.py before falling back here.
    Claude Code sessions cannot read Antigravity subagents or archived runs.
    """
    rid = str(target_id or "").strip()
    if not rid or owner_surface != "antigravity":
        return None
    after_i = max(0, int(after or 0))

    if rid.startswith("sub-"):
        norm_ws = norm_cwd(workspace) if workspace else ""
        req_conv = str(conversation_id or "").strip()
        collect_host = host_telemetry_fn or antigravity_telemetry.collect_host_telemetry
        hs = collect_host(norm_ws, conversation_id=req_conv)
        if not hs.get("available"):
            return None
        if req_conv == "__all__":
            recent_ids = [
                str(rs.get("id") or "")
                for rs in (hs.get("recent_sessions") or [])
                if isinstance(rs, dict) and rs.get("id")
            ]
            collect_many = subagents_for_sessions_fn or antigravity_telemetry.collect_subagents_for_sessions
            subs = collect_many(recent_ids, workspace=norm_ws, limit=60)
        else:
            subs = list(hs.get("subagent_runs") or [])
        match = next((s for s in subs if str(s.get("id") or "") == rid), None)
        if match is None:
            return None
        detail_fn = subagent_detail_fn or antigravity_telemetry.collect_subagent_detail
        return detail_fn(match, after=after_i)

    # Archived Antigravity-only run check (never allows reading Claude-surface runs)
    archived = history.list_runs(home_dir, antigravity_only=True)
    if not any(str(r.get("id") or "") == rid for r in archived):
        return None
    detail = history.read_run_detail(home_dir, rid, after=after_i)
    if isinstance(detail, dict) and isinstance(detail.get("run"), dict):
        detail["run"] = _strip_sensitive_fields(detail["run"])
    return detail
