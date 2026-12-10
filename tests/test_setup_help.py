"""Pass 2: say which provider CLIs were looked for and how to install one; honest `providers` badges.

The conftest guard filters PATH, so no provider CLI is ever found here, and nothing is launched.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from plumbcode.cli import main
from plumbcode.doctor import run_doctor
from plumbcode.models import ProjectConfig
from plumbcode.providers import CodexAdapter, ProviderRouter, setup_help


def _base(ws: Path) -> list[str]:
    return ["--no-color", "--workspace", str(ws)]


def _repo(tmp_path: Path) -> Path:
    ws = tmp_path / "repo"
    ws.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    return ws


def test_setup_help_lists_the_clis_a_run_would_try(tmp_path):
    text = setup_help(ProviderRouter(tmp_path))
    for cli_name, hint in (
        ("`claude`", "npm install -g @anthropic-ai/claude-code"),
        ("`codex`", "npm install -g @openai/codex"),
        ("`opencode`", "npm install -g opencode-ai"),
        ("`ollama`", "https://ollama.com/download"),
    ):
        assert cli_name in text and hint in text
    assert "`kimi`" not in text  # manual only: never picked by a run, so not suggested
    assert "plumbcode doctor" in text and "plumbcode demo" in text


def test_setup_help_lists_kimi_when_auto_approve_is_allowed(tmp_path):
    config = ProjectConfig.default()
    config.allow_auto_approve = True
    assert "`kimi`" in setup_help(ProviderRouter(tmp_path, config=config))


def test_setup_help_is_empty_when_a_provider_is_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(CodexAdapter, "check_available", lambda self: (True, ""))
    assert setup_help(ProviderRouter(tmp_path)) == ""


def test_setup_help_is_empty_when_providers_are_only_cooling_down(tmp_path):
    config = ProjectConfig.default()
    config.provider_order = ["codex"]
    router = ProviderRouter(tmp_path, config=config)
    router.mark_rate_limited("codex", cooldown_seconds=600)
    assert setup_help(router) == ""


def test_doctor_names_missing_clis_and_how_to_install_them(tmp_path):
    report = run_doctor(_repo(tmp_path), providers_json=tmp_path / "none.json")
    rows = {c.name: c.detail for c in report.checks}
    assert "install: npm install -g @openai/codex" in rows["codex"]
    eligibility = rows["eligibility"]
    assert "`claude`, `codex`, `opencode`, `ollama`" in eligibility
    assert "`kimi`" not in eligibility
    assert "plumbcode demo" in eligibility


def test_start_warns_with_setup_help_but_still_starts(tmp_path, capsys):
    ws = _repo(tmp_path)
    assert main([*_base(ws), "start", "--goal", "Add a README"]) == 0
    out, err = capsys.readouterr()
    assert "status=active" in out
    assert "No provider CLI is ready" in err and "npm install -g @openai/codex" in err


def test_run_with_no_provider_installed_exits_3_and_says_how_to_install(tmp_path, capsys):
    ws = _repo(tmp_path)
    assert main([*_base(ws), "start", "--goal", "Add a README"]) == 0
    capsys.readouterr()
    assert main([*_base(ws), "run"]) == 3
    err = capsys.readouterr().err
    assert "PlumbCode looked for these" in err and "`claude`" in err


def test_providers_without_check_does_not_claim_ready(tmp_path, capsys):
    assert main([*_base(tmp_path), "providers"]) == 0
    out = capsys.readouterr().out
    assert "[ENABLED]" in out and "[READY]" not in out
    assert main([*_base(tmp_path), "providers", "--check"]) == 0
    assert "[UNAVAILABLE]" in capsys.readouterr().out


def test_subcommand_help_has_a_description(capsys):
    try:
        main(["doctor", "--help"])
    except SystemExit as exc:
        assert exc.code == 0
    out = capsys.readouterr().out
    assert "Verify Git workspace" in out
