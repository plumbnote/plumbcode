"""Tests for PlumbCode CLI, session engine, and handover demo."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from plumbcode.cli import main
from plumbcode.demo import run_demo
from plumbcode.engine import SessionEngine
from plumbcode.checkpoint import CheckpointStore
from plumbcode.providers import ProviderRouter, load_config


def _init_git(path: Path) -> None:
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "PlumbCode Test"], cwd=path, check=True)
    (path / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)


@pytest.fixture
def git_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "repo"
    ws.mkdir()
    _init_git(ws)
    return ws


class TestCLIInitAndConfig:
    def test_init_creates_config(self, git_workspace: Path, capsys):
        assert main(["--workspace", str(git_workspace), "init"]) == 0
        assert (git_workspace / ".plumbcode" / "config.json").exists()
        captured = capsys.readouterr()
        assert "Initialized" in captured.out

    def test_init_local_only_order(self, git_workspace: Path):
        assert (
            main(["--workspace", str(git_workspace), "init", "--local-only"])
            == 0
        )
        config = load_config(git_workspace)
        assert config.local_only is True
        assert config.provider_order == ["ollama"]

    def test_config_show(self, git_workspace: Path, capsys):
        main(["--workspace", str(git_workspace), "init"])
        capsys.readouterr()
        assert main(["--workspace", str(git_workspace), "config", "--show"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert "provider_order" in data


class TestCLIProvidersAndSession:
    def test_providers_list(self, git_workspace: Path, capsys):
        main(["--workspace", str(git_workspace), "init"])
        assert main(["--workspace", str(git_workspace), "providers"]) == 0
        assert "claude-code" in capsys.readouterr().out

    def test_start_and_status(self, git_workspace: Path, capsys):
        main(["--workspace", str(git_workspace), "init"])
        capsys.readouterr()
        rc = main(
            [
                "--workspace",
                str(git_workspace),
                "start",
                "--goal",
                "Fix the bug",
                "--plan",
                "Reproduce",
                "--plan",
                "Fix",
                "--acceptance",
                "Tests pass",
            ]
        )
        assert rc == 0
        capsys.readouterr()
        assert main(["--workspace", str(git_workspace), "status", "--json"]) == 0
        status = json.loads(capsys.readouterr().out)
        assert status["status"] == "active"
        assert status["plan_total"] == 2

    def test_checkpoint_updates(self, git_workspace: Path, capsys):
        main(["--workspace", str(git_workspace), "init"])
        main(
            [
                "--workspace",
                str(git_workspace),
                "start",
                "--goal",
                "Task",
                "--plan",
                "Step one",
            ]
        )
        store = CheckpointStore(git_workspace)
        cp = store.load()
        rc = main(
            [
                "--workspace",
                str(git_workspace),
                "checkpoint",
                "--session",
                cp.session_id,
                "--step-done",
                "step-0",
                "--decision",
                "Keep API stable",
                "--record-cmd",
                "pytest -q",
                "1",
                "failed",
                "assertion failed",
            ]
        )
        assert rc == 0
        updated = store.load(cp.session_id)
        assert updated.plan[0].status == "completed"
        assert updated.decisions == ["Keep API stable"]
        assert len(updated.command_outcomes) == 1


class TestHandoverAndResume:
    def test_handover_moves_provider(self, git_workspace: Path, capsys):
        main(["--workspace", str(git_workspace), "init"])
        main(
            [
                "--workspace",
                str(git_workspace),
                "start",
                "--goal",
                "Task",
                "--provider",
                "claude-code",
            ]
        )
        assert (
            main(
                [
                    "--workspace",
                    str(git_workspace),
                    "handover",
                    "--reason",
                    "quota",
                    "--cooldown",
                    "60",
                ]
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "codex" in out.lower() or "Handed over" in out

        assert main(["--workspace", str(git_workspace), "resume"]) == 0

    def test_resume_blocked_when_all_cooling(self, git_workspace: Path):
        main(["--workspace", str(git_workspace), "init", "--local-only"])
        main(
            [
                "--workspace",
                str(git_workspace),
                "start",
                "--goal",
                "Local task",
                "--provider",
                "ollama",
            ]
        )
        main(
            [
                "--workspace",
                str(git_workspace),
                "config",
                "--cooldown",
                "ollama",
                "3600",
            ]
        )
        rc = main(["--workspace", str(git_workspace), "resume"])
        assert rc == 1


class TestDemoEndToEnd:
    def test_run_demo_completes_with_handover(self):
        summary = run_demo(as_json=True)
        assert summary["status"] == "completed"
        assert summary["initial_provider"] == "claude-code"
        assert summary["final_provider"] == "codex"
        assert summary["handovers"] == 1
        assert summary["tests_passed"] is True

    def test_run_demo_local_only_uses_ollama(self):
        summary = run_demo(local_only=True, as_json=True)
        assert summary["initial_provider"] == "ollama"
        assert summary["status"] == "completed"
        assert summary["final_provider"] == "ollama"
        assert summary["handovers"] == 0

    def test_cli_demo_subcommand(self, capsys):
        rc = main(["demo", "--json"])
        assert rc == 0
        summary = json.loads(capsys.readouterr().out)
        assert summary["tests_passed"] is True


class TestDemoPauseOnCooldown:
    def test_local_only_pauses_when_ollama_cooling(self, tmp_path: Path):
        demo_dir = tmp_path / "paused-demo"
        summary_paused = run_demo(
            demo_dir=demo_dir,
            keep=True,
            local_only=True,
            as_json=True,
        )
        assert summary_paused["status"] == "completed"

        router = ProviderRouter(demo_dir)
        router.mark_rate_limited("ollama", cooldown_seconds=3600)
        engine = SessionEngine(demo_dir, router=router)
        checkpoint = engine.start_session(
            goal="Blocked task",
            plan_steps=["Wait"],
            preferred_provider="ollama",
        )
        assert checkpoint.status == "paused"
        assert checkpoint.active_provider is None