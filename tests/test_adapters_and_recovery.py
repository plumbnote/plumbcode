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
        cfg = ProviderConfig(name="ollama", display_name="Ollama", command="ollama", model="qwen2.5-coder:7b")
        adapter = OllamaAdapter(cfg)

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(command=["ollama"], exit_code=0, stdout="ok")
            res = adapter.execute(cp, tmp_path)
            assert res.status == "paused_for_review"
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

            def check_available(self):
                return True, ""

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

            def check_available(self):
                return True, ""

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

            def check_available(self):
                return True, ""

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(
                    provider=self.name,
                    status="completed",
                    summary="OpenCode completed the task",
                )

        config = ProjectConfig.default()
        config.allow_auto_approve = True  # kimi-code is only routed to automatically with this opt-in
        router = ProviderRouter(tmp_path, config=config)
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(goal="Multi-hop task", plan_steps=["Finish work"])
        adapters = {
            "claude-code": LimitedAdapter("claude-code"),
            "codex": LimitedAdapter("codex"),
            "kimi-code": LimitedAdapter("kimi-code"),
            "opencode": CompletingAdapter(),
        }
        final_cp, _ = engine.run_with_handover(cp, adapters, max_handovers=5)
        assert final_cp.status == "unverified"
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


class TestReviewerBlockerRegressions:
    def test_exit_zero_mentioning_rate_limit_is_not_quota_limited(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Add login rate limiting", plan_steps=["Implement middleware"])
        adapter = ClaudeCodeAdapter()

        with patch("plumbcode.providers.run_subprocess") as mock_run:
            mock_run.return_value = SubprocessOutcome(
                command=["claude", "-p", "..."],
                exit_code=0,
                stdout="Done. Added a rate limit to the login endpoint; all tests pass.",
            )
            res = adapter.execute(cp, tmp_path)
            assert res.status == "completed"
            assert res.cooldown_seconds is None

    def test_kimi_adapter_uses_prompt_flag(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(goal="Fix parser", plan_steps=["Step 1"])
        adapter = KimiCodeAdapter()
        cmd = adapter.build_command("Continue session", cp, tmp_path)
        assert cmd == ["kimi", "--print", "--prompt", "Continue session"]

    def test_missing_first_cli_skips_to_next_provider_without_cooldown(self, tmp_path: Path):
        class MissingCLIAdapter(ProviderAdapter):
            name = "claude-code"
            display_name = "Claude Code"

            def check_available(self):
                return False, "CLI 'claude' not found on PATH"

            def execute(self, checkpoint, workspace_dir):
                raise AssertionError("Unavailable adapter must not be executed")

        class WorkingSecondAdapter(ProviderAdapter):
            name = "codex"
            display_name = "Codex"

            def check_available(self):
                return True, ""

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(provider="codex", status="completed", summary="Codex finished")

        router = ProviderRouter(tmp_path, config=ProjectConfig.default())
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(goal="Skip missing CLI", plan_steps=["Finish"])
        final_cp, _ = engine.run_with_handover(
            cp,
            {"claude-code": MissingCLIAdapter(), "codex": WorkingSecondAdapter()},
        )
        assert final_cp.status == "unverified"
        assert final_cp.active_provider == "codex"
        assert router.is_cooling_down("claude-code")[0] is False
        assert len(final_cp.handover_history) == 1
        assert final_cp.handover_history[0].cooldown_seconds == 0

    def test_ollama_exit_zero_pauses_for_review_without_completing_plan(self, tmp_path: Path):
        cfg = ProjectConfig.default()
        cfg.local_only = True
        cfg.provider_order = ["ollama"]
        router = ProviderRouter(tmp_path, config=cfg)
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(goal="Local advisory run", plan_steps=["Edit src/app.py"])

        adapter = OllamaAdapter(cfg.providers["ollama"])
        with (
            patch.object(adapter, "check_available", return_value=(True, "")),
            patch("plumbcode.providers.run_subprocess") as mock_run,
        ):
            mock_run.return_value = SubprocessOutcome(
                command=["ollama", "run", "qwen2.5-coder:14b", "..."],
                exit_code=0,
                stdout="Suggested patch: update line 10",
            )
            final_cp, _ = engine.run_with_handover(cp, {"ollama": adapter})

        assert final_cp.status == "paused"
        assert "advisory" in (final_cp.pause_reason or "").lower()
        assert final_cp.plan[0].status == "pending"

    def test_unmocked_two_provider_handover_with_utf8_stdin_and_stdout(self, tmp_path: Path):
        import os

        bin_dir = tmp_path / "fake_bins"
        bin_dir.mkdir()
        first_py = bin_dir / "first_cli.py"
        second_py = bin_dir / "second_cli.py"
        marker = tmp_path / "second_received.txt"

        first_py.write_text(
            "import sys\n"
            "sys.stdin.read()\n"
            "sys.stderr.write('Rate limit exceeded: try again in 5 minutes\\n')\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        second_py.write_text(
            "import sys, pathlib\n"
            "data = sys.stdin.read()\n"
            f"pathlib.Path({str(marker)!r}).write_text(data, encoding='utf-8')\n"
            "sys.stdout.write('✓ Fixed parser → all checks passed — café\\n')\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )

        if os.name == "nt":
            first_cmd = bin_dir / "fake-claude.cmd"
            second_cmd = bin_dir / "fake-codex.cmd"
            first_cmd.write_text(f'@echo off\r\n"{sys.executable}" "{first_py}" %*\r\n', encoding="utf-8")
            second_cmd.write_text(f'@echo off\r\n"{sys.executable}" "{second_py}" %*\r\n', encoding="utf-8")
        else:
            first_cmd = bin_dir / "fake-claude"
            second_cmd = bin_dir / "fake-codex"
            first_cmd.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{first_py}" "$@"\n', encoding="utf-8")
            second_cmd.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{second_py}" "$@"\n', encoding="utf-8")
            first_cmd.chmod(0o755)
            second_cmd.chmod(0o755)

        cfg = ProjectConfig.default()
        cfg.provider_order = ["claude-code", "codex"]
        cfg.providers["claude-code"].command = str(first_cmd)
        cfg.providers["codex"].command = str(second_cmd)
        router = ProviderRouter(tmp_path, config=cfg)
        engine = SessionEngine(tmp_path, router=router)

        cp = engine.start_session(goal="Handle UTF-8 handover", plan_steps=["Finish fix"])
        final_cp, _ = engine.run_with_handover(cp, router.get_adapters())

        assert final_cp.status == "unverified"
        assert final_cp.active_provider == "codex"
        assert len(final_cp.handover_history) == 1
        assert final_cp.handover_history[0].cooldown_seconds == 300
        # Verify UTF-8 brief containing '→' arrived intact at the second provider
        received = marker.read_text(encoding="utf-8")
        assert "→" in received
        # Verify UTF-8 stdout was captured without UnicodeDecodeError
        assert "✓ Fixed parser → all checks passed — café" in final_cp.command_outcomes[-1].stdout_tail

    def test_timeout_kills_grandchild_process_tree(self, tmp_path: Path):
        import time

        sentinel = tmp_path / "grandchild_wrote.txt"
        grandchild_code = (
            "import time, pathlib; "
            "time.sleep(2.5); "
            f"pathlib.Path({str(sentinel)!r}).write_text('survived', encoding='utf-8')"
        )
        parent_code = (
            "import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {grandchild_code!r}]); "
            "time.sleep(10)"
        )

        start = time.monotonic()
        outcome = run_subprocess([sys.executable, "-c", parent_code], cwd=tmp_path, timeout_seconds=1)
        elapsed = time.monotonic() - start

        assert outcome.timed_out is True
        assert elapsed < 5.0
        time.sleep(3.0)
        assert not sentinel.exists(), "Grandchild process survived timeout and wrote to workspace"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object behaviour")
    def test_timeout_kills_orphaned_grandchild_on_windows(self, tmp_path: Path):
        """Issue #2: a grandchild whose parent already exited is invisible to `taskkill /T`."""
        import time

        sentinel = tmp_path / "orphan_wrote.txt"
        orphan_code = (
            "import time, pathlib; time.sleep(3); "
            f"pathlib.Path({str(sentinel)!r}).write_text('survived', encoding='utf-8')"
        )
        middle_code = (
            "import subprocess, sys; "
            f"subprocess.Popen([sys.executable, '-c', {orphan_code!r}], "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"
        )
        parent_code = (
            "import subprocess, sys, time; "
            f"subprocess.run([sys.executable, '-c', {middle_code!r}]); "
            "time.sleep(30)"
        )
        outcome = run_subprocess([sys.executable, "-c", parent_code], cwd=tmp_path, timeout_seconds=1)
        assert outcome.timed_out is True
        time.sleep(4.0)
        assert not sentinel.exists(), "Orphaned grandchild survived the timeout"
