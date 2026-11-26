from __future__ import annotations

import os
import shutil
import signal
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


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a subprocess and all of its descendants cleanly."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


def run_subprocess(
    command: list[str],
    cwd: Path,
    stdin_text: str | None = None,
    timeout_seconds: int = 300,
    env: dict[str, str] | None = None,
) -> SubprocessOutcome:
    """Run a provider subprocess safely with UTF-8 I/O, process-tree timeout, and interrupt capture."""
    start = time.monotonic()
    merged_env = os.environ.copy()
    merged_env.setdefault("PYTHONUTF8", "1")
    merged_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        merged_env.update(env)

    resolved_command = list(command)
    if resolved_command:
        which_path = shutil.which(resolved_command[0])
        if which_path:
            resolved_command[0] = which_path

    popen_kwargs: dict = {
        "cwd": str(cwd),
        "stdin": subprocess.PIPE if stdin_text is not None else None,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": merged_env,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(resolved_command, **popen_kwargs)
    except FileNotFoundError:
        binary = command[0] if command else ""
        return SubprocessOutcome(
            command=list(command),
            exit_code=127,
            stderr=f"Command not found: {binary}",
            duration_seconds=round(time.monotonic() - start, 3),
        )
    except OSError as exc:
        binary = command[0] if command else ""
        return SubprocessOutcome(
            command=list(command),
            exit_code=126,
            stderr=f"Failed to execute {binary}: {exc}",
            duration_seconds=round(time.monotonic() - start, 3),
        )

    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout_seconds)
        return SubprocessOutcome(
            command=list(command),
            exit_code=proc.returncode,
            stdout=stdout or "",
            stderr=stderr or "",
            duration_seconds=round(time.monotonic() - start, 3),
        )
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=2)
        except Exception:
            stdout, stderr = "", ""
        return SubprocessOutcome(
            command=list(command),
            exit_code=None,
            stdout=stdout or "",
            stderr=(stderr or "") or f"Timed out after {timeout_seconds}s",
            timed_out=True,
            duration_seconds=round(time.monotonic() - start, 3),
        )
    except KeyboardInterrupt:
        _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=2)
        except Exception:
            stdout, stderr = "", ""
        return SubprocessOutcome(
            command=list(command),
            exit_code=None,
            stdout=stdout or "",
            stderr=(stderr or "") or "Interrupted by user",
            interrupted=True,
            duration_seconds=round(time.monotonic() - start, 3),
        )
