"""Agents with a print-mode NDJSON stream (`claude -p --output-format stream-json --verbose` and
`qodercli -p --output-format stream-json`): one turn per process, resumed via `--resume <session_id>`.

Messages sent while a turn is running queue in `self.held` and run as the next `--resume` turn
when the current turn ends. Interrupting terminates the running process cleanly.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from collections import deque

from . import commands, worker
from .coordination import agent_env, brief, dropped_keys, mcp_server
from .detail import args_detail, clip, edit_detail
from .images import attached, with_paths
from .registry import argv
from .run import APPROVAL_TIMEOUT_S, Run

# the ModStage MCP tool `claude -p --permission-prompt-tool` sends its permission requests to (see mcp_stdio)
PERMISSION_TOOL = "mcp__modstage__permission_prompt"
EDIT_TOOLS = ("edit", "write", "replace", "create")


def _short(value, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= limit else text[:limit] + "…"


class CliStreamAdapter:
    """Adapter for `claude -p` and `qodercli -p` NDJSON stream-json output."""

    def __init__(self, run: Run):
        self.run = run
        self.session_id: str | None = None
        self.proc: subprocess.Popen | None = None
        self.closed = False
        self.cancelling = False
        self.in_flight = False
        self.held: list[tuple[str, list[dict] | None]] = []
        self.tools: dict[str, tuple[str, dict]] = {}
        self.message = ""
        self.restarts_to_interrupt = False
        self.reusable_between_turns = True
        self._lock = threading.Lock()
        self._mcp_cfg_path: str | None = None
        self._worker_settings: str | None = None  # the settings file of a light start
        self._stderr_tail: deque[str] = deque(maxlen=5)
        self._seen_msg_ids: set[str] = set()
        self._turn_base: dict[str, float] = {"input": 0, "cached": 0, "output": 0, "cost": 0.0}
        # permission requests waiting on the person (released as denied when the turn or the run ends)
        self._asking: set[threading.Event] = set()
        # what the person allowed for the rest of this run ("Allow for this run")
        self._allowed_for_run: set[str] = set()

    def start(self) -> None:
        worker.prepared(self.run, worker.claude_settings)  # decided before the task text, which says how it started
        self._launch(self._first_prompt(), self.run.start_images)

    def _first_prompt(self) -> str:
        if commands.parse(self.run.prompt):
            return self.run.prompt  # a slash command goes as typed: nothing may stand before the slash
        return f"{brief(self.run)}\n\nTask:\n{self.run.prompt}"

    def send(self, text: str, images: list[dict] | None = None) -> str:
        self.run.add("you", text + attached(images))
        with self._lock:
            if self.in_flight:
                self.held.append((text, images))
                self.run.set(queued=len(self.held))
                return "queued: it runs when the current turn ends (interrupt first to redirect now)"
            self.in_flight = True
        self._launch(text, images)
        return "started a new turn"

    def interrupt(self) -> str:
        with self._lock:
            if not self.in_flight or self.proc is None or self.proc.poll() is not None:
                return "nothing running"
            self.cancelling = True
            self.proc.terminate()
        self._release_asks()
        return "stopped"

    def close(self) -> None:
        self.closed = True
        self._release_asks()
        with self._lock:
            proc = self.proc
            files = [f for f in (self._mcp_cfg_path, self._worker_settings) if f]
            self._mcp_cfg_path = self._worker_settings = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
        for path in files:
            self._remove(path)

    @staticmethod
    def _remove(path: str) -> None:
        try:
            os.unlink(path)
        except OSError:
            pass

    def _ensure_mcp_cfg_file(self) -> str:
        with self._lock:
            if self._mcp_cfg_path and os.path.exists(self._mcp_cfg_path):
                return self._mcp_cfg_path
            mcp = mcp_server(self.run, permission_prompt=self._asks_through_modstage())
            if self._asks_through_modstage():
                # a permission request waits on a person: never let the CLI give up on it first
                mcp["timeout"] = int((APPROVAL_TIMEOUT_S + 60) * 1000)
            fd, path = tempfile.mkstemp(prefix="modstage-mcp-", suffix=".json")
            try:
                os.chmod(path, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"mcpServers": {**worker.tools(self.run), "modstage": mcp}}, fh)
            except Exception:
                try:
                    os.unlink(path)
                except OSError:
                    pass
                raise
            self._mcp_cfg_path = path
            return path

    def _build_cmd(self, prompt: str, files: list[dict] | None = None) -> list[str]:
        run = self.run
        cmd = argv(run.spec, run.model, run.effort)
        if run.autonomy == "auto":
            cmd += list(run.spec.get("auto_args") or ["--dangerously-skip-permissions"])
        else:
            cmd += list(run.spec.get("ask_args") or [])
            if self._asks_through_modstage():
                cmd += [a.replace("{tool}", PERMISSION_TOOL) for a in run.spec["prompt_tool_args"]]
        cfg_path = self._ensure_mcp_cfg_file()
        if not run.spec.get("keep_user_mcp"):
            cmd.append("--strict-mcp-config")
        cmd += ["--mcp-config", cfg_path]
        if self._worker_settings:  # a turn is a process of its own: the last one's file goes
            self._remove(self._worker_settings)
            self._worker_settings = None
        if (light := worker.prepared(run, lambda: worker.claude_args(run)) if run.engine == "claude" else None) is not None:
            flags, self._worker_settings = light
            cmd += flags
        if self.session_id:
            cmd += ["--resume", self.session_id]
        attach = run.spec.get("attach_args")  # a CLI that takes files on its command line (Qoder)
        for f in (files or []) if attach else []:
            cmd += [a.replace("{path}", f["path"]) for a in attach]
        cmd += ["-p", "--", prompt if attach else with_paths(prompt, files)]
        return cmd

    # ---- permission requests (ask mode, CLIs with a permission prompt tool) ----

    def _asks_through_modstage(self) -> bool:
        return self.run.autonomy == "ask" and bool(self.run.spec.get("prompt_tool_args"))

    @staticmethod
    def _what(inp: dict) -> str:
        for k in ("command", "cmd", "file_path", "notebook_path", "path", "pattern", "query", "url"):
            if inp.get(k):
                return str(inp[k])
        return ""

    @staticmethod
    def _run_key(tool: str, inp: dict) -> str:
        """What "Allow for this run" covers: a shell command only when it is the same command again, any
        other tool by name (writes are still fenced one by one)."""
        if tool == "Bash":
            return f"Bash\0{inp.get('command') or ''}"
        return tool

    def ask_permission(self, body: dict) -> dict:
        """One permission request from the CLI, raised in the Needs-you inbox. Blocks until the person
        decides, the approval times out, or the turn or run ends; anything but an allow is a deny."""
        run = self.run
        if not run.spec.get("prompt_tool_args"):
            return {"behavior": "deny", "message": "this run does not ask through ModStage"}
        tool = str(body.get("tool_name") or "tool")[:120]
        inp = body.get("input") if isinstance(body.get("input"), dict) else {}
        what = self._what(inp)
        path = (inp.get("file_path") or inp.get("notebook_path") or inp.get("path")) if any(
            w in tool.lower() for w in EDIT_TOOLS) else None
        if path:
            ok, reason = run.guard_write(str(path))
            if not ok:
                return {"behavior": "deny", "message": f"ModStage blocked this write: {reason}"}
        key = self._run_key(tool, inp)
        with self._lock:
            allowed = key in self._allowed_for_run
        if allowed:
            run.add("approval", f"allowed for this run: {tool} {_short(what, 160)}".strip())
            return {"behavior": "allow"}
        done = threading.Event()
        verdict: dict = {"choice": "deny"}

        def answer(choice: str) -> None:
            verdict["choice"] = choice
            if choice == "allow_session":
                with self._lock:
                    self._allowed_for_run.add(key)
            done.set()

        with self._lock:
            if self.closed:
                return {"behavior": "deny", "message": "the run was closed"}
            self._asking.add(done)
        title = f"{tool} `{_short(what, 160)}`" if what else tool
        try:
            run.set(activity=f"waiting on you: {tool}")
            run.request_approval("edit" if path else "execute" if tool == "Bash" else "tool", title,
                                 args_detail(inp, what) or what, answer,
                                 [str(path)] if path else None)
            done.wait(APPROVAL_TIMEOUT_S + 10)
        finally:
            with self._lock:
                self._asking.discard(done)
        if verdict["choice"] in ("allow", "allow_session"):
            return {"behavior": "allow"}
        return {"behavior": "deny", "message": "The user denied this in ModStage. Do not retry it; ask them, "
                                              "or continue without it."}

    def _release_asks(self) -> None:
        with self._lock:
            waiting = list(self._asking)
            self._asking.clear()
        for ev in waiting:
            ev.set()

    def _launch(self, prompt: str, files: list[dict] | None = None) -> None:
        run = self.run
        with self._lock:
            self.in_flight = True
            self.cancelling = False
            self.message = ""
            self.tools.clear()
            self._stderr_tail.clear()
            self._seen_msg_ids.clear()
            self._turn_base = {
                "input": int(run.usage.get("input") or 0),
                "cached": int(run.usage.get("cached") or 0),
                "output": int(run.usage.get("output") or 0),
                "cost": float(run.usage.get("cost_usd") or 0.0),
            }
        run.set(status="running", activity="thinking", blocked="", queued=len(self.held))
        try:
            cmd = self._build_cmd(prompt, files)
            gone = dropped_keys(run)
            env = {**{k: v for k, v in os.environ.items() if k not in gone}, "NO_COLOR": "1", **agent_env(run)}
            # Strip CLAUDECODE nesting guard so bridge-managed claude runs cleanly even if bridge was
            # started from inside a Claude Code session.
            if run.engine == "claude":
                env.pop("CLAUDECODE", None)
            proc = subprocess.Popen(
                cmd,
                cwd=run.cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=env,
            )
        except Exception as exc:
            with self._lock:
                self.in_flight = False
                self.proc = None
            err = f"failed to start {run.engine}: {exc}"
            run.add("error", err)
            run.set(status="error", error=err, activity="exited", queued=0)
            return
        with self._lock:
            self.proc = proc
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        threading.Thread(target=self._drain_err, args=(proc,), daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        run = self.run
        saw_result = False
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if self._is_last(msg):
                    saw_result = True
                try:
                    self._event(msg)
                except Exception as exc:
                    run.add("warning", f"could not read an event: {exc}")
        finally:
            code = proc.wait()
            self._release_asks()  # a CLI that is gone cannot take an answer
        if self.run.adapter is not self or self.closed:
            return
        with self._lock:
            cancelled = self.cancelling
            self.cancelling = False
            next_text, next_files = self.held.pop(0) if self.held else (None, None)
            self.in_flight = bool(next_text)
            if self.proc is proc:
                self.proc = None
            err_tail = " | ".join(self._stderr_tail).strip()
        if cancelled:
            run.add("status", "interrupted")
            if next_text is not None:
                self._launch(next_text, next_files)
                return
            run.set(status="interrupted", activity="interrupted", queued=0)
            return
        if not saw_result:
            if code != 0:
                detail = f"{run.engine} exited with code {code}" + (f": {err_tail}" if err_tail else "")
                run.add("error", _short(detail, 600))
                run.set(status="error", error=_short(detail, 240), activity="exited", queued=0)
                return
            if self.message.strip():
                run.add("message", self.message.strip())
                run.set(final_text=self.message.strip(), partial="")
            run.add("status", "turn finished")
        if next_text is not None:
            self._launch(next_text, next_files)
            return
        if run.status not in ("error", "interrupted"):
            run.set(status="idle", activity="idle", queued=0)

    def _drain_err(self, proc: subprocess.Popen) -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            txt = line.strip()
            if txt:
                with self._lock:
                    self._stderr_tail.append(txt[:240])

    def _is_last(self, msg: dict) -> bool:
        return msg.get("type") == "result"

    def _event(self, msg: dict) -> None:
        run = self.run
        ev = msg.get("type")
        if ev == "system" and msg.get("subtype") == "init":
            sid = msg.get("session_id")
            if sid:
                self.session_id = sid
                run.set(session_id=sid)
            if msg.get("model"):
                run.set(model=msg["model"])
            run.commands = [commands.entry(c) if isinstance(c, str) else commands.entry(c.get("name", ""), c.get("description"))
                            for c in msg.get("slash_commands") or []]
            return
        if ev == "assistant":
            inner = msg.get("message") or {}
            msg_id = inner.get("id") or msg.get("uuid")
            usage = inner.get("usage") or {}
            if usage and (not msg_id or msg_id not in self._seen_msg_ids):
                if msg_id:
                    self._seen_msg_ids.add(str(msg_id))
                raw_in = usage.get("input_tokens") or 0
                c_create = usage.get("cache_creation_input_tokens") or 0
                c_read = usage.get("cache_read_input_tokens") or 0
                out_tok = usage.get("output_tokens") or 0
                total_in = raw_in + c_create + c_read
                run.add_usage(input=total_in, cached=c_read, output=out_tok)
                used = total_in + out_tok
                if used:
                    run.set_usage(context_used=used)
            for block in inner.get("content") or []:
                btype = block.get("type")
                if btype == "thinking" and block.get("thinking"):
                    run.add("thinking", _short(block["thinking"], 3000))
                    run.set(activity="thinking")
                elif btype == "text" and block.get("text"):
                    self.message = (self.message + "\n" + block["text"]).strip() if self.message else block["text"]
                    run.set(partial=self.message, activity="writing")
                elif btype == "tool_use":
                    name = block.get("name") or "tool"
                    inp = block.get("input") or {}
                    tid = block.get("id") or ""
                    what = ""
                    if isinstance(inp, dict):
                        for k in ("command", "cmd", "file_path", "notebook_path", "path", "pattern", "query", "url"):
                            if inp.get(k):
                                what = str(inp[k])
                                break
                    self.tools[tid] = (name, inp if isinstance(inp, dict) else {})
                    run.add("tool", f"{name} {_short(what, 600)}".strip(), args_detail(inp, what) or None)
                    run.set(activity=f"{name}: {_short(what, 60)}" if what else name)
                    if any(w in name.lower() for w in ("edit", "write", "replace", "create")):
                        path = (inp.get("file_path") or inp.get("notebook_path") or inp.get("path")) if isinstance(inp, dict) else None
                        if path:
                            run.add("edit", f"edited {path}", edit_detail(inp) or None)
                            run.touch([str(path)])
            return
        if ev == "user":
            inner = msg.get("message") or {}
            for block in inner.get("content") or []:
                if block.get("type") == "tool_result":
                    tid = block.get("tool_use_id") or ""
                    name, _ = self.tools.pop(tid, ("tool", {}))
                    raw = block.get("content")
                    if isinstance(raw, list):
                        out = "\n".join(str(x.get("text", "")) for x in raw if isinstance(x, dict))
                    else:
                        out = str(raw or "")
                    run.add("result", f"{name} done", clip(out) if out.strip() else None)
                    if name != "Read":  # Read only hands back a file that was already there
                        run.add_media_blocks(raw, name)
            return
        if ev == "result":
            sid = msg.get("session_id")
            if sid:
                self.session_id = sid
                run.set(session_id=sid)
            usage = msg.get("usage") or {}
            cost = msg.get("total_cost_usd")
            model_usage = msg.get("modelUsage") or {}
            ctx_win = None
            if isinstance(model_usage, dict):
                wins = [int(v.get("contextWindow") or 0) for v in model_usage.values() if isinstance(v, dict)]
                if wins and max(wins) > 0:
                    ctx_win = max(wins)
            if usage or cost is not None or ctx_win:
                fields: dict = {}
                if any(k in usage for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")):
                    turn_in = (
                        (usage.get("input_tokens") or 0)
                        + (usage.get("cache_creation_input_tokens") or 0)
                        + (usage.get("cache_read_input_tokens") or 0)
                    )
                    fields["input"] = int(self._turn_base["input"]) + turn_in
                if "cache_read_input_tokens" in usage:
                    fields["cached"] = int(self._turn_base["cached"]) + (usage.get("cache_read_input_tokens") or 0)
                if "output_tokens" in usage:
                    fields["output"] = int(self._turn_base["output"]) + (usage.get("output_tokens") or 0)
                if cost is not None:
                    fields["cost_usd"] = round(float(self._turn_base["cost"]) + float(cost), 4)
                if ctx_win:
                    fields["context_window"] = ctx_win
                run.set_usage(**fields)
            text = (msg.get("result") or self.message or "").strip()
            if text:
                run.add("message", text)
                run.set(final_text=text, partial="")
            self.message = ""
            if msg.get("is_error") or msg.get("subtype") == "error_during_execution":
                errs = msg.get("errors") or []
                err = "; ".join(str(e) for e in errs) if errs else (msg.get("error_message") or "turn failed")
                run.add("error", err)
                run.set(status="error", error=err, activity="failed")
            else:
                denials = msg.get("permission_denials") or []
                if denials and self._asks_through_modstage():
                    run.add("status", f"{len(denials)} action(s) denied this turn")
                elif denials:
                    msg_blk = f"{len(denials)} action(s) blocked in ask mode; restart with auto if edits are needed"
                    run.add("warning", msg_blk)
                    run.set(blocked=msg_blk)
                run.add("status", "turn finished")
