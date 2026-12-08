from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ── Dataclasses ────────────────────────────────────────────────────────────

@dataclass
class PlanStep:
    id: str
    description: str
    status: str = "pending"


@dataclass
class CommandOutcome:
    command: str
    exit_code: int | None
    status: str = ""
    summary: str = ""
    stdout_tail: str = ""
    stderr_tail: str = ""
    timestamp: str = ""


@dataclass
class WorkspaceSnapshot:
    branch: str = ""
    changed_files: list[str] = field(default_factory=list)
    untracked_files: list[str] = field(default_factory=list)
    diff_stat: str = ""
    diff_excerpt: str = ""
    captured_at: str = ""


@dataclass
class HandoverEvent:
    timestamp: str
    from_provider: str | None
    to_provider: str | None
    reason: str
    cooldown_seconds: int = 0


@dataclass
class Checkpoint:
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
    status: str = "active"
    pause_reason: str | None = None
    handover_history: list[HandoverEvent] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    # True only when PlumbCode's own verify_command passed at completion.
    verified: bool = False

    @property
    def display_status(self) -> str:
        """Status as shown to people: a completion nothing confirmed is never a plain "completed"."""
        if self.status == "completed" and not self.verified:
            return "completed (unverified)"
        return self.status


@dataclass
class ProviderConfig:
    name: str
    display_name: str
    enabled: bool = True
    local: bool = False
    cooldown_seconds: int = 900
    command: str = ""
    model: str | None = None
    capabilities: list[str] = field(default_factory=lambda: ["code", "edit", "test"])
    timeout_seconds: int = 300
    extra_args: list[str] = field(default_factory=list)


@dataclass
class ProviderState:
    name: str
    cooldown_until: str | None = None
    last_limit_reason: str | None = None
    last_used_at: str | None = None


@dataclass
class ProjectConfig:
    provider_order: list[str]
    local_only: bool = False
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    hooks: dict[str, list[str]] = field(default_factory=dict)
    # Optional test command PlumbCode runs itself to capture evidence at a limit and to confirm completion.
    verify_command: str = ""

    @classmethod
    def default(cls) -> ProjectConfig:
        return cls(
            provider_order=["claude-code", "codex", "kimi-code", "opencode", "ollama"],
            providers={
                "claude-code": ProviderConfig(
                    name="claude-code",
                    display_name="Claude Code",
                    command="claude",
                ),
                "codex": ProviderConfig(
                    name="codex",
                    display_name="Codex",
                    command="codex",
                ),
                "kimi-code": ProviderConfig(
                    name="kimi-code",
                    display_name="Kimi Code",
                    command="kimi",
                ),
                "opencode": ProviderConfig(
                    name="opencode",
                    display_name="OpenCode",
                    command="opencode",
                ),
                "ollama": ProviderConfig(
                    name="ollama",
                    display_name="Ollama",
                    local=True,
                    command="ollama",
                    model="qwen2.5-coder:14b",
                ),
            },
        )


@dataclass
class ProviderResult:
    provider: str
    status: str = "completed"
    summary: str = ""
    next_action: str = ""
    cooldown_seconds: int | None = None
    command_outcomes: list[CommandOutcome] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)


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


# ── Serialization methods (explicit per class) ────────────────────────────

def _plan_step_to_dict(self) -> dict:
    return _to_dict(self)

PlanStep.to_dict = _plan_step_to_dict
PlanStep.from_dict = classmethod(lambda cls, data: cls(
    id=data.get("id", ""),
    description=data.get("description", ""),
    status=data.get("status", "pending"),
))

def _command_outcome_to_dict(self) -> dict:
    return _to_dict(self)

CommandOutcome.to_dict = _command_outcome_to_dict
CommandOutcome.from_dict = classmethod(lambda cls, data: cls(
    command=data.get("command", ""),
    exit_code=data.get("exit_code"),
    status=data.get("status", ""),
    summary=data.get("summary", ""),
    stdout_tail=data.get("stdout_tail", ""),
    stderr_tail=data.get("stderr_tail", ""),
    timestamp=data.get("timestamp", ""),
))

def _workspace_snapshot_to_dict(self) -> dict:
    return _to_dict(self)

WorkspaceSnapshot.to_dict = _workspace_snapshot_to_dict
WorkspaceSnapshot.from_dict = classmethod(lambda cls, data: cls(
    branch=data.get("branch", ""),
    changed_files=data.get("changed_files", []),
    untracked_files=data.get("untracked_files", []),
    diff_stat=data.get("diff_stat", ""),
    diff_excerpt=data.get("diff_excerpt", ""),
    captured_at=data.get("captured_at", ""),
))

def _handover_event_to_dict(self) -> dict:
    return _to_dict(self)

HandoverEvent.to_dict = _handover_event_to_dict
HandoverEvent.from_dict = classmethod(lambda cls, data: cls(
    timestamp=data.get("timestamp", ""),
    from_provider=data.get("from_provider"),
    to_provider=data.get("to_provider"),
    reason=data.get("reason", ""),
    cooldown_seconds=data.get("cooldown_seconds", 0),
))

def _checkpoint_to_dict(self) -> dict:
    return _to_dict(self)

Checkpoint.to_dict = _checkpoint_to_dict
Checkpoint.from_dict = classmethod(lambda cls, data: cls(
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
))

def _provider_config_to_dict(self) -> dict:
    return _to_dict(self)

ProviderConfig.to_dict = _provider_config_to_dict
ProviderConfig.from_dict = classmethod(lambda cls, data: cls(
    name=data.get("name", ""),
    display_name=data.get("display_name", ""),
    enabled=data.get("enabled", True),
    local=data.get("local", False),
    cooldown_seconds=data.get("cooldown_seconds", 900),
    command=data.get("command", ""),
    model=data.get("model"),
    capabilities=data.get("capabilities", ["code", "edit", "test"]),
    timeout_seconds=data.get("timeout_seconds", 300),
    extra_args=data.get("extra_args", []),
))

def _provider_state_to_dict(self) -> dict:
    return _to_dict(self)

ProviderState.to_dict = _provider_state_to_dict
ProviderState.from_dict = classmethod(lambda cls, data: cls(
    name=data.get("name", ""),
    cooldown_until=data.get("cooldown_until"),
    last_limit_reason=data.get("last_limit_reason"),
    last_used_at=data.get("last_used_at"),
))

def _project_config_to_dict(self) -> dict:
    return _to_dict(self)

ProjectConfig.to_dict = _project_config_to_dict
def _project_config_from_dict(cls, data: Any) -> ProjectConfig:
    if not isinstance(data, dict):
        return cls.default()
    raw_order = data.get("provider_order", [])
    order = [str(p) for p in raw_order] if isinstance(raw_order, list) else []
    raw_providers = data.get("providers", {})
    providers = (
        {
            str(name): ProviderConfig.from_dict(cfg)
            for name, cfg in raw_providers.items()
            if isinstance(cfg, dict)
        }
        if isinstance(raw_providers, dict)
        else {}
    )
    raw_hooks = data.get("hooks")
    hooks = (
        {
            str(k): [str(cmd) for cmd in v]
            for k, v in raw_hooks.items()
            if isinstance(v, list)
        }
        if isinstance(raw_hooks, dict)
        else {}
    )
    return cls(
        provider_order=order,
        local_only=bool(data.get("local_only", False)),
        providers=providers,
        hooks=hooks,
        verify_command=str(data.get("verify_command") or ""),
    )


ProjectConfig.from_dict = classmethod(_project_config_from_dict)

def _provider_result_to_dict(self) -> dict:
    return _to_dict(self)

ProviderResult.to_dict = _provider_result_to_dict
ProviderResult.from_dict = classmethod(lambda cls, data: cls(
    provider=data.get("provider", ""),
    status=data.get("status", "completed"),
    summary=data.get("summary", ""),
    next_action=data.get("next_action", ""),
    cooldown_seconds=data.get("cooldown_seconds"),
    command_outcomes=[CommandOutcome.from_dict(item) for item in data.get("command_outcomes", [])],
    decisions=data.get("decisions", []),
    open_questions=data.get("open_questions", []),
))