"""`plumbcode mcp`: a local stdio MCP server with read-only tools, resources and prompts, plus
`mcp setup` and `skill`.

Newline-delimited JSON-RPC 2.0, standard library only. No tool starts a provider CLI, runs a
session or writes to the workspace.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from plumbcode import __version__
from plumbcode.checkpoint import CheckpointStore, atomic_write_text
from plumbcode.doctor import run_doctor
from plumbcode.git_utils import capture_workspace_snapshot
from plumbcode.ui import clean_multiline

SERVER = "plumbcode"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")  # the first is the default
SKILL_FILE = Path(__file__).resolve().parent / "skill" / "SKILL.md"
SCHEMA_FILE = Path(__file__).resolve().parent / "schema" / "config.schema.json"

INSTRUCTIONS = (
    "PlumbCode keeps a coding session alive when an AI coding CLI hits its usage limit: it checkpoints the goal, "
    "plan, Git diff and test evidence in .plumbcode/ and hands the session to the next provider CLI. "
    "Every tool here is read-only and takes the project folder as `workspace`. Start with `doctor` to see which "
    "provider CLIs are ready; use `session_status` and `handover_brief` for a session. Read plumbcode://guide/* "
    "and plumbcode://docs/cli (or call get_reference) before suggesting commands. Never run `plumbcode run`, "
    "`resume --run`, `handover`, `trust` or a provider CLI unless the user asks for that exact run: each starts a "
    "paid AI session that edits files, or approves commands from the repository."
)

_WORKSPACE = {"type": "string", "description": "Absolute path of the project folder (the Git workspace)."}
_SESSION = {"type": "string", "description": "Session ID (default: the latest session in the workspace)."}


def _schema(required: tuple[str, ...] = ("workspace",), **properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


TOOLS = [
    {
        "name": "doctor",
        "description": "Check a project folder for PlumbCode: Git state, .plumbcode config and trust, PlumbCenter "
        "keys (present or not, never the values), which provider CLIs are installed or cooling down, and "
        "what is missing. Never starts a provider CLI. Returns the `plumbcode doctor --json` report.",
        "inputSchema": _schema(workspace=_WORKSPACE),
    },
    {
        "name": "session_status",
        "description": "Show a PlumbCode session in a project folder: status (active, paused, completed), "
        "active provider, pause reason, goal, next action, plan progress and handover count. "
        "Same as `plumbcode status --json`.",
        "inputSchema": _schema(workspace=_WORKSPACE, session=_SESSION),
    },
    {
        "name": "handover_brief",
        "description": "Show the handover brief the next provider CLI would receive for a session: goal, plan, "
        "decisions, test evidence and the current Git diff (secret files excluded). Read-only.",
        "inputSchema": _schema(workspace=_WORKSPACE, session=_SESSION),
    },
    {
        "name": "get_reference",
        "description": "Read PlumbCode's reference (the same text as the MCP resources), for clients that only "
        "support tools: guides for each workflow, the full CLI help with exit codes, the config JSON Schema and "
        "example configs. Call it without `topic` to list the topics.",
        "inputSchema": _schema((), topic={"type": "string", "description": "A topic from the list, e.g. guide/setup."}),
    },
]


class ToolError(Exception):
    """A tool failure the agent can act on; reported as isError, never a crash."""


def _check(tool: dict, arguments: Any) -> None:
    schema = tool["inputSchema"]
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object")
    for key in schema["required"]:
        if key not in arguments:
            raise ToolError(f"missing required argument {key!r}")
    for key, value in arguments.items():
        if key not in schema["properties"]:
            raise ToolError(f"unknown argument {key!r} (allowed: {', '.join(schema['properties'])})")
        if not isinstance(value, str) or not value.strip():
            raise ToolError(f"{key} must be a non-empty string")


def _workspace(arguments: dict) -> Path:
    path = Path(arguments["workspace"]).expanduser().resolve()
    if not path.is_dir():
        raise ToolError(f"workspace {path} is not an existing folder")
    return path


def _load(arguments: dict):
    workspace = _workspace(arguments)
    if not (workspace / ".plumbcode" / "checkpoints").is_dir():  # CheckpointStore() would create it
        raise ToolError(f'No PlumbCode sessions in {workspace}. Start one with: plumbcode start --goal "..."')
    store = CheckpointStore(workspace)
    return workspace, store, store.load(arguments.get("session"))


def _doctor(arguments: dict) -> str:
    return json.dumps(run_doctor(_workspace(arguments), probe_versions=False).to_dict(), indent=2)


def _session_status(arguments: dict) -> str:
    from plumbcode.cli import status_payload  # cli imports this module

    return json.dumps(status_payload(_load(arguments)[2]), indent=2)


def _handover_brief(arguments: dict) -> str:
    workspace, store, checkpoint = _load(arguments)
    # The diff as it is now, like a real handover, but only in memory: nothing is saved.
    checkpoint.workspace = capture_workspace_snapshot(workspace, base=checkpoint.base_commit)
    return clean_multiline(store.render_handover_brief(checkpoint))


# --- resources and prompts -------------------------------------------------------------------------

def _cli_help() -> str:
    from plumbcode.cli import build_parser  # cli imports this module

    parser = build_parser()
    parts = [parser.format_help()]
    for action in parser._subparsers._group_actions:  # argparse has no public way to list subcommands
        for name, sub in action.choices.items():
            parts.append(f"\n## plumbcode {name}\n\n{sub.format_help()}")
    return "".join(parts)


def _example_config(local_only: bool) -> str:
    from plumbcode.models import ProjectConfig

    config = ProjectConfig.default()  # exactly what `plumbcode init` writes
    if local_only:
        config.local_only, config.provider_order = True, ["ollama"]  # `plumbcode init --local-only`
    return json.dumps(config.to_dict(), indent=2)


def _resources() -> dict[str, tuple[str, str, str, Any]]:
    """uri -> (name, description, mimeType, text factory)."""
    from plumbcode import guide

    items: dict[str, tuple[str, str, str, Any]] = {
        "plumbcode://docs/skill": ("PlumbCode overview", "What PlumbCode does, its tools, CLI equivalents and rules.",
                                   "text/markdown", lambda: SKILL_FILE.read_text(encoding="utf-8")),
        "plumbcode://docs/cli": ("CLI reference", "`--help` of every plumbcode command, with exit codes.",
                                 "text/plain", _cli_help),
        "plumbcode://schema/config": ("Config JSON Schema", "JSON Schema for .plumbcode/config.json.",
                                      "application/schema+json", lambda: SCHEMA_FILE.read_text(encoding="utf-8")),
        "plumbcode://examples/config-default": ("Example config: default order",
                                                "The config `plumbcode init` writes (cloud CLIs first, Ollama last).",
                                                "application/json", lambda: _example_config(False)),
        "plumbcode://examples/config-local-only": ("Example config: local only",
                                                   "The config `plumbcode init --local-only` writes.",
                                                   "application/json", lambda: _example_config(True)),
    }
    for topic, (title, summary, _) in guide.TOPICS.items():
        items[f"plumbcode://guide/{topic}"] = (f"Guide: {title}", summary, "text/markdown",
                                               lambda topic=topic: guide.render(topic))
    return items


def read_resource(uri: str) -> str | None:
    entry = _resources().get(uri)
    return entry[3]() if entry else None


def _get_reference(arguments: dict) -> str:
    topic = arguments.get("topic")
    if topic is None:
        lines = ["Topics (pass one as `topic`):"]
        lines += [f"- {uri.removeprefix('plumbcode://')}: {d}" for uri, (_, d, _, _) in _resources().items()]
        return "\n".join(lines)
    text = read_resource(topic if topic.startswith("plumbcode://") else f"plumbcode://{topic}")
    if text is None:
        raise ToolError(f"unknown topic {topic!r}; call get_reference without `topic` to list them")
    return text


_WS_ARG = {"name": "workspace", "description": "Absolute path of the project folder.", "required": True}
_SESSION_ARG = {"name": "session", "description": "Session ID (default: the latest).", "required": False}
PROMPTS = {
    "check_setup": (
        "Check whether this project is ready for PlumbCode and explain what to fix.", [_WS_ARG],
        "Call the PlumbCode `doctor` tool with workspace {workspace}. Then tell me, in plain words: which "
        "provider CLIs are ready, which are missing or cooling down, whether the config is trusted, and the exact "
        "commands to fix each problem (from plumbcode://guide/setup). Do not run any command yourself.",
    ),
    "review_handover": (
        "Review what the next provider would receive for a PlumbCode session.", [_WS_ARG, _SESSION_ARG],
        "Call `session_status` and then `handover_brief` for workspace {workspace}{session}. Summarise the goal, "
        "what is done, what failed (with the test evidence), and what is missing from the brief that the next "
        "provider would need. Suggest a `plumbcode checkpoint --decision` or `--next-action` to add it.",
    ),
    "continue_session": (
        "Continue a paused PlumbCode session yourself, from its handover brief.", [_WS_ARG, _SESSION_ARG],
        "Call `handover_brief` for workspace {workspace}{session} and continue the work it describes in that "
        "folder: follow the plan from the first unfinished step, keep the decisions, and run the tests the brief "
        "names. Do not start a provider CLI or run `plumbcode run`.",
    ),
}


def get_prompt(name: str, arguments: Any) -> dict:
    description, args, template = PROMPTS[name]
    if not isinstance(arguments, dict) or not all(isinstance(v, str) for v in arguments.values()):
        raise ToolError("arguments must be an object of strings")
    missing = [a["name"] for a in args if a["required"] and not arguments.get(a["name"])]
    if missing:
        raise ToolError(f"missing required argument {missing[0]!r}")
    session = arguments.get("session")
    text = template.format(workspace=arguments["workspace"], session=f" and session {session}" if session else "")
    return {"description": description, "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


_HANDLERS = {
    "doctor": _doctor, "session_status": _session_status, "handover_brief": _handover_brief,
    "get_reference": _get_reference,
}


def call_tool(name: str, arguments: Any) -> dict:
    """Run one tool; every failure becomes an isError result."""
    try:
        _check(next(t for t in TOOLS if t["name"] == name), arguments)
        # Tools must never write to stdout: it carries only JSON-RPC.
        with contextlib.redirect_stdout(sys.stderr):
            text, is_error = _HANDLERS[name](arguments), False
    except ToolError as exc:
        text, is_error = str(exc), True
    except (FileNotFoundError, ValueError) as exc:  # no such session, corrupt state
        text, is_error = f"{exc}. List sessions with: plumbcode history", True
    except Exception as exc:  # one bad call must not end the agent's session
        print(f"plumbcode: mcp tool {name} failed: {exc!r}", file=sys.stderr)
        text, is_error = f"{name} failed: {type(exc).__name__}: {exc}", True
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def handle(message: Any) -> dict | None:
    """Answer one JSON-RPC message (None for notifications)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid request")
    if "id" not in message:
        return None  # notifications/initialized and other notifications
    ident, method, params = message["id"], message["method"], message.get("params") or {}
    if not isinstance(params, dict):
        return _error(ident, -32602, "params must be an object")
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return _ok(ident, {
            "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
            "serverInfo": {"name": SERVER, "title": "PlumbCode", "version": __version__},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _ok(ident, {})
    if method == "tools/list":
        return _ok(ident, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        if name not in _HANDLERS:
            return _error(ident, -32602, f"Unknown tool: {name!r} (tools: {', '.join(_HANDLERS)})")
        return _ok(ident, call_tool(name, params.get("arguments", {})))
    if method == "resources/list":
        return _ok(ident, {"resources": [
            {"uri": uri, "name": name, "description": desc, "mimeType": mime}
            for uri, (name, desc, mime, _) in _resources().items()
        ]})
    if method == "resources/templates/list":
        return _ok(ident, {"resourceTemplates": []})
    if method == "resources/read":
        uri = params.get("uri")
        entry = _resources().get(uri) if isinstance(uri, str) else None
        if entry is None:
            return _error(ident, -32002, f"Resource not found: {uri!r} (see resources/list)")
        return _ok(ident, {"contents": [{"uri": uri, "mimeType": entry[2], "text": entry[3]()}]})
    if method == "prompts/list":
        return _ok(ident, {"prompts": [
            {"name": name, "description": desc, "arguments": args} for name, (desc, args, _) in PROMPTS.items()
        ]})
    if method == "prompts/get":
        name = params.get("name")
        if name not in PROMPTS:
            return _error(ident, -32602, f"Unknown prompt: {name!r} (prompts: {', '.join(PROMPTS)})")
        try:
            return _ok(ident, get_prompt(name, params.get("arguments") or {}))
        except ToolError as exc:
            return _error(ident, -32602, str(exc))
    return _error(ident, -32601, f"Method not found: {method}")


def serve(stdin=None, stdout=None) -> int:
    """Answer newline-delimited JSON-RPC until stdin closes."""
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            response = _error(None, -32700, "Parse error")
        else:
            response = handle(message)
        if response is not None:
            stdout.write(json.dumps(response).encode("ascii") + b"\n")
            stdout.flush()
    return 0


def _ok(ident: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _error(ident: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


# --- mcp setup -----------------------------------------------------------------------------------

NAMES = {
    "claude-desktop": "Claude Desktop", "cursor": "Cursor", "gemini": "Gemini CLI", "vscode": "VS Code",
    "claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode",
}
CLIENTS = tuple(NAMES)


def server_entry() -> dict:
    # The absolute interpreter: clients start servers without the shell's PATH.
    return {"command": sys.executable, "args": ["-m", "plumbcode", "mcp"]}


def config_file(client: str) -> Path | None:
    """The JSON file `mcp setup` writes for this client (None: it prints a command or snippet instead)."""
    home = Path.home()
    if client == "claude-desktop":
        if sys.platform == "win32":
            return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "Claude" / "claude_desktop_config.json"
        if sys.platform == "darwin":
            return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        return home / ".config" / "Claude" / "claude_desktop_config.json"
    return {"cursor": home / ".cursor" / "mcp.json", "gemini": home / ".gemini" / "settings.json"}.get(client)


def _command(client: str) -> str | None:
    entry = server_entry()
    prefix = {
        "claude-code": ["claude", "mcp", "add", "--scope", "user"],
        "codex": ["codex", "mcp", "add"],
        "opencode": ["opencode", "mcp", "add"],
    }.get(client)
    if prefix is None:
        return None
    argv = [*prefix, SERVER, "--", entry["command"], *entry["args"]]
    return subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)


def _snippet(client: str) -> str:
    if client == "vscode":
        return json.dumps({"servers": {SERVER: {"type": "stdio", **server_entry()}}}, indent=2)
    return json.dumps({"mcpServers": {SERVER: server_entry()}}, indent=2)


def setup(client: str | None, print_only: bool) -> int:
    """`plumbcode mcp setup`. Never runs a client CLI."""
    if client is None:
        if print_only:
            return _fail("--print needs --client NAME")
        print("Connect PlumbCode's MCP server (read-only tools: doctor, session_status, handover_brief, get_reference):")
        for name in CLIENTS:
            path, command = config_file(name), _command(name)
            what = (f"adds `{SERVER}` to {path}" if path else f"prints: {command}" if command
                    else "prints the .vscode/mcp.json entry")
            print(f"  {name:<15} {what}")
        print("Run: plumbcode mcp setup --client NAME   (add --print to see the JSON and change nothing)")
        return 0
    command, path = _command(client), config_file(client)
    if command:
        print(f"Run this once to add PlumbCode to {NAMES[client]}:\n  {command}")
        return 0
    if print_only or path is None:
        where = "Add this to .vscode/mcp.json in your project" if client == "vscode" else f"Add this to {path}"
        print(f"{where}:\n{_snippet(client)}")
        return 0
    return _merge(path, client)


def _merge(path: Path, client: str) -> int:
    data: dict = {}
    if path.exists():
        text = path.read_text(encoding="utf-8-sig")
        try:
            data = json.loads(text) if text.strip() else {}
        except ValueError as exc:
            return _fail(f"{path} is not valid JSON ({exc}); fix or move it, then run this again. Nothing was changed.")
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
            return _fail(f"{path} has no JSON object for `mcpServers`; fix it, then run this again. Nothing was changed.")
    servers = data.setdefault("mcpServers", {})
    if servers.get(SERVER) == server_entry():
        print(f"{NAMES[client]} already has PlumbCode in {path}; nothing changed.")
        return 0
    servers[SERVER] = server_entry()
    _write(path, json.dumps(data, indent=2) + "\n")
    print(f"Added `{SERVER}` to {path}\n{_snippet(client)}\nRestart {NAMES[client]} to load it.")
    return 0


def _write(path: Path, text: str) -> None:
    """Create folders, keep a .bak of an existing file, then replace it atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    atomic_write_text(path, text)


def _fail(message: str) -> int:
    print(f"plumbcode: error: {message}", file=sys.stderr)
    return 2


# --- skill ---------------------------------------------------------------------------------------

def skill_install() -> int:
    dest = Path.home() / ".claude" / "skills" / SERVER / "SKILL.md"
    text = SKILL_FILE.read_text(encoding="utf-8")
    if dest.exists() and dest.read_text(encoding="utf-8-sig") == text:
        print(f"The PlumbCode skill is already up to date at {dest}")
        return 0
    _write(dest, text)
    print(f"Installed the PlumbCode skill at {dest}\nClaude Code loads it in new sessions.")
    return 0
