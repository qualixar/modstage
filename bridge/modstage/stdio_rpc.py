"""Newline-delimited JSON-RPC over a child's stdin/stdout, shared by the adapters."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from typing import Callable

Handler = Callable[[dict], None]


def _trace_file(name: str, pid: int):
    """With MODSTAGE_TRACE set to a folder, every protocol message is also written there, for a bug report.
    Off by default: it holds whole conversations."""
    folder = os.environ.get("MODSTAGE_TRACE")
    if not folder:
        return None
    path = os.path.join(folder, f"{os.path.basename(name)}-{pid}.log")
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8")
    except OSError:
        return None


def error_text(error) -> str:
    """A JSON-RPC error with the reason some CLIs keep in `data`: Grok says "Internal error" and puts "usage balance
    exhausted" there."""
    if not isinstance(error, dict):
        return str(error)
    said, data = str(error.get("message") or "error"), error.get("data")
    if isinstance(data, dict):
        data = data.get("message") or data.get("error") or data.get("details") or json.dumps(data)
    if data and str(data) not in said:
        said += f" ({str(data)[:600]})"
    return said


class StdioRpc:
    def __init__(self, argv: list[str], cwd: str, on_notify: Handler, on_request: Handler,
                 on_exit: Callable[[int], None], on_stderr: Callable[[str], None], jsonrpc: bool = False,
                 env: dict[str, str] | None = None, drop: tuple[str, ...] = ()):
        self.proc = subprocess.Popen(
            argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env={**{k: v for k, v in os.environ.items() if k not in drop}, "NO_COLOR": "1", **(env or {})},
        )
        self._jsonrpc = jsonrpc
        self._hide = [v for k, v in (env or {}).items() if k.endswith("_TOKEN") and v]
        self._trace = _trace_file(argv[0], self.proc.pid)
        self._next_id = 0
        self._pending: dict[int, dict] = {}
        self._cv = threading.Condition()
        self._write_lock = threading.Lock()
        self._on_notify, self._on_request = on_notify, on_request
        self._on_exit, self._on_stderr = on_exit, on_stderr
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def send(self, message: dict) -> None:
        if self._jsonrpc:
            message = {"jsonrpc": "2.0", **message}
        with self._write_lock:
            self._note(">", json.dumps(message))
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()

    def _note(self, way: str, line: str) -> None:
        if self._trace is not None:
            for secret in self._hide:
                line = line.replace(secret, "[run token]")
            self._trace.write(f"{way} {line}\n")
            self._trace.flush()

    def notify(self, method: str, params: dict | None = None) -> None:
        self.send({"method": method, **({"params": params} if params is not None else {})})

    def call(self, method: str, params: dict, timeout: float = 120) -> dict:
        with self._cv:
            self._next_id += 1
            rid = self._next_id
        self.send({"id": rid, "method": method, "params": params})
        with self._cv:
            if not self._cv.wait_for(lambda: rid in self._pending or self.proc.poll() is not None, timeout):
                raise TimeoutError(f"{method} got no answer in {timeout:.0f}s")
            reply = self._pending.pop(rid, None)
        if reply is None:
            raise RuntimeError(f"{method}: the agent exited")
        if "error" in reply:
            raise RuntimeError(f"{method}: {error_text(reply['error'])}")
        return reply.get("result") or {}

    def answer(self, rid, result=None, error: str | None = None) -> None:
        if error:
            self.send({"id": rid, "error": {"code": -32601, "message": error}})
        else:
            self.send({"id": rid, "result": result or {}})

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _read_stdout(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            self._note("<", line)
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._on_stderr(line)
                continue
            if "method" in msg and "id" in msg:
                self._on_request(msg)
            elif "method" in msg:
                self._on_notify(msg)
            elif "id" in msg:
                with self._cv:
                    self._pending[msg["id"]] = msg
                    self._cv.notify_all()
        code = self.proc.wait()
        with self._cv:
            self._cv.notify_all()
        self._on_exit(code)

    def _read_stderr(self) -> None:
        for line in self.proc.stderr:
            if line.strip():
                self._on_stderr(line.rstrip())
