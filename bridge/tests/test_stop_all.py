import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MODSTAGE_HOME", tempfile.mkdtemp())
os.environ.setdefault("MODSTAGE_AGY_PROJECTS", tempfile.mkdtemp())  # never the real ~/.gemini
os.environ["MODSTAGE_SLM_MESH"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modstage import server  # noqa: E402
from modstage.run import RUNS, Run  # noqa: E402

SPEC = {"id": "fake", "name": "Fake", "protocol": "acp", "command": ["true"]}


class ClosingAdapter:
    def __init__(self, fail=False):
        self.closed, self.fail = False, fail

    def close(self):
        if self.fail:
            raise RuntimeError("stuck")
        self.closed = True


class StopAllRunsTest(unittest.TestCase):
    """A restart (SIGTERM to the bridge) must end the agent CLIs, not leave them running with no bridge."""

    def tearDown(self):
        RUNS.clear()

    def test_every_run_is_closed_and_forgotten(self):
        adapters = []
        for i, fail in enumerate((False, True, False)):
            run = Run(SPEC, "task", tempfile.mkdtemp(), None, f"r{i}", owner=f"owner{i}")
            run.adapter = ClosingAdapter(fail)
            run.set(status="running")
            adapters.append(run.adapter)
            RUNS[run.id] = run
        self.assertEqual(server.stop_all_runs(), 3)
        self.assertEqual(RUNS, {})
        self.assertTrue(adapters[0].closed and adapters[2].closed)

    def test_main_installs_the_sigterm_handler(self):
        import inspect
        self.assertIn("signal.signal(signal.SIGTERM, _on_term)", inspect.getsource(server.main))


if __name__ == "__main__":
    unittest.main()
