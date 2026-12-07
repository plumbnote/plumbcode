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


if os.name == "nt":
    import ctypes

    _JOB_KILL_ON_CLOSE = 0x2000
    _JOB_EXTENDED_LIMIT_INFO = 9

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = ctypes.c_void_p
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    _k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    _k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]

    def _set_job_flags(job: int, flags: int) -> bool:
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = flags
        return bool(
            _k32.SetInformationJobObject(job, _JOB_EXTENDED_LIMIT_INFO, ctypes.byref(info), ctypes.sizeof(info))
        )


def _job_for(proc: subprocess.Popen[str]) -> int | None:
    """Windows: put the child in a Job Object so its whole tree can be killed.

    `taskkill /T` walks parent PIDs, so it misses a grandchild whose parent has already
    exited. A job tracks every descendant, and kill-on-close also covers PlumbCode itself
    being killed while a provider is running. Returns None elsewhere or on failure.
    """
    if os.name != "nt":
        return None
    job = _k32.CreateJobObjectW(None, None)
    if not job:
        return None
    if _set_job_flags(job, _JOB_KILL_ON_CLOSE) and _k32.AssignProcessToJobObject(job, int(proc._handle)):
        return job
    _k32.CloseHandle(job)
    return None


def _release_job(job: int | None, kill: bool) -> None:
    """Kill everything left in the job (timeout/interrupt) or let it go (normal exit)."""
    if job is None:
        return
    if kill:
        _k32.TerminateJobObject(job, 1)
    else:
        # A CLI that exited normally may have left a deliberate daemon (e.g. a model server).
        _set_job_flags(job, 0)
    _k32.CloseHandle(job)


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

    job = _job_for(proc)
    kill_job = True
    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout_seconds)
        kill_job = False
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
    finally:
        _release_job(job, kill=kill_job)
