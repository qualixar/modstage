"""What every agent is told and given so it works as one of Claude Code's subagents beside the others."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import registry

BRIDGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(BRIDGE_DIR, "modstage-cli")


# The API keys each CLI would use instead of its own sign-in. With one of these set, some CLIs quietly bill the
# API ("META_API_KEY always takes priority over the account login") although the person pays for a plan.
OWN_KEYS = {"codex": ("OPENAI_API_KEY", "CODEX_API_KEY"), "muse": ("META_API_KEY",),
            "grok": ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY")}


def _on_a_plan(vendor: str) -> bool:
    """True when this CLI is signed in to an account, read from the shape of its login file (never its secrets)."""
    home = Path.home()
    try:
        if vendor == "codex":
            data = json.loads((Path(os.environ.get("CODEX_HOME") or home / ".codex") / "auth.json").read_text())
            return bool(data.get("tokens")) and data.get("auth_mode") != "apikey"
        if vendor == "muse":
            data = json.loads((home / ".config" / "muse" / "auth.json").read_text())
            return any(p.get("subs_active") for p in (data.get("providers") or {}).values() if isinstance(p, dict))
        if vendor == "grok":
            data = json.loads((Path(os.environ.get("GROK_HOME") or home / ".grok") / "auth.json").read_text())
            return any(isinstance(v, dict) and v.get("refresh_token") for v in data.values())
    except (OSError, ValueError, AttributeError):
        pass
    return False


def dropped_keys(run) -> tuple[str, ...]:
    """The vendor's own API keys, kept out of a CLI that is signed in to a plan, so a run is paid by the plan.
    `"api_keys": "keep"` on the agent in ~/.modstage/agents.json passes them on."""
    vendor = str(run.spec.get("vendor") or run.engine)
    if run.spec.get("api_keys") == "keep" or not _on_a_plan(vendor):
        return ()
    return tuple(k for k in OWN_KEYS.get(vendor, ()) if os.environ.get(k))


AGY_DEFAULT_AUTO_COMPACT = "85%"


def agent_env(run) -> dict[str, str]:
    """Environment for the agent process and its ModStage tools: identity is the run's own token.
    Only MODSTAGE_* variables: this env is the agent's own, so it must not touch the agent's Python
    (PYTHONPATH / PYTHONSAFEPATH would break sibling imports in its scripts). Shadowing protection for
    Python that ModStage starts itself lives in mcp_server / safe_python."""
    return {"MODSTAGE_RUN_TOKEN": run.board_token, "MODSTAGE_RUN_ID": run.id,
            "MODSTAGE_URL": f"http://127.0.0.1:{os.environ.get('MODSTAGE_PORT', '47321')}"}


def antigravity_env(run) -> dict[str, str]:
    """Antigravity-only CLI process override: unlocks Gemini 4's 1M raw window up to 85% (~891K)
    in `agy acp` / headless `agy` subagents when the user has not set their own override.
    Returns {} for Muse, Codex, Claude, Grok, Hermes, and every other engine."""
    if registry.maker_of(run) != "antigravity":
        return {}
    return {"AGY_CLI_AUTO_COMPACT_OVERRIDE": os.environ.get("AGY_CLI_AUTO_COMPACT_OVERRIDE") or AGY_DEFAULT_AUTO_COMPACT}


# Start a modstage module so the working folder (an agent's repository) can never shadow a standard-library
# or modstage module: drop "" and "." from sys.path before anything else is imported. Works on 3.10, where
# -P and PYTHONSAFEPATH do not exist yet. argv: [python, "-c", SAFE_LAUNCH, <bridge dir>, <module>, args...]
SAFE_LAUNCH = ("import sys; sys.path[:] = [p for p in sys.path if p not in ('', '.')]; "
               "sys.path.insert(0, sys.argv.pop(1)); m = sys.argv.pop(1); import runpy; "
               "runpy.run_module(m, run_name='__main__', alter_sys=True)")


def safe_python(module: str) -> list[str]:
    return ["-c", SAFE_LAUNCH, BRIDGE_DIR, module]


def mcp_server(run, permission_prompt: bool = False) -> dict:
    """The ModStage MCP server for this run: {command, args, env}. permission_prompt adds the tool a headless
    CLI calls to ask the person (`claude -p --permission-prompt-tool`); other agents never see it."""
    env = {**agent_env(run), "PYTHONPATH": BRIDGE_DIR, "PYTHONSAFEPATH": "1"}
    if permission_prompt:
        env["MODSTAGE_PERMISSION_TOOL"] = "1"
    return {"command": sys.executable, "args": safe_python("modstage.mcp_stdio"), "env": env}


# agents whose shell runs in a sandbox that blocks the loopback bridge: they must use the board tools
SANDBOXED_SHELL = {"codex"}


def brief(run) -> str:
    from . import worker
    from .claims import BOARD
    host_name = "ModStage" if getattr(run, "host_session_id", "") else "Claude Code"
    lines = [
        f"You are running as a subagent of {host_name} (run {run.id}, {run.spec.get('name', run.engine)}).",
        f"{host_name} or the user may send you new instructions while you work: follow the newest one.",
    ]
    alone = worker.is_worker(run) and not run.owns and not BOARD.others(run)
    if not alone:
        lines.append("Other agents may be working in this same folder at the same time.")
    lines += worker.brief(run) + registry.studio_brief(run)
    if run.owns:
        lines.append(f"You own these files or patterns; change only these unless told otherwise: {', '.join(run.owns)}.")
    others = BOARD.owners_brief(run)
    if others:
        lines.append("Other runs have claimed these files; do not edit them:\n" + others)
    tools = ("Coordinate through the workspace board with your stage_join, stage_claim, stage_release, stage_send and "
             "stage_inbox tools: call stage_join first, stage_claim files before editing them, stage_release them when done, "
             "and read stage_inbox between steps. ")
    if registry.maker_of(run) in SANDBOXED_SHELL:
        # Their shell sandbox cannot reach the local bridge (the CLI fails with "Operation not permitted"); only the tools can.
        shell = "Do not use the shell for this: your shell cannot reach the board, only those tools can. "
    else:
        shell = (f"Without those tools, use the shell: {CLI} claim <paths> | release <path|all> | send <run|all> <text> | "
                 "inbox | status. ")
    if alone:  # every board call is a turn; an edit claims its file by itself (claims.py)
        tools, shell = ("No other agent works in this folder now, so skip the stage_* board tools. Each file you edit is claimed "
                        "for you. If an edit is refused or a message names another agent, call stage_join and stage_inbox. "), ""
    lines += [
        tools + shell + "The board is mirrored at .modstage/STATE.md (read it, never edit it).",
        "Do not touch git branches, worktrees, or files outside the task.",
        "End with a short summary: what you changed, what you verified, what is left.",
    ]
    return "\n".join(lines)
