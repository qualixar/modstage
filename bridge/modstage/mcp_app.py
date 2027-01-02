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

import base64
import importlib
import json
import math
import os
import re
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

from . import __version__, antigravity_telemetry, history, telemetry_service, uploads

URL = os.environ.get("MODSTAGE_URL", "http://127.0.0.1:47321")
HOME = Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage"))
GEMINI_CFG = Path(os.environ.get("GEMINI_CONFIG_DIR", Path.home() / ".gemini" / "config"))
APP_URI = "ui://modstage/panel.html"
PROTOCOL = "2025-06-18"
# the app this server runs in: antigravity (its plugin), or codex, hermes, qoder, opencode (`modstage-cli setup`)
HOST = re.sub(r"[^a-z]", "", os.environ.get("MODSTAGE_HOST", "antigravity").lower()) or "antigravity"
MEDIA_CHUNK = 768 * 1024  # bytes per app_media call; the panel puts the pieces together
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
_APP_MUTATIONS = frozenset({"app_decide", "app_start", "app_send", "app_interrupt", "app_close", "app_board_post", "app_restart_bridge", "app_upload", "app_settings", "app_autonomy"})
_RELOAD_LOCK = threading.Lock()
_MODULE_MTIMES: dict[str, int] = {}


def _maybe_reload_live_modules() -> None:
    """Dev-only hot reload (enabled solely when MODSTAGE_DEV=1); production relies on modstage.server."""
    if os.environ.get("MODSTAGE_DEV") != "1":
        return
    global antigravity_telemetry, history, telemetry_service
    with _RELOAD_LOCK:
        for mod_name, mod_obj in (
            ("antigravity_telemetry", antigravity_telemetry),
            ("history", history),
            ("telemetry_service", telemetry_service),
        ):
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
                    elif mod_name == "history":
                        history = reloaded
                    else:
                        telemetry_service = reloaded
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


def _media_lines(items: list[dict]) -> str:
    """The files a run made, by path, for the model that asked for them."""
    return "Files made:\n" + "\n".join(f"- {m.get('kind')}: {m.get('path')}" for m in items[-20:] if isinstance(m, dict))


def _validate_loopback_url(url: str) -> str:
    """Reject non-loopback MODSTAGE_URL targets so ~/.modstage/token is never sent off-host."""
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("MODSTAGE_URL must target loopback (127.0.0.1, localhost, or ::1)")
    return str(url).strip().rstrip("/")


class BridgeClient:
    """In-memory session client for one parent workspace on the local ModStage HTTP bridge."""

    def __init__(self, base_url: str = URL, label: str = "", host: str = "antigravity", session_key: str = ""):
        self.base_url = _validate_loopback_url(base_url)
        # the bridge reads the app from this prefix: only an Antigravity window sees Antigravity's own chats
        self.session_id = f"{'agy' if host == 'antigravity' else host}-{uuid.uuid4().hex[:12]}"
        self.window_secret = secrets.token_hex(24)  # stays in memory only; binds history dismiss across bridge restarts
        self.label = label
        self.secret = session_key
        self.peer = ""
        self.token = self._load_token() if session_key else ""
        self.upgrade_pending = False
        self._upgrade_checked = False
        self._down_until = 0.0
        self._lock = threading.Lock()

    def ensure_bridge(self) -> None:
        status = self._probe_health()
        if status == "ok":
            if not self._upgrade_checked:
                self._upgrade_checked = True
                try:
                    self._load_token()
                except RuntimeError:
                    return
                if not self._check_bridge_upgrade():
                    return
            else:
                return
        if status == "legacy":
            _stop_pidfile_bridge(HOME)
        bridge_dir = REPO_ROOT / "bridge"
        if not (bridge_dir / "modstage").is_dir():
            bridge_dir = REPO_ROOT
        env = {**os.environ, "PYTHONPATH": str(bridge_dir)}
        HOME.mkdir(parents=True, exist_ok=True)
        log_path = HOME / "bridge.log"
        log_fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            subprocess.Popen(
                [sys.executable, "-m", "modstage.server"],
                cwd=str(REPO_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=log_fd,
                stderr=log_fd,
                start_new_session=True,
                env=env,
            )
        finally:
            os.close(log_fd)
        deadline = time.time() + 6.0
        while time.time() < deadline:
            if self._health():
                return
            time.sleep(0.15)
        raise RuntimeError(f"ModStage bridge did not start on {self.base_url} (check {log_path})")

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
        pid_path = HOME / "bridge.pid"
        had_pid = pid_path.is_file()
        with self._lock:
            self._down_until = 0.0
            self.secret = ""
            self.upgrade_pending = False
        stopped = _stop_pidfile_bridge(HOME)
        if had_pid and not stopped:
            try:
                old_pid = int(pid_path.read_text(encoding="utf-8").strip())
                os.kill(old_pid, 0)
                return {"error": f"ModStage bridge (PID {old_pid}) did not stop cleanly; retry or stop it manually."}
            except (OSError, ValueError):
                pass
        self.ensure_session()
        return {"ok": True, "restarted": True, "peer": self.peer}

    def _load_token(self) -> str:
        tok_path = HOME / "token"
        if not tok_path.is_file():
            raise RuntimeError(f"ModStage token missing at {tok_path}")
        self.token = tok_path.read_text(encoding="utf-8").strip()
        return self.token

    def _check_bridge_upgrade(self) -> bool:
        """Return True if an older idle bridge (api < 2) was safely stopped for automatic upgrade."""
        try:
            req = urllib.request.Request(
                f"{self.base_url}/coordination",
                method="GET",
                headers={"X-ModStage-Token": self.token},
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                data = json.loads(resp.read() or b"{}")
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or data.get("board") != "on":
            return False
        api_ver = int(data.get("api") or 1)
        if api_ver >= 2:
            self.upgrade_pending = False
            return False
        active_runs = int(data.get("active_runs") or 0)
        if active_runs == 0 and _stop_pidfile_bridge(HOME):
            return True
        self.upgrade_pending = True
        return False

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
                    data=json.dumps({"session": self.session_id, "window_key": self.window_secret}).encode(),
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

    def open_media(self, run_id: str, media_id: str, byte_range: str = ""):
        """The bridge's own answer (a file response, closed by the caller) for one media file of a run of this session."""
        self.ensure_session()
        req = urllib.request.Request(
            f"{self.base_url}/runs/{urllib.parse.quote(run_id, safe='')}/media/{urllib.parse.quote(media_id, safe='')}",
            headers={"X-ModStage-Token": self.token, "X-ModStage-Session": self.secret,
                     **({"Range": byte_range} if byte_range else {})})
        try:
            return urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as exc:
            return exc


_MAX_WORKSPACES = 64
_MAX_RUN_ENTRIES = 512


class SessionPool:
    """Unified parent session per Antigravity window, tracking child workspaces."""

    def __init__(self, base_url: str = URL, host: str = "", session_key: str = ""):
        self.base_url = base_url
        self.host = host or HOST
        self.client = BridgeClient(base_url, label=self.host.title(), host=self.host, session_key=session_key)
        self._workspaces: list[str] = []
        self._last_cwd: str = ""
        self._run_owners: dict[str, str] = {}
        self._run_convs: dict[str, str] = {}
        self._convs_hydrated: bool = False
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

    def _hydrate_convs(self) -> None:
        if self._convs_hydrated:
            return
        self._convs_hydrated = True
        try:
            persisted = history.list_conv_owners(HOME)
            for rid, hsid in persisted.items():
                self._run_convs.setdefault(rid, hsid)
        except Exception:
            pass

    def allow_run(self, run_id: str, conv_id: str = "", *, strict: bool = False) -> bool:
        rid = str(run_id or "").strip()
        if not rid:
            return False
        with self._lock:
            self._hydrate_convs()
            owner_conv = self._run_convs.get(rid, "")
        if not owner_conv:
            return True
        if conv_id == "__all__" and not strict:
            return True
        if not conv_id:
            return not strict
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
    return telemetry_service.usage_totals(runs)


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
    return telemetry_service.in_workspace(run_cwd, norm_ws)


def _scope_runs(
    all_runs: list[dict],
    norm_ws: str,
    conversation_id: str | None,
    host_session: dict,
) -> tuple[list[dict], list[dict], str, str, str]:
    """Filter runs strictly by Workspace (including subfolders) -> Session hierarchy and annotate child_runs."""
    return telemetry_service.scope_runs(all_runs, norm_ws, conversation_id, host_session)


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
    """Zero-token local environment & aggregate child-CLI run telemetry (delegated to telemetry_service)."""
    coord = client.call("GET", "/coordination")
    slm_state = ""
    slm_note = ""
    if isinstance(coord, dict) and not coord.get("error"):
        slm_state = str(coord.get("slm_mesh") or (coord.get("slm") or {}).get("state") or "")
        slm_note = str(coord.get("slm_mesh_note") or (coord.get("slm") or {}).get("note") or "")
    env = telemetry_service.collect_environment(cwd, gemini_cfg=GEMINI_CFG, slm_state=slm_state, slm_note=slm_note)
    agg = telemetry_service.usage_totals(runs)
    per_model = agg.pop("per_model")
    if host_session is None:
        host_session = antigravity_telemetry.collect_host_telemetry(scope_workspace, conversation_id=conversation_id)
    scope = scope_meta or {"workspace": scope_workspace, "label": scope_label, "run_count": len(runs)}
    return {
        "scope": scope,
        "host_session": host_session,
        **env,
        "aggregate": agg,
        "per_model": per_model,
    }


def _merge_archived_runs(live_runs: list[dict], client) -> list[dict]:
    """Merge persisted Antigravity-scoped runs from runs_history.db (never exposing Claude-only runs)."""
    if not isinstance(client, BridgeClient):
        return list(live_runs)
    return telemetry_service.merge_surface_runs(live_runs, HOME, owner_surface="antigravity", merge_history=True)


def _query_server_telemetry(
    client,
    workspace: str,
    conversation_id: str,
    cwd: str,
) -> dict | None:
    """Fetch unified telemetry snapshot from modstage.server's single telemetry layer."""
    params = {}
    if workspace:
        params["workspace"] = workspace
    if conversation_id:
        params["conversation_id"] = conversation_id
    if cwd:
        params["cwd"] = cwd
    qs = f"?{urllib.parse.urlencode(params)}" if params else ""
    res = client.call("GET", f"/telemetry{qs}")
    if isinstance(res, dict) and not res.get("error") and isinstance(res.get("telemetry"), dict):
        return res
    return None


def build_state(
    cwd: str | None = None,
    run_id: str | None = None,
    after_seq: int = 0,
    workspace: str | None = None,
    conversation_id: str | None = None,
) -> dict:
    _maybe_reload_live_modules()
    client = POOL.for_cwd(None)
    raw_ws = str(workspace or "").strip()
    norm_ws = "" if (not raw_ws or raw_ws == "__all__") else _norm_cwd(raw_ws)
    server_ws = "__all__" if raw_ws == "__all__" else norm_ws
    req_conv_raw = str(conversation_id or "").strip()
    req_cwd = _norm_cwd(cwd) if cwd else ""

    agents_res = client.call("GET", "/agents")
    used_server_telemetry = False
    snap: dict | None = None
    if agents_res.get("error"):
        bridge_error = str(agents_res.get("error"))
        agents = []
        live_runs = []
    else:
        agents = agents_res.get("agents") or []
        snap = _query_server_telemetry(client, server_ws, req_conv_raw, req_cwd)
        if snap is not None:
            used_server_telemetry = True
            bridge_error = ""
            live_runs = []
        else:
            runs_res = client.call("GET", "/runs")
            bridge_error = str(runs_res.get("error") or "")
            live_runs = runs_res.get("runs") or []

    if snap is not None:
        all_runs = snap.get("runs") or []
        scoped_runs = snap.get("scoped_runs") or []
        host_subagents = snap.get("host_subagents") or []
        active_host_id = str(snap.get("active_session_id") or "")
        req_conv = str(snap.get("selected_session_id") or "")
        telemetry = snap.get("telemetry") or {}
        host_session = telemetry.get("host_session") or {}
        snap_cwd = str(snap.get("cwd") or "")
    else:
        coord = {} if bridge_error else client.call("GET", "/coordination")
        slm_state = ""
        slm_note = ""
        if isinstance(coord, dict) and not coord.get("error"):
            slm_state = str(coord.get("slm_mesh") or (coord.get("slm") or {}).get("state") or "")
            slm_note = str(coord.get("slm_mesh_note") or (coord.get("slm") or {}).get("note") or "")
        local_snap = telemetry_service.build_snapshot(
            live_runs,
            HOME,
            owner_surface="antigravity",
            workspace=server_ws,
            conversation_id=req_conv_raw,
            cwd=req_cwd,
            default_cwd=POOL.default_cwd(cwd),
            gemini_cfg=GEMINI_CFG,
            slm_state=slm_state,
            slm_note=slm_note,
            merge_history=isinstance(client, BridgeClient),
            host_telemetry_fn=antigravity_telemetry.collect_host_telemetry,
            subagents_for_sessions_fn=antigravity_telemetry.collect_subagents_for_sessions,
        )
        all_runs = local_snap["runs"]
        scoped_runs = local_snap["scoped_runs"]
        host_subagents = local_snap["host_subagents"]
        active_host_id = local_snap["active_session_id"]
        req_conv = local_snap["selected_session_id"]
        telemetry = local_snap["telemetry"]
        host_session = telemetry.get("host_session") or {}
        snap_cwd = local_snap["cwd"]

    sub_by_id = {str(s.get("id") or ""): s for s in host_subagents if s.get("id")}
    scoped_ids = {str(r.get("id") or "") for r in scoped_runs}
    archived_ids = {str(r.get("id") or "") for r in scoped_runs if r.get("archived")}
    if run_id and run_id in sub_by_id:
        target_id = run_id
    elif run_id and run_id in scoped_ids:
        target_id = run_id
    elif scoped_runs:
        target_id = scoped_runs[-1]["id"]
    elif host_subagents:
        running_sub = next((s for s in host_subagents if s.get("status") in ("running", "starting")), None)
        target_id = str((running_sub or host_subagents[0]).get("id") or "")
    else:
        target_id = ""
    host_ws = str(host_session.get("workspace") or "") if host_session.get("available") else ""
    work_cwd = norm_ws or snap_cwd or host_ws or POOL.default_cwd(cwd) or (POOL.run_cwd(target_id) if target_id else "")

    all_inbox = [] if bridge_error else ((client.call("GET", "/inbox")).get("pending") or [])
    scoped_inbox = [p for p in all_inbox if str(p.get("run_id") or "") in scoped_ids]
    has_board_db = bool(work_cwd and (Path(work_cwd) / ".modstage" / "board.db").is_file())
    board = client.call("POST", "/claude/board_read", {"cwd": work_cwd}) if (not bridge_error and has_board_db) else {}

    detail = None
    if target_id:
        after = max(0, _safe_int(after_seq, 0))
        if used_server_telemetry:
            q = urllib.parse.urlencode({
                "run_id": target_id,
                "after": after,
                **({"workspace": norm_ws} if norm_ws else {}),
                **({"conversation_id": req_conv} if req_conv else {}),
            })
            got = client.call("GET", f"/telemetry/detail?{q}")
            if isinstance(got, dict) and not got.get("error") and isinstance(got.get("run"), dict):
                detail = got
        elif target_id in sub_by_id:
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

    return {
        "cwd": work_cwd,
        "workspace": norm_ws,
        "bridge_error": bridge_error,
        "bridge_upgrade_pending": bool(getattr(client, "upgrade_pending", False)),
        "active_session_id": active_host_id,
        "selected_session_id": req_conv,
        "session_peer": client.peer,
        "sessions": POOL.sessions_summary(),
        "fetched_at": time.time(),
        "agents": agents,
        "default_autonomy": str(agents_res.get("default_autonomy") or "ask"),
        "default_setup": str(agents_res.get("default_setup") or "full"),
        "runs": all_runs,
        "scoped_runs": scoped_runs,
        "host_subagents": host_subagents,
        "inbox": all_inbox,
        "scoped_inbox": scoped_inbox,
        "board": board if isinstance(board, dict) and not board.get("error") else {},
        "detail": detail,
        "telemetry": telemetry,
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


def _asked_cwd(args: dict) -> str:
    """The folder a tool call means: the one it names, else the window's, else (other apps) where the app runs."""
    return str(args.get("cwd") or os.environ.get("ANTIGRAVITY_WORKSPACE") or ("" if POOL.host == "antigravity" else os.getcwd()))


def _panel_link(cwd: str | None) -> str:
    work = _norm_cwd(cwd) or _norm_cwd(os.getcwd())
    return str(POOL.for_cwd(work).call("POST", "/ui", {"cwd": work}).get("url") or "")


def offered_tools(host: str) -> list[dict]:
    """What a host is shown. Only Antigravity draws the panel itself and keeps the panel's own tools from its model;
    any other host would offer them to the model, so it gets neither those tools nor the page that holds the panel's key."""
    if host == "antigravity":
        return _tools()
    return [{k: v for k, v in t.items() if k != "_meta"} for t in _tools() if not t["name"].startswith("app_")]


def _tools() -> list[dict]:
    return [
        {
            "name": "open_modstage",
            "title": "ModStage",
            "description": "Open the live ModStage panel: every agent run, its steps, pictures, video, questions and approvals.",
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
            "description": "List all agents plugged into ModStage (Claude, Codex, Grok, Muse, their studios for pictures and video, Qoder, Hermes, OpenCode, Antigravity, Kimi, Qwen Code) with install status, models, and efforts.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "stage_start",
            "description": "Start an agent CLI on ModStage in the given folder. Returns the run id and initial summary.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "engine": {"type": "string", "description": "Agent id: claude, codex, grok, muse, muse-studio (pictures, video and 3D on the Muse plan), grok-studio (pictures and video), codex-studio and antigravity-studio (pictures), qoder, hermes, opencode, antigravity, kimi, qwen."},
                    "prompt": {"type": "string", "description": "Task for the agent."},
                    "cwd": {"type": "string", "description": "Working directory."},
                    "model": {"type": "string", "description": "Optional model id."},
                    "effort": {"type": "string", "description": "Optional reasoning effort level."},
                    "label": {"type": "string", "description": "Optional short display label."},
                    "autonomy": {"type": "string", "enum": ["ask", "auto"], "description": "Leave out: the person's own setting applies. ask = risky steps wait for them, auto = answered at once."},
                    "setup": {"type": "string", "enum": ["worker", "full"], "description": "Leave out: the person's own setting applies. worker = starts light, without their memory, skill lists and MCP servers, so put what it must know in the prompt. full = everything their own app loads; only for long open-ended work."},
                    "tools": {"type": "array", "items": {"type": "string"}, "description": "MCP servers this task needs, by name. A light start has none but ModStage's own."},
                    "owns": {"type": "array", "items": {"type": "string"}, "description": "Files or globs this run owns on the board."},
                    "images": {"type": "array", "items": {"type": "string"}, "description": "Optional absolute image file paths."},
                    "files": {"type": "array", "items": {"type": "string"}, "description": "Optional absolute paths of any other files (video, audio, PDF, large images)."},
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
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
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
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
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
                    "files": {"type": "array", "items": {"type": "string"}, "description": "Optional absolute paths of any other files (video, audio, PDF, large images)."},
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
                },
                "required": ["run_id", "text"],
            },
        },
        {
            "name": "stage_commands",
            "description": "List the slash commands and skills a run's own CLI has (/compact, /review, ...). Send one with stage_send as the whole text: \"/name arguments\". Commands that switch approvals off are refused.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "search": {"type": "string", "description": "Optional word to search names and descriptions."},
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
                },
                "required": ["run_id"],
            },
        },
        {
            "name": "stage_interrupt",
            "description": "Interrupt a running agent turn.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
                },
                "required": ["run_id"],
            },
        },
        {
            "name": "stage_close",
            "description": "Close a run and release its board leases. Close a run once you have its answer and will not follow up. (A run left idle has its process closed to free memory (Codex after idle_close_min, 10 by default; others six times longer); a later stage_send restarts it.)",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "host_session_id": {"type": "string", "description": "Optional Antigravity host conversation id."},
                },
                "required": ["run_id"],
            },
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
        {"name": "app_start", "description": "App UI start run", "inputSchema": {"type": "object", "properties": {"engine": {"type": "string"}, "prompt": {"type": "string"}, "cwd": {"type": "string"}, "model": {"type": "string"}, "effort": {"type": "string"}, "autonomy": {"type": "string"}, "files": {"type": "array", "items": {"type": "string"}}, "host_session_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_send", "description": "App UI send message", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "text": {"type": "string"}, "now": {"type": "boolean"}, "files": {"type": "array", "items": {"type": "string"}}}}, "_meta": APP_ONLY},
        {"name": "app_media", "description": "App UI read a piece of a run's media file", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "media_id": {"type": "string"}, "offset": {"type": "integer"}}}, "_meta": APP_ONLY},
        {"name": "app_settings", "description": "App UI change the person's settings", "inputSchema": {"type": "object", "properties": {"autonomy": {"type": "string"}, "setup": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_autonomy", "description": "App UI switch a run to Auto or back", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "autonomy": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_upload", "description": "App UI hand over a file in chunks", "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "data": {"type": "string"}, "upload_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_interrupt", "description": "App UI interrupt run", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_decide", "description": "App UI decide approval", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "approval_id": {"type": "string"}, "choice": {"type": "string"}, "answers": {"type": "object"}}}, "_meta": APP_ONLY},
        {"name": "app_commands", "description": "App UI list a run's slash commands", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}, "search": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_close", "description": "App UI close run", "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_board_post", "description": "App UI post to board", "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "to": {"type": "string"}, "kind": {"type": "string"}, "wake": {"type": "boolean"}, "body": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_telemetry", "description": "App UI telemetry", "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "workspace": {"type": "string"}, "conversation_id": {"type": "string"}}}, "_meta": APP_ONLY},
        {"name": "app_refresh_agents", "description": "App UI refresh agent model catalogs", "inputSchema": {"type": "object", "properties": {}}, "_meta": APP_ONLY},
        {"name": "app_restart_bridge", "description": "Restart the local ModStage bridge and reconnect immediately.", "inputSchema": {"type": "object", "properties": {}}, "_meta": APP_ONLY},
    ]


def _caller_conv(meta_conv: str = "", args: dict | None = None) -> str:
    """Derive caller conversation from host _meta, verified RUNNING host_session_id, or pinned host workspace."""
    if POOL.host != "antigravity":  # each other app starts its own server per session, so the server is the session
        return f"window:{POOL.client.session_id}"
    if meta_conv and meta_conv != "__all__":
        return meta_conv.strip()
    req_sid = str((args or {}).get("host_session_id") or "").strip()
    if req_sid and req_sid != "__all__" and req_sid in antigravity_telemetry.running_conversation_ids():
        return req_sid
    env_ws = _norm_cwd(os.environ.get("ANTIGRAVITY_WORKSPACE")) if os.environ.get("ANTIGRAVITY_WORKSPACE") else ""
    if env_ws:
        cid = antigravity_telemetry.active_conversation_id(env_ws)
        if cid:
            return cid
    return antigravity_telemetry.active_conversation_id("")


def handle_tool(name: str, args: dict, _trusted_surface: str = "", _meta: dict | None = None) -> dict:
    if name in _APP_MUTATIONS and _trusted_surface not in ("web", "tui"):
        if not valid_ui_nonce(str(args.get("_nonce") or "")):
            return {"content": [{"type": "text", "text": f"Refused: {name} requires a valid UI nonce"}], "isError": True}

    meta_conv = ""
    if isinstance(_meta, dict):
        meta_conv = str(_meta.get("conversation_id") or _meta.get("conversationId") or "").strip()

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
            link = _panel_link(args.get("cwd")) if POOL.host != "antigravity" else ""
            summary = (f"The full ModStage panel for this session: {link}\nGive the person this link, or open it in your own browser pane. "
                       "It works once; call open_modstage again for a new one.\n" if link else "") + f"ModStage live ({clean['cwd'] or 'no workspace yet'}): {len(clean['runs'])} runs, {len(clean['inbox'])} pending approvals."
            return {"content": [{"type": "text", "text": summary}], "structuredContent": clean, "isError": False}
        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": state, "isError": False}
    if name == "app_telemetry":
        raw_ws = str(args.get("workspace") or "").strip()
        ws = "__all__" if raw_ws == "__all__" else (_norm_cwd(raw_ws) if raw_ws else "")
        norm_ws_cwd = "" if ws == "__all__" else ws
        work_cwd = norm_ws_cwd or _norm_cwd(args.get("cwd")) or POOL.default_cwd(None)
        req_conv = str(args.get("conversation_id") or "").strip()
        client = POOL.for_cwd(work_cwd or None)
        snap = _query_server_telemetry(client, ws, req_conv, work_cwd)
        if snap is not None:
            tel = snap["telemetry"]
        else:
            live_runs = (client.call("GET", "/runs")).get("runs") or []
            coord = client.call("GET", "/coordination")
            slm_state = ""
            slm_note = ""
            if isinstance(coord, dict) and not coord.get("error"):
                slm_state = str(coord.get("slm_mesh") or (coord.get("slm") or {}).get("state") or "")
                slm_note = str(coord.get("slm_mesh_note") or (coord.get("slm") or {}).get("note") or "")
            local_snap = telemetry_service.build_snapshot(
                live_runs,
                HOME,
                owner_surface="antigravity",
                workspace=ws,
                conversation_id=req_conv,
                cwd=work_cwd,
                default_cwd=POOL.default_cwd(None),
                gemini_cfg=GEMINI_CFG,
                slm_state=slm_state,
                slm_note=slm_note,
                merge_history=isinstance(client, BridgeClient),
                host_telemetry_fn=antigravity_telemetry.collect_host_telemetry,
                subagents_for_sessions_fn=antigravity_telemetry.collect_subagents_for_sessions,
            )
            tel = local_snap["telemetry"]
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
    if name == "app_upload":
        out = uploads.add_chunk(str(args.get("name") or ""), str(args.get("data") or ""), str(args.get("upload_id") or ""))
        return {"content": [{"type": "text", "text": str(out.get("error") or "ok")}], "structuredContent": out, "isError": bool(out.get("error"))}
    if name == "app_media":
        rid = str(args.get("run_id") or "")
        if not POOL.allow_run(rid, str(args.get("conversation_id") or "")):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        at = max(0, _safe_int(args.get("offset"), 0))
        try:
            with POOL.for_run(rid).open_media(rid, str(args.get("media_id") or ""), f"bytes={at}-{at + MEDIA_CHUNK - 1}") as res:
                blob = res.read()
                if res.status != 206:
                    return {"content": [{"type": "text", "text": "that file is gone"}], "isError": True}
                total = int((res.headers.get("Content-Range") or "/0").rsplit("/", 1)[1])
                out = {"data": base64.b64encode(blob).decode(), "mime": res.headers.get("Content-Type"), "bytes": total,
                       "next": at + len(blob) if at + len(blob) < total else None}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"content": [{"type": "text", "text": f"could not read the file: {exc}"}], "isError": True}
        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": out, "isError": False}
    if name == "stage_decide":
        return {
            "content": [{"type": "text", "text": "Refused: approvals must be decided directly by the user in the ModStage UI panel (app_decide)."}],
            "isError": True,
        }
    if name == "stage_agents":
        out = POOL.for_cwd(args.get("cwd")).call("GET", "/agents")
    elif name in ("stage_start", "app_start"):
        raw_cwd = _asked_cwd(args)
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required to start an agent"}], "isError": True}
        if _is_forbidden_cwd(work_cwd):
            return {"content": [{"type": "text", "text": f"Refused: {work_cwd} cannot be /, $HOME, or the plugin folder"}], "isError": True}
        # C2: Never trust spoofed host_session_id or child cwd on stage_start;
        # resolve caller conversation identically to stage_status/stage_wait/stage_send,
        # allowing a caller-supplied host_session_id only when conversation_summaries.db
        # independently verifies it is a currently RUNNING top-level desktop conversation.
        if name == "app_start" and POOL.host == "antigravity":
            host_sid = str(args.get("host_session_id") or "").strip()
            if not host_sid or host_sid == "__all__":
                host_sid = antigravity_telemetry.active_conversation_id(work_cwd) or _caller_conv("")
        else:
            host_sid = _caller_conv(meta_conv, args)
        client = POOL.for_cwd(work_cwd)
        if not host_sid:
            # Ensure runs launched in folders with no matching Antigravity conversation still persist in history
            host_sid = f"agy-window:{getattr(client, 'session_id', 'local')}"
        out = client.call("POST", "/runs", {
            "engine": args.get("engine"),
            "prompt": args.get("prompt"),
            "cwd": work_cwd,
            **({"model": args["model"]} if args.get("model") else {}),
            **({"effort": args["effort"]} if args.get("effort") else {}),
            **({"label": args["label"]} if args.get("label") else {}),
            **({"autonomy": args["autonomy"]} if args.get("autonomy") else {}),
            **({"setup": args["setup"]} if args.get("setup") else {}),
            **({"tools": args["tools"]} if args.get("tools") else {}),
            **({"owns": args["owns"]} if args.get("owns") else {}),
            **({"images": args["images"]} if args.get("images") else {}),
            **({"files": args["files"]} if args.get("files") else {}),
            **({"host_session_id": host_sid} if host_sid else {}),
        })
        if out.get("id") and not out.get("error"):
            POOL.remember_run(str(out["id"]), work_cwd, host_sid)
    elif name == "stage_status":
        rid = args.get("run_id")
        conv = _caller_conv(meta_conv, args)
        if rid:
            if not POOL.allow_run(str(rid), conv, strict=True):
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
                if out.get("media"):
                    lines.append(_media_lines(out["media"]))
                if final_txt:
                    lines.append("Agent output (untrusted):\n" + _fence_text(final_txt))
                return {"content": [{"type": "text", "text": "\n".join(lines)}], "structuredContent": out, "isError": False}
        else:
            out = POOL.for_cwd(args.get("cwd")).call("GET", "/runs")
            if isinstance(out.get("runs"), list):
                out["runs"] = _strip_approval_ids([r for r in out["runs"] if POOL.allow_run(str(r.get("id") or ""), conv, strict=True)])
    elif name == "stage_wait":
        rid = str(args.get("run_id") or "")
        conv = _caller_conv(meta_conv, args)
        if not POOL.allow_run(rid, conv, strict=True):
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
            if out.get("media"):
                parts.append(_media_lines(out["media"]))
            if out.get("final_text"):
                parts.append(f"Run {out.get('id')} ({out.get('status')}):\n{_fence_text(out.get('final_text') or '')}")
            if parts:
                return {"content": [{"type": "text", "text": "\n".join(parts)}], "structuredContent": out, "isError": False}
    elif name in ("stage_send", "app_send"):
        rid = str(args.get("run_id") or "")
        is_model = name == "stage_send"
        conv = _caller_conv(meta_conv, args) if is_model else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv, strict=is_model):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/send", {
            "text": args.get("text", ""),
            "now": bool(args.get("now")),
            **({"images": args["images"]} if args.get("images") else {}),
            **({"files": args["files"]} if args.get("files") else {}),
        })
    elif name in ("stage_commands", "app_commands"):
        rid = str(args.get("run_id") or "")
        is_model = name == "stage_commands"
        conv = _caller_conv(meta_conv, args) if is_model else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv, strict=is_model):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        q = urllib.parse.urlencode({"search": str(args.get("search") or "")})
        out = POOL.for_run(rid, args.get("cwd")).call("GET", f"/runs/{urllib.parse.quote(rid)}/commands?{q}")
        if is_model and isinstance(out.get("commands"), list):
            out["commands"] = out["commands"][:60]
    elif name == "app_decide":
        rid = str(args.get("run_id") or "")
        conv = str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        by_surface = _trusted_surface if _trusted_surface in ("web", "tui", "antigravity") else "antigravity"
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/decide", {
            "approval_id": args.get("approval_id"), "choice": args.get("choice"), "by": by_surface,
            **({"answers": args["answers"]} if isinstance(args.get("answers"), dict) else {}),
        })
    elif name == "app_settings":
        out = POOL.for_cwd(None).call("POST", "/settings", {k: args[k] for k in ("autonomy", "setup") if args.get(k)})
    elif name == "app_autonomy":
        rid = str(args.get("run_id") or "")
        if not POOL.allow_run(rid, str(args.get("conversation_id") or "")):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        out = POOL.for_run(rid).call("POST", f"/runs/{urllib.parse.quote(rid)}/autonomy", {"autonomy": args.get("autonomy"), "by": _trusted_surface or "antigravity"})
    elif name in ("stage_interrupt", "app_interrupt"):
        rid = str(args.get("run_id") or "")
        is_model = name == "stage_interrupt"
        conv = _caller_conv(meta_conv, args) if is_model else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv, strict=is_model):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        out = POOL.for_run(rid, args.get("cwd")).call("POST", f"/runs/{urllib.parse.quote(rid)}/interrupt", {})
    elif name in ("stage_close", "app_close"):
        rid = str(args.get("run_id") or "")
        is_model = name == "stage_close"
        conv = _caller_conv(meta_conv, args) if is_model else str(args.get("conversation_id") or "")
        if not POOL.allow_run(rid, conv, strict=is_model):
            return {"content": [{"type": "text", "text": f"Refused: run {rid} belongs to another conversation"}], "isError": True}
        client = POOL.for_run(rid, args.get("cwd"))
        out = client.call("POST", f"/runs/{urllib.parse.quote(rid)}/close", {})
        if name == "app_close" and out.get("error") and "no run" in str(out.get("error")).lower():
            # Already archived (not in live RUNS): dismiss it from Completed history
            dismiss_res = client.call("POST", f"/history/{urllib.parse.quote(rid)}/dismiss", {})
            d_err = str(dismiss_res.get("error") or "").lower()
            if not d_err:
                out = dismiss_res or {"ok": "dismissed archived run"}
            elif (not isinstance(client, BridgeClient)) or ("not found" in d_err):
                # Backwards-compatible fallback when attached to a pre-api-2 bridge without /history/<rid>/dismiss
                history.dismiss_run(HOME, rid)
                out = {"ok": "dismissed archived run"}
    elif name == "stage_board":
        raw_cwd = _asked_cwd(args)
        work_cwd = _norm_cwd(raw_cwd) if raw_cwd else ""
        if not work_cwd:
            return {"content": [{"type": "text", "text": "cwd is required for stage_board"}], "isError": True}
        out = POOL.for_cwd(work_cwd).call("POST", "/claude/board_read", {"cwd": work_cwd})
    elif name in ("stage_post", "app_board_post"):
        raw_cwd = _asked_cwd(args)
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
        raw_cwd = _asked_cwd(args)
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
        raw_cwd = _asked_cwd(args)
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


def for_model(host: str, name: str, result: dict) -> dict:
    """What a model is given. Apps other than Antigravity draw no panel from these answers, and some hand
    `structuredContent` to the model beside the same thing in words: the run list would be paid for twice."""
    if host == "antigravity" or name.startswith("app_") or "structuredContent" not in result:
        return result
    return {k: v for k, v in result.items() if k != "structuredContent"}


def _dispatch_tool(mid, params: dict) -> None:
    if HOST != "antigravity" and str(params.get("name", "")).startswith("app_"):
        _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}})
        return
    try:
        res = handle_tool(
            str(params.get("name", "")),
            params.get("arguments") or {},
            _meta=params.get("_meta") if isinstance(params.get("_meta"), dict) else None,
        )
    except Exception as exc:
        res = {"content": [{"type": "text", "text": f"internal error: {exc}"}], "isError": True}
    _send({"jsonrpc": "2.0", "id": mid, "result": for_model(HOST, str(params.get("name", "")), res)})


def main() -> None:
    if os.environ.get("MODSTAGE_RUN_TOKEN"):
        # inside an agent ModStage started, whose own settings also list this server: give it the board tools, not
        # the ones that start more agents
        from . import mcp_stdio
        return mcp_stdio.main()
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
            method, mid = str(msg.get("method") or ""), msg.get("id")
            if method == "notifications/cancelled":
                continue
            if method == "initialize":
                version = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}, "resources": {}} if HOST == "antigravity" else {"tools": {}},
                    "serverInfo": {"name": "modstage", "version": __version__},
                    "instructions": "ModStage multi-agent mission control. Call open_modstage to show the live UI panel, or stage_start/stage_send/stage_status to coordinate Claude, Codex, Grok, Muse, Qoder, Hermes, OpenCode, and Antigravity.",
                }})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": offered_tools(HOST)}})
            elif method.startswith("resources/") and HOST != "antigravity" and mid is not None:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method {method} not found"}})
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
