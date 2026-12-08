"""Workspace trust for repo-supplied commands (in the style of direnv / VS Code workspace trust).

`.plumbcode/config.json` can sit in a cloned repo. Its `command`, `extra_args`,
`verify_command` and `hooks` fields make PlumbCode execute programs, and `allow_auto_approve` lets
a CLI approve every tool call, so they only apply after
the user has trusted that exact set of values. The trust record lives in the user's home
(`<PLUMBNOTE_HOME>/plumbcode-trust.json`), never in the repo, keyed by workspace path and
pinned to a SHA-256 of the executable fields: any change needs trusting again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from plumbcode.checkpoint import atomic_write_text
from plumbcode.models import ProjectConfig
from plumbcode.plumbcenter import plumbnote_home

# The commands PlumbCode itself would run with a default config; no trust is needed for these.
BUILTIN_COMMANDS = {
    "claude-code": "claude",
    "codex": "codex",
    "kimi-code": "kimi",
    "opencode": "opencode",
    "ollama": "ollama",
}


def executable_fields(config: ProjectConfig) -> dict:
    """Everything in the config that decides what PlumbCode executes."""
    return {
        "providers": {
            name: {"command": cfg.command, "extra_args": list(cfg.extra_args)}
            for name, cfg in sorted(config.providers.items())
        },
        "verify_command": config.verify_command,
        "hooks": {k: list(v) for k, v in sorted(config.hooks.items())},
        "allow_auto_approve": config.allow_auto_approve,
    }


def needs_trust(config: ProjectConfig) -> bool:
    """False only when the config runs nothing beyond the built-in provider CLIs."""
    if config.verify_command.strip() or any(config.hooks.values()) or config.allow_auto_approve:
        return True
    for name, cfg in config.providers.items():
        if cfg.extra_args:
            return True
        if cfg.command and cfg.command != BUILTIN_COMMANDS.get(name):
            return True
    return False


def fingerprint(config: ProjectConfig) -> str:
    blob = json.dumps(executable_fields(config), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _trust_file() -> Path:
    return plumbnote_home() / "plumbcode-trust.json"


def _key(workspace: Path) -> str:
    return str(Path(workspace).resolve())


def _load() -> dict:
    try:
        data = json.loads(_trust_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def is_trusted(workspace: Path, config: ProjectConfig) -> bool:
    if not needs_trust(config):
        return True
    return _load().get(_key(workspace)) == fingerprint(config)


def record_trust(workspace: Path, config: ProjectConfig) -> Path:
    data = _load()
    data[_key(workspace)] = fingerprint(config)
    path = _trust_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, indent=2))
    return path


def revoke_trust(workspace: Path) -> bool:
    data = _load()
    if data.pop(_key(workspace), None) is None:
        return False
    atomic_write_text(_trust_file(), json.dumps(data, indent=2))
    return True


def describe(config: ProjectConfig) -> str:
    """The executable fields a user is asked to trust, one per line."""
    lines = []
    for name, cfg in sorted(config.providers.items()):
        if cfg.extra_args or (cfg.command and cfg.command != BUILTIN_COMMANDS.get(name)):
            lines.append(f"  provider {name}: {' '.join([cfg.command or '(default)', *cfg.extra_args])}")
    if config.allow_auto_approve:
        lines.append("  allow_auto_approve: true (CLIs such as Kimi Code approve every tool call)")
    if config.verify_command.strip():
        lines.append(f"  verify_command: {config.verify_command}")
    for hook, commands in sorted(config.hooks.items()):
        for cmd in commands:
            lines.append(f"  hook {hook}: {cmd}")
    return "\n".join(lines)
