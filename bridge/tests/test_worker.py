"""Worker setup: what a light start leaves out, and above all what it never leaves out."""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modstage import cli_stream, coordination, run as run_mod, settings, worker  # noqa: E402

GUARD = {"hooks": [{"type": "command", "command": "guard.sh"}], "matcher": "Bash"}


class FakeRun:
    def __init__(self, engine="claude", setup="worker", tools=(), cwd="/tmp", owns=()):
        self.id, self.engine, self.setup, self.tools = "r1", engine, setup, list(tools)
        self.cwd, self.owns, self.board_token, self.said = cwd, list(owns), "t", []
        self.spec, self.autonomy, self.model, self.effort, self.prompt = {"id": engine, "name": engine}, "auto", None, "", "x"

    def add(self, kind, text, **_):
        self.said.append((kind, text))


class WorkerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = {"HOME": str(self.home), "MODSTAGE_HOME": str(self.home / ".modstage")}
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME", "GROK_AUTH_PATH"):
            os.environ.pop(name, None) if name in os.environ else None
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, path, data):
        f = self.home / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(data if isinstance(data, str) else json.dumps(data))
        return f

    # ---- protections stay ----

    def test_claude_keeps_guards_and_permissions_and_drops_the_talking_parts(self):
        self.put(".claude/settings.json", {"permissions": {"deny": ["Bash(rm -rf ~)"]}, "env": {"A": "1"}, "enabledPlugins": {"x@y": True},
                                           "skillOverrides": {"s": "off"}, "hooks": {"PreToolUse": [GUARD], "SessionStart": [GUARD], "UserPromptSubmit": [GUARD]}})
        args, path = worker.claude_args(FakeRun())
        self.addCleanup(os.unlink, path)
        given = json.loads(Path(path).read_text())
        self.assertEqual(given, {"permissions": {"deny": ["Bash(rm -rf ~)"]}, "env": {"A": "1"}, "hooks": {"PreToolUse": [GUARD]}})
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(args[:4], ["--setting-sources", "project,local", "--settings", path])

    def test_a_settings_file_that_cannot_be_read_means_a_full_start_not_one_without_guards(self):
        self.put(".claude/settings.json", "{broken")
        r = FakeRun()
        self.assertIsNone(worker.prepared(r, lambda: worker.claude_args(r)))
        self.assertEqual(r.setup, "full")
        self.assertIn("light start was not possible", r.said[0][1])

    def test_antigravity_keeps_permission_rules_and_guards_and_links_the_sign_in(self):
        token = self.put(".gemini/antigravity-cli/antigravity-oauth-token", "secret")
        self.put(".gemini/config/config.json", {"plugins": {"a": 1}, "userSettings": {"globalPermissionGrants": {"deny": ["command(rm)"]}}})
        self.put(".gemini/config/hooks.json", {"mine": {"PreToolUse": [GUARD], "SessionStart": [GUARD]}, "talk": {"PreInvocation": [GUARD]}})
        for _ in range(2):  # a second run finds the folder there
            ours = worker.antigravity_dir()
        self.assertEqual(json.loads((ours / "config/config.json").read_text()), {"userSettings": {"globalPermissionGrants": {"deny": ["command(rm)"]}}})
        self.assertEqual(json.loads((ours / "config/hooks.json").read_text()), {"mine": {"PreToolUse": [GUARD]}})
        link = ours / "antigravity-cli/antigravity-oauth-token"
        self.assertTrue(link.is_symlink() and link.resolve() == token, "the sign-in is never copied")
        # the CLI may replace the link with a file when it refreshes: the next start links again
        link.unlink()
        link.write_text("stale copy")
        worker.antigravity_dir()
        self.assertTrue(link.is_symlink())
        self.assertEqual(token.read_text(), "secret")

    def test_antigravity_without_a_sign_in_file_starts_in_full(self):
        r = FakeRun("antigravity")
        self.assertIsNone(worker.prepared(r, worker.antigravity_dir))
        self.assertEqual(r.setup, "full")

    def test_grok_keeps_its_settings_and_sign_in_and_leaves_out_servers_plugins_and_rules(self):
        self.put(".grok/auth.json", "{}")
        self.put(".grok/AGENTS.md", "long rules")
        self.put(".grok/requirements.toml", "x = 1")
        self.put(".grok/config.toml", '[ui]\nyolo = false\n[mcp_servers.hub]\ncommand = "x"\n[mcp_servers.hub.env]\nK = "secret"\n[permission]\ndeny = ["Bash(rm *)"]\n[[marketplace.sources]]\nname = "z"\n[plugins]\nenabled = ["p"]\n')
        env = worker.grok_env()
        ours = Path(env["GROK_HOME"])
        text = (ours / "config.toml").read_text()
        self.assertIn('deny = ["Bash(rm *)"]', text)
        for gone in ("mcp_servers", "secret", "marketplace", "plugins"):
            self.assertNotIn(gone, text)
        self.assertFalse((ours / "AGENTS.md").exists())
        self.assertTrue((ours / "requirements.toml").is_symlink())
        self.assertEqual(env["GROK_AUTH_PATH"], str(self.home / ".grok/auth.json"))
        self.assertNotIn("GROK_CLAUDE_HOOKS_ENABLED", env, "a guard in Claude's hooks still runs")

    def test_grok_settings_over_several_lines_are_not_cut_up(self):
        self.put(".grok/auth.json", "{}")
        self.put(".grok/config.toml", 'a = """\n[plugins]\n"""\n')
        r = FakeRun("grok")
        self.assertIsNone(worker.prepared(r, worker.grok_env))
        self.assertEqual(r.setup, "full")

    def test_codex_turns_off_each_server_it_knows_but_not_its_hooks(self):
        self.put(".codex/config.toml", '[mcp_servers.a]\ncommand = "x"\n[mcp_servers."b-c"]\ncommand = "y"\n[mcp_servers.modstage]\ncommand = "z"\n')
        config = worker.codex_config(FakeRun("codex"))
        self.assertEqual(config["mcp_servers"], {"a": {"enabled": False}, "b-c": {"enabled": False}})
        self.assertNotIn("hooks", config["features"])
        self.assertFalse(config["skills"]["include_instructions"])

    # ---- one tool, by name ----

    def test_a_tool_is_found_by_server_or_plugin_name_and_an_unknown_one_is_refused(self):
        self.put(".claude.json", {"mcpServers": {"Files": {"command": "files", "args": ["a"]}, "web": {"type": "http", "url": "https://x"}}})
        root = self.home / "plug"
        self.put("plug/.claude-plugin/plugin.json", {"name": "reel-factory", "mcpServers": "./servers.json"})
        self.put("plug/servers.json", {"mcpServers": {"reel": {"command": "${CLAUDE_PLUGIN_ROOT}/reel", "args": ["mcp"]}}})
        self.put(".claude/plugins/installed_plugins.json", {"plugins": {"reel-factory@q": [{"installPath": str(root)}]}})
        found = worker.tools(FakeRun(tools=["files", "reel-factory"]))
        self.assertEqual(found["files"]["command"], "files")
        self.assertEqual(found["reel-factory"]["command"], f"{root}/reel")
        for missing in ("nope", "web"):  # a web server's sign-in lives in its own app
            with self.assertRaisesRegex(ValueError, missing):
                worker.tools(FakeRun(tools=[missing]))
        self.assertEqual(worker.codex_config(FakeRun("codex", tools=["files"]))["mcp_servers"]["files"]["enabled"], True)
        self.assertEqual(worker.acp_servers(FakeRun("antigravity", tools=["files"]))[0]["name"], "files")

    def test_an_agent_that_cannot_be_given_a_tool_says_so(self):
        from modstage import server
        with mock.patch.object(server.shutil, "which", return_value="/bin/x"), mock.patch.object(server, "_boot"), \
                self.assertRaisesRegex(ValueError, "start it without tools"):
            server.start_run({"engine": "muse", "prompt": "hi", "cwd": str(self.home), "tools": ["files"]}, "me")

    # ---- what it is told ----

    def test_the_persons_own_rules_reach_a_worker_and_only_a_worker(self):
        self.put(".modstage/worker.md", "Never post.")
        self.assertIn("Never post.", "\n".join(worker.brief(FakeRun())))
        self.assertEqual(worker.brief(FakeRun(setup="full")), [])
        self.assertEqual(worker.brief(FakeRun("muse")), [], "an engine with no light start is not told it started light")
        self.put(".modstage/worker.md", "x" * (worker.MAX_RULES + 1))
        r = FakeRun()
        self.assertIsNone(worker.prepared(r, dict))
        self.assertIn("longer than", r.said[0][1])

    def test_alone_it_skips_the_board_and_beside_others_it_does_not(self):
        r = FakeRun(cwd=str(self.home))
        with mock.patch("modstage.claims.BOARD.owners_brief", return_value=""):
            self.assertIn("skip the stage_* board tools", coordination.brief(r))
            with mock.patch("modstage.claims.BOARD.others", return_value=True):
                self.assertIn("call stage_join first", coordination.brief(r))
            self.assertIn("call stage_join first", coordination.brief(FakeRun(cwd=str(self.home), setup="full")))
            self.assertIn("call stage_join first", coordination.brief(FakeRun(cwd=str(self.home), owns=["a.py"])))

    # ---- the command line, and the setting ----

    def test_claude_command_and_its_files_are_cleaned_up(self):
        self.put(".claude/settings.json", {})
        spec = {"id": "claude", "name": "Claude", "command": ["claude"], "model_args": [], "auto_args": []}
        with mock.patch.object(run_mod, "RUNS_DIR", self.home / "runs"):
            r = run_mod.Run(spec, "hi", str(self.home), None, None, autonomy="auto", setup="worker")
            a = cli_stream.CliStreamAdapter(r)
            first = a._build_cmd("hi")
            one = first[first.index("--settings") + 1]
            second = a._build_cmd("again")
            two = second[second.index("--settings") + 1]
            self.assertFalse(os.path.exists(one))
            self.assertTrue(os.path.exists(two))
            a.close()
            self.assertFalse(os.path.exists(two))
            self.assertEqual(r.summary()["setup"], "worker")
            full = cli_stream.CliStreamAdapter(run_mod.Run(spec, "hi", str(self.home), None, None, autonomy="auto"))
            self.assertNotIn("--settings", full._build_cmd("hi"))
            full.close()

    def test_light_is_the_default_and_can_be_changed(self):
        self.assertEqual(settings.load()["setup"], "worker")
        self.assertEqual(settings.save({"setup": "full"})["setup"], "full")
        self.assertEqual(settings.load()["autonomy"], "ask", "changing one setting leaves the others")
        with self.assertRaises(ValueError):
            settings.save({"setup": "tiny"})


if __name__ == "__main__":
    unittest.main()
