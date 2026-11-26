"""Milestone B: Multi-provider free-tier quota-failover matrix, streaming progress & resume replay tests."""

from __future__ import annotations

import datetime
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from plumbcode.checkpoint import CheckpointStore
from plumbcode.cli import main
from plumbcode.engine import SessionEngine
from plumbcode.models import CommandOutcome, ProjectConfig, ProviderConfig, ProviderResult
from plumbcode.plumbcenter import load_plumbcenter_providers, recommend_plumbcode_config
from plumbcode.providers import OllamaAdapter, ProviderAdapter, ProviderRouter
from plumbcode.quota import detect_quota_signal
from plumbcode.runner import SubprocessOutcome
from plumbcode.ui import render_handover_replay, render_streaming_event

FREE_TIER_MATRIX = [
    (
        "openai-free",
        "codex",
        "HTTP 429 insufficient_quota: OpenAI free tier daily limit reached. Retry-After: 120",
        120,
    ),
    (
        "groq-free",
        "opencode",
        "Error 429 rate_limit_exceeded: tokens per minute (TPM) exceeded. Try again in 45s",
        45,
    ),
    (
        "gemini-free",
        "opencode",
        "429 RESOURCE_EXHAUSTED: quota exceeded for quota metric. Try again in 2 minutes",
        120,
    ),
    (
        "zai-free",
        "opencode",
        'Z.ai error code: "1302" concurrency limit exceeded. Wait 60s before retrying',
        60,
    ),
    (
        "openrouter-free",
        "opencode",
        "Rate limit exceeded: free-models-per-min. Retry-After: 90",
        90,
    ),
]


class TestFiveProviderFreeTierQuotaMatrix:
    @pytest.mark.parametrize("tier_id,provider,stderr_msg,expected_retry", FREE_TIER_MATRIX)
    def test_quota_signal_and_retry_after_detected(
        self, tier_id: str, provider: str, stderr_msg: str, expected_retry: int
    ):
        sig = detect_quota_signal(provider, stderr_msg, exit_code=1)
        assert sig.detected is True, f"{tier_id} was not detected as quota_limited"
        assert sig.retry_after_seconds == expected_retry

        # Exit 0 must never false-positive even with identical text
        ok_sig = detect_quota_signal(provider, stderr_msg, exit_code=0)
        assert ok_sig.detected is False

    def test_full_five_tier_failover_chain_with_streaming_events(self, tmp_path: Path):
        """Simulate all 5 free-tier providers hitting quota limits in sequence until fallback succeeds."""
        cfg = ProjectConfig(
            provider_order=[
                "openai-free",
                "groq-free",
                "gemini-free",
                "zai-free",
                "openrouter-free",
                "ollama",
            ],
            providers={
                "openai-free": ProviderConfig(name="openai-free", display_name="OpenAI Free", command="codex"),
                "groq-free": ProviderConfig(name="groq-free", display_name="Groq Free", command="opencode"),
                "gemini-free": ProviderConfig(name="gemini-free", display_name="Google Gemini Free", command="opencode"),
                "zai-free": ProviderConfig(name="zai-free", display_name="Z.ai Free", command="opencode"),
                "openrouter-free": ProviderConfig(name="openrouter-free", display_name="OpenRouter Free", command="opencode"),
                "ollama": ProviderConfig(name="ollama", display_name="Ollama", local=True, command="ollama", model="qwen2.5-coder:14b"),
            },
        )
        router = ProviderRouter(tmp_path, config=cfg)
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(
            goal="Verify 5-tier free API failover chain",
            plan_steps=["Run tests", "Apply fix"],
        )

        class QuotaFailAdapter(ProviderAdapter):
            def __init__(self, name: str, err: str, retry: int) -> None:
                super().__init__()
                self.name = name
                self.display_name = name
                self._err = err
                self._retry = retry

            def check_available(self):
                return True, ""

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(
                    provider=self.name,
                    status="quota_limited",
                    summary=self._err,
                    cooldown_seconds=self._retry,
                )

        adapters: dict[str, ProviderAdapter] = {
            tier_id: QuotaFailAdapter(tier_id, msg, retry)
            for tier_id, _, msg, retry in FREE_TIER_MATRIX
        }
        ollama = OllamaAdapter(cfg.providers["ollama"])
        adapters["ollama"] = ollama

        streamed: list[str] = []
        with (
            patch.object(ollama, "check_available", return_value=(True, "")),
            patch("plumbcode.providers.run_subprocess") as mock_run,
        ):
            mock_run.return_value = SubprocessOutcome(
                command=["ollama", "run", "qwen2.5-coder:14b", "..."],
                exit_code=0,
                stdout="Advisory local patch ready",
            )
            final_cp, event_log = engine.run_with_handover(
                cp,
                adapters,
                max_handovers=6,
                on_event=lambda ev: streamed.append(render_streaming_event(ev, use_color=False)),
            )

        # All 5 cloud free tiers handed off and fell back to local Ollama advisory pause
        assert final_cp.status == "paused"
        assert final_cp.active_provider == "ollama"
        assert len(final_cp.handover_history) == 5
        assert [h.from_provider for h in final_cp.handover_history] == [
            "openai-free",
            "groq-free",
            "gemini-free",
            "zai-free",
            "openrouter-free",
        ]
        # Verify cooldowns persisted for every limited free-tier provider
        now = datetime.datetime.now(datetime.timezone.utc)
        for tier_id, _, _, expected_retry in FREE_TIER_MATRIX:
            cooling, remaining = router.is_cooling_down(tier_id, now=now)
            assert cooling is True
            assert 0 < remaining <= expected_retry

        # Verify streaming progress lines were emitted for starts and handovers
        joined_stream = "\n".join(streamed)
        assert "openai-free" in joined_stream
        assert "openrouter-free" in joined_stream
        assert "Handover" in joined_stream

        # Verify cooldown expiry restores eligibility
        future = now + datetime.timedelta(seconds=300)
        recovered = router.select_next(now=future)
        assert recovered is not None
        assert recovered.name == "openai-free"

    def test_plumbcenter_base_url_rejects_query_strings(self, tmp_path: Path):
        pfile = tmp_path / "providers.json"
        pfile.write_text(
            json.dumps(
                {
                    "providers": {
                        "gemini": {
                            "enabled": True,
                            "base_url": "https://generativelanguage.googleapis.com/v1beta?key=leaked",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        loaded = load_plumbcenter_providers(pfile)
        assert "gemini" in loaded
        assert "base_url" not in loaded["gemini"]


class TestStreamingAndInteractiveResumeReplay:
    def test_handover_replay_renders_decisions_diff_and_interrupted_warning(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        cp = store.create(
            goal="Fix CSV EOF bug",
            plan_steps=["Reproduce bug", "Fix parser"],
            active_provider="codex",
            next_action="Inspect src/csv_reader.py",
        )
        cp.decisions.append("Keep public parse_csv signature")
        cp.workspace.diff_stat = "tests/test_csv.py | 6 ++++++"
        cp.command_outcomes.append(
            CommandOutcome(
                command="pytest -q tests/test_csv.py",
                exit_code=None,
                status="interrupted",
                summary="Timed out",
            )
        )
        rendered = render_handover_replay(cp, use_color=False)
        assert "Handover replay" in rendered
        assert "Keep public parse_csv signature" in rendered
        assert "Verification required before retrying" in rendered
        assert "Inspect src/csv_reader.py" in rendered

    def test_cli_resume_replay_and_interactive_session_picker(
        self, tmp_path: Path, monkeypatch, capsys
    ):
        ws = tmp_path / "repo"
        ws.mkdir()
        main(["--workspace", str(ws), "init"])
        main(["--workspace", str(ws), "start", "--goal", "First session", "--plan", "Step 1"])
        main(["--workspace", str(ws), "handover", "--reason", "quota exhausted", "--cooldown", "60"])
        capsys.readouterr()

        rc = main(["--workspace", str(ws), "--no-color", "resume", "--replay"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Handover replay" in out
        assert "Resumed with provider codex" in out

        # Interactive resume with mocked input selecting default provider
        answers = iter([""])
        monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
        rc2 = main(["--workspace", str(ws), "--no-color", "resume", "--interactive"])
        assert rc2 == 0
        out2 = capsys.readouterr().out
        assert "Handover replay" in out2
        assert "Resumed with provider codex" in out2

    def test_cli_run_stream_emits_progress_lines(self, tmp_path: Path, monkeypatch, capsys):
        class FastAdapter(ProviderAdapter):
            def __init__(self, name: str) -> None:
                super().__init__()
                self.name = name
                self.display_name = name

            def check_available(self):
                return True, ""

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(provider=self.name, status="completed", summary="Done")

        monkeypatch.setattr(
            ProviderRouter,
            "get_adapters",
            lambda self: {name: FastAdapter(name) for name in self.config.providers},
        )
        ws = tmp_path / "repo"
        ws.mkdir()
        main(["--workspace", str(ws), "init"])
        main(["--workspace", str(ws), "start", "--goal", "Streamed run", "--plan", "Do work"])
        capsys.readouterr()

        rc = main(["--workspace", str(ws), "--no-color", "run", "--stream"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "running" in out
        assert "claude-code" in out
        assert "COMPLETED" in out
