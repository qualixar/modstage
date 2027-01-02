"""Studios: Muse, Grok, Codex and Antigravity as makers of pictures and video, each on its own maker's sign-in."""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import make_run  # noqa: E402
from modstage import coordination, registry, server, worker  # noqa: E402

PALETTE = Path(__file__).resolve().parents[2] / "hooks" / "ui" / "palette.ts"
IDS = ["muse-studio", "grok-studio", "codex-studio", "antigravity-studio"]


class StudioCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for p in (mock.patch.object(registry, "HOME", self.home), mock.patch.object(registry, "_agy_has_acp", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def own(self, *entries):
        (self.home / "agents.json").write_text(json.dumps({"agents": list(entries)}))


class StudiosTest(StudioCase):
    def test_studios_take_nothing_from_the_agents_that_were_there(self):
        agents = registry.load()
        kept = ["codex", "muse", "muse-studio", "grok", "antigravity", "kimi", "qwen", "opencode", "hermes", "claude", "qoder"]
        self.assertEqual([i for i in agents if i in kept], kept)
        for spec in registry.BUILTIN:
            self.assertEqual(agents[spec["id"]], spec, f"{spec['id']} changed")
            self.assertEqual(registry._lists(spec["id"]), spec["id"])
            if spec["id"] != "muse-studio":
                self.assertEqual(registry.maker_of(make_run(spec["id"])), spec["id"])
                self.assertEqual(registry.studio_brief(make_run(spec["id"])), [])

    def test_there_is_a_studio_for_each_maker(self):
        agents = registry.load()
        self.assertEqual([a["id"] for a in agents.values() if a.get("studio")], IDS)
        self.assertEqual([agents[i]["name"] for i in IDS], ["Muse Studio", "Grok Studio", "Codex Studio", "Antigravity Studio"])
        for i in IDS:
            self.assertTrue(agents[i].get("install"), i)
            self.assertEqual(agents[i]["vendor"], i.removesuffix("-studio"))

    def test_a_studio_says_only_what_its_maker_can_make(self):
        agents = registry.load()
        self.assertEqual({i: agents[i]["makes"] for i in IDS},
                         {"muse-studio": ["image", "video", "3d"], "grok-studio": ["image", "video"],
                          "codex-studio": ["image"], "antigravity-studio": ["image"]})

    def test_a_change_to_the_maker_reaches_its_studio(self):
        self.own({"id": "grok", "command": ["my-grok", "agent", "stdio"]}, {"id": "codex", "disabled": True})
        agents = registry.load()
        self.assertEqual(agents["grok-studio"]["command"][0], "my-grok")
        self.assertNotIn("codex-studio", agents)

    def test_a_studio_can_be_changed_or_switched_off_alone(self):
        self.own({"id": "grok-studio", "disabled": True}, {"id": "codex-studio", "name": "Pictures"})
        agents = registry.load()
        self.assertNotIn("grok-studio", agents)
        self.assertIn("grok", agents)
        self.assertEqual((agents["codex-studio"]["name"], agents["codex"]["name"]), ("Pictures", "Codex"))

    def test_an_old_agy_that_makes_nothing_has_no_studio(self):
        with mock.patch.object(registry, "_agy_has_acp", return_value=False):
            self.assertNotIn("antigravity-studio", registry.load())

    def test_colours_differ_and_match_the_panel(self):
        agents = registry.load()
        colours = [a["color"].lower() for a in agents.values()]
        self.assertEqual(len(set(colours)), len(colours))
        if PALETTE.exists():
            panel = dict(re.findall(r"^\s*'?([\w-]+)'?: '(#[0-9A-Fa-f]{6})'", PALETTE.read_text(), re.M))
            for i in IDS:
                self.assertEqual(panel.get(i, "").lower(), agents[i]["color"].lower(), i)


class MakerTest(StudioCase):
    """A studio is its maker's CLI: sign-in, models, light start and key rules are the maker's."""

    def test_models_are_the_makers_and_are_asked_once(self):
        with mock.patch.dict(registry._models, {"grok": {"models": [{"id": "grok-x", "label": "x"}], "default_model": "grok-x"}}, clear=True):
            self.assertEqual(registry._listing("grok-studio")["default_model"], "grok-x")
            registry.check_model("grok-studio", "grok-x")
            with mock.patch.object(registry, "_fetch_models") as fetch, self.assertRaises(ValueError):
                registry.check_model("grok-studio", "nope")
            fetch.assert_called_once_with("grok")
        asked = []
        with mock.patch.object(registry.shutil, "which", return_value="/x"), mock.patch.object(registry, "_background_fetch", asked.append):
            registry.refresh_models(force=True)
        self.assertIn("grok", asked)
        self.assertFalse({"grok-studio", "codex-studio", "antigravity-studio"} & set(asked))

    def test_effort_is_the_makers(self):
        registry.check_effort("grok-studio", None, "high")
        with self.assertRaises(ValueError) as caught:
            registry.check_effort("antigravity-studio", None, "high")
        self.assertIn("model name", str(caught.exception))

    def test_light_start_and_environment(self):
        for i in ("grok-studio", "codex-studio", "antigravity-studio"):
            run = make_run(i)
            run.setup = "worker"
            self.assertTrue(worker.is_worker(run), i)
        self.assertIn("AGY_CLI_AUTO_COMPACT_OVERRIDE", coordination.antigravity_env(make_run("antigravity-studio")))
        self.assertEqual(coordination.antigravity_env(make_run("grok-studio")), {})

    def test_its_own_key_is_not_billed_when_signed_in(self):
        with mock.patch.object(coordination, "_on_a_plan", lambda v: v == "grok"), mock.patch.dict(os.environ, {"XAI_API_KEY": "x"}):
            self.assertEqual(coordination.dropped_keys(make_run("grok-studio")), ("XAI_API_KEY",))

    def test_starting_one_keeps_the_light_setup(self):
        with mock.patch.object(server.shutil, "which", return_value="/x"), mock.patch.object(server, "threading"), \
                mock.patch.object(server.BOARD, "register"):
            run = server.start_run({"engine": "grok-studio", "prompt": "a boat", "cwd": str(self.home), "setup": "worker"}, "me")
        self.addCleanup(server.RUNS.pop, run.id, None)
        self.assertEqual((run.engine, run.setup), ("grok-studio", "worker"))


class WallTest(StudioCase):
    def test_a_file_the_agent_deleted_again_is_not_listed(self):
        run = make_run("grok-studio")
        kept, scrap = Path(run.cwd) / "shot.png", Path(run.cwd) / "t0.png"
        for i, f in enumerate((kept, scrap)):
            f.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(40 + i))
            self.assertTrue(run.add_media(str(f)))
        scrap.unlink()
        self.assertEqual([m["name"] for m in run.summary()["media"]], ["shot.png"])


class BriefTest(StudioCase):
    def test_an_agent_the_person_added_keeps_its_own_start_whatever_vendor_it_names(self):
        self.own({"id": "my-claude", "name": "Mine", "vendor": "claude", "protocol": "acp", "command": ["x"]})
        run = make_run("grok")
        run.engine, run.spec, run.setup = "my-claude", registry.load()["my-claude"], "worker"
        self.assertFalse(worker.is_worker(run))
        self.assertNotIn("started light", coordination.brief(run))

    def test_a_grok_clip_is_asked_for_in_720p_and_not_inspected_at_length(self):
        text = coordination.brief(make_run("grok-studio"))
        self.assertIn("720p", text)
        self.assertIn("check only that it is there", text)

    def test_a_studio_is_told_to_make_media_and_never_to_fake_it(self):
        text = coordination.brief(make_run("grok-studio"))
        self.assertIn("Grok Studio", text)
        self.assertIn("image_gen", text)
        self.assertIn("reference_to_video", text)
        self.assertIn("exact reason", text)

    def test_a_picture_studio_says_it_has_no_video_tool(self):
        for i in ("codex-studio", "antigravity-studio"):
            text = coordination.brief(make_run(i))
            self.assertIn("no video tool", text)
            self.assertIn("Grok Studio or Muse Studio", text)

    def test_the_coding_agents_are_told_none_of_it(self):
        for i in ("codex", "grok", "antigravity", "muse"):
            self.assertNotIn("media studio", coordination.brief(make_run(i)))


if __name__ == "__main__":
    unittest.main()
