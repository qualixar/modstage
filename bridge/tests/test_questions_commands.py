"""Agents' questions reach the person and their answers go back in each protocol's shape; slash commands reach the CLI."""

from __future__ import annotations

import unittest
from unittest import mock

from fakes import FakeRpc, Harness, REPLIES, make_run
from modstage import commands, questions, registry, server

FORM = {"type": "object", "required": ["env", "count"], "properties": {
    "env": {"type": "string", "title": "Where", "oneOf": [{"const": "stg", "title": "Staging"}, {"const": "prd", "title": "Production"}]},
    "count": {"type": "integer", "description": "How many?"},
    "tags": {"type": "array", "items": {"enum": ["a", "b"]}},
    "dry": {"type": "boolean"}}}


def one(run):
    return next(iter(run.pending.values()))


class Shapes(unittest.TestCase):
    def test_a_form_becomes_questions_and_typed_content(self):
        qs = questions.from_schema(FORM)
        got = questions.check(qs, {"env": "Staging", "count": "3", "tags": ["a", "b"], "dry": ["Yes"]})
        self.assertEqual(questions.as_form(qs, got), {"env": "stg", "count": 3, "tags": ["a", "b"], "dry": True})

    def test_wrong_or_missing_answers_are_refused(self):
        qs = questions.from_schema(FORM)
        for bad, why in (({}, "no answer"), ({"env": "mars", "count": 1}, "not one of"),
                         ({"env": ["stg", "prd"], "count": 1}, "only one"), ({"env": "stg", "count": "many"}, "number")):
            with self.assertRaisesRegex(ValueError, why):
                questions.check(qs, bad)


class Asked(unittest.TestCase):
    def harness(self, agent, **kw):
        h = Harness(agent, **kw)
        self.addCleanup(h.stop)
        return h.started()

    def test_muse_question_answered_and_skipped(self):
        ask = {"id": 5, "method": "userInput/request", "params": {"userInputId": "u1", "questions": [
            {"id": "c", "header": "Colour", "question": "Which?", "options": [{"label": "Red"}, {"label": "Blue"}], "selection": {"mode": "single"}}]}}
        h = self.harness("muse", autonomy="auto")  # not even an auto run answers for the person
        h.adapter._request(ask)
        self.assertTrue(h.run.answer_question(one(h.run)["id"], {"c": "Blue"}))
        sent = dict(h.rpc.calls)["userInput/answer"]
        self.assertEqual(sent["answers"], [{"questionId": "c", "selectedLabel": "Blue"}])
        h.adapter._request(ask)
        h.run.answer_question(one(h.run)["id"], {"c": "green"})
        self.assertEqual(h.rpc.calls[-1][1]["answers"], [{"questionId": "c", "freeText": "green"}])
        h.adapter._request(ask)
        h.run.decide(one(h.run)["id"], "deny")
        self.assertEqual(h.rpc.calls[-1][0], "userInput/cancel")

    def test_codex_question_and_secret(self):
        h = self.harness("codex")
        q = {"id": "x", "header": "H", "question": "Which?", "options": [{"label": "A", "description": ""}]}
        h.adapter._request({"id": 1, "method": "item/tool/requestUserInput", "params": {"questions": [q]}})
        h.run.answer_question(one(h.run)["id"], {"x": ["A"]})
        self.assertEqual(h.rpc.answers[-1][:2], (1, {"answers": {"x": {"answers": ["A"]}}}))
        h.adapter._request({"id": 2, "method": "item/tool/requestUserInput", "params": {"questions": [{**q, "isSecret": True}]}})
        self.assertEqual(h.run.pending, {})
        self.assertEqual(h.rpc.answers[-1][:2], (2, {"answers": {}}))

    def test_codex_mcp_tool_permission_is_an_approval(self):
        # as Codex 0.177.4 sent it for the Decision Layer's decide_route, 22 Dec 2026
        ask = {"id": 0, "method": "mcpServer/elicitation/request", "params": {
            "serverName": "qualixar-jev", "mode": "form", "message": 'Allow the qualixar-jev MCP server to run tool "decide_route"?',
            "_meta": {"codex_approval_kind": "mcp_tool_call", "persist": ["session", "always"], "tool_params": {"need": "a or b"}},
            "requestedSchema": {"type": "object", "properties": {}}}}
        want = {"allow": {"action": "accept", "content": {}}, "deny": {"action": "decline", "content": None},
                "allow_session": {"action": "accept", "content": {}, "_meta": {"persist": "session"}}}
        h = self.harness("codex")
        for choice, reply in want.items():
            h.adapter._request(ask)
            item = one(h.run)
            self.assertIn("need: a or b", item["detail"])
            self.assertNotIn("questions", item)
            h.run.decide(item["id"], choice)
            self.assertEqual(h.rpc.answers[-1][1], reply)

    def test_acp_form_link_and_plain_yes(self):
        h = self.harness("hermes")
        send = lambda **p: h.adapter._request({"id": 9, "method": "elicitation/create", "params": p})
        send(message="Deploy", mode="form", requestedSchema=FORM)
        h.run.answer_question(one(h.run)["id"], {"env": "prd", "count": "1"})
        self.assertEqual(h.rpc.answers[-1][1], {"action": "accept", "content": {"env": "prd", "count": 1}})
        send(message="Sure?", requestedSchema={"type": "object", "properties": {}})
        h.run.decide(one(h.run)["id"], "deny")
        self.assertEqual(h.rpc.answers[-1][1], {"action": "decline"})
        send(message="Sign in", mode="url", url="javascript:alert(1)")
        self.assertEqual((h.run.pending, h.rpc.answers[-1][1]), ({}, {"action": "decline"}))
        send(message="Sign in", mode="url", url="https://example.com/auth")
        self.assertIn("https://example.com/auth", one(h.run)["questions"][0]["text"])

    def test_the_bridge_keeps_a_question_open_on_a_bad_answer_and_never_allows_it(self):
        run = make_run("codex")
        seen = []
        run.request_question("Pick", questions.from_codex([{"id": "x", "question": "Which?", "options": [{"label": "A"}]}]), seen.append)
        aid = one(run)["id"]
        self.assertEqual(server.decide(run, {"approval_id": aid, "choice": "allow"}, run.owner)[0], 400)
        with self.assertRaises(ValueError):
            server.decide(run, {"approval_id": aid, "answers": {"x": "Z"}}, run.owner)
        self.assertIn(aid, run.pending)
        self.assertIn("question", run.send_refusal())
        self.assertEqual(server.decide(run, {"approval_id": aid, "answers": {"x": "A"}}, run.owner)[0], 200)
        self.assertEqual(seen, [{"x": ["A"]}])


class Commands(unittest.TestCase):
    def harness(self, agent):
        h = Harness(agent)
        self.addCleanup(h.stop)
        return h.started()

    def test_what_is_a_command(self):
        self.assertEqual(commands.parse("/review the auth code"), ("review", "the auth code"))
        for text in ("/Users/me/a.png look", "see /compact", "1/2", "/"):
            self.assertIsNone(commands.parse(text))

    def test_commands_that_drop_the_approval_step_are_refused_and_hidden(self):
        for name in ("always-approve", "yolo", "user:permissions", "Hooks-Trust"):
            self.assertIn("without asking", commands.refusal(name))
        h = self.harness("grok")
        h.adapter._notify({"method": "session/update", "params": {"update": {"sessionUpdate": "available_commands_update", "availableCommands": [
            {"name": "always-approve", "description": "skip"}, {"name": "compact", "description": "Shorten", "input": {"hint": "what"}},
            {"name": "deep-research", "description": "Not compact at all"}]}}})
        self.assertEqual([c["name"] for c in commands.listing(h.run)], ["compact", "deep-research"])
        self.assertEqual([c["name"] for c in commands.listing(h.run, "comp")], ["compact", "deep-research"])
        with mock.patch.object(server.shutil, "which", return_value="/bin/x"), self.assertRaisesRegex(ValueError, "without asking"):
            server.start_run({"engine": "grok", "prompt": "/always-approve on", "cwd": h.run.cwd}, "")

    def test_an_acp_command_goes_as_typed(self):
        h = self.harness("grok")
        h.end_turn()
        server.run_command(h.run, ("compact", ""), "/compact", [])
        h.end_turn()
        self.assertEqual([p for m, p in h.rpc.calls if m == "session/prompt"][-1]["prompt"], [{"type": "text", "text": "/compact"}])

    def test_codex_commands_and_skills(self):
        replies = {**REPLIES, "skills/list": {"data": [{"skills": [{"name": "pdf", "path": "/s/pdf/SKILL.md", "description": "PDFs", "enabled": True}]}]},
                   "review/start": {"turn": {"id": "tu2"}}}
        with mock.patch.dict(REPLIES, replies):
            h = self.harness("codex")
            self.assertIn("pdf", [c["name"] for c in h.run.commands])
            with self.assertRaisesRegex(ValueError, "end first"):
                h.adapter.command("compact", "")
            h.end_turn()
            h.adapter.command("review", "")
            self.assertEqual(h.rpc.calls[-1], ("review/start", {"threadId": "th1", "target": {"type": "uncommittedChanges"}}))
            h.adapter._item({"type": "exitedReviewMode", "review": "Looks fine"}, done=True)
            self.assertEqual(h.run.final_text, "Looks fine")
            h.end_turn()
            with mock.patch.object(registry, "check_effort"):
                h.adapter.command("effort", "low")
            h.adapter.command("pdf", "read a.pdf")
            sent = h.rpc.calls[-1][1]
            self.assertEqual((sent["effort"], sent["input"][0]), ("low", {"type": "skill", "name": "pdf", "path": "/s/pdf/SKILL.md"}))
            with self.assertRaisesRegex(ValueError, "no /nope"):
                h.adapter.command("nope", "")

    def test_muse_commands_and_skills(self):
        with mock.patch.dict(REPLIES, {"skill/list": {"skills": [{"selector": "plan", "description": "Plan"}]}}):
            h = self.harness("muse")
            h.adapter.command("compact", "keep the API")
            self.assertEqual((h.rpc.calls[-1][0], h.rpc.calls[-1][1]["instructions"]), ("session/compact", "keep the API"))
            h.adapter.command("plan", "a page")
            self.assertEqual(h.rpc.calls[-1][1]["input"], [{"type": "skill", "selector": "plan", "arguments": "a page"}])


class AntigravityAcp(unittest.TestCase):
    def test_auto_flag_model_with_effort_and_usage(self):
        session = {"sessionId": "a1", "models": {"currentModelId": "gemini-4-neon-high", "availableModels": [
            {"modelId": "gemini-4-neon-high"}, {"modelId": "gemini-4-carbon-low"}]},
            "configOptions": [{"id": "model", "category": "model", "currentValue": "gemini-4-neon", "options": [{"value": "gemini-4-neon"}]}]}
        done = {"stopReason": "end_turn", "usage": {"inputTokens": 100, "outputTokens": 20, "cachedReadTokens": 50, "thoughtTokens": 5, "totalTokens": 170}}
        with mock.patch.dict(REPLIES, {"session/new": session, "session/prompt": done}):
            h = Harness("antigravity", model="gemini-4-carbon-low", autonomy="auto")
            self.addCleanup(h.stop)
            h.started()
            self.assertIn("--dangerously-skip-permissions", h.argv_used())
            self.assertIn(("session/set_model", {"sessionId": "a1", "modelId": "gemini-4-carbon-low"}), h.rpc.calls)
            h.end_turn()
            self.assertEqual({k: h.run.usage[k] for k in ("input", "cached", "output", "reasoning")},
                             {"input": 150, "cached": 50, "output": 20, "reasoning": 5})

    def test_allow_for_this_run_covers_the_same_command_only(self):
        h = Harness("antigravity")
        self.addCleanup(h.stop)
        h.started()

        def ask(command):
            h.adapter._request({"id": 1, "method": "session/request_permission", "params": {
                "toolCall": {"title": command, "kind": "execute", "rawInput": {"CommandLine": command, "WaitMsBeforeAsync": 1}},
                "options": [{"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]}})
        ask("ls")
        self.assertEqual(one(h.run)["title"], "ls")
        h.run.decide(one(h.run)["id"], "allow_session")
        ask("ls")
        self.assertEqual(h.run.pending, {})
        ask("rm x")
        self.assertEqual(len(h.run.pending), 1)

    def test_modstages_own_board_tools_do_not_ask_but_a_lookalike_does(self):
        h = Harness("antigravity")
        self.addCleanup(h.stop)
        h.started()

        def ask(raw):
            h.adapter._request({"id": 1, "method": "session/request_permission", "params": {
                "toolCall": {"title": "MCP Tool", "kind": "execute", "rawInput": raw}, "options": [{"optionId": "allow", "kind": "allow_once"}]}})
        ask({"ServerName": "modstage", "ToolName": "stage_join", "Arguments": {}})
        self.assertEqual((h.run.pending, h.rpc.answers[-1][1]["outcome"]["optionId"]), ({}, "allow"))
        ask({"command": "modstage.stage_join"})
        ask({"ServerName": "mail", "ToolName": "send", "Arguments": {"to": "x@y.z"}})
        items = list(h.run.pending.values())
        self.assertEqual(len(items), 2)
        self.assertIn("x@y.z", items[1]["detail"])

    def test_an_old_agy_falls_back_to_its_print_mode(self):
        with mock.patch.object(registry, "_agy_has_acp", return_value=False):
            spec = registry.load()["antigravity"]
        self.assertEqual(spec["protocol"], "stream-json")
        self.assertIn("cannot ask", registry._approval_note(spec))


if __name__ == "__main__":
    unittest.main()
