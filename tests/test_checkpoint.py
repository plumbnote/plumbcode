"""Tests for PlumbCode checkpoint store and related functionality."""

from __future__ import annotations

from pathlib import Path
import tempfile

import pytest

from plumbcode.checkpoint import CheckpointStore
from plumbcode.models import (
    Checkpoint,
    CommandOutcome,
    HandoverEvent,
    PlanStep,
    WorkspaceSnapshot,
)


# ── Dataclass serialization tests ─────────────────────────────────────────


class TestPlanStepSerialization:
    def test_round_trip(self):
        step = PlanStep(id="s1", description="Do thing", status="completed")
        data = step.to_dict()
        restored = PlanStep.from_dict(data)
        assert restored.id == step.id
        assert restored.description == step.description
        assert restored.status == step.status


class TestCommandOutcomeSerialization:
    def test_round_trip(self):
        outcome = CommandOutcome(
            command="pytest -q",
            exit_code=0,
            status="passed",
            summary="all passed",
            stdout_tail="ok",
            stderr_tail="",
            timestamp="2024-01-01T00:00:00Z",
        )
        data = outcome.to_dict()
        restored = CommandOutcome.from_dict(data)
        assert restored.command == outcome.command
        assert restored.exit_code == outcome.exit_code
        assert restored.status == outcome.status
        assert restored.summary == outcome.summary


class TestWorkspaceSnapshotSerialization:
    def test_round_trip(self):
        snap = WorkspaceSnapshot(
            branch="main",
            changed_files=["a.py", "b.py"],
            untracked_files=["c.py"],
            diff_stat="10 changed",
            diff_excerpt="+1\n-2",
            captured_at="now",
        )
        data = snap.to_dict()
        restored = WorkspaceSnapshot.from_dict(data)
        assert restored.branch == snap.branch
        assert restored.changed_files == snap.changed_files
        assert restored.diff_stat == snap.diff_stat


class TestHandoverEventSerialization:
    def test_round_trip(self):
        event = HandoverEvent(
            timestamp="2024-01-01T00:00:00Z",
            from_provider="claude-code",
            to_provider="codex",
            reason="quota",
            cooldown_seconds=900,
        )
        data = event.to_dict()
        restored = HandoverEvent.from_dict(data)
        assert restored.from_provider == event.from_provider
        assert restored.to_provider == event.to_provider
        assert restored.cooldown_seconds == event.cooldown_seconds


class TestCheckpointSerialization:
    def test_round_trip(self):
        ckpt = Checkpoint(
            session_id="s1",
            goal="test goal",
            acceptance_criteria=["c1"],
            plan=[PlanStep(id="p1", description="d1", status="pending")],
            workspace=WorkspaceSnapshot(branch="main"),
            command_outcomes=[
                CommandOutcome(command="cmd", exit_code=0, status="passed")
            ],
            decisions=["decide X"],
            open_questions=["why?"],
            next_action="do Y",
            active_provider="claude-code",
            status="active",
            pause_reason=None,
            handover_history=[
                HandoverEvent(
                    timestamp="t",
                    from_provider="claude-code",
                    to_provider="codex",
                    reason="quota",
                )
            ],
            created_at="2024-01-01",
            updated_at="2024-01-02",
        )
        data = ckpt.to_dict()
        restored = Checkpoint.from_dict(data)
        assert restored.session_id == ckpt.session_id
        assert restored.goal == ckpt.goal
        assert restored.acceptance_criteria == ckpt.acceptance_criteria
        assert restored.plan[0].id == ckpt.plan[0].id
        assert restored.command_outcomes[0].command == ckpt.command_outcomes[0].command
        assert restored.decisions == ckpt.decisions
        assert restored.open_questions == ckpt.open_questions
        assert restored.handover_history[0].reason == ckpt.handover_history[0].reason


# ── CheckpointStore tests ──────────────────────────────────────────────────


class TestCheckpointStoreCreateSaveLoad:
    def test_create_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(
                goal="Test goal",
                plan_steps=["step one", "step two"],
                acceptance_criteria=["criterion one"],
                active_provider="claude-code",
                next_action="do something",
            )
            assert ckpt.session_id is not None
            assert ckpt.goal == "Test goal"
            assert len(ckpt.plan) == 2
            assert ckpt.plan[0].description == "step one"
            assert ckpt.acceptance_criteria == ["criterion one"]

            path = store.save(ckpt)
            assert Path(path).exists()

            loaded = store.load(ckpt.session_id)
            assert loaded.session_id == ckpt.session_id
            assert loaded.goal == ckpt.goal
            assert loaded.plan[0].description == "step one"
            assert loaded.acceptance_criteria == ["criterion one"]

    def test_load_without_session_id_reads_latest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt1 = store.create(goal="g1", plan_steps=["a"])
            store.save(ckpt1)
            ckpt2 = store.create(goal="g2", plan_steps=["b"])
            store.save(ckpt2)

            latest = store.load()
            assert latest.session_id == ckpt2.session_id

    def test_list_sessions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            assert store.list_sessions() == []

            ckpt1 = store.create(goal="g1", plan_steps=["a"])
            store.save(ckpt1)
            ckpt2 = store.create(goal="g2", plan_steps=["b"])
            store.save(ckpt2)

            sessions = store.list_sessions()
            assert len(sessions) == 2

    def test_load_nonexistent_raises(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            with pytest.raises(FileNotFoundError):
                store.load("nonexistent-session")


class TestCheckpointStoreUpdateStep:
    def test_update_step_changes_status(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=["s1", "s2"])
            store.save(ckpt)

            store.update_step(ckpt, "step-0", "completed")
            loaded = store.load(ckpt.session_id)
            assert loaded.plan[0].status == "completed"
            assert loaded.plan[1].status == "pending"


class TestCheckpointStoreRecordCommand:
    def test_record_command_appends(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=["s1"])
            store.save(ckpt)

            outcome = CommandOutcome(command="pytest", exit_code=0, status="passed")
            store.record_command(ckpt, outcome)
            loaded = store.load(ckpt.session_id)
            assert len(loaded.command_outcomes) == 1
            assert loaded.command_outcomes[0].status == "passed"


class TestCheckpointStoreFirstUnfinishedStep:
    def test_first_unfinished_step(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=["s1", "s2", "s3"])
            store.update_step(ckpt, "step-0", "completed")
            store.update_step(ckpt, "step-1", "in_progress")

            step = store.first_unfinished_step(ckpt)
            assert step is not None
            assert step.id == "step-1"
            assert step.status == "in_progress"

            store.update_step(ckpt, "step-1", "completed")
            step = store.first_unfinished_step(ckpt)
            assert step is not None
            assert step.id == "step-2"
            assert step.status == "pending"

    def test_all_completed_returns_none(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=["s1"])
            store.update_step(ckpt, "step-0", "completed")
            step = store.first_unfinished_step(ckpt)
            assert step is None


class TestCheckpointStoreHasInterruptedCommands:
    def test_true_when_interrupted(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=[])
            ckpt.command_outcomes.append(
                CommandOutcome(command="cmd", exit_code=1, status="interrupted")
            )
            assert store.has_interrupted_commands(ckpt)

    def test_false_when_none(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=[])
            ckpt.command_outcomes.append(
                CommandOutcome(command="cmd", exit_code=0, status="passed")
            )
            assert not store.has_interrupted_commands(ckpt)


class TestCheckpointStoreRenderHandoverBrief:
    def test_render_contains_sections(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            store = CheckpointStore(workspace)
            ckpt = store.create(
                goal="Fix parser",
                plan_steps=["step one"],
                acceptance_criteria=["crit1"],
                active_provider="claude-code",
                next_action="edit parser.py",
            )
            ckpt.command_outcomes.append(
                CommandOutcome(
                    command="pytest",
                    exit_code=1,
                    status="interrupted",
                    summary="failed",
                )
            )
            ckpt.decisions.append("decide X")
            ckpt.open_questions.append("why Y")

            brief = store.render_handover_brief(ckpt)
            assert "# PlumbCode Handover Brief" in brief
            assert "Goal" in brief
            assert "Fix parser" in brief
            assert "Next Action" in brief
            assert "pytest" in brief
            assert "interrupted" in brief.lower()
            assert "verification" in brief.lower()

    def test_evidence_hides_interpreter_path_and_indents_output(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        ckpt = store.create(goal="g", plan_steps=["s1"])
        ckpt.command_outcomes.append(
            CommandOutcome(
                command=r'"C:\Users\someone\venv\Scripts\python.exe" -m unittest -q',
                exit_code=1,
                status="failed",
                stderr_tail="Traceback (most recent call last):\nAssertionError: 1 != 2\n",
            )
        )
        brief = store.render_handover_brief(ckpt)
        assert "- `python.exe -m unittest -q` → failed" in brief
        assert "someone" not in brief
        assert "  stderr:\n    Traceback (most recent call last):\n    AssertionError: 1 != 2" in brief

    def test_verify_tail_starts_on_a_whole_line(self):
        from plumbcode.engine import _tail

        assert _tail("short") == "short"
        assert _tail("x" * 600 + "\nlast line\n") == "last line\n"
        assert _tail("y" * 600) == "y" * 500


class TestCheckpointStoreRefreshWorkspace:
    def test_refresh_workspace_in_git_repo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            # Not a git repo
            store = CheckpointStore(workspace)
            ckpt = store.create(goal="g", plan_steps=["s1"])
            updated = store.refresh_workspace(ckpt)
            assert updated.workspace.branch == ""


def test_snapshot_handles_non_ascii_diff(tmp_path: Path) -> None:
    import subprocess

    from plumbcode.git_utils import capture_workspace_snapshot

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=True)

    git("init")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    target = tmp_path / "notes.txt"
    target.write_text("start\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "init")
    target.write_text("start\nκαλημέρα — 日本語 ✓\n", encoding="utf-8")

    snapshot = capture_workspace_snapshot(tmp_path)
    assert "notes.txt" in snapshot.changed_files
    assert "日本語" in snapshot.diff_excerpt
