from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import List, Set, Tuple

from .checkpoint import CheckpointStore, atomic_write_text, ensure_state_dir, redact_secrets
from .models import (
    DEFAULT_TIMEOUT_SECONDS,
    Checkpoint,
    CommandOutcome,
    ProjectConfig,
    ProviderConfig,
    ProviderResult,
    ProviderState,
)
from .quota import MAX_COOLDOWN_SECONDS, classify_failure, detect_quota_signal
from .runner import SubprocessOutcome, resolve_executable, run_subprocess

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
        recover = "Fix it, or delete it and run `plumbcode init`."
        try:
            return ProjectConfig.from_dict(read_json(config_path, recover))
        except ValueError as exc:
            if str(config_path) in str(exc):
                raise
            raise ValueError(f"{config_path}: {exc}. {recover}") from exc
    return ProjectConfig.default()


def save_config(workspace_dir: Path, config: ProjectConfig) -> Path:
    """Atomically save project config to <workspace_dir>/.plumbcode/config.json."""
    config_path = _config_file(workspace_dir)
    ensure_state_dir(workspace_dir)
    atomic_write_text(config_path, json.dumps(config.to_dict(), indent=2))
    return config_path


def load_provider_state(workspace_dir: Path) -> dict[str, ProviderState]:
    """Load provider state from <workspace_dir>/.plumbcode/provider_state.json."""
    state_path = _state_file(workspace_dir)
    if state_path.exists():
        recover = "Delete it to reset provider cooldowns."
        data = read_json(state_path, recover)
        if not isinstance(data, dict):
            raise ValueError(f"{state_path} must hold a JSON object. {recover}")
        try:
            return {name: ProviderState.from_dict(state, where=name) for name, state in data.items()}
        except ValueError as exc:
            raise ValueError(f"{state_path}: {exc}. {recover}") from exc
    return {}


def save_provider_state(workspace_dir: Path, states: dict[str, ProviderState]) -> Path:
    """Atomically save provider state to <workspace_dir>/.plumbcode/provider_state.json."""
    state_path = _state_file(workspace_dir)
    ensure_state_dir(workspace_dir)
    data = {name: state.to_dict() for name, state in states.items()}
    atomic_write_text(state_path, json.dumps(data, indent=2))
    return state_path


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


VENDOR_SECRET_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "MOONSHOT_API_KEY",
    "KIMI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "MISTRAL_API_KEY",
    "DEEPSEEK_API_KEY",
    "XAI_API_KEY",
    "ZAI_API_KEY",
)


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

    # True when the CLI's headless mode approves every tool call by itself. Such a provider is
    # never picked automatically (start or handover) unless the config sets allow_auto_approve.
    auto_approves: bool = False
    # Vendor API-key variables this CLI may use; every other vendor's key is removed from its env.
    # None means "uses many vendors" (OpenCode), so nothing is removed.
    own_secret_env: frozenset[str] | None = frozenset()
    # How to get the CLI onto PATH; shown by `doctor`, `start` and `run` when it is missing.
    install_hint: str = ""

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self.config = config

    def foreign_secret_env(self) -> set[str]:
        """Other vendors' API keys: never handed to this CLI (limits what a prompt injection can leak)."""
        if self.own_secret_env is None:
            return set()
        return set(VENDOR_SECRET_ENV) - set(self.own_secret_env)

    @property
    def command_name(self) -> str:
        if self.config and self.config.command:
            return self.config.command
        return self.default_command

    @property
    def timeout_seconds(self) -> int | None:
        """Seconds before a run is stopped; None (config value 0) means no limit."""
        if self.config is None:
            return DEFAULT_TIMEOUT_SECONDS
        return self.config.timeout_seconds if self.config.timeout_seconds > 0 else None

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
        if resolve_executable(cmd):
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
        brief_path = ensure_state_dir(workspace_dir) / "handover_brief.md"
        # The atomic rename replaces a planted symlink instead of writing through it.
        atomic_write_text(brief_path, prompt)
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
            drop_env=self.foreign_secret_env(),
        )
        return self._outcome_to_result(outcome)


# ── Concrete 1.0.0 adapters ──────────────────────────────────────────────────

class ClaudeCodeAdapter(ProviderAdapter):
    name = "claude-code"
    display_name = "Claude Code"
    is_local = False
    default_command = "claude"
    install_hint = "npm install -g @anthropic-ai/claude-code"
    own_secret_env = frozenset({"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"})

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "-p", prompt, *extra]


class CodexAdapter(ProviderAdapter):
    name = "codex"
    display_name = "Codex"
    is_local = False
    default_command = "codex"
    install_hint = "npm install -g @openai/codex"
    own_secret_env = frozenset({"OPENAI_API_KEY"})

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "exec", prompt, *extra]


class KimiCodeAdapter(ProviderAdapter):
    name = "kimi-code"
    display_name = "Kimi Code"
    is_local = False
    default_command = "kimi"
    install_hint = "see https://github.com/MoonshotAI/kimi-cli"
    own_secret_env = frozenset({"MOONSHOT_API_KEY", "KIMI_API_KEY"})
    # `kimi --print` implies --yolo (per `kimi --help`): every tool call is approved.
    auto_approves = True

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "--print", "--prompt", prompt, *extra]


class OpenCodeAdapter(ProviderAdapter):
    name = "opencode"
    display_name = "OpenCode"
    is_local = False
    default_command = "opencode"
    install_hint = "npm install -g opencode-ai"
    own_secret_env = None  # routes to many vendors itself

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        extra = list(self.config.extra_args) if (self.config and self.config.extra_args) else []
        return [self.command_name, "run", prompt, *extra]


class OllamaAdapter(ProviderAdapter):
    name = "ollama"
    display_name = "Ollama"
    can_edit_files = False
    default_command = "ollama"
    install_hint = "https://ollama.com/download, then `ollama serve`"

    @property
    def is_local(self) -> bool:
        """Local only when the server is on loopback and the model is not an Ollama cloud model."""
        host = urllib.parse.urlsplit(self._server_url()).hostname or ""
        loopback = host == "localhost" or host == "::1" or host.startswith("127.")
        # Cloud models are tagged `:cloud` or `...-cloud` (e.g. `gpt-oss:120b-cloud`) and run on ollama.com.
        # A `command` pointing at another CLI (say `claude`) does not make it local.
        ollama_cli = os.path.splitext(os.path.basename(self.command_name))[0].lower() == "ollama"
        return ollama_cli and loopback and not self.model_name.lower().endswith(("-cloud", ":cloud"))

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
        # The run itself goes through the `ollama` CLI, so a responding server is not enough.
        if not resolve_executable(self.command_name):
            return False, f"CLI '{self.command_name}' not found on PATH"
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
        cooldown_seconds = min(cooldown_seconds, MAX_COOLDOWN_SECONDS)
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

    def is_local(self, provider_name: str) -> bool:
        """Local-only is decided by the adapter's identity, never by an editable config flag."""
        adapter = self._default_adapters.get(provider_name)
        return bool(adapter is not None and adapter.is_local)

    def eligible(self, provider_name: str, now: datetime.datetime | None = None) -> ProviderConfig | None:
        """The provider's config if it may be routed to now (enabled, local-only rule, no cooldown)."""
        cfg = self.config.providers.get(provider_name)
        if cfg is None or not cfg.enabled:
            return None
        if self.config.local_only and not self.is_local(provider_name):
            return None
        if self.is_cooling_down(provider_name, now=now)[0]:
            return None
        return cfg

    def select_next(
        self,
        exclude: Set[str] | None = None,
        check_availability: bool = False,
        now: datetime.datetime | None = None,
    ) -> ProviderConfig | None:
        """First eligible provider in `provider_order`; the single selector the engine uses too."""
        exclude = exclude or set()
        for provider_name in self.config.provider_order:
            if provider_name in exclude:
                continue
            cfg = self.eligible(provider_name, now=now)
            if cfg is None:
                continue
            adapter = self._default_adapters.get(provider_name)
            if adapter is not None and adapter.auto_approves and not self.config.allow_auto_approve:
                # Never escalate to an approve-everything CLI without an explicit opt-in.
                continue
            if check_availability:
                if adapter is None or not adapter.check_available()[0]:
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
            elif self.config.local_only and not self.is_local(provider_name):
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
            if available and adapter is not None and adapter.auto_approves and not self.config.allow_auto_approve:
                reason = "manual only: approves every action (--provider, or allow_auto_approve)"
            result.append(
                {
                    "name": provider_name,
                    "display_name": cfg.display_name,
                    "enabled": cfg.enabled,
                    "is_local": self.is_local(provider_name),
                    "is_available": available,
                    "is_cooling_down": cooling,
                    "seconds_until_available": remaining,
                    "reason": reason,
                    "checked": check_availability,
                    "capabilities": cfg.capabilities or ["code", "edit", "test"],
                }
            )
        return result


def setup_help(router: ProviderRouter) -> str:
    """Say which provider CLIs were looked for and how to install one, or "" when one is ready.

    Only enabled providers that a run could pick are listed (not local-only-blocked or
    manual-only ones), so the list matches what `plumbcode run` would try.
    """
    adapters = router.get_adapters()
    missing = []
    for row in router.list_statuses(check_availability=True):
        if row["is_available"] and not row["reason"]:
            return ""  # at least one provider can run
        reason = row["reason"]
        adapter = adapters.get(row["name"])
        if adapter is None or not ("not found on PATH" in reason or "not responding" in reason):
            continue
        if adapter.auto_approves and not router.config.allow_auto_approve:
            continue  # manual only: a run never picks it, so installing it would not help
        hint = "start it: `ollama serve`" if "not responding" in reason else f"install: {adapter.install_hint}"
        missing.append(f"  {row['name']:<12} {'`' + adapter.command_name + '`':<11} {reason}; {hint}")
    if not missing:
        return ""  # nothing is missing; providers are cooling down, disabled or manual-only
    return "\n".join(
        [
            "No provider CLI is ready. PlumbCode looked for these, in routing order:",
            *missing,
            "Install one and sign in to it once, then check with: plumbcode doctor",
            "To see a handover without any provider: plumbcode demo",
        ]
    )
