"""Local browser UI server for ModStage (`modstage-cli ui`).

Serves the exact same single-file ModStage panel used by Google Antigravity,
using a one-time launch link (`/?k=...`) exchanged for an HttpOnly SameSite=Strict
cookie on 127.0.0.1, plus a 0600 `ui.json` attach file for `modstage-cli watch`.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
import threading
import urllib.parse
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import mcp_app

MAX_BODY = 1_048_576
ALLOWED_WEB_TOOLS = frozenset({
    "app_state",
    "app_start",
    "app_send",
    "app_upload",
    "app_media",
    "app_commands",
    "app_settings",
    "app_autonomy",
    "app_interrupt",
    "app_decide",
    "app_close",
    "app_board_post",
    "app_telemetry",
    "app_refresh_agents",
    "app_restart_bridge",
})
ALLOWED_ATTACH_TOOLS = frozenset({
    "app_state",
    "app_telemetry",
})


def _same_bytes(a: str, b: str) -> bool:
    return bool(a) and bool(b) and secrets.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))


def _ui_json_path() -> Path:
    return Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage")) / "ui.json"


def _write_ui_json(path: Path, port: int, secret: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"port": port, "secret": secret, "pid": os.getpid()}, fh)


def serve_ui(port: int = 0, open_browser: bool = True, cwd: str | None = None, _ready=None, hosted: bool = False) -> int:
    """`hosted`: started by the bridge for one session (ui_host). Then each line on stdin asks for a new one-time link,
    printed on stdout, and the server ends when stdin closes."""
    boot_secret = secrets.token_urlsafe(24)
    cookie_secret = secrets.token_hex(24)
    attach_secret = secrets.token_hex(24)
    boot_lock = threading.Lock()
    links = {boot_secret}  # one-time links not used yet

    html_raw = mcp_app.panel_html()
    boot_tag = '<script>window.__MODSTAGE_WEB__={mode:"cookie"};</script>'
    page = html_raw.replace("<head>", f"<head>\n{boot_tag}", 1)
    if cwd:
        mcp_app.POOL.for_cwd(cwd).ensure_session()

    server_ref: dict[str, int] = {"port": port}

    def cookie_name() -> str:  # browsers share cookies between ports, and two sessions may have a panel each
        return f"modstage_web_{server_ref['port']}"

    class UiHandler(BaseHTTPRequestHandler):
        timeout = 15

        def log_message(self, fmt: str, *args) -> None:
            return

        def _valid_host(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            p = server_ref["port"]
            return host in (f"127.0.0.1:{p}", f"localhost:{p}")

        def _valid_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip().lower()
            if not origin:
                return False
            p = server_ref["port"]
            return origin in (f"http://127.0.0.1:{p}", f"http://localhost:{p}")

        def _has_valid_cookie(self) -> bool:
            raw_cookie = self.headers.get("Cookie") or ""
            if not raw_cookie:
                return False
            c = SimpleCookie()
            try:
                c.load(raw_cookie)
            except Exception:
                return False
            m = c.get(cookie_name())
            return _same_bytes(m.value if m else "", cookie_secret)

        def do_GET(self) -> None:
            if not self._valid_host():
                self._json(403, {"error": "forbidden host"})
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                qs = urllib.parse.parse_qs(parsed.query)
                k = (qs.get("k") or [""])[0]
                if "k" in qs:
                    with boot_lock:
                        ok = next((link for link in links if _same_bytes(k, link)), None)
                        links.discard(ok)
                    if not ok:
                        self._json(401, {"error": "invalid or expired launch token"})
                        return
                    self.send_response(303)
                    self.send_header("Location", "/")
                    self.send_header("Set-Cookie", f"{cookie_name()}={cookie_secret}; HttpOnly; SameSite=Strict; Path=/")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if not self._has_valid_cookie():
                    self._json(401, {"error": "unauthorized: open the one-time launch URL printed by modstage-cli ui"})
                    return

                body = page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; media-src 'self' data:; frame-ancestors 'none'",
                )
                self.end_headers()
                self.wfile.write(body)
                return
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "media":
                if not self._has_valid_cookie():
                    self._json(401, {"error": "unauthorized"})
                    return
                self._media(urllib.parse.unquote(parts[1]), urllib.parse.unquote(parts[2]))
                return
            self.send_response(404)
            self.end_headers()

        def _media(self, run_id: str, media_id: str) -> None:
            """Pass one media file of a run on from the bridge, byte ranges included (video seeking needs them)."""
            try:
                with mcp_app.POOL.for_run(run_id).open_media(run_id, media_id, self.headers.get("Range") or "") as res:
                    self.send_response(res.status)
                    for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                        if res.headers.get(name):
                            self.send_header(name, res.headers[name])
                    self.send_header("Cache-Control", "private, no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    shutil.copyfileobj(res, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                return  # a player that seeks drops the old request
            except (OSError, RuntimeError):
                self._json(502, {"error": "the ModStage bridge did not answer"})

        def do_POST(self) -> None:
            if not self._valid_host():
                self._json(403, {"error": "forbidden host"})
                return
            attach_hdr = self.headers.get("X-ModStage-UI-Attach") or ""
            is_attach = _same_bytes(attach_hdr, attach_secret)
            if not is_attach:
                if not self._valid_origin():
                    self._json(403, {"error": "forbidden origin"})
                    return
                if not self._has_valid_cookie():
                    self._json(401, {"error": "unauthorized"})
                    return

            path = urllib.parse.urlparse(self.path).path
            if not path.startswith("/api/"):
                self._json(404, {"error": "not found"})
                return
            tool = urllib.parse.unquote(path[len("/api/"):])
            if tool not in ALLOWED_WEB_TOOLS:
                self._json(403, {"error": f"tool {tool} is not allowed via web UI"})
                return
            if is_attach and tool not in ALLOWED_ATTACH_TOOLS:
                self._json(403, {"error": f"tool {tool} is read-only over UI attach; use direct bridge session"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._json(400, {"error": "invalid content-length"})
                return
            if length < 0 or length > MAX_BODY:
                self._json(413, {"error": "payload too large"})
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                args = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid json"})
                return
            if not isinstance(args, dict):
                self._json(400, {"error": "json object required"})
                return
            if cwd and "cwd" not in args and "workspace" not in args:
                args["cwd"] = cwd
            surface = "tui_ro" if is_attach else "web"
            try:
                res = mcp_app.handle_tool(tool, args, _trusted_surface=surface)
            except Exception:
                self._json(500, {"error": "internal server error"})
                return
            if is_attach and isinstance(res.get("structuredContent"), dict):
                res = {**res, "structuredContent": mcp_app._strip_approval_ids(res["structuredContent"])}
            payload = res.get("structuredContent") or {"error": (res.get("content") or [{}])[0].get("text", "")} if res.get("isError") else (res.get("structuredContent") or {"text": (res.get("content") or [{}])[0].get("text", "")})
            self._json(400 if res.get("isError") else 200, payload)

        def _json(self, code: int, data: dict) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", port), UiHandler)
    actual_port = server.server_address[1]
    server_ref["port"] = actual_port
    ui_json = None if hosted else _ui_json_path()
    if ui_json:
        _write_ui_json(ui_json, actual_port, attach_secret)
    url = f"http://127.0.0.1:{actual_port}/?k={urllib.parse.quote(boot_secret)}"
    if hosted:
        print(url, flush=True)

        def more_links() -> None:
            for line in sys.stdin:
                link = secrets.token_urlsafe(24)
                with boot_lock:
                    links.add(link)
                asked = json.loads(line).get("cwd")
                if asked:
                    mcp_app.POOL.track_cwd(asked)
                print(f"http://127.0.0.1:{actual_port}/?k={urllib.parse.quote(link)}", flush=True)
            os._exit(0)  # the bridge is gone

        threading.Thread(target=more_links, daemon=True).start()
    else:
        print(f"ModStage UI live at {url} (Ctrl+C to stop)", flush=True)
    if _ready is not None:
        _ready(server, actual_port, boot_secret)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if ui_json:
                ui_json.unlink(missing_ok=True)
        except OSError:
            pass
        server.server_close()
    return 0


def serve_hosted() -> int:
    """Started by the bridge: the first line on stdin says whose session this panel shows."""
    first = json.loads(sys.stdin.readline())
    mcp_app.POOL = mcp_app.SessionPool(first["bridge_url"], host="claude", session_key=first["session_key"])
    return serve_ui(open_browser=False, cwd=first.get("cwd") or None, hosted=True)


if __name__ == "__main__":
    sys.exit(serve_hosted())
