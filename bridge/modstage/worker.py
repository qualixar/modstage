"""Worker setup: start an agent with what one task needs, not with everything the person's own app loads.

An agent started here is a subagent. Started the plain way it reads the person's whole setup first (every skill
name, every MCP server, memory, long rules), and that text is sent again on every turn. Measured 2 Jan 2027 on one
Mac, a first "hi", full and as a worker: Claude 57,800 and 21,700 tokens, Codex 32,000 and 18,400, Antigravity
30,500 and 13,500, Grok 102,900 and 32,500.

A worker keeps what protects the person and what belongs to the project:
  their permission rules, their hooks around tool calls (a delete guard is one), their sign-in, the project's own
  rules and skills, the agent's file, shell and web tools, and the ModStage board.
It leaves out the rest, and is told where to look things up. `tools` adds single MCP servers back by name.
`setup: "full"` starts the agent the plain way. Other engines always start that way: Muse's first message is mostly
its own instructions, and Qoder, Hermes and OpenCode have no switch whose effect could be measured.

A worker that cannot be prepared is started in full, and the run says why: never with fewer protections.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .registry import maker_of

SETUPS = ("worker", "full")
ENGINES = ("claude", "codex", "antigravity", "grok")
TAKES_TOOLS = ("cli-stream", "codex-app-server", "acp")  # the ways of talking to an agent that can hand it an MCP server
MAX_RULES = 6000
# hooks that stand around a tool call; the others put text into the conversation
GUARD_HOOKS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest", "PermissionDenied")
CLAUDE_TOOLS = "Bash,Read,Edit,Write,Glob,Grep,NotebookEdit,WebFetch,WebSearch,Skill"


class Unprepared(Exception):
    """This agent cannot be started as a worker here; the text says why."""


def home() -> Path:
    return Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage"))


def is_worker(run) -> bool:
    return getattr(run, "setup", "full") == "worker" and maker_of(run) in ENGINES


def _json(path: Path) -> dict:
    """A settings file. Missing is {}; one that cannot be read may hold a guard, so it is never ignored."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise Unprepared(f"{path} cannot be read ({exc})") from exc
    if not isinstance(data, dict):
        raise Unprepared(f"{path} is not a settings file")
    return data


# ---- what it is told ----

def rules() -> str:
    """The person's own words for every worker, in ~/.modstage/worker.md. None written is fine."""
    path = home() / "worker.md"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as exc:
        raise Unprepared(f"{path} cannot be read ({exc})") from exc
    if len(text) > MAX_RULES:
        raise Unprepared(f"{path} is longer than {MAX_RULES} characters, and every worker reads all of it")
    return text


def brief(run) -> list[str]:
    """Lines added to what every agent is told (coordination.brief)."""
    if not is_worker(run):
        return []
    user = Path.home()
    folders = [str(d).replace(str(user), "~", 1) for d in (user / ".agents/skills", user / ".claude/skills", user / ".codex/skills",
                                                           user / ".gemini/config/skills") if d.is_dir()]
    lines = ["You started light: the person's skills, memory and other MCP servers are not loaded. The task holds what you need to know."]
    if folders:
        lines.append(f"For a specialised job, look for a skill by name in {', '.join(folders)} and read only that SKILL.md.")
    if own := rules():
        lines.append("The person's rules for you:\n" + own)
    return lines


# ---- single MCP servers, by name ----

def _spec(raw: object, root: str = "") -> dict | None:
    if not isinstance(raw, dict) or not raw.get("command"):
        return None  # only programs: a web server's sign-in lives in the app it was added to

    def fill(value: object) -> str:
        text = str(value)
        for name in ("CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT"):
            text = text.replace("${%s}" % name, root)
        return re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), m.group(0)), text)
    return {"command": fill(raw["command"]), "args": [fill(a) for a in raw.get("args") or []],
            "env": {str(k): fill(v) for k, v in (raw.get("env") or {}).items()}}


def codex_servers() -> dict:
    """[mcp_servers.*] of Codex's own config."""
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise Unprepared(f"{path} cannot be read ({exc})") from exc
    try:
        import tomllib
    except ImportError:  # Python 3.10: the names are enough to leave them out
        return {name: {} for _, name in re.findall(r"^\[mcp_servers\.(\"?)([^\]\".]+)\1\]", text, re.M)}
    try:
        found = tomllib.loads(text).get("mcp_servers") or {}
    except tomllib.TOMLDecodeError as exc:
        raise Unprepared(f"{path} cannot be read ({exc})") from exc
    return found if isinstance(found, dict) else {}


def _known_servers() -> dict[str, dict]:
    """Every MCP server program set up in the apps here, by lower-case name. An app's own list wins over a plugin's."""
    user, found = Path.home(), {}

    def take(servers: object, root: str = "", plugin: str = "") -> None:
        for name, raw in (servers.items() if isinstance(servers, dict) else ()):
            if spec := _spec(raw, root):
                found.setdefault(str(name).lower(), spec)
                if plugin:
                    found.setdefault(plugin.lower(), spec)  # a plugin's one server answers to the plugin's name too

    def soft(path: Path) -> dict:
        try:
            return _json(path)
        except Unprepared:
            return {}  # only a lookup: another app may know the server
    take(soft(user / ".claude.json").get("mcpServers"))
    take(codex_servers())
    take(soft(user / ".gemini/config/mcp_config.json").get("mcpServers"))
    installed = soft(user / ".claude/plugins/installed_plugins.json").get("plugins") or {}
    for key, places in installed.items() if isinstance(installed, dict) else ():
        for place in places if isinstance(places, list) else [places]:
            root = Path(str((place or {}).get("installPath") or ""))
            if not root.is_absolute():
                continue
            listed = soft(root / ".claude-plugin/plugin.json").get("mcpServers")
            own = soft(root / listed).get("mcpServers") if isinstance(listed, str) else listed
            take(own or soft(root / ".mcp.json").get("mcpServers"), str(root), str(key).split("@")[0])
    for path in sorted((user / ".gemini/config/plugins").glob("*/mcp_config.json")):
        take(soft(path).get("mcpServers"), str(path.parent), path.parent.name)
    return found


def tools(run) -> dict[str, dict]:
    """The MCP servers asked for by name. An unknown name is refused: the task would be done without its tool."""
    wanted = [str(t).strip() for t in getattr(run, "tools", None) or [] if str(t).strip()]
    if not wanted:
        return {}
    known = _known_servers()
    missing = [t for t in wanted if t.lower() not in known]
    if missing:
        raise ValueError(f"no MCP server named {', '.join(missing)} is set up here. Known: {', '.join(sorted(known)) or 'none'}")
    return {re.sub(r"[^\w-]", "_", t): known[t.lower()] for t in wanted}


# ---- how each agent is started ----

def claude_settings() -> dict:
    """The person's Claude settings without what only adds text: plugins, skill lists and talking hooks."""
    data = _json(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json")
    for key in ("enabledPlugins", "extraKnownMarketplaces", "pluginConfigs", "skillOverrides", "statusLine", "$schema"):
        data.pop(key, None)
    hooks = data.pop("hooks", None)
    if isinstance(hooks, dict) and (kept := {k: v for k, v in hooks.items() if k in GUARD_HOOKS}):
        data["hooks"] = kept
    return data


def claude_args(run) -> tuple[list[str], str]:
    """Flags for `claude`, and the settings file they name (the caller removes it)."""
    data = claude_settings()
    fd, path = tempfile.mkstemp(prefix="modstage-worker-", suffix=".json")  # 0600: settings may hold keys in env
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return ["--setting-sources", "project,local", "--settings", path, "--tools", CLAUDE_TOOLS], path


def codex_config(run) -> dict:
    """Overrides for one Codex thread. Its hooks stay on: Codex cannot keep a guard and drop the others."""
    off = {name: {"enabled": False} for name in codex_servers() if name != "modstage"}
    return {"features": {"plugins": False, "apps": False, "memories": False},
            "memories": {"use_memories": False, "generate_memories": False},
            "skills": {"include_instructions": False},
            "mcp_servers": {**off, **{name: {**spec, "enabled": True} for name, spec in tools(run).items()}}}


def _link(at: Path, to: Path) -> None:
    if at.is_symlink() and os.readlink(at) == str(to):
        return
    at.unlink(missing_ok=True)
    at.symlink_to(to)


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def antigravity_dir() -> Path:
    """A Gemini folder of our own for workers: the person's sign-in (linked, never copied) and permission rules,
    their hooks around tool calls, and no plugins, skills or long rules."""
    real = Path.home() / ".gemini"
    token = real / "antigravity-cli" / "antigravity-oauth-token"
    if not token.is_file():
        raise Unprepared("its sign-in is not in a file that can be shared")
    config = {k: v for k, v in _json(real / "config" / "config.json").items() if k not in ("plugins", "sidecars")}
    hooks = {}
    for name, group in _json(real / "config" / "hooks.json").items():
        if isinstance(group, dict) and (kept := {k: v for k, v in group.items() if k in GUARD_HOOKS}):
            hooks[name] = kept
    ours = home() / "worker" / "gemini"
    try:
        for d in (ours / "config", ours / "antigravity-cli"):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write(ours / "config" / "config.json", config)
        _write(ours / "config" / "hooks.json", hooks)
        for name in ("antigravity-oauth-token", "settings.json", "installation_id"):
            if (source := real / "antigravity-cli" / name).is_file():
                _link(ours / "antigravity-cli" / name, source)
    except OSError as exc:
        raise Unprepared(f"its worker folder could not be made ({exc})") from exc
    return ours


def grok_env() -> dict[str, str]:
    """Grok with a home of its own: the person's settings and permission rules without MCP servers, plugins and skills,
    and none of their long rules. Its sign-in is used where it is. Hooks from Claude's settings stay on."""
    real = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok")
    sign_in = Path(os.environ.get("GROK_AUTH_PATH") or real / "auth.json")
    if not sign_in.is_file():
        raise Unprepared("its sign-in is not in a file that can be shared")
    try:
        text = (real / "config.toml").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, ValueError) as exc:
        raise Unprepared(f"{real / 'config.toml'} cannot be read ({exc})") from exc
    if re.search(r"^[^#\n]*(\"{3}|'{3})", text, re.M):
        raise Unprepared("its config.toml holds text over several lines, which cannot be split safely")
    kept, keep = [], True
    for line in text.splitlines():
        if header := re.match(r'\s*\[\[?\s*"?([\w-]+)', line):
            keep = header.group(1) not in ("mcp_servers", "plugins", "marketplace", "skills")
        if keep:
            kept.append(line)
    ours = home() / "worker" / "grok"
    try:
        ours.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = ours / f".config.{os.getpid()}.tmp"
        tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(ours / "config.toml")
        for name in ("requirements.toml", "managed_config.toml", "trusted_folders.toml", "hooks"):
            if (real / name).exists():
                _link(ours / name, real / name)
            elif (ours / name).is_symlink():
                (ours / name).unlink()
    except OSError as exc:
        raise Unprepared(f"its worker folder could not be made ({exc})") from exc
    off = {f"GROK_{app}_{part}_ENABLED": "0" for app in ("CLAUDE", "CURSOR") for part in ("SKILLS", "RULES", "AGENTS", "MCPS")}
    return {**off, "GROK_HOME": str(ours), "GROK_AUTH_PATH": str(sign_in), "GROK_MEMORY": "0"}


def acp_servers(run) -> list[dict]:
    return [{"name": name, "command": s["command"], "args": s["args"], "env": [{"name": k, "value": v} for k, v in s["env"].items()]}
            for name, s in tools(run).items()]


def prepared(run, make):
    """`make()` for a worker, or None for a full start. A worker that cannot be prepared becomes a full one, and says so."""
    if not is_worker(run):
        return None
    try:
        rules()
        return make()
    except Unprepared as exc:
        run.setup = "full"
        run.add("warning", f"started with the full setup, because a light start was not possible: {exc}")
        return None
