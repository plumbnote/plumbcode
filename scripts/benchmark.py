"""Time PlumbCode's main commands on this machine and print a Markdown table.

Every measured run is a real process start (`python -m plumbcode ...`); nothing calls an AI model.
The demo and stub-provider runs include their real Git and unit-test subprocesses. Numbers in
docs/BENCHMARK.md come from this script; rerun it to compare your machine.

Usage: python scripts/benchmark.py [--runs N]
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDER_PROGRAMS = {"claude", "codex", "kimi", "opencode", "ollama", "gemini"}


def _has_provider(directory: str) -> bool:
    try:
        return any(os.path.splitext(n)[0].lower() in PROVIDER_PROGRAMS for n in os.listdir(directory))
    except OSError:
        return False


# No provider CLI is reachable from a measured process: not even `doctor`'s `--version` probe may
# start one. Git and this Python stay available.
ENV = {
    **os.environ, "PLUMBCODE_NO_UPDATE_CHECK": "1", "NO_COLOR": "1",
    "PATH": os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not _has_provider(d)),
}


def pc(*args: str, cwd: Path | None = None, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "plumbcode", *args], cwd=cwd, env=ENV, input=stdin,
                          capture_output=True, text=True, timeout=600)


def timed(fn, runs: int) -> list[float]:
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return times


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=10)
    runs = parser.parse_args().runs
    tmp = Path(tempfile.mkdtemp(prefix="plumbcode-bench-"))
    repo = tmp / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=ENV)
    mcp_in = "".join(json.dumps(m) + "\n" for m in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "plumbcode://docs/cli"}},
    ))
    counter = iter(range(10_000))

    def check(proc: subprocess.CompletedProcess, ok=(0,)) -> None:
        if proc.returncode not in ok:
            raise SystemExit(f"benchmark command failed ({proc.returncode}): {proc.args}\n{proc.stderr}")

    def demo(*extra: str) -> None:
        check(pc("demo", "--json", "--dir", str(tmp / f"demo-{next(counter)}"), *extra))

    def stub() -> None:
        ws = tmp / f"stub-{next(counter)}"
        check(subprocess.run([sys.executable, str(ROOT / "examples/stub-providers/run_example.py"), str(ws)],
                             env=ENV, capture_output=True, text=True, timeout=600))

    check(pc("demo", "--dir", str(tmp / "report-src"), "--keep"))
    cases = [
        ("`plumbcode --version` (process start)", lambda: check(pc("--version")), runs),
        ("`plumbcode doctor --json` (empty Git repo)", lambda: check(pc("doctor", "--json", cwd=repo), (0, 1)), runs),
        ("MCP: start server, initialize, tools/list, read docs/cli", lambda: check(pc("mcp", stdin=mcp_in)), runs),
        ("`plumbcode report --out` (demo session, 4 formats)",
         lambda: check(pc("--workspace", str(tmp / "report-src"), "report", "--out", str(tmp / "out"))), runs),
        ("`plumbcode demo` (2 simulated providers, 1 handover, 2 test runs)", demo, max(3, runs // 2)),
        ("`plumbcode demo --local-only`", lambda: demo("--local-only"), max(3, runs // 2)),
        ("Stub-provider example: real `plumbcode run`, 1 handover", stub, max(3, runs // 2)),
    ]
    for program in PROVIDER_PROGRAMS:
        assert shutil.which(program, path=ENV["PATH"]) is None, f"{program} is still on PATH"
    print(f"Machine: {platform.platform()}, {platform.processor() or platform.machine()}, "
          f"{os.cpu_count()} logical CPUs; Python {platform.python_version()}")
    print("| Measurement | Runs | Median | Min | Max |\n| --- | --- | --- | --- | --- |")
    for name, fn, n in cases:
        t = timed(fn, n)
        print(f"| {name} | {n} | {statistics.median(t) * 1000:.0f} ms | {min(t) * 1000:.0f} ms | {max(t) * 1000:.0f} ms |",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
