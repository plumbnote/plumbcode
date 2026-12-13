"""A real `plumbcode run` with two stub provider CLIs: no account, key, network or AI.

The first stub stands in for Claude Code and stops with a usage-limit message. PlumbCode puts it
on cooldown, runs your tests itself (they fail) and hands the brief to the second stub, which
stands in for Codex, fixes the bug and exits. PlumbCode runs the tests again (they pass), so the
session ends completed and verified. Then it writes the four reports.

Usage: python run_example.py [FOLDER]   (default: ./stub-demo; the folder must be new or empty)
Exit code: PlumbCode's own (0 when the session completed and the tests passed).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

LIMITED = '''import sys
sys.stdin.read()  # the handover brief
sys.stderr.write("Claude usage limit reached. Your limit will reset in 15 minutes.\\n")
sys.exit(1)
'''

FIXER = '''import sys
from pathlib import Path
brief = sys.stdin.read()
assert "add" in brief, "the brief should name the goal"
src = Path("calc.py")
# The new line has a different length on purpose: Python trusts a cached calc.pyc whose source
# size and mtime second still match, and the first test run happened within this same second.
src.write_text(src.read_text().replace("return a - b", "return a + b  # fixed"))
print("Fixed add() in calc.py")
'''


def plumbcode(ws: Path, *args: str) -> int:
    cmd = [sys.executable, "-m", "plumbcode", "--no-color", "--workspace", str(ws), *args]
    print("$ plumbcode " + " ".join(args), flush=True)
    return subprocess.run(cmd, env={**os.environ, "PLUMBCODE_NO_UPDATE_CHECK": "1"}).returncode


def shim(bin_dir: Path, name: str, script: Path) -> Path:
    """An executable that runs `script` with this Python, so PlumbCode can start it like a CLI."""
    if os.name == "nt":
        path = bin_dir / f"{name}.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        path = bin_dir / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


def main() -> int:
    ws = Path(sys.argv[1] if len(sys.argv) > 1 else "stub-demo").resolve()
    if ws.exists() and any(ws.iterdir()):
        print(f"{ws} is not empty; pass a new folder.", file=sys.stderr)
        return 2
    ws.mkdir(parents=True, exist_ok=True)

    # A tiny project with a bug and a test that catches it.
    (ws / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (ws / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n",
        encoding="utf-8",
    )
    (ws / ".gitignore").write_text(".plumbcode/\n__pycache__/\n", encoding="utf-8")
    git = ["git", "-c", "user.name=PlumbCode example", "-c", "user.email=example@example.invalid"]
    subprocess.run([*git, "init", "-q"], cwd=ws, check=True)
    subprocess.run([*git, "add", "."], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "calc with a bug"], cwd=ws, check=True)

    # The stub CLIs live outside the repo so they never show up in its diff.
    bin_dir = ws.parent / f"{ws.name}-stub-bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "limited.py").write_text(LIMITED, encoding="utf-8")
    (bin_dir / "fixer.py").write_text(FIXER, encoding="utf-8")

    if plumbcode(ws, "init", "--order", "claude-code,codex"):
        return 2
    config_path = ws / ".plumbcode" / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["providers"]["claude-code"]["command"] = str(shim(bin_dir, "stub-claude", bin_dir / "limited.py"))
    config["providers"]["codex"]["command"] = str(shim(bin_dir, "stub-codex", bin_dir / "fixer.py"))
    config["verify_command"] = f'"{sys.executable}" -m unittest -q test_calc'
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")

    plumbcode(ws, "start", "--goal", "Make add() add", "--plan", "Fix add() in calc.py")
    # --trust: we wrote the custom commands above ourselves, so we approve them for this run.
    code = plumbcode(ws, "run", "--trust")
    plumbcode(ws, "timeline")
    plumbcode(ws, "report", "--out", str(ws.parent / f"{ws.name}-report"))
    return code


if __name__ == "__main__":
    sys.exit(main())
