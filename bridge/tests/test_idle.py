"""An idle agent gives its memory back: its process and tool servers end, the run stays, a message restarts it."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MODSTAGE_HOME", tempfile.mkdtemp())
os.environ.setdefault("MODSTAGE_AGY_PROJECTS", tempfile.mkdtemp())  # never the real ~/.gemini
os.environ["MODSTAGE_SLM_MESH"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modstage import idle, server, settings  # noqa: E402
from modstage.run import RUNS, Run  # noqa: E402

SPEC = {"id": "fake", "name": "Fake", "protocol": "acp", "command": ["true"]}
CODEX = {"id": "codex", "name": "Codex", "protocol": "codex-app-server", "command": ["true"]}
TEN_MIN = 600
LONG = TEN_MIN * 6


class Proc:
    def __init__(self, pid=999999, code=None):
        self.pid, self.code = pid, code

    def poll(self):
        return self.code


class Adapter:
    def __init__(self, run, pid=999999):
        self.run, self.proc, self.closed = run, Proc(pid), False

    def start(self):
        self.run.set(status="idle", activity="idle")

    def close(self):
        self.closed = True
        self.proc.code = 0


def table(*rows):
    """(pid, ppid, cpu, command)"""
    return {pid: (ppid, cpu, command) for pid, ppid, cpu, command in rows}


class IdleCase(unittest.TestCase):
    def setUp(self):
        self.run = self.make(SPEC)

    def make(self, spec):
        run = Run(spec, "first task", tempfile.mkdtemp(), None, None)
        RUNS[run.id] = run
        run.add("you", "first task")
        run.add("message", "did the first task")
        run.adapter = Adapter(run)
        run.set(status="idle", activity="idle")
        return run

    def tearDown(self):
        RUNS.clear()

    def later(self, seconds=LONG + 1):
        return time.time() + seconds


class DueTest(IdleCase):
    def test_due_only_after_the_quiet_time(self):
        self.assertFalse(idle.due(self.run, self.later(LONG - 30), 10))
        self.assertTrue(idle.due(self.run, self.later(), 10))

    def test_codex_waits_the_set_time_and_others_six_times_longer(self):
        codex = self.make(CODEX)
        self.assertFalse(idle.due(codex, self.later(TEN_MIN - 30), 10))
        self.assertTrue(idle.due(codex, self.later(TEN_MIN + 1), 10))
        recap = self.make(SPEC)
        self.assertFalse(idle.due(recap, self.later(TEN_MIN * 6 - 30), 10))
        self.assertTrue(idle.due(recap, self.later(TEN_MIN * 6 + 1), 10))

    def test_zero_minutes_means_never(self):
        self.assertFalse(idle.due(self.run, self.later(10 ** 6), 0))

    def test_a_working_waiting_or_queued_run_is_left_alone(self):
        self.run.set(status="running")
        self.assertFalse(idle.due(self.run, self.later(), 10))
        self.run.set(status="idle", queued=1)
        self.assertFalse(idle.due(self.run, self.later(), 10))
        self.run.set(queued=0)
        self.run.pending["a"] = {"title": "rm"}
        self.assertFalse(idle.due(self.run, self.later(), 10))

    def test_a_run_with_no_live_process_has_nothing_to_free(self):
        self.run.adapter.proc.code = 0
        self.assertFalse(idle.due(self.run, self.later(), 10))
        self.run.adapter = None
        self.assertFalse(idle.due(self.run, self.later(), 10))


class BusyTest(unittest.TestCase):
    def test_quiet_tool_servers_are_not_work(self):
        t = table((10, 1, 0.0, "codex app-server"), (11, 10, 0.3, "node server.mjs"), (12, 11, 0.0, "python mcp"))
        self.assertEqual(idle.busy(10, t), "")

    def test_processor_use_anywhere_in_the_family_is_work(self):
        t = table((10, 1, 0.0, "codex app-server"), (11, 10, 0.0, "node x"), (12, 11, 95.0, "ffmpeg -i a b"))
        self.assertIn("processor", idle.busy(10, t))

    def test_a_command_still_running_is_work_even_when_it_is_quiet(self):
        t = table((10, 1, 0.0, "codex app-server"), (11, 10, 0.0, "/bin/zsh -lc 'sleep 900 && make'"))
        self.assertIn("command", idle.busy(10, t))

    def test_tree_lists_every_descendant(self):
        t = table((10, 1, 0, "a"), (11, 10, 0, "b"), (12, 11, 0, "c"), (13, 1, 0, "other"))
        self.assertEqual(sorted(idle.tree(10, t)), [11, 12])


class ParkTest(IdleCase):
    def test_park_ends_the_process_and_keeps_the_run(self):
        adapter = self.run.adapter
        self.assertTrue(idle.park(self.run, self.later(), 10, table((999999, 1, 0.0, "fake"))))
        self.assertTrue(adapter.closed)
        self.assertTrue(self.run.parked)
        self.assertIsNone(self.run.adapter)
        self.assertIn(self.run.id, RUNS)
        self.assertEqual(self.run.status, "idle")
        self.assertIn("closed to free memory", self.run.activity)

    def test_a_busy_run_is_not_parked(self):
        adapter = self.run.adapter
        t = table((999999, 1, 0.0, "fake"), (1000000, 999999, 80.0, "ffmpeg"))
        self.assertFalse(idle.park(self.run, self.later(), 10, t))
        self.assertFalse(adapter.closed)
        self.assertFalse(self.run.parked)

    def test_a_run_a_request_is_acting_on_is_left_for_the_next_round(self):
        with self.run.gate:
            self.assertFalse(idle.park(self.run, self.later(), 10, table((999999, 1, 0.0, "fake"))))
        self.assertFalse(self.run.parked)

    def test_reap_parks_only_what_is_due(self):
        fresh = self.make(SPEC)
        self.run.ended_at = self.run.last_activity = time.time() - LONG - 5
        with mock.patch.object(idle, "table", return_value=table((999999, 1, 0.0, "fake"))):
            self.assertEqual(idle.reap([self.run, fresh], 10), 1)
        self.assertTrue(self.run.parked)
        self.assertFalse(fresh.parked)


class LeftoverTest(unittest.TestCase):
    """Helpers that outlive their agent are ended; a shared service that opened a port is not."""

    def spawn(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(lambda: (child.kill(), child.wait()))
        return child

    def test_a_survivor_is_ended(self):
        child = self.spawn()
        command = idle.table()[child.pid][2]
        self.assertEqual(idle.end_leftovers({child.pid: command}, grace=0), [child.pid])
        self.assertIsNotNone(child.wait(5))

    def test_a_reused_pid_is_not_touched(self):
        child = self.spawn()
        self.assertEqual(idle.end_leftovers({child.pid: "some other command"}, grace=0), [])
        self.assertIsNone(child.poll())

    def test_a_listening_service_is_not_touched(self):
        child = self.spawn()
        command = idle.table()[child.pid][2]
        with mock.patch.object(idle, "listening", return_value=True):
            self.assertEqual(idle.end_leftovers({child.pid: command}, grace=0), [])
        self.assertIsNone(child.poll())


class RestartTest(IdleCase):
    def restart(self, run, text):
        made = []
        with mock.patch.object(server, "_adapter", side_effect=lambda r: made.append(Adapter(r)) or made[-1]), \
             mock.patch.object(server.threading, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)):
            note = server.revive(run, text)
        return note, made

    def park(self, run):
        self.assertTrue(idle.park(run, self.later(), 10, table((999999, 1, 0.0, "fake"))))

    def test_a_parked_run_counts_as_ended_and_restarts_with_a_recap(self):
        self.park(self.run)
        self.assertTrue(server._ended(self.run))
        _, made = self.restart(self.run, "now the second")
        self.assertEqual(len(made), 1)
        self.assertFalse(self.run.parked)
        self.assertIn("did the first task", self.run.prompt)
        self.assertIn("now the second", self.run.prompt)

    def test_codex_reopens_its_saved_thread_and_gets_the_message_as_typed(self):
        run = self.make(CODEX)
        run.set(session_id="thread-123")
        self.park(run)
        note, _ = self.restart(run, "now the second")
        self.assertEqual(run.prompt, "now the second")
        self.assertEqual(run.resume_id, "thread-123")
        self.assertIn("did the first task", run.fallback_prompt)
        self.assertIn("restarted", note)

    def test_closing_a_parked_run_forgets_it(self):
        self.park(self.run)
        server.close_run(self.run)
        self.assertNotIn(self.run.id, RUNS)

    def test_a_wake_message_restarts_a_parked_run(self):
        self.park(self.run)
        with mock.patch.object(server, "revive") as revive:
            server.wake(self.run)
        revive.assert_called_once()


class CodexResumeTest(unittest.TestCase):
    def setUp(self):
        from fakes import FakeRpc  # the scripted transport every adapter test uses
        from modstage import codex
        self.rpc_patch = mock.patch.object(codex, "StdioRpc", FakeRpc)
        self.rpc_patch.start()
        self.addCleanup(self.rpc_patch.stop)
        saved = mock.patch.dict(FakeRpc.replies)  # shared by every adapter test: put back what was there
        saved.start()
        self.addCleanup(saved.stop)
        self.replies = FakeRpc.replies
        self.run = Run(CODEX, "now the second", tempfile.mkdtemp(), None, None)
        self.run.resume_id = "thread-123"
        self.run.fallback_prompt = "recap + now the second"
        self.adapter = codex.CodexAdapter(self.run)
        self.run.adapter = self.adapter
        self.replies["turn/start"] = {"turn": {"id": "t1"}}

    def calls(self):
        return dict(self.adapter.rpc.calls)

    def test_resumes_the_thread_instead_of_starting_one(self):
        self.replies["thread/resume"] = {"thread": {"id": "thread-123"}}
        self.adapter.start()
        self.assertEqual(self.calls()["thread/resume"]["threadId"], "thread-123")
        self.assertIn("sandbox", self.calls()["thread/resume"])
        self.assertNotIn("thread/start", self.calls())
        self.assertEqual(self.calls()["turn/start"]["input"][0]["text"], "now the second")

    def test_falls_back_to_a_recap_when_the_thread_cannot_be_reopened(self):
        def gone(params):
            raise RuntimeError("thread/resume: no rollout found")
        self.replies["thread/resume"] = gone
        self.replies["thread/start"] = {"thread": {"id": "thread-new"}}
        self.adapter.start()
        self.assertEqual(self.adapter.thread_id, "thread-new")
        self.assertEqual(self.calls()["turn/start"]["input"][0]["text"], "recap + now the second")


class CodexOwnTurnTest(unittest.TestCase):
    """Codex can start a turn by itself (a goal it keeps working on): that run is working, not idle."""

    def test_a_turn_codex_starts_marks_the_run_working(self):
        from fakes import FakeRpc
        from modstage import codex
        with mock.patch.object(codex, "StdioRpc", FakeRpc):
            run = Run(CODEX, "task", tempfile.mkdtemp(), None, None)
            adapter = codex.CodexAdapter(run)
        run.adapter = adapter
        run.set(status="idle", activity="idle")
        adapter._notify({"method": "turn/started", "params": {"turn": {"id": "t2"}}})
        self.assertEqual(run.status, "running")
        adapter._notify({"method": "turn/completed", "params": {"turn": {"status": "completed"}}})
        self.assertEqual(run.status, "idle")


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.home = mock.patch.dict(os.environ, {"MODSTAGE_HOME": tempfile.mkdtemp()})
        self.home.start()
        self.addCleanup(self.home.stop)

    def test_default_is_ten_minutes(self):
        self.assertEqual(settings.load()["idle_close_min"], 10)

    def test_saved_and_bad_values(self):
        self.assertEqual(settings.save({"idle_close_min": 0})["idle_close_min"], 0)
        self.assertEqual(settings.save({"autonomy": "auto"})["idle_close_min"], 0)
        for bad in (-1, 1.5, "10", True, 100000):
            with self.assertRaises(ValueError):
                settings.save({"idle_close_min": bad})
        with self.assertRaises(ValueError):
            settings.save({})


if __name__ == "__main__":
    unittest.main()
