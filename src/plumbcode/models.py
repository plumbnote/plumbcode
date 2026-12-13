from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from typing import Any

# Statuses a person (or an agent) may record with `plumbcode checkpoint --record-cmd`.
RECORD_STATUSES = ("passed", "failed", "interrupted", "unknown")

# Vendor API-key variables, by the vendor (route) that needs them. A provider CLI gets its own
# vendor's keys plus those of its configured `route` (e.g. Codex through OpenRouter); never the rest.
ROUTE_ENV: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
    "openai": ("OPENAI_API_KEY",),
    "moonshot": ("MOONSHOT_API_KEY", "KIMI_API_KEY"),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "groq": ("GROQ_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "xai": ("XAI_API_KEY",),
    "zai": ("ZAI_API_KEY",),
}

# Coding CLIs routinely run for 10-60 minutes; 0 means no limit.
DEFAULT_TIMEOUT_SECONDS = 7200


# ── Serialization helpers ────────────────────────────────────────────────────

def _to_dict(obj: Any) -> Any:
    """Recursively convert dataclass instances to dicts."""
    if isinstance(obj, list):
        return [_to_dict(item) for item in obj]
    if isinstance(obj, dict):
        return {key: _to_dict(value) for key, value in obj.items()}
    if hasattr(obj, "__dataclass_fields__"):
        return {field_name: _to_dict(getattr(obj, field_name)) for field_name in obj.__dataclass_fields__}
    return obj


_TYPE_NAMES = {bool: "true or false", int: "a whole number", str: "a string", list: "a list of strings"}


def _field(data: dict, key: str, kind: type, default: Any, where: str) -> Any:
    """Read one typed value; a wrong type raises a ValueError naming the field (never silently misread)."""
    value = data.get(key, default)
    if value is None and default is None:
        return None
    ok = isinstance(value, kind) and not (kind is int and isinstance(value, bool))
    if ok and kind is list:
        ok = all(isinstance(item, str) for item in value)
    if not ok:
        raise ValueError(f"{where}: '{key}' must be {_TYPE_NAMES[kind]}, got {value!r}")
    return list(value) if kind is list else value


# ── Dataclasses ────────────────────────────────────────────────────────────

class _Serializable:
    def to_dict(self) -> dict:
        return _to_dict(self)


@dataclass
class PlanStep(_Serializable):
    id: str
    description: str
    status: str = "pending"

    @classmethod
    def from_dict(cls, data: dict) -> PlanStep:
        return cls(
            id=data.get("id", ""),
            description=data.get("description", ""),
            status=data.get("status", "pending"),
        )


@dataclass
class CommandOutcome(_Serializable):
    command: str
    exit_code: int | None
    status: str = ""
    summary: str = ""
    stdout_tail: str = ""
    stderr_tail: str = ""
    timestamp: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> CommandOutcome:
        return cls(
            command=data.get("command", ""),
            exit_code=data.get("exit_code"),
            status=data.get("status", ""),
            summary=data.get("summary", ""),
            stdout_tail=data.get("stdout_tail") or "",
            stderr_tail=data.get("stderr_tail") or "",
            timestamp=data.get("timestamp", ""),
        )


@dataclass
class WorkspaceSnapshot(_Serializable):
    branch: str = ""
    changed_files: list[str] = field(default_factory=list)
    untracked_files: list[str] = field(default_factory=list)
    diff_stat: str = ""
    diff_excerpt: str = ""
    captured_at: str = ""
    # `git log --oneline <base>..HEAD`: commits made since the session started.
    commits_since_base: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> WorkspaceSnapshot:
        return cls(
            branch=data.get("branch", ""),
            changed_files=data.get("changed_files", []),
            untracked_files=data.get("untracked_files", []),
            diff_stat=data.get("diff_stat", ""),
            diff_excerpt=data.get("diff_excerpt", ""),
            captured_at=data.get("captured_at", ""),
            commits_since_base=data.get("commits_since_base", []),
        )


@dataclass
class HandoverEvent(_Serializable):
    timestamp: str
    from_provider: str | None
    to_provider: str | None
    reason: str
    cooldown_seconds: int = 0

    @classmethod
    def from_dict(cls, data: dict) -> HandoverEvent:
        return cls(
            timestamp=data.get("timestamp", ""),
            from_provider=data.get("from_provider"),
            to_provider=data.get("to_provider"),
            reason=data.get("reason", ""),
            cooldown_seconds=data.get("cooldown_seconds", 0),
        )


@dataclass
class Checkpoint(_Serializable):
    session_id: str
    goal: str
    acceptance_criteria: list[str] = field(default_factory=list)
    plan: list[PlanStep] = field(default_factory=list)
    workspace: WorkspaceSnapshot = field(default_factory=WorkspaceSnapshot)
    command_outcomes: list[CommandOutcome] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    next_action: str = ""
    active_provider: str | None = None
    # active | paused | failed | completed (verify_command passed) | unverified (exit 0, nothing confirmed it)
    status: str = "active"
    pause_reason: str | None = None
    handover_history: list[HandoverEvent] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    # True only when PlumbCode's own verify_command passed at completion.
    verified: bool = False
    # HEAD when the session started; the brief's diff and commit list are taken against it.
    base_commit: str = ""

    @property
    def display_status(self) -> str:
        """Status as shown to people: a completion nothing confirmed is never a plain "completed"."""
        if self.status == "completed" and not self.verified:
            return "unverified"  # checkpoints written before the "unverified" status existed
        return self.status

    @classmethod
    def from_dict(cls, data: dict) -> Checkpoint:
        return cls(
            session_id=data.get("session_id", ""),
            goal=data.get("goal", ""),
            acceptance_criteria=data.get("acceptance_criteria", []),
            plan=[PlanStep.from_dict(item) for item in data.get("plan", [])],
            workspace=WorkspaceSnapshot.from_dict(data.get("workspace", {})),
            command_outcomes=[CommandOutcome.from_dict(item) for item in data.get("command_outcomes", [])],
            decisions=data.get("decisions", []),
            open_questions=data.get("open_questions", []),
            next_action=data.get("next_action", ""),
            active_provider=data.get("active_provider"),
            status=data.get("status", "active"),
            pause_reason=data.get("pause_reason"),
            handover_history=[HandoverEvent.from_dict(item) for item in data.get("handover_history", [])],
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            verified=bool(data.get("verified", False)),
            base_commit=_commit_id(data.get("base_commit")),
        )


def _commit_id(value: Any) -> str:
    # The value is passed to git as a revision: accept only a full commit id (SHA-1 or SHA-256).
    text = value if isinstance(value, str) else ""
    return text if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", text) else ""


def _model(data: dict, where: str) -> str | None:
    model = _field(data, "model", str, None, where)
    if model is not None and model.startswith("-"):
        # It is passed on argv (`ollama run MODEL`): a leading dash would become a CLI option.
        raise ValueError(f"{where}: 'model' must not start with '-', got {model[:80]!r}")
    return model


def _route(data: dict, where: str) -> str | None:
    route = _field(data, "route", str, None, where)
    if route is not None and route not in ROUTE_ENV:
        raise ValueError(f"{where}: 'route' must be one of {', '.join(ROUTE_ENV)}, got {route[:80]!r}")
    return route


@dataclass
class ProviderConfig(_Serializable):
    name: str
    display_name: str
    enabled: bool = True
    cooldown_seconds: int = 900
    command: str = ""
    model: str | None = None
    capabilities: list[str] = field(default_factory=lambda: ["code", "edit", "test"])
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    extra_args: list[str] = field(default_factory=list)
    # The vendor this CLI is configured to call through (e.g. "openrouter"); its API key is kept.
    route: str | None = None

    @classmethod
    def from_dict(cls, data: dict, where: str = "provider") -> ProviderConfig:
        # A `local` key from older configs is ignored: whether a provider is local is decided by
        # its adapter, never by an editable flag.
        return cls(
            name=_field(data, "name", str, "", where),
            display_name=_field(data, "display_name", str, "", where),
            enabled=_field(data, "enabled", bool, True, where),
            cooldown_seconds=_field(data, "cooldown_seconds", int, 900, where),
            command=_field(data, "command", str, "", where),
            model=_model(data, where),
            capabilities=_field(data, "capabilities", list, ["code", "edit", "test"], where),
            timeout_seconds=_field(data, "timeout_seconds", int, DEFAULT_TIMEOUT_SECONDS, where),
            extra_args=_field(data, "extra_args", list, [], where),
            route=_route(data, where),
        )


@dataclass
class ProviderState(_Serializable):
    name: str
    cooldown_until: str | None = None
    last_limit_reason: str | None = None
    last_used_at: str | None = None

    @classmethod
    def from_dict(cls, data: Any, where: str = "provider state") -> ProviderState:
        if not isinstance(data, dict):
            raise ValueError(f"{where}: expected an object, got {data!r}")
        until = _field(data, "cooldown_until", str, None, where)
        if until is not None:
            try:
                datetime.datetime.fromisoformat(until)
            except ValueError as exc:
                raise ValueError(f"{where}: 'cooldown_until' is not a date-time ({until!r})") from exc
        return cls(
            name=_field(data, "name", str, "", where),
            cooldown_until=until,
            last_limit_reason=_field(data, "last_limit_reason", str, None, where),
            last_used_at=_field(data, "last_used_at", str, None, where),
        )


@dataclass
class ProjectConfig(_Serializable):
    provider_order: list[str]
    local_only: bool = False
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    hooks: dict[str, list[str]] = field(default_factory=dict)
    # Optional test command PlumbCode runs itself to capture evidence at a limit and to confirm completion.
    verify_command: str = ""
    # Allow automatic routing to CLIs whose headless mode approves every action (kimi --print).
    allow_auto_approve: bool = False

    @classmethod
    def default(cls) -> ProjectConfig:
        return cls(
            provider_order=["claude-code", "codex", "kimi-code", "opencode", "ollama"],
            providers={
                # Claude Code limits are 5-hour windows: 15 minutes would just ping-pong back to it.
                "claude-code": ProviderConfig(
                    name="claude-code", display_name="Claude Code", command="claude", cooldown_seconds=5 * 3600
                ),
                "codex": ProviderConfig(name="codex", display_name="Codex", command="codex"),
                "kimi-code": ProviderConfig(name="kimi-code", display_name="Kimi Code", command="kimi"),
                "opencode": ProviderConfig(name="opencode", display_name="OpenCode", command="opencode"),
                "ollama": ProviderConfig(
                    name="ollama", display_name="Ollama", command="ollama", model="qwen2.5-coder:14b"
                ),
            },
        )

    @classmethod
    def from_dict(cls, data: Any) -> ProjectConfig:
        if not isinstance(data, dict):
            return cls.default()
        raw_order = data.get("provider_order", [])
        order = [str(p) for p in raw_order] if isinstance(raw_order, list) else []
        raw_providers = data.get("providers", {})
        providers = (
            {
                str(name): ProviderConfig.from_dict(cfg, where=f"providers.{name}")
                for name, cfg in raw_providers.items()
                if isinstance(cfg, dict)
            }
            if isinstance(raw_providers, dict)
            else {}
        )
        raw_hooks = data.get("hooks")
        hooks = (
            {str(k): [str(cmd) for cmd in v] for k, v in raw_hooks.items() if isinstance(v, list)}
            if isinstance(raw_hooks, dict)
            else {}
        )
        verify = data.get("verify_command") or ""
        if not isinstance(verify, str):
            raise ValueError(f"'verify_command' must be a string, got {verify!r}")
        return cls(
            provider_order=order,
            local_only=_field(data, "local_only", bool, False, "config"),
            providers=providers,
            hooks=hooks,
            verify_command=verify,
            allow_auto_approve=_field(data, "allow_auto_approve", bool, False, "config"),
        )


@dataclass
class ProviderResult(_Serializable):
    """What one adapter run produced. Adapters may also hand back decisions, open questions and
    a next action; the built-in CLI adapters only report status and command outcomes."""

    provider: str
    status: str = "completed"
    summary: str = ""
    next_action: str = ""
    cooldown_seconds: int | None = None
    command_outcomes: list[CommandOutcome] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
