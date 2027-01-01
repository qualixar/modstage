"""`modstage-cli setup`: put ModStage into the other apps on this machine, with each app's own command.

ModStage is copied to ~/.modstage/app, so an update of the Claude Code plugin or of a checkout never leaves an app
pointing at a folder that is gone. Codex gets a plugin (a skill and the MCP server); the others get one MCP server named
`modstage`. Run it again to update.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]  # a checkout, the Claude Code plugin, or ~/.modstage/app itself
COPIED = ("antigravity/panel.html", "antigravity/plugin.json", "antigravity/mcp_config.json", "antigravity/bin",
          "antigravity/assets", "antigravity/rules", "codex", ".agents/plugins/marketplace.json", "bridge/modstage", "bridge/modstage-cli", "bridge/bridge.sh")


PLUGIN = "modstage@qualixar-modstage"


def _home() -> Path:
    return Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage"))


def _hosts() -> dict[str, dict]:
    home = Path.home()
    return {
        "codex": {"exe": "codex", "name": "Codex", "config": Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml",
                  "remove": ["mcp", "remove", "modstage"], "add": ["mcp", "add", "modstage", "--env", "MODSTAGE_HOST=codex", "--"],
                  "plugin": PLUGIN},
        "hermes": {"exe": "hermes", "name": "Hermes", "config": Path(os.environ.get("HERMES_HOME") or home / ".hermes") / "config.yaml",
                   "remove": ["mcp", "remove", "modstage"], "add": ["mcp", "add", "modstage", "--env", "MODSTAGE_HOST=hermes", "--command"],
                   "args_flag": "--args", "answer": "y\n"},
        "qoder": {"exe": "qodercli", "name": "Qoder", "config": home / ".qoder" / "settings.json",
                  "remove": ["mcp", "remove", "-s", "user", "modstage"],
                  "add": ["mcp", "add", "-s", "user", "-e", "MODSTAGE_HOST=qoder", "--", "modstage"]},
        "opencode": {"exe": "opencode", "name": "OpenCode",
                     "config": Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "opencode" / "opencode.jsonc",
                     "remove": None, "add": ["mcp", "add", "--global", "--env", "MODSTAGE_HOST=opencode", "modstage", "--"]},
        "antigravity": {"exe": "agy", "name": "Antigravity"},
    }


def install_app() -> Path:
    """Copy ModStage to ~/.modstage/app, whole or not at all."""
    app = _home() / "app"
    if HERE == app.resolve():
        return app
    _home().mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(prefix=".app-", dir=_home()))
    for item in COPIED:
        src, dst = HERE / item, fresh / item
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
        elif src.is_file():
            shutil.copy2(src, dst)
    old = _home() / ".app-old"
    shutil.rmtree(old, ignore_errors=True)
    if app.exists():
        app.rename(old)
    fresh.rename(app)
    shutil.rmtree(old, ignore_errors=True)
    return app


def _run(argv: list[str], answer: str = "") -> tuple[int, str]:
    try:
        out = subprocess.run(argv, input=answer, capture_output=True, text=True, timeout=180)
        return out.returncode, (out.stdout + out.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def _files(config: Path) -> list[Path]:
    """OpenCode reads opencode.jsonc and opencode.json, and writes whichever is there."""
    return [config, config.with_suffix(".json")] if config.suffix == ".jsonc" else [config]


def _mentions(config: Path) -> bool:
    return any("modstage-mcp-app" in f.read_text(encoding="utf-8", errors="replace") for f in _files(config) if f.is_file())


def add_to(host: str, app: Path) -> str:
    """One line saying what happened."""
    spec = _hosts()[host]
    exe = shutil.which(spec["exe"])
    server = str(app / "antigravity" / "bin" / "modstage-mcp-app")
    if host == "antigravity":
        if not (Path.home() / ".gemini").is_dir():
            return "Antigravity: not installed, skipped"
        plugin = Path.home() / ".gemini" / "config" / "plugins" / "modstage"
        if linked := next((p for p in (plugin, plugin / "bridge") if p.is_symlink()), None):
            return f"Antigravity: linked to {linked.resolve()}, left as it is"
        code, said = _run(["bash", str(HERE / "antigravity" / "bin" / "install-antigravity-plugin")])
        return "Antigravity: plugin installed; restart Antigravity" if code == 0 else f"Antigravity: failed: {said[-300:]}"
    if not exe:
        return f"{spec['name']}: not installed, skipped"
    config: Path = spec["config"]
    for found in filter(Path.is_file, _files(config)):
        kept = _home() / "backups" / f"{host}-{found.name}.{time.strftime('%Y%m%d-%H%M%S')}"
        kept.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(found, kept)
    if spec["remove"] and _mentions(config):
        _run([exe, *spec["remove"]], spec.get("answer", ""))
    if (plugin := spec.get("plugin")) and (app / "codex").is_dir():
        # out first, so an older copy never stays; that it was not there is no error
        market = plugin.split("@")[1]
        for step in (["plugin", "remove", plugin], ["plugin", "marketplace", "remove", market]):
            _run([exe, *step])
        said = ""
        for step in (["plugin", "marketplace", "add", str(app)], ["plugin", "add", plugin]):
            code, said = _run([exe, *step])
            if code:
                break
        else:
            if config.is_file() and plugin in config.read_text(encoding="utf-8", errors="replace"):
                return f"{spec['name']}: plugin installed; start a new chat in {spec['name']}"
        # an older CLI without plugins: the MCP server alone still works
    if host == "opencode" and _mentions(config):
        return "OpenCode: already set up; restart OpenCode"
    tail = ["bash", *([spec["args_flag"]] if spec.get("args_flag") else []), server]
    code, said = _run([exe, *spec["add"], *tail], spec.get("answer", ""))
    if code == 0 and _mentions(config):
        return f"{spec['name']}: added; restart {spec['name']}"
    return f"{spec['name']}: failed: {said[-300:] or 'its config does not list modstage'}"


def main(args: list[str]) -> int:
    hosts = list(_hosts())
    asked = hosts if not args or args == ["all"] else args
    if unknown := [a for a in asked if a not in hosts]:
        print(f"modstage-cli setup: unknown app {unknown[0]!r}. Known: {', '.join(hosts)}, all")
        return 2
    app = install_app()
    print(f"ModStage copied to {app}")
    lines = [add_to(h, app) for h in asked]
    print("\n".join(lines))
    return 1 if any("failed" in line for line in lines) else 0
