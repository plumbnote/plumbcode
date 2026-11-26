from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SubprocessOutcome:
    """Structured result from running a provider CLI subprocess."""

    command: list[str]
    exit_code: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    interrupted: bool = False
    duration_seconds: float = 0.0


def run_subprocess(
    command: list[str],
    cwd: Path,
    stdin_text: str | None = None,
    timeout_seconds: int = 300,
    env: dict[str, str] | None = None,
) -> SubprocessOutcome:
    """Run a provider subprocess safely with timeout and interruption capture."""
    start = time.monotonic()
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    resolved_command = list(command)
    if resolved_command:
        which_path = shutil.which(resolved_command[0])
        if which_path:
            resolved_command[0] = which_path

    try:
        completed = subprocess.run(
            resolved_command,
            cwd=str(cwd),
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=merged_env,
            check=False,
        )
        return SubprocessOutcome(
            command=list(command),
            exit_code=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
            duration_seconds=round(time.monotonic() - start, 3),
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return SubprocessOutcome(
            command=list(command),
            exit_code=None,
            stdout=stdout,
            stderr=stderr or f"Timed out after {timeout_seconds}s",
            timed_out=True,
            duration_seconds=round(time.monotonic() - start, 3),
        )
    except KeyboardInterrupt:
        return SubprocessOutcome(
            command=list(command),
            exit_code=None,
            stderr="Interrupted by user",
            interrupted=True,
            duration_seconds=round(time.monotonic() - start, 3),
        )
    except FileNotFoundError:
        binary = command[0] if command else ""
        return SubprocessOutcome(
            command=list(command),
            exit_code=127,
            stderr=f"Command not found: {binary}",
            duration_seconds=round(time.monotonic() - start, 3),
        )
