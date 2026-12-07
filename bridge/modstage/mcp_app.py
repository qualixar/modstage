"""ModStage MCP App server for Google Antigravity (SEP-1865 + com.google.antigravity/ui).

Exposes:
  - ui://modstage/panel.html (text/html;profile=mcp-app)
  - open_modstage (entrypoints: aux_pane + global)
  - Model-callable stage_* tools (agents, start, status, wait, send, interrupt, close, board, post, claim, release)
  - App-only app_* tools (visibility: ["app"]) so live UI polling and approvals burn zero LLM tokens.

Maintains an in-memory parent-child SessionPool keyed by normalized workspace folder so
each workspace/session owns its own child runs while preserving 37/37 isolation guarantees.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__, antigravity_telemetry, history

URL = os.environ.get("MODSTAGE_URL", "http://127.0.0.1:47321")
HOME = Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage"))
GEMINI_CFG = Path(os.environ.get("GEMINI_CONFIG_DIR", Path.home() / ".gemini" / "config"))
APP_URI = "ui://modstage/panel.html"
PROTOCOL = "2025-06-18"
REPO_ROOT = Path(__file__).resolve().parents[2]
_HERE_ROOT = Path(__file__).resolve().parents[1]


def _default_html_path() -> Path:
    for candidate in (
        REPO_ROOT / "antigravity" / "panel.html",
        REPO_ROOT / "panel.html",
        _HERE_ROOT / "panel.html",
    ):
        if candidate.is_file():
            return candidate
    return REPO_ROOT / "antigravity" / "panel.html"


DEFAULT_HTML = _default_html_path()
_SEND_LOCK = threading.Lock()
_NONCE_LOCK = threading.Lock()
_UI_NONCES: deque[str] = deque(maxlen=8)
_APP_MUTATIONS = frozenset({"app_decide", "app_start", "app_send", "app_interrupt", "app_close", "app_board_post", "app_restart_bridge"})
_RELOAD_LOCK = threading.Lock()
_MODULE_MTIMES: dict[str, int] = {}


def _maybe_reload_live_modules() -> None:
    """Hot-reload antigravity_telemetry and history when updated on disk so long-lived MCP processes never go stale."""
    global antigravity_telemetry, history
    with _RELOAD_LOCK:
        for mod_name, mod_obj in (("antigravity_telemetry", antigravity_telemetry), ("history", history)):
            src = getattr(mod_obj, "__file__", None)
            if not src:
                continue
            try:
                mt = os.stat(src).st_mtime_ns
            except OSError:
                continue
            prev = _MODULE_MTIMES.get(mod_name)
            if prev is None:
                _MODULE_MTIMES[mod_name] = mt
            elif mt != prev:
                try:
                    reloaded = importlib.reload(mod_obj)
                    if mod_name == "antigravity_telemetry":
                        antigravity_telemetry = reloaded
                    else:
                        history = reloaded
                    _MODULE_MTIMES[mod_name] = mt
                except Exception:
                    pass


def _stop_pidfile_bridge(home_dir: Path | None = None) -> bool:
    """Stop a stale modstage.server recorded in bridge.pid after verifying its command line."""
    pid_path = (home_dir or HOME) / "bridge.pid"
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        ps = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if "modstage.server" not in (ps.stdout or ""):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + 2.0
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.1)
    return True


def mint_ui_nonce() -> str:
    """Mint a fresh per-render UI nonce for app_* mutation calls (kept in memory, last 8)."""
    nonce = secrets.token_urlsafe(24)
    with _NONCE_LOCK:
        _UI_NONCES.append(nonce)
    return nonce


def valid_ui_nonce(nonce: str) -> bool:
    if not nonce:
        return False
    with _NONCE_LOCK:
        active = list(_UI_NONCES)
    return any(secrets.compare_digest(nonce.encode("utf-8", "replace"), n.encode("utf-8", "replace")) for n in active)


def render_panel_html() -> str:
    """Read panel.html and inject a fresh <meta name='ms-nonce'> into <head>."""
    html = panel_html()
    nonce = mint_ui_nonce()
    tag = f'<meta name="ms-nonce" content="{nonce}">'
    if "<head>" in html:
        return html.replace("<head>", f"<head>\n{tag}", 1)
    return tag + html


def _strip_approval_ids(obj):
    """Strip pending[*].id from model-visible payloads so the model cannot forge approval_id."""
    if isinstance(obj, list):
        return [_strip_approval_ids(x) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("pending", "inbox", "scoped_inbox") and isinstance(v, list):
                out[k] = [{pk: pv for pk, pv in item.items() if pk != "id"} if isinstance(item, dict) else item for item in v]
            else:
                out[k] = _strip_approval_ids(v)
        return out
    return obj


def _is_plugin_dir(path: str) -> bool:
    try:
        p = os.path.realpath(path)
        return p == os.path.realpath(str(GEMINI_CFG / "plugins" / "modstage")) or p.endswith("/.gemini/config/plugins/modstage")
    except OSError:
        return False


def _is_home_dir(path: str) -> bool:
    try:
        return os.path.realpath(path) == os.path.realpath(str(Path.home()))
    except OSError:
        return False


def _norm_cwd(cwd: str | None) -> str:
    raw = cwd or os.environ.get("ANTIGRAVITY_WORKSPACE") or os.getcwd()
    try:
        resolved = os.path.realpath(os.path.expanduser(raw))
    except OSError:
        resolved = raw
    if not cwd and _is_plugin_dir(resolved):
        return ""
    return resolved


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _fence_text(text: str, limit: int = 1200) -> str:
    """Flatten and gutter-fence untrusted agent output before returning to a model."""
    s = str(text or "")
    if len(s) > limit:
        s = s[:limit] + "…"
    return "\n".join(f"  | {ln}" for ln in s.splitlines())


def _validate_loopback_url(url: str) -> str:
    """Reject non-loopback MODSTAGE_URL targets so ~/.modstage/token is never sent off-host."""
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("MODSTAGE_URL must target loopback (127.0.0.1, localhost, or ::1)")
    return str(url).strip().rstrip("/")


class BridgeClient:
    """In-memory session client for one parent workspace on the local ModStage HTTP bridge."""

    def __init__(self, base_url: str = URL, label: str = ""):
        self.base_url = _validate_loopback_url(base_url)
        self.session_id = f"agy-{uuid.uuid4().hex[:12]}"
        self.label = label
        self.secret = ""
        self.peer = ""
        self.token = ""
        self._down_until = 0.0
        self._lock = threading.Lock()

    def ensure_bridge(self) -> None:
        status = self._probe_health()
        if status == "ok":
            return
        if status == "legacy":
            _stop_pidfile_bridge(HOME)
        bridge_dir = REPO_ROOT / "bridge"
        if not (bridge_dir / "modstage").is_dir():
            bridge_dir = REPO_ROOT
        env = {**os.environ, "PYTHONPATH": str(bridge_dir)}
        subprocess.Popen(
            [sys.executable, "-m", "modstage.server"],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
        deadline = time.time() + 6.0
        while time.time() < deadline:
            if self._health():
                return
            time.sleep(0.15)
        raise RuntimeError("ModStage bridge did not start on 127.0.0.1:47321")

    def _probe_health(self) -> str:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=1.5) as resp:
                if resp.status != 200:
                    return "down"
                data = json.loads(resp.read() or b"{}")
                if isinstance(data, dict) and data.get("ok") is True and data.get("service") == "modstage":
                    return "ok"
                if data == {"ok": True}:
                    return "legacy"
                return "down"
        except (OSError, ValueError):
            return "down"

    def _health(self) -> bool:
        return self._probe_health() == "ok"

    def restart_bridge(self) -> dict:
        with self._lock:
            self._down_until = 0.0
            self.secret = ""
        _stop_pidfile_bridge(HOME)
        self.ensure_session()
        return {"ok": True, "restarted": True, "peer": self.peer}

    def _load_token(self) -> str:
        tok_path = HOME / "token"
        if not tok_path.is_file():
            raise RuntimeError(f"ModStage token missing at {tok_path}")
        self.token = tok_path.read_text(encoding="utf-8").strip()
        return self.token

    def ensure_session(self) -> None:
        with self._lock:
            if self.secret and self.token:
                return
            now = time.time()
            if now < self._down_until:
                raise RuntimeError("ModStage bridge unavailable (cooldown)")
            try:
                self.ensure_bridge()
                self._load_token()
                req = urllib.request.Request(
                    f"{self.base_url}/sessions",
                    data=json.dumps({"session": self.session_id}).encode(),
                    method="POST",
                    headers={"X-ModStage-Token": self.token, "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read() or b"{}")
                self.secret = str(data.get("key") or "")
                self.peer = str(data.get("peer") or "")
                if not self.secret:
                    raise RuntimeError("bridge did not return a session key")
                self._down_until = 0.0
            except Exception:
                self._down_until = time.time() + 10.0
                raise

    def call(self, method: str, path: str, body: dict | None = None, retry: bool = True, timeout: float = 30.0) -> dict:
        try:
            self.ensure_session()
        except Exception as exc:
            return {"error": f"ModStage bridge unavailable: {exc}"}
        with self._lock:
            used_secret = self.secret
        headers = {"X-ModStage-Token": self.token, "X-ModStage-Session": used_secret}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            msg = exc.read().decode("utf-8", errors="replace")
            if exc.code == 401 and retry:
                with self._lock:
                    if self.secret == used_secret:
                        self.secret = ""
                return self.call(method, path, body, retry=False, timeout=timeout)
            try:
                err = json.loads(msg).get("error", msg)
            except ValueError:
                err = msg or str(exc)
            return {"error": err}
        except TimeoutError as exc:
            return {"error": f"request timed out: {exc}"}
        except OSError as exc:
            if retry and method.upper() == "GET":
                with self._lock:
                    if self.secret == used_secret:
                        self.secret = ""
                return self.call(method, path, body, retry=False, timeout=timeout)
            return {"error": f"ModStage bridge unreachable: {exc}"}


_MAX_WORKSPACES = 64
_MAX_RUN_ENTRIES = 512


class SessionPool:
    """Unified parent session per Antigravity window, tracking child workspaces."""

    def __init__(self, base_url: str = URL):
        self.base_url = base_url
        self.client = BridgeClient(base_url, label="Antigravity")
        self._workspaces: list[str] = []
        self._last_cwd: str = ""
        self._run_owners: dict[str, str] = {}
        self._run_convs: dict[str, str] = {}
        self._lock = threading.Lock()

    def track_cwd(self, cwd: str | None, allow_home: bool = False) -> str:
        norm = _norm_cwd(cwd)
        if not norm or _is_plugin_dir(norm):
            with self._lock:
                return self._last_cwd
        if _is_home_dir(norm) and not allow_home:
            with self._lock:
                return self._last_cwd
        with self._lock:
            self._last_cwd = norm
            if norm in self._workspaces:
                self._workspaces.remove(norm)
            self._workspaces.append(norm)
            if len(self._workspaces) > _MAX_WORKSPACES:
                del self._workspaces[:-_MAX_WORKSPACES]
        return norm

    def default_cwd(self, cwd: str | None = None) -> str:
        if cwd and not _is_plugin_dir(cwd):
            return self.track_cwd(cwd, allow_home=_is_home_dir(cwd))
        with self._lock:
            if self._last_cwd:
                return self._last_cwd
        return self.track_cwd(None, allow_home=False)

    def for_cwd(self, cwd: str | None = None) -> BridgeClient:
        if cwd and not _is_plugin_dir(cwd):
            self.track_cwd(cwd, allow_home=_is_home_dir(cwd))
        return self.client

    def remember_run(self, run_id: str, cwd: str | None, host_session_id: str = "") -> None:
        if not run_id:
            return
        norm = self.track_cwd(cwd, allow_home=True)
        hsid = str(host_session_id or "").strip()
        with self._lock:
            if norm:
                self._run_owners.pop(run_id, None)
                self._run_owners[run_id] = norm
                while len(self._run_owners) > _MAX_RUN_ENTRIES:
                    self._run_owners.pop(next(iter(self._run_owners)), None)
            if hsid:
                self._run_convs.pop(run_id, None)
                self._run_convs[run_id] = hsid
                while len(self._run_convs) > _MAX_RUN_ENTRIES:
                    self._run_convs.pop(next(iter(self._run_convs)), None)

    def allow_run(self, run_id: str, conv_id: str = "") -> bool:
        rid = str(run_id or "").strip()
        if not rid:
            return False
        with self._lock:
            owner_conv = self._run_convs.get(rid, "")
        if not owner_conv or not conv_id or conv_id == "__all__":
            return True
        return owner_conv == conv_id

    def for_run(self, run_id: str, cwd: str | None = None) -> BridgeClient:
        return self.client

    def run_cwd(self, run_id: str) -> str:
        with self._lock:
            return self._run_owners.get(run_id) or self._last_cwd

    def sessions_summary(self) -> list[dict]:
        with self._lock:
            ws = list(self._workspaces)
            peer = self.client.peer
        return [{"cwd": w, "label": Path(w).name or w, "peer": peer} for w in ws]


POOL = SessionPool()


def panel_html() -> str:
    override = os.environ.get("MODSTAGE_APP_HTML")
    path = Path(override) if override else _default_html_path()
    return path.read_text(encoding="utf-8")


def _usage_totals(runs: list[dict]) -> dict:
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


def _is_forbidden_cwd(path: str) -> bool:
    """True for /, $HOME, or the ModStage plugin directory itself."""
    if not path:
        return True
    try:
        real = os.path.realpath(os.path.expanduser(path))
    except OSError:
        return True
    return real == os.path.sep or _is_home_dir(real) or _is_plugin_dir(real)


def _in_workspace(run_cwd: str | None, norm_ws: str) -> bool:
    """True when run_cwd is norm_ws or a subfolder beneath it."""
    if not norm_ws:
        return True
    rc = _norm_cwd(run_cwd)
    return bool(rc) and (rc == norm_ws or rc.startswith(norm_ws + os.sep))


def _scope_runs(
    all_runs: list[dict],
    norm_ws: str,
    conversation_id: str | None,
    host_session: dict,
) -> tuple[list[dict], list[dict], str, str, str]:
    """Filter runs strictly by Workspace (including subfolders) -> Session hierarchy and annotate child_runs."""
    ws_runs = [r for r in all_runs if _in_workspace(r.get("cwd"), norm_ws)] if norm_ws else list(all_runs)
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


def collect_telemetry(
    cwd: str,
    runs: list[dict],
    client: BridgeClient,
    scope_workspace: str = "",
    scope_label: str = "All workspaces",
    conversation_id: str = "",
    host_session: dict | None = None,
    scope_meta: dict | None = None,
) -> dict:
    """Zero-token local environment & aggregate child-CLI run telemetry."""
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
    mcp_cfg = GEMINI_CFG / "mcp_config.json"
    if mcp_cfg.is_file():
        try:
            data = json.loads(mcp_cfg.read_text(encoding="utf-8"))
            mcp_names = sorted((data.get("mcpServers") or {}).keys())
        except (OSError, ValueError):
            pass

    plugins_dir = GEMINI_CFG / "plugins"
    plugin_names = sorted(p.name for p in plugins_dir.iterdir() if p.is_dir()) if plugins_dir.is_dir() else []

    skills_dir = GEMINI_CFG / "skills"
    skill_count = sum(1 for p in skills_dir.iterdir() if p.is_dir()) if skills_dir.is_dir() else 0

    coord = client.call("GET", "/coordination")
    slm = {}
    if isinstance(coord, dict) and not coord.get("error"):
        state = coord.get("slm_mesh") or (coord.get("slm") or {}).get("state")
        note = coord.get("slm_mesh_note") or (coord.get("slm") or {}).get("note")
        if state:
            slm = {"state": state, "note": note or ""}

    agg = _usage_totals(runs)
    per_model = agg.pop("per_model")
    if host_session is None:
        host_session = antigravity_telemetry.collect_host_telemetry(scope_workspace, conversation_id=conversation_id)
    scope = scope_meta or {"workspace": scope_workspace, "label": scope_label, "run_count": len(runs)}
    return {
        "scope": scope,
        "host_session": host_session,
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
        "aggregate": agg,
        "per_model": per_model,
    }


def _merge_archived_runs(live_runs: list[dict], client) -> list[dict]:
    """Merge persisted Antigravity-scoped runs from runs_history.db (never exposing Claude-only runs)."""
    if not isinstance(client, BridgeClient):
        return list(live_runs)
    archived = history.list_runs(HOME, antigravity_only=True)
    if not archived:
        return list(live_runs)
    live_ids = {str(r.get("id") or "") for r in live_runs}
    merged = [r for r in archived if str(r.get("id") or "") not in live_ids]
    merged.extend(live_runs)
    return merged


def build_state(
    cwd: str | None = None,
    run_id: str | None = None,
    after_seq: int = 0,
    workspace: str | None = None,
    conversation_id: str | None = None,
) -> dict:
    _maybe_reload_live_modules()
    client = POOL.for_cwd(None)
    agents_res = client.call("GET", "/agents")
    if agents_res.get("error"):
        bridge_error = str(agents_res.get("error"))
        agents = []
        live_runs = []
        runs_res = {}
    else:
        runs_res = client.call("GET", "/runs")
        bridge_error = str(runs_res.get("error") or "")
        agents = agents_res.get("agents") or []
        live_runs = runs_res.get("runs") or []

    all_runs = _merge_archived_runs(live_runs, client)

    norm_ws = _norm_cwd(workspace) if workspace else ""
    scope_label = (Path(norm_ws).name or norm_ws) if norm_ws else "All workspaces"
    req_conv_raw = str(conversation_id or "").strip()
    host_session = antigravity_telemetry.collect_host_telemetry(norm_ws, conversation_id=req_conv_raw)
    ws_runs, scoped_runs, active_host_id, session_mode, req_conv = _scope_runs(
        all_runs, norm_ws, req_conv_raw, host_session,
    )

    if host_session.get("available"):
        if session_mode == "all":
            recent_ids = [
                str(rs.get("id") or "")
                for rs in (host_session.get("recent_sessions") or [])
                if isinstance(rs, dict) and rs.get("id")
            ]
            host_subagents = antigravity_telemetry.collect_subagents_for_sessions(
                recent_ids, workspace=norm_ws, limit=60
            )
        else:
            host_subagents = list(host_session.get("subagent_runs") or [])
    else:
        host_subagents = []
    sub_by_id = {str(s.get("id") or ""): s for s in host_subagents if s.get("id")}

    scoped_ids = {str(r.get("id") or "") for r in scoped_runs}
    archived_ids = {str(r.get("id") or "") for r in scoped_runs if r.get("archived")}
    if run_id and run_id in sub_by_id:
        target_id = run_id
    elif run_id and run_id in scoped_ids:
        target_id = run_id
    elif scoped_runs:
        target_id = scoped_runs[-1]["id"]
    else:
        target_id = ""
    host_ws = str(host_session.get("workspace") or "") if host_session.get("available") else ""
    work_cwd = norm_ws or host_ws or POOL.default_cwd(cwd) or (POOL.run_cwd(target_id) if target_id else "")

    all_inbox = [] if bridge_error else ((client.call("GET", "/inbox")).get("pending") or [])
    scoped_inbox = [p for p in all_inbox if str(p.get("run_id") or "") in scoped_ids]
    has_board_db = bool(work_cwd and (Path(work_cwd) / ".modstage" / "board.db").is_file())
    board = client.call("POST", "/claude/board_read", {"cwd": work_cwd}) if (not bridge_error and has_board_db) else {}

    detail = None
    if target_id:
        after = max(0, _safe_int(after_seq, 0))
        if target_id in sub_by_id:
            detail = antigravity_telemetry.collect_subagent_detail(sub_by_id[target_id], after=after)
        elif target_id in archived_ids:
            detail = history.read_run_detail(HOME, target_id, after=after)
        else:
            got = client.call("GET", f"/runs/{urllib.parse.quote(target_id)}?after={after}")
            if not got.get("error"):
                if isinstance(got.get("run"), dict):
                    run_obj = got["run"]
                    events = got.get("events") if isinstance(got.get("events"), list) else []
                else:
                    run_obj = {k: v for k, v in got.items() if k != "new_events"}
                    events = got.get("new_events") if isinstance(got.get("new_events"), list) else []
                detail = {
                    "run": run_obj,
                    "events": events,
                    "partial": got.get("partial") or "",
                    "after": after,
                }

    scope_meta = {
        "workspace": norm_ws,
        "label": scope_label,
        "session_id": active_host_id if session_mode != "all" else "",
        "selected_session_id": req_conv,
        "session_title": str(host_session.get("title") or "") if host_session.get("available") else "",
        "session_mode": session_mode,
        "run_count": len(scoped_runs),
        "workspace_run_count": len(ws_runs),
        "subagent_count": len(host_subagents),
    }

    return {
        "cwd": work_cwd,
        "workspace": norm_ws,
        "bridge_error": bridge_error,
        "active_session_id": active_host_id,
        "selected_session_id": req_conv,
        "session_peer": client.peer,
        "sessions": POOL.sessions_summary(),
        "fetched_at": time.time(),
        "agents": agents,
        "runs": all_runs,
        "scoped_runs": scoped_runs,
        "host_subagents": host_subagents,
        "inbox": all_inbox,
        "scoped_inbox": scoped_inbox,
        "board": board if isinstance(board, dict) and not board.get("error") else {},
        "detail": detail,
        "telemetry": collect_telemetry(
            work_cwd,
            scoped_runs,
            client,
            scope_workspace=norm_ws,
            scope_label=scope_label,
            conversation_id=req_conv,
            host_session=host_session,
            scope_meta=scope_meta,
        ),
    }


PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "ModStage"},
            {"type": "global", "title": "ModStage"},
        ]
    },
}
APP_ONLY = {"ui": {"visibility": ["app"]}}


def _tools() -> list[dict]:
    return [
        {
            "name": "open_modstage",
            "title": "ModStage",
            "description": "Open the live ModStage multi-agent panel in Antigravity's side pane or sidebar.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cwd": {"type": "string", "description": "Workspace folder path (optional)."},
                    "run_id": {"type": "string", "description": "Run ID to focus (optional)."},
                },
            },
            "_meta": PANE_META,
        },
        {
            "name": "stage_agents",
            "description": "List all agents plugged into ModStage (Claude, Codex, Grok, Muse, Qoder, Hermes, OpenCode, Antigravity, Kimi, Qwen Code) with install status, models, and efforts.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "stage_start",
            "description": "Start an agent CLI on ModStage in the given folder. Returns the run id and initial summary.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "engine": {"type": "string", "description": "Agent id: claude, codex, grok, muse, qoder, hermes, opencode, antigravity, kimi, qwen."},
                    "prompt": {"type": "string", "description": "Task for the agent."},
                    "cwd": {"type": "string", "description": "Working directory."},
                    "model": {"type": "string", "description": "Optional model id."},
                    "effort": {"type": "string", "description": "Optional reasoning effort level."},
                    "label": {"type": "string", "description": "Optional short display label."},
                    "autonomy": {"type": "string", "enum": ["ask", "auto"], "description": "ask (default) or auto."},
                    "owns": {"type": "array", "items": {"type": "string"}, "description": "Files or globs this run owns on the board."},
                    "images": {"type": "array", "items": {"type": "string"}, "description": "Optional absolute image file paths."},
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
                },
                "required": ["engine", "prompt"],
            },
        },
        {
            "name": "stage_status",
            "description": "Check all ModStage runs or one run's detailed recent events and usage.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "Optional run id."},
                    "cwd": {"type": "string", "description": "Optional workspace folder."},
                },
            },
        },
        {
            "name": "stage_wait",
            "description": "Wait for a run to finish its turn or ask for approval.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "timeout_s": {"type": "number", "description": "Max seconds to wait (default 60, max 3600)."},
                    "until": {"type": "string", "enum": ["needs_you", "turn_end"], "description": "Stop on needs_you (default) or turn_end."},
                    "detail": {"type": "boolean", "description": "Include fenced recent events in summary."},
                },
                "required": ["run_id"],
            },
        },
        {
            "name": "stage_send",
            "description": "Send a message to a running or idle agent (steers live or queues/resumes).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "text": {"type": "string"},
                    "now": {"type": "boolean", "description": "Interrupt current turn and send immediately."},
                    "images": {"type": "array", "items": {"type": "string"}, "description": "Optional absolute image file paths."},
                },
                "required": ["run_id", "text"],
            },
        },
        {
            "name": "stage_interrupt",
            "description": "Interrupt a running agent turn.",
            "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
        },
        {
            "name": "stage_close",
            "description": "Close a run and release its board leases.",
            "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
        },
        {
            "name": "stage_board",
            "description": "Read the workspace ModStage board (active file leases, peers, and messages).",
            "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}}},
        },
        {
            "name": "stage_post",
            "description": "Post a message on the workspace ModStage board (to 'all' or a specific run_id, optionally waking idle agents).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cwd": {"type": "string"},
                    "to": {"type": "string"},
                    "kind": {"type": "string", "enum": ["info", "request", "question", "handoff"]},
                    "wake": {"type": "boolean"},
                    "body": {"type": "string"},
                },
                "required": ["body"],
            },
        },
        {
            "name": "stage_claim",
            "description": "Claim file paths on the workspace ModStage board before editing.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cwd": {"type": "string"},
                    "paths": {"type": "array", "items": {"type": "string"}},
                    "mode": {"type": "string", "enum": ["exclusive", "shared", "advisory"]},
                    "ttl_s": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["paths"],
            },
        },
        {
            "name": "stage_release",
            "description": "Release file claims on the workspace ModStage board.",
            "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "claim_id": {"type": "string"}}},
        },
        # App-only tools (hidden from the model so live polling and approvals burn zero tokens & require UI interaction)
        {"name": "app_state", "description": "App UI state snapshot", "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "workspace": {"type": "string"}, "run_id": {"type": "string"}, "after_seq": {"type": "integer"}, "conversation_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_start", "description": "App UI start run", "inputSchema": {"type": "object", "properties": {"engine": {"type": "string"}, "prompt": {"type": "string"}, "cwd": {"type": "string"}, "model": {"type": "string"}, "effort": {"type": "string"}, "autonomy": {"type": "string"}, "host_session_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_send", "description": "App UI send message", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "text": {"type": "string"}, "now": {"type": "boolean"}}}, "_meta": APP_ONLY},
        {"name": "app_interrupt", "description": "App UI interrupt run", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_decide", "description": "App UI decide approval", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "approval_id": {"type": "string"}, "choice": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_close", "description": "App UI close run", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_board_post", "description": "App UI post to board", "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "to": {"type": "string"}, "kind": {"type": "string"}, "wake": {"type": "boolean"}, "body": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_telemetry", "description": "App UI telemetry", "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "workspace": {"type": "string"}, "conversation_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_refresh_agents", "description": "App UI refresh agent model catalogs", "inputSchema": {"type": "object", "properties": {}}, "_meta": APP_ONLY},
        {"name": "app_restart_bridge", "description": "Restart the local ModStage bridge and reconnect immediately.", "inputSchema": {"type": "object", "properties": {}}, "_meta": APP_ONLY},
    ]


def _caller_conv(cwd: str | None, run_id: str = "") -> str:
    work = _norm_cwd(cwd) if cwd else (POOL.run_cwd(run_id) if run_id else "")
    return antigravity_telemetry.active_conversation_id(work) if work else antigravity_telemetry.active_conversation_id("")


def handle_tool(name: str, args: dict, _trusted_surface: str = "") -> dict:
    if name in _APP_MUTATIONS and _trusted_surface not in ("web", "tui"):
        if not valid_ui_nonce(str(args.get("_nonce") or "")):
            return {"content": [{"type": "text", "text": f"Refused: {name} requires a valid UI nonce"}], "isError": True}

    if name in ("open_modstage", "app_state"):
        state = build_state(
            args.get("cwd"),
            args.get("run_id"),
            _safe_int(args.get("after_seq"), 0),
            workspace=args.get("workspace"),
            conversation_id=args.get("conversation_id"),
        )
        if name == "open_modstage":
            clean = _strip_approval_ids(state)
            summary = f"ModStage live ({clean['cwd'] or 'no workspace yet'}): {len(clean['runs'])} runs, {len(clean['inbox'])} pending approvals."
            return {"content": [{"type": "text", "text": summary}], "structuredContent": clean, "isError": False}
        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": state, "isError": False}
    if name == "app_telemetry":
        ws = _norm_cwd(args.get("workspace")) if args.get("workspace") else ""
        work_cwd = ws or _norm_cwd(args.get("cwd")) or POOL.default_cwd(None)
        client = POOL.for_cwd(work_cwd or None)
        live_runs = (client.call("GET", "/runs")).get("runs") or []
        runs = _merge_archived_runs(live_runs, client)
        req_conv = str(args.get("conversation_id") or "").strip()
        hs = antigravity_telemetry.collect_host_telemetry(ws, conversation_id=req_conv)
        ws_runs, scoped, active_host_id, session_mode, req_conv = _scope_runs(runs, ws, req_conv, hs)
        label = Path(ws).name if ws else "All workspaces"
        scope_meta = {
            "workspace": ws,
            "label": label,
            "session_id": active_host_id if session_mode != "all" else "",
            "selected_session_id": req_conv,
            "session_title": str(hs.get("title") or "") if hs.get("available") else "",
            "session_mode": session_mode,
            "run_count": len(scoped),
            "workspace_run_count": len(ws_runs),
        }
        tel = collect_telemetry(work_cwd, scoped, client, scope_workspace=ws, scope_label=label, conversation_id=req_conv, host_session=hs, scope_meta=scope_meta)
        return {"content": [{"type": "text", "text": json.dumps(tel)}], "structuredContent": tel, "isError": False}
    if name == "app_refresh_agents":
        out = POOL.for_cwd(args.get("cwd")).call("POST", "/agents/refresh", {})
        return {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out, "isError": bool(out.get("error"))}
    if name == "app_restart_bridge":
        try:
            out = POOL.client.restart_bridge()
        except Exception as exc:
            out = {"error": f"ModStage bridge restart failed: {exc}"}
        return {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out, "isError": bool(out.get("error"))}
    if name == "stage_decide":
        return {
            "content": [{"type": "text", "text": "Refused: approvals must be decided directly by the user in the ModStage UI panel (app_decide)."}],
            "isError": True,
        }
    if name == "stage_agents":
        out = POOL.for_cwd(args.get("cwd")).call("GET", "/agents")
    elif name in ("stage_start", "app_start"):
        raw_cwd = args.get("cwd") or os.environ.get("ANTIGRAVITY_WORKSPACE")
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required to start an agent"}], "isError": True}
        if _is_forbidden_cwd(work_cwd):
            return {"content": [{"type": "text", "text": f"Refused: {work_cwd} cannot be /, $HOME, or the plugin folder"}], "isError": True}
        # C2: Never trust model-supplied host_session_id on stage_start
        host_sid = str(args.get("host_session_id") or "").strip() if name == "app_start" else ""
        if not host_sid or host_sid == "__all__":
            host_sid = antigravity_telemetry.active_conversation_id(work_cwd)
        client = POOL.for_cwd(work_cwd)
        out = client.call("POST", "/runs", {
            "engine": args.get("engine"),
            "prompt": args.get("prompt"),
            "cwd": work_cwd,
            **({"model": args["model"]} if args.get("model") else {}),
            **({"effort": args["effort"]} if args.get("effort") else {}),
            **({"label": args["label"]} if args.get("label") else {}),
            **({"autonomy": args["autonomy"]} if args.get("autonomy") else {}),
            **({"owns": args["owns"]} if args.get("owns") else {}),
            **({"images": args["images"]} if args.get("images") else {}),
            **({"host_session_id": host_sid} if host_sid else {}),
        })
        if out.get("id") and not out.get("error"):
            POOL.remember_run(str(out["id"]), work_cwd, host_sid)
    elif name == "stage_status":
        rid = args.get("run_id")
        conv = _caller_conv(args.get("cwd"), str(rid or ""))
        if rid:
            if not POOL.allow_run(str(rid), conv):
                return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
            out = POOL.for_run(str(rid), args.get("cwd")).call("GET", f"/runs/{urllib.parse.quote(str(rid))}?after=0")
            if not out.get("error"):
                out = _strip_approval_ids(out)
                final_txt = out.get("final_text") or ""
                ev_tail = (out.get("new_events") or [])[-20:]
                lines = [
                    f"Run {out.get('id')} ({out.get('engine')}): status={out.get('status')} activity={_fence_text(out.get('activity') or '', 120)} events={out.get('events')}",
                ]
                if out.get("label"):
                    lines.append("Label (untrusted):\n" + _fence_text(out.get("label"), 200))
                if out.get("error"):
                    lines.append("Error (untrusted):\n" + _fence_text(out.get("error"), 300))
                if ev_tail:
                    ev_txt = "\n".join(f"[{e.get('seq')}] {e.get('kind')}: {e.get('text', '')}" for e in ev_tail)
                    lines.append("Recent events (untrusted):\n" + _fence_text(ev_txt, 1500))
                if final_txt:
                    lines.append("Agent output (untrusted):\n" + _fence_text(final_txt))
                return {"content": [{"type": "text", "text": "\n".join(lines)}], "structuredContent": out, "isError": False}
        else:
            out = POOL.for_cwd(args.get("cwd")).call("GET", "/runs")
            if isinstance(out.get("runs"), list):
                out["runs"] = _strip_approval_ids([r for r in out["runs"] if POOL.allow_run(str(r.get("id") or ""), conv)])
    elif name == "stage_wait":
        rid = str(args.get("run_id") or "")
        conv = _caller_conv(args.get("cwd"), rid)
        if not POOL.allow_run(rid, conv):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        try:
            raw_t = float(args.get("timeout_s") if args.get("timeout_s") is not None else 60)
        except (TypeError, ValueError):
            raw_t = 60.0
        if not math.isfinite(raw_t):
            raw_t = 60.0
        t = max(1.0, min(raw_t, 3600.0))
        until = "turn_end" if args.get("until") == "turn_end" else "needs_you"
        q = urllib.parse.urlencode({"timeout": t, "until": until})
        out = POOL.for_run(rid, args.get("cwd")).call("GET", f"/runs/{urllib.parse.quote(rid)}/wait?{q}", timeout=t + 10.0)
        if not out.get("error"):
            out = _strip_approval_ids(out)
            parts = []
            if args.get("detail") and out.get("new_events"):
                ev_txt = "\n".join(f"[{e.get('seq')}] {e.get('kind')}: {e.get('text', '')}" for e in (out.get("new_events") or [])[-20:])
                parts.append(f"Run {out.get('id')} ({out.get('status')}) recent events (untrusted):\n{_fence_text(ev_txt, 1500)}")
            if out.get("final_text"):
                parts.append(f"Run {out.get('id')} ({out.get('status')}):\n{_fence_text(out.get('final_text') or '')}")
            if parts:
                return {"content": [{"type": "text", "text": "\n".join(parts)}], "structuredContent": out, "isError": False}
    elif name in ("stage_send", "app_send"):
        rid = str(args.get("run_id") or "")
        conv = _caller_conv(args.get("cwd"), rid) if name == "stage_send" else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/send", {
            "text": args.get("text", ""),
            "now": bool(args.get("now")),
            **({"images": args["images"]} if args.get("images") else {}),
        })
    elif name == "app_decide":
        rid = str(args.get("run_id") or "")
        conv = str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        by_surface = _trusted_surface if _trusted_surface in ("web", "tui", "antigravity") else "antigravity"
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/decide", {
            "approval_id": args.get("approval_id"), "choice": args.get("choice"), "by": by_surface,
        })
    elif name in ("stage_interrupt", "app_interrupt"):
        rid = str(args.get("run_id") or "")
        conv = _caller_conv(args.get("cwd"), rid) if name == "stage_interrupt" else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/interrupt", {})
    elif name in ("stage_close", "app_close"):
        rid = str(args.get("run_id") or "")
        conv = _caller_conv(args.get("cwd"), rid) if name == "stage_close" else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/close", {})
        if name == "app_close":
            history.dismiss_run(HOME, rid)
            if out.get("error") and "no run" in str(out.get("error")).lower():
                out = {"ok": "dismissed archived run"}
    elif name == "stage_board":
        raw_cwd = args.get("cwd") or os.environ.get("ANTIGRAVITY_WORKSPACE")
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required for stage_board"}], "isError": True}
        out = POOL.for_cwd(work_cwd).call("POST", "/claude/board_read", {"cwd": work_cwd})
    elif name in ("stage_post", "app_board_post"):
        raw_cwd = args.get("cwd") or os.environ.get("ANTIGRAVITY_WORKSPACE")
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required to post to board"}], "isError": True}
        default_wake = name == "app_board_post"
        out = POOL.for_cwd(work_cwd).call("POST", "/claude/send", {
            "cwd": work_cwd,
            "to": args.get("to") or "all",
            "kind": args.get("kind") or "info",
            "wake": bool(args["wake"]) if "wake" in args else default_wake,
            "body": args.get("body") or "",
        })
    elif name == "stage_claim":
        raw_cwd = args.get("cwd") or os.environ.get("ANTIGRAVITY_WORKSPACE")
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required for stage_claim"}], "isError": True}
        out = POOL.for_cwd(work_cwd).call("POST", "/claude/claim", {
            "cwd": work_cwd,
            "paths": args.get("paths") or [],
            "mode": args.get("mode") or "exclusive",
            **({"ttl_s": args["ttl_s"]} if args.get("ttl_s") is not None else {}),
            **({"reason": args["reason"]} if args.get("reason") else {}),
        })
    elif name == "stage_release":
        raw_cwd = args.get("cwd") or os.environ.get("ANTIGRAVITY_WORKSPACE")
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required for stage_release"}], "isError": True}
        out = POOL.for_cwd(work_cwd).call("POST", "/claude/release", {
            "cwd": work_cwd, "claim_id": args.get("claim_id") or "all",
        })
    else:
        return {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(out, indent=1)}], "structuredContent": out, "isError": bool(out.get("error"))}


def _send(msg: dict) -> None:
    line = json.dumps(msg) + "\n"
    with _SEND_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def _dispatch_tool(mid, params: dict) -> None:
    try:
        res = handle_tool(str(params.get("name", "")), params.get("arguments") or {})
    except Exception as exc:
        res = {"content": [{"type": "text", "text": f"internal error: {exc}"}], "isError": True}
    _send({"jsonrpc": "2.0", "id": mid, "result": res})


def main() -> None:
    pool = ThreadPoolExecutor(max_workers=24)
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            method, mid = msg.get("method"), msg.get("id")
            if method == "notifications/cancelled":
                continue
            if method == "initialize":
                version = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": {"name": "modstage", "version": __version__},
                    "instructions": "ModStage multi-agent mission control. Call open_modstage to show the live UI panel, or stage_start/stage_send/stage_status to coordinate Claude, Codex, Grok, Muse, Qoder, Hermes, OpenCode, and Antigravity.",
                }})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": _tools()}})
            elif method == "resources/list":
                _send({"jsonrpc": "2.0", "id": mid, "result": {"resources": [{
                    "uri": APP_URI,
                    "name": "ModStage Panel",
                    "description": "Live multi-agent mission control UI",
                    "mimeType": "text/html;profile=mcp-app",
                    "_meta": {"ui": {"prefersBorder": False}},
                }]}})
            elif method == "resources/read":
                uri = (msg.get("params") or {}).get("uri")
                if uri != APP_URI:
                    _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32002, "message": f"unknown resource {uri}"}})
                    continue
                try:
                    html = render_panel_html()
                except OSError as exc:
                    _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(exc)}})
                    continue
                _send({"jsonrpc": "2.0", "id": mid, "result": {"contents": [{
                    "uri": APP_URI,
                    "mimeType": "text/html;profile=mcp-app",
                    "text": html,
                    "_meta": {"ui": {"prefersBorder": False, "csp": {"connectDomains": [], "resourceDomains": []}}},
                }]}})
            elif method == "tools/call":
                pool.submit(_dispatch_tool, mid, msg.get("params") or {})
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": mid, "result": {}})
            elif mid is not None:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method {method} not found"}})
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
