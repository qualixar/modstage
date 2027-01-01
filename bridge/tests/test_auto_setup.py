"""The person's Auto setting, Hermes's whole command list, the per-session panel and `modstage-cli setup`."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakes import Harness, make_run
from modstage import commands, hermes_commands, mcp_app, server, settings, setup_hosts, ui_host
from test_media import OverHttp


class Home(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        patch = mock.patch.dict(os.environ, {"MODSTAGE_HOME": self.home})
        patch.start()
        self.addCleanup(patch.stop)


class AutoSetting(Home):
    def start(self, **body):
        with mock.patch.object(server.shutil, "which", return_value="/bin/x"), mock.patch.object(server, "_boot"):
            return server.start_run({"engine": "grok", "prompt": "hi", "cwd": self.home, **body}, "me")

    def test_it_applies_to_new_runs_and_a_named_mode_wins(self):
        self.assertEqual(self.start().autonomy, "ask")
        settings.save({"autonomy": "auto"})
        self.assertEqual(self.start().autonomy, "auto")
        self.assertEqual(self.start(autonomy="ask").autonomy, "ask")
        with self.assertRaises(ValueError):
            settings.save({"autonomy": "yes"})
        Path(self.home, "settings.json").write_text("{broken")
        self.assertEqual(settings.load()["autonomy"], "ask")

    def test_no_tool_a_model_can_call_changes_it(self):
        names = [t["name"] for t in mcp_app._tools() if t.get("_meta") != mcp_app.APP_ONLY]
        self.assertFalse([n for n in names if "setting" in n or "autonomy" in n])
        for tool in ("app_settings", "app_autonomy"):
            self.assertIn("nonce", mcp_app.handle_tool(tool, {"autonomy": "auto", "run_id": "x"})["content"][0]["text"])

    def test_auto_from_here_allows_what_waits_but_not_a_question_or_a_claimed_file(self):
        run = make_run("codex")
        said = []
        run.request_approval("command", "ls", "", said.append)
        run.request_question("Which?", [{"id": "a", "header": "", "text": "Which?", "options": [], "multi": False,
                                         "free": True, "type": "text", "required": True}], said.append)
        with mock.patch("modstage.claims.BOARD.conflict_note", return_value="held by grok"):
            run.request_approval("edit", "a.py", "", said.append, ["a.py"])
        run.go_auto(True)
        self.assertEqual(said, ["allow"])
        self.assertEqual(len(run.pending), 2)
        run.request_approval("command", "pwd", "", said.append)
        self.assertEqual(said, ["allow", "allow"])

    def test_a_question_in_an_auto_run_waits_a_minute_not_ten(self):
        waits = []
        with mock.patch("modstage.run.threading.Timer", side_effect=lambda s, f: waits.append(s) or mock.Mock()):
            for mode in ("auto", "ask"):
                make_run("codex", autonomy=mode).request_question("q", [{"id": "a", "header": "", "text": "q"}], lambda a: None)
        self.assertEqual(waits, [60, 600])


class HermesCommands(unittest.TestCase):
    ROWS = [commands.entry("plan", "Plan"), commands.entry("yolo", "No approvals"), commands.entry("gsap", "Motion", path="/s/gsap/SKILL.md")]

    def test_the_whole_list_is_offered_and_a_switched_off_skill_starts_from_its_file(self):
        h = Harness("hermes")
        self.addCleanup(h.stop)
        h.started()
        h.end_turn()
        with mock.patch.object(hermes_commands, "catalog", return_value=self.ROWS), \
                mock.patch("modstage.acp.threading", mock.Mock(Thread=lambda target, daemon: mock.Mock(start=target))):
            h.adapter._notify({"method": "session/update", "params": {"update": {
                "sessionUpdate": "available_commands_update", "availableCommands": [{"name": "help", "description": "Help"}]}}})
        self.assertEqual([c["name"] for c in commands.listing(h.run)], ["help", "plan", "gsap"])
        h.adapter.command("gsap", "a bouncing ball")
        h.end_turn()
        sent = [p for m, p in h.rpc.calls if m == "session/prompt"][-1]["prompt"][0]["text"]
        self.assertIn("Read /s/gsap/SKILL.md in full", sent)
        self.assertIn("a bouncing ball", sent)
        self.assertEqual([e["text"] for e in h.run.events if e["kind"] == "you"][-1], "/gsap a bouncing ball")
        h.adapter.command("plan", "")
        h.end_turn()
        self.assertEqual([p for m, p in h.rpc.calls if m == "session/prompt"][-1]["prompt"][0]["text"], "/plan")

    def test_closing_a_working_agent_cancels_its_turn_before_ending_the_process(self):
        h = Harness("hermes")
        self.addCleanup(h.stop)
        h.started()
        self.assertTrue(h.adapter.in_flight)
        h.adapter.send("and then this")
        order = []
        with mock.patch("modstage.acp.CANCEL_WAIT_S", 0.1), \
                mock.patch.object(h.rpc, "notify", side_effect=lambda m, p=None: order.append(m), create=True), \
                mock.patch.object(h.rpc, "close", side_effect=lambda: order.append("process ended"), create=True):
            h.adapter.close()
        self.assertEqual(order, ["session/cancel", "process ended"])
        self.assertFalse(h.adapter.held)

    def test_no_hermes_install_means_no_extra_commands(self):
        with mock.patch.object(hermes_commands, "_hermes_home", return_value=Path(tempfile.mkdtemp())), \
                mock.patch.dict(hermes_commands._cache, {"rows": [], "at": 0}):
            self.assertEqual(hermes_commands.catalog(), [])


class SessionPanel(unittest.TestCase):
    def test_a_link_opens_this_sessions_panel_once(self):
        OverHttp.setUp(self)
        port = self.httpd.server_address[1]
        home = os.environ["MODSTAGE_HOME"]
        Path(home).mkdir(exist_ok=True)
        Path(home, "token").write_text("t" * 48)
        self.addCleanup(ui_host.stop_all)
        first = ui_host.open_for(self.key, "", f"http://127.0.0.1:{port}")
        second = ui_host.open_for(self.key, "", f"http://127.0.0.1:{port}")
        self.assertEqual(first.split("?")[0], second.split("?")[0])
        self.assertNotIn(self.key, first)

        def request(url, method="GET", path=None, **headers):
            host, _, rest = url.removeprefix("http://").partition("/")
            conn = http.client.HTTPConnection(host)
            conn.request(method, path or f"/{rest}", body=b"{}" if method == "POST" else None, headers=headers)
            res = conn.getresponse()
            return res, res.read()

        res, _ = request(first)
        cookie = res.getheader("Set-Cookie").split(";")[0]
        self.assertEqual(request(first)[0].status, 401)  # used
        self.assertEqual(request(second)[0].status, 303)
        res, body = request(first, "POST", "/api/app_state", Cookie=cookie, Origin=first.split("/?")[0])
        self.assertEqual([r["id"] for r in json.loads(body)["runs"]], [self.run_.id])


class Setup(Home):
    def test_each_app_is_added_with_its_own_command_and_backed_up(self):
        base = Path(tempfile.mkdtemp())
        calls, plugins = [], True

        def run(argv, **kw):
            calls.append(argv)
            if argv[1:3] == ["plugin", "add"] and plugins:
                with (base / ".codex/config.toml").open("a") as f:
                    f.write(f'[plugins."{argv[3]}"]\n')
            if argv[1:3] == ["mcp", "add"]:
                with (base / ".codex/config.toml").open("a") as f:
                    f.write("# modstage-mcp-app\n")
            return subprocess.CompletedProcess(argv, 0 if plugins or "plugin" not in argv else 2, "", "")

        (base / ".codex").mkdir()
        (base / ".codex/config.toml").write_text("model = 1\n")
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(base / ".codex")}), \
                mock.patch.object(setup_hosts.shutil, "which", side_effect=lambda e: "/bin/codex" if e == "codex" else None), \
                mock.patch.object(setup_hosts.subprocess, "run", side_effect=run), mock.patch("builtins.print"):
            self.assertEqual(setup_hosts.main(["codex", "hermes"]), 0)
            as_plugin, calls[:], plugins = list(calls), [], False
            self.assertEqual(setup_hosts.main(["codex"]), 0)
            self.assertEqual(setup_hosts.main(["codex"]), 0)
            self.assertEqual(setup_hosts.main(["emacs"]), 2)
        app = Path(self.home, "app")
        self.assertEqual([c[1:] for c in as_plugin], [
            ["plugin", "remove", "modstage@qualixar-modstage"], ["plugin", "marketplace", "remove", "qualixar-modstage"],
            ["plugin", "marketplace", "add", str(app)], ["plugin", "add", "modstage@qualixar-modstage"]])
        for name in ("codex/.codex-plugin/plugin.json", "codex/skills/modstage/SKILL.md", "codex/servers.json", ".agents/plugins/marketplace.json"):
            self.assertTrue((app / name).is_file(), name)
        calls = [c for c in calls if c[1] == "mcp"]  # a Codex without plugins gets the MCP server alone
        self.assertEqual(calls[0], ["/bin/codex", "mcp", "add", "modstage", "--env", "MODSTAGE_HOST=codex", "--", "bash",
                                    str(app / "antigravity/bin/modstage-mcp-app")])
        self.assertEqual([c[2] for c in calls], ["add", "remove", "add"])  # a second run replaces, never doubles
        self.assertTrue((app / "bridge/modstage/server.py").is_file())
        self.assertTrue((app / "antigravity/panel.html").is_file())
        self.assertEqual(next(Path(self.home, "backups").iterdir()).read_text().splitlines()[0], "model = 1")

    def test_an_app_that_does_not_draw_the_panel_gets_neither_its_tools_nor_its_key(self):
        asks = [("tools/list", {}), ("resources/list", {}), ("resources/read", {"uri": mcp_app.APP_URI}),
                ("tools/call", {"name": "app_settings", "arguments": {"autonomy": "auto"}}),
                ("tools/call", {"name": "app_state", "arguments": {}}), ("initialize", {})]
        lines = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p}) + "\n" for i, (m, p) in enumerate(asks))
        root = Path(__file__).resolve().parents[1]
        for host in ("hermes", "codex", "opencode", "qoder"):
            env = {**os.environ, "PYTHONPATH": str(root), "MODSTAGE_HOST": host}
            env.pop("MODSTAGE_RUN_TOKEN", None)
            out = subprocess.run(["python3", "-m", "modstage.mcp_app"], input=lines, capture_output=True, text=True, env=env).stdout
            got = {r["id"]: r for r in map(json.loads, out.splitlines())}
            names = [t["name"] for t in got[0]["result"]["tools"]]
            self.assertIn("open_modstage", names)
            self.assertFalse([n for n in names if n.startswith("app_")], host)
            for refused in (1, 2, 3, 4):
                self.assertIn("error", got[refused], f"{host}: {asks[refused]}")
            self.assertNotIn("resources", got[5]["result"]["capabilities"])
            self.assertNotIn("ms-nonce", out)
        self.assertFalse(Path(self.home, "settings.json").exists())
        self.assertTrue([t for t in mcp_app.offered_tools("antigravity") if t["name"] == "app_settings"])

    def test_a_model_is_not_given_the_same_answer_twice(self):
        both = {"content": [{"type": "text", "text": "2 runs"}], "structuredContent": {"runs": [1, 2]}, "isError": False}
        self.assertEqual(mcp_app.for_model("codex", "stage_status", both), {"content": both["content"], "isError": False})
        self.assertIs(mcp_app.for_model("antigravity", "stage_status", both), both)  # its panel reads them
        self.assertIn("structuredContent", both, "the caller's own copy is untouched")

    def test_the_codex_skill_reads_as_yaml_and_is_short_enough_to_be_listed_whole(self):
        text = Path(__file__).resolve().parents[2].joinpath("codex/skills/modstage/SKILL.md").read_text()
        about = next(line for line in text.splitlines() if line.startswith("description: "))[len("description: "):]
        self.assertNotIn(": ", about, "a colon breaks the header")
        self.assertLessEqual(len(about), 160)

    def test_a_linked_antigravity_plugin_is_left_alone(self):
        home = Path(tempfile.mkdtemp())
        plugin = home / ".gemini/config/plugins/modstage"
        plugin.mkdir(parents=True)
        (plugin / "bridge").symlink_to(self.home)
        with mock.patch.object(setup_hosts.Path, "home", return_value=home), mock.patch.object(setup_hosts, "_run") as ran:
            self.assertIn("left as it is", setup_hosts.add_to("antigravity", Path(self.home)))
        ran.assert_not_called()

    def test_inside_an_agent_modstage_started_it_serves_only_the_board(self):
        ask = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n'
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "PYTHONPATH": str(root), "MODSTAGE_HOST": "codex"}

        def tools(**extra):
            out = subprocess.run(["python3", "-m", "modstage.mcp_app"], input=ask, capture_output=True, text=True, env={**env, **extra})
            return {t["name"] for t in json.loads(out.stdout)["result"]["tools"]}
        self.assertIn("stage_start", tools())
        nested = tools(MODSTAGE_RUN_TOKEN="x")
        self.assertIn("stage_claim", nested)
        self.assertNotIn("stage_start", nested)


if __name__ == "__main__":
    unittest.main()
