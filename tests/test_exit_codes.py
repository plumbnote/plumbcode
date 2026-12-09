"""The suite exit-code convention: 0 ok, 1 negative result, 2 usage/config, 3 runtime, 130 interrupted.

The conftest guard stays active: no real provider CLI is on PATH, and scripted adapters
stand in for providers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from plumbcode import cli
from plumbcode.cli import main
from plumbcode.models import ProjectConfig, ProviderResult
from plumbcode.providers import ProviderAdapter, ProviderRouter


def _base(ws: Path) -> list[str]:
    return ["--no-color", "--workspace", str(ws)]


class _Scripted(ProviderAdapter):
    def __init__(self, result: ProviderResult) -> None:
        super().__init__(None)
        self.name = self.display_name = "claude-code"
        self.result = result

    def check_available(self):
        return True, ""

    def execute(self, checkpoint, workspace_dir):
        return self.result


def _run_with(monkeypatch, ws: Path, result: ProviderResult, *extra: str) -> int:
    adapter = _Scripted(result)
    monkeypatch.setattr(ProviderRouter, "get_adapters", lambda self: {n: adapter for n in self.config.providers})
    assert main(_base(ws) + ["start", "--goal", "g", "--plan", "a"]) == 0
    return main(_base(ws) + ["run", *extra])


# ── 0 ───────────────────────────────────────────────────────────────────────

def test_0_when_verified_completion(tmp_path: Path, monkeypatch):
    assert main(_base(tmp_path) + ["config", "--verify", f'"{sys.executable}" -c pass']) == 0
    assert _run_with(monkeypatch, tmp_path, ProviderResult(provider="claude-code", status="completed")) == 0


# ── 1 ───────────────────────────────────────────────────────────────────────

def test_1_when_completion_is_unverified(tmp_path: Path, monkeypatch):
    assert _run_with(monkeypatch, tmp_path, ProviderResult(provider="claude-code", status="completed")) == 1


def test_1_when_verification_fails(tmp_path: Path, monkeypatch):
    assert main(_base(tmp_path) + ["config", "--verify", f'"{sys.executable}" -c "import sys; sys.exit(1)"']) == 0
    assert _run_with(monkeypatch, tmp_path, ProviderResult(provider="claude-code", status="completed")) == 1


def test_1_when_handover_finds_no_provider(tmp_path: Path, capsys):
    assert main(_base(tmp_path) + ["start", "--goal", "g"]) == 0
    for name in ("codex", "opencode", "ollama"):
        assert main(_base(tmp_path) + ["config", "--disable", name]) == 0
    assert main(_base(tmp_path) + ["handover"]) == 1
    assert "Session paused" in capsys.readouterr().out


# ── 2 ───────────────────────────────────────────────────────────────────────

def test_2_for_bad_flags_and_missing_session(tmp_path: Path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(_base(tmp_path) + ["run", "--no-such-flag"])
    assert exc.value.code == 2
    assert main(_base(tmp_path) + ["status"]) == 2
    err = capsys.readouterr().err
    assert "plumbcode: error:" in err and "Traceback" not in err


def test_2_for_untrusted_repo_config(tmp_path: Path, capsys):
    state = tmp_path / ".plumbcode"
    state.mkdir()
    (state / "config.json").write_text(json.dumps({**ProjectConfig.default().to_dict(), "verify_command": "python -c pass"}), encoding="utf-8")
    assert main(_base(tmp_path) + ["start", "--goal", "g"]) == 0
    assert main(_base(tmp_path) + ["run"]) == 2
    assert "not trusted yet" in capsys.readouterr().err


def test_2_for_corrupt_config(tmp_path: Path, capsys):
    state = tmp_path / ".plumbcode"
    state.mkdir()
    (state / "config.json").write_text("{not json", encoding="utf-8")
    assert main(_base(tmp_path) + ["providers"]) == 2
    assert "Traceback" not in capsys.readouterr().err


# ── 3 ───────────────────────────────────────────────────────────────────────

def test_3_when_no_provider_cli_is_installed(tmp_path: Path, capsys):
    # The guard keeps every real CLI off PATH, so each one is "not found" and the session pauses.
    assert main(_base(tmp_path) + ["start", "--goal", "g"]) == 0
    assert main(_base(tmp_path) + ["run"]) == 3


def test_3_when_the_provider_reports_a_network_failure(tmp_path: Path, monkeypatch):
    result = ProviderResult(provider="claude-code", status="error", summary="Network problem (check connectivity): x")
    assert _run_with(monkeypatch, tmp_path, result) == 3


def test_1_when_the_provider_fails_for_another_reason(tmp_path: Path, monkeypatch):
    assert _run_with(monkeypatch, tmp_path, ProviderResult(provider="claude-code", status="error", summary="x")) == 1


def test_3_for_io_errors_without_a_traceback(tmp_path: Path, capsys, monkeypatch):
    def broken(_args):
        raise PermissionError(13, "Permission denied", str(tmp_path / ".plumbcode"))

    monkeypatch.setattr(cli, "_cmd_history", broken)
    assert main(_base(tmp_path) + ["history"]) == 3
    err = capsys.readouterr().err
    assert "Permission denied" in err and "--debug" in err and "Traceback" not in err


def test_3_for_internal_errors_and_debug_shows_the_traceback(tmp_path: Path, capsys, monkeypatch):
    def bug(_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "_cmd_history", bug)
    assert main(_base(tmp_path) + ["history"]) == 3
    err = capsys.readouterr().err
    assert "internal error: RuntimeError: boom" in err and "Traceback" not in err

    assert main(_base(tmp_path) + ["history", "--debug"]) == 3
    assert "Traceback" in capsys.readouterr().err
    monkeypatch.setenv("PLUMB_DEBUG", "1")
    assert main(_base(tmp_path) + ["history"]) == 3
    assert "Traceback" in capsys.readouterr().err


# ── 130 ─────────────────────────────────────────────────────────────────────

def test_130_for_ctrl_c(tmp_path: Path, capsys, monkeypatch):
    def interrupted(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_cmd_history", interrupted)
    assert main(_base(tmp_path) + ["history"]) == 130


def test_130_when_ctrl_c_reaches_the_provider(tmp_path: Path, monkeypatch):
    # The runner catches Ctrl+C to kill the provider and record it; the exit code must still be 130.
    result = ProviderResult(provider="claude-code", status="interrupted", summary="Provider execution interrupted")
    assert _run_with(monkeypatch, tmp_path, result) == 130


def test_a_timeout_is_not_an_interrupt(tmp_path: Path, monkeypatch):
    result = ProviderResult(provider="claude-code", status="interrupted", summary="Provider execution timed out")
    assert _run_with(monkeypatch, tmp_path, result) == 1
