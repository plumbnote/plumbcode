from __future__ import annotations

import datetime
import json
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Set, Tuple

from .checkpoint import CheckpointStore, redact_secrets
from .models import (
    Checkpoint,
    CommandOutcome,
    ProjectConfig,
    ProviderConfig,
    ProviderResult,
    ProviderState,
)
from .quota import classify_failure, detect_quota_signal
from .runner import SubprocessOutcome, run_subprocess

# ── Config / State file paths ────────────────────────────────────────────────

CONFIG_PATH = "config.json"
STATE_PATH = "provider_state.json"


def _config_file(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / ".plumbcode" / CONFIG_PATH


def _state_file(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / ".plumbcode" / STATE_PATH


def read_json(path: Path, recover: str) -> object:
    """Load a JSON state file; on corruption raise a ValueError naming the file and the way out."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON ({exc}). {recover}") from exc


def load_config(workspace_dir: Path) -> ProjectConfig:
    """Load project config from <workspace_dir>/.plumbcode/config.json."""
    config_path = _config_file(workspace_dir)
    if config_path.exists():
        return ProjectConfig.from_dict(
            read_json(config_path, "Fix it, or delete it and run `plumbcode init`.")
        )
    return ProjectConfig.default()


def save_config(workspace_dir: Path, config: ProjectConfig) -> Path:
    """Atomically save project config to <workspace_dir>/.plumbcode/config.json."""
    config_path = _config_file(workspace_dir)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(config.to_dict(), f, indent=2)
    os.replace(tmp_path, config_path)
    return config_path


def load_provider_state(workspace_dir: Path) -> dict[str, ProviderState]:
    """Load provider state from <workspace_dir>/.plumbcode/provider_state.json."""
    state_path = _state_file(workspace_dir)
    if state_path.exists():
        data = read_json(state_path, "Delete it to reset provider cooldowns.")
        if not isinstance(data, dict):
            return {}
        return {name: ProviderState.from_dict(state) for name, state in data.items()}
    return {}


def save_provider_state(workspace_dir: Path, states: dict[str, ProviderState]) -> Path:
    """Atomically save provider state to <workspace_dir>/.plumbcode/provider_state.json."""
    state_path = _state_file(workspace_dir)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    data = {name: state.to_dict() for name, state in states.items()}
    tmp_path = state_path.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, state_path)
    return state_path


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


# ── ProviderAdapter base class ───────────────────────────────────────────────

class ProviderAdapter:
    """Base adapter for real and simulated AI provider CLI integrations."""

    name: str = ""
    display_name: str = ""
    is_local: bool = False
    can_edit_files: bool = True
    default_command: str = ""
    # How far this adapter's command line has been checked against the real CLI. One of
    # "verified live on <date>", "verified against CLI help only on <date>", "simulated".
    # Nothing here is "verified live": that needs a paid prompt, which the project does not run.
    verification: str = "verified against CLI help only on 2026-12-08"

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self.config = config

    @property
    def command_name(self) -> str:
        if self.config and self.config.command:
            return self.config.command
        return self.default_command

    @property
    def timeout_seconds(self) -> int:
        if self.config and self.config.timeout_seconds:
            return self.config.timeout_seconds
        return 300

    def build_handover_prompt(self, checkpoint: Checkpoint, workspace_dir: Path) -> str:
        """Render a structured handover prompt from the current checkpoint."""
        store = CheckpointStore(workspace_dir)
        brief = store.render_handover_brief(checkpoint)
        return (
            "Continue the coding task in this Git workspace using the PlumbCode "
            "handover checkpoint below. Verify workspace state and any interrupted "
            "commands before retrying. Never discard uncommitted changes "
            "(no `git reset --hard`, `git clean`, `git checkout --`, `git stash drop`).\n"
            "Record progress as you go so it survives the next limit: "
            '`plumbcode checkpoint --step-done <step-id> --decision "<text>" --next-action "<text>"`.\n\n'
            f"{brief}"
        )

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        """Build the subprocess command list for this provider."""
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, *extra, prompt]

    def check_available(self) -> Tuple[bool, str]:
        """Check whether the provider CLI binary is installed on PATH."""
        cmd = self.command_name
        if not cmd:
            return False, f"No command configured for {self.display_name}"
        resolved = shutil.which(cmd)
        if resolved:
            return True, ""
        return False, f"CLI '{cmd}' not found on PATH"

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        """Detect whether provider output indicates a quota or rate limit."""
        signal = detect_quota_signal(self.name, output, exit_code=exit_code)
        return signal.detected

    def _outcome_to_result(self, outcome: SubprocessOutcome) -> ProviderResult:
        safe_stdout = redact_secrets(outcome.stdout or "")
        safe_stderr = redact_secrets(outcome.stderr or "")
        cmd_str = redact_secrets(" ".join(outcome.command))
        if outcome.interrupted or outcome.timed_out:
            reason = "Provider execution timed out" if outcome.timed_out else "Provider execution interrupted"
            cmd_outcome = CommandOutcome(
                command=cmd_str,
                exit_code=outcome.exit_code,
                status="interrupted",
                summary=reason,
                stdout_tail=safe_stdout[-500:],
                stderr_tail=safe_stderr[-500:],
                timestamp=_utc_now(),
            )
            return ProviderResult(
                provider=self.name,
                status="interrupted",
                summary=reason,
                command_outcomes=[cmd_outcome],
            )

        if outcome.exit_code == 0:
            if not self.can_edit_files:
                summary = (
                    f"{self.display_name} returned advisory text output "
                    "(text-only adapter cannot edit workspace files; review and apply manually)"
                )
                cmd_outcome = CommandOutcome(
                    command=cmd_str,
                    exit_code=0,
                    status="passed",
                    summary=summary,
                    stdout_tail=safe_stdout[-500:],
                    stderr_tail=safe_stderr[-500:],
                    timestamp=_utc_now(),
                )
                return ProviderResult(
                    provider=self.name,
                    status="paused_for_review",
                    summary=summary,
                    command_outcomes=[cmd_outcome],
                )
            cmd_outcome = CommandOutcome(
                command=cmd_str,
                exit_code=0,
                status="passed",
                summary=f"{self.display_name} completed successfully",
                stdout_tail=safe_stdout[-500:],
                stderr_tail=safe_stderr[-500:],
                timestamp=_utc_now(),
            )
            return ProviderResult(
                provider=self.name,
                status="completed",
                summary=f"{self.display_name} completed successfully",
                command_outcomes=[cmd_outcome],
            )

        # Limit messages arrive at the end of the output; scanning only the tails keeps
        # earlier model text that merely mentions "rate limit" from triggering a handover.
        tail = f"{safe_stdout[-2000:]}\n{safe_stderr[-2000:]}"
        signal = detect_quota_signal(self.name, tail, exit_code=outcome.exit_code)
        if signal.detected:
            cmd_outcome = CommandOutcome(
                command=cmd_str,
                exit_code=outcome.exit_code,
                status="failed",
                summary=signal.reason or "usage limit reached",
                stdout_tail=safe_stdout[-500:],
                stderr_tail=safe_stderr[-500:],
                timestamp=_utc_now(),
            )
            return ProviderResult(
                provider=self.name,
                status="quota_limited",
                summary=signal.reason or "usage limit reached",
                cooldown_seconds=signal.retry_after_seconds,
                command_outcomes=[cmd_outcome],
            )

        err_summary = (safe_stderr.strip() or safe_stdout.strip() or f"exit code {outcome.exit_code}")[:240]
        # Auth and network failures are not usage limits: no cooldown, no handover, an actionable reason.
        kind = classify_failure(self.name, tail, outcome.exit_code)
        if kind == "auth":
            err_summary = (
                f"Authentication failure (log in with the {self.display_name} CLI, "
                f"then `plumbcode resume --run`): {err_summary}"
            )
        elif kind == "network":
            err_summary = f"Network problem (check connectivity, then `plumbcode resume --run`): {err_summary}"
        cmd_outcome = CommandOutcome(
            command=cmd_str,
            exit_code=outcome.exit_code,
            status="failed",
            summary=err_summary,
            stdout_tail=safe_stdout[-500:],
            stderr_tail=safe_stderr[-500:],
            timestamp=_utc_now(),
        )
        return ProviderResult(
            provider=self.name,
            status="error",
            summary=err_summary,
            command_outcomes=[cmd_outcome],
        )

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        """Execute the provider CLI subprocess with the checkpoint handover prompt."""
        prompt = self.build_handover_prompt(checkpoint, workspace_dir)
        brief_path = Path(workspace_dir) / ".plumbcode" / "handover_brief.md"
        brief_path.parent.mkdir(parents=True, exist_ok=True)
        brief_path.write_text(prompt, encoding="utf-8")
        # Pass a single-line instruction on argv (safe for Windows .cmd shims)
        # and deliver the full multiline handover brief via stdin + brief file.
        single_line_arg = (
            f"Continue PlumbCode session {checkpoint.session_id}: "
            f"follow the handover brief provided on stdin (also saved at .plumbcode/handover_brief.md)."
        )
        command = self.build_command(single_line_arg, checkpoint, workspace_dir)
        outcome = run_subprocess(
            command=command,
            cwd=workspace_dir,
            stdin_text=prompt,
            timeout_seconds=self.timeout_seconds,
        )
        return self._outcome_to_result(outcome)


# ── Concrete 1.0.0 adapters ──────────────────────────────────────────────────

class ClaudeCodeAdapter(ProviderAdapter):
    name = "claude-code"
    display_name = "Claude Code"
    is_local = False
    default_command = "claude"

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "-p", prompt, *extra]


class CodexAdapter(ProviderAdapter):
    name = "codex"
    display_name = "Codex"
    is_local = False
    default_command = "codex"

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "exec", prompt, *extra]


class KimiCodeAdapter(ProviderAdapter):
    name = "kimi-code"
    display_name = "Kimi Code"
    is_local = False
    default_command = "kimi"

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "--print", "--prompt", prompt, *extra]


class OpenCodeAdapter(ProviderAdapter):
    name = "opencode"
    display_name = "OpenCode"
    is_local = False
    default_command = "opencode"

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "run", prompt, *extra]


class OllamaAdapter(ProviderAdapter):
    name = "ollama"
    display_name = "Ollama"
    is_local = True
    can_edit_files = False
    default_command = "ollama"

    @property
    def model_name(self) -> str:
        if self.config and self.config.model:
            return self.config.model
        return "qwen2.5-coder:14b"

    def _server_url(self) -> str:
        host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").strip()
        if not host.startswith(("http://", "https://")):
            host = f"http://{host}"
        # OLLAMA_HOST=0.0.0.0 is a server bind address; clients must dial loopback.
        return host.rstrip("/").replace("//0.0.0.0", "//127.0.0.1", 1)

    def check_available(self) -> Tuple[bool, str]:
        url = f"{self._server_url()}/api/tags"
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                if resp.status == 200:
                    return True, ""
                return False, f"Ollama server not responding (HTTP {resp.status})"
        except (urllib.error.URLError, TimeoutError, OSError):
            return False, f"Ollama server not responding at {self._server_url()}"

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "run", self.model_name, *extra, prompt]


# ── ProviderRouter ───────────────────────────────────────────────────────────

class ProviderRouter:
    """Router for selecting among multiple AI providers with cooldown & local-only rules."""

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
            "claude-code": ClaudeCodeAdapter(self.config.providers.get("claude-code")),
            "codex": CodexAdapter(self.config.providers.get("codex")),
            "kimi-code": KimiCodeAdapter(self.config.providers.get("kimi-code")),
            "opencode": OpenCodeAdapter(self.config.providers.get("opencode")),
            "ollama": OllamaAdapter(self.config.providers.get("ollama")),
        }
        if adapters:
            self._default_adapters.update(adapters)

    def get_adapters(self) -> dict[str, ProviderAdapter]:
        """Return the active adapter mapping for execution."""
        return dict(self._default_adapters)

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
            cooldown_until = datetime.datetime.fromisoformat(state.cooldown_until)
            if cooldown_until.tzinfo is None:
                cooldown_until = cooldown_until.replace(tzinfo=datetime.timezone.utc)
            if now < cooldown_until:
                remaining = int((cooldown_until - now).total_seconds())
                return True, max(1, remaining)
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
            cfg = self.config.providers.get(
                provider_name,
                ProviderConfig(name=provider_name, display_name=provider_name),
            )
            cooldown_seconds = cfg.cooldown_seconds
        states = self.load_states()
        if cooldown_seconds <= 0:
            cooldown_seconds = 900
        cooldown_until = (now + datetime.timedelta(seconds=cooldown_seconds)).isoformat()
        state = ProviderState(
            name=provider_name,
            cooldown_until=cooldown_until,
            last_limit_reason=reason,
            last_used_at=now.isoformat(),
        )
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
        for provider_name in self.config.provider_order:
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
        result: List[dict] = []
        for provider_name in self.config.provider_order:
            adapter = self._default_adapters.get(provider_name)
            cfg = self.config.providers.get(
                provider_name,
                ProviderConfig(name=provider_name, display_name=provider_name),
            )
            cooling, remaining = self.is_cooling_down(provider_name, now=now)
            reason = ""
            available = True
            if not cfg.enabled:
                available = False
                reason = "disabled"
            elif self.config.local_only and not cfg.local:
                available = False
                reason = "blocked by local-only mode"
            elif cooling:
                available = False
                reason = f"cooling down ({remaining}s)"
            elif check_availability:
                if adapter is None:
                    available = False
                    reason = "no adapter"
                else:
                    available, reason = adapter.check_available()
            result.append(
                {
                    "name": provider_name,
                    "display_name": cfg.display_name,
                    "enabled": cfg.enabled,
                    "is_local": cfg.local,
                    "is_available": available,
                    "is_cooling_down": cooling,
                    "seconds_until_available": remaining,
                    "reason": reason,
                    "capabilities": cfg.capabilities or ["code", "edit", "test"],
                }
            )
        return result
