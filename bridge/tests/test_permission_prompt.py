"""Issue #23: a headless `claude -p` run in Ask mode asked for permission in its chat, and there was nothing to
click. Its permission requests now reach the Needs-you inbox through `--permission-prompt-tool`, answered by the
person in the panel, and the CLI gets the answer in the form it expects."""

import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import make_run  # noqa: E402
from modstage import cli_stream, mcp_stdio, registry, server  # noqa: E402
from modstage.run import RUNS  # noqa: E402

TOOL = "mcp__modstage__permission_prompt"


def adapter(agent="claude", autonomy="ask"):
    run = make_run(agent, autonomy=autonomy)
    ad = cli_stream.CliStreamAdapter(run)
    run.adapter = ad
    return run, ad


def wait_for(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class Asking:
    """ask_permission in a thread, as the bridge's HTTP handler calls it."""

    def __init__(self, ad, body):
        self.out = None
        self.thread = threading.Thread(target=lambda: setattr(self, "out", ad.ask_permission(body)), daemon=True)
        self.thread.start()

    def result(self, timeout=5.0):
        self.thread.join(timeout)
        return self.out


class CommandLineTest(unittest.TestCase):
    def tearDown(self):
        for rid in list(RUNS):
            RUNS.pop(rid).adapter = None

    def test_ask_mode_claude_sends_its_permission_requests_to_modstage(self):
        run, ad = adapter()
        cmd = ad._build_cmd("hi")
        self.assertIn("--permission-prompt-tool", cmd)
        self.assertEqual(cmd[cmd.index("--permission-prompt-tool") + 1], TOOL)
        self.assertEqual(cmd[-2:], ["--", "hi"])  # the prompt stays last, after the separator
        cfg = json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text())["mcpServers"]["modstage"]
        self.assertEqual(cfg["env"]["MODSTAGE_PERMISSION_TOOL"], "1")
        self.assertGreaterEqual(cfg["timeout"], 600_000)  # the CLI never gives up before the person answers
        ad.close()

    def test_auto_mode_and_qoder_do_not_get_the_prompt_tool(self):
        _, auto = adapter(autonomy="auto")
        self.assertNotIn("--permission-prompt-tool", auto._build_cmd("hi"))
        _, qoder = adapter("qoder")
        cmd = qoder._build_cmd("hi")
        self.assertNotIn("--permission-prompt-tool", cmd)
        cfg = json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text())["mcpServers"]["modstage"]
        self.assertNotIn("MODSTAGE_PERMISSION_TOOL", cfg["env"])
        auto.close()
        qoder.close()

    def test_the_launcher_says_claude_asks_and_qoder_still_cannot(self):
        agents = registry.load()
        self.assertIn("waits in Needs you", registry._approval_note(agents["claude"]))
        self.assertIn("cannot prompt interactively", registry._approval_note(agents["qoder"]))


class AskPermissionTest(unittest.TestCase):
    def setUp(self):
        self.run, self.ad = adapter()

    def tearDown(self):
        self.ad.close()
        for rid in list(RUNS):
            RUNS.pop(rid).adapter = None

    def pending(self):
        return list(self.run.pending.values())

    def test_a_command_waits_in_needs_you_and_allow_lets_it_run(self):
        ask = Asking(self.ad, {"tool_name": "Bash", "input": {"command": "gh pr list --state open"}})
        self.assertTrue(wait_for(lambda: self.pending()))
        item = self.pending()[0]
        self.assertIn("gh pr list --state open", item["title"])
        self.assertTrue(self.run.summary()["waiting_on_user"])  # the NEEDS YOU tile counts it
        self.assertTrue(self.run.decide(item["id"], "allow", by="antigravity"))
        self.assertEqual(ask.result(), {"behavior": "allow"})

    def test_deny_tells_the_agent_not_to_retry(self):
        ask = Asking(self.ad, {"tool_name": "Bash", "input": {"command": "rm -rf build"}})
        self.assertTrue(wait_for(lambda: self.pending()))
        self.run.decide(self.pending()[0]["id"], "deny", by="panel")
        out = ask.result()
        self.assertEqual(out["behavior"], "deny")
        self.assertIn("denied", out["message"])

    def test_allow_for_this_run_covers_the_same_command_only(self):
        ask = Asking(self.ad, {"tool_name": "Bash", "input": {"command": "npm test"}})
        self.assertTrue(wait_for(lambda: self.pending()))
        self.run.decide(self.pending()[0]["id"], "allow_session", by="panel")
        self.assertEqual(ask.result(), {"behavior": "allow"})
        # the same command again: no new card
        self.assertEqual(self.ad.ask_permission({"tool_name": "Bash", "input": {"command": "npm test"}}),
                         {"behavior": "allow"})
        self.assertEqual(self.pending(), [])
        # a different command still asks
        other = Asking(self.ad, {"tool_name": "Bash", "input": {"command": "npm publish"}})
        self.assertTrue(wait_for(lambda: self.pending()))
        self.run.decide(self.pending()[0]["id"], "deny")
        self.assertEqual(other.result()["behavior"], "deny")

    def test_parallel_requests_all_reach_the_inbox(self):
        asks = [Asking(self.ad, {"tool_name": "Bash", "input": {"command": f"echo {i}"}}) for i in range(3)]
        self.assertTrue(wait_for(lambda: len(self.pending()) == 3))
        for item in self.pending():
            self.run.decide(item["id"], "allow")
        self.assertEqual([a.result() for a in asks], [{"behavior": "allow"}] * 3)

    def test_a_write_to_a_file_another_run_holds_is_refused_without_a_card(self):
        with mock.patch.object(self.run, "guard_write", return_value=(False, "api.py is held by codex")):
            out = self.ad.ask_permission({"tool_name": "Edit", "input": {"file_path": "api.py"}})
        self.assertEqual(out["behavior"], "deny")
        self.assertIn("held by codex", out["message"])
        self.assertEqual(self.pending(), [])

    def test_an_edit_card_names_the_file(self):
        ask = Asking(self.ad, {"tool_name": "Write", "input": {"file_path": "notes.md", "content": "x"}})
        self.assertTrue(wait_for(lambda: self.pending()))
        item = self.pending()[0]
        self.assertEqual(item["kind"], "edit")
        self.assertIn("notes.md", item["title"])
        self.run.decide(item["id"], "allow")
        self.assertEqual(ask.result(), {"behavior": "allow"})

    def test_stopping_the_run_releases_a_waiting_request_as_denied(self):
        ask = Asking(self.ad, {"tool_name": "Bash", "input": {"command": "sleep 1"}})
        self.assertTrue(wait_for(lambda: self.pending()))
        self.ad.close()
        self.assertEqual(ask.result(2)["behavior"], "deny")

    def test_no_answer_in_time_is_a_deny(self):
        with mock.patch.object(cli_stream, "APPROVAL_TIMEOUT_S", 0.05), \
                mock.patch("modstage.run.APPROVAL_TIMEOUT_S", 0.05):
            out = self.ad.ask_permission({"tool_name": "Bash", "input": {"command": "ls"}})
        self.assertEqual(out["behavior"], "deny")

    def test_an_auto_run_allows_at_once_and_qoder_does_not_take_requests(self):
        run, auto = adapter(autonomy="auto")
        self.assertEqual(auto.ask_permission({"tool_name": "Bash", "input": {}})["behavior"], "allow")
        self.assertEqual(run.pending, {})
        auto.close()
        _, qoder = adapter("qoder")
        self.assertEqual(qoder.ask_permission({"tool_name": "Bash", "input": {}})["behavior"], "deny")
        qoder.close()

    def test_denials_at_turn_end_no_longer_say_restart_with_auto(self):
        self.ad._event({"type": "result", "result": "done", "permission_denials": [{"tool_name": "Bash"}]})
        self.assertEqual(self.run.blocked, "")
        self.assertFalse(any("restart with auto" in e["text"] for e in self.run.events))
        q_run, qoder = adapter("qoder")
        qoder._event({"type": "result", "result": "done", "permission_denials": [{"tool_name": "Bash"}]})
        self.assertIn("restart with auto", q_run.blocked)  # qoder still cannot ask
        qoder.close()


class McpToolTest(unittest.TestCase):
    def test_the_tool_is_listed_only_when_the_bridge_asked_for_it(self):
        with mock.patch.object(mcp_stdio, "PERMISSION_ON", False):
            self.assertNotIn("permission_prompt", [t["name"] for t in mcp_stdio._tools()])
        with mock.patch.object(mcp_stdio, "PERMISSION_ON", True):
            tool = next(t for t in mcp_stdio._tools() if t["name"] == "permission_prompt")
            self.assertNotIn("outputSchema", tool)  # the CLI wants one plain text block

    def test_answers_are_in_the_form_the_cli_expects(self):
        inp = {"command": "gh pr list"}
        with mock.patch.object(mcp_stdio, "_board", return_value={"behavior": "allow"}) as board:
            out = json.loads(mcp_stdio.permission({"tool_name": "Bash", "input": inp, "tool_use_id": "t1"}))
        self.assertEqual(out, {"behavior": "allow", "updatedInput": inp})
        self.assertEqual(board.call_args.kwargs["path"], "/permission")
        self.assertGreater(board.call_args.kwargs["timeout"], 600)
        with mock.patch.object(mcp_stdio, "_board", return_value={"behavior": "deny", "message": "no"}):
            self.assertEqual(json.loads(mcp_stdio.permission({"tool_name": "Bash", "input": inp})),
                             {"behavior": "deny", "message": "no"})
        # a bridge that cannot be reached, or answers anything else, is a deny
        with mock.patch.object(mcp_stdio, "_board", return_value={"error": "ModStage bridge unreachable"}):
            out = json.loads(mcp_stdio.permission({"tool_name": "Bash", "input": inp}))
        self.assertEqual(out["behavior"], "deny")
        self.assertIn("unreachable", out["message"])


class HttpRouteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.Handler.token = "t" * 48
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, headers, body):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/permission", data=json.dumps(body).encode(),
                                   method="POST", headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_only_the_run_itself_can_ask_and_only_the_person_answers(self):
        run, ad = adapter()
        try:
            self.assertEqual(self.post({}, {"tool_name": "Bash"})[0], 401)
            # the install token is not a run's identity
            self.assertEqual(self.post({"X-ModStage-Token": "t" * 48}, {"tool_name": "Bash"})[0], 401)
            got = {}
            t = threading.Thread(target=lambda: got.update(r=self.post(
                {"X-ModStage-Run-Token": run.board_token}, {"tool_name": "Bash", "input": {"command": "ls"}})))
            t.start()
            self.assertTrue(wait_for(lambda: run.pending))
            run.decide(next(iter(run.pending)), "allow", by="panel")
            t.join(5)
            self.assertEqual(got["r"], (200, {"behavior": "allow"}))
        finally:
            ad.close()
            RUNS.pop(run.id, None)

    def test_end_to_end_through_the_real_mcp_server_process(self):
        """What claude -p does: start the ModStage MCP server from the run's config and call the prompt tool."""
        import subprocess
        from modstage import coordination
        run, ad = adapter()
        cfg = coordination.mcp_server(run, permission_prompt=True)
        env = {**os.environ, **cfg["env"], "MODSTAGE_URL": f"http://127.0.0.1:{self.port}"}
        proc = subprocess.Popen([cfg["command"], *cfg["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                text=True, env=env, cwd=run.cwd)
        try:
            def send(msg):
                proc.stdin.write(json.dumps(msg) + "\n")
                proc.stdin.flush()
            send({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            names = [t["name"] for t in json.loads(proc.stdout.readline())["result"]["tools"]]
            self.assertIn("permission_prompt", names)
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "permission_prompt",
                  "arguments": {"tool_name": "Bash", "input": {"command": "gh pr list"}, "tool_use_id": "tu1"}}})
            # the server keeps answering other calls while the person decides
            send({"jsonrpc": "2.0", "id": 3, "method": "ping"})
            self.assertEqual(json.loads(proc.stdout.readline())["id"], 3)
            self.assertTrue(wait_for(lambda: run.pending))
            run.decide(next(iter(run.pending)), "allow", by="antigravity")
            reply = json.loads(proc.stdout.readline())
            self.assertEqual(reply["id"], 2)
            content = reply["result"]["content"]
            self.assertEqual(len(content), 1)
            self.assertEqual(json.loads(content[0]["text"]),
                             {"behavior": "allow", "updatedInput": {"command": "gh pr list"}})
            self.assertNotIn("structuredContent", reply["result"])
        finally:
            proc.stdin.close()
            proc.terminate()
            proc.wait(5)
            proc.stdout.close()
            ad.close()
            RUNS.pop(run.id, None)

    def test_a_run_whose_adapter_cannot_ask_gets_a_400(self):
        run = make_run("codex")
        run.adapter = object()
        try:
            self.assertEqual(self.post({"X-ModStage-Run-Token": run.board_token}, {"tool_name": "Bash"})[0], 400)
        finally:
            RUNS.pop(run.id, None)


if __name__ == "__main__":
    unittest.main()
