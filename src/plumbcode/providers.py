from __future__ import annotations

import json
import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import (
    Checkpoint,
    CommandOutcome,
    HandoverEvent,
    PlanStep,
    ProviderConfig,
    ProviderResult,
    ProviderState,
    ProjectConfig,
)


# ── Config / State file paths ────────────────────────────────────────────────

CONFIG_PATH = "config.json"
STATE_PATH = "provider_state.json"


def _config_file(workspace_dir: Path) -> Path:
    return Path(str(workspace_dir) + "/.plumbcode/" + CONFIG_PATH)


def _state_file(workspace_dir: Path) -> Path:
    return Path(str(workspace_dir) + "/.plumbcode/" + STATE_PATH)


def load_config(workspace_dir: Path) -> ProjectConfig:
    """Load project config from <workspace_dir>/.plumbcode/config.json."""
    config_path = _config_file(workspace_dir)
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return ProjectConfig.from_dict(data)
    return ProjectConfig.default()


def save_config(workspace_dir: Path, config: ProjectConfig) -> Path:
    """Save project config to <workspace_dir>/.plumbcode/config.json."""
    config_path = _config_file(workspace_dir)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config.to_dict(), f, indent=2)
    return config_path


def load_provider_state(workspace_dir: Path) -> dict[str, ProviderState]:
    """Load provider state from <workspace_dir>/.plumbcode/provider_state.json."""
    state_path = _state_file(workspace_dir)
    if state_path.exists():
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {name: ProviderState.from_dict(state) for name, state in data.items()}
    return {}


def save_provider_state(workspace_dir: Path, states: dict[str, ProviderState]) -> Path:
    """Save provider state to <workspace_dir>/.plumbcode/provider_state.json."""
    state_path = _state_file(workspace_dir)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    data = {name: state.to_dict() for name, state in states.items()}
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return state_path


# ── ProviderAdapter base class ───────────────────────────────────────────────

class ProviderAdapter:
    """Base adapter for AI provider integration."""

    name: str
    display_name: str
    is_local: bool

    def check_available(self) -> Tuple[bool, str]:
        """Check whether this provider is available. Returns (is_available, reason)."""
        raise NotImplementedError

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        """Detect if the output indicates a quota/usage limit. Returns bool."""
        raise NotImplementedError

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        """Execute the provider's work on the given checkpoint. Returns ProviderResult."""
        raise NotImplementedError


# ── Concrete adapters ────────────────────────────────────────────────────────

class ClaudeCodeAdapter(ProviderAdapter):
    name = "claude-code"
    display_name = "Claude Code"
    is_local = False

    def check_available(self) -> Tuple[bool, str]:
        return True, ""

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        indicators = ["quota", "rate limit", "usage limit", "exceeded", "billing"]
        text = f"{output} {exit_code or ''}".lower()
        return any(ind in text for ind in indicators)

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        return ProviderResult(provider=self.name, status="completed", summary="Claude Code execution")


class CodexAdapter(ProviderAdapter):
    name = "codex"
    display_name = "Codex"
    is_local = False

    def check_available(self) -> Tuple[bool, str]:
        return True, ""

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        indicators = ["quota", "rate limit", "usage limit", "exceeded", "billing"]
        text = f"{output} {exit_code or ''}".lower()
        return any(ind in text for ind in indicators)

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        return ProviderResult(provider=self.name, status="completed", summary="Codex execution")


class KimiCodeAdapter(ProviderAdapter):
    name = "kimi-code"
    display_name = "Kimi Code"
    is_local = False

    def check_available(self) -> Tuple[bool, str]:
        return True, ""

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        indicators = ["quota", "rate limit", "usage limit", "exceeded", "billing"]
        text = f"{output} {exit_code or ''}".lower()
        return any(ind in text for ind in indicators)

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        return ProviderResult(provider=self.name, status="completed", summary="Kimi Code execution")


class OllamaAdapter(ProviderAdapter):
    name = "ollama"
    display_name = "Ollama"
    is_local = True

    def check_available(self) -> Tuple[bool, str]:
        return False, "Ollama server not responding"

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        return False

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        return ProviderResult(provider=self.name, status="completed", summary="Ollama execution")


# ── ProviderRouter ───────────────────────────────────────────────────────────

class ProviderRouter:
    """Router for selecting among multiple AI providers."""

    def __init__(
        self,
        workspace_dir: Path,
        config: ProjectConfig | None = None,
        adapters: dict[str, ProviderAdapter] | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.config = config if config is not None else load_config(workspace_dir)
        self.adapters = adapters if adapters is not None else {}
        self._default_adapters: dict[str, ProviderAdapter] = {
            "claude-code": ClaudeCodeAdapter(),
            "codex": CodexAdapter(),
            "kimi-code": KimiCodeAdapter(),
            "ollama": OllamaAdapter(),
        }
        if adapters:
            self._default_adapters.update(adapters)

    # ── State management ──────────────────────────────────────────────────

    def load_states(self) -> dict[str, ProviderState]:
        return load_provider_state(self.workspace_dir)

    def save_states(self, states: dict[str, ProviderState]) -> None:
        save_provider_state(self.workspace_dir, states)

    # ── Cooldown management ───────────────────────────────────────────────

    def is_cooling_down(
        self,
        provider_name: str,
        now: datetime.datetime | None = None,
    ) -> Tuple[bool, int]:
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)
        states = self.load_states()
        state = states.get(provider_name)
        if state and state.cooldown_until:
            cooldown_until = datetime.datetime.fromisoformat(state.cooldown_until).replace(tzinfo=datetime.timezone.utc)
            if now < cooldown_until:
                remaining = int((cooldown_until - now).total_seconds())
                return True, remaining
            return False, 0
        return False, 0

    def mark_rate_limited(
        self,
        provider_name: str,
        reason: str = "usage limit reached",
        cooldown_seconds: int | None = None,
        now: datetime.datetime | None = None,
    ) -> ProviderState:
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)
        if cooldown_seconds is None:
            cfg = self.config.providers.get(provider_name, ProviderConfig(name=provider_name, display_name=provider_name))
            cooldown_seconds = cfg.cooldown_seconds
        states = self.load_states()
        if cooldown_seconds <= 0:
            cooldown_seconds = 900
        cooldown_until = (now + datetime.timedelta(seconds=cooldown_seconds)).isoformat()
        state = ProviderState(name=provider_name, cooldown_until=cooldown_until, last_limit_reason=reason, last_used_at=now.isoformat())
        states[provider_name] = state
        self.save_states(states)
        return state

    def clear_cooldown(self, provider_name: str) -> None:
        states = self.load_states()
        if provider_name in states:
            states[provider_name].cooldown_until = None
            states[provider_name].last_limit_reason = None
            states[provider_name].last_used_at = None
            self.save_states(states)

    # ── Provider selection ────────────────────────────────────────────────

    def select_next(
        self,
        exclude: Set[str] | None = None,
        required_capabilities: List[str] | None = None,
        check_availability: bool = False,
        now: datetime.datetime | None = None,
    ) -> ProviderConfig | None:
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)
        exclude = exclude or set()
        ordered_providers = self.config.provider_order
        for provider_name in ordered_providers:
            if provider_name in exclude:
                continue
            cfg = self.config.providers.get(provider_name)
            if cfg is None or not cfg.enabled:
                continue
            if self.config.local_only and not cfg.local:
                continue
            cooling, _ = self.is_cooling_down(provider_name, now=now)
            if cooling:
                continue
            if check_availability:
                adapter = self._default_adapters.get(provider_name)
                if adapter is None:
                    continue
                is_available, _ = adapter.check_available()
                if not is_available:
                    continue
            if required_capabilities:
                provider_capabilities = cfg.capabilities or []
                if not all(cap in provider_capabilities for cap in required_capabilities):
                    continue
            return cfg
        return None

    # ── Provider status listing ───────────────────────────────────────────

    def list_statuses(
        self,
        check_availability: bool = False,
        now: datetime.datetime | None = None,
    ) -> List[dict]:
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)
        states = self.load_states()
        ordered = self.config.provider_order
        result: List[dict] = []
        for provider_name in ordered:
            adapter = self._default_adapters.get(provider_name)
            is_available = False
            if check_availability and adapter is not None:
                is_available, _ = adapter.check_available()
            cooling, remaining = self.is_cooling_down(provider_name, now=now)
            cfg = self.config.providers.get(provider_name, ProviderConfig(name=provider_name, display_name=provider_name))
            result.append({
                "name": provider_name,
                "display_name": cfg.display_name,
                "is_local": cfg.local,
                "is_available": is_available and not cooling,
                "is_cooling_down": cooling,
                "seconds_until_available": remaining,
                "capabilities": cfg.capabilities or ["code", "edit", "test"],
            })
        return result