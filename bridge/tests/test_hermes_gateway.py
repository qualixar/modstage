"""A Hermes run must not leave the gateway Hermes started for it, and must not touch anyone else's."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MODSTAGE_HOME", tempfile.mkdtemp())
os.environ.setdefault("MODSTAGE_AGY_PROJECTS", tempfile.mkdtemp())  # never the real ~/.gemini
os.environ["MODSTAGE_SLM_MESH"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modstage import hermes_gateway, idle, server  # noqa: E402
from modstage.run import RUNS, Run  # noqa: E402

HERMES = {"id": "hermes", "name": "Hermes", "protocol": "acp", "command": ["hermes", "acp"]}
OTHER = {"id": "grok", "name": "Grok", "protocol": "acp", "command": ["grok"]}
AUTO = "/opt/py/bin/python3 -m hermes_cli.main --profile default gateway run --quiet --idle-exit"
LAUNCHER = '/usr/bin/osascript -l JavaScript -e $.system("exec hermes gateway run --quiet --idle-exit")'
SERVICE = "/opt/py/bin/python3 -m hermes_cli.main gateway run --external-supervisor"


def rows(**commands):
    return {int(pid[1:]): (1, 0.0, command) for pid, command in commands.items()}


class GatewayCase(unittest.TestCase):
    def setUp(self):
        hermes_gateway.forget_all()
        self.table = {}
        patches = [mock.patch.object(idle, "table", side_effect=lambda: dict(self.table)),
                   mock.patch.object(hermes_gateway, "attached", return_value=False),
                   mock.patch.object(hermes_gateway.shutil, "which", return_value="/bin/hermes"),
                   mock.patch.object(hermes_gateway.subprocess, "Popen")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.attached, self.popen = hermes_gateway.attached, hermes_gateway.subprocess.Popen

    def tearDown(self):
        RUNS.clear()

    def open_run(self, spec=HERMES):
        run = Run(spec, "task", tempfile.mkdtemp(), None, None)
        RUNS[run.id] = run
        hermes_gateway.remember(run)
        run.adapter = object()
        return run

    def close(self, run):
        run.adapter = None
        hermes_gateway.release(run, list(RUNS.values()))

    def stops(self):
        return [c.args[0] for c in self.popen.call_args_list]


class ReleaseTest(GatewayCase):
    def test_the_gateway_that_appeared_for_this_run_is_stopped_through_hermes(self):
        run = self.open_run()
        self.table = rows(p10=LAUNCHER, p11=AUTO)
        self.close(run)
        self.assertEqual(self.stops(), [["/bin/hermes", "--profile", "default", "gateway", "stop"]])
        self.assertNotIn("-y", self.stops()[0])  # Hermes must be free to refuse while it has work in hand

    def test_a_gateway_that_was_already_running_is_not_ours(self):
        self.table = rows(p11=AUTO)
        run = self.open_run()
        self.close(run)
        self.assertEqual(self.stops(), [])

    def test_an_installed_or_hand_started_gateway_is_never_stopped(self):
        run = self.open_run()
        self.table = rows(p11=SERVICE)
        self.close(run)
        self.assertEqual(self.stops(), [])

    def test_a_gateway_someone_is_connected_to_is_left(self):
        self.attached.return_value = True
        run = self.open_run()
        self.table = rows(p11=AUTO)
        self.close(run)
        self.assertEqual(self.stops(), [])

    def test_it_waits_for_the_last_hermes_run_in_either_order(self):
        for first_to_close in (0, 1):
            hermes_gateway.forget_all()
            RUNS.clear()
            self.popen.reset_mock()
            self.table = {}
            a = self.open_run()
            self.table = rows(p11=AUTO)
            b = self.open_run()
            order = (a, b) if first_to_close == 0 else (b, a)
            self.close(order[0])
            self.assertEqual(self.stops(), [], first_to_close)
            self.close(order[1])
            self.assertEqual(len(self.stops()), 1, first_to_close)

    def test_other_agents_do_not_touch_it(self):
        run = self.open_run(OTHER)
        self.table = rows(p11=AUTO)
        self.close(run)
        self.assertEqual(self.stops(), [])


class WiringTest(GatewayCase):
    def test_closing_a_run_releases_the_gateway(self):
        run = self.open_run()
        run.adapter = None
        self.table = rows(p11=AUTO)
        server.close_run(run)
        self.assertEqual(len(self.stops()), 1)

    def test_parking_a_run_releases_the_gateway(self):
        run = self.open_run()

        class Adapter:
            proc = mock.Mock(pid=999999, poll=lambda: None)

            def close(self):
                pass

        run.adapter = Adapter()
        run.set(status="idle", activity="idle")
        self.table = rows(p11=AUTO)
        self.assertTrue(idle.park(run, run.ended_at + 3700, 10, {999999: (1, 0.0, "hermes acp")}))
        self.assertEqual(len(self.stops()), 1)


class AttachedTest(unittest.TestCase):
    def check(self, listening, established):
        answers = {"LISTEN": listening, "ESTABLISHED": established}
        with mock.patch.object(hermes_gateway, "_sockets", side_effect=lambda pid, state: answers[state]):
            return hermes_gateway.attached(1)

    def test_a_client_on_its_port_counts(self):
        self.assertTrue(self.check(["127.0.0.1:65107"], ["127.0.0.1:65107->127.0.0.1:50001"]))

    def test_its_own_calls_out_do_not(self):
        self.assertFalse(self.check(["127.0.0.1:65107"], ["192.168.1.2:50002->149.154.167.220:443"]))

    def test_a_connection_to_itself_does_not(self):
        pair = ["127.0.0.1:65107->127.0.0.1:50001", "127.0.0.1:50001->127.0.0.1:65107"]
        self.assertFalse(self.check(["127.0.0.1:65107"], pair))

    def test_when_it_cannot_tell_it_leaves_it(self):
        self.assertTrue(self.check(None, []))
        self.assertTrue(self.check([], None))


if __name__ == "__main__":
    unittest.main()
