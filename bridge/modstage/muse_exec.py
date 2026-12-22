"""Muse Studio: Muse's picture, video and 3D tools, through `muse exec --json`.

`muse serve`, which the Muse agent uses, has no media tools (checked on Muse Code 1.5.0 and 1.5.1); `muse exec`
has them. It runs one turn per process and picks the session up again with --session-id, so a follow-up
("make it sunset") keeps its context. Nothing here can steer mid-turn: messages queue.

Events are records with a `payload_type`: task.lifecycle.* (a tool starting), tool.result, run.output.delta,
run.usage (tokens, and how much of the plan is used) and run.terminal.*.
"""

from __future__ import annotations

import os
import tempfile

from .cli_stream import CliStreamAdapter
from .detail import clip
from .images import split, with_paths
from .registry import argv

STUDIO_BRIEF = (
    "You are the media studio of a ModStage session. Make what the task asks for with your built-in "
    "image_generation, video_generation and 3D tools, never with code unless the task asks for code. Make exactly "
    "the number of files asked for (one when no number is given): each one uses up the person's plan. Wait for a "
    "render to finish. End with the path of every file you saved, one per line."
)
DOING = {"image_generation": "making an image", "video_generation": "making a video (this can take minutes)"}


class MuseExecAdapter(CliStreamAdapter):
    def _first_prompt(self) -> str:
        return f"{STUDIO_BRIEF}\n\nTask:\n{self.run.prompt}"

    def _build_cmd(self, prompt: str, files: list[dict] | None = None) -> list[str]:
        run = self.run
        inline, by_path = split(files)
        cmd = argv(run.spec, run.model, run.effort)
        cmd += list(run.spec.get("auto_args" if run.autonomy == "auto" else "ask_args") or [])
        for f in inline:
            cmd += ["--image", f["path"]]
        if inline:  # the media tools take paths, so name the files as well as showing them
            by_path = list(files or [])
        if self.session_id:
            cmd += ["--session-id", self.session_id]
        return cmd + ["--prompt-file", self._prompt_file(with_paths(prompt, by_path))]

    def _prompt_file(self, text: str) -> str:
        """The prompt in a private file (removed with the run): not visible in the process list."""
        with self._lock:
            old, self._mcp_cfg_path = self._mcp_cfg_path, None
        if old:
            try:
                os.unlink(old)
            except OSError:
                pass
        fd, path = tempfile.mkstemp(prefix="modstage-muse-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        with self._lock:
            self._mcp_cfg_path = path  # close() removes it
        return path

    def _is_last(self, msg: dict) -> bool:
        return str(msg.get("payload_type") or "").startswith("run.terminal.")

    def _event(self, msg: dict) -> None:
        run, kind = self.run, str(msg.get("payload_type") or "")
        p = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
        stream = msg.get("stream") or {}
        if stream.get("kind") == "session" and stream.get("id") and not self.session_id:
            self.session_id = stream["id"]
            run.set(session_id=self.session_id)
        if kind == "run.model.configured":
            run.set(model=p.get("model_id") or run.model)
        elif kind.startswith("task.lifecycle."):
            self._task(p.get("event") or {}, str(p.get("task_id") or ""))
        elif kind == "tool.result":
            facts = p.get("correlation_facts") or {}
            name = facts.get("tool_name") or "tool"
            text = str(p.get("text") or "")
            run.add("result", f"{name} {facts.get('outcome') or 'done'}", clip(text) if text else None)
            run.set(activity="thinking")
        elif kind == "run.output.delta":
            self.message += str(p.get("text") or "")
            run.set(partial=self.message, activity="writing")
        elif kind == "run.usage":
            self._usage(p)
        elif self._is_last(msg):
            self._end(p)

    def _task(self, event: dict, task_id: str) -> None:
        run = self.run
        kind = event.get("kind")
        if kind == "proposed" and str(event.get("task_kind") or "").startswith("tool."):
            name = event["task_kind"][5:]
            self.tools[task_id] = (name, {})
            run.add("tool", name)
            run.set(activity=DOING.get(name, name))
        elif kind == "status" and task_id in self.tools and event.get("message"):
            run.set(activity=f"{self.tools[task_id][0]}: {str(event['message'])[:80]}")
        elif kind in ("failed", "rejected", "cancelled") and task_id in self.tools:
            why = event.get("error") or event.get("reason") or event.get("message") or ""
            run.add("error", f"{self.tools[task_id][0]} {kind}" + (f": {str(why)[:600]}" if why else ""))

    def _usage(self, p: dict) -> None:
        run = self.run
        rows = [m for m in p.get("models") or [] if isinstance(m, dict)]
        total = lambda key: sum(int(m.get(key) or 0) for m in rows)
        run.set_usage(input=int(self._turn_base["input"]) + total("input_tokens"),
                      cached=int(self._turn_base["cached"]) + total("cached_tokens"),
                      output=int(self._turn_base["output"]) + total("output_tokens"))
        plan = p.get("allowance") or {}
        used = {k: (plan.get(k) or {}).get("used_percent") for k in ("window", "weekly")}
        if any(v is not None for v in used.values()):
            run.set(allowance=used)
            run.add("status", "Muse plan used: " + ", ".join(
                f"{v}% of the {name}" for v, name in ((used["window"], "5-hour window"), (used["weekly"], "week")) if v is not None))

    def _end(self, p: dict) -> None:
        run = self.run
        text = str(p.get("text") or self.message or "").strip()
        if text:
            run.add("message", text)
            run.set(final_text=text, partial="")
        self.message = ""
        if p.get("terminal") == "completed":
            run.add("status", "turn finished")
        elif not self.cancelling:
            why = str(p.get("reason") or p.get("terminal") or "turn failed")
            run.add("error", why)
            run.set(status="error", error=why, activity="failed")
