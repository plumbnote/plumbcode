"""Tests for PlumbCode CLI, session engine, and handover demo."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from plumbcode import ui
from plumbcode.checkpoint import CheckpointStore
from plumbcode.cli import main
from plumbcode.demo import run_demo
from plumbcode.engine import SessionEngine
from plumbcode.models import (
    Checkpoint,
    CommandOutcome,
    HandoverEvent,
    PlanStep,
    ProjectConfig,
    ProviderResult,
    WorkspaceSnapshot,
)
from plumbcode.plumbcenter import (
    load_plumbcenter_providers,
    recommend_plumbcode_config,
)
from plumbcode.providers import (
    ProviderAdapter,
    ProviderRouter,
    load_config,
    save_config,
)
from plumbcode.wizard import run_init_wizard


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


def _fake_adapters(monkeypatch, calls: list[str]) -> None:
    """Replace every real adapter so tests never launch a provider CLI."""

    class Fake(ProviderAdapter):
        def __init__(self, name: str) -> None:
            super().__init__()
            self.name = name

        def check_available(self):
            return True, ""

        def execute(self, checkpoint, workspace_dir):
            calls.append(self.name)
            return ProviderResult(provider=self.name, status="completed")

    monkeypatch.setattr(
        ProviderRouter,
        "get_adapters",
        lambda self: {name: Fake(name) for name in self.config.providers},
    )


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
        assert summary["simulated_providers"] is True
        assert summary["initial_provider"] == "simulated-claude-code"
        assert summary["final_provider"] == "simulated-codex"
        assert summary["handovers"] == 1
        # Evidence is PlumbCode's own test runs: failing before the handover, passing after.
        assert summary["tests_failed_before_handover"] is True
        assert summary["tests_passed"] is True
        cp = summary["checkpoint"]
        assert [s["status"] for s in cp["plan"]] == ["completed"] * 3
        assert cp["handover_history"][0]["cooldown_seconds"] == 900
        assert "simulated-claude-code" in json.dumps(summary["event_log"])

    def test_demo_fixture_suite_passes_before_the_regression_test_is_added(self, tmp_path: Path):
        from plumbcode.demo import _init_demo_repo

        _init_demo_repo(tmp_path / "repo")
        done = subprocess.run(
            [sys.executable, "-m", "unittest", "-q", "tests/test_csv.py"],
            cwd=tmp_path / "repo",
            capture_output=True,
        )
        assert done.returncode == 0, done.stderr.decode(errors="replace")

    def test_second_provider_refuses_to_work_without_handover_evidence(self, tmp_path: Path):
        """The simulated finisher only acts on what the brief delivered; no evidence, no fix."""
        from plumbcode.demo import AGENT_SCRIPT, _init_demo_repo

        repo = tmp_path / "repo"
        _init_demo_repo(repo)
        done = subprocess.run(
            [sys.executable, str(AGENT_SCRIPT), "finisher"],
            cwd=repo,
            input="# PlumbCode Handover Brief\n(no evidence)\n",
            capture_output=True,
            text=True,
        )
        assert done.returncode == 2 and "refusing to guess" in done.stderr
        assert "if field or row" not in (repo / "src" / "csv_reader.py").read_text(encoding="utf-8")

    def test_demo_refuses_a_non_empty_directory(self, tmp_path: Path, capsys):
        (tmp_path / "precious.txt").write_text("user data", encoding="utf-8")
        assert main(["demo", "--dir", str(tmp_path)]) == 2
        assert "not empty" in capsys.readouterr().err
        assert sorted(p.name for p in tmp_path.iterdir()) == ["precious.txt"]

    def test_demo_without_git_is_a_runtime_error(self, tmp_path: Path, monkeypatch, capsys):
        monkeypatch.setattr("plumbcode.demo.resolve_executable", lambda name, cwd=None: None)
        assert main(["demo", "--dir", str(tmp_path / "new")]) == 3
        assert "git was not found on PATH" in capsys.readouterr().err

    def test_demo_keep_says_where_the_repo_is(self, tmp_path: Path, capsys):
        demo_dir = tmp_path / "kept"
        assert main(["demo", "--keep", "--dir", str(demo_dir)]) == 0
        out = capsys.readouterr().out
        assert f"Kept at: {demo_dir.resolve()}" in out
        assert "plumbcode demo --keep" not in out

    def test_run_demo_local_only_uses_ollama(self):
        summary = run_demo(local_only=True, as_json=True)
        assert summary["initial_provider"] == "simulated-ollama"
        assert summary["status"] == "completed"
        assert summary["final_provider"] == "simulated-ollama"
        assert summary["handovers"] == 0

    def test_cli_demo_subcommand(self, capsys):
        rc = main(["demo", "--json"])
        assert rc == 0
        summary = json.loads(capsys.readouterr().out)
        assert summary["tests_passed"] is True

    def test_demo_needs_no_git_identity_or_pytest(self, tmp_path: Path, monkeypatch):
        # Fresh machines often have no git user.name/email; installer venvs have no pytest.
        empty = tmp_path / "empty.gitconfig"
        empty.write_text("", encoding="utf-8")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
            monkeypatch.delenv(var, raising=False)
        summary = run_demo(as_json=True)
        assert summary["status"] == "completed"
        commands = [o["command"] for o in summary["checkpoint"]["command_outcomes"]]
        assert any("-m unittest" in c for c in commands) and all("pytest" not in c for c in commands)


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
        router.mark_rate_limited("simulated-ollama", cooldown_seconds=3600)
        engine = SessionEngine(demo_dir, router=router)
        checkpoint = engine.start_session(
            goal="Blocked task",
            plan_steps=["Wait"],
            preferred_provider="simulated-ollama",
        )
        assert checkpoint.status == "paused"
        assert checkpoint.active_provider is None


def _write_providers(tmp_path: Path, data, encoding: str = "utf-8") -> Path:
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(data), encoding=encoding)
    return path


def _scripted(*answers: str):
    queue = iter(answers)
    return lambda _prompt: next(queue)


def _quiet(*_args) -> None:
    return None


def _sample_checkpoint() -> Checkpoint:
    return Checkpoint(
        session_id="s-1",
        goal="Fix the parser",
        plan=[
            PlanStep("step-0", "Reproduce", "completed"),
            PlanStep("step-1", "Fix", "pending"),
        ],
        workspace=WorkspaceSnapshot(
            branch="fix/eof", changed_files=["a.py"], untracked_files=["b.py"]
        ),
        command_outcomes=[
            CommandOutcome(
                command="pytest -q",
                exit_code=1,
                status="failed",
                summary="expected 2 rows",
                timestamp="2026-11-25T10:00:00+00:00",
            ),
            CommandOutcome(
                command="codex exec line one\nline two \x1b[31mred",
                exit_code=0,
                status="passed",
                timestamp="2026-11-25T10:10:00+00:00",
            ),
        ],
        handover_history=[
            HandoverEvent(
                timestamp="2026-11-25T10:05:00+00:00",
                from_provider="claude-code",
                to_provider="codex",
                reason="usage window exhausted",
                cooldown_seconds=900,
            )
        ],
        active_provider="codex",
        next_action="Run the suite",
    )


class TestPlumbCenter:
    @pytest.mark.parametrize(
        "shape",
        [
            {"providers": {"openai": {}, "ollama": {}}},
            {"providers": [{"id": "openai"}, {"id": "ollama"}]},
            [{"id": "a1b2", "type": "openai"}, {"name": "ollama"}],
            {"version": 1, "openai": {}, "ollama": {}},
        ],
    )
    def test_accepts_flexible_shapes(self, tmp_path: Path, shape):
        data = load_plumbcenter_providers(_write_providers(tmp_path, shape))
        config, _ = recommend_plumbcode_config(data)
        assert config.provider_order == ["codex", "ollama"]

    @pytest.mark.parametrize(
        "vendor, expected",
        [
            ("anthropic", "claude-code"),
            ("openai", "codex"),
            ("openrouter", "opencode"),
            ("groq", "opencode"),
            ("google", "opencode"),
            ("gemini", "opencode"),
            ("zai", "opencode"),
            ("z.ai", "opencode"),
            ("Z.ai", "opencode"),
            ("kilo", "opencode"),
            ("openrouter-free", "opencode"),
            ("ollama", "ollama"),
        ],
    )
    def test_vendor_mapping(self, vendor: str, expected: str):
        config, _ = recommend_plumbcode_config({vendor.lower(): {}})
        assert config.provider_order == [expected]

    def test_never_copies_or_reports_secrets(self, tmp_path: Path):
        secret = "sk-do-not-leak-123"
        path = _write_providers(
            tmp_path,
            {
                "providers": {
                    "openai": {
                        "api_key": secret,
                        "key": secret,
                        "authorization": secret,
                        "headers": {"x-auth": secret},
                        "base_url": f"https://user:{secret}@example.invalid",
                        "models": [{"id": "gpt", "key": secret}],
                    }
                }
            },
        )
        data = load_plumbcenter_providers(path)
        config, notes = recommend_plumbcode_config(data)
        assert secret not in json.dumps([data, config.to_dict(), notes])

        lines: list[str] = []
        ws = tmp_path / "ws"
        ws.mkdir()
        run_init_wizard(
            ws, providers_json=path, output_fn=lines.append, non_interactive=True
        )
        saved = (ws / ".plumbcode" / "config.json").read_text(encoding="utf-8")
        assert secret not in saved + "\n".join(lines)

    @pytest.mark.parametrize(
        "content", [b"", b"{not json", b"42", b'"text"', b"\xff\xfe\x00"]
    )
    def test_malformed_files_return_empty(self, tmp_path: Path, content: bytes):
        path = tmp_path / "providers.json"
        path.write_bytes(content)
        assert load_plumbcenter_providers(path) == {}

    def test_missing_file_and_directory_return_empty(self, tmp_path: Path):
        assert load_plumbcenter_providers(tmp_path / "missing.json") == {}
        assert load_plumbcenter_providers(tmp_path) == {}

    def test_utf8_bom_is_accepted(self, tmp_path: Path):
        path = _write_providers(tmp_path, {"openai": {}}, encoding="utf-8-sig")
        assert "openai" in load_plumbcenter_providers(path)

    def test_disabled_entries_are_skipped(self):
        config, notes = recommend_plumbcode_config(
            {"openai": {"enabled": False}, "ollama": {}}
        )
        assert config.provider_order == ["ollama"]
        assert any("disabled in PlumbCenter" in note for note in notes)

    def test_base_is_untouched_and_other_providers_stay_enabled(self):
        base = ProjectConfig.default()
        original = base.to_dict()
        config, _ = recommend_plumbcode_config(
            {"ollama": {"models": ["llama3.1:8b"]}}, base
        )
        assert base.to_dict() == original
        assert config.providers["ollama"].model == "llama3.1:8b"
        assert config.providers["claude-code"].enabled is True

    def test_unknown_only_keeps_current_order(self):
        config, _ = recommend_plumbcode_config({"mystery": {}})
        assert config.provider_order == ProjectConfig.default().provider_order


class TestWizard:
    def test_interactive_answers_are_saved(self, tmp_path: Path):
        config = run_init_wizard(
            tmp_path,
            providers_json=tmp_path / "none.json",
            input_fn=_scripted("n", "codex, ollama, codex, nope", "600", "phi4"),
            output_fn=_quiet,
        )
        assert config.provider_order == ["codex", "ollama"]
        assert config.providers["codex"].cooldown_seconds == 600
        assert config.providers["ollama"].model == "phi4"
        assert load_config(tmp_path).to_dict() == config.to_dict()

    def test_blank_answers_keep_defaults(self, tmp_path: Path):
        config = run_init_wizard(
            tmp_path,
            providers_json=tmp_path / "none.json",
            input_fn=_scripted("", "", "", ""),
            output_fn=_quiet,
        )
        assert config.to_dict() == ProjectConfig.default().to_dict()

    @pytest.mark.parametrize("bad", ["abc", "0", "-5"])
    def test_invalid_cooldown_is_ignored(self, tmp_path: Path, bad: str):
        config = run_init_wizard(
            tmp_path,
            providers_json=tmp_path / "none.json",
            input_fn=_scripted("n", "", bad, ""),
            output_fn=_quiet,
        )
        assert config.providers["codex"].cooldown_seconds == 900

    def test_all_unknown_order_falls_back(self, tmp_path: Path):
        config = run_init_wizard(
            tmp_path,
            providers_json=tmp_path / "none.json",
            input_fn=_scripted("n", "nope", "", ""),
            output_fn=_quiet,
        )
        assert config.provider_order == ProjectConfig.default().provider_order

    def test_local_only_does_not_disable_cloud_providers(self, tmp_path: Path):
        config = run_init_wizard(
            tmp_path,
            providers_json=tmp_path / "none.json",
            input_fn=_scripted("y", "codex", "", ""),
            output_fn=_quiet,
        )
        assert config.local_only is True
        assert config.provider_order == ["ollama"]
        assert config.providers["codex"].enabled is True

    def test_rerun_preserves_custom_settings(self, tmp_path: Path):
        config = ProjectConfig.default()
        config.provider_order = ["kimi-code", "ollama"]
        config.providers["kimi-code"].command = "kimi-custom"
        config.providers["kimi-code"].cooldown_seconds = 42
        save_config(tmp_path, config)
        result = run_init_wizard(
            tmp_path,
            providers_json=tmp_path / "none.json",
            output_fn=_quiet,
            non_interactive=True,
        )
        assert result.to_dict() == config.to_dict()

    def test_declining_import(self, tmp_path: Path):
        path = _write_providers(tmp_path, {"ollama": {"model": "llama3.1:8b"}})
        config = run_init_wizard(
            tmp_path,
            providers_json=path,
            input_fn=_scripted("n", "", "", "", ""),
            output_fn=_quiet,
        )
        assert config.provider_order == ProjectConfig.default().provider_order

    def test_non_interactive_import_never_prompts(self, tmp_path: Path):
        path = _write_providers(
            tmp_path, {"openai": {}, "ollama": {"model": "llama3.1:8b"}}
        )

        def fail(_prompt):
            raise AssertionError("non-interactive mode must not prompt")

        config = run_init_wizard(
            tmp_path,
            providers_json=path,
            input_fn=fail,
            output_fn=_quiet,
            non_interactive=True,
        )
        assert config.provider_order == ["codex", "ollama"]
        assert config.providers["ollama"].model == "llama3.1:8b"

    @pytest.mark.parametrize("command", [["wizard"], ["init", "--wizard"]])
    def test_cli_entry_points(self, git_workspace: Path, tmp_path: Path, command):
        path = _write_providers(tmp_path, {"anthropic": {}})
        rc = main(
            ["--workspace", str(git_workspace), *command]
            + ["--plumbcenter-file", str(path), "--non-interactive"]
        )
        assert rc == 0
        assert load_config(git_workspace).provider_order == ["claude-code"]

    def test_init_wizard_respects_existing_config(self, git_workspace: Path):
        main(["--workspace", str(git_workspace), "init"])
        args = ["--workspace", str(git_workspace), "init", "--wizard"]
        assert main(args + ["--non-interactive"]) == 2
        assert main(args + ["--non-interactive", "--force"]) == 0

    def test_init_wizard_rejects_conflicting_flags(self, git_workspace: Path):
        assert (
            main(["--workspace", str(git_workspace), "init", "--wizard", "--local-only"])
            == 2
        )

    def test_closed_stdin_cancels_cleanly(
        self, git_workspace: Path, monkeypatch, capsys
    ):
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        rc = main(
            ["--workspace", str(git_workspace), "wizard"]
            + ["--plumbcenter-file", str(git_workspace / "none.json")]
        )
        assert rc == 2
        assert "no answer on standard input" in capsys.readouterr().err
        assert not (git_workspace / ".plumbcode" / "config.json").exists()


class TestUI:
    def test_supports_color_switches(self, monkeypatch):
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setenv("FORCE_COLOR", "1")
        assert ui.supports_color() is True
        assert ui.supports_color(no_color=True) is False
        monkeypatch.setenv("NO_COLOR", "1")
        assert ui.supports_color() is False

    def test_non_tty_has_no_color(self, monkeypatch):
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.delenv("FORCE_COLOR", raising=False)
        monkeypatch.setattr(sys, "stdout", io.StringIO())
        assert ui.supports_color() is False

    @pytest.mark.parametrize("use_color", [False, True])
    def test_table_columns_stay_aligned(self, use_color: bool):
        statuses = [
            {"name": "claude-code", "enabled": True, "is_cooling_down": True,
             "seconds_until_available": 125, "capabilities": ["code"]},
            {"name": "codex", "enabled": False, "capabilities": ["code"]},
            {"name": "kimi-code", "enabled": True, "is_available": False},
            {"name": "ollama", "enabled": True, "is_local": True},
        ]
        text = ui.render_providers_table(statuses, use_color=use_color)
        assert ("\x1b[" in text) is use_color
        plain = re.sub(r"\x1b\[[0-9;]*m", "", text)
        for badge in ("[COOLDOWN]", "[DISABLED]", "[UNAVAILABLE]", "[READY]"):
            assert badge in plain
        assert "2m 5s" in plain
        rows = plain.splitlines()[3:]
        separators = [[i for i, c in enumerate(r) if c in "│|"] for r in rows]
        assert all(s == separators[0] for s in separators)

    def test_local_only_marks_cloud_disabled(self):
        text = ui.render_providers_table(
            [{"name": "codex", "enabled": True, "is_local": False}], local_only=True
        )
        assert "[DISABLED]" in text

    def test_empty_table(self):
        assert "(no rows)" in ui.render_table(["A"], [])

    def test_status_panel(self):
        text = ui.render_status_panel(_sample_checkpoint())
        for expected in (
            "Fix the parser", "codex", "[ACTIVE]", "1/2", "Reproduce",
            "fix/eof", "Changed files: 2", "Run the suite",
        ):
            assert expected in text
        assert "\x1b[" not in text

    def test_timeline_is_chronological_and_sanitized(self):
        text = ui.render_handover_timeline(_sample_checkpoint())
        assert "\x1b" not in text
        assert "codex exec line one line two red" in text
        assert (
            text.index("pytest -q")
            < text.index("usage window exhausted")
            < text.index("codex exec")
            < text.index("Current:")
        )
        assert "Cooldown: 15m 0s" in text
        assert "[PASSED]" in text and "[FAILED]" in text

    def test_legacy_encoding_falls_back_to_ascii(self, monkeypatch):
        stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        monkeypatch.setattr(sys, "stdout", stream)
        checkpoint = _sample_checkpoint()
        for text in (
            ui.render_handover_timeline(checkpoint),
            ui.render_status_panel(checkpoint),
            ui.render_table(["A", "B"], [["1", "2"]]),
        ):
            text.encode("cp1252")


class TestCLIUX:
    def test_version(self, capsys):
        with pytest.raises(SystemExit) as exc:
            main(["--version"])
        assert exc.value.code == 0
        assert capsys.readouterr().out.strip() == "plumbcode 1.3.1"

    def test_timeline_text_and_json(self, git_workspace: Path, capsys):
        base = ["--workspace", str(git_workspace)]
        main(base + ["init"])
        main(base + ["start", "--goal", "Timeline test", "--plan", "Step A"])
        main(base + ["handover", "--reason", "quota closed", "--cooldown", "120"])
        capsys.readouterr()
        assert main(base + ["--no-color", "timeline"]) == 0
        out = capsys.readouterr().out
        assert "quota closed" in out and "codex" in out
        assert "\x1b[" not in out
        assert main(base + ["timeline", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert len(payload["handover_history"]) == 1

    @pytest.mark.parametrize("command", ["timeline", "status", "run"])
    def test_missing_session_fails(self, git_workspace: Path, command: str):
        assert main(["--workspace", str(git_workspace), command]) == 2

    def test_status_and_providers_render(self, git_workspace: Path, capsys):
        base = ["--workspace", str(git_workspace), "--no-color"]
        main(base + ["init"])
        main(base + ["start", "--goal", "Panel test"])
        capsys.readouterr()
        assert main(base + ["status"]) == 0
        assert "Panel test" in capsys.readouterr().out
        assert main(base + ["providers"]) == 0
        out = capsys.readouterr().out
        assert "Order" in out and "--check" in out

    def test_run_uses_router_adapters(
        self, git_workspace: Path, monkeypatch, capsys
    ):
        calls: list[str] = []
        _fake_adapters(monkeypatch, calls)
        base = ["--workspace", str(git_workspace)]
        main(base + ["init"])
        main(base + ["start", "--goal", "Run it"])
        capsys.readouterr()
        assert main(base + ["run", "--json"]) == 1  # exit 0 alone is "unverified", not completed
        payload = json.loads(capsys.readouterr().out)
        assert calls == ["claude-code"]
        assert payload["checkpoint"]["status"] == "unverified"

    def test_run_never_sends_work_to_cloud_in_local_only(
        self, git_workspace: Path, monkeypatch, capsys
    ):
        calls: list[str] = []
        _fake_adapters(monkeypatch, calls)
        base = ["--workspace", str(git_workspace)]
        main(base + ["init"])
        main(base + ["start", "--goal", "Private", "--provider", "claude-code"])
        main(base + ["config", "--local-only", "true"])
        assert main(base + ["run"]) == 1  # unverified
        assert calls == ["ollama"]

    def test_run_does_not_execute_paused_session(
        self, git_workspace: Path, monkeypatch, capsys
    ):
        calls: list[str] = []
        _fake_adapters(monkeypatch, calls)
        base = ["--workspace", str(git_workspace)]
        main(base + ["init"])
        main(base + ["start", "--goal", "Interrupted"])
        store = CheckpointStore(git_workspace)
        checkpoint = store.load()
        checkpoint.status = "paused"
        checkpoint.pause_reason = "interrupted"
        store.save(checkpoint)
        assert main(base + ["run"]) == 1
        assert calls == []
        assert "nothing was executed" in capsys.readouterr().err

    def test_demo_transcript(self, capsys):
        assert main(["--no-color", "demo"]) == 0
        out = capsys.readouterr().out
        assert "Handover timeline" in out
        assert "SIMULATED" in out
        assert "simulated-claude-code" in out and "simulated-codex" in out
        assert "FAILED before the handover and PASSES after" in out
        assert "[COMPLETED]" in out

    def test_module_entry_point_with_cp1252_pipe(self, git_workspace: Path):
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        base = [sys.executable, "-m", "plumbcode", "--workspace", str(git_workspace)]
        for command in (
            ["start", "--goal", "Unencodable goal 漢字"],
            ["providers"],
            ["status"],
            ["timeline"],
        ):
            done = subprocess.run(base + command, env=env, capture_output=True)
            assert done.returncode == 0, done.stderr.decode(errors="replace")
