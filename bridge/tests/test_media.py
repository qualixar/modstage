"""Media in and out of a run: what an agent makes is shown, what a person hands over arrives, whatever the CLI."""

from __future__ import annotations

import base64
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fakes import Harness, make_run
from modstage import coordination, mcp_app, media, muse_exec, server, stdio_rpc, uploads, web_ui

PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 64
MP4 = b"\x00\x00\x00\x18ftypisom" + b"v" * 5000


def put(folder, name, blob):
    path = Path(folder, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return os.path.realpath(path)


def media_of(run):
    return [(m["kind"], m["path"]) for m in run.media]


class FoundInText(unittest.TestCase):
    def setUp(self):
        self.run_ = make_run("grok")
        self.cwd = self.run_.cwd

    def test_a_relative_path_in_a_result_is_kept_and_shown_once(self):
        clip = put(self.cwd, "generated_videos/call_01.mp4", MP4)
        self.run_.add("result", "video_generation success", "saved it to generated_videos/call_01.mp4")
        self.run_.add("message", "Done: `generated_videos/call_01.mp4`.")
        self.assertEqual(media_of(self.run_), [("video", clip)])
        shown = [e for e in self.run_.events if e["kind"] == "media"]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["media"]["mime"], "video/mp4")
        self.assertEqual(self.run_.summary()["media"][0]["name"], "call_01.mp4")

    def test_a_path_with_spaces_and_a_file_url(self):
        a = put(self.cwd, "my shots/one two.png", PNG)
        b = put(self.cwd, "b.png", PNG)
        self.run_.add("message", f"See [the shot]({a}) and file://{b}")
        self.assertEqual({p for _, p in media_of(self.run_)}, {a, b})

    def test_old_files_urls_fakes_and_the_persons_own_words_are_left_alone(self):
        old = put(self.cwd, "old.png", PNG)
        os.utime(old, (time.time() - 3600,) * 2)
        put(self.cwd, "secret.png", b"ssh-rsa AAAA not a picture")
        mine = put(self.cwd, "mine.png", PNG)
        self.run_.add("result", "ls", "old.png secret.png https://x.test/a.png missing.mp4")
        self.run_.add("you", f"use {mine}")
        self.run_.add("tool", f"read {mine}")
        self.assertEqual(self.run_.media, [])

    def test_a_remade_file_with_the_same_name_is_new(self):
        put(self.cwd, "a.png", PNG)
        self.run_.add("message", "a.png")
        put(self.cwd, "a.png", PNG + b"more")
        self.run_.add("message", "a.png again")
        self.assertEqual(len(self.run_.media), 2)

    def test_a_huge_line_does_not_stall(self):
        t = time.time()
        self.run_.add("message", "/" + "a" * 200_000 + ".pn")
        self.assertLess(time.time() - t, 2)


class FromProtocols(unittest.TestCase):
    def test_codex_image_tool_saved_and_inline(self):
        h = Harness("codex")
        try:
            h.started()
            path = put(tempfile.mkdtemp(), "exec-1.png", PNG)
            item = {"type": "imageGeneration", "id": "i1", "status": "completed", "savedPath": path, "failure": None}
            h.adapter._notify({"method": "item/started", "params": {"item": item}})
            self.assertEqual(h.run.activity, "making an image")
            h.adapter._notify({"method": "item/completed", "params": {"item": item}})
            h.adapter._notify({"method": "item/completed", "params": {"item": {
                "type": "imageGeneration", "id": "i2", "status": "completed", "savedPath": None,
                "result": base64.b64encode(PNG + b"2").decode()}}})
            self.assertEqual(h.run.media[0]["path"], path)
            self.assertEqual(Path(h.run.media[1]["path"]).read_bytes(), PNG + b"2")
        finally:
            h.stop()

    def test_codex_says_when_the_image_limit_is_reached_and_names_new_items(self):
        h = Harness("codex")
        try:
            h.started()
            h.adapter._item({"type": "imageGeneration", "status": "failed",
                             "failure": {"type": "usageLimitExceeded", "limitId": "x"}}, done=True)
            h.adapter._item({"type": "holodeck", "id": "9"}, done=True)
            texts = [e["text"] for e in h.run.events]
            self.assertTrue(any("image limit is used up" in t for t in texts))
            self.assertIn("Codex reported: holodeck", texts)
        finally:
            h.stop()

    def test_acp_tool_images_links_and_message_images(self):
        h = Harness("hermes")
        try:
            h.started()
            clip = put(tempfile.mkdtemp(), "clip one.mp4", MP4)
            pic = {"type": "image", "data": base64.b64encode(PNG).decode(), "mimeType": "image/png"}
            h.adapter._notify({"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "t", "status": "completed", "content": [
                    {"type": "content", "content": pic},
                    {"type": "content", "content": {"type": "resource_link", "uri": Path(clip).as_uri(), "name": "clip"}}]}}})
            h.adapter._notify({"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk", "content": {**pic, "data": base64.b64encode(PNG + b"3").decode()}}}})
            self.assertEqual([k for k, _ in media_of(h.run)], ["image", "video", "image"])
        finally:
            h.stop()

    def test_inline_bytes_that_are_not_media_are_refused(self):
        folder = Path(tempfile.mkdtemp())
        self.assertEqual(media.save_inline(folder, base64.b64encode(b"#!/bin/sh").decode(), "image/png"), "")
        self.assertEqual(media.save_inline(folder, base64.b64encode(PNG).decode(), "text/html"), "")
        self.assertEqual(list(folder.iterdir()), [])


def rec(kind, payload, stream="session"):
    return {"payload_type": kind, "stream": {"kind": stream, "id": "0199-sess"}, "payload": payload}


# the records of a real video job (Muse Code 1.5.0, 18 Dec 2026), without the ones that only repeat ids
MUSE_VIDEO = [
    rec("run.model.configured", {"model_id": "muse-spark-1.3"}),
    rec("task.lifecycle.proposed", {"task_id": "m", "event": {"kind": "proposed", "task_kind": "model.meta.response"}}),
    rec("task.lifecycle.proposed", {"task_id": "v", "event": {"kind": "proposed", "task_kind": "tool.video_generation"}}),
    rec("task.lifecycle.output", {"task_id": "v", "event": {"kind": "output", "chunk": "Generated a 10 s, 16:9 video"}}),
    rec("tool.result", {"correlation_facts": {"outcome": "success", "tool_name": "video_generation"},
                        "text": "Generated a 10 s, 16:9 video (job video_6b) and saved it to generated_videos/call_01.mp4"}),
    rec("run.output.delta", {"text": "generated_videos/"}),
    rec("run.output.delta", {"text": "call_01.mp4"}),
    rec("run.usage", {"allowance": {"weekly": {"used_percent": 39}, "window": {"used_percent": 53}},
                      "models": [{"cached_tokens": 63345, "input_tokens": 128789, "output_tokens": 2200}]}, "run"),
    rec("run.terminal.completed", {"terminal": "completed", "text": "generated_videos/call_01.mp4"}),
]


class MuseStudio(unittest.TestCase):
    def setUp(self):
        self.run_ = make_run("muse-studio", prompt="a boat")
        self.adapter = self.run_.adapter = muse_exec.MuseExecAdapter(self.run_)
        self.addCleanup(self.adapter.close)

    def test_a_video_job(self):
        clip = put(self.run_.cwd, "generated_videos/call_01.mp4", MP4)
        for r in MUSE_VIDEO:
            self.adapter._event(r)
        self.assertEqual(media_of(self.run_), [("video", clip)])
        self.assertEqual(self.run_.final_text, "generated_videos/call_01.mp4")
        self.assertEqual(self.run_.allowance, {"window": 53, "weekly": 39})
        self.assertEqual(self.run_.usage["input"], 128789)
        self.assertTrue(self.adapter._is_last(MUSE_VIDEO[-1]))
        self.assertEqual([e["text"] for e in self.run_.events if e["kind"] == "tool"], ["video_generation"])

    def test_the_command_ask_auto_files_and_follow_up(self):
        pic = {"path": "/tmp/a.png", "media_type": "image/png", "inline": True}
        cmd = self.adapter._build_cmd("-make it", [pic, {"path": "/tmp/v.mp4", "media_type": "video/mp4"}])
        self.assertEqual(cmd[:3], ["muse", "exec", "--json"])
        self.assertIn("--disable-shell", cmd)
        self.assertNotIn("--session-id", cmd)
        self.assertEqual(cmd[cmd.index("--image") + 1], "/tmp/a.png")
        prompt = Path(cmd[cmd.index("--prompt-file") + 1])
        self.assertEqual(prompt.stat().st_mode & 0o777, 0o600)
        self.assertIn("/tmp/a.png", prompt.read_text())
        self.assertIn("/tmp/v.mp4", prompt.read_text())
        self.adapter._event(MUSE_VIDEO[0])
        self.run_.autonomy = "auto"
        again = self.adapter._build_cmd("next")
        self.assertEqual(again[again.index("--session-id") + 1], "0199-sess")
        self.assertNotIn("--disable-shell", again)
        self.assertFalse(prompt.exists())

    def test_a_failed_job_says_why(self):
        self.adapter._event(rec("run.terminal.failed", {"terminal": "failed", "reason": "content_policy_violation"}))
        self.assertEqual((self.run_.status, self.run_.error), ("error", "content_policy_violation"))


class HandedOver(unittest.TestCase):
    def test_any_file_is_taken_and_bad_ones_refused(self):
        d = tempfile.mkdtemp()
        got = server.files_from({"images": [put(d, "a.png", PNG)],
                                 "files": [put(d, "b.png", PNG), put(d, "v.mp4", MP4), put(d, "n.txt", b"hi")]})
        self.assertEqual([(f["media_type"], bool(f.get("inline"))) for f in got],
                         [("image/png", True), ("image/png", True), ("video/mp4", False), ("file", False)])
        for bad in ("relative.png", d, f"{d}/none.mp4"):
            with self.assertRaises(ValueError):
                server.files_from({"files": [bad]})

    def test_a_video_reaches_codex_by_path(self):
        h = Harness("codex")
        try:
            h.started()
            h.end_turn()
            h.adapter.send("cut this", images=[{"path": "/tmp/v.mp4", "media_type": "video/mp4"}])
            inputs = [p for m, p in h.rpc.calls if m == "turn/start"][-1]["input"]
            self.assertEqual(len(inputs), 1)
            self.assertIn("/tmp/v.mp4 (video/mp4)", inputs[0]["text"])
        finally:
            h.stop()


class PaidByThePlan(unittest.TestCase):
    def test_own_key_is_dropped_only_when_signed_in_to_a_plan(self):
        home = tempfile.mkdtemp()
        run = make_run("codex")
        with mock.patch.dict(os.environ, {"CODEX_HOME": home, "OPENAI_API_KEY": "k", "GEMINI_API_KEY": "g"}):
            self.assertEqual(coordination.dropped_keys(run), ())  # not signed in: the key may be all there is
            Path(home, "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "x"}}))
            self.assertEqual(coordination.dropped_keys(run), ("OPENAI_API_KEY",))
            run.spec["api_keys"] = "keep"
            self.assertEqual(coordination.dropped_keys(run), ())

    def test_the_child_process_does_not_see_a_dropped_key(self):
        seen = {}
        with mock.patch.dict(os.environ, {"META_API_KEY": "k"}), mock.patch.object(
                stdio_rpc.subprocess, "Popen", side_effect=lambda *a, **kw: seen.update(kw["env"]) or mock.MagicMock()):
            stdio_rpc.StdioRpc(["x"], "/", None, None, lambda c: None, None, drop=("META_API_KEY",))
        self.assertNotIn("META_API_KEY", seen)
        self.assertIn("PATH", seen)


class Trace(unittest.TestCase):
    def test_the_trace_is_private_and_hides_the_run_token(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"MODSTAGE_TRACE": folder}):
            rpc = stdio_rpc.StdioRpc(["cat"], "/", lambda m: None, lambda m: None, lambda c: None, lambda line: None,
                                     env={"MODSTAGE_RUN_TOKEN": "s3cret"})
            rpc.notify("hello", {"token": "s3cret"})
            rpc.close()
        path = next(Path(folder).iterdir())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn("[run token]", path.read_text())
        self.assertNotIn("s3cret", path.read_text())


class ErrorsInFull(unittest.TestCase):
    def test_the_reason_in_data_is_shown(self):
        self.assertEqual(stdio_rpc.error_text({"message": "Internal error", "data": {"message": "usage balance exhausted"}}),
                         "Internal error (usage balance exhausted)")
        self.assertEqual(stdio_rpc.error_text({"message": "nope"}), "nope")


class OverHttp(unittest.TestCase):
    def setUp(self):
        with_token = mock.patch.object(server.Handler, "token", "t" * 48, create=True)
        with_token.start()
        self.addCleanup(with_token.stop)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.key = server.register_session("s-media")
        self.run_ = make_run("grok")
        self.run_.owner = server.owner_of(self.key)
        self.item = self.run_.add_media(put(self.run_.cwd, "v.mp4", MP4))

    def get(self, path, key=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1])
        conn.request("GET", path, headers={"X-ModStage-Token": "t" * 48, "X-ModStage-Session": key or self.key, **headers})
        res = conn.getresponse()
        return res, res.read()

    def test_whole_file_ranges_and_owner_only(self):
        url = f"/runs/{self.run_.id}/media/{self.item['id']}"
        res, body = self.get(url)
        self.assertEqual((res.status, res.getheader("Content-Type"), body), (200, "video/mp4", MP4))
        res, body = self.get(url, Range="bytes=4-11")
        self.assertEqual((res.status, body, res.getheader("Content-Range")), (206, b"ftypisom", f"bytes 4-11/{len(MP4)}"))
        self.assertEqual(self.get(url, Range="bytes=-3")[1], b"vvv")
        self.assertEqual(self.get(url, Range="bytes=999999-")[0].status, 416)
        self.assertGreaterEqual(self.get(url, key=server.register_session("other"))[0].status, 400)
        self.assertEqual(self.get(f"/runs/{self.run_.id}/media/..%2f..%2fetc%2fpasswd")[0].status, 404)


class InThePanel(unittest.TestCase):
    """The same files through the panel's own server (browser) and its tool calls (Antigravity and other hosts)."""

    def setUp(self):
        OverHttp.setUp(self)
        self.client = mcp_app.BridgeClient(f"http://127.0.0.1:{self.httpd.server_address[1]}")
        self.client.token, self.client.secret = "t" * 48, self.key
        for patch in (mock.patch.object(self.client, "ensure_session"),
                      mock.patch.object(mcp_app.POOL, "for_run", return_value=self.client)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_app_media_hands_the_file_over_in_pieces(self):
        got, at = b"", 0
        with mock.patch.object(mcp_app, "MEDIA_CHUNK", 2000):
            while at is not None:
                out = mcp_app.handle_tool("app_media", {"run_id": self.run_.id, "media_id": self.item["id"], "offset": at})
                self.assertFalse(out["isError"], out)
                got += base64.b64decode(out["structuredContent"]["data"])
                at = out["structuredContent"]["next"]
        self.assertEqual(got, MP4)
        self.assertTrue(mcp_app.handle_tool("app_media", {"run_id": self.run_.id, "media_id": "nope"})["isError"])

    def test_the_browser_panel_needs_its_cookie_and_passes_ranges_on(self):
        ready: dict = {}
        up = threading.Event()

        def on_ready(srv, port, secret):
            ready.update(srv=srv, port=port, secret=secret)
            up.set()

        with mock.patch("builtins.print"):
            threading.Thread(target=web_ui.serve_ui, kwargs={"open_browser": False, "_ready": on_ready}, daemon=True).start()
            self.assertTrue(up.wait(10))
        self.addCleanup(ready["srv"].shutdown)

        def get(path, **headers):
            conn = http.client.HTTPConnection("127.0.0.1", ready["port"])
            conn.request("GET", path, headers=headers)
            res = conn.getresponse()
            return res, res.read()

        url = f"/media/{self.run_.id}/{self.item['id']}"
        self.assertEqual(get(url)[0].status, 401)
        cookie = get(f"/?k={ready['secret']}")[0].getheader("Set-Cookie").split(";")[0]
        res, body = get(url, Cookie=cookie, Range="bytes=4-11")
        self.assertEqual((res.status, body, res.getheader("Content-Type")), (206, b"ftypisom", "video/mp4"))
        self.assertEqual(get(f"/media/{self.run_.id}/nope", Cookie=cookie)[0].status, 404)


class Uploads(unittest.TestCase):
    def setUp(self):
        home = mock.patch.dict(os.environ, {"MODSTAGE_HOME": tempfile.mkdtemp()})
        home.start()
        self.addCleanup(home.stop)

    def test_chunks_make_one_private_file_with_a_safe_name(self):
        first = uploads.add_chunk("../../etc/my pic.png", base64.b64encode(PNG[:40]).decode())
        last = uploads.add_chunk("ignored", base64.b64encode(PNG[40:]).decode(), first["upload_id"])
        path = Path(last["path"])
        self.assertEqual((path.name, path.read_bytes()), ("my pic.png", PNG))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn(os.environ["MODSTAGE_HOME"], str(path))

    def test_bad_chunks_ids_and_sizes_are_refused(self):
        self.assertIn("error", uploads.add_chunk("a", "not base64!"))
        for bad in ("../..", "0" * 32):
            self.assertIn("error", uploads.add_chunk("a", "YQ==", bad))
        with mock.patch.object(uploads, "MAX_BYTES", 3):
            self.assertIn("larger", uploads.add_chunk("a", base64.b64encode(b"abcd").decode())["error"])

    def test_the_model_cannot_upload(self):
        out = mcp_app.handle_tool("app_upload", {"name": "a", "data": "YQ=="})
        self.assertTrue(out["isError"])
        self.assertIn("nonce", out["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
