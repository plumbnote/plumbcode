from __future__ import annotations

import os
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


_CMD_METACHARS = frozenset('"&|<>^%!\r\n')


def resolve_executable(name: str, cwd: Path | str | None = None) -> str | None:
    """Find a program on PATH only, never in the working directory or the workspace.

    A checkout can contain a planted `claude.bat` or `git.exe`. `shutil.which` (Python 3.11
    on Windows) and CreateProcess both look in the current directory before PATH, so bare
    names are resolved here instead and anything located in `cwd` or the process's current
    directory is skipped. A name given with an explicit path is the caller's own choice.
    """
    if not name:
        return None
    if os.path.dirname(name):
        return name
    forbidden = {os.path.normcase(os.path.realpath(d)) for d in (os.getcwd(), cwd) if d}
    inside = os.path.join(os.path.normcase(os.path.realpath(cwd)), "") if cwd else ""
    if os.name == "nt":
        pathext = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if e]
        has_ext = any(name.lower().endswith(e.lower()) for e in pathext)
        candidates = [name] if has_ext else [name + e for e in pathext]
    else:
        candidates = [name]
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        # Relative entries (`.`, `./node_modules/.bin`) and anything inside the checkout can be
        # planted by the repo. (The process cwd is skipped exactly, not its subfolders: it is
        # often the home folder, which holds ~/.local/bin.)
        if not directory or not os.path.isabs(directory):
            continue
        real = os.path.normcase(os.path.realpath(directory))
        if real in forbidden or (inside and real.startswith(inside)):
            continue
        for candidate in candidates:
            full = os.path.join(directory, candidate)
            if os.path.isfile(full) and (os.name == "nt" or os.access(full, os.X_OK)):
                return full
    return None


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a subprocess and all of its descendants cleanly."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                [
                    os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe"),
                    "/PID", str(proc.pid), "/T", "/F",
                ],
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


def _interrupt_on_termination():
    """POSIX: turn SIGTERM/SIGHUP into KeyboardInterrupt while a provider runs.

    The child is in its own session (start_new_session), so closing the terminal or a plain
    `kill` would end PlumbCode and leave the agent editing the repo unsupervised. As an
    interrupt, the normal path kills the child's process group and records the run.
    Windows needs none of this: the Job Object kills the tree when PlumbCode exits.
    Returns a function that restores the previous handlers.
    """
    if os.name == "nt":
        return lambda: None

    def _raise(signum, frame):
        raise KeyboardInterrupt

    previous = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            previous[sig] = signal.signal(sig, _raise)
        except ValueError:  # not the main thread
            break

    def restore() -> None:
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    return restore


def run_subprocess(
    command: list[str],
    cwd: Path,
    stdin_text: str | None = None,
    timeout_seconds: int | None = 300,
    env: dict[str, str] | None = None,
    drop_env: set[str] | None = None,
) -> SubprocessOutcome:
    """Run a provider subprocess safely with UTF-8 I/O, process-tree timeout, and interrupt capture."""
    start = time.monotonic()
    merged_env = os.environ.copy()
    merged_env.setdefault("PYTHONUTF8", "1")
    merged_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        merged_env.update(env)
    for name in drop_env or ():
        merged_env.pop(name, None)

    resolved = resolve_executable(command[0], cwd) if command else None
    if resolved is None:
        # Never fall back to a bare name: the OS would search the working directory.
        return SubprocessOutcome(
            command=list(command),
            exit_code=127,
            stderr=f"Command not found on PATH: {command[0] if command else ''}",
            duration_seconds=round(time.monotonic() - start, 3),
        )
    resolved_command = [resolved, *command[1:]]
    if os.name == "nt" and resolved.lower().endswith((".cmd", ".bat")):
        # A .cmd/.bat shim runs through cmd.exe, which re-parses the command line and ignores
        # list2cmdline's \" escaping: `&`, `|`, `%`... in an argument could run other commands.
        bad = next((a for a in command[1:] if any(c in a for c in _CMD_METACHARS)), None)
        if bad is not None:
            return SubprocessOutcome(
                command=list(command),
                exit_code=126,
                stderr=(
                    f"Refusing to pass an argument with cmd.exe metacharacters to {os.path.basename(resolved)} "
                    f"(a .cmd/.bat shim runs through cmd.exe): {bad[:80]!r}"
                ),
                duration_seconds=round(time.monotonic() - start, 3),
            )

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
    restore = _interrupt_on_termination()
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
        restore()
        _release_job(job, kill=kill_job)
