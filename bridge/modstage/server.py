"""ModStage bridge: holds Codex / Muse / Grok sessions open and serves them on localhost.

Every request needs the header X-ModStage-Token with the contents of $MODSTAGE_HOME/token
(default ~/.modstage/token, mode 0600). That token only proves the caller is on this machine as this
user; agents run as the user and can read it. Ownership needs more: a Claude Code session registers
(POST /sessions) and gets a secret it keeps in memory and sends as X-ModStage-Session. Runs belong to
that secret, so an agent that reads the token file still cannot see, steer or approve its parent's runs.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import secrets
import signal
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, board_api, commands, hermes_gateway, history, idle, media, registry, settings, telemetry_service, ui_host, worker
from .board import all_boards, board_for
from .claims import BOARD
from .run import RUNS, Run
from .slm_mesh import MESH, bg

HOME = Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage"))
PORT = int(os.environ.get("MODSTAGE_PORT", "47321"))


def _adapter(run: Run):
    protocol = run.spec["protocol"]
    if protocol == "codex-app-server":
        from .codex import CodexAdapter
        return CodexAdapter(run)
    if protocol == "muse-msp":
        from .muse import MuseAdapter
        return MuseAdapter(run)
    if protocol == "stream-json":
        from .stream_json import StreamJsonAdapter
        return StreamJsonAdapter(run)
    if protocol == "muse-exec":
        from .muse_exec import MuseExecAdapter
        return MuseExecAdapter(run)
    if protocol == "cli-stream":
        from .cli_stream import CliStreamAdapter
        return CliStreamAdapter(run)
    from .acp import AcpAdapter
    return AcpAdapter(run)


def _token() -> str:
    path = HOME / "token"
    HOME.mkdir(parents=True, exist_ok=True)
    HOME.chmod(0o700)
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never readable by others, not even briefly
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(24))
    return path.read_text().strip()


def start_run(body: dict, owner: str) -> Run:
    agents = registry.load()
    engine = body.get("engine", "")
    if engine not in agents:
        raise ValueError(f"unknown agent '{engine}'. Plugged in: {', '.join(agents)}")
    spec = agents[engine]
    if not shutil.which(spec["command"][0]):
        raise ValueError(registry.not_installed(spec))
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is empty")
    if (command := commands.parse(prompt)) and (no := commands.refusal(command[0])):
        raise ValueError(no)
    cwd = os.path.realpath(os.path.expanduser(body.get("cwd") or os.getcwd()))  # one board per real folder
    if not os.path.isdir(cwd):
        raise ValueError(f"cwd {cwd} is not a folder")
    owns = body.get("owns") or []
    if not isinstance(owns, list) or not all(isinstance(o, str) for o in owns):
        raise ValueError("owns must be a list of file paths or glob patterns")
    setup = body.get("setup") or settings.load()["setup"]
    if setup not in worker.SETUPS:
        raise ValueError("setup must be worker or full")
    tools = body.get("tools") or []
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise ValueError("tools must be a list of MCP server names")
    if tools and spec.get("protocol") not in worker.TAKES_TOOLS:
        raise ValueError(f"{spec.get('name', engine)} always runs with its own MCP servers and takes no others: start it without tools")
    if (spec.get("vendor") if spec.get("studio") else engine) not in worker.ENGINES:
        setup = "full"  # the others have no light start yet
    registry.check_model(engine, body.get("model"))
    effort = str(body.get("effort") or "").strip()
    registry.check_effort(engine, body.get("model"), effort)
    surface = _owner_surface(owner)
    ohash = _owner_window_hash(owner)
    host_sid = str(body.get("host_session_id") or "") if surface == "antigravity" else ""
    run = Run(spec, prompt, cwd, body.get("model"), body.get("label"), body.get("autonomy") or settings.load()["autonomy"], owns,
              owner=owner, effort=effort, host_session_id=host_sid,
              owner_surface=surface, owner_hash=ohash, setup=setup, tools=tools)
    worker.tools(run)  # an unknown tool name is refused before anything starts
    run.start_images = files_from(body)
    RUNS[run.id] = run
    BOARD.register(run)
    run.add("you", prompt)
    if run.autonomy == "auto":
        run.add("status", "autonomous: approvals are answered automatically (claimed-file conflicts still ask you)")
    from .coordination import dropped_keys
    if gone := dropped_keys(run):
        run.add("status", f"on your {run.spec.get('name', engine)} plan: {', '.join(gone)} was not passed on, so nothing is billed to that key")
    _boot(run)
    return run


def _boot(run: Run) -> None:
    """Start the run's agent process in the background; failures land in the run's own log."""
    def boot():
        if getattr(run, "closed", False) or run.id not in RUNS:
            return
        try:
            hermes_gateway.remember(run)
            ad = _adapter(run)
            if getattr(run, "closed", False) or run.id not in RUNS:
                return
            run.adapter = ad
            ad.start()
            if getattr(run, "closed", False) or run.id not in RUNS:
                try:
                    ad.close()
                except Exception:
                    pass
                run.adapter = None
        except Exception as exc:  # shown in the panel and returned by status
            if not getattr(run, "closed", False):
                run.add("error", f"could not start {run.spec.get('name', run.engine)}: {exc}")
                run.set(status="error", error=str(exc), activity="failed to start")

    threading.Thread(target=boot, daemon=True).start()


ENDED = ("done", "error")


def _ended(run: Run) -> bool:
    """True when nothing is left to talk to: the run ended, or its agent process has exited
    (Antigravity stops its process to interrupt)."""
    if run.status in ENDED or run.parked:
        return True
    adapter = run.adapter
    if getattr(adapter, "reusable_between_turns", False) and not getattr(adapter, "closed", False):
        return False
    proc = getattr(adapter, "proc", None) or getattr(getattr(adapter, "rpc", None), "proc", None)
    return proc is not None and proc.poll() is not None


def revive(run: Run, text: str, echo: bool = True, files: list[dict] | None = None) -> str:
    """A message to a run whose agent process has ended starts a fresh process in the same folder,
    handed a recap of the run so far, so the conversation carries on instead of failing."""
    old = run.adapter
    run.adapter = None
    if old is not None:
        try:
            old.close()
        except Exception:
            pass
    pickup = run.pickup(text)  # taken before the message is echoed, so it is not in the recap twice
    run.resume_id = run.session_id if run.spec.get("protocol") == "codex-app-server" else None
    run.fallback_prompt = pickup if run.resume_id else ""
    run.prompt = text if run.resume_id else pickup
    run.parked = False
    run.start_images = list(files or [])
    if echo:
        run.add("you", text)
    how = "reopening its saved thread" if run.resume_id else "started it again with a recap of this run"
    run.add("status", f"the agent had stopped: {how}")
    run.set(status="starting", activity="restarting", error=None)
    BOARD.register(run)
    _boot(run)
    return f"the agent had stopped; restarted it ({'same thread' if run.resume_id else 'with a recap of this run'})"


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # the most a picture may weigh to travel inside a message
MAX_FILES = 20


def images_from(body: dict) -> list[dict]:
    """Validated images for a turn: [{path, media_type}]. Paths must be absolute image files."""
    raw = body.get("images") or []
    if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
        raise ValueError("images must be a list of absolute file paths")
    if len(raw) > 8:
        raise ValueError("at most 8 images per message")
    out = []
    for path in raw:
        full = os.path.realpath(os.path.expanduser(path))
        kind = IMAGE_TYPES.get(os.path.splitext(full)[1].lower())
        if not os.path.isabs(full) or not os.path.isfile(full):
            raise ValueError(f"image {path} is not an existing file (give an absolute path)")
        if not kind:
            raise ValueError(f"image {path} is not a png, jpg, gif or webp file")
        if os.path.getsize(full) > MAX_IMAGE_BYTES:
            raise ValueError(f"image {path} is larger than 10 MB")
        with open(full, "rb") as f:
            head = f.read(12)
        if not (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff") or head[:4] == b"GIF8"
                or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
            raise ValueError(f"image {path} is not a png, jpg, gif or webp image")
        out.append({"path": full, "media_type": kind, "inline": True})
    return out


def files_from(body: dict) -> list[dict]:
    """Everything handed over with a turn: `images`, plus `files` of any kind (video, sound, PDF, big pictures).
    An agent gets a picture inside the message when its CLI takes one, and any other file by its path."""
    out = images_from(body)
    raw = body.get("files") or []
    if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
        raise ValueError("files must be a list of absolute file paths")
    if len(raw) + len(out) > MAX_FILES:
        raise ValueError(f"at most {MAX_FILES} files per message")
    for path in raw:
        given = os.path.expanduser(path)
        full = os.path.realpath(given)
        if not os.path.isabs(given) or not os.path.isfile(full):
            raise ValueError(f"file {path} is not an existing file (give an absolute path)")
        try:
            out += images_from({"images": [full]})
        except ValueError:
            known = media.TYPES.get(os.path.splitext(full)[1].lower())
            out.append({"path": full, "media_type": known[1] if known else "file"})
    return out


def send_now(run: Run) -> str:
    """'Interrupt and send now': end the running turn so the queued messages run at once."""
    adapter = run.adapter
    if not run.queued:
        return "nothing is queued"
    if getattr(adapter, "restarts_to_interrupt", False):
        # this CLI stops its process to interrupt: carry the queued messages into the restart
        texts = adapter.queued_texts()
        adapter.interrupt()
        run.set(queued=0)
        return revive(run, "\n\n".join(texts), echo=False)
    return adapter.interrupt() + "; the queued message runs now"


def send_refusal(run: Run) -> str:
    return run.send_refusal()


# ---- sessions: the parent link ----

SESSIONS: dict[str, dict] = {}  # owner (sha256 of the session secret) -> {session, at}
MAX_SESSIONS = 512
_SESSIONS_LOCK = threading.Lock()


def owner_of(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


def _owner_surface(owner: str | None) -> str:
    """Server-derived surface for a registered session ('antigravity' or 'claude')."""
    if not owner:
        return "claude"
    rec = SESSIONS.get(owner) or {}
    if rec.get("surface") in ("antigravity", "claude"):
        return str(rec["surface"])
    sess_name = rec.get("session", "")
    return "antigravity" if str(sess_name).startswith("agy-") else "claude"


def _owner_window_hash(owner: str | None) -> str:
    """Stable per-window owner hash (survives bridge restarts when client sends its in-memory window_key)."""
    if not owner:
        return ""
    rec = SESSIONS.get(owner) or {}
    return str(rec.get("window_owner") or owner)


def register_session(session: str, window_key: str = "") -> str:
    """A parent session joins: returns a fresh secret. Registering again (a reload, a restarted bridge)
    gives a new secret and a new, empty live scope; knowing a session id never grants its runs."""
    session = str(session or "").strip()
    if not session:
        raise ValueError("session is required")
    secret = secrets.token_hex(32)
    owner = owner_of(secret)
    surface = "antigravity" if session.startswith("agy-") else "claude"
    wkey = str(window_key or "").strip()
    window_owner = owner_of(wkey) if (wkey and surface == "antigravity") else owner
    with _SESSIONS_LOCK:
        if len(SESSIONS) >= MAX_SESSIONS:  # forget the oldest scopes that own no run
            owned = {r.owner for r in list(RUNS.values())}
            for old in sorted((k for k in SESSIONS if k not in owned), key=lambda k: SESSIONS[k]["at"])[:64]:
                SESSIONS.pop(old, None)
        SESSIONS[owner] = {
            "session": session[:200],
            "surface": surface,
            "window_owner": window_owner,
            "at": time.time(),
        }
    return secret


def mine(owner: str | None):
    """Runs a scope may see: the ones it owns. None means in-process callers (tests), which see every run;
    over HTTP there is no such caller."""
    return [r for r in list(RUNS.values()) if owner is None or r.owner == owner]


def decide(run: Run, body: dict, owner: str | None = None) -> tuple[int, dict]:
    """Answer one pending approval. Only the session that owns the run may answer it."""
    if _not_yours(run, owner):
        return 403, {"error": "this run belongs to another Claude Code session; answer it there"}
    aid = str(body.get("approval_id", ""))
    if "answers" in body:
        ok = run.answer_question(aid, body["answers"], by=str(body.get("by") or ""))
        return (200, {"ok": ok}) if ok else (404, {"error": "no such pending question"})
    choice = str(body.get("choice", ""))
    if choice != "deny" and (run.pending.get(aid) or {}).get("questions"):
        return 400, {"error": "this is a question: send answers, or deny to skip it"}
    if choice not in ("allow", "allow_session", "deny"):
        return 400, {"error": "choice must be allow, allow_session or deny"}
    ok = run.decide(aid, choice, by=str(body.get("by") or ""))
    return (200, {"ok": ok}) if ok else (404, {"error": "no such pending approval"})


def close_run(run: Run) -> None:
    """End the agent and forget the run: its tab goes away and its claims are released."""
    run.closed = True
    adapter, run.adapter = run.adapter, None  # its exit callback now sees it is no longer the run's
    if adapter is not None:
        noted = idle.helpers(adapter, idle.table()) if idle.process_of(adapter) else {}
        try:
            adapter.close()
        except Exception:
            pass
        idle.end_leftovers(noted)
    hermes_gateway.release(run, list(RUNS.values()))
    if run.status not in ENDED:
        run.set(status="done", activity="closed")
    RUNS.pop(run.id, None)
    run.close_log()


MAX_BODY = 4 * 1024 * 1024  # images travel as paths, so no real request comes near this


def _same(given: str, expected: str) -> bool:
    return secrets.compare_digest(given.encode("utf-8", "replace"), expected.encode("utf-8", "replace"))


def _not_yours(run: Run, owner: str | None) -> bool:
    """True when a scope acts on a run it does not own. Ownerless runs belong to no scope. None is an
    in-process caller (tests)."""
    return owner is not None and run.owner != owner


class Handler(BaseHTTPRequestHandler):
    token = ""
    timeout = 60  # a client that stops sending mid-request does not hold a thread forever

    def log_message(self, *args):  # quiet
        pass

    def _reply(self, code: int, data) -> None:
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the panel gave up on a slow poll and hung up; nothing to deliver

    def _authorised(self) -> bool:
        if _same(self.headers.get("X-ModStage-Token", ""), self.token):
            return True
        self._reply(401, {"error": "bad or missing X-ModStage-Token"})
        return False

    def _caller(self, body: dict) -> Run | None:
        """The run making a board call: identified by its own per-run token only, so nothing else can act
        as a run on the board."""
        run_token = self.headers.get("X-ModStage-Run-Token", "")
        for run in list(RUNS.values()):
            if run_token and _same(run_token, run.board_token):
                return run
        self._reply(401, {"error": "a board call needs this run's own X-ModStage-Run-Token"})
        return None

    def _owner(self) -> str | None:
        """The calling session's scope from X-ModStage-Session. Replies 401 and returns None when it is
        missing or unknown (a restarted bridge forgets scopes: the mod registers again)."""
        secret = self.headers.get("X-ModStage-Session", "")
        owner = owner_of(secret) if secret else ""
        if not secret or owner not in SESSIONS:
            self._reply(401, {"error": "this call needs a registered Claude Code session (X-ModStage-Session); "
                                       "register with POST /sessions", "code": "session"})
            return None
        return owner

    def _own_run(self, rid: str, owner: str) -> Run | None:
        """The caller's own run, or a 404 that reads the same whether the run is someone else's or gone,
        so a session cannot even learn that another session's run exists."""
        run = RUNS.get(rid)
        if run is None or _not_yours(run, owner):
            self._reply(404, {"error": f"no run {rid} in this session"})
            return None
        return run

    def _known_token(self) -> bool:
        """Any valid token, checked before the body is read: an unauthenticated caller (a web page's simple
        POST) never makes the bridge read or parse anything."""
        if _same(self.headers.get("X-ModStage-Token", ""), self.token):
            return True
        run_token = self.headers.get("X-ModStage-Run-Token", "")
        return bool(run_token) and any(_same(run_token, r.board_token) for r in list(RUNS.values()))

    def do_GET(self):
        try:
            self._get()
        except (ValueError, TypeError) as exc:
            self._reply(400, {"error": str(exc)[:300]})
        except Exception as exc:
            self._reply(500, {"error": str(exc)[:300]})

    def do_POST(self):
        try:
            self._post()
        except (ValueError, TypeError) as exc:
            self._reply(400, {"error": str(exc)[:300]})
        except Exception as exc:
            self._reply(500, {"error": str(exc)[:300]})

    def _get(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return self._reply(200, {"ok": True, "service": "modstage"})  # unauthenticated: says nothing about anyone's runs
        if not self._authorised():
            return
        query = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        if parts == ["agents"]:
            return self._reply(200, {**registry.doctor(), "default_autonomy": settings.load()["autonomy"], "default_setup": settings.load()["setup"]})
        if parts == ["coordination"]:
            return self._reply(200, {
                "board": "on",
                "slm_mesh": MESH.state,
                "slm_mesh_note": MESH.reason,
                "api": 2,
                "version": __version__,
                "active_runs": len(list(RUNS.values())),
            })
        owner = self._owner()  # everything below is one session's own
        if owner is None:
            return
        if parts == ["runs"]:
            return self._reply(200, {"runs": [r.summary() for r in mine(owner)]})
        if parts == ["inbox"]:
            items = [item for r in mine(owner) for item in r.summary()["pending"]]
            return self._reply(200, {"pending": sorted(items, key=lambda i: i["asked_at"])})
        if parts == ["telemetry"]:
            ws = query.get("workspace", [""])[0]
            conv = query.get("conversation_id", [""])[0]
            cwd = query.get("cwd", [""])[0]
            snap = telemetry_service.build_snapshot(
                [r.summary() for r in mine(owner)],
                HOME,
                owner_surface=_owner_surface(owner),
                workspace=ws,
                conversation_id=conv,
                cwd=cwd,
                slm_state=MESH.state,
                slm_note=MESH.reason,
            )
            return self._reply(200, snap)
        if parts == ["telemetry", "detail"]:
            rid = query.get("run_id", [""])[0].strip()
            after = max(0, int(query.get("after", ["0"])[0]))
            ws = query.get("workspace", [""])[0]
            conv = query.get("conversation_id", [""])[0]
            if not rid:
                return self._reply(400, {"error": "run_id is required"})
            if rid in RUNS:
                run = self._own_run(rid, owner)
                if run is None:
                    return
                got = run.detail(after)
                run_obj = {k: v for k, v in got.items() if k != "new_events"}
                events = got.get("new_events") if isinstance(got.get("new_events"), list) else []
                return self._reply(200, {
                    "run": run_obj,
                    "events": events,
                    "partial": got.get("partial") or "",
                    "after": after,
                })
            detail = telemetry_service.read_detail(
                rid,
                HOME,
                owner_surface=_owner_surface(owner),
                after=after,
                workspace=ws,
                conversation_id=conv,
            )
            if detail is None:
                return self._reply(404, {"error": f"no telemetry detail for {rid}"})
            return self._reply(200, detail)
        if len(parts) >= 2 and parts[0] == "runs" and (run := self._own_run(parts[1], owner)):
            if len(parts) == 2:
                return self._reply(200, run.detail(int(query.get("after", ["0"])[0])))
            if parts[2] == "media" and len(parts) == 4:
                return self._media(run, parts[3])
            if parts[2] == "commands":
                return self._reply(200, {"commands": commands.listing(run, query.get("search", [""])[0])})
            if parts[2] == "wait":
                finished = run.wait(min(float(query.get("timeout", ["600"])[0]), 3600),
                                    through_approvals=query.get("until", [""])[0] == "turn_end")
                data = run.detail(int(query.get("after", ["0"])[0]))
                data["timed_out"] = not finished
                return self._reply(200, data)
        if not (len(parts) >= 2 and parts[0] == "runs"):
            self._reply(404, {"error": "not found"})

    def _media(self, run: Run, mid: str) -> None:
        """One media file of the caller's own run. Only files the run recorded: a path is never taken from the request."""
        item = run.media_item(mid)
        if not item or not os.path.isfile(item["path"]):
            return self._reply(404, {"error": "that file is gone"})
        media.serve(self, item)

    def _post(self):
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        if not self._known_token():
            return self._reply(401, {"error": "bad or missing token"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._reply(400, {"error": "bad Content-Length"})
        if length < 0 or length > MAX_BODY:
            return self._reply(413, {"error": f"body must be 0 to {MAX_BODY} bytes"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._reply(400, {"error": "body is not JSON"})
        if not isinstance(body, dict):
            return self._reply(400, {"error": "body must be a JSON object"})
        if parts == ["permission"]:
            # a headless CLI's permission request, from the ModStage MCP server it was started with. The run
            # token only lets a run ask about itself: the answer comes from the person, never from this caller.
            caller = self._caller(body)
            if caller is None:
                return
            ask = getattr(caller.adapter, "ask_permission", None)
            if ask is None:
                return self._reply(400, {"error": "this run does not take permission requests"})
            return self._reply(200, ask(body))
        if len(parts) == 2 and parts[0] == "board":
            caller = self._caller(body)
            if caller is None:
                return
            try:
                return self._reply(200, board_api.perform(parts[1], caller, body, wake))
            except ValueError as exc:
                return self._reply(400, {"error": str(exc)})
            except Exception as exc:
                return self._reply(500, {"error": str(exc)})
        if not self._authorised():
            return
        try:
            if parts == ["sessions"]:
                from .claude_peer import peer_id
                key = register_session(str(body.get("session") or ""), window_key=str(body.get("window_key") or ""))
                return self._reply(200, {"key": key, "peer": peer_id(owner_of(key))})
            if parts == ["agents", "refresh"]:
                registry.invalidate_doctor_cache()
                registry.refresh_models(force=True)
                return self._reply(200, {"ok": "asking each agent CLI for its models again"})
            owner = self._owner()  # everything below is one session's own
            if owner is None:
                return
            if len(parts) == 2 and parts[0] == "claude":
                from . import claude_peer
                if parts[1] == "edit_check":
                    return self._reply(200, {"held": claude_peer.edit_conflicts(owner, str(body.get("path") or ""))})
                return self._reply(200, claude_peer.perform(parts[1], body, wake, owner))
            if len(parts) == 3 and parts[0] == "history" and parts[2] == "dismiss":
                if _owner_surface(owner) != "antigravity":
                    return self._reply(403, {"error": "history dismiss is only available on the Antigravity surface"})
                rid = parts[1].strip()
                live = RUNS.get(rid)
                if live is not None and _not_yours(live, owner):
                    return self._reply(404, {"error": f"no run {rid} in this session"})
                meta = history.get_run_meta(HOME, rid)
                if not meta or meta.get("owner_surface") != "antigravity" or meta.get("dismissed"):
                    return self._reply(404, {"error": f"no archived run {rid}"})
                row_ohash = str(meta.get("owner_hash") or "")
                caller_ohash = _owner_window_hash(owner)
                if row_ohash:
                    if not caller_ohash or not _same(row_ohash, caller_ohash):
                        return self._reply(403, {"error": "only the owning ModStage window can dismiss this run"})
                else:
                    # Legacy rows created before owner_hash tracking: only block if still running under another live bridge
                    if meta.get("status") in ("starting", "running") and history._pid_alive(int(meta.get("bridge_pid") or 0)) and live is None:
                        return self._reply(403, {"error": "cannot dismiss an active run owned by another session"})
                history.dismiss_run(HOME, rid)
                return self._reply(200, {"ok": "dismissed archived run"})
            if parts == ["settings"]:
                return self._reply(200, settings.save(body))
            if parts == ["ui"]:
                url = ui_host.open_for(self.headers.get("X-ModStage-Session", ""), str(body.get("cwd") or ""),
                                       f"http://127.0.0.1:{PORT}")
                return self._reply(200, {"url": url})
            if parts == ["runs"]:
                files_from(body)  # refuse a bad path before starting anything
                return self._reply(200, start_run(body, owner).summary())
            if len(parts) == 3 and parts[0] == "runs" and (run := self._own_run(parts[1], owner)):
                if parts[2] == "close":
                    close_run(run)
                    return self._reply(200, {"ok": "closed"})
                if parts[2] == "autonomy":
                    if body.get("autonomy") not in ("ask", "auto"):
                        return self._reply(400, {"error": "autonomy must be ask or auto"})
                    run.go_auto(body["autonomy"] == "auto", by=str(body.get("by") or ""))
                    return self._reply(200, {"ok": f"this run is on {run.autonomy}"})
                if parts[2] == "decide":
                    return self._reply(*decide(run, body, owner))
                with run.gate:
                    text = str(body.get("text", "")).strip()
                    if parts[2] == "send" and not text:
                        return self._reply(400, {"error": "message is empty"})
                    if parts[2] == "send" and (refusal := send_refusal(run)):
                        return self._reply(409, {"error": refusal})
                    command = commands.parse(text) if parts[2] == "send" else None
                    if command and (no := commands.refusal(command[0])):
                        return self._reply(400, {"error": no})
                    if parts[2] == "send" and _ended(run):
                        return self._reply(200, {"ok": revive(run, text, files=files_from(body))})
                    if run.parked and parts[2] in ("jump", "interrupt"):
                        return self._reply(200, {"ok": "nothing running: this agent is resting"})
                    if run.adapter is None:
                        return self._reply(409, {"error": "the agent is still starting; try again in a moment"})
                    if parts[2] == "send":
                        pics = files_from(body)
                        ok = run_command(run, command, text, pics) if command else (
                            run.adapter.send(with_digest(run, text), images=pics) if pics else run.adapter.send(with_digest(run, text)))
                        if body.get("now") and run.queued:
                            ok += "; " + send_now(run)
                        return self._reply(200, {"ok": ok})
                    if parts[2] == "jump":
                        return self._reply(200, {"ok": send_now(run)})
                    if parts[2] == "interrupt":
                        if run.status not in ("starting", "running"):
                            return self._reply(200, {"ok": "nothing to interrupt: the run is not working"})
                        return self._reply(200, {"ok": run.adapter.interrupt()})
            elif len(parts) == 3 and parts[0] == "runs":
                return  # _own_run replied
            self._reply(404, {"error": "not found"})
        except ValueError as exc:
            self._reply(400, {"error": str(exc)})
        except Exception as exc:
            self._reply(500, {"error": str(exc)})


def run_command(run: Run, command: tuple[str, str], text: str, files: list[dict]) -> str:
    """A slash command: through the adapter's own call for it, else as typed (nothing may stand before the slash)."""
    native = getattr(run.adapter, "command", None)
    if native is None:
        return run.adapter.send(text, images=files) if files else run.adapter.send(text)
    return native(*command, files)


def with_digest(run: Run, text: str) -> str:
    """Prepend unread messages from other agents to a new turn's text."""
    digest = board_for(run.cwd).digest(run.id, run.owner)
    return f"{digest}\n{text}" if digest else text


def wake(run: Run) -> None:
    """Start a turn for an idle run that received a message meant to wake it."""
    said = "You have new messages from other agents above. Act on them if they concern your task."
    try:
        with run.gate:
            if run.parked:
                revive(run, with_digest(run, said), echo=False)
            else:
                run.adapter.send(with_digest(run, said))
    except Exception as exc:
        run.add("warning", f"could not wake this run: {exc}")


def _renew_working() -> None:
    """Renew the leases of runs that are working right now. An idle, interrupted or finished run is NOT renewed:
    its leases lapse, which is what lets another run take the file and makes the write-time fence meaningful."""
    for run in list(RUNS.values()):
        if run.status in ("starting", "running"):
            try:
                board_for(run.cwd).renew(run.id)
                board_for(run.cwd).heartbeat(run.id, "working")
                bg(MESH.heartbeat, run)
            except Exception:
                pass


def _keeper() -> None:
    """Every 30 s: renew leases of working runs, heartbeat them, and sweep old board rows."""
    import time
    while True:
        time.sleep(30)
        _renew_working()
        tick = getattr(_keeper, "tick", 0) + 1
        _keeper.tick = tick
        if MESH.state == "unavailable" and tick % 10 == 0:  # retry SLM every 5 minutes
            MESH.enable()
        for board in all_boards():
            try:
                board.sweep()
                board.write_state()
            except Exception:
                pass


def stop_all_runs() -> int:
    """End every run's agent process (a restart or a plain kill must not leave agent CLIs running with no bridge)."""
    def close(run: Run) -> int:
        try:
            close_run(run)
            return 1
        except Exception:
            return 0

    runs = list(RUNS.values())
    if not runs:
        return 0
    # all at once: one after another, a few slow CLIs kept the port taken and the next bridge could not start
    with ThreadPoolExecutor(max_workers=len(runs)) as pool:
        return sum(pool.map(close, runs))


def _on_term(_signum, _frame) -> None:
    stop_all_runs()
    ui_host.stop_all()
    os._exit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, _on_term)
    history.mark_orphans_done(HOME)
    threading.Thread(target=_keeper, daemon=True).start()
    threading.Thread(target=idle.watch, args=(lambda: list(RUNS.values()), lambda: settings.load()["idle_close_min"]),
                     daemon=True).start()
    threading.Thread(target=MESH.enable, daemon=True).start()
    registry.prefetch_models()
    Handler.token = _token()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    HOME.mkdir(parents=True, exist_ok=True)
    (HOME / "bridge.pid").write_text(str(os.getpid()))
    print(f"modstage bridge on 127.0.0.1:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
