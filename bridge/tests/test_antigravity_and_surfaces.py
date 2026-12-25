"""Tests for ModStage v0.1.0 extensions: Claude/Qoder registry, CliStreamAdapter, MCP App SessionPool/Telemetry, Web UI, TUI, and CLI."""

from __future__ import annotations

import curses
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import sqlite3
from modstage import antigravity_telemetry, cli, cli_stream, mcp_app, registry, run, server, tui, web_ui  # noqa: E402


class FakeClient:
    def __init__(self, label: str = "proj"):
        self.label = label
        self.peer = "agy-peer-1"
        self.calls: list[tuple[str, str, dict | None]] = []

    def ensure_session(self) -> None:
        return None

    def call(self, method: str, path: str, body: dict | None = None, retry: bool = True, timeout: float = 30.0) -> dict:
        self.calls.append((method, path, body))
        if path == "/agents":
            return {"agents": [{"id": "codex", "name": "Codex", "installed": True}]}
        if path == "/runs" and method == "GET":
            return {"runs": [
                {
                    "id": "r1", "engine": "codex", "name": "Codex", "color": "#4C9BFF",
                    "model": "gpt-6.1-terra", "cwd": "/tmp/a", "status": "idle", "activity": "idle", "elapsed_s": 4.2,
                    "usage": {"input": 100300, "cached": 62200, "output": 285, "reasoning": 9, "context_used": 71800, "context_window": 475000, "cost_usd": 0.0},
                },
                {
                    "id": "r2", "engine": "claude", "name": "Claude", "color": "#F28B6E",
                    "model": "claude-haiku-5-5", "cwd": "/tmp/b", "status": "idle", "activity": "idle", "elapsed_s": 3.1,
                    "usage": {"input": 15000, "cached": 14000, "output": 120, "reasoning": 0, "context_used": 15120, "context_window": 200000, "cost_usd": 0.0125},
                },
            ]}
        if path == "/runs" and method == "POST":
            return {"id": "r3", "engine": body.get("engine"), "error": None}
        if path == "/inbox":
            return {"pending": [{"id": "a1", "run_id": "r1", "engine": "codex", "kind": "command", "title": "ls -la"}]}
        if path == "/coordination":
            return {"board": "on", "slm_mesh": "connected", "slm_mesh_note": "ok"}
        if path.startswith("/runs/r1?after="):
            # Real bridge run.detail(after) flat shape: events is int, new_events is list[dict]
            return {
                "id": "r1", "engine": "codex", "cwd": "/tmp/a", "status": "idle",
                "events": 1, "partial": "", "final_text": "done r1",
                "new_events": [{"seq": 1, "kind": "tool", "text": "ls"}],
            }
        if path.startswith("/runs/"):
            return {"id": "r1", "status": "idle", "ok": "done", "error": None}
        if path.startswith("/claude/"):
            return {"agents": [], "claims": [], "open": [], "log": []}
        return {}


class FakeProc:
    def __init__(self, lines: list[str], returncode: int = 0, stderr_lines: list[str] | None = None):
        self.stdout = io.StringIO("\n".join(lines) + ("\n" if lines else ""))
        self.stderr = io.StringIO("\n".join(stderr_lines or ["warn"]) + "\n")
        self._rc = returncode
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if not self.terminated else self._rc

    def wait(self, timeout=None):
        self.terminated = True
        return self._rc

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class Ep4ExtensionTests(unittest.TestCase):
    def test_builtin_includes_claude_and_qoder_without_deprecated_gemini(self):
        agents = registry.load()
        for aid in ("claude", "qoder"):
            self.assertIn(aid, agents)
        self.assertNotIn("gemini", agents)
        self.assertIn("max", agents["claude"]["efforts"])
        listing = registry._listing("claude")
        ids = [m["id"] for m in listing["models"]]
        for alias in ("sonnet", "opus", "haiku"):
            self.assertIn(alias, ids)
        self.assertEqual(registry._configured_default("qoder", [{"id": "Efficient"}]), "Efficient")

        with tempfile.TemporaryDirectory() as fake_home:
            (Path(fake_home) / ".claude.json").write_text(json.dumps({
                "additionalModelOptionsCache": [{"value": "claude-future-9[1m]", "label": "Future", "description": "Future 9 · Next"}]
            }), encoding="utf-8")
            (Path(fake_home) / ".claude").mkdir()
            (Path(fake_home) / ".claude" / "settings.json").write_text(json.dumps({"model": "opus"}), encoding="utf-8")
            with mock.patch("pathlib.Path.home", return_value=Path(fake_home)):
                models, default = registry._claude_catalog()
                self.assertIn("claude-future-9[1m]", [m["id"] for m in models])
                self.assertEqual(default, "opus")
                self.assertTrue(all(isinstance(x, int) and x > 0 for x in registry._source_stamp("claude")))

    def test_doctor_cache_and_auth_status(self):
        registry.invalidate_doctor_cache()
        ok_claude = mock.Mock(stdout=json.dumps({"loggedIn": True, "planTier": "max_5x"}), stderr="")
        with mock.patch("subprocess.run", return_value=ok_claude):
            logged, hint, cmd = registry._auth_status("claude", "/usr/bin/claude")
            self.assertTrue(logged)
            self.assertIn("max_5x", hint)
            self.assertEqual(cmd, "claude auth login")
        bad_qoder = mock.Mock(stdout="Not logged in\n", stderr="")
        with mock.patch("subprocess.run", return_value=bad_qoder):
            logged, hint, cmd = registry._auth_status("qoder", "/usr/bin/qodercli")
            self.assertFalse(logged)
            self.assertEqual(cmd, "qodercli login")
        with mock.patch("shutil.which", return_value=None):
            d1 = registry.doctor(force=True)
            d2 = registry.doctor(force=False)
            self.assertEqual(d1, d2)

    def test_qoder_model_parser(self):
        models, default = registry.parse_models("qoder_lines", "MODEL\nEfficient\nFlagship\n")
        self.assertEqual([m["id"] for m in models], ["Efficient", "Flagship"])
        self.assertEqual(default, "")

    def test_qoder_keeps_the_users_own_mcp_servers(self):
        old_dir = run.RUNS_DIR
        try:
            with tempfile.TemporaryDirectory() as tmp:
                run.RUNS_DIR = Path(tmp)
                for autonomy in ("ask", "auto"):
                    r = run.Run(registry.load()["qoder"], "say hi", tmp, None, None, autonomy=autonomy)
                    ad = cli_stream.CliStreamAdapter(r)
                    cmd = ad._build_cmd("hi")
                    self.assertNotIn("--strict-mcp-config", cmd)
                    cfg = json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text())
                    self.assertEqual(list(cfg["mcpServers"]), ["modstage"])
                    ad.close()
        finally:
            run.RUNS_DIR = old_dir

    def test_cli_stream_events_accounting_security_and_lifecycle(self):
        old_dir = run.RUNS_DIR
        try:
            with tempfile.TemporaryDirectory() as tmp:
                run.RUNS_DIR = Path(tmp)
                r = run.Run(registry.load()["claude"], "say hi", tmp, "sonnet", None, autonomy="ask", effort="medium")
                ad = cli_stream.CliStreamAdapter(r)
                cmd = ad._build_cmd("-leading-dash")
                self.assertIn("--permission-mode", cmd)
                self.assertIn("--strict-mcp-config", cmd)
                self.assertEqual(cmd[-2:], ["--", "-leading-dash"])
                cfg_file = cmd[cmd.index("--mcp-config") + 1]
                self.assertTrue(os.path.isfile(cfg_file))
                self.assertEqual(os.stat(cfg_file).st_mode & 0o777, 0o600)

                ad.session_id = "s-init"
                r.autonomy = "auto"
                cmd2 = ad._build_cmd("next")
                self.assertIn("--resume", cmd2)
                self.assertIn("--dangerously-skip-permissions", cmd2)

                pic = [{"path": "/tmp/a.png", "media_type": "image/png", "inline": True}]
                self.assertIn("/tmp/a.png (image/png)", ad._build_cmd("look", pic)[-1])  # claude opens it by its path
                q = run.Run(registry.load()["qoder"], "say hi", tmp, None, None)
                qcmd = cli_stream.CliStreamAdapter(q)._build_cmd("look", pic)
                self.assertEqual(qcmd[qcmd.index("--attachment") + 1], "/tmp/a.png")  # qoder has a flag for it
                self.assertEqual(qcmd[-1], "look")

                # Turn 1: inclusive input (2 + 77500 + 1000 = 78502) + modelUsage.contextWindow
                ndjson_t1 = [
                    "",
                    "not-json",
                    json.dumps({"type": "system", "subtype": "init", "session_id": "sess-1", "model": "sonnet"}),
                    json.dumps({"type": "assistant", "message": {
                        "id": "m1",
                        "content": [
                            {"type": "thinking", "thinking": "checking"},
                            {"type": "text", "text": "Working"},
                            {"type": "tool_use", "id": "t1", "name": "NotebookEdit", "input": {"notebook_path": "nb.ipynb"}},
                        ],
                        "usage": {"input_tokens": 2, "cache_creation_input_tokens": 77500, "cache_read_input_tokens": 1000, "output_tokens": 10},
                    }}),
                    json.dumps({"type": "user", "message": {
                        "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "ok"}]}],
                    }}),
                    json.dumps({"type": "result", "subtype": "success", "result": "Done 1", "total_cost_usd": 0.31,
                                "permission_denials": [{"tool": "Bash"}],
                                "modelUsage": {"claude-sonnet": {"contextWindow": 1000000}},
                                "usage": {"input_tokens": 2, "cache_creation_input_tokens": 77500, "cache_read_input_tokens": 1000, "output_tokens": 10}}),
                ]
                fp = FakeProc(ndjson_t1, 0)
                with mock.patch("subprocess.Popen", return_value=fp), mock.patch("threading.Thread"):
                    r.adapter = ad
                    ad.start()
                    ad._read(fp)
                    ad._drain_err(fp)
                self.assertEqual(r.usage["input"], 78502)
                self.assertEqual(r.usage["cached"], 1000)
                self.assertEqual(r.usage["context_window"], 1000000)
                self.assertEqual(r.usage["cost_usd"], 0.31)
                self.assertIn("blocked", r.blocked)

                # Turn 2 (--resume): cumulative totals must ADD, not overwrite Turn 1
                ndjson_t2 = [
                    json.dumps({"type": "result", "subtype": "success", "result": "Done 2", "total_cost_usd": 0.05,
                                "usage": {"input_tokens": 3, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 78500, "output_tokens": 5}}),
                ]
                fp2 = FakeProc(ndjson_t2, 0)
                with mock.patch("subprocess.Popen", return_value=fp2), mock.patch("threading.Thread"):
                    ad.send("continue")
                    ad._read(fp2)
                self.assertEqual(r.usage["input"], 78502 + 78503)
                self.assertEqual(r.usage["cached"], 79500)
                self.assertEqual(r.usage["cost_usd"], 0.36)

                # Popen failure resets in_flight cleanly
                with mock.patch("subprocess.Popen", side_effect=OSError("missing bin")):
                    ad._launch("fail")
                self.assertFalse(ad.in_flight)
                self.assertEqual(r.status, "error")

                # Cancelled + queued follow-up in _read
                ad.cancelling = True
                ad.held = [("follow-up", None)]
                with mock.patch.object(ad, "_launch") as m_launch2:
                    ad._read(FakeProc([], 0))
                    m_launch2.assert_called_once_with("follow-up", None)

                # Non-zero exit without result includes stderr tail
                fp_err = FakeProc([], 1, stderr_lines=["auth expired"])
                ad._drain_err(fp_err)
                ad._read(fp_err)
                self.assertIn("auth expired", r.error)

                # Clean exit without result flushes partial message
                r.status = "running"
                fp_ok = FakeProc([json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "partial text"}]}})], 0)
                ad._read(fp_ok)
                self.assertEqual(r.final_text, "partial text")

                # Error result event
                ad._event({"type": "result", "subtype": "error_during_execution", "is_error": True, "errors": ["bad"]})
                self.assertEqual(r.error, "bad")

                # Queue + interrupt + close unlinks temp mcp config
                with mock.patch.object(ad, "_launch") as m_launch:
                    self.assertEqual(ad.interrupt(), "nothing running")
                    ad.in_flight = True
                    ad.proc = FakeProc([], 0)
                    self.assertIn("queued", ad.send("queued msg"))
                    self.assertEqual(ad.interrupt(), "stopped")
                    ad.in_flight = False
                    ad.send("now msg")
                    m_launch.assert_called_once_with("now msg", None)
                    ad.proc = FakeProc([], 0)
                    ad.close()
                self.assertFalse(os.path.exists(cfg_file))
                r._log.close()
        finally:
            run.RUNS_DIR = old_dir

    def test_bridge_client_session_and_safe_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_home = mcp_app.HOME
            mcp_app.HOME = Path(tmp)
            (Path(tmp) / "token").write_text("tok-123\n", encoding="utf-8")
            try:
                bc = mcp_app.BridgeClient("http://127.0.0.1:47321", label="proj")
                resp_ok = mock.MagicMock()
                resp_ok.__enter__.return_value = resp_ok
                resp_ok.status = 200
                resp_ok.read.return_value = json.dumps({"ok": True, "service": "modstage", "key": "sec-1", "peer": "p-1"}).encode()
                with mock.patch("urllib.request.urlopen", return_value=resp_ok):
                    bc.ensure_session()
                    self.assertEqual(bc.secret, "sec-1")
                    out = bc.call("POST", "/runs", {"engine": "codex"})
                    self.assertEqual(out["key"], "sec-1")

                # 401 retry + OSError recovery on GET only (POST does not replay)
                err_401 = urllib.error.HTTPError("http://x", 401, "unauth", {}, io.BytesIO(b'{"error":"expired"}'))
                with mock.patch.object(bc, "ensure_bridge"), \
                     mock.patch("urllib.request.urlopen", side_effect=[err_401, resp_ok, resp_ok]):
                    out = bc.call("GET", "/runs")
                    self.assertEqual(out["key"], "sec-1")

                with mock.patch.object(bc, "ensure_bridge"), \
                     mock.patch("urllib.request.urlopen", side_effect=[OSError("down"), resp_ok, OSError("still down")]):
                    out = bc.call("GET", "/runs")
                    self.assertIn("unreachable", out["error"])

                bc.secret = "sec-keep"
                with mock.patch.object(bc, "ensure_bridge"), \
                     mock.patch("urllib.request.urlopen", side_effect=OSError("lost post")):
                    out = bc.call("POST", "/runs", {"engine": "codex"})
                    self.assertIn("unreachable", out["error"])

                # TimeoutError must NOT wipe self.secret
                bc.secret = "sec-keep"
                with mock.patch.object(bc, "ensure_bridge"), \
                     mock.patch("urllib.request.urlopen", side_effect=TimeoutError("slow")):
                    out = bc.call("GET", "/runs/x/wait", timeout=1.0)
                    self.assertIn("timed out", out["error"])
                    self.assertEqual(bc.secret, "sec-keep")

                bc2 = mcp_app.BridgeClient("http://127.0.0.1:47321", label="b2")
                with mock.patch.object(bc2, "_probe_health", side_effect=["down", "ok"]), \
                     mock.patch("subprocess.Popen") as m_popen:
                    bc2.ensure_bridge()
                    m_popen.assert_called_once()
            finally:
                mcp_app.HOME = old_home

    def test_session_pool_no_home_leak_workspace_scope_and_cache_math(self):
        pool = mcp_app.SessionPool()
        # default_cwd(None) from plugin or home must NOT add $HOME to sessions_summary
        with mock.patch("os.getcwd", return_value=str(Path.home())):
            self.assertEqual(pool.default_cwd(None), "")
            self.assertEqual(pool.sessions_summary(), [])

        pool.track_cwd("/tmp/dir_a")
        pool.remember_run("r_a", "/tmp/dir_a")
        pool.remember_run("r_b", "/tmp/dir_b")
        self.assertEqual(len(pool.sessions_summary()), 2)

        fake = FakeClient()
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as gcfg:
            (Path(tmp) / "GEMINI.md").write_text("# Rules\nBe strict.\n", encoding="utf-8")
            (Path(tmp) / ".agents" / "rules").mkdir(parents=True)
            (Path(tmp) / ".agents" / "rules" / "r.md").write_text("Rule\n", encoding="utf-8")
            (Path(gcfg) / "mcp_config.json").write_text(json.dumps({"mcpServers": {"modstage": {}, "slm": {}}}), encoding="utf-8")
            (Path(gcfg) / "plugins" / "modstage").mkdir(parents=True)
            (Path(gcfg) / "skills" / "demo").mkdir(parents=True)
            old_gcfg = mcp_app.GEMINI_CFG
            mcp_app.GEMINI_CFG = Path(gcfg)
            try:
                with mock.patch.object(mcp_app.POOL, "for_cwd", return_value=fake), \
                     mock.patch.object(mcp_app.POOL, "for_run", return_value=fake), \
                     mock.patch.object(mcp_app.POOL, "sessions_summary", return_value=[{"cwd": tmp, "label": "tmp", "peer": "p1"}]):
                    # stage_decide MUST be refused for model safety
                    self.assertNotIn("stage_decide", [t["name"] for t in mcp_app._tools()])
                    dec_refused = mcp_app.handle_tool("stage_decide", {"run_id": "r1", "approval_id": "a1", "choice": "allow"})
                    self.assertTrue(dec_refused["isError"])
                    # app_decide without nonce MUST be refused; with live nonce succeeds
                    self.assertTrue(mcp_app.handle_tool("app_decide", {"run_id": "r1", "approval_id": "a1", "choice": "allow"})["isError"])
                    nonce = mcp_app.mint_ui_nonce()
                    self.assertFalse(mcp_app.handle_tool("app_decide", {"run_id": "r1", "approval_id": "a1", "choice": "allow", "_nonce": nonce})["isError"])

                    # Real flat detail schema adaptation
                    st_all = mcp_app.build_state(cwd=tmp, run_id="r1", after_seq=0)
                    self.assertEqual(st_all["detail"]["run"]["id"], "r1")
                    self.assertEqual(len(st_all["detail"]["events"]), 1)
                    # Codex inclusive: 62200 / 100300 + Claude 14000 / 15000 = 76200 / 115300 = 66.1%
                    self.assertEqual(st_all["telemetry"]["aggregate"]["cache_hit_pct"], 66.1)
                    self.assertEqual(st_all["telemetry"]["slm"]["state"], "connected")

                    # Workspace scoping filters telemetry + spend + inbox cleanly
                    st_a = mcp_app.build_state(cwd=tmp, workspace="/tmp/a")
                    self.assertEqual(st_a["telemetry"]["scope"]["run_count"], 1)
                    self.assertEqual(st_a["telemetry"]["aggregate"]["cache_hit_pct"], 62.0)
                    self.assertEqual(st_a["telemetry"]["aggregate"]["cost_usd"], 0.0)
                    self.assertEqual(len(st_a["scoped_inbox"]), 1)

                    st_b = mcp_app.build_state(cwd=tmp, workspace="/tmp/b")
                    self.assertEqual(st_b["telemetry"]["scope"]["run_count"], 1)
                    self.assertEqual(st_b["telemetry"]["aggregate"]["cost_usd"], 0.0125)
                    self.assertEqual(len(st_b["scoped_inbox"]), 0)

                    for tname, args in [
                        ("open_modstage", {"cwd": tmp}),
                        ("app_state", {"cwd": tmp, "run_id": "r1", "after_seq": 0}),
                        ("app_telemetry", {"cwd": tmp, "workspace": "/tmp/a"}),
                        ("app_refresh_agents", {}),
                        ("stage_agents", {}),
                        ("stage_start", {"engine": "codex", "prompt": "hi", "cwd": tmp}),
                        ("stage_status", {"run_id": "r1"}),
                        ("stage_status", {}),
                        ("stage_wait", {"run_id": "r1", "timeout_s": 5}),
                        ("stage_send", {"run_id": "r1", "text": "ping", "now": True}),
                        ("stage_interrupt", {"run_id": "r1"}),
                        ("stage_close", {"run_id": "r1"}),
                        ("stage_board", {"cwd": tmp}),
                        ("stage_post", {"cwd": tmp, "to": "all", "kind": "request", "wake": True, "body": "sync"}),
                        ("app_board_post", {"cwd": tmp, "body": "wake all", "_nonce": nonce}),
                        ("stage_claim", {"cwd": tmp, "paths": ["a.py"], "ttl_s": 60, "reason": "edit"}),
                        ("stage_release", {"cwd": tmp, "claim_id": "all"}),
                    ]:
                        res = mcp_app.handle_tool(tname, args)
                        self.assertFalse(res["isError"], f"{tname} returned unexpected error: {res}")
                    self.assertTrue(mcp_app.handle_tool("unknown_tool", {})["isError"])
                    # Missing cwd refused on stage_start/stage_board/stage_post/stage_claim/stage_release
                    with mock.patch.object(mcp_app.POOL, "default_cwd", return_value=""), \
                         mock.patch("os.getcwd", return_value=str(Path.home())), \
                         mock.patch("modstage.mcp_app._norm_cwd", return_value=""):
                        for need_cwd in ("stage_start", "stage_board", "stage_post", "stage_claim", "stage_release"):
                            self.assertTrue(mcp_app.handle_tool(need_cwd, {"engine": "codex", "prompt": "hi", "body": "b", "paths": ["a"]})["isError"])
                    # _dispatch_tool catches internal exceptions cleanly
                    with mock.patch.object(mcp_app, "handle_tool", side_effect=RuntimeError("boom")), \
                         mock.patch.object(mcp_app, "_send") as m_send:
                        mcp_app._dispatch_tool(42, {"name": "stage_agents"})
                        self.assertTrue(m_send.call_args[0][0]["result"]["isError"])
            finally:
                mcp_app.GEMINI_CFG = old_gcfg

    def test_mcp_app_jsonrpc_stdio_loop(self):
        reqs = "\n".join([
            "",
            "bad-json",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": mcp_app.APP_URI}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "ui://nope"}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "unknown"}}),
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 8, "method": "nope"}),
        ]) + "\n"
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(reqs)), mock.patch("sys.stdout", out):
            mcp_app.main()
        err_out = io.StringIO()
        req_read = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": mcp_app.APP_URI}}) + "\n"
        with mock.patch("sys.stdin", io.StringIO(req_read)), mock.patch("sys.stdout", err_out), \
             mock.patch.object(mcp_app, "panel_html", side_effect=OSError("missing")):
            mcp_app.main()
        self.assertIn("error", json.loads(err_out.getvalue().strip()))
        lines = [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]
        self.assertEqual(len(lines), 8)
        by_id = {ln["id"]: ln for ln in lines}
        self.assertEqual(by_id[1]["result"]["capabilities"], {"tools": {}, "resources": {}})
        self.assertEqual(by_id[4]["result"]["contents"][0]["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("error", by_id[5])
        self.assertTrue(by_id[6]["result"]["isError"])
        self.assertIn("error", by_id[8])

    def test_web_ui_security_host_origin_csp_and_tools(self):
        fake = FakeClient()
        with mock.patch.object(mcp_app.POOL, "for_cwd", return_value=fake), \
             mock.patch.object(mcp_app.POOL, "for_run", return_value=fake):
            server_holder: list = []
            orig_init = web_ui.ThreadingHTTPServer.__init__

            def capture_init(self_srv, addr, handler_cls):
                orig_init(self_srv, addr, handler_cls)
                server_holder.append(self_srv)

            boot_holder: list[str] = []
            with mock.patch.object(web_ui.ThreadingHTTPServer, "__init__", capture_init):
                t = threading.Thread(
                    target=web_ui.serve_ui,
                    kwargs={"port": 0, "open_browser": False, "cwd": "/tmp", "_ready": lambda _s, _p, b: boot_holder.append(b)},
                    daemon=True,
                )
                t.start()
                deadline = time.time() + 3.0
                while (not server_holder or not boot_holder) and time.time() < deadline:
                    time.sleep(0.02)
                srv = server_holder[0]
                port = srv.server_address[1]
                boot_secret = boot_holder[0]
                origin = f"http://127.0.0.1:{port}"
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)

                # Foreign Host rejected (DNS rebinding guard)
                conn.request("GET", "/", headers={"Host": "evil.example:80"})
                r_host = conn.getresponse()
                r_host.read()
                self.assertEqual(r_host.status, 403)

                conn.request("GET", "/")
                r_unauth = conn.getresponse()
                r_unauth.read()
                self.assertEqual(r_unauth.status, 401)

                # ui.json attach secret must NEVER work as a browser session cookie (P1-1 separation)
                ui_data = json.loads((Path(web_ui._ui_json_path())).read_text(encoding="utf-8"))
                conn.request("GET", "/", headers={"Cookie": f"modstage_web={ui_data['secret']}"})
                r_bad_cookie = conn.getresponse()
                r_bad_cookie.read()
                self.assertEqual(r_bad_cookie.status, 401)

                # Exchange one-time ?k= for real HttpOnly cookie
                conn.request("GET", f"/?k={boot_secret}")
                r_boot = conn.getresponse()
                r_boot.read()
                self.assertEqual(r_boot.status, 303)
                cookie_hdr = (r_boot.getheader("Set-Cookie") or "").split(";", 1)[0]

                conn.request("GET", "/", headers={"Cookie": cookie_hdr})
                r1 = conn.getresponse()
                body = r1.read().decode("utf-8")
                self.assertEqual(r1.status, 200)
                self.assertIn("frame-ancestors 'none'", r1.getheader("Content-Security-Policy") or "")
                self.assertIn('"cookie"', body)

                conn.request("GET", "/missing", headers={"Cookie": cookie_hdr})
                r_miss = conn.getresponse()
                r_miss.read()
                self.assertEqual(r_miss.status, 404)

                # Foreign Origin rejected on POST
                conn.request("POST", "/api/app_state", body=b"{}", headers={"Origin": "https://evil.example", "Cookie": cookie_hdr})
                r_org = conn.getresponse()
                r_org.read()
                self.assertEqual(r_org.status, 403)

                # Bad cookie rejected
                conn.request("POST", "/api/app_state", body=b"{}", headers={"Origin": origin, "Cookie": "modstage_web=wrong"})
                r_tok = conn.getresponse()
                r_tok.read()
                self.assertEqual(r_tok.status, 401)

                # Non-app_* tool rejected
                conn.request("POST", "/api/stage_start", body=b"{}", headers={"Origin": origin, "Cookie": cookie_hdr})
                r_tool = conn.getresponse()
                r_tool.read()
                self.assertEqual(r_tool.status, 403)

                # Bad Content-Length / oversized rejected cleanly
                conn.putrequest("POST", "/api/app_state")
                conn.putheader("Origin", origin)
                conn.putheader("Cookie", cookie_hdr)
                conn.putheader("Content-Length", str(web_ui.MAX_BODY + 1))
                conn.endheaders()
                r_big = conn.getresponse()
                r_big.read()
                self.assertEqual(r_big.status, 413)

                # Invalid Content-Length, invalid JSON, non-dict JSON, and internal error 500
                conn.putrequest("POST", "/api/app_state")
                conn.putheader("Origin", origin)
                conn.putheader("Cookie", cookie_hdr)
                conn.putheader("Content-Length", "not-int")
                conn.endheaders()
                r_cl = conn.getresponse(); r_cl.read(); self.assertEqual(r_cl.status, 400)

                conn.request("POST", "/api/app_state", body=b"{bad", headers={"Origin": origin, "Cookie": cookie_hdr})
                r_badj = conn.getresponse(); r_badj.read(); self.assertEqual(r_badj.status, 400)

                conn.request("POST", "/api/app_state", body=b"[]", headers={"Origin": origin, "Cookie": cookie_hdr})
                r_arr = conn.getresponse(); r_arr.read(); self.assertEqual(r_arr.status, 400)

                with mock.patch.object(mcp_app, "handle_tool", side_effect=RuntimeError("boom")):
                    conn.request("POST", "/api/app_state", body=b"{}", headers={"Origin": origin, "Cookie": cookie_hdr})
                    r_500 = conn.getresponse(); r_500.read(); self.assertEqual(r_500.status, 500)

                # Valid POST works
                conn.request("POST", "/api/app_state", body=b"{}", headers={"Origin": origin, "Cookie": cookie_hdr})
                r2 = conn.getresponse()
                r2.read()
                self.assertEqual(r2.status, 200)
                conn.close()
                srv.shutdown()
                t.join(timeout=2)

    def test_tui_interactive_and_cli_dispatch(self):
        fake = FakeClient()
        with mock.patch.object(mcp_app.POOL, "for_cwd", return_value=fake), \
             mock.patch.object(mcp_app.POOL, "for_run", return_value=fake):
            snap = tui.render_snapshot("/tmp")
            self.assertIn("ModStage", snap)
            self.assertIn("codex", snap)

            # Interactive TUI loop with mocked curses (including error paths)
            fake_scr = mock.MagicMock()
            fake_scr.getmaxyx.return_value = (24, 80)
            fake_scr.getch.side_effect = [9, ord("a"), ord("d"), ord("i"), ord("m"), ord("q")]
            fake_scr.getstr.return_value = b"hello run"
            with mock.patch("curses.wrapper", side_effect=lambda fn: fn(fake_scr)), \
                 mock.patch("curses.curs_set"), mock.patch("curses.echo"), mock.patch("curses.noecho"):
                self.assertEqual(tui.run_tui(cwd="/tmp", once=False), 0)
            self.assertEqual(tui._tool_err({"isError": True, "content": [{"text": "nope"}]}), "nope")
            self.assertEqual(tui._tool_err({"isError": False}), "")
            fake_scr.getstr.side_effect = curses.error("resize")
            with mock.patch("curses.curs_set"), mock.patch("curses.echo"), mock.patch("curses.noecho"):
                self.assertEqual(tui._prompt_line(fake_scr, "Msg: "), "")
            fake_scr_err = mock.MagicMock()
            fake_scr_err.getmaxyx.return_value = (12, 40)
            fake_scr_err.getch.side_effect = [ord("q")]
            with mock.patch.object(mcp_app, "build_state", side_effect=RuntimeError("down")), \
                 mock.patch("curses.wrapper", side_effect=lambda fn: fn(fake_scr_err)), \
                 mock.patch("curses.curs_set"):
                self.assertEqual(tui.run_tui(cwd="/tmp", once=False), 0)

            # cli.py dispatch & bad --port / --ttl validation
            with mock.patch("modstage.tui.run_tui", return_value=0) as m_tui:
                self.assertEqual(cli.main(["watch", "--once"]), 0)
                m_tui.assert_called_once()
            with mock.patch("modstage.web_ui.serve_ui", return_value=0) as m_ui:
                self.assertEqual(cli.main(["ui", "--no-open", "--port", "48000"]), 0)
                m_ui.assert_called_once()
            self.assertEqual(cli.main(["help"]), 0)
            self.assertEqual(cli.main(["ui", "--port", "not-a-num"]), 2)
            self.assertEqual(cli.main(["ui", "--port", "99999"]), 2)
            with mock.patch.object(cli, "TOKEN", "tok"):
                self.assertEqual(cli.main(["claim", "--ttl", "bad", "a.py"]), 2)
                self.assertEqual(cli.main(["unknowncmd"]), 2)

    def test_server_ended_keeps_idle_cli_stream_reusable(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = run.RUNS_DIR
            run.RUNS_DIR = Path(tmp)
            try:
                r = run.Run(registry.load()["claude"], "hi", tmp, "sonnet", None)
                ad = cli_stream.CliStreamAdapter(r)
                r.adapter = ad
                ad.proc = FakeProc([], 0)
                ad.proc.terminated = True
                r.status = "idle"
                self.assertFalse(server._ended(r))
                ad.close()
                self.assertTrue(server._ended(r))
                r._log.close()
            finally:
                run.RUNS_DIR = old_dir

    def test_antigravity_host_telemetry_reader_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            agy_dir = Path(tmp)
            old_dir = antigravity_telemetry.AGY_DATA_DIR
            antigravity_telemetry.AGY_DATA_DIR = agy_dir
            antigravity_telemetry._TRANSCRIPT_CACHE.clear()
            try:
                # Missing DB returns available=False cleanly
                miss = antigravity_telemetry.collect_host_telemetry()
                self.assertFalse(miss["available"])

                # Build synthetic conversation_summaries.db + transcript.jsonl
                ws_root = os.path.realpath(tmp)
                sub_ws = os.path.join(ws_root, "modstage")
                os.makedirs(sub_ws, exist_ok=True)
                cid = "conv-12345678"
                db = agy_dir / "conversation_summaries.db"
                con = sqlite3.connect(str(db))
                con.execute(
                    "CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, step_count INT, last_modified_time TEXT, workspace_uris TEXT, parent_conversation_id TEXT)"
                )
                con.execute(
                    "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                    (cid, "Primary Session", 42, "2026-12-07T05:40:00Z", json.dumps([f"file://{ws_root}"]), ""),
                )
                con.execute(
                    "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                    ("conv-older-99", "Older Session", 30, "2026-12-07T04:40:00Z", json.dumps([f"file://{ws_root}"]), ""),
                )
                con.execute(
                    "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                    ("child-1", "", 5, "2026-12-07T05:30:00Z", json.dumps([f"file://{ws_root}"]), cid),
                )
                con.commit()
                con.close()

                tpath = agy_dir / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
                tpath.parent.mkdir(parents=True, exist_ok=True)
                tpath.write_text("\n".join([
                    "",
                    "bad-json",
                    json.dumps({"step_index": 0, "type": "USER_INPUT"}),
                    json.dumps({"step_index": 1, "model": "gemini-4-hydrogen-medium", "input_tokens": 2000, "cache_read_tokens": 18000, "output_tokens": 500, "created_at": "2026-12-07T05:35:00Z"}),
                    json.dumps({"step_index": 2, "model": "gemini-4-neon-high", "input_tokens": 3000, "cache_read_tokens": 297000, "output_tokens": 1000, "created_at": "2026-12-07T05:40:00Z"}),
                ]) + "\n", encoding="utf-8")

                tpath2 = agy_dir / "brain" / "conv-older-99" / ".system_generated" / "logs" / "transcript.jsonl"
                tpath2.parent.mkdir(parents=True, exist_ok=True)
                tpath2.write_text(json.dumps({"step_index": 1, "model": "gemini-4-neon-medium", "input_tokens": 1000, "cache_read_tokens": 9000, "output_tokens": 200}) + "\n", encoding="utf-8")

                # All workspaces + enclosing workspace match + cache hit
                res = antigravity_telemetry.collect_host_telemetry(sub_ws)
                self.assertTrue(res["available"])
                self.assertEqual(res["short_id"], "conv-123")
                self.assertEqual(res["subagents"], 1)
                self.assertEqual(res["last_model"], "gemini-4-neon-high")
                self.assertEqual(res["context_window"], 512_000)
                self.assertEqual(res["context_used"], 301_000)
                self.assertEqual(res["last_cache_hit_pct"], 99.0)
                self.assertEqual(res["totals"]["total_in"], 320_000)
                self.assertEqual(res["session_cache_hit_pct"], 98.4)
                self.assertEqual(len(res["per_model"]), 2)
                self.assertEqual(len(res["recent_sessions"]), 2)
                self.assertIn(ws_root, [w["cwd"] for w in res["workspaces"]])

                # Explicit conversation_id switches cleanly to older chat in same workspace
                res_old = antigravity_telemetry.collect_host_telemetry(sub_ws, conversation_id="conv-older-99")
                self.assertEqual(res_old["conversation_id"], "conv-older-99")
                self.assertEqual(res_old["title"], "Older Session")
                self.assertEqual(res_old["last_model"], "gemini-4-neon-medium")

                # Cached second call returns identical dict
                res2 = antigravity_telemetry.collect_host_telemetry("")
                self.assertEqual(res2["totals"], res["totals"])

                # Unmatched workspace returns available=False
                unmatched = antigravity_telemetry.collect_host_telemetry("/tmp/nonexistent-ws-xyz")
                self.assertFalse(unmatched["available"])
            finally:
                antigravity_telemetry.AGY_DATA_DIR = old_dir
                antigravity_telemetry._TRANSCRIPT_CACHE.clear()

    def test_hierarchical_workspace_session_scoping(self):
        with tempfile.TemporaryDirectory() as tmp:
            agy_dir = Path(tmp) / "agy"
            agy_dir.mkdir()
            ws1 = os.path.realpath(str(Path(tmp) / "ws1"))
            ws2 = os.path.realpath(str(Path(tmp) / "ws2"))
            os.makedirs(ws1)
            os.makedirs(ws2)

            old_agy = antigravity_telemetry.AGY_DATA_DIR
            antigravity_telemetry.AGY_DATA_DIR = agy_dir
            antigravity_telemetry._TRANSCRIPT_CACHE.clear()
            try:
                db = agy_dir / "conversation_summaries.db"
                con = sqlite3.connect(str(db))
                con.execute(
                    "CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, step_count INT, last_modified_time TEXT, workspace_uris TEXT, parent_conversation_id TEXT)"
                )
                con.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                            ("sess-a1", "Session A1", 10, "2026-12-07T06:00:00Z", json.dumps([f"file://{ws1}"]), ""))
                con.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                            ("sess-a2", "Session A2", 8, "2026-12-07T05:00:00Z", json.dumps([f"file://{ws1}"]), ""))
                con.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                            ("sess-b1", "Session B1", 4, "2026-12-07T04:00:00Z", json.dumps([f"file://{ws2}"]), ""))
                con.commit()
                con.close()

                self.assertEqual(antigravity_telemetry.active_conversation_id(ws1), "sess-a1")
                self.assertEqual(antigravity_telemetry.active_conversation_id(ws2), "sess-b1")

                runs_data = [
                    {"id": "r-a1", "engine": "codex", "name": "Codex", "cwd": ws1, "host_session_id": "sess-a1",
                     "status": "idle", "usage": {"input": 100, "cached": 50, "output": 20, "reasoning": 0, "cost_usd": 0.01}},
                    {"id": "r-a2", "engine": "claude", "name": "Claude", "cwd": ws1, "host_session_id": "sess-a2",
                     "status": "idle", "usage": {"input": 200, "cached": 100, "output": 40, "reasoning": 0, "cost_usd": 0.02}},
                    {"id": "r-cli", "engine": "muse", "name": "Muse", "cwd": ws1, "host_session_id": "",
                     "status": "done", "usage": {"input": 50, "cached": 0, "output": 10, "reasoning": 0, "cost_usd": None}},
                    {"id": "r-b1", "engine": "grok", "name": "Grok", "cwd": ws2, "host_session_id": "sess-b1",
                     "status": "running", "usage": {"input": 10, "cached": 0, "output": 5, "reasoning": 0, "cost_usd": None}},
                ]
                inbox_data = [
                    {"id": "p1", "run_id": "r-a1", "engine": "codex", "kind": "bash", "title": "ls"},
                    {"id": "p2", "run_id": "r-a2", "engine": "claude", "kind": "edit", "title": "x.py"},
                ]

                class _FakeClient:
                    peer = "antigravity:test"

                    def call(self, method, path, body=None, **_kw):
                        if path == "/agents":
                            return {"agents": []}
                        if path == "/runs" and method == "POST":
                            return {"id": "started-1", **body}
                        if path == "/runs":
                            return {"runs": runs_data}
                        if path == "/inbox":
                            return {"pending": inbox_data}
                        if path == "/coordination":
                            return {"slm_mesh": "local"}
                        if path == "/claude/board_read":
                            return {"agents": [], "claims": [], "open": [], "log": []}
                        if path.startswith("/runs/"):
                            rid = path.split("/runs/")[1].split("?")[0]
                            found = next((r for r in runs_data if r["id"] == rid), {})
                            return {**found, "new_events": [{"seq": 1, "kind": "you", "text": "hi"}]}
                        if path == "/runs" and method == "POST":
                            return {"id": "started-1", **body}
                        return {}

                fake_client = _FakeClient()
                with mock.patch.object(mcp_app.POOL, "for_cwd", return_value=fake_client), \
                     mock.patch.object(mcp_app.POOL, "for_run", return_value=fake_client):
                    # Auto mode for ws1: active sess-a1 + untagged CLI run r-cli, excludes r-a2 & r-b1
                    st_auto = mcp_app.build_state(cwd=ws1, workspace=ws1, conversation_id="")
                    self.assertEqual([r["id"] for r in st_auto["scoped_runs"]], ["r-a1", "r-cli"])
                    self.assertEqual([p["id"] for p in st_auto["scoped_inbox"]], ["p1"])
                    self.assertEqual(st_auto["telemetry"]["scope"]["session_mode"], "auto")
                    self.assertEqual(st_auto["telemetry"]["scope"]["workspace_run_count"], 3)
                    rs_map = {r["id"]: r["child_runs"] for r in st_auto["telemetry"]["host_session"]["recent_sessions"]}
                    self.assertEqual(rs_map["sess-a1"], 1)
                    self.assertEqual(rs_map["sess-a2"], 1)

                    # Pinned sess-a2: only r-a2 and p2
                    st_pin = mcp_app.build_state(cwd=ws1, workspace=ws1, conversation_id="sess-a2")
                    self.assertEqual([r["id"] for r in st_pin["scoped_runs"]], ["r-a2"])
                    self.assertEqual([p["id"] for p in st_pin["scoped_inbox"]], ["p2"])
                    self.assertEqual(st_pin["telemetry"]["scope"]["session_mode"], "pinned")

                    # __all__ mode: all 3 ws1 runs
                    st_all = mcp_app.build_state(cwd=ws1, workspace=ws1, conversation_id="__all__")
                    self.assertEqual([r["id"] for r in st_all["scoped_runs"]], ["r-a1", "r-a2", "r-cli"])
                    self.assertEqual(st_all["telemetry"]["scope"]["session_mode"], "all")

                    # app_telemetry respects pinned session
                    tel_res = mcp_app.handle_tool("app_telemetry", {"workspace": ws1, "conversation_id": "sess-a2"})
                    self.assertEqual(tel_res["structuredContent"]["scope"]["run_count"], 1)

                    # app_start auto-attaches active_conversation_id when omitted
                    started = mcp_app.handle_tool("app_start", {"engine": "codex", "prompt": "hi", "cwd": ws1, "_nonce": mcp_app.mint_ui_nonce()})
                    self.assertEqual(started["structuredContent"]["host_session_id"], "sess-a1")
            finally:
                antigravity_telemetry.AGY_DATA_DIR = old_agy
                antigravity_telemetry._TRANSCRIPT_CACHE.clear()

    def test_tui_loop_interactive_and_error_branches(self):
        from modstage import tui

        class _FakeScr:
            def __init__(self, keys):
                self._keys = list(keys)
                self.lines = []

            def nodelay(self, _v):
                pass

            def timeout(self, _v):
                pass

            def erase(self):
                pass

            def refresh(self):
                pass

            def getmaxyx(self):
                return (24, 100)

            def addnstr(self, y, x, text, n, attr=0):
                self.lines.append((y, x, text[:n]))

            def getstr(self, _y, _x, _n):
                return b"y"

            def getch(self):
                return self._keys.pop(0) if self._keys else ord("q")

        fake_state = {
            "runs": [
                {"id": "r1", "engine": "codex", "status": "running", "activity": "thinking", "elapsed_s": 1.2},
                {"id": "r2", "engine": "claude", "status": "idle", "activity": "idle", "elapsed_s": 2.4},
            ],
            "inbox": [{"id": "a1", "run_id": "r1", "engine": "codex", "title": "Allow bash?"}],
            "detail": {"run": {"id": "r1"}, "events": [{"kind": "you", "text": "hi"}, {"kind": "message", "text": "ok"}]},
        }
        scr = _FakeScr([ord("a"), ord("d"), ord("i"), ord("m"), ord("q")])
        with mock.patch("curses.wrapper", side_effect=lambda fn: fn(scr)), \
             mock.patch("curses.curs_set"), mock.patch("curses.echo"), mock.patch("curses.noecho"), \
             mock.patch("modstage.tui._fetch_state", return_value=fake_state), \
             mock.patch("modstage.tui._call_action", return_value={"isError": False, "content": [{"text": "ok"}]}) as htool:
            rc = tui.run_tui(cwd="/tmp", once=False)
        self.assertEqual(rc, 0)
        called_tools = [(c.args[0], c.args[1]) for c in htool.call_args_list]
        self.assertIn(("app_decide", {"run_id": "r1", "approval_id": "a1", "choice": "allow"}), called_tools)
        self.assertIn(("app_decide", {"run_id": "r1", "approval_id": "a1", "choice": "deny"}), called_tools)
        self.assertIn(("app_interrupt", {"run_id": "r1"}), called_tools)
        self.assertIn(("app_send", {"run_id": "r1", "text": "y"}), called_tools)

        # Error branch coverage
        scr_err = _FakeScr([ord("q")])
        with mock.patch("curses.wrapper", side_effect=lambda fn: fn(scr_err)), \
             mock.patch("curses.curs_set", side_effect=curses.error("no curs")), \
             mock.patch("modstage.mcp_app.build_state", side_effect=RuntimeError("bridge down")):
            self.assertEqual(tui.run_tui(cwd="/tmp", once=False), 0)
        self.assertEqual(tui._tool_err({"isError": True, "content": [{"text": "boom"}]}), "boom")
        tui._safe_addnstr(scr, 0, 0, "x", 0)
        with mock.patch.object(scr, "addnstr", side_effect=curses.error("oob")):
            tui._safe_addnstr(scr, 0, 0, "x", 5)

    def test_registry_doctor_cache_and_auth_branches(self):
        from modstage import registry
        registry.invalidate_doctor_cache()
        fake_agents = {
            "codex": {"id": "codex", "name": "Codex", "command": ["codex"], "protocol": "codex"},
            "claude": {"id": "claude", "name": "Claude", "command": ["claude"], "protocol": "cli-stream"},
            "qoder": {"id": "qoder", "name": "Qoder", "command": ["qodercli"], "protocol": "cli-stream"},
        }

        def _fake_sub(cmd, **_kw):
            m = mock.Mock()
            if cmd[1:] == ["--version"]:
                m.stdout, m.stderr = "1.2.3\n", ""
            elif cmd[1:] == ["auth", "status"]:
                m.stdout, m.stderr = json.dumps({"loggedIn": True, "planTier": "max"}), ""
            elif cmd[1:] == ["status"]:
                m.stdout, m.stderr = "Email: v@example.com\nUser Type: Pro\n", ""
            else:
                m.stdout, m.stderr = "", ""
            return m

        with mock.patch.object(registry, "load", return_value=fake_agents), \
             mock.patch("shutil.which", side_effect=lambda b: f"/usr/bin/{b}") as which_mock, \
             mock.patch("subprocess.run", side_effect=_fake_sub) as sub_mock, \
             mock.patch.object(registry, "_listing", return_value={"models": [{"id": "m1", "label": "m1"}], "default_model": "m1", "efforts": [], "default_effort": ""}), \
             mock.patch.object(registry, "refresh_models"):
            doc1 = registry.doctor()
            calls_after_first = sub_mock.call_count
            self.assertGreater(calls_after_first, 0)
            self.assertEqual(len(doc1["agents"]), 3)
            self.assertTrue(doc1["agents"][0]["installed"])
            self.assertTrue(doc1["agents"][1]["logged_in"])
            self.assertTrue(doc1["agents"][2]["logged_in"])
            doc2 = registry.doctor()
            self.assertIs(doc1, doc2)
            self.assertEqual(sub_mock.call_count, calls_after_first)
            # TTL expiry forces recompute
            registry._DOCTOR_CACHE["ts"] = 0.0
            doc3 = registry.doctor()
            self.assertGreater(sub_mock.call_count, calls_after_first)
            self.assertGreater(which_mock.call_count, 0)

        # Auth not-logged-in and error branches
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=json.dumps({"loggedIn": False}), stderr="")):
            self.assertEqual(registry._auth_status("claude", "/bin/claude")[0], False)
        with mock.patch("subprocess.run", side_effect=OSError("fail")):
            self.assertIsNone(registry._auth_status("claude", "/bin/claude")[0])
            self.assertIsNone(registry._auth_status("qoder", "/bin/qodercli")[0])
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout="not logged in", stderr="")):
            self.assertEqual(registry._auth_status("qoder", "/bin/qodercli")[0], False)
        self.assertEqual(registry._auth_status("claude", None), (None, "", ""))

        # parse_models branches
        qm, _ = registry.parse_models("qoder_lines", "MODEL\nqoder-1\nqoder-2\n")
        self.assertEqual([x["id"] for x in qm], ["qoder-1", "qoder-2"])
        bm, bd = registry.parse_models("bullets", "* g1 (default)\n- g2\n")
        self.assertEqual(bd, "g1")
        tm, _ = registry.parse_models("tabbed", "m1\tModel One\n")
        self.assertEqual(tm[0]["label"], "Model One")
        with mock.patch.object(registry, "_fetch_models") as fm:
            registry._models["codex"] = {"models": [{"id": "gpt-5", "label": "gpt-5"}], "default_model": "gpt-5", "fetched_at": 9999999999.0, "stamp": ()}
            registry.check_model("codex", "gpt-5")
            with self.assertRaises(ValueError):
                registry.check_model("codex", "missing-model")
            self.assertTrue(fm.called)
        with mock.patch.object(registry, "_background_fetch") as bf, \
             mock.patch("shutil.which", return_value="/bin/codex"):
            registry.prefetch_models()
            self.assertTrue(bf.called)
        with mock.patch("shutil.which", return_value="/bin/qodercli"), \
             mock.patch("subprocess.run", return_value=mock.Mock(stdout="MODEL\nqoder-1\n", stderr="")), \
             mock.patch.object(registry, "_store") as st:
            registry._fetch_models("qoder")
            self.assertTrue(st.called)
        registry.invalidate_doctor_cache()

    def test_round2_audit_hardening(self):
        # 1. Malformed transcript lines and explicit missing conversation_id
        with tempfile.TemporaryDirectory() as tmp:
            agy_dir = Path(tmp)
            old_agy = antigravity_telemetry.AGY_DATA_DIR
            antigravity_telemetry.AGY_DATA_DIR = agy_dir
            antigravity_telemetry._TRANSCRIPT_CACHE.clear()
            try:
                ws = os.path.realpath(tmp)
                db = agy_dir / "conversation_summaries.db"
                con = sqlite3.connect(str(db))
                con.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, step_count INT, last_modified_time TEXT, workspace_uris TEXT, parent_conversation_id TEXT)")
                con.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                            ("c-1", "One", 2, "2026-12-07T06:00:00Z", json.dumps([f"file://{ws}"]), ""))
                con.commit()
                con.close()

                tp = agy_dir / "brain" / "c-1" / ".system_generated" / "logs" / "transcript.jsonl"
                tp.parent.mkdir(parents=True, exist_ok=True)
                tp.write_text("\n".join([
                    json.dumps([1, 2, 3]),
                    json.dumps({"model": "gemini-4-neon-high", "input_tokens": "bad", "cache_read_tokens": 100, "output_tokens": 10}),
                ]) + "\n", encoding="utf-8")

                ok = antigravity_telemetry.collect_host_telemetry(ws, conversation_id="c-1")
                self.assertTrue(ok["available"])
                self.assertEqual(ok["totals"]["cache_read"], 100)

                miss = antigravity_telemetry.collect_host_telemetry(ws, conversation_id="does-not-exist")
                self.assertFalse(miss["available"])
            finally:
                antigravity_telemetry.AGY_DATA_DIR = old_agy
                antigravity_telemetry._TRANSCRIPT_CACHE.clear()

        # 2. stream_json inclusive input = fresh + cached
        from modstage import stream_json
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = run.RUNS_DIR
            run.RUNS_DIR = Path(tmp)
            try:
                r = run.Run({"id": "antigravity", "name": "Antigravity", "command": ["agy"]}, "hi", tmp, None, None)
                ad = stream_json.StreamJsonAdapter(r)
                ad._event({"event": "step_update", "step_update": {
                    "step_type": "agent_response", "state": "DONE",
                    "usage": {"input_tokens": 2000, "cache_read_tokens": 18000, "output_tokens": 500},
                }})
                self.assertEqual(r.usage["input"], 20000)
                self.assertEqual(r.usage["cached"], 18000)
                self.assertEqual(r.usage["context_used"], 20500)
                r._log.close()
            finally:
                run.RUNS_DIR = old_dir

        # 3. close_run marks closed so _boot does not start an adapter
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = run.RUNS_DIR
            run.RUNS_DIR = Path(tmp)
            try:
                r = run.Run({"id": "codex", "name": "Codex", "command": ["codex"]}, "hi", tmp, None, None)
                server.RUNS[r.id] = r
                server.close_run(r)
                self.assertTrue(getattr(r, "closed", False))
            finally:
                run.RUNS_DIR = old_dir

    def test_c1_nonce_real_by_and_strip_approval_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            html_file = Path(tmp) / "panel.html"
            html_file.write_text("<html><head></head><body>ok</body></html>", encoding="utf-8")
            seen_posts = []

            class _FakeClient:
                peer = "antigravity:test"

                def call(self, method, path, body=None, **_kw):
                    if method == "POST":
                        seen_posts.append((path, body))
                    if path == "/agents":
                        return {"agents": []}
                    if path == "/runs":
                        return {"runs": [{"id": "r1", "engine": "codex", "cwd": tmp, "status": "running", "pending": [{"id": "apr-secret-1", "run_id": "r1", "title": "run bash"}], "usage": {}}]}
                    if path == "/inbox":
                        return {"pending": [{"id": "apr-secret-1", "run_id": "r1", "title": "run bash"}]}
                    if path.startswith("/runs/r1"):
                        return {"id": "r1", "engine": "codex", "cwd": tmp, "status": "running", "pending": [{"id": "apr-secret-1", "run_id": "r1", "title": "run bash"}], "new_events": []}
                    return {"ok": True}

            old_html = os.environ.get("MODSTAGE_APP_HTML")
            os.environ["MODSTAGE_APP_HTML"] = str(html_file)
            try:
                with mock.patch.object(mcp_app.POOL, "for_cwd", return_value=_FakeClient()), \
                     mock.patch.object(mcp_app.POOL, "for_run", return_value=_FakeClient()), \
                     mock.patch.object(mcp_app.POOL, "allow_run", return_value=True):
                    # resources/read injects <meta name="ms-nonce">
                    injected = mcp_app.render_panel_html()
                    self.assertIn('<meta name="ms-nonce"', injected)
                    nonce = injected.split('name="ms-nonce" content="', 1)[1].split('"', 1)[0]

                    # app_decide without nonce fails; with nonce passes by="antigravity"
                    self.assertTrue(mcp_app.handle_tool("app_decide", {"run_id": "r1", "approval_id": "apr-secret-1", "choice": "allow"})["isError"])
                    self.assertFalse(mcp_app.handle_tool("app_decide", {"run_id": "r1", "approval_id": "apr-secret-1", "choice": "allow", "_nonce": nonce})["isError"])
                    self.assertEqual(seen_posts[-1][1]["by"], "antigravity")

                    # web & tui trusted surfaces pass real by values
                    self.assertFalse(mcp_app.handle_tool("app_decide", {"run_id": "r1", "approval_id": "apr-secret-1", "choice": "allow"}, _trusted_surface="web")["isError"])
                    self.assertEqual(seen_posts[-1][1]["by"], "web")
                    self.assertFalse(mcp_app.handle_tool("app_decide", {"run_id": "r1", "approval_id": "apr-secret-1", "choice": "deny"}, _trusted_surface="tui")["isError"])
                    self.assertEqual(seen_posts[-1][1]["by"], "tui")

                    # Model-visible tools MUST strip approval ids from pending items
                    for tname, targs in [("stage_status", {"run_id": "r1"}), ("stage_wait", {"run_id": "r1"}), ("open_modstage", {"cwd": tmp})]:
                        out = mcp_app.handle_tool(tname, targs)
                        dumped = json.dumps(out)
                        self.assertNotIn("apr-secret-1", dumped, f"{tname} leaked approval id")
            finally:
                if old_html is None:
                    os.environ.pop("MODSTAGE_APP_HTML", None)
                else:
                    os.environ["MODSTAGE_APP_HTML"] = old_html

    def test_c2_per_conversation_run_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.realpath(tmp)
            runs = [
                {"id": "run-A", "engine": "codex", "cwd": ws, "host_session_id": "conv-A", "status": "idle", "usage": {}},
                {"id": "run-B", "engine": "codex", "cwd": ws, "host_session_id": "conv-B", "status": "idle", "usage": {}},
            ]

            class _FakeClient:
                peer = "antigravity:test"

                def call(self, method, path, body=None, **_kw):
                    if path == "/runs" and method == "POST":
                        return {"id": "run-new", **body}
                    if path == "/runs":
                        return {"runs": runs}
                    if path.startswith("/runs/run-"):
                        rid = path.split("/runs/")[1].split("/")[0].split("?")[0]
                        return {"id": rid, "engine": "codex", "cwd": ws, "status": "idle", "new_events": []}
                    return {"ok": True}

            pool = mcp_app.SessionPool()
            pool.remember_run("run-A", ws, "conv-A")
            pool.remember_run("run-B", ws, "conv-B")
            with mock.patch.object(mcp_app, "POOL", pool), \
                 mock.patch.object(pool, "for_cwd", return_value=_FakeClient()), \
                 mock.patch.object(pool, "for_run", return_value=_FakeClient()), \
                 mock.patch.object(mcp_app.antigravity_telemetry, "active_conversation_id", return_value="conv-B"):
                # Model-supplied host_session_id in stage_start MUST be ignored
                started = mcp_app.handle_tool("stage_start", {"engine": "codex", "prompt": "hi", "cwd": ws, "host_session_id": "conv-A"})
                self.assertEqual(started["structuredContent"]["host_session_id"], "conv-B")

                # Conversation B cannot inspect or mutate Conversation A's run
                for tname, targs in [
                    ("stage_status", {"run_id": "run-A", "cwd": ws}),
                    ("stage_wait", {"run_id": "run-A", "cwd": ws}),
                    ("stage_send", {"run_id": "run-A", "text": "hi", "cwd": ws}),
                    ("stage_interrupt", {"run_id": "run-A", "cwd": ws}),
                    ("stage_close", {"run_id": "run-A", "cwd": ws}),
                ]:
                    res = mcp_app.handle_tool(tname, targs)
                    self.assertTrue(res["isError"], f"{tname} should refuse cross-conversation access")

                # stage_status without run_id only lists conv-B runs
                listed = mcp_app.handle_tool("stage_status", {"cwd": ws})["structuredContent"]["runs"]
                self.assertEqual([r["id"] for r in listed], ["run-B"])

    def test_h1_h2_h3_h4_cwd_subfolder_and_images_schema(self):
        # H4: images schema uses items: {type: "string"}
        tools_by_name = {t["name"]: t for t in mcp_app._tools()}
        self.assertEqual(tools_by_name["stage_start"]["inputSchema"]["properties"]["images"]["items"]["type"], "string")
        self.assertEqual(tools_by_name["stage_send"]["inputSchema"]["properties"]["images"]["items"]["type"], "string")

        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.realpath(tmp)
            sub = os.path.join(ws, "packages", "sub")
            os.makedirs(sub)
            runs = [
                {"id": "r-sub", "engine": "codex", "cwd": sub, "host_session_id": "", "status": "running", "usage": {}},
            ]

            class _FakeClient:
                peer = "antigravity:test"

                def call(self, method, path, body=None, **_kw):
                    if path == "/agents":
                        return {"agents": []}
                    if path == "/runs" and method == "POST":
                        return {"id": "r-new", **body}
                    if path == "/runs":
                        return {"runs": runs}
                    if path == "/inbox":
                        return {"pending": []}
                    if path == "/coordination":
                        return {"slm_mesh": "local"}
                    if path == "/claude/board_read":
                        return {"agents": [], "claims": [], "open": [], "log": []}
                    if path.startswith("/runs/"):
                        return {"id": "r-sub", "engine": "codex", "cwd": sub, "status": "running", "new_events": []}
                    return {"ok": True}

            pool = mcp_app.SessionPool()
            with mock.patch.object(mcp_app, "POOL", pool), \
                 mock.patch.object(pool, "for_cwd", return_value=_FakeClient()), \
                 mock.patch.object(pool, "for_run", return_value=_FakeClient()):
                # H1: app_state polling must NOT mutate _last_cwd for stage_start
                mcp_app.handle_tool("app_state", {"cwd": ws, "workspace": ws})
                self.assertEqual(pool._last_cwd, "")
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("ANTIGRAVITY_WORKSPACE", None)
                    no_cwd = mcp_app.handle_tool("stage_start", {"engine": "codex", "prompt": "hi"})
                    self.assertTrue(no_cwd["isError"])

                # H2: refuse '/', $HOME, and plugin folder in stage_start and app_start
                nonce = mcp_app.mint_ui_nonce()
                for bad_cwd in ("/", str(Path.home()), str(mcp_app.GEMINI_CFG / "plugins" / "modstage")):
                    self.assertTrue(mcp_app.handle_tool("stage_start", {"engine": "codex", "prompt": "hi", "cwd": bad_cwd})["isError"])
                    self.assertTrue(mcp_app.handle_tool("app_start", {"engine": "codex", "prompt": "hi", "cwd": bad_cwd, "_nonce": nonce})["isError"])

                # H3: subfolder run r-sub is included when workspace=ws
                st = mcp_app.build_state(cwd=ws, workspace=ws)
                self.assertEqual([r["id"] for r in st["scoped_runs"]], ["r-sub"])

    def test_h5_h6_h7_c3_web_cookie_tui_safety_and_watch_attach(self):
        from modstage import cli, tui, web_ui
        import urllib.error
        import urllib.request

        # H5: modstage-cli ui refuses when MODSTAGE_RUN_TOKEN is set
        with mock.patch.dict(os.environ, {"MODSTAGE_RUN_TOKEN": "tok-123"}):
            rc = cli.main(["ui", "--no-open"])
            self.assertEqual(rc, 1)

        # H5 + C3: web_ui one-time ?k= -> HttpOnly cookie + 0o600 ui.json + watch attaches
        with tempfile.TemporaryDirectory() as tmp:
            old_mod_home = os.environ.get("MODSTAGE_HOME")
            os.environ["MODSTAGE_HOME"] = tmp
            srv_holder = {}

            def _serve():
                with mock.patch.object(mcp_app.POOL, "for_cwd") as fc:
                    fc.return_value.ensure_session.return_value = None
                    web_ui.serve_ui(port=0, open_browser=False, cwd=tmp, _ready=lambda s, p, k: srv_holder.update({"srv": s, "port": p, "k": k}))

            t = threading.Thread(target=_serve, daemon=True)
            t.start()
            try:
                for _ in range(50):
                    if "port" in srv_holder:
                        break
                    time.sleep(0.05)
                port = srv_holder["port"]
                k = srv_holder["k"]
                ui_json = Path(tmp) / "ui.json"
                self.assertTrue(ui_json.is_file())
                self.assertEqual(ui_json.stat().st_mode & 0o777, 0o600)

                # Unauthenticated GET / returns 401
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3)
                self.assertEqual(ctx.exception.code, 401)

                # GET /?k=<secret> sets HttpOnly cookie and redirects; second use fails
                class _NoRedir(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, req, fp, code, msg, headers, newurl):
                        return None

                opener = urllib.request.build_opener(_NoRedir())
                try:
                    opener.open(f"http://127.0.0.1:{port}/?k={k}", timeout=3)
                except urllib.error.HTTPError as redir:
                    self.assertEqual(redir.code, 303)
                    cookie = redir.headers.get("Set-Cookie") or ""
                    self.assertIn("HttpOnly", cookie)
                    self.assertIn("SameSite=Strict", cookie)
                    cookie_val = cookie.split(";", 1)[0]

                # Second use of ?k= fails with 401
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/?k={k}", timeout=3)
                self.assertEqual(ctx2.exception.code, 401)

                # Cookie grants GET / (no secret in HTML)
                req_ok = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Cookie": cookie_val})
                with urllib.request.urlopen(req_ok, timeout=3) as resp:
                    html = resp.read().decode("utf-8")
                    self.assertNotIn(k, html)
                    self.assertIn('"cookie"', html)

                # C3: render_snapshot attaches to running ui.json
                with mock.patch.object(mcp_app, "handle_tool", return_value={"isError": False, "structuredContent": {"runs": [{"id": "ui-r1", "engine": "codex", "status": "running", "activity": "coding", "elapsed_s": 1.0}], "inbox": [], "agents": [{"id": "codex", "installed": True}]}}):
                    snap = tui.render_snapshot(cwd=tmp)
                    self.assertIn("ui-r1", snap)
            finally:
                if "srv" in srv_holder:
                    srv_holder["srv"].shutdown()
                t.join(timeout=3)
                if old_mod_home is None:
                    os.environ.pop("MODSTAGE_HOME", None)
                else:
                    os.environ["MODSTAGE_HOME"] = old_mod_home

        # H6 + H7: TUI approve only acts on selected run with 'y' confirm; _prompt_line sets timeout(-1)
        class _FakeScr:
            def __init__(self, keys, prompt_reply=b"n"):
                self._keys = list(keys)
                self._prompt_reply = prompt_reply
                self.timeouts = []

            def nodelay(self, _v): pass
            def timeout(self, v): self.timeouts.append(v)
            def erase(self): pass
            def refresh(self): pass
            def getmaxyx(self): return (24, 100)
            def addnstr(self, *_a, **_kw): pass
            def getstr(self, *_a): return self._prompt_reply
            def getch(self): return self._keys.pop(0) if self._keys else ord("q")

        state_other = {
            "runs": [{"id": "r1", "engine": "codex", "status": "idle", "activity": "idle", "elapsed_s": 1.0}],
            "inbox": [{"id": "a2", "run_id": "r-other", "engine": "claude", "title": "rm -rf /"}],
            "detail": {"run": {"id": "r1"}, "events": []},
        }
        scr_no = _FakeScr([ord("a"), ord("m"), ord("q")], prompt_reply=b"hello")
        with mock.patch("curses.wrapper", side_effect=lambda fn: fn(scr_no)), \
             mock.patch("curses.curs_set"), mock.patch("curses.echo"), mock.patch("curses.noecho"), \
             mock.patch("modstage.mcp_app.build_state", return_value=state_other), \
             mock.patch("modstage.mcp_app.handle_tool", return_value={"isError": False}) as htool:
            tui.run_tui(cwd="/tmp", once=False)
        self.assertNotIn("app_decide", [c.args[0] for c in htool.call_args_list])
        self.assertIn(-1, scr_no.timeouts)
        self.assertIn(800, scr_no.timeouts)

    def test_m13_cli_stream_args_env_mcp_and_held_drain(self):
        from modstage import cli_stream
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = run.RUNS_DIR
            run.RUNS_DIR = Path(tmp)
            captured_cmds = []
            captured_envs = []
            captured_cfgs = []

            class _FakeProc:
                def __init__(self, stdout_lines=None):
                    self.stdout = iter(stdout_lines or [
                        json.dumps({"type": "system", "subtype": "init", "session_id": "s-1", "model": "claude-sonnet"}) + "\n",
                        json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done"}) + "\n",
                    ])
                    self.stderr = iter([])
                    self.returncode = 0

                def wait(self):
                    return 0

                def poll(self):
                    return 0

            def _fake_popen(cmd, **kw):
                captured_cmds.append(cmd)
                captured_envs.append(kw.get("env") or {})
                if "--mcp-config" in cmd:
                    cfg_path = cmd[cmd.index("--mcp-config") + 1]
                    captured_cfgs.append((os.stat(cfg_path).st_mode & 0o777, json.loads(Path(cfg_path).read_text(encoding="utf-8"))))
                return _FakeProc()

            try:
                from modstage import registry
                spec_c = dict(next(a for a in registry.BUILTIN if a["id"] == "claude"))
                r_c = run.Run(spec_c, "hi claude", tmp, "claude-sonnet", None, effort="high")
                ad_c = cli_stream.CliStreamAdapter(r_c)
                r_c.adapter = ad_c
                with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), \
                     mock.patch("subprocess.Popen", side_effect=_fake_popen):
                    ad_c._launch("hi claude")
                    for _ in range(50):
                        if not ad_c.in_flight:
                            break
                        time.sleep(0.02)
                self.assertIn("--effort", captured_cmds[-1])
                self.assertIn("high", captured_cmds[-1])
                self.assertNotIn("CLAUDECODE", captured_envs[-1])
                self.assertEqual(captured_cfgs[-1][0], 0o600)
                self.assertIn("modstage", captured_cfgs[-1][1]["mcpServers"])
                ad_c.close()
                r_c._log.close()

                spec_q = dict(next(a for a in registry.BUILTIN if a["id"] == "qoder"))
                r_q = run.Run(spec_q, "hi qoder", tmp, "qoder-1", None, effort="low")
                ad_q = cli_stream.CliStreamAdapter(r_q)
                r_q.adapter = ad_q
                ad_q.held.append(("follow up", []))
                with mock.patch("subprocess.Popen", side_effect=_fake_popen):
                    ad_q._launch("hi qoder")
                    for _ in range(50):
                        if not ad_q.in_flight and not ad_q.held:
                            break
                        time.sleep(0.02)
                self.assertIn("--reasoning-effort", captured_cmds[1])
                self.assertGreaterEqual(len(captured_cmds), 3)  # held queue drained automatically
                ad_q.close()
                r_q._log.close()
            finally:
                run.RUNS_DIR = old_dir

    def test_m1_to_m11_resilience_and_hardening(self):
        from modstage import registry
        # M1: read-only poll skips /claude/board_read when .modstage/board.db does not exist
        seen_calls = []

        class _ClientM1:
            peer = "antigravity:test"

            def call(self, method, path, body=None, **_kw):
                seen_calls.append((method, path))
                if path == "/agents":
                    return {"agents": []}
                if path == "/runs":
                    return {"runs": []}
                if path == "/inbox":
                    return {"pending": []}
                if path == "/coordination":
                    return {"slm_mesh": "local"}
                return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.realpath(tmp)
            pool = mcp_app.SessionPool()
            with mock.patch.object(mcp_app, "POOL", pool), \
                 mock.patch.object(pool, "for_cwd", return_value=_ClientM1()):
                mcp_app.build_state(cwd=ws, workspace=ws)
            self.assertNotIn(("POST", "/claude/board_read"), seen_calls)

        # M2 + M3: negative cache on bridge down + CAS secret reset
        bc = mcp_app.BridgeClient()
        with mock.patch.object(bc, "ensure_bridge", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                bc.ensure_session()
            self.assertGreater(bc._down_until, time.time())
            with self.assertRaisesRegex(RuntimeError, "cooldown"):
                bc.ensure_session()

        # M4 + M11: compact app_state text + claude default returns "" when unset
        with mock.patch("modstage.registry._read_json", return_value={}):
            self.assertEqual(registry._configured_default("claude"), "")

        # M5: installer refuses symlinked dest and copies modstage-cli
        import subprocess
        repo_root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            sym = Path(tmp) / "symdest"
            sym.symlink_to(Path(tmp))
            res = subprocess.run([str(repo_root / "antigravity" / "bin" / "install-antigravity-plugin"), str(sym)], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)

        # M7: stage_wait honors detail=True and fences output
        class _ClientM7:
            def call(self, _m, path, _b=None, **_kw):
                return {"id": "r1", "status": "idle", "final_text": "done", "new_events": [{"seq": 1, "kind": "tool", "text": "ls"}]}

        with mock.patch.object(mcp_app.POOL, "for_run", return_value=_ClientM7()), \
             mock.patch.object(mcp_app.POOL, "allow_run", return_value=True):
            res_w = mcp_app.handle_tool("stage_wait", {"run_id": "r1", "detail": True, "timeout_s": float("nan")})
            self.assertIn("recent events", res_w["content"][0]["text"])

        # M9: watch --once exits 1 on error
        from modstage import tui
        with mock.patch("modstage.tui.render_snapshot", side_effect=RuntimeError("no bridge")):
            self.assertEqual(tui.run_tui(cwd="/tmp", once=True), 1)

    def test_low_severity_polish(self):
        from modstage import cli, coordination, tui
        # TUI control-char sanitization
        self.assertEqual(tui._clean_line("a\nb\x1b[31mc\r\n"), "a b [31mc")

        # CLI unknown flag & missing --port value
        self.assertEqual(cli.main(["ui", "--unknown"]), 2)
        self.assertEqual(cli.main(["watch", "--unknown"]), 2)
        self.assertEqual(cli.main(["ui", "--port"]), 2)

        # Host-neutral coordination brief when host_session_id is set
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = run.RUNS_DIR
            run.RUNS_DIR = Path(tmp)
            try:
                r = run.Run({"id": "codex", "name": "Codex", "command": ["codex"]}, "hi", tmp, None, None, host_session_id="conv-1")
                txt = coordination.brief(r)
                self.assertIn("subagent of ModStage", txt)
                r._log.close()
            finally:
                run.RUNS_DIR = old_dir

        # mcp_app.main ignores non-dict JSON and notifications/cancelled cleanly
        import io
        fake_in = io.StringIO('["not-a-dict"]\n{"jsonrpc":"2.0","method":"notifications/cancelled"}\n')
        with mock.patch("sys.stdin", fake_in):
            mcp_app.main()

    def test_h1_h2_h3_h4_cwd_subfolder_and_images_schema(self):
        # H4: images schema items must be string paths, not object
        tools = {t["name"]: t for t in mcp_app._tools()}
        self.assertEqual(tools["stage_start"]["inputSchema"]["properties"]["images"]["items"]["type"], "string")
        self.assertEqual(tools["stage_send"]["inputSchema"]["properties"]["images"]["items"]["type"], "string")

        with tempfile.TemporaryDirectory() as tmp:
            ws_a = os.path.realpath(str(Path(tmp) / "ws_a"))
            ws_a_sub = os.path.join(ws_a, "pkg")
            ws_b = os.path.realpath(str(Path(tmp) / "ws_b"))
            os.makedirs(ws_a_sub)
            os.makedirs(ws_b)

            class _FakeClient:
                peer = "antigravity:test"

                def call(self, method, path, body=None, **_kw):
                    if path == "/agents":
                        return {"agents": []}
                    if path == "/runs":
                        return {"runs": [
                            {"id": "r-sub", "engine": "codex", "cwd": ws_a_sub, "host_session_id": "", "status": "running", "usage": {}},
                            {"id": "r-b", "engine": "codex", "cwd": ws_b, "host_session_id": "", "status": "idle", "usage": {}},
                        ]}
                    if path == "/inbox":
                        return {"pending": [{"id": "p-sub", "run_id": "r-sub", "engine": "codex", "title": "ls"}]}
                    if path.startswith("/runs/"):
                        return {"id": "r-sub", "engine": "codex", "cwd": ws_a_sub, "status": "running", "new_events": []}
                    return {"ok": True}

            pool = mcp_app.SessionPool()
            with mock.patch.object(mcp_app, "POOL", pool), \
                 mock.patch.object(pool, "for_cwd", return_value=_FakeClient()), \
                 mock.patch.object(pool, "for_run", return_value=_FakeClient()):
                # H1: app_state polling on ws_b must NOT become fallback cwd for stage_start without cwd
                mcp_app.build_state(cwd=ws_b, workspace=ws_b)
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("ANTIGRAVITY_WORKSPACE", None)
                    no_cwd = mcp_app.handle_tool("stage_start", {"engine": "codex", "prompt": "hi"})
                    self.assertTrue(no_cwd["isError"])

                # H2: refuse /, $HOME, and plugin directory
                for bad_cwd in ("/", str(Path.home()), str(mcp_app.GEMINI_CFG / "plugins" / "modstage")):
                    res = mcp_app.handle_tool("stage_start", {"engine": "codex", "prompt": "hi", "cwd": bad_cwd})
                    self.assertTrue(res["isError"], f"Expected refusal for {bad_cwd}")

                # H3: subfolder run ws_a/pkg is included when workspace=ws_a
                st = mcp_app.build_state(cwd=ws_a, workspace=ws_a)
                self.assertEqual([r["id"] for r in st["scoped_runs"]], ["r-sub"])
                self.assertEqual([p["id"] for p in st["scoped_inbox"]], ["p-sub"])

    def test_orchestrator_bottleneck_context_telemetry(self):
        from modstage import antigravity_telemetry

        with tempfile.TemporaryDirectory() as tmp:
            antigravity_telemetry._TRANSCRIPT_CACHE.clear()
            tpath = Path(tmp) / "transcript_mixed.jsonl"
            # Multi-model orchestrator session: Neon (512k) + Hydrogen (1.0M)
            # Last step is Hydrogen at 427,800 tokens (42.8% of 1M, but 83.6% of Neon's 512k!)
            tpath.write_text(
                json.dumps({"model": "gemini-4-neon-high", "input_tokens": 50_000, "cache_read_tokens": 150_000, "output_tokens": 2_000}) + "\n"
                + json.dumps({"model": "gemini-4-hydrogen-medium", "input_tokens": 27_800, "cache_read_tokens": 395_000, "output_tokens": 5_000}) + "\n",
                encoding="utf-8",
            )
            res = antigravity_telemetry._parse_transcript(tpath)
            self.assertEqual(res["context_window"], 1_000_000)
            self.assertEqual(res["context_pct"], 42.8)
            self.assertEqual(res["bottleneck_model"], "gemini-4-neon-high")
            self.assertEqual(res["bottleneck_window"], 512_000)
            self.assertEqual(res["bottleneck_pct"], 83.6)
            self.assertTrue(res["compact_recommended"])
            self.assertTrue(res["orchestrator_mode"])
            self.assertEqual(res["compact_at"], 409_600)
            by_m = {r["model"]: r for r in res["per_model"]}
            self.assertEqual(by_m["gemini-4-neon-high"]["current_context_pct"], 83.6)
            self.assertEqual(by_m["gemini-4-hydrogen-medium"]["current_context_pct"], 42.8)

            # Single-model Hydrogen session at 200k -> no tight bottleneck, no compact warning
            tpath2 = Path(tmp) / "transcript_hydro.jsonl"
            tpath2.write_text(
                json.dumps({"model": "gemini-4-hydrogen-medium", "input_tokens": 20_000, "cache_read_tokens": 175_000, "output_tokens": 5_000}) + "\n",
                encoding="utf-8",
            )
            res2 = antigravity_telemetry._parse_transcript(tpath2)
            self.assertEqual(res2["bottleneck_window"], 1_000_000)
            self.assertEqual(res2["bottleneck_pct"], 20.0)
            self.assertFalse(res2["compact_recommended"])
            self.assertFalse(res2["orchestrator_mode"])
            self.assertEqual(res2["compact_at"], 800_000)
            self.assertEqual(res2["per_model"][0]["current_context_pct"], 20.0)

    def test_g1_g2_g3_hardening(self):
        # G1: Loopback-only MODSTAGE_URL & /health service verification
        with self.assertRaises(ValueError):
            mcp_app.BridgeClient("http://evil.example:47321")
        for ok_url in ("http://127.0.0.1:47321", "http://localhost:47321", "http://[::1]:47321"):
            c = mcp_app.BridgeClient(ok_url)
            self.assertTrue(c.base_url.startswith("http://"))

        class _FakeResp:
            def __init__(self, status: int, body: bytes):
                self.status = status
                self._body = body

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        client = mcp_app.BridgeClient("http://127.0.0.1:47321")
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(200, b'{"ok": true}')):
            self.assertFalse(client._health())
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(200, b'{"ok": true, "service": "modstage"}')):
            self.assertTrue(client._health())

        # G2: ui-src/package.json exposes build and check scripts
        pkg_path = Path(__file__).resolve().parents[2] / "antigravity" / "ui-src" / "package.json"
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        scripts = pkg.get("scripts") or {}
        self.assertIn("build", scripts)
        self.assertIn("check", scripts)

        # G3: SessionPool bounds _workspaces, _run_owners, and _run_convs
        pool = mcp_app.SessionPool()
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(80):
                d = Path(tmp) / f"ws_{i}"
                d.mkdir()
                pool.track_cwd(str(d))
            self.assertLessEqual(len(pool._workspaces), 64)
            self.assertEqual(Path(pool._workspaces[-1]).name, "ws_79")

            first_ws = str(Path(tmp) / "ws_79")
            for i in range(600):
                pool.remember_run(f"run_{i}", first_ws, host_session_id=f"conv_{i}")
            self.assertLessEqual(len(pool._run_owners), 512)
            self.assertLessEqual(len(pool._run_convs), 512)
            self.assertIn("run_599", pool._run_owners)
            self.assertNotIn("run_0", pool._run_owners)

    def test_bridge_restart_and_legacy_health_upgrade(self):
        from modstage import web_ui

        tools = {t["name"]: t for t in mcp_app._tools()}
        self.assertIn("app_restart_bridge", tools)
        self.assertEqual(tools["app_restart_bridge"]["_meta"]["ui"]["visibility"], ["app"])
        self.assertIn("app_restart_bridge", web_ui.ALLOWED_WEB_TOOLS)

        # Unauthenticated app_restart_bridge (no UI nonce) must be refused
        refused = mcp_app.handle_tool("app_restart_bridge", {})
        self.assertTrue(refused["isError"])

        # With UI nonce, delegates to POOL.client.restart_bridge()
        nonce = mcp_app.mint_ui_nonce()
        with mock.patch.object(mcp_app.POOL.client, "restart_bridge", return_value={"ok": True, "restarted": True, "peer": "agy:test"}):
            ok = mcp_app.handle_tool("app_restart_bridge", {"_nonce": nonce})
        self.assertFalse(ok["isError"])
        self.assertTrue(ok["structuredContent"]["restarted"])

        # _probe_health distinguishes ok, legacy {"ok": true}, and down
        class _FakeResp:
            def __init__(self, status: int, body: bytes):
                self.status = status
                self._body = body

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        client = mcp_app.BridgeClient("http://127.0.0.1:47321")
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(200, b'{"ok": true, "service": "modstage"}')):
            self.assertEqual(client._probe_health(), "ok")
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(200, b'{"ok": true}')):
            self.assertEqual(client._probe_health(), "legacy")
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(200, b'{"ok": true, "service": "other"}')):
            self.assertEqual(client._probe_health(), "down")
        with mock.patch("urllib.request.urlopen", side_effect=OSError("conn refused")):
            self.assertEqual(client._probe_health(), "down")

        # ensure_bridge auto-stops legacy bridge, spawns new server, and waits for ok
        with mock.patch.object(client, "_probe_health", side_effect=["legacy", "ok"]), \
             mock.patch.object(mcp_app, "_stop_pidfile_bridge", return_value=True) as stop_fn, \
             mock.patch("subprocess.Popen") as popen_fn:
            client.ensure_bridge()
        stop_fn.assert_called_once()
        popen_fn.assert_called_once()

        # restart_bridge clears cooldown/secret, stops pidfile bridge, and calls ensure_session
        client._down_until = 9999999999.0
        client.secret = "stale-sec"
        with mock.patch.object(mcp_app, "_stop_pidfile_bridge", return_value=True) as stop_fn2, \
             mock.patch.object(client, "ensure_session") as ensure_fn:
            client.peer = "agy:new"
            res = client.restart_bridge()
        self.assertEqual(client._down_until, 0.0)
        self.assertEqual(client.secret, "")
        stop_fn2.assert_called_once()
        ensure_fn.assert_called_once()
        self.assertTrue(res["restarted"])

    def test_telemetry_model_switching_compaction_subagents_and_history_persistence(self):
        from modstage import antigravity_telemetry, history

        with tempfile.TemporaryDirectory() as tmp:
            antigravity_telemetry._TRANSCRIPT_CACHE.clear()
            antigravity_telemetry._SUBAGENT_EVENTS_CACHE.clear()

            # 1. Switching from Claude Opus (200k) -> pure Gemini Neon High (512k) must NOT leave Claude as bottleneck
            t_switch = Path(tmp) / "switch.jsonl"
            lines = [
                json.dumps({"type": "USER_INPUT", "created_at": "2026-12-07T15:00:00Z"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "claude-opus-5-5-high", "input_tokens": 20_000, "cache_read_tokens": 170_000, "output_tokens": 2_000, "created_at": "2026-12-07T15:01:00Z"}),
                json.dumps({"type": "USER_INPUT", "created_at": "2026-12-07T15:10:00Z"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 12_600, "cache_read_tokens": 178_000, "output_tokens": 2_000, "created_at": "2026-12-07T15:11:00Z"}),
            ]
            t_switch.write_text("\n".join(lines) + "\n", encoding="utf-8")
            r_sw = antigravity_telemetry._parse_transcript(t_switch)
            self.assertEqual(r_sw["last_model"], "gemini-4-neon-high")
            self.assertEqual(r_sw["active_models"], ["gemini-4-neon-high"])
            self.assertFalse(r_sw["orchestrator_mode"])
            self.assertEqual(r_sw["bottleneck_model"], "gemini-4-neon-high")
            self.assertEqual(r_sw["bottleneck_window"], 512_000)
            self.assertEqual(r_sw["bottleneck_pct"], 37.6)
            self.assertFalse(r_sw["compact_recommended"])
            by_m = {r["model"]: r for r in r_sw["per_model"]}
            self.assertTrue(by_m["gemini-4-neon-high"]["active"])
            self.assertEqual(by_m["gemini-4-neon-high"]["current_context_pct"], 37.6)
            self.assertFalse(by_m["claude-opus-5-5-high"]["active"])
            self.assertIsNone(by_m["claude-opus-5-5-high"]["current_context_pct"])

            # 2. CHECKPOINT compaction must NOT set last_model="unknown" or leave stale pre-compact 100% context
            t_compact = Path(tmp) / "compact.jsonl"
            c_lines = [
                json.dumps({"type": "USER_INPUT", "created_at": "2026-12-07T16:00:00Z"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 10_000, "cache_read_tokens": 350_000, "output_tokens": 2_000, "created_at": "2026-12-07T16:01:00Z"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-medium", "input_tokens": 10_000, "cache_read_tokens": 355_000, "output_tokens": 1_500, "created_at": "2026-12-07T16:02:00Z"}),
                json.dumps({"type": "CHECKPOINT", "input_tokens": 2_308, "cache_read_tokens": 359_841, "output_tokens": 6_081, "created_at": "2026-12-07T16:03:00Z"}),
            ]
            t_compact.write_text("\n".join(c_lines) + "\n", encoding="utf-8")
            r_cp = antigravity_telemetry._parse_transcript(t_compact)
            self.assertTrue(r_cp["compacted"])
            self.assertEqual(r_cp["compactions"], 1)
            self.assertEqual(r_cp["last_model"], "gemini-4-hydrogen-medium")
            self.assertNotIn("unknown", [r["model"] for r in r_cp["per_model"]])
            self.assertEqual(r_cp["context_used"], 6_081)
            self.assertFalse(r_cp["compact_recommended"])
            self.assertFalse(r_cp["orchestrator_mode"])

            # After compact, switching to pure Neon High clears Orchestrator mode completely
            c_lines.append(json.dumps({"type": "USER_INPUT", "created_at": "2026-12-07T16:04:00Z"}))
            c_lines.append(json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 48_900, "cache_read_tokens": 48_000, "output_tokens": 2_000, "created_at": "2026-12-07T16:05:00Z"}))
            t_compact.write_text("\n".join(c_lines) + "\n", encoding="utf-8")
            antigravity_telemetry._TRANSCRIPT_CACHE.clear()
            r_after = antigravity_telemetry._parse_transcript(t_compact)
            self.assertFalse(r_after["compacted"])
            self.assertFalse(r_after["orchestrator_mode"])
            self.assertEqual(r_after["active_models"], ["gemini-4-neon-high"])
            self.assertEqual(r_after["bottleneck_window"], 512_000)
            self.assertEqual(r_after["bottleneck_pct"], 19.3)

            # 2b. Output-only CHECKPOINT (missing input_tokens & cache_read_tokens) must still compact cleanly
            t_cp_out = Path(tmp) / "compact_out_only.jsonl"
            t_cp_out.write_text(
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 100_000, "cache_read_tokens": 0, "output_tokens": 1_000}) + "\n"
                + json.dumps({"type": "CHECKPOINT", "output_tokens": 4_200, "created_at": "2026-12-07T16:06:00Z"}) + "\n",
                encoding="utf-8",
            )
            r_cpo = antigravity_telemetry._parse_transcript(t_cp_out)
            self.assertTrue(r_cpo["compacted"])
            self.assertEqual(r_cpo["compactions"], 1)
            self.assertEqual(r_cpo["context_used"], 4_200)
            self.assertEqual(r_cpo["last_model"], "gemini-4-neon-high")
            self.assertFalse(r_cpo["compact_recommended"])

            # 3. Switching off Orchestrator without /compact clears orchestrator_mode after 2 pure user turns
            t_no_cp = Path(tmp) / "no_cp.jsonl"
            nc_lines = [
                json.dumps({"type": "USER_INPUT"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 10_000, "cache_read_tokens": 90_000, "output_tokens": 1_000}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-medium", "input_tokens": 10_000, "cache_read_tokens": 95_000, "output_tokens": 1_000}),
                json.dumps({"type": "USER_INPUT"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 10_000, "cache_read_tokens": 100_000, "output_tokens": 1_000}),
                json.dumps({"type": "USER_INPUT"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 10_000, "cache_read_tokens": 110_000, "output_tokens": 1_000}),
            ]
            t_no_cp.write_text("\n".join(nc_lines) + "\n", encoding="utf-8")
            r_nc = antigravity_telemetry._parse_transcript(t_no_cp)
            self.assertFalse(r_nc["orchestrator_mode"])
            self.assertEqual(r_nc["active_models"], ["gemini-4-neon-high"])

            # 4. Antigravity subagent discovery (running + finished + protobuf Role + read-only detail stream)
            agy_dir = Path(tmp) / "agy_data"
            agy_dir.mkdir()
            ws_dir = Path(tmp) / "ws_proj"
            ws_dir.mkdir()
            db_path = agy_dir / "conversation_summaries.db"

            def _pb_varint(n: int) -> bytes:
                out = bytearray()
                while True:
                    b = n & 0x7F
                    n >>= 7
                    if n:
                        out.append(b | 0x80)
                    else:
                        out.append(b)
                        return bytes(out)

            def _pb_str(field_no: int, val: str) -> bytes:
                raw = val.encode("utf-8")
                return _pb_varint((field_no << 3) | 2) + _pb_varint(len(raw)) + raw

            def _pb_msg(field_no: int, body: bytes) -> bytes:
                return _pb_varint((field_no << 3) | 2) + _pb_varint(len(body)) + body

            blob_sub1 = _pb_msg(17, _pb_msg(8, _pb_str(1, "self") + _pb_str(2, "SEO Launch Lead") + _pb_str(12, "inherit")))
            blob_sub2 = _pb_msg(17, _pb_msg(8, _pb_str(1, "image-generator") + _pb_str(2, "3D Shield Sticker") + _pb_str(12, "flash")))

            con = sqlite3.connect(str(db_path))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, step_count INTEGER, "
                "last_modified_time TEXT, workspace_uris TEXT, status TEXT, agent_name TEXT, "
                "parent_conversation_id TEXT, not_fully_idle INTEGER, killed INTEGER, raw_summary BLOB)"
            )
            ws_uri = json.dumps([f"file://{ws_dir}"])
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("parent-11111111", "Main Session", 100, "2026-12-07T20:00:00Z", ws_uri, "CASCADE_RUN_STATUS_IDLE", "", "", 0, 0, b""),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("sub11111-aaaa", "", 12, "2026-12-07T20:02:00Z", ws_uri, "CASCADE_RUN_STATUS_RUNNING", "self", "parent-11111111", 1, 0, blob_sub1),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("sub22222-bbbb", "", 7, "2026-12-07T20:01:00Z", ws_uri, "CASCADE_RUN_STATUS_IDLE", "image-generator", "parent-11111111", 0, 0, blob_sub2),
            )
            con.commit()
            con.close()

            sub1_log = agy_dir / "brain" / "sub11111-aaaa" / ".system_generated" / "logs" / "transcript.jsonl"
            sub1_log.parent.mkdir(parents=True)
            sub1_log.write_text(
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 5_000,
                    "cache_read_tokens": 25_000,
                    "output_tokens": 500,
                    "created_at": "2026-12-07T20:01:30Z",
                    "tool_calls": [{"name": "search_web", "arguments": {"query": "modstage"}}],
                    "content": "Checking SEO signals",
                }) + "\n",
                encoding="utf-8",
            )

            old_agy = antigravity_telemetry.AGY_DATA_DIR
            antigravity_telemetry.AGY_DATA_DIR = agy_dir
            try:
                hs = antigravity_telemetry.collect_host_telemetry(str(ws_dir))
                self.assertTrue(hs["available"])
                self.assertEqual(hs["subagents"], 2)
                self.assertEqual(hs["subagents_working"], 1)
                self.assertEqual(hs["subagents_finished"], 1)
                names = {s["name"]: s for s in hs["subagent_runs"]}
                self.assertEqual(names["SEO Launch Lead"]["status"], "running")
                self.assertEqual(names["SEO Launch Lead"]["model"], "gemini-4-neon-high")
                self.assertEqual(names["3D Shield Sticker"]["status"], "done")
                det = antigravity_telemetry.collect_subagent_detail(names["SEO Launch Lead"], after=0)
                self.assertGreaterEqual(len(det["events"]), 2)
                self.assertEqual(det["events"][0]["kind"], "tool")
                self.assertEqual(det["events"][0]["text"], "search_web")
            finally:
                antigravity_telemetry.AGY_DATA_DIR = old_agy

            # 5. Persistent runs_history.db survives bridge restart & plugin reload
            hist_home = Path(tmp) / "modstage_home"
            old_runs_dir = run.RUNS_DIR
            old_mcp_home = mcp_app.HOME
            run.RUNS_DIR = hist_home / "runs"
            mcp_app.HOME = hist_home
            try:
                spec = dict(next(a for a in registry.BUILTIN if a["id"] == "codex"))
                r_obj = run.Run(spec, "audit telemetry", str(ws_dir), "gpt-6.1-terra", "Codex audit", host_session_id="parent-11111111")
                r_obj.add("tool", "pytest")
                r_obj.set_usage(input=50_000, cached=40_000, output=600, context_used=50_600, context_window=400_000, cost_usd=0.025)
                r_obj.set(status="running", activity="testing")
                r_obj.close_log()

                # Simulate bridge restart settling orphan running row to done
                history.mark_orphans_done(hist_home)
                listed = history.list_runs(hist_home)
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0]["id"], r_obj.id)
                self.assertEqual(listed[0]["status"], "done")
                self.assertTrue(listed[0]["archived"])
                self.assertEqual(listed[0]["usage"]["cached"], 40_000)
                self.assertEqual(listed[0]["usage"]["cost_usd"], 0.025)

                # Claude-only run (no host_session_id) must NEVER leak into Antigravity's archived list
                r_claude_only = run.Run(spec, "private claude task", str(ws_dir), "gpt-6.1-terra", "Private Claude", host_session_id="")
                r_claude_only.set(status="done", activity="finished")
                r_claude_only.close_log()

                # _merge_archived_runs restores persisted Antigravity run for a real BridgeClient without leaking Claude-only runs
                bc = mcp_app.BridgeClient("http://127.0.0.1:47321")
                merged = mcp_app._merge_archived_runs([], bc)
                self.assertEqual([x["id"] for x in merged], [r_obj.id])

                # Archived detail reads persisted events from runs/<id>.jsonl
                arch_det = history.read_run_detail(hist_home, r_obj.id, after=0)
                self.assertIsNotNone(arch_det)
                self.assertEqual(arch_det["events"][0]["text"], "pytest")

                # Dismissing removes from active archived Antigravity list
                history.dismiss_run(hist_home, r_obj.id)
                self.assertEqual(history.list_runs(hist_home, antigravity_only=True), [])
            finally:
                run.RUNS_DIR = old_runs_dir
                mcp_app.HOME = old_mcp_home

    def test_single_server_telemetry_layer_and_surface_isolation(self):
        """modstage.server owns the single unified telemetry layer; mcp_app proxies it cleanly."""
        from http.server import ThreadingHTTPServer
        from modstage import history, telemetry_service

        with tempfile.TemporaryDirectory() as tmp:
            tmp_home = Path(tmp) / "home"
            tmp_home.mkdir()
            ws_dir = Path(tmp) / "proj"
            ws_dir.mkdir()
            (ws_dir / "GEMINI.md").write_text("# rules\n", encoding="utf-8")

            old_srv_home = server.HOME
            old_runs_dir = run.RUNS_DIR
            old_mcp_home = mcp_app.HOME
            old_tok = server.Handler.token
            old_runs = dict(server.RUNS)
            old_sessions = dict(server.SESSIONS)
            server.HOME = tmp_home
            run.RUNS_DIR = tmp_home / "runs"
            mcp_app.HOME = tmp_home
            server.Handler.token = "tok-unified-test"
            (tmp_home / "token").write_text("tok-unified-test\n", encoding="utf-8")
            server.RUNS.clear()
            server.SESSIONS.clear()

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                spec = dict(next(a for a in registry.BUILTIN if a["id"] == "codex"))
                # Seed one archived Antigravity run and one archived Claude run
                r_agy_arch = run.Run(spec, "agy archived", str(ws_dir), "gpt-6.2-sol", "Agy Arch", host_session_id="conv-111")
                r_agy_arch.owner_surface = "antigravity"
                r_agy_arch.add("tool", "unittest")
                r_agy_arch.set(status="done", activity="finished")
                r_agy_arch.close_log()

                r_claude_arch = run.Run(spec, "claude private", str(ws_dir), "gpt-6.2-sol", "Claude Priv", host_session_id="")
                r_claude_arch.owner_surface = "claude"
                r_claude_arch.set(status="done", activity="finished")
                r_claude_arch.close_log()

                # Seed one live run owned by a Claude session
                claude_key = server.register_session("sess-claude-1")
                claude_owner = server.owner_of(claude_key)
                r_claude_live = run.Run(spec, "claude live", str(ws_dir), "gpt-6.2-sol", "Claude Live", owner=claude_owner)
                r_claude_live.owner_surface = "claude"
                server.RUNS[r_claude_live.id] = r_claude_live

                fake_hs = {
                    "available": True,
                    "conversation_id": "conv-111",
                    "short_id": "conv-111",
                    "title": "Unified Test",
                    "workspace": str(ws_dir),
                    "workspace_label": "proj",
                    "last_model": "gemini-4-neon-high",
                    "active_models": ["gemini-4-neon-high"],
                    "context_used": 60_000,
                    "context_window": 512_000,
                    "context_pct": 11.7,
                    "bottleneck_model": "gemini-4-neon-high",
                    "bottleneck_window": 512_000,
                    "bottleneck_pct": 11.7,
                    "compact_recommended": False,
                    "orchestrator_mode": False,
                    "subagents": 1,
                    "subagents_working": 1,
                    "subagents_finished": 0,
                    "subagent_runs": [{
                        "id": "sub-abc12345",
                        "conversation_id": "abc12345-0000-0000-0000-000000000000",
                        "engine": "antigravity",
                        "name": "Hinglish Dub Producer",
                        "agent_type": "self",
                        "color": "#34D399",
                        "model": "gemini-4-neon-high",
                        "cwd": str(ws_dir),
                        "host_session_id": "conv-111",
                        "status": "running",
                        "activity": "working",
                        "steps": 12,
                        "usage": {"input": 1000, "cached": 800, "output": 50, "reasoning": 0, "context_used": 1000, "context_window": 512000, "cost_usd": None},
                        "source": "antigravity_subagent",
                        "read_only": True,
                        "pending": [],
                    }],
                    "recent_sessions": [{"id": "conv-111", "short_id": "conv-111", "title": "Unified Test", "workspace": "proj", "workspace_path": str(ws_dir), "steps": 10, "subagents": 1, "child_runs": 0}],
                    "workspaces": [{"cwd": str(ws_dir), "label": "proj", "sessions": 1}],
                }
                fake_sub_detail = {
                    "run": fake_hs["subagent_runs"][0],
                    "events": [{"seq": 1, "kind": "tool", "text": "ffmpeg"}],
                    "partial": "",
                    "after": 0,
                }

                with mock.patch.object(antigravity_telemetry, "collect_host_telemetry", return_value=fake_hs), \
                     mock.patch.object(antigravity_telemetry, "collect_subagent_detail", return_value=fake_sub_detail):
                    # 1. Antigravity MCP proxy fetches single telemetry layer from server.py
                    old_pool = mcp_app.POOL
                    mcp_app.POOL = mcp_app.SessionPool(base_url=f"http://127.0.0.1:{port}")
                    try:
                        st = mcp_app.build_state(workspace=str(ws_dir), conversation_id="conv-111")
                        self.assertEqual(st["bridge_error"], "")
                        self.assertEqual([r["id"] for r in st["scoped_runs"]], [r_agy_arch.id])
                        self.assertEqual([s["id"] for s in st["host_subagents"]], ["sub-abc12345"])
                        self.assertEqual(st["telemetry"]["host_session"]["bottleneck_model"], "gemini-4-neon-high")
                        self.assertFalse(st["telemetry"]["host_session"]["compact_recommended"])
                        # Live Claude run must NEVER leak to Antigravity
                        self.assertNotIn(r_claude_live.id, [r["id"] for r in st["runs"]])
                        self.assertNotIn(r_claude_arch.id, [r["id"] for r in st["runs"]])

                        # Subagent detail fetched cleanly through server.py /telemetry/detail
                        st_sub = mcp_app.build_state(workspace=str(ws_dir), conversation_id="conv-111", run_id="sub-abc12345")
                        self.assertIsNotNone(st_sub["detail"])
                        self.assertEqual(st_sub["detail"]["events"][0]["text"], "ffmpeg")

                        # Archived Antigravity run detail fetched cleanly through server.py /telemetry/detail
                        st_arch = mcp_app.build_state(workspace=str(ws_dir), conversation_id="conv-111", run_id=r_agy_arch.id)
                        self.assertIsNotNone(st_arch["detail"])
                        self.assertEqual(st_arch["detail"]["events"][0]["text"], "unittest")

                        # Dismissing archived Antigravity run via server.py /history/<rid>/dismiss works
                        res = mcp_app.POOL.client.call("POST", f"/history/{r_agy_arch.id}/dismiss", {})
                        self.assertFalse(res.get("error"))
                        st_after = mcp_app.build_state(workspace=str(ws_dir), conversation_id="conv-111")
                        self.assertEqual(st_after["scoped_runs"], [])
                        # With 0 CLI runs and 1 subagent, detail auto-selects the running subagent!
                        self.assertIsNotNone(st_after["detail"])
                        self.assertEqual(st_after["detail"]["run"]["id"], "sub-abc12345")
                    finally:
                        mcp_app.POOL = old_pool

                    # 2. Claude Code session calling GET /telemetry sees ONLY its own live run (zero Antigravity leaks)
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    hdrs = {"X-ModStage-Token": "tok-unified-test", "X-ModStage-Session": claude_key}
                    conn.request("GET", "/telemetry", headers=hdrs)
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.read())
                    self.assertEqual([r["id"] for r in body["runs"]], [r_claude_live.id])
                    self.assertEqual(body["host_subagents"], [])
                    self.assertFalse(body["telemetry"]["host_session"]["available"])
                    self.assertNotIn('"owner"', json.dumps(body))

                    # Claude session cannot read Antigravity subagent detail or dismiss history
                    conn.request("GET", "/telemetry/detail?run_id=sub-abc12345", headers=hdrs)
                    self.assertEqual(conn.getresponse().status, 404)
                    conn.request("POST", f"/history/{r_claude_arch.id}/dismiss", body="{}", headers={**hdrs, "Content-Type": "application/json"})
                    self.assertEqual(conn.getresponse().status, 403)
                    conn.close()
                r_claude_live.close_log()
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME = old_srv_home
                run.RUNS_DIR = old_runs_dir
                mcp_app.HOME = old_mcp_home
                server.Handler.token = old_tok
                server.RUNS.clear()
                server.RUNS.update(old_runs)
                server.SESSIONS.clear()
                server.SESSIONS.update(old_sessions)
                registry.invalidate_doctor_cache()

    def test_opus_audit_p1_and_p2_regressions(self):
        """Regression lock for every Opus P1/P2 audit finding."""
        from http.server import ThreadingHTTPServer
        from modstage import history

        with tempfile.TemporaryDirectory() as tmp:
            # P1-5 + P2-1 + P2-2: Long >30-call Hydrogen stretch keeps Neon 512k bottleneck;
            # Carbon+Hydrogen detected as Orchestrator; unknown model window is None (not fake 1M).
            t_long = Path(tmp) / "long_orch.jsonl"
            lines = [
                json.dumps({"type": "USER_INPUT"}),
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 5_000, "cache_read_tokens": 395_000, "output_tokens": 1_000}),
            ]
            for _ in range(36):
                lines.append(json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-medium", "input_tokens": 5_000, "cache_read_tokens": 445_000, "output_tokens": 1_000}))
            t_long.write_text("\n".join(lines) + "\n", encoding="utf-8")
            res_long = antigravity_telemetry._parse_transcript(t_long)
            self.assertTrue(res_long["orchestrator_mode"])
            self.assertEqual(res_long["bottleneck_model"], "gemini-4-neon-high")
            self.assertEqual(res_long["bottleneck_window"], 512_000)
            self.assertTrue(res_long["compact_recommended"])

            # Carbon + Hydrogen pair detected as Orchestrator
            self.assertTrue(antigravity_telemetry._is_orch_pair("gemini-4-carbon-high", "gemini-4-hydrogen-medium"))
            # Unrecognized model window is None (no fake 1M)
            self.assertIsNone(antigravity_telemetry._context_window_for("mystery-model-9"))

            # P1-3 + P1-2: Claude owner sending host_session_id persists owner_surface='claude' (never leaks);
            # agy-spoof cannot dismiss another Antigravity window's archived run.
            tmp_home = Path(tmp) / "home#q?1"
            tmp_home.mkdir()
            ws_dir = Path(tmp) / "ws"
            ws_dir.mkdir()
            old_srv_home = server.HOME
            old_runs_dir = run.RUNS_DIR
            old_tok = server.Handler.token
            old_runs = dict(server.RUNS)
            old_sessions = dict(server.SESSIONS)
            server.HOME = tmp_home
            run.RUNS_DIR = tmp_home / "runs"
            server.Handler.token = "tok-opus-lock"
            (tmp_home / "token").write_text("tok-opus-lock\n", encoding="utf-8")
            server.RUNS.clear()
            server.SESSIONS.clear()
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                spec = dict(next(a for a in registry.BUILTIN if a["id"] == "codex"))
                claude_key = server.register_session("sess-claude-spoof")
                claude_owner = server.owner_of(claude_key)
                with mock.patch("shutil.which", return_value="/usr/bin/true"), mock.patch.object(server, "_boot"):
                    r_cl = server.start_run(
                        {"engine": "codex", "prompt": "try spoof", "cwd": str(ws_dir), "host_session_id": "fake-conv"},
                        claude_owner,
                    )
                r_cl.set(status="done", activity="finished")
                r_cl.close_log()
                meta_cl = history.get_run_meta(tmp_home, r_cl.id)
                self.assertEqual(meta_cl["owner_surface"], "claude")
                self.assertEqual(meta_cl["host_session_id"], "")
                # Path with '#' and '?' works via URI encoding (P2-10)
                self.assertEqual(history.list_runs(tmp_home, antigravity_only=True), [])

                # Real Antigravity window creates run with in-memory window_key; agy-spoof gets 403 on dismiss
                agy_real_key = server.register_session("agy-real-1", window_key="win-secret-real")
                agy_real_owner = server.owner_of(agy_real_key)
                with mock.patch("shutil.which", return_value="/usr/bin/true"), mock.patch.object(server, "_boot"):
                    r_ag = server.start_run(
                        {"engine": "codex", "prompt": "real agy", "cwd": str(ws_dir), "host_session_id": "conv-real"},
                        agy_real_owner,
                    )
                r_ag.set(status="done", activity="finished")
                r_ag.close_log()
                server.RUNS.pop(r_ag.id, None)

                agy_spoof_key = server.register_session("agy-spoof-evil")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                spoof_hdrs = {
                    "X-ModStage-Token": "tok-opus-lock",
                    "X-ModStage-Session": agy_spoof_key,
                    "Content-Type": "application/json",
                }
                conn.request("POST", f"/history/{r_ag.id}/dismiss", body="{}", headers=spoof_hdrs)
                self.assertEqual(conn.getresponse().status, 403)

                # Same window re-registering after bridge restart with same window_key CAN dismiss
                agy_reconn_key = server.register_session("agy-real-1", window_key="win-secret-real")
                reconn_hdrs = {
                    "X-ModStage-Token": "tok-opus-lock",
                    "X-ModStage-Session": agy_reconn_key,
                    "Content-Type": "application/json",
                }
                conn.request("POST", f"/history/{r_ag.id}/dismiss", body="{}", headers=reconn_hdrs)
                self.assertEqual(conn.getresponse().status, 200)
                conn.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME = old_srv_home
                run.RUNS_DIR = old_runs_dir
                server.Handler.token = old_tok
                server.RUNS.clear()
                server.RUNS.update(old_runs)
                server.SESSIONS.clear()
                server.SESSIONS.update(old_sessions)
                registry.invalidate_doctor_cache()

            # P1-1: web_ui ui.json attach_secret is read-only (blocks app_decide / app_send with 403)
            old_mod_home = os.environ.get("MODSTAGE_HOME")
            os.environ["MODSTAGE_HOME"] = str(tmp)
            srv_holder = {}

            def _serve_ro():
                with mock.patch.object(mcp_app.POOL, "for_cwd") as fc:
                    fc.return_value.ensure_session.return_value = None
                    web_ui.serve_ui(port=0, open_browser=False, cwd=tmp, _ready=lambda s, p, k: srv_holder.update({"srv": s, "port": p, "k": k}))

            t_ui = threading.Thread(target=_serve_ro, daemon=True)
            t_ui.start()
            try:
                for _ in range(50):
                    if "port" in srv_holder:
                        break
                    time.sleep(0.05)
                ui_info = json.loads((Path(tmp) / "ui.json").read_text(encoding="utf-8"))
                uport = ui_info["port"]
                asec = ui_info["secret"]
                # Attach secret CANNOT call app_decide -> 403
                req_mut = urllib.request.Request(
                    f"http://127.0.0.1:{uport}/api/app_decide",
                    data=json.dumps({"run_id": "r1", "approval_id": "a1", "choice": "allow"}).encode(),
                    method="POST",
                    headers={"Content-Type": "application/json", "X-ModStage-UI-Attach": asec},
                )
                with self.assertRaises(urllib.error.HTTPError) as mut_err:
                    urllib.request.urlopen(req_mut, timeout=3)
                self.assertEqual(mut_err.exception.code, 403)
            finally:
                if "srv" in srv_holder:
                    srv_holder["srv"].shutdown()
                t_ui.join(timeout=3)
                if old_mod_home is None:
                    os.environ.pop("MODSTAGE_HOME", None)
                else:
                    os.environ["MODSTAGE_HOME"] = old_mod_home

    def test_cross_folder_stage_start_session_scoping_and_closed_history(self):
        """Hotfix regression: cross-folder stage_start keeps caller conversation, $HOME never steals subdirs, closed runs stay out of Runs."""
        from modstage import antigravity_telemetry, history, registry, run, telemetry_service

        with tempfile.TemporaryDirectory() as tmp:
            ws_main = Path(tmp) / "Agentic_official"
            ws_ext = Path(tmp) / "Desktop" / "Launch-Kit"
            ws_main.mkdir(parents=True)
            ws_ext.mkdir(parents=True)

            # 1) stage_start in an external folder uses _caller_conv (same as stage_wait), never poisoning ownership
            class _FakeClient:
                peer = "antigravity:test"
                session_id = "sess-1"

                def call(self, method, path, body=None, **_kw):
                    if path == "/runs" and method == "POST":
                        return {"id": "run-ext-1", **body}
                    if path.startswith("/runs/run-ext-1/wait"):
                        return {"id": "run-ext-1", "status": "idle", "final_text": "done"}
                    if path == "/runs/run-ext-1/close":
                        return {"ok": "closed"}
                    if path == "/history/run-ext-1/dismiss":
                        return {"ok": "dismissed"}
                    return {"ok": True}

            pool = mcp_app.SessionPool()
            fake = _FakeClient()

            def _fake_active(ws=""):
                if ws and os.path.realpath(ws) == os.path.realpath(str(ws_ext)):
                    return "stale-home-conv"
                return "conv-main-75f0"

            with mock.patch.object(mcp_app, "POOL", pool), \
                 mock.patch.object(pool, "for_cwd", return_value=fake), \
                 mock.patch.object(pool, "for_run", return_value=fake), \
                 mock.patch.object(mcp_app.antigravity_telemetry, "active_conversation_id", side_effect=_fake_active), \
                 mock.patch.dict(os.environ, {"ANTIGRAVITY_WORKSPACE": str(ws_main)}):
                started = mcp_app.handle_tool("stage_start", {"engine": "grok", "prompt": "audit", "cwd": str(ws_ext)})
                self.assertFalse(started["isError"])
                self.assertEqual(started["structuredContent"]["host_session_id"], "conv-main-75f0")
                # stage_wait from the same conversation MUST NOT refuse its own run
                waited = mcp_app.handle_tool("stage_wait", {"run_id": "run-ext-1", "timeout_s": 5})
                self.assertFalse(waited["isError"])

            # 2) telemetry_service reports session_other_workspace_count when a live run in active session is in another folder
            snap = telemetry_service.build_snapshot(
                [
                    {
                        "id": "run-ext-1",
                        "engine": "grok",
                        "cwd": str(ws_ext),
                        "host_session_id": "conv-main-75f0",
                        "status": "running",
                        "usage": {},
                    }
                ],
                Path(tmp),
                owner_surface="antigravity",
                workspace=str(ws_main),
                merge_history=False,
                host_telemetry_fn=lambda _ws, conversation_id="": {
                    "available": True,
                    "conversation_id": "conv-main-75f0",
                    "workspace": str(ws_main),
                    "title": "Main",
                    "recent_sessions": [],
                    "subagent_runs": [],
                },
            )
            self.assertEqual(snap["telemetry"]["scope"]["session_other_workspace_count"], 1)

            # 3) Closing a live CLI archives it into Completed (preserving spend/metrics); dismissing removes it
            hist_home = Path(tmp) / "hist_home"
            hist_home.mkdir()
            old_runs_dir = run.RUNS_DIR
            run.RUNS_DIR = hist_home / "runs"
            try:
                spec = dict(next(a for a in registry.BUILTIN if a["id"] == "grok"))
                r_closed = run.Run(spec, "closed cli", str(ws_main), "grok", "Closed run", host_session_id="conv-main-75f0")
                r_closed.set(status="done", activity="closed")
                r_closed.close_log()
                archived = history.list_runs(hist_home, antigravity_only=True)
                self.assertEqual(len(archived), 1)
                self.assertTrue(archived[0]["archived"])
                history.dismiss_run(hist_home, r_closed.id)
                self.assertEqual(history.list_runs(hist_home, antigravity_only=True), [])
            finally:
                run.RUNS_DIR = old_runs_dir

            # 4) $HOME conversation in Antigravity summaries DB must NEVER match a subdirectory via enclosing match
            ag_dir = Path(tmp) / "ag_home"
            ag_dir.mkdir()
            db_path = ag_dir / "conversation_summaries.db"
            home_real = os.path.realpath(str(Path.home()))
            con = sqlite3.connect(str(db_path))
            con.execute(
                "CREATE TABLE conversations (id TEXT, title TEXT, step_count INTEGER, last_modified_time TEXT, workspace_uris TEXT)"
            )
            con.execute(
                "INSERT INTO conversations VALUES (?, ?, ?, ?, ?)",
                ("stale-home-id", "Old Home", 5, "2026-11-30T00:00:00Z", json.dumps([f"file://{home_real}"])),
            )
            con.commit()
            con.close()
            sub_under_home = os.path.join(home_real, "Desktop", "NonExistentSubdirForTest")
            with mock.patch.object(antigravity_telemetry, "AGY_DATA_DIR", ag_dir):
                res = antigravity_telemetry.collect_host_telemetry(workspace=sub_under_home, conversation_id="")
                self.assertNotEqual(res.get("conversation_id"), "stale-home-id")

    def test_running_conversation_beats_newer_idle_and_cli_children(self):
        with tempfile.TemporaryDirectory() as tmp:
            gemini_root = Path(tmp) / ".gemini"
            app_dir = gemini_root / "antigravity"
            cli_dir = gemini_root / "antigravity-cli"
            ws_dir = Path(tmp) / "varun-world"
            app_dir.mkdir(parents=True)
            cli_dir.mkdir(parents=True)
            ws_dir.mkdir(parents=True)

            app_db = app_dir / "conversation_summaries.db"
            con = sqlite3.connect(str(app_db))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT, title TEXT, step_count INTEGER, last_modified_time TEXT, "
                "workspace_uris TEXT, parent_conversation_id TEXT, status TEXT, not_fully_idle INTEGER)"
            )
            ws_uri = json.dumps([f"file://{os.path.realpath(str(ws_dir))}"])
            # Newer IDLE pinned chat (previously hijacked active_conversation_id)
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                ("idle-pinned", "December Series Video Planning", 40, "2026-12-16 15:57:45+00:00", ws_uri, "CASCADE_RUN_STATUS_IDLE", 0),
            )
            # Headless antigravity-cli child spawned by ModStage (also RUNNING, newer timestamp)
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                ("cli-child-1", "", 5, "2026-12-16 15:58:00+00:00", ws_uri, "CASCADE_RUN_STATUS_RUNNING", 1),
            )
            # Actual RUNNING desktop App conversation
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                ("app-running", "Anti-Gravity Setup And Decision Model", 18, "2026-12-16 14:08:22+00:00", ws_uri, "CASCADE_RUN_STATUS_RUNNING", 1),
            )
            con.commit()
            con.close()

            cli_db = cli_dir / "conversation_summaries.db"
            con_cli = sqlite3.connect(str(cli_db))
            con_cli.execute("CREATE TABLE conversation_summaries (conversation_id TEXT)")
            con_cli.execute("INSERT INTO conversation_summaries VALUES (?)", ("cli-child-1",))
            con_cli.commit()
            con_cli.close()

            with mock.patch.object(antigravity_telemetry, "AGY_DATA_DIR", app_dir):
                self.assertEqual(antigravity_telemetry.active_conversation_id(""), "app-running")
                self.assertEqual(antigravity_telemetry.active_conversation_id(str(ws_dir)), "app-running")
                self.assertEqual(antigravity_telemetry.running_conversation_ids(), {"app-running"})

                # stage_start accepts verified RUNNING host_session_id, but still rejects IDLE/bogus spoofed IDs
                class _FakeClient:
                    peer = "antigravity:test"
                    def call(self, method, path, body=None, **_kw):
                        if path == "/runs" and method == "POST":
                            return {"id": "r-1", **(body or {})}
                        if path.startswith("/runs/r-1"):
                            return {"id": "r-1", "engine": "claude", "cwd": str(ws_dir), "status": "idle", "new_events": []}
                        return {"ok": True}

                pool = mcp_app.SessionPool()
                with mock.patch.object(mcp_app, "POOL", pool), \
                     mock.patch.object(pool, "for_cwd", return_value=_FakeClient()), \
                     mock.patch.object(pool, "for_run", return_value=_FakeClient()):
                    ok = mcp_app.handle_tool("stage_start", {
                        "engine": "claude", "prompt": "hi", "cwd": str(ws_dir), "host_session_id": "app-running",
                    })
                    self.assertEqual(ok["structuredContent"]["host_session_id"], "app-running")
                    spoof = mcp_app.handle_tool("stage_start", {
                        "engine": "claude", "prompt": "hi", "cwd": str(ws_dir), "host_session_id": "idle-pinned",
                    })
                    self.assertEqual(spoof["structuredContent"]["host_session_id"], "app-running")

                    # Two concurrent RUNNING App tabs: newer tab-2 does NOT lock out tab-1 from its own runs
                    con2 = sqlite3.connect(str(app_db))
                    con2.execute(
                        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                        ("app-running-2", "Second Running Tab", 10, "2026-12-16 16:00:00+00:00", ws_uri, "CASCADE_RUN_STATUS_RUNNING", 1),
                    )
                    con2.commit()
                    con2.close()
                    st = mcp_app.handle_tool("stage_status", {"run_id": "r-1", "host_session_id": "app-running"})
                    self.assertFalse(st["isError"])
                    wt = mcp_app.handle_tool("stage_wait", {"run_id": "r-1", "timeout_s": 1, "host_session_id": "app-running"})
                    self.assertFalse(wt["isError"])
                    # Tab 2 still cannot access Tab 1's run without passing Tab 1's verified running ID
                    refused = mcp_app.handle_tool("stage_status", {"run_id": "r-1"})
                    self.assertTrue(refused["isError"])

    def test_auto_mode_prefers_session_with_live_runs_and_resolves_workspace(self):
        from modstage import telemetry_service
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "antigravity"
            ws_main = Path(tmp) / "varun-world"
            ws_other = Path(tmp) / "Documents"
            app_dir.mkdir(parents=True)
            ws_main.mkdir(parents=True)
            ws_other.mkdir(parents=True)

            app_db = app_dir / "conversation_summaries.db"
            con = sqlite3.connect(str(app_db))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT, title TEXT, step_count INTEGER, last_modified_time TEXT, "
                "workspace_uris TEXT, parent_conversation_id TEXT, status TEXT, not_fully_idle INTEGER)"
            )
            ws_main_uri = json.dumps([f"file://{os.path.realpath(str(ws_main))}"])
            ws_other_uri = json.dumps([f"file://{os.path.realpath(str(ws_other))}"])
            # Newer RUNNING chat with 0 ModStage runs (previously blanked the Stage)
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                ("sess-empty", "Fix Truncation Bug", 12, "2026-12-17 04:16:00+00:00", ws_main_uri, "CASCADE_RUN_STATUS_RUNNING", 1),
            )
            # Slightly older RUNNING chat with 3 active working ModStage runs
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                ("sess-work", "Anti-Gravity Setup And Decision Model", 24, "2026-12-17 04:15:30+00:00", ws_main_uri, "CASCADE_RUN_STATUS_RUNNING", 1),
            )
            # Idle session in another project
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                ("sess-doc", "Docs Session", 5, "2026-12-17 03:00:00+00:00", ws_other_uri, "CASCADE_RUN_STATUS_IDLE", 0),
            )
            con.commit()
            con.close()

            live_runs = [
                {"id": "r1", "engine": "grok", "cwd": os.path.realpath(str(ws_main)), "host_session_id": "sess-work", "status": "running", "started_at": 100, "usage": {}},
                {"id": "r2", "engine": "antigravity", "cwd": os.path.realpath(str(ws_main)), "host_session_id": "sess-work", "status": "running", "started_at": 101, "usage": {}},
                {"id": "r3", "engine": "claude", "cwd": os.path.realpath(str(ws_main)), "host_session_id": "sess-work", "status": "running", "started_at": 102, "usage": {}},
                {"id": "r4", "engine": "codex", "cwd": os.path.realpath(str(ws_other)), "host_session_id": "sess-doc", "status": "done", "started_at": 50, "usage": {}},
            ]

            with mock.patch.object(antigravity_telemetry, "AGY_DATA_DIR", app_dir):
                # 1) Auto workspace + Auto session picks sess-work (3 live runs) instead of empty newer sess-empty
                snap = telemetry_service.build_snapshot(
                    live_runs, Path(tmp), owner_surface="antigravity", workspace="", conversation_id="", merge_history=False,
                )
                self.assertEqual(snap["active_session_id"], "sess-work")
                self.assertEqual({r["id"] for r in snap["scoped_runs"]}, {"r1", "r2", "r3"})
                scope = snap["telemetry"]["scope"]
                self.assertEqual(scope["workspace_mode"], "auto")
                self.assertEqual(scope["resolved_workspace_label"], "varun-world")
                self.assertEqual(scope["label"], "varun-world")
                rs_running = {rs["id"]: rs["running"] for rs in snap["telemetry"]["host_session"]["recent_sessions"]}
                self.assertTrue(rs_running["sess-work"])
                self.assertTrue(rs_running["sess-empty"])
                self.assertFalse(rs_running["sess-doc"])

                # 2) Explicit All workspaces (__all__) preserves "All workspaces" label and does not normalize __all__ as a path
                snap_all = telemetry_service.build_snapshot(
                    live_runs, Path(tmp), owner_surface="antigravity", workspace="__all__", conversation_id="__all__", merge_history=False,
                )
                self.assertEqual(snap_all["telemetry"]["scope"]["workspace_mode"], "all")
                self.assertEqual(snap_all["telemetry"]["scope"]["label"], "All workspaces")
                self.assertEqual(len(snap_all["scoped_runs"]), 4)

                # 3) Explicitly pinning sess-empty respects the user's manual selection
                snap_pin = telemetry_service.build_snapshot(
                    live_runs, Path(tmp), owner_surface="antigravity", workspace="", conversation_id="sess-empty", merge_history=False,
                )
                self.assertEqual(snap_pin["active_session_id"], "sess-empty")
                self.assertEqual(snap_pin["scoped_runs"], [])

                # 4) Switching to another project (Documents) auto-selects latest active session in Documents
                snap_doc = telemetry_service.build_snapshot(
                    live_runs, Path(tmp), owner_surface="antigravity", workspace=str(ws_other), conversation_id="", merge_history=False,
                )
                self.assertEqual(snap_doc["active_session_id"], "sess-doc")
                self.assertEqual(snap_doc["telemetry"]["scope"]["label"], "Documents")
                self.assertEqual([r["id"] for r in snap_doc["scoped_runs"]], ["r4"])

    def test_antigravity_modstage_1m_override_and_helium(self):
        from modstage import acp, antigravity_telemetry, coordination, registry, run

        agy_spec = dict(next(a for a in registry.BUILTIN if a["id"] == "antigravity"))
        muse_spec = dict(next(a for a in registry.BUILTIN if a["id"] == "muse"))
        codex_spec = dict(next(a for a in registry.BUILTIN if a["id"] == "codex"))
        grok_spec = dict(next(a for a in registry.BUILTIN if a["id"] == "grok"))

        with tempfile.TemporaryDirectory() as tmp:
            old_runs_dir = run.RUNS_DIR
            run.RUNS_DIR = Path(tmp) / "runs"
            created_runs: list[run.Run] = []
            def _mk(spec, model=None, label="t"):
                r = run.Run(spec, "test", tmp, model, label)
                created_runs.append(r)
                return r
            try:
                r_agy = _mk(agy_spec, "gemini-helium-high", "agy-1m")
                r_muse = _mk(muse_spec, None, "muse-untouched")
                r_codex = _mk(codex_spec, None, "codex-untouched")
                r_grok = _mk(grok_spec, None, "grok-untouched")

                # 1) Non-Antigravity engines stay 100% untouched (empty antigravity_env, pure MODSTAGE_* agent_env)
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("AGY_CLI_AUTO_COMPACT_OVERRIDE", None)
                    self.assertEqual(coordination.antigravity_env(r_muse), {})
                    self.assertEqual(coordination.antigravity_env(r_codex), {})
                    self.assertEqual(coordination.antigravity_env(r_grok), {})
                    self.assertTrue(all(k.startswith("MODSTAGE_") for k in coordination.agent_env(r_agy)))

                    # Antigravity gets 85% default auto-compaction override out of the box
                    self.assertEqual(coordination.antigravity_env(r_agy), {"AGY_CLI_AUTO_COMPACT_OVERRIDE": "85%"})

                # Explicit user override in environment still wins
                with mock.patch.dict(os.environ, {"AGY_CLI_AUTO_COMPACT_OVERRIDE": "80%"}, clear=False):
                    self.assertEqual(coordination.antigravity_env(r_agy), {"AGY_CLI_AUTO_COMPACT_OVERRIDE": "80%"})

                # 2) AcpAdapter passes AGY_CLI_AUTO_COMPACT_OVERRIDE ONLY for Antigravity, never for Grok,
                #    and seeds 1,048,576 (1M) for Carbon, Neon, and Helium when session/new omits _meta.
                captured_envs: dict[str, dict] = {}

                class _FakeRpc:
                    def __init__(self, argv, cwd, **kw):
                        captured_envs[str(argv[0])] = dict(kw.get("env") or {})

                    def call(self, method, params, timeout=90):
                        if method == "initialize":
                            return {"agentInfo": {"name": "fake"}}
                        if method == "session/new":
                            return {
                                "sessionId": "sid-1",
                                "models": {
                                    "currentModelId": "gemini-4-neon-high",
                                    "availableModels": [
                                        {"modelId": "gemini-4-carbon-high", "_meta": None},
                                        {"modelId": "gemini-4-neon-high", "_meta": None},
                                        {"modelId": "gemini-helium-high", "_meta": None},
                                        {"modelId": "claude-opus-5-5-high", "_meta": None},
                                    ],
                                },
                            }
                        return {}

                    def notify(self, *a, **k):
                        pass

                    def close(self):
                        pass

                with mock.patch.dict(os.environ, {}, clear=False), \
                     mock.patch.object(acp, "StdioRpc", _FakeRpc), \
                     mock.patch.object(acp.AcpAdapter, "_prompt"):
                    os.environ.pop("AGY_CLI_AUTO_COMPACT_OVERRIDE", None)
                    ad_agy = acp.AcpAdapter(r_agy)
                    ad_agy.start()
                    self.assertEqual(captured_envs["agy"].get("AGY_CLI_AUTO_COMPACT_OVERRIDE"), "85%")
                    self.assertEqual(r_agy.usage["context_window"], 1_048_576)

                    # Switching to Claude inside Antigravity ACP seeds 200_000
                    r_agy_cl = _mk(agy_spec, "claude-opus-5-5-high", "agy-cl")
                    ad_agy_cl = acp.AcpAdapter(r_agy_cl)
                    ad_agy_cl.start()
                    self.assertEqual(r_agy_cl.usage["context_window"], 200_000)

                    # Non-Antigravity ACP engine (Grok) never receives AGY_CLI_AUTO_COMPACT_OVERRIDE or fake 1M seed
                    ad_grok = acp.AcpAdapter(r_grok)
                    self.assertNotIn("AGY_CLI_AUTO_COMPACT_OVERRIDE", captured_envs["grok"])
                    self.assertIsNone(r_grok.usage["context_window"])

                # 3) antigravity_telemetry supports Gemini Helium + Carbon/Neon+Helium Orchestrator pairs + CLI 1M transcripts
                self.assertEqual(antigravity_telemetry._context_window_for("gemini-helium-xhigh"), 512_000)
                self.assertTrue(antigravity_telemetry._is_orch_pair("gemini-4-neon-high", "gemini-helium-high"))
                self.assertTrue(antigravity_telemetry._is_orch_pair("gemini-4-carbon-high", "gemini-helium-xhigh"))
                cli_tpath = Path(tmp) / "antigravity-cli" / "brain" / "c1" / ".system_generated" / "logs" / "transcript.jsonl"
                cli_tpath.parent.mkdir(parents=True, exist_ok=True)
                cli_tpath.write_text(
                    json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "input_tokens": 20_000, "cache_read_tokens": 80_000, "output_tokens": 1_000}) + "\n",
                    encoding="utf-8",
                )
                antigravity_telemetry._TRANSCRIPT_CACHE.clear()
                res_cli = antigravity_telemetry._parse_transcript(cli_tpath)
                self.assertEqual(res_cli["context_window"], 1_048_576)
            finally:
                for cr in created_runs:
                    cr.close_log()
                run.RUNS_DIR = old_runs_dir


if __name__ == "__main__":
    unittest.main()
