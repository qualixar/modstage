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

from .coordination import agent_env, brief, mcp_server
from .detail import args_detail, clip, edit_detail
from .images import NoImages
from .registry import argv
from .run import Run


def _short(value, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= limit else text[:limit] + "…"


NO_IMAGES = ("This CLI print adapter takes text only: ModStage cannot attach image files to it directly. "
             "Describe the image in words, or use Codex, Muse, Kimi, Qwen Code or OpenCode for images.")


class CliStreamAdapter:
    """Adapter for `claude -p` and `qodercli -p` NDJSON stream-json output."""

    def __init__(self, run: Run):
        self.run = run
        self.session_id: str | None = None
        self.proc: subprocess.Popen | None = None
        self.closed = False
        self.cancelling = False
        self.in_flight = False
        self.held: list[str] = []
        self.tools: dict[str, tuple[str, dict]] = {}
        self.message = ""
        self.restarts_to_interrupt = False
        self.reusable_between_turns = True
        self._lock = threading.Lock()
        self._mcp_cfg_path: str | None = None
        self._stderr_tail: deque[str] = deque(maxlen=5)
        self._seen_msg_ids: set[str] = set()
        self._turn_base: dict[str, float] = {"input": 0, "cached": 0, "output": 0, "cost": 0.0}

    def start(self) -> None:
        if self.run.start_images:
            raise NoImages(NO_IMAGES)
        self._launch(f"{brief(self.run)}\n\nTask:\n{self.run.prompt}")

    def send(self, text: str, images: list[dict] | None = None) -> str:
        if images:
            raise NoImages(NO_IMAGES)
        self.run.add("you", text)
        with self._lock:
            if self.in_flight:
                self.held.append(text)
                self.run.set(queued=len(self.held))
                return "queued: it runs when the current turn ends (interrupt first to redirect now)"
            self.in_flight = True
        self._launch(text)
        return "started a new turn"

    def interrupt(self) -> str:
        with self._lock:
            if not self.in_flight or self.proc is None or self.proc.poll() is not None:
                return "nothing running"
            self.cancelling = True
            self.proc.terminate()
        return "stopped"

    def close(self) -> None:
        self.closed = True
        with self._lock:
            proc = self.proc
            cfg_path = self._mcp_cfg_path
            self._mcp_cfg_path = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
        if cfg_path:
            try:
                os.unlink(cfg_path)
            except OSError:
                pass

    def _ensure_mcp_cfg_file(self) -> str:
        with self._lock:
            if self._mcp_cfg_path and os.path.exists(self._mcp_cfg_path):
                return self._mcp_cfg_path
            mcp = mcp_server(self.run)
            fd, path = tempfile.mkstemp(prefix="modstage-mcp-", suffix=".json")
            try:
                os.chmod(path, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"mcpServers": {"modstage": mcp}}, fh)
            except Exception:
                try:
                    os.unlink(path)
                except OSError:
                    pass
                raise
            self._mcp_cfg_path = path
            return path

    def _build_cmd(self, prompt: str) -> list[str]:
        run = self.run
        cmd = argv(run.spec, run.model, run.effort)
        if run.autonomy == "auto":
            cmd += list(run.spec.get("auto_args") or ["--dangerously-skip-permissions"])
        else:
            cmd += list(run.spec.get("ask_args") or [])
        cfg_path = self._ensure_mcp_cfg_file()
        cmd += ["--strict-mcp-config", "--mcp-config", cfg_path]
        if self.session_id:
            cmd += ["--resume", self.session_id]
        cmd += ["-p", "--", prompt]
        return cmd

    def _launch(self, prompt: str) -> None:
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
            cmd = self._build_cmd(prompt)
            env = {**os.environ, "NO_COLOR": "1", **agent_env(run)}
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
                if msg.get("type") == "result":
                    saw_result = True
                try:
                    self._event(msg)
                except Exception as exc:
                    run.add("warning", f"could not read an event: {exc}")
        finally:
            code = proc.wait()
        if self.run.adapter is not self or self.closed:
            return
        with self._lock:
            cancelled = self.cancelling
            self.cancelling = False
            next_text = self.held.pop(0) if self.held else None
            self.in_flight = bool(next_text)
            if self.proc is proc:
                self.proc = None
            err_tail = " | ".join(self._stderr_tail).strip()
        if cancelled:
            run.add("status", "interrupted")
            if next_text is not None:
                self._launch(next_text)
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
            self._launch(next_text)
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
                if denials:
                    msg_blk = f"{len(denials)} action(s) blocked in ask mode; restart with auto if edits are needed"
                    run.add("warning", msg_blk)
                    run.set(blocked=msg_blk)
                run.add("status", "turn finished")
