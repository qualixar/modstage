"""The ModStage coordination tools as a stdio MCP server, started by each agent.

The bridge injects this into every agent session it starts:
  command: <python>  args: ["-m", "modstage.mcp_stdio"]
  env: MODSTAGE_RUN_TOKEN (this run's identity), MODSTAGE_URL, PYTHONPATH (the bridge folder, set by mcp_server)
Each tool call is forwarded to the bridge's /board API with the run's token, so an agent can only
act as itself. Standard library only; speaks MCP (JSON-RPC 2.0, newline-delimited) on stdin/stdout.
"""

from __future__ import annotations

from . import __version__

import json
import os
import sys
import threading
import urllib.error
import urllib.request

from .board_api import OPS

URL = os.environ.get("MODSTAGE_URL", "http://127.0.0.1:47321")
TOKEN = os.environ.get("MODSTAGE_RUN_TOKEN", "")
PROTOCOL = "2025-06-18"
# The tool a headless CLI calls to ask the person (`claude -p --permission-prompt-tool mcp__modstage__<name>`).
# Served only when the bridge started this server for that purpose. It can only ask: the answer comes from the
# person in the panel or in chat, never from the agent.
PERMISSION_TOOL = "permission_prompt"
PERMISSION_ON = os.environ.get("MODSTAGE_PERMISSION_TOOL") == "1"
# how long one question may wait on the person: the bridge's own approval timeout, plus room to deliver the deny
PERMISSION_WAIT_S = float(os.environ.get("MODSTAGE_APPROVAL_TIMEOUT", "600")) + 30


def _board(op: str, args: dict, path: str = "", timeout: float = 30) -> dict:
    req = urllib.request.Request(f"{URL}{path or '/board/' + op}", data=json.dumps(args).encode(), method="POST",
                                 headers={"X-ModStage-Run-Token": TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return {"error": json.loads(exc.read()).get("error", str(exc))}
        except ValueError:
            return {"error": str(exc)}
    except OSError as exc:
        return {"error": f"ModStage bridge unreachable: {exc}"}


def _tools() -> list[dict]:
    tools = [{"name": f"stage_{op}", "description": desc,
              "inputSchema": {"type": "object", "properties": props, "required": req}}
             for op, (desc, props, req) in OPS.items()]
    if PERMISSION_ON:
        # no outputSchema: the CLI wants one plain text block back
        tools.append({"name": PERMISSION_TOOL,
                      "description": "Used by ModStage to show the person a permission request from this CLI. "
                                     "Do not call it yourself: it runs nothing and approves nothing.",
                      "inputSchema": {"type": "object", "properties": {
                          "tool_name": {"type": "string"}, "input": {"type": "object"},
                          "tool_use_id": {"type": "string"}}, "required": ["tool_name"]}})
    return tools


def permission(args: dict) -> str:
    """Ask the person through the bridge and answer in the form `--permission-prompt-tool` expects: one text
    block holding {"behavior": "allow", "updatedInput": ...} or {"behavior": "deny", "message": ...}.
    Anything but an explicit allow from the bridge is a deny."""
    inp = args.get("input") if isinstance(args.get("input"), dict) else {}
    out = _board("permission", {"tool_name": str(args.get("tool_name") or ""), "input": inp,
                                "tool_use_id": str(args.get("tool_use_id") or "")},
                 path="/permission", timeout=PERMISSION_WAIT_S)
    if out.get("behavior") == "allow":
        # the input unchanged: some CLI versions need updatedInput present to keep it
        return json.dumps({"behavior": "allow", "updatedInput": inp})
    why = out.get("message") or out.get("error") or "denied"
    return json.dumps({"behavior": "deny", "message": str(why)[:500]})


_OUT = threading.Lock()


def _send(msg: dict) -> None:
    with _OUT:  # permission answers come from their own threads
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def _answer_permission(mid, args: dict) -> None:
    _send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": permission(args)}]}})


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, mid = msg.get("method"), msg.get("id")
        if method == "initialize":
            version = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
            _send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "modstage", "version": __version__},
                "instructions": "Coordination with other agents in this workspace: claim files before editing "
                                "(stage_claim), release them after, read stage_inbox, post progress with stage_board_post."}})
            _board("join", {"_via": "mcp"})  # proves the tools reached this agent
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": _tools()}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = str(params.get("name", ""))
            if PERMISSION_ON and name == PERMISSION_TOOL:
                # waits on a person: in its own thread, so parallel requests all reach the inbox at once
                threading.Thread(target=_answer_permission, args=(mid, params.get("arguments") or {}),
                                 daemon=True).start()
                continue
            op = name[len("stage_"):] if name.startswith("stage_") else name
            if op not in OPS:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}})
                continue
            out = _board(op, params.get("arguments") or {})
            _send({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(out, indent=1)}], "isError": "error" in out}})
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif mid is not None:
            _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method {method} not found"}})


if __name__ == "__main__":
    main()
