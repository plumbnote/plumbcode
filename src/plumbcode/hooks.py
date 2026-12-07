"""Pre-handover and post-handover hook execution."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from plumbcode.checkpoint import redact_secrets
from plumbcode.runner import run_subprocess


@dataclass
class HookOutcome:
    """Structured result of running one configured handover hook command."""

    hook: str
    command: str
    exit_code: int | None
    passed: bool
    stdout_tail: str = ""
    stderr_tail: str = ""
    timed_out: bool = False
    duration_seconds: float = 0.0

    def to_dict(self) -> dict:
        return {
            "hook": self.hook,
            "command": self.command,
            "exit_code": self.exit_code,
            "passed": self.passed,
            "stdout_tail": self.stdout_tail,
            "stderr_tail": self.stderr_tail,
            "timed_out": self.timed_out,
            "duration_seconds": self.duration_seconds,
        }


def split_command(raw_cmd: str) -> list[str]:
    """Split a configured command line into argv without a shell (raises ValueError on bad quoting)."""
    is_posix = os.name != "nt"
    argv = shlex.split(raw_cmd, posix=is_posix)
    if not is_posix:
        argv = [
            arg[1:-1] if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in ('"', "'") else arg
            for arg in argv
        ]
    return argv


def run_hooks(
    hook_name: str,
    commands: list[str],
    workspace_dir: Path,
    *,
    session_id: str,
    from_provider: str | None = None,
    to_provider: str | None = None,
    reason: str = "",
    timeout_seconds: int = 30,
) -> list[HookOutcome]:
    """Execute configured hook commands safely without ``shell=True`` and redact outputs."""
    if not commands:
        return []

    env = {
        "PLUMBCODE_HOOK": hook_name,
        "PLUMBCODE_SESSION_ID": session_id,
        "PLUMBCODE_FROM_PROVIDER": from_provider or "",
        "PLUMBCODE_TO_PROVIDER": to_provider or "",
        "PLUMBCODE_HANDOVER_REASON": redact_secrets(reason),
    }

    outcomes: list[HookOutcome] = []
    for raw_cmd in commands:
        if not isinstance(raw_cmd, str) or not raw_cmd.strip():
            continue
        try:
            argv = split_command(raw_cmd)
        except ValueError as exc:
            outcomes.append(
                HookOutcome(
                    hook=hook_name,
                    command=redact_secrets(raw_cmd),
                    exit_code=2,
                    passed=False,
                    stderr_tail=f"Invalid hook command syntax: {exc}",
                )
            )
            continue

        if not argv:
            continue

        res = run_subprocess(
            command=argv,
            cwd=workspace_dir,
            timeout_seconds=timeout_seconds,
            env=env,
        )
        safe_stdout = redact_secrets(res.stdout)
        safe_stderr = redact_secrets(res.stderr)
        outcomes.append(
            HookOutcome(
                hook=hook_name,
                command=redact_secrets(raw_cmd),
                exit_code=res.exit_code,
                passed=(res.exit_code == 0 and not res.timed_out and not res.interrupted),
                stdout_tail=safe_stdout[-500:],
                stderr_tail=safe_stderr[-500:],
                timed_out=res.timed_out,
                duration_seconds=res.duration_seconds,
            )
        )
    return outcomes
