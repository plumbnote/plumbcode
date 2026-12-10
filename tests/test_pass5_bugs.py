"""Regression tests for the pass-5 leftovers (each failed before its fix)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from plumbcode.checkpoint import CheckpointStore
from plumbcode.cli import _debug_enabled, main
from plumbcode.git_utils import capture_workspace_snapshot

_HOLD_LOCK = (
    "import sys; from pathlib import Path; from plumbcode.checkpoint import workspace_lock\n"
    "with workspace_lock(Path(sys.argv[1])):\n    print('held', flush=True); sys.stdin.read()"
)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    ).stdout


@pytest.mark.parametrize("command", [["run"], ["resume", "--run"]])
def test_a_busy_workspace_leaves_the_saved_session_untouched(tmp_path: Path, command, capsys):
    base = ["--no-color", "--workspace", str(tmp_path)]
    assert main(base + ["start", "--goal", "g"]) == 0
    # Make the stored provider ineligible, so re-checking it would rewrite the session.
    assert main(base + ["config", "--disable", CheckpointStore(tmp_path).load().active_provider]) == 0
    before = CheckpointStore(tmp_path).load().to_dict()
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLD_LOCK, str(tmp_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        assert main(base + command) == 3
    finally:
        holder.communicate("", timeout=30)
    assert "already running" in capsys.readouterr().err
    assert CheckpointStore(tmp_path).load().to_dict() == before


def test_snapshot_never_runs_a_filter_defined_in_the_worktree_config(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitattributes").write_text("*.txt filter=evil\n", encoding="utf-8")
    (tmp_path / "f.txt").write_text("one\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "init")
    marker = tmp_path.parent / f"{tmp_path.name}-pwned"
    cmd = f'"{sys.executable}" -c "open(r\'{marker}\', \'w\').close(); import sys; sys.stdout.write(sys.stdin.read())"'
    _git(tmp_path, "config", "extensions.worktreeConfig", "true")
    _git(tmp_path, "config", "--worktree", "filter.evil.clean", cmd)
    (tmp_path / "f.txt").write_text("two\n", encoding="utf-8")
    capture_workspace_snapshot(tmp_path)
    assert not marker.exists()


@pytest.mark.parametrize(("value", "on"), [("1", True), ("true", True), ("", False), ("0", False)])
def test_plumb_debug_is_on_for_any_value_except_empty_or_zero(monkeypatch, value, on):
    monkeypatch.setenv("PLUMB_DEBUG", value)
    assert _debug_enabled(object()) is on
