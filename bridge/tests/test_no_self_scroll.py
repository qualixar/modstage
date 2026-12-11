"""The Claude Code mod must never scroll its own pane.

While a mod's own scroll stands, Claude Code 2.1.345 answers the person's scroll with the mod's position, so every scroll
down was sent back up once ModStage had jumped the pane (after a click, or an approval arriving). Lives with the bridge
tests because the mod's test host cannot read files."""
import pathlib
import re
import unittest

HOOKS = pathlib.Path(__file__).resolve().parents[2] / "hooks"


class NoSelfScrollTest(unittest.TestCase):
    def test_no_ui_scroll_call_in_the_mod(self):
        callers = [str(p.relative_to(HOOKS)) for p in sorted(HOOKS.rglob("*.ts*"))
                   if re.search(r"\$\.ui\.scroll\s*\(", p.read_text(encoding="utf-8"))]
        self.assertEqual(callers, [])


if __name__ == "__main__":
    unittest.main()
