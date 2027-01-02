"""A run: one external agent session and everything seen of it.

Holds the event log, usage, the Needs-you inbox (approval requests waiting on a person),
the files this run has touched (for claims), and when it last did anything (stuck detection).
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from . import media as media_files
from . import questions as question_forms

RUNS_DIR = Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage")) / "runs"
MAX_EVENTS = 4000
LIVE = ("starting", "running")
AUTO_QUESTION_S = 60  # nobody may be watching an auto run: a question waits this long, then the agent goes on
APPROVAL_TIMEOUT_S = float(os.environ.get("MODSTAGE_APPROVAL_TIMEOUT", "600"))
STUCK_AFTER_S = 300

# every run this bridge holds, by id (shared by the server, claims and the board API)
RUNS: dict[str, "Run"] = {}

# answer(choice) where choice is "allow", "allow_session" or "deny"
Answer = Callable[[str], None]


def asks_person(spec: dict) -> bool:
    """False for a CLI that cannot ask before a risky step, so refuses it instead (Qoder's print mode)."""
    return spec.get("approvals") != "cli" or bool(spec.get("prompt_tool_args"))


class Run:
    def __init__(self, spec: dict, prompt: str, cwd: str, model: str | None, label: str | None,
                 autonomy: str = "ask", owns: list[str] | None = None, owner: str = "", effort: str = "",
                 host_session_id: str = "", owner_surface: str | None = None, owner_hash: str = "",
                 setup: str = "full", tools: list[str] | None = None):
        self.id = uuid.uuid4().hex[:8]
        self.engine = spec["id"]
        self.spec = spec
        self.prompt = prompt
        self.cwd = cwd
        self.model = model
        # the thinking effort asked for at start ('' = the CLI's own default); adapters set it to what the CLI reports back
        self.effort = effort or ""
        self.label = label or prompt.strip().splitlines()[0][:80]
        self.autonomy = "auto" if autonomy == "auto" else "ask"
        self.owns = list(owns or [])
        # "worker": started with what the task needs (worker.py); `tools` are the MCP servers it gets beside that
        self.setup = "worker" if setup == "worker" else "full"
        self.tools = list(tools or [])
        # the Claude Code session that started this run: its panel, band and tools see it, others do not
        self.owner = owner or ""
        self.owner_surface = (
            owner_surface if owner_surface in ("antigravity", "claude")
            else ("antigravity" if str(host_session_id or "").strip() else "claude")
        )
        self.owner_hash = str(owner_hash or "").strip()[:128]
        # optional Antigravity host conversation id for hierarchical Workspace -> Session scoping
        self.host_session_id = str(host_session_id or "").strip()[:120] if self.owner_surface == "antigravity" else ""
        # set when the CLI refused an action it could not ask about (headless agy); cleared on the next turn
        self.blocked = ""
        # messages sent while a turn runs that the CLI holds until it ends (agents that cannot steer)
        self.queued = 0
        self.start_images: list[dict] = []  # images handed over with the task, sent with the first turn
        self.media: list[dict] = []  # pictures, video, sound and 3D files this run made
        self.commands: list[dict] = []  # slash commands its CLI says it has (commands.entry)
        self.allowance: dict | None = None  # how much of the plan is used, when the CLI says
        from .registry import _approval_note
        self.approval_note = _approval_note(spec)
        self.status = "starting"
        self.activity = "starting"
        self.started_at = time.time()
        self.last_activity = self.started_at
        self.ended_at: float | None = None
        self.final_text = ""
        self.partial = ""
        self.error: str | None = None
        self.session_id: str | None = None
        self.usage = {
            "input": 0, "cached": 0, "output": 0, "reasoning": 0,
            "context_used": 0, "context_window": None, "cost_usd": None,
        }
        self.touched: list[str] = []
        self.board_token = uuid.uuid4().hex + uuid.uuid4().hex
        self.coordination = "prompt"  # becomes "mcp" when the agent's ModStage tools connect
        self.pending: dict[str, dict] = {}
        self._answers: dict[str, Answer] = {}
        self._timers: dict[str, threading.Timer] = {}
        self.events: list[dict] = []
        self.seq = 0
        self.adapter = None
        # an idle run whose process was closed to free memory (idle.py); the next message restarts it
        self.parked = False
        self.resume_id: str | None = None  # the CLI's own thread to reopen on that restart, when it can
        self.fallback_prompt = ""  # the recap to use if that thread cannot be reopened
        self.gate = threading.Lock()  # one of: a request acting on this run, or parking it
        self._lock = threading.RLock()
        self._changed = threading.Condition(self._lock)
        self._history_base = RUNS_DIR.parent
        self._last_hist_save = 0.0
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        self._log = (RUNS_DIR / f"{self.id}.jsonl").open("a", encoding="utf-8")
        self._save_history(force=True)

    def _save_history(self, force: bool = False) -> None:
        now = time.time()
        if not force and (now - self._last_hist_save) < 1.5:
            return
        self._last_hist_save = now
        try:
            from . import history
            snap = self.summary()
            snap["ended_at"] = self.ended_at
            history.save_run(
                self._history_base,
                snap,
                final_text=self.final_text,
                owner_surface=getattr(self, "owner_surface", ""),
                owner_hash=getattr(self, "owner_hash", ""),
            )
        except Exception:
            pass

    # ---- writes (adapters call these from their reader threads) ----

    def add(self, kind: str, text: str, detail: str | None = None, media: dict | None = None) -> None:
        with self._changed:
            self.seq += 1
            self.last_activity = time.time()
            event = {"seq": self.seq, "ts": self.last_activity, "kind": kind, "text": text[:4000]}
            if detail:
                event["detail"] = detail[:4000]
            if media:
                event["media"] = media
            self.events.append(event)
            del self.events[:-MAX_EVENTS]
            if not self._log.closed:  # a closed run may still hear from its exiting process
                self._log.write(json.dumps(event) + "\n")
                self._log.flush()
            self._changed.notify_all()
        if kind in ("result", "message"):
            for path in media_files.paths_in(f"{text}\n{detail or ''}", self.cwd, self.started_at):
                self.add_media(path)

    def add_media(self, path: str, source: str = "") -> dict | None:
        """Keep a media file this run made and show it in the stream. None when it is not media, or already kept."""
        found = media_files.describe(path)
        if not found:
            return None
        with self._changed:
            if len(self.media) >= media_files.MAX_PER_RUN or any(
                    m["path"] == found["path"] and m["bytes"] == found["bytes"] for m in self.media):
                return None
            item = {"id": uuid.uuid4().hex[:10], **found}
            self.media.append(item)
        self.add("media", f"{item['kind']} · {item['name']} · {media_files.size_text(item['bytes'])}"
                 + (f" · {source}" if source else ""), item["path"], media=item)
        return item

    def add_media_blocks(self, content: object, source: str = "") -> None:
        """Every picture or sound a tool result carries, inline or as a link to a file."""
        for data, mime in media_files.blocks(content):
            saved = media_files.save_inline(self._history_base / "media" / self.id, data, mime)
            if saved:
                self.add_media(saved, source)
        for path in media_files.links(content):
            self.add_media(path, source)

    def media_item(self, mid: str) -> dict | None:
        with self._lock:
            return next((dict(m) for m in self.media if m["id"] == mid), None)

    def set(self, **fields) -> None:
        with self._changed:
            for key, value in fields.items():
                setattr(self, key, value)
            if fields.get("status") in ("idle", "done", "error", "interrupted"):
                self.ended_at = time.time()
                self._expire_pending("the turn ended")
            elif fields.get("status") in LIVE:
                self.ended_at = None
            self.last_activity = time.time() if "activity" in fields or "partial" in fields else self.last_activity
            self._changed.notify_all()
        status = fields.get("status")
        if status:
            from .board import board_for
            from .claims import BOARD
            if status in ("done", "error"):
                BOARD.ended(self)
            else:
                board_for(self.cwd).heartbeat(self.id, "working" if status in LIVE else "idle")
            self._save_history(force=True)
        elif "model" in fields or "final_text" in fields or "error" in fields:
            self._save_history(force=False)

    def set_usage(self, **fields) -> None:
        with self._changed:
            self.usage.update({k: v for k, v in fields.items() if v is not None})
            self._changed.notify_all()
        self._save_history(force=True)

    def add_usage(self, **deltas) -> None:
        """Live counting for agents that report usage per model call."""
        with self._changed:
            for key, value in deltas.items():
                if value:
                    self.usage[key] = (self.usage.get(key) or 0) + value
            self._changed.notify_all()
        self._save_history(force=False)

    def touch(self, paths: list[str]) -> None:
        """Record files this run changed; the board reports overlaps with other live runs."""
        from .claims import BOARD
        fresh = []
        with self._lock:
            for path in paths:
                full = os.path.normpath(os.path.join(self.cwd, path))
                if full not in self.touched:
                    self.touched.append(full)
                    fresh.append(full)
        for full in fresh:
            BOARD.touched(self, full)

    def guard_write(self, path: str) -> tuple[bool, str]:
        """The fence at the write: ask the board whether this run may write `path` right now. Called by an
        adapter before it lets a write happen, on every write, whatever approval the run was given earlier.
        A rejection is logged on this run and on the run that holds the file."""
        from .board import board_for
        board = board_for(self.cwd)
        verdict = board.check_write(self.id, path)
        if verdict["ok"]:
            return True, ""
        reason = verdict["reason"]
        self.add("conflict", f"write blocked: {reason}")
        board.note(f"{board.name(self.id)} write to {verdict['path']} blocked: {reason}"[:300])
        other = RUNS.get(verdict.get("holder", ""))
        if other is not None and other is not self:
            other.add("conflict", f"{self.engine} run {self.id} tried to write {verdict['path']}, which this run holds; the write was blocked")
        return False, reason

    # ---- the Needs-you inbox ----

    def request_approval(self, kind: str, title: str, detail: str, answer: Answer,
                         paths: list[str] | None = None) -> None:
        """An agent wants permission. Auto runs are answered at once; ask runs wait for a person.
        No answer within APPROVAL_TIMEOUT_S is a deny."""
        from .claims import BOARD
        warning = BOARD.conflict_note(self, paths or [])
        if self.autonomy == "auto" and not warning:
            self.add("approval", f"auto-allowed: {title}", detail)
            answer("allow")
            return
        item = {"id": uuid.uuid4().hex[:10], "run_id": self.id, "engine": self.engine, "kind": kind, "title": title[:300],
                "detail": (detail or "")[:4000], "warning": warning, "asked_at": time.time()}
        self._wait_for_person(item, answer, (warning + "\n" if warning else "") + (detail or ""))

    def _wait_for_person(self, item: dict, answer: Callable, said: str) -> None:
        """Put one approval or question in the inbox and start its clock: no answer in time is a deny."""
        aid = item["id"]
        with self._changed:
            self.pending[aid] = item
            self._answers[aid] = answer
            self._changed.notify_all()
        self.add("needs-you", item["title"], said)
        # the auto-deny clock: daemon so it never holds the bridge open, cancelled when someone decides
        wait = min(AUTO_QUESTION_S, APPROVAL_TIMEOUT_S) if item.get("questions") and self.autonomy == "auto" else APPROVAL_TIMEOUT_S
        timer = threading.Timer(wait, lambda: self.decide(aid, "deny", why="no answer in time"))
        timer.daemon = True
        self._timers[aid] = timer
        timer.start()

    def _settle(self, aid: str) -> tuple[dict | None, Callable | None]:
        """Take one item out of the inbox: whoever takes it is the only one to answer it."""
        with self._changed:
            item = self.pending.pop(aid, None)
            answer = self._answers.pop(aid, None)
            timer = self._timers.pop(aid, None)
            self._changed.notify_all()
        if timer is not None:
            timer.cancel()
        return item, answer

    def request_question(self, title: str, questions: list[dict], answer: Callable[[dict | None], None]) -> None:
        """An agent asks the person something. Never answered for them, not even in an auto run.
        answer(None) means it was skipped, or nobody answered in time."""
        item = {"id": uuid.uuid4().hex[:10], "run_id": self.id, "engine": self.engine, "kind": "question",
                "title": title[:300], "detail": "\n".join(q["text"] for q in questions)[:4000], "warning": "",
                "questions": questions, "asked_at": time.time()}
        self._wait_for_person(item, answer, item["detail"])

    def answer_question(self, aid: str, answers: object, by: str = "") -> bool:
        """The person's answers. ValueError when they do not fit what was asked; the question then stays open."""
        with self._lock:
            item = self.pending.get(aid)
        if not item or not item.get("questions"):
            return False
        checked = question_forms.check(item["questions"], answers)
        item, answer = self._settle(aid)
        if not item or not answer:
            return False
        said = "; ".join(f"{q['header'] or q['text'][:60]}: {', '.join(checked[q['id']])}" for q in item["questions"] if q["id"] in checked)
        self.add("approval", f"answered: {said or item['title']}", self._who(by) or None)
        self._deliver(answer, checked)
        return True

    @staticmethod
    def _who(by: str) -> str:
        return {
            "claude": "decided by the user in Claude chat",
            "panel": "decided by the user in the panel",
            "user": "decided by the user",
            "antigravity": "decided by the user in Antigravity",
        }.get(by, "")

    def _deliver(self, answer: Callable, value: object) -> None:
        try:
            answer(value)
        except Exception as exc:  # the agent may have moved on; show it, do not crash
            self.add("warning", f"could not deliver the decision: {exc}")

    def decide(self, aid: str, choice: str, why: str = "", by: str = "") -> bool:
        item, answer = self._settle(aid)
        if not item or not answer:
            return False
        if item.get("questions"):
            self.add("approval", f"not answered: {item['title']}", "; ".join(x for x in (self._who(by), why) if x) or None)
            self._deliver(answer, None)
            return True
        verb = {"allow": "allowed", "allow_session": "allowed for this session"}.get(choice, "denied")
        self.add("approval", f"{verb}: {item['title']}", "; ".join(x for x in (self._who(by), why) if x) or None)
        self._deliver(answer, choice if choice in ("allow", "allow_session") else "deny")
        return True

    def go_auto(self, on: bool, by: str = "") -> None:
        """The person switches this run to Auto (what is waiting is allowed) or back to asking."""
        self.set(autonomy="auto" if on else "ask")
        self.add("status", "Auto from here: approvals are answered at once" if on else "asks first again", self._who(by) or None)
        if on:
            for item in list(self.pending.values()):
                if not item.get("questions") and not item.get("warning"):
                    self.decide(item["id"], "allow", why="switched to Auto", by=by)

    def send_refusal(self) -> str:
        """Why a message must not go to this run now, or "". A message is never an approval: sending one
        while the agent waits on a decision would start a new turn over it (seen with Antigravity)."""
        with self._lock:
            waiting = list(self.pending.values())
        if not waiting:
            return ""
        if waiting[0].get("questions"):
            return f"Answer the question above first ({waiting[0]['title']}), or skip it."
        return (f"Answer the approval above first ({waiting[0]['title']}): Allow, Allow for this run or Deny. "
                "A message is not an approval, and sending one now could cancel the waiting action.")

    def _expire_pending(self, why: str) -> None:
        for aid in list(self.pending):
            self.pending.pop(aid, None)
            self._answers.pop(aid, None)
            timer = self._timers.pop(aid, None)
            if timer is not None:
                timer.cancel()

    # ---- reads ----

    def wait(self, timeout: float, through_approvals: bool = False) -> bool:
        """Block until the run leaves a live status or needs a person; True if it did.
        through_approvals: keep waiting while the person decides, until the turn itself ends."""
        import time as _t
        deadline = _t.time() + timeout
        with self._changed:
            while self.status in LIVE and (through_approvals or not self.pending):
                left = deadline - _t.time()
                if left <= 0:
                    return False
                self._changed.wait(left)
        return True

    def summary(self) -> dict:
        with self._lock:
            now = time.time()
            end = self.ended_at or now
            quiet = round(now - self.last_activity) if self.status in LIVE else 0
            return {
                "id": self.id, "engine": self.engine, "name": self.spec.get("name", self.engine),
                "color": self.spec.get("color"), "steer": self.spec.get("steer", "queue"),
                "model": self.model, "effort": self.effort, "label": self.label, "cwd": self.cwd,
                "host_session_id": self.host_session_id,
                "status": self.status, "activity": self.activity, "autonomy": self.autonomy,
                "setup": self.setup, "tools": self.tools,
                "started_at": self.started_at, "elapsed_s": round(end - self.started_at, 1),
                "quiet_s": quiet, "stuck": quiet >= STUCK_AFTER_S,
                "usage": dict(self.usage), "events": self.seq, "error": self.error,
                "session_id": self.session_id, "pending": list(self.pending.values()),
                "blocked": self.blocked, "queued": self.queued,
                "media": [dict(m) for m in self.media if os.path.isfile(m["path"])][-50:], "allowance": self.allowance, "commands": len(self.commands),
                "asks": asks_person(self.spec),
                "waiting_on_user": bool(self.pending),
                "touched": self.touched[-50:], "owns": self.owns, "approval_note": self.approval_note, "coordination": self.coordination,
            }

    def detail(self, after: int) -> dict:
        data = self.summary()
        with self._lock:
            data["prompt"] = self.prompt
            data["final_text"] = self.final_text
            data["partial"] = self.partial[-2000:]
            data["new_events"] = [e for e in self.events if e["seq"] > after]
        return data

    def recap(self, limit: int = 4000) -> str:
        """The conversation so far (what was asked, what the agent said), newest kept when long."""
        with self._lock:
            lines = [f"{'User' if e['kind'] == 'you' else 'You'}: {e['text'][:600]}"
                     for e in self.events if e["kind"] in ("you", "message")]
        text = "\n".join(lines)
        return text if len(text) <= limit else "…" + text[-limit:]

    def pickup(self, text: str) -> str:
        """The first message for a fresh process that knows nothing of this run."""
        return (f"You are picking up an earlier session in this folder that ended. What happened so far:\n"
                f"{self.recap()}\n\nNew message from the user:\n{text}")

    def close_log(self) -> None:
        self._save_history(force=True)
        if not self._log.closed:
            self._log.close()
