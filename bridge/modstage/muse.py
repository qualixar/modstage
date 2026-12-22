"""Muse through `muse serve`: the Muse Session Protocol (JSON-RPC 2.0), steerable mid-turn."""

from __future__ import annotations

from . import __version__

import json
import sys
import os
import time
import uuid

from . import commands, questions, registry
from .coordination import agent_env, brief, dropped_keys, mcp_server
from .images import attached, b64, split, with_paths
from .registry import argv
from .run import Run
from .stdio_rpc import StdioRpc

QUIET_KINDS = {"hookRun", "reminderChild", "userMessage"}


def _cid() -> str:
    """A UUIDv7 (time-ordered), which Muse requires; uuid.uuid7 exists only on Python 3.14+."""
    if hasattr(uuid, "uuid7"):
        return str(uuid.uuid7())
    ms = int(time.time() * 1000)
    raw = ms.to_bytes(6, "big") + os.urandom(10)
    raw = raw[:6] + bytes([0x70 | (raw[6] & 0x0F)]) + raw[7:8] + bytes([0x80 | (raw[8] & 0x3F)]) + raw[9:]
    return str(uuid.UUID(bytes=raw))


from .detail import args_detail, clip, edit_detail


def _short(value, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _args(raw) -> str:
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except json.JSONDecodeError:
        return _short(raw, 600)
    if isinstance(data, dict):
        for key in ("command", "path", "file_path", "pattern", "query", "url"):
            if key in data:
                return _short(str(data[key]), 600)
    return _short(data, 600)


def _effort_args(run: Run) -> list[str]:
    """Muse keeps a thinking effort per model in its settings (`model_reasoning_efforts`); for this host it is set
    the same way, one setting, for the model the run uses."""
    if not run.effort:
        return []
    from .registry import _models
    model = run.model or (_models.get("muse") or {}).get("default_model") or ""
    if not model:
        return []
    return ["-c", "model_reasoning_efforts=" + json.dumps({model: run.effort})]


def _stage_tools(run: Run) -> list[str]:
    """The ModStage MCP server as a host setting. Muse 1.4.9 refuses mcpServers in session/start and
    takes one server per `-c mcpServers.<name>=<json>`. Muse treats every env value there as a secret:
    each must be a whole `${VAR}` naming a variable set in Muse's own environment, or Muse refuses to
    start. Muse is given agent_env only (never PYTHONPATH / PYTHONSAFEPATH, which would leak into its
    shell), so only those names are referenced; the launcher's -P gives the PYTHONSAFEPATH protection."""
    server = mcp_server(run)
    given = agent_env(run)
    args = (["-P"] if sys.version_info >= (3, 11) else []) + server["args"]
    entry = {"mode": "optional", "command": server["command"], "args": args,
             "env": {key: "${" + key + "}" for key in server["env"] if key in given}}
    return ["-c", "mcpServers.modstage=" + json.dumps(entry)]


class MuseAdapter:
    def __init__(self, run: Run):
        self.run = run
        self.session_id: str | None = None
        self.turn_id: str | None = None
        self.stderr_tail: list[str] = []
        self.rpc = StdioRpc(argv(run.spec, run.model) + _effort_args(run) + _stage_tools(run), run.cwd,
                            on_notify=self._notify, on_request=self._request,
                            on_exit=self._exited, on_stderr=self._stderr, jsonrpc=True,
                            env=agent_env(run), drop=dropped_keys(run))

    # ---- control ----

    def start(self) -> None:
        run = self.run
        self.rpc.call("initialize", {"clientInfo": {"name": "modstage", "version": __version__}})
        self.rpc.notify("initialized")
        started = self.rpc.call("session/start", {"commandId": _cid(), "workspaceRoot": run.cwd,
                                                  "approvalMode": "allowAll" if run.autonomy == "auto" else "promptUnmatched"})
        session = started.get("session") or {}
        self.session_id = session.get("sessionId")
        run.set(session_id=self.session_id, model=session.get("modelId") or run.model)
        if command := commands.parse(run.prompt):
            self._load_commands()
            self.command(*command, run.start_images, echo=False)
            return
        self._turn(f"{brief(run)}\n\nTask:\n{run.prompt}", if_busy=None, images=run.start_images)
        self._load_commands()

    # ---- slash commands: MSP has a call or an input part for each ----

    def _load_commands(self) -> None:
        found = [commands.entry("compact", "Compact the conversation to free up the context window", "what to keep"),
                 commands.entry("goal", "Keep working until this goal is reached", "goal"),
                 commands.entry("model", "Switch the model", "model id"),
                 commands.entry("effort", "Switch the thinking effort", "low, medium, high, xhigh")]
        try:
            rows = self.rpc.call("skill/list", {"sessionId": self.session_id}, timeout=30).get("skills") or []
            found += [commands.entry(s["selector"], s.get("description"), s.get("argumentHint"), skill=True)
                      for s in rows if s.get("selector") and s["selector"] not in {f["name"] for f in found}]
        except Exception as exc:
            self.run.add("warning", f"could not list Muse's skills: {exc}")
        self.run.commands = found

    def command(self, name: str, args: str, files: list[dict] | None = None, echo: bool = True) -> str:
        run = self.run
        known = next((c for c in run.commands if c["name"] == name), None)
        if known is None:
            raise ValueError(f"Muse has no /{name} here. Type / to see what it has")
        if name in ("goal", "model", "effort") and not args:
            raise ValueError(f"/{name} needs a value")
        if name == "model":
            registry.check_model("muse", args)
        if name == "effort":
            registry.check_effort("muse", run.model, args)
        if echo:
            run.add("you", f"/{name} {args}".strip() + attached(files))
        base = {"commandId": _cid(), "sessionId": self.session_id}
        if known.get("skill"):
            self._turn(args, if_busy="steer", images=files, skill={"type": "skill", "selector": name, **({"arguments": args} if args else {})})
            return "started the skill"
        if name == "compact":
            self.rpc.call("session/compact", {**base, "ifBusy": "queue", **({"instructions": args} if args else {})})
            return "compacting"
        if name == "model":
            self.rpc.call("session/setModel", {**base, "model": {"modelId": args}})
            run.set(model=args)
        elif name == "effort":
            self.rpc.call("session/setReasoningEffort", {**base, "reasoningEffort": args})
            run.set(effort=args)
        else:
            self.rpc.call("goal/set", {**base, "objective": args})
            self._turn(args, if_busy="steer", images=files)
            return "goal set"
        return f"{name} is now {args}"

    def send(self, text: str, images: list[dict] | None = None) -> str:
        self.run.add("you", text + attached(images))
        if self.turn_id and self.run.status == "running":
            self.rpc.call("turn/steer", {"commandId": _cid(), "sessionId": self.session_id,
                                         "expectedTurnId": self.turn_id, "input": _inputs(text, images)})
            return "steered the running turn"
        self._turn(text, if_busy="steer", images=images)
        return "started a new turn"

    def interrupt(self) -> str:
        if self.run.status != "running":
            return "nothing running"
        params = {"commandId": _cid(), "sessionId": self.session_id}
        if self.turn_id:
            params["turnId"] = self.turn_id
        self.rpc.call("turn/interrupt", params)
        return "interrupt sent"

    def close(self) -> None:
        self.rpc.close()

    def _turn(self, text: str, if_busy: str | None, images: list[dict] | None = None, skill: dict | None = None) -> None:
        self.run.set(status="running", activity="thinking", partial="")
        params = {"commandId": _cid(), "sessionId": self.session_id, "input": [skill] + _inputs(text, images)[1:] if skill else _inputs(text, images)}
        if if_busy:
            params["ifBusy"] = if_busy
        reply = self.rpc.call("turn/start", params)
        self.turn_id = reply.get("turnId", self.turn_id)

    # ---- what Muse reports ----

    def _notify(self, msg: dict) -> None:
        method, p = msg["method"], msg.get("params") or {}
        run = self.run
        if method == "turn/started":
            self.turn_id = p.get("turnId", self.turn_id)
            run.set(status="running")
        elif method in ("item/started", "item/completed"):
            self._item(p.get("item") or {}, done=method == "item/completed")
        elif method == "item/delta" and p.get("field") in (None, "text"):
            run.set(partial=run.partial + str(p.get("delta", "")), activity="writing")
        elif method == "session/contextUsage":
            run.set_usage(context_used=p.get("usedTokens"), context_window=p.get("windowTokens"))
            if p.get("pressure") not in (None, "normal"):
                run.add("warning", f"context pressure: {p.get('pressure')}")
        elif method == "session/tokenUsage":
            cum = p.get("cumulative") or {}
            usage = p.get("usage") or {}
            run.set_usage(input=cum.get("promptTokens"), output=cum.get("outputTokens"),
                          cached=cum.get("cacheReadTokens"),
                          reasoning=(run.usage.get("reasoning") or 0) + (usage.get("reasoningTokens") or 0),
                          cost_usd=(cum.get("cost") or {}).get("usd"))
            if p.get("modelId"):
                run.set(model=p["modelId"])
        elif method == "turn/completed":
            terminal = p.get("terminal")
            if terminal == "failed":
                error = (p.get("error") or {}).get("message", "turn failed")
                run.add("error", error)
                run.set(status="error", error=error, activity="failed")
            elif terminal == "cancelled":
                run.add("status", "interrupted")
                run.set(status="interrupted", activity="interrupted")
            else:
                run.add("status", "turn finished — ready for next message")
                run.set(status="idle", activity="idle")

    def _item(self, item: dict, done: bool) -> None:
        run, kind = self.run, item.get("kind")
        if kind in QUIET_KINDS:
            return
        if kind == "toolCall":
            tool = item.get("tool", "tool")
            if not done:
                run.add("tool", f"{tool} {_args(item.get('args'))}", args_detail(item.get("args"), _args(item.get("args"))) or None)
                run.set(activity=f"{tool}: {_args(item.get('args'))[:60]}")
            else:
                out = item.get("output") or item.get("result") or item.get("outputPreview") or ""
                status = item.get("toolStatus") or item.get("status")
                run.add("result", f"{tool} {status}", clip(out) if out else None)
                run.set(activity="thinking")  # the tool is over: do not keep showing it
                if tool in ("write_file", "edit_file", "apply_patch", "str_replace"):
                    run.add("edit", f"edited {_args(item.get('args'))}", edit_detail(item.get("args")) or None)
                    run.touch([_args(item.get("args"))])
        elif kind == "agentMessage" and done:
            text = item.get("text", "")
            run.add("message", text)
            run.set(final_text=text, partial="")  # the last message of the turn is its answer
        elif kind == "reasoning":
            text = item.get("text") or item.get("summary") or ""
            if done and text:
                run.add("thinking", _short(text, 3000))
            run.set(activity="thinking")
        elif kind and done and kind not in ("agentMessage",):
            label = item.get("label") or item.get("fallbackText") or kind
            run.add("status", _short(f"{kind}: {label}", 200))

    def _request(self, msg: dict) -> None:
        method, p = msg["method"], msg.get("params") or {}
        if method == "userInput/request":
            self._ask(msg["id"], p)
            return
        if method != "approval/request":
            self.run.add("warning", f"Muse asked {method}; declined (not supported yet)")
            self.rpc.answer(msg["id"], error="modstage does not serve this request")
            return
        self.rpc.answer(msg["id"], {})  # acknowledge; the decision goes back through approval/decide
        choices = p.get("availableChoices") or []
        pick = lambda *decisions: next((c["choiceId"] for c in choices if c.get("decision") in decisions), None)
        subject = p.get("subject") or {}
        what = subject.get("command") or subject.get("path") or subject.get("target") or _args(p.get("rawArgs"))
        title = f"{p.get('toolName', 'tool')} {_short(str(what), 160)}"
        paths = [subject["path"]] if subject.get("path") else []

        def answer(choice: str) -> None:
            choice_id = {"allow": pick("approved"), "allow_session": pick("approvedForSession", "approved")} \
                .get(choice) or pick("denied", "abort")
            if choice_id:
                self.rpc.call("approval/decide", {"commandId": _cid(), "sessionId": self.session_id,
                                                  "approvalId": p["approvalId"], "choiceId": choice_id,
                                                  "requirementId": p["currentRequirementId"]})

        self.run.request_approval(subject.get("kind") or "tool", title, f"{p.get('toolName', 'tool')}: {what}", answer, paths)

    def _ask(self, rid, p: dict) -> None:
        self.rpc.answer(rid, {})  # acknowledge; the answer goes back through userInput/answer
        items = questions.from_muse(p.get("questions") or [])

        def answer(got: dict | None) -> None:
            base = {"commandId": _cid(), "sessionId": self.session_id, "userInputId": p.get("userInputId")}
            if got is None:
                self.rpc.call("userInput/cancel", {**base, "reason": "the user skipped it"})
            else:
                self.rpc.call("userInput/answer", {**base, "answers": questions.as_muse(items, got)})

        self.run.request_question(items[0]["text"] if items else "Muse has a question", items, answer)

    def _stderr(self, line: str) -> None:
        self.stderr_tail = (self.stderr_tail + [line.rstrip()])[-5:]

    def _exited(self, code: int) -> None:
        if self.run.adapter is not self:  # replaced by a restart or closed: not this run's news
            return
        if self.run.status in ("starting", "running"):
            said = " | ".join(line for line in self.stderr_tail if line)[:400]
            self.run.add("error", f"muse serve exited with code {code}" + (f": {said}" if said else ""))
            self.run.set(status="error", error=f"exited {code}", activity="exited")
        elif self.run.status == "idle":
            self.run.set(status="done", activity="closed")


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _inputs(text: str, images: list[dict] | None) -> list[dict]:
    """Text plus images as MSP TurnInputPart {type: image, base64Data, mediaType} (muse schema, 1.4.x)."""
    inline, by_path = split(images)
    return [_text(with_paths(text, by_path))] + [
        {"type": "image", "base64Data": b64(i), "mediaType": i["media_type"]} for i in inline]
