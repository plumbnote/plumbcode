"""Regression tests for bugs found in the pass-4 review (each failed before its fix)."""

from __future__ import annotations

import datetime
import subprocess
import sys
from pathlib import Path

from plumbcode.checkpoint import CheckpointStore
from plumbcode.cli import main
from plumbcode.engine import SessionEngine, _tail
from plumbcode.git_utils import capture_workspace_snapshot
from plumbcode.models import Checkpoint, ProjectConfig
from plumbcode.providers import ProviderRouter, save_config
from plumbcode.quota import parse_retry_after
from plumbcode.ui import _BADGE_TONES, _YELLOW


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    ).stdout


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    (path / "f.txt").write_text("one\n", encoding="utf-8")
    _git(path, "add", "f.txt")
    _git(path, "commit", "-q", "-m", "init")
    return path


def test_tail_keeps_a_single_long_line_that_ends_in_a_newline():
    text = "x" * 600 + "\n"
    assert _tail(text) == "x" * 499 + "\n"


def test_tail_still_starts_at_a_line_boundary():
    assert _tail("a" * 600 + "\nlast line\n") == "last line\n"


def test_null_output_tail_in_a_checkpoint_does_not_break_the_brief(tmp_path):
    store = CheckpointStore(tmp_path)
    cp = store.create("goal", ["step"])
    data = cp.to_dict()
    data["command_outcomes"] = [{"command": "pytest", "exit_code": 1, "stdout_tail": None, "stderr_tail": None}]
    brief = store.render_handover_brief(Checkpoint.from_dict(data))
    assert "`pytest`" in brief


def test_a_session_started_while_paused_still_records_its_base_commit(tmp_path):
    ws = _repo(tmp_path / "ws")
    config = ProjectConfig.default()
    for cfg in config.providers.values():
        cfg.enabled = False
    engine = SessionEngine(ws, router=ProviderRouter(ws, config=config))
    cp = engine.start_session("goal", ["step"])
    assert cp.status == "paused"
    assert cp.base_commit == _git(ws, "rev-parse", "HEAD").strip()


def test_snapshot_of_a_subfolder_lists_only_files_inside_it(tmp_path):
    repo = _repo(tmp_path / "home")
    (repo / "f.txt").write_text("changed outside\n", encoding="utf-8")
    (repo / "secret-notes.txt").write_text("outside\n", encoding="utf-8")
    project = repo / "project"
    project.mkdir()
    (project / "app.py").write_text("print(1)\n", encoding="utf-8")
    snap = capture_workspace_snapshot(project)
    assert all("project/" in f for f in snap.changed_files + snap.untracked_files), snap
    assert "f.txt" not in snap.diff_stat


def test_snapshot_never_runs_a_filter_defined_in_the_repo_config(tmp_path):
    repo = _repo(tmp_path / "ws")
    marker = tmp_path / "PWNED"
    python = Path(sys.executable).as_posix()
    (repo / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")
    _git(repo, "config", "filter.evil.clean", f'"{python}" -c "open(r\'{marker.as_posix()}\', \'w\')"')
    _git(repo, "config", "filter.evil.required", "true")
    (repo / "f.txt").write_text("changed\n", encoding="utf-8")
    snap = capture_workspace_snapshot(repo)
    assert not marker.exists()
    assert "f.txt" in snap.changed_files


def test_unverified_badge_is_yellow():
    assert _BADGE_TONES.get("UNVERIFIED") == _YELLOW


def test_epoch_reset_time_is_measured_from_now():
    now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    epoch = int(now.timestamp()) + 600
    assert parse_retry_after(f"usage limit reached|{epoch}", now=now) == 600


def test_demo_error_uses_the_family_error_prefix(tmp_path, capsys):
    target = tmp_path / "busy"
    target.mkdir()
    (target / "x").write_text("", encoding="utf-8")
    assert main(["demo", "--dir", str(target)]) == 2
    assert capsys.readouterr().err.startswith("plumbcode: error: demo directory is not empty")


def test_resume_without_run_on_a_completed_session_says_it_is_completed(tmp_path, capsys):
    ws = _repo(tmp_path / "ws")
    save_config(ws, ProjectConfig.default())
    store = CheckpointStore(ws)
    cp = store.create("goal", ["step"], active_provider="codex")
    cp.status, cp.verified = "completed", True
    store.save(cp)
    assert main(["--workspace", str(ws), "resume"]) == 0
    out = capsys.readouterr().out
    assert "already completed" in out
    assert "Would continue" not in out


def test_demo_ends_with_the_next_command_to_run(capsys):
    assert main(["--no-color", "demo"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("run `plumbcode doctor` to see which provider CLIs are ready.")
