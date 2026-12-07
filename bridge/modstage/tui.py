"""Terminal TUI for ModStage (`modstage-cli watch`).

Standard library only (`curses`): attaches to a running `modstage-cli ui` server
via 0600 `~/.modstage/ui.json` when available, or shows this terminal's own
session runs. Supports switching runs (`Tab`), messaging (`m`), confirming
approvals (`a`/`d` + `y`), interrupting (`i`), and quitting (`q`).
"""

from __future__ import annotations

import curses
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import mcp_app


def _ui_attach_info() -> tuple[int, str] | None:
    path = Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage")) / "ui.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        port = int(data.get("port") or 0)
        secret = str(data.get("secret") or "")
        pid = int(data.get("pid") or 0)
        if port <= 0 or not secret:
            return None
        if pid > 0:
            os.kill(pid, 0)
        return port, secret
    except (OSError, ValueError):
        return None


def _attach_call(tool: str, args: dict) -> dict | None:
    info = _ui_attach_info()
    if not info:
        return None
    port, secret = info
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/{urllib.parse.quote(tool)}",
        data=json.dumps(args).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "X-ModStage-UI-Attach": secret},
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            data = json.loads(resp.read() or b"{}")
            return {"isError": False, "structuredContent": data}
    except urllib.error.HTTPError as exc:
        msg = exc.read().decode("utf-8", errors="replace")
        return {"isError": True, "content": [{"text": msg}]}
    except OSError:
        return None


def _fetch_state(cwd: str, run_id: str | None = None) -> dict:
    res = _attach_call("app_state", {"cwd": cwd, **({"run_id": run_id} if run_id else {})})
    if res and not res.get("isError") and isinstance(res.get("structuredContent"), dict):
        return res["structuredContent"]
    return mcp_app.build_state(cwd=cwd, run_id=run_id)


def _call_action(tool: str, args: dict) -> dict:
    # Mutations always go through this TUI process's own bridge session (never via read-only ui.json attach).
    return mcp_app.handle_tool(tool, args, _trusted_surface="tui")


def render_snapshot(cwd: str | None = None) -> str:
    """Plain-text snapshot of the live ModStage state (used by `--once` and tests)."""
    state = _fetch_state(cwd or os.getcwd())
    runs = state.get("runs") or []
    inbox = state.get("inbox") or []
    agents = state.get("agents") or []
    installed = [a["id"] for a in agents if a.get("installed")]
    attached = _ui_attach_info() is not None
    lines = [
        f"ModStage ({'attached to ui' if attached else 'standalone'}) · {len(runs)} run(s) · {len(inbox)} waiting · installed: {', '.join(installed)}",
    ]
    for p in inbox:
        lines.append(f"  [NEEDS YOU] {p.get('engine')} ({p.get('run_id')}): {p.get('title')}")
    for r in runs:
        lines.append(f"  [{r.get('status')}] {r.get('id')} {r.get('engine')} ({r.get('model') or 'default'}) - {r.get('activity')} ({r.get('elapsed_s')}s)")
    if not runs:
        lines.append("  No active runs in this session. Start `modstage-cli ui` first so `watch` attaches to its live runs.")
    return "\n".join(lines)


def _clean_line(text: object) -> str:
    return "".join(ch if (ord(ch) >= 32 and ch != "\x7f") else " " for ch in str(text or "")).strip()


def _safe_addnstr(stdscr, y: int, x: int, text: str, n: int, attr: int = 0) -> None:
    if n <= 0 or y < 0:
        return
    try:
        stdscr.addnstr(y, x, text, n, attr)
    except curses.error:
        pass


def _prompt_line(stdscr, label: str) -> str:
    h, w = stdscr.getmaxyx()
    stdscr.timeout(-1)
    curses.echo()
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    try:
        _safe_addnstr(stdscr, h - 1, 0, (label + " " * w)[: max(1, w - 1)], max(1, w - 1), curses.A_REVERSE)
        stdscr.refresh()
        raw = stdscr.getstr(h - 1, min(len(label), max(0, w - 2)), max(1, w - len(label) - 2))
        return raw.decode("utf-8", errors="replace").strip()
    except curses.error:
        return ""
    finally:
        curses.noecho()
        stdscr.timeout(800)
        try:
            curses.curs_set(0)
        except curses.error:
            pass


def _tool_err(res: dict) -> str:
    if not res or not res.get("isError"):
        return ""
    return ((res.get("content") or [{}])[0].get("text") or "action failed")[:60]


def run_tui(cwd: str | None = None, once: bool = False) -> int:
    work_cwd = cwd or os.getcwd()
    if once:
        try:
            snap = render_snapshot(work_cwd)
        except Exception as exc:
            print(f"modstage watch: error: {exc}")
            return 1
        print(snap)
        return 0

    def _loop(stdscr) -> None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.nodelay(True)
        stdscr.timeout(800)
        selected_idx = 0
        status_msg = "Qualixar ModStage · Keys: [Tab] next  [m] message  [a] allow  [d] deny  [i] interrupt  [q] quit"
        while True:
            try:
                state = _fetch_state(work_cwd)
            except Exception as exc:
                state = {"runs": [], "inbox": [], "detail": None}
                status_msg = f"Error: {str(exc)[:60]}"
            runs = state.get("runs") or []
            inbox = state.get("inbox") or []
            if runs:
                selected_idx = selected_idx % len(runs)
                sel_id = runs[selected_idx]["id"]
                cur_detail_id = ((state.get("detail") or {}).get("run") or {}).get("id")
                if cur_detail_id != sel_id:
                    try:
                        state = _fetch_state(work_cwd, run_id=sel_id)
                    except Exception as exc:
                        status_msg = f"Error: {str(exc)[:60]}"
            stdscr.erase()
            h, w = stdscr.getmaxyx()
            hdr = f" Qualixar ModStage · {len(runs)} runs · {len(inbox)} needs-you · {work_cwd}"
            _safe_addnstr(stdscr, 0, 0, hdr, max(1, w - 1), curses.A_BOLD)
            row = 2
            max_run_rows = max(1, min(6, h - 5))
            start_idx = max(0, selected_idx - max_run_rows + 1) if selected_idx >= max_run_rows else 0
            for idx in range(start_idx, min(len(runs), start_idx + max_run_rows)):
                r = runs[idx]
                if row >= h - 2:
                    break
                mark = ">" if idx == selected_idx else " "
                line = f"{mark} {r['id']} [{r['engine']}] {r['status']} · {r['activity']} ({r['elapsed_s']}s)"
                _safe_addnstr(stdscr, row, 0, line, max(1, w - 1), curses.A_REVERSE if idx == selected_idx else 0)
                row += 1
            for p in inbox[:3]:
                if row >= h - 3:
                    break
                _safe_addnstr(stdscr, row, 0, f"! NEEDS YOU [{_clean_line(p['engine'])}/{_clean_line(p['run_id'])}]: {_clean_line(p['title'])}", max(1, w - 1), curses.A_BOLD)
                row += 1
            row += 1
            raw_events = (state.get("detail") or {}).get("events")
            events = raw_events[-(max(1, h - row - 2)):] if isinstance(raw_events, list) else []
            for ev in events:
                if row >= h - 2:
                    break
                _safe_addnstr(stdscr, row, 0, f"  {_clean_line(ev.get('kind', ''))}: {_clean_line(ev.get('text', ''))}", max(1, w - 1))
                row += 1
            _safe_addnstr(stdscr, h - 1, 0, status_msg, max(1, w - 1), curses.A_DIM)
            stdscr.refresh()
            ch = stdscr.getch()
            if ch == ord("q"):
                break
            elif ch == 9 and runs:
                selected_idx = (selected_idx + 1) % len(runs)
            elif ch in (ord("a"), ord("d")) and runs:
                sel_id = runs[selected_idx]["id"]
                p = next((x for x in inbox if x.get("run_id") == sel_id), None)
                if p is None:
                    status_msg = "No pending approval on selected run"
                else:
                    choice = "allow" if ch == ord("a") else "deny"
                    warn = f" WARN: {p.get('warning')}" if p.get("warning") else ""
                    ans = _prompt_line(stdscr, f"{choice.upper()} {p['title'][:36]}{warn} [y/N]: ")
                    if ans.lower() == "y":
                        res = _call_action("app_decide", {"run_id": p["run_id"], "approval_id": p["id"], "choice": choice})
                        err = _tool_err(res)
                        status_msg = f"Error: {err}" if err else f"{choice.title()}ed {p['title'][:36]}"
                    else:
                        status_msg = "Approval cancelled"
            elif ch == ord("i") and runs:
                res = _call_action("app_interrupt", {"run_id": runs[selected_idx]["id"]})
                err = _tool_err(res)
                status_msg = f"Error: {err}" if err else f"Interrupted {runs[selected_idx]['id']}"
            elif ch == ord("m") and runs:
                text = _prompt_line(stdscr, f"Message {runs[selected_idx]['engine']}: ")
                if text:
                    res = _call_action("app_send", {"run_id": runs[selected_idx]["id"], "text": text})
                    err = _tool_err(res)
                    status_msg = f"Error: {err}" if err else "Sent message"
            time.sleep(0.05)

    try:
        curses.wrapper(_loop)
    except KeyboardInterrupt:
        return 0
    except curses.error as exc:
        print(f"modstage watch: terminal UI unavailable ({exc})")
        return 1
    return 0
