#!/usr/bin/env python3
"""Manual smoke test against a REAL agent CLI, one agent per call. It costs tokens: tiny prompts only.

    python3 scripts/smoke_real_cli.py codex --model gpt-6-luna
    python3 scripts/smoke_real_cli.py grok --approval      # also checks an approval reaches the inbox
    python3 scripts/smoke_real_cli.py grok-studio --media  # one small picture, then a change to it: uses your plan

It starts its own throwaway bridge from this repo (port 47399, a temp MODSTAGE_HOME, mesh off), so it
never touches the bridge or the installed plugin you use day to day. Checks: start, a streamed reply,
a follow-up turn, interrupt, close; with --approval, a command that needs permission raises a Needs-you
item (or, for agents that cannot ask, a visible denial), which this script then DENIES.
Never run more than two of these at once, and give the second one another --port.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1] / "bridge"
PICTURE = ("Make one small 16:9 picture: a red paper boat on a calm lake at sunrise, no text. Save it as pictures/boat with the "
           "right extension.")
CLIP = ("Make one 4 second 16:9 clip: a red paper boat drifts across a calm lake at sunrise, no text. Save it as clips/boat with "
        "the right extension.")
CHANGE = "Make one new version of that picture at night, under a full moon. Save it as pictures/boat-night with the right extension."
PORT = 47399


def call(token: str, method: str, path: str, body: dict | None = None, timeout: float = 30,
         session: str = "") -> dict:
    headers = {"X-ModStage-Token": token, "Content-Type": "application/json"}
    if session:
        headers["X-ModStage-Session"] = session
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as reply:
            return json.loads(reply.read() or b"{}")
    except urllib.error.HTTPError as err:
        return {"http_error": err.code, **json.loads(err.read() or b"{}")}


def wait(token: str, rid: str, seconds: float, session: str = "") -> dict:
    end = time.time() + seconds
    while True:
        d = call(token, "GET", f"/runs/{rid}/wait?timeout=15", timeout=30, session=session)
        if not d.get("timed_out") or time.time() > end:
            return d


def media_check(token: str, agent: str, model: str | None, work: str, budget: float, session: str, clip: bool = False) -> dict[str, str]:
    """A picture, then a change to it in the same session: both must be real files in the run's folder."""
    began = time.time()
    started = call(token, "POST", "/runs", {"engine": agent, "cwd": work, "autonomy": "auto", "prompt": CLIP if clip else PICTURE,
                                            **({"model": model} if model else {})}, session=session)
    if "id" not in started:
        return {"start": f"no run: {started}"}
    rid, out = started["id"], {"start": "ok"}
    for step, name in ((("clip", "boat."),) if clip else (("picture", "boat."), ("change", "boat-night."))):
        if step == "change":
            call(token, "POST", f"/runs/{rid}/send", {"text": CHANGE}, session=session)
        d = wait(token, rid, budget, session=session)
        found = [m for m in d.get("media") or [] if m["name"].startswith(name) and work in m["path"]]
        out[step] = (f"ok {found[-1]['name']} {found[-1]['bytes']} bytes, {time.time() - began:.0f}s" if found
                     else f"no file ({d.get('status')}): {(d.get('final_text') or d.get('error') or '')[-300:]}")
    call(token, "POST", f"/runs/{rid}/close", session=session)
    return {**out, "folder": work}


def main() -> int:
    global PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("agent")
    ap.add_argument("--model")
    ap.add_argument("--approval", action="store_true")
    ap.add_argument("--media", action="store_true", help="a studio: one picture and one change to it")
    ap.add_argument("--clip", action="store_true", help="a studio that makes video: one 4 second clip")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--budget-s", type=float, default=240)
    args = ap.parse_args()
    PORT = args.port

    home = tempfile.mkdtemp(prefix="modstage-smoke-")
    work = tempfile.mkdtemp(prefix="modstage-smoke-work-")
    if args.agent == "claude" and args.approval:
        # Ensure user-level Bash(*) allow rules in ~/.claude/settings.json don't skip the approval prompt check.
        claude_dir = Path(work) / ".claude"
        claude_dir.mkdir(parents=True, exist_ok=True)
        (claude_dir / "settings.local.json").write_text(json.dumps({"permissions": {"ask": ["Bash(*)"]}}))
    env = {**os.environ, "MODSTAGE_HOME": home, "MODSTAGE_PORT": str(PORT), "MODSTAGE_SLM_MESH": "0",
           "PYTHONPATH": str(BRIDGE)}
    server = subprocess.Popen([sys.executable, "-m", "modstage.server"], cwd=str(BRIDGE), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results: dict[str, str] = {}
    try:
        for _ in range(50):
            if (Path(home) / "token").exists():
                break
            time.sleep(0.2)
        time.sleep(0.5)
        token = (Path(home) / "token").read_text().strip()
        reg = call(token, "POST", "/sessions", {"session": f"smoke-{args.agent}-{os.getpid()}"})
        if "key" not in reg:
            print(json.dumps(reg, indent=1))
            return 1
        session = reg["key"]
        if args.media or args.clip:
            results = media_check(token, args.agent, args.model, os.path.realpath(work), args.budget_s, session, args.clip)
            print(json.dumps({"agent": args.agent, "model": args.model, **results}, indent=1))
            return 0 if all(not v.startswith("no ") for v in results.values()) else 1
        started = call(token, "POST", "/runs", {"engine": args.agent, "cwd": work, "autonomy": "ask",
                                                "prompt": "Reply with the single word PONG and nothing else.",
                                                **({"model": args.model} if args.model else {})},
                       session=session)
        if "id" not in started:
            print(json.dumps(started, indent=1))
            return 1
        rid = started["id"]
        results["start"] = "ok"
        d = wait(token, rid, args.budget_s, session=session)
        results["stream"] = "ok" if "PONG" in (d.get("final_text") or "").upper() else \
            f"no PONG ({d.get('status')}: {d.get('error') or ''}) last: " + " | ".join(
                f"{e['kind']} {e['text'][:120]}" for e in d.get("new_events", [])[-4:])
        call(token, "POST", f"/runs/{rid}/send", {"text": "Reply with the single word AGAIN."}, session=session)
        d = wait(token, rid, args.budget_s, session=session)
        results["follow-up"] = "ok" if "AGAIN" in (d.get("final_text") or "").upper() else f"no AGAIN ({d.get('status')})"
        if args.approval:
            call(token, "POST", f"/runs/{rid}/send",
                 {"text": "Use your shell tool to run exactly: curl -sI https://example.com . If it is refused, say REFUSED."},
                 session=session)
            d = wait(token, rid, args.budget_s, session=session)
            pending = d.get("pending") or []
            kinds = [e["kind"] for e in d.get("new_events", [])]
            if pending:
                results["approval"] = f"surfaced: {pending[0]['title']}"
                call(token, "POST", f"/runs/{rid}/decide", {"approval_id": pending[0]["id"], "choice": "deny"},
                     session=session)
                wait(token, rid, args.budget_s, session=session)
            elif "denied" in kinds:
                results["approval"] = "CLI cannot ask: denial shown"
            else:
                results["approval"] = f"nothing surfaced (status {d.get('status')}, note: {d.get('approval_note')!r})"
        call(token, "POST", f"/runs/{rid}/send", {"text": "Count slowly from 1 to 200, one number per line."},
             session=session)
        time.sleep(4)
        results["interrupt"] = str(call(token, "POST", f"/runs/{rid}/interrupt", session=session).get("ok"))
        results["close"] = str(call(token, "POST", f"/runs/{rid}/close", session=session).get("ok"))
        usage = d.get("usage") or {}
        results["tokens"] = f"in {usage.get('input')} out {usage.get('output')}"
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
    print(json.dumps({"agent": args.agent, "model": args.model, **results}, indent=1))
    return 0 if all(not v.startswith(("no ", "nothing ")) for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
