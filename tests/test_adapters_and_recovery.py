"""Comprehensive 1.0.0 tests for real adapters, quota signals, runner, and failure recovery."""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from plumbcode.checkpoint import CheckpointStore
from plumbcode.engine import SessionEngine
from plumbcode.models import ProjectConfig, ProviderConfig, ProviderResult
from plumbcode.providers import (
    ClaudeCodeAdapter,
    CodexAdapter,
    KimiCodeAdapter,
    OllamaAdapter,
    OpenCodeAdapter,
    ProviderAdapter,
    ProviderRouter,
)
from plumbcode.quota import detect_quota_signal, parse_retry_after
from plumbcode.runner import SubprocessOutcome, run_subprocess


class TestQuotaSignalDetection:
    def test_parse_retry_after_seconds_minutes_hours(self):
        assert parse_retry_after("HTTP 429 Retry-After: 120") == 120
        assert parse_retry_after("Please try again in 15 minutes.") == 900
        assert parse_retry_after("Usage window resets in 2 hours") == 7200
        assert parse_retry_after("wait 45s before retrying") == 45
        assert parse_retry_after("All tests passed") is None

    def test_detects_claude_code_usage_window(self):
        sig = detect_quota_signal(
            "claude-code",
            "Error: Claude usage limit reached. Try again in 30 minutes.",
            exit_code=1,
        )
        assert sig.detected is True
        assert sig.retry_after_seconds == 1800

    def test_detects_codex_429_and_retry_after(self):
        sig = detect_quota_signal("codex", "HTTP 429 Too Many Requests (Retry-After: 60)", exit_code=1)
        assert sig.detected is True
        assert sig.retry_after_seconds == 60

    def test_detects_kimi_code_quota(self):
        sig = detect_quota_signal("kimi-code", "Kimi Code quota limit exceeded", exit_code=1)
        assert sig.detected is True

    def test_detects_opencode_openrouter_rate_limit(self):
        sig = detect_quota_signal(
            "opencode",
            "Rate limit exceeded: free-models-per-min",
            exit_code=1,
        )
        assert sig.detected is True

    def test_ollama_normal_error_not_quota_but_oom_is(self):
        normal = detect_quota_signal("ollama", "model not found", exit_code=1)
        assert normal.detected is False
        oom = detect_quota_signal("ollama", "CUDA out of memory", exit_code=1)
        assert oom.detected is True

    def test_no_false_positive_on_normal_output(self):
        sig = detect_quota_signal("claude-code", "3 passed in 0.04s", exit_code=0)
        assert sig.detected is False


class TestSubprocessRunner:
    def test_run_subprocess_success(self, tmp_path: Path):
        out = run_subprocess([sys.executable, "-c", "print('hello-plumbcode')"], cwd=tmp_path)
        assert out.exit_code == 0
        assert "hello-plumbcode" in out.stdout
        assert out.timed_out is False
        assert out.interrupted is False

    def test_run_subprocess_missing_binary(self, tmp_path: Path):
        out = run_subprocess(["definitely-missing-plumbcode-bin-xyz"], cwd=tmp_path)
        assert out.exit_code == 127
        assert "Command not found" in out.stderr

    def test_run_subprocess_timeout(self, tmp_path: Path):
        out = run_subprocess(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            cwd=tmp_path,
            timeout_seconds=1,
        )
        assert out.timed_out is True
        assert out.exit_code is None


class TestRealAdaptersMockedExecution:
    @pytest.mark.parametrize(
        "adapter_cls,expected_bin",
        [
            (ClaudeCodeAdapter, "claude"),
            (CodexAdapter, "codex"),
            (KimiCodeAdapter, "kimi"),
            (OpenCodeAdapter, "opencode"),
        ],
    )
    def test_cli_adapter_builds_command_and_completes(
        self, tmp_path: Path, adapter_cls: type[ProviderAdapter], expected_bin: str
    ):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Fix bug", plan_steps=["Write test", "Fix code"])
        adapter = adapter_cls()

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(
                command=[expected_bin],
                exit_code=0,
                stdout="done",
            )
            res = adapter.execute(cp, tmp_path)
            assert res.status == "completed"
            called_cmd = mock_run.call_args.kwargs["command"]
            assert called_cmd[0] == expected_bin

    def test_adapter_detects_quota_limit_from_subprocess(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Fix bug", plan_steps=["step 1"])
        adapter = OpenCodeAdapter()

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(
                command=["opencode", "run", "..."],
                exit_code=1,
                stderr="Rate limit exceeded: free-models-per-min. Retry-After: 180",
            )
            res = adapter.execute(cp, tmp_path)
            assert res.status == "quota_limited"
            assert res.cooldown_seconds == 180

    def test_adapter_marks_timeout_as_interrupted(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Long task", plan_steps=["step 1"])
        adapter = CodexAdapter()

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(
                command=["codex", "exec", "..."],
                exit_code=None,
                timed_out=True,
                stderr="Timed out after 300s",
            )
            res = adapter.execute(cp, tmp_path)
            assert res.status == "interrupted"
            assert res.command_outcomes[0].status == "interrupted"

    def test_ollama_adapter_command_includes_model(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Local fix", plan_steps=["step 1"])
        cfg = ProviderConfig(name="ollama", display_name="Ollama", local=True, command="ollama", model="qwen2.5-coder:7b")
        adapter = OllamaAdapter(cfg)

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(command=["ollama"], exit_code=0, stdout="ok")
            res = adapter.execute(cp, tmp_path)
            assert res.status == "completed"
            cmd = mock_run.call_args.kwargs["command"]
            assert cmd[:3] == ["ollama", "run", "qwen2.5-coder:7b"]


class TestAtomicCheckpointsAndRecovery:
    def test_atomic_save_leaves_no_tmp_files(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Atomic test", plan_steps=["s1"])
        saved_path = store.save(cp)
        assert saved_path.exists()
        assert not saved_path.with_suffix(".json.tmp").exists()
        assert not store.latest_file.with_suffix(".txt.tmp").exists()
        data = json.loads(saved_path.read_text(encoding="utf-8"))
        assert data["goal"] == "Atomic test"

    def test_interrupted_execution_pauses_and_flags_verification_on_resume(self, tmp_path: Path):
        class InterruptingAdapter(ProviderAdapter):
            name = "claude-code"
            display_name = "Claude Code"
            is_local = False

            def execute(self, checkpoint, workspace_dir):
                return self._outcome_to_result(
                    SubprocessOutcome(
                        command=["claude", "-p", "..."],
                        exit_code=None,
                        timed_out=True,
                        stderr="Timed out",
                    )
                )

        engine = SessionEngine(tmp_path)
        cp = engine.start_session(goal="Recoverable task", plan_steps=["Run migration"])
        final_cp, _ = engine.run_with_handover(cp, {"claude-code": InterruptingAdapter()})

        assert final_cp.status == "paused"
        assert engine.store.has_interrupted_commands(final_cp) is True

        resumed_cp, provider, brief = engine.resume_session(final_cp.session_id)
        assert provider is not None
        assert "Verification Required" in brief
        assert resumed_cp.status == "active"

    def test_multi_hop_handover_across_four_providers(self, tmp_path: Path):
        class LimitedAdapter(ProviderAdapter):
            def __init__(self, name: str):
                super().__init__()
                self.name = name
                self.display_name = name

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(
                    provider=self.name,
                    status="quota_limited",
                    summary=f"{self.name} quota exhausted",
                    cooldown_seconds=600,
                )

        class CompletingAdapter(ProviderAdapter):
            name = "opencode"
            display_name = "OpenCode"

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(
                    provider=self.name,
                    status="completed",
                    summary="OpenCode completed the task",
                )

        router = ProviderRouter(tmp_path, config=ProjectConfig.default())
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(goal="Multi-hop task", plan_steps=["Finish work"])
        adapters = {
            "claude-code": LimitedAdapter("claude-code"),
            "codex": LimitedAdapter("codex"),
            "kimi-code": LimitedAdapter("kimi-code"),
            "opencode": CompletingAdapter(),
        }
        final_cp, _ = engine.run_with_handover(cp, adapters, max_handovers=5)
        assert final_cp.status == "completed"
        assert final_cp.active_provider == "opencode"
        assert len(final_cp.handover_history) == 3
        assert [h.from_provider for h in final_cp.handover_history] == [
            "claude-code",
            "codex",
            "kimi-code",
        ]
        # Verify cooldowns persisted for all 3 limited providers
        now = datetime.datetime.now(datetime.timezone.utc)
        for name in ("claude-code", "codex", "kimi-code"):
            cooling, remaining = router.is_cooling_down(name, now=now)
            assert cooling is True
            assert remaining > 0


class TestWindowsShimAndEligibilityGuards:
    def test_adapter_sends_multiline_brief_via_stdin_and_file(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Multiline\ngoal", plan_steps=["Step 1", "Step 2"])
        adapter = ClaudeCodeAdapter()

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(command=["claude"], exit_code=0, stdout="ok")
            res = adapter.execute(cp, tmp_path)
            assert res.status == "completed"
            kwargs = mock_run.call_args.kwargs
            # Argv instruction is single-line (safe for Windows .cmd shims)
            assert all("\n" not in arg for arg in kwargs["command"])
            # Full handover brief is delivered via stdin and saved to .plumbcode/handover_brief.md
            assert "PlumbCode Handover Brief" in kwargs["stdin_text"]
            assert (tmp_path / ".plumbcode" / "handover_brief.md").exists()

    def test_run_with_handover_rechecks_local_only_and_cooldown(self, tmp_path: Path):
        cfg = ProjectConfig.default()
        cfg.local_only = True
        router = ProviderRouter(tmp_path, config=cfg)
        router.mark_rate_limited("ollama", cooldown_seconds=3600)
        engine = SessionEngine(tmp_path, router=router)

        cp = engine.store.create(
            goal="Guarded run",
            plan_steps=["Step 1"],
            active_provider="claude-code",
        )
        engine.store.save(cp)

        final_cp, _ = engine.run_with_handover(cp, router.get_adapters())
        assert final_cp.status == "paused"
        assert "ineligible" in (final_cp.pause_reason or "").lower()
