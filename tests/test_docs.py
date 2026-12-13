"""Every `plumbcode ...` command written in the docs, README, examples and skill is a real
command with real flags (it parses with the CLI's own parser)."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from plumbcode.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    ROOT / "README.md", ROOT / "SUPPORT.md", ROOT / "src/plumbcode/skill/SKILL.md",
    *sorted((ROOT / "docs").rglob("*.md")), *sorted((ROOT / "examples").rglob("README.md")),
]
# Placeholders for a value the reader picks from a fixed list.
PLACEHOLDERS = {"--client NAME": "--client cursor", "guide TOPIC": "guide setup"}


def _commands(text: str) -> list[tuple[str, bool]]:
    """(command, full): code-block lines are parsed in full; inline `plumbcode x --flag` mentions in
    prose only need a real command and real flags (their values are often left out)."""
    found = []
    for block in re.findall(r"```[a-z]*\n(.*?)```", text, flags=re.S):
        found += [(ln.strip(), True) for ln in block.splitlines() if ln.strip().startswith("plumbcode ")]
    prose = re.sub(r"```.*?```", "", text, flags=re.S)
    found += [(c, False) for c in re.findall(r"`(plumbcode [^`]+)`", prose) if not re.match(r"plumbcode \d", c)]
    return found


CASES = [(path, cmd, full) for path in FILES for cmd, full in _commands(path.read_text(encoding="utf-8"))]


def _subparsers(parser):
    return parser._subparsers._group_actions[0].choices  # argparse has no public accessor


def test_found_the_documented_commands():
    assert len(CASES) > 100


@pytest.mark.parametrize("path,command,full", CASES, ids=[f"{p.name}:{c[:50]}" for p, c, _ in CASES])
def test_documented_command_parses(path, command, full):
    where = f"{path.relative_to(ROOT)}: `{command}`"
    for placeholder, value in PLACEHOLDERS.items():
        command = command.replace(placeholder, value)
    argv = [a if a != "..." else "X" for a in shlex.split(command, comments=True)][1:]
    parser = build_parser()
    if full:
        try:
            parser.parse_args(argv)
        except SystemExit as exc:
            assert exc.code == 0, f"{where} is not a valid command"
        return
    while argv and argv[0].startswith("--"):  # global flags before the command
        argv = argv[2:] if argv[0] == "--workspace" else argv[1:]
    if not argv:
        return  # `plumbcode --version`
    assert argv[0] in _subparsers(parser), f"{where}: unknown command"
    sub = _subparsers(parser)[argv[0]]
    if sub._subparsers and len(argv) > 1 and argv[1] in _subparsers(sub):  # `mcp setup`, `skill install`
        sub = _subparsers(sub)[argv[1]]
    known = {o for action in sub._actions for o in action.option_strings}
    for flag in (a for a in argv[1:] if a.startswith("--")):
        assert flag.split("=")[0] in known, f"{where}: unknown flag {flag}"
