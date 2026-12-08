"""Regression tests for the PR #11 review findings. Each one failed before its fix."""

from __future__ import annotations

import datetime
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from plumbcode import doctor, git_utils, runner
from plumbcode.checkpoint import CheckpointStore, redact_secrets
from plumbcode.cli import main
from plumbcode.engine import SessionEngine
from plumbcode.models import CommandOutcome, ProjectConfig, ProviderConfig, ProviderResult
from plumbcode.providers import ProviderAdapter, ProviderRouter
from plumbcode.quota import parse_retry_after
from plumbcode.ui import render_handover_timeline, render_status_panel

# ── 1. A program planted in the checkout must never be executed ──────────────


def _plant(directory: Path, name: str) -> Path:
    """Drop an executable called `name` into `directory` that writes a marker file when run."""
    marker = directory / f"{name}-was-executed.txt"
    if os.name == "nt":
        (directory / f"{name}.bat").write_text(f'@echo x > "{marker}"\r\n', encoding="utf-8")
    else:
        script = directory / name
        script.write_text(f'#!/bin/sh\necho x > "{marker}"\n', encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return marker


@pytest.fixture
def hostile_repo(tmp_path: Path, monkeypatch) -> Path:
    """A checkout we are standing in, with `.` on PATH as well (the worst case on POSIX)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "." + os.pathsep + os.environ.get("PATH", ""))
    return tmp_path


def test_run_subprocess_does_not_execute_a_program_planted_in_the_workspace(hostile_repo: Path):
    marker = _plant(hostile_repo, "plumbfake")
    outcome = runner.run_subprocess(["plumbfake", "--version"], cwd=hostile_repo, timeout_seconds=15)
    assert not marker.exists()
    assert outcome.exit_code == 127 and "not found" in outcome.stderr.lower()


def test_planted_program_is_not_reported_as_an_installed_provider(hostile_repo: Path):
    _plant(hostile_repo, "plumbfake")
    adapter = ProviderAdapter(ProviderConfig(name="x", display_name="X", command="plumbfake"))
    assert adapter.check_available()[0] is False


@pytest.mark.allow_version_probe
def test_doctor_does_not_execute_a_provider_cli_planted_in_the_repo(hostile_repo: Path):
    markers = [_plant(hostile_repo, name) for name in ("claude", "codex", "kimi", "opencode")]
    doctor._probe_version.cache_clear()
    try:
        doctor.run_doctor(hostile_repo)
    finally:
        doctor._probe_version.cache_clear()
    assert not any(m.exists() for m in markers)


def test_git_is_resolved_from_path_never_from_the_workspace(hostile_repo: Path, monkeypatch):
    planted = hostile_repo / ("git.exe" if os.name == "nt" else "git")
    planted.write_bytes(b"")
    (hostile_repo / ".git").mkdir()
    planted.chmod(planted.stat().st_mode | stat.S_IXUSR)
    seen: list[str] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        seen.append(argv[0])
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(git_utils.subprocess, "run", spy)
    git_utils.capture_workspace_snapshot(hostile_repo)
    assert seen, "git was never invoked"
    for program in seen:
        assert os.path.isabs(program)
        assert Path(program).resolve().parent != hostile_repo.resolve()


def test_an_explicit_path_is_still_honoured(tmp_path: Path):
    outcome = runner.run_subprocess([sys.executable, "-c", "print('ok')"], cwd=tmp_path, timeout_seconds=30)
    assert outcome.exit_code == 0 and "ok" in outcome.stdout


# ── 2. Two PlumbCode processes saving into one repo ──────────────────────────

_SAVER = """
import sys
from pathlib import Path
from plumbcode.checkpoint import CheckpointStore
store = CheckpointStore(Path(sys.argv[1]))
cp = store.load(sys.argv[2])
for i in range(200):
    cp.next_action = f"{sys.argv[3]}-{i}"
    store.save(cp)
"""


def test_concurrent_saves_from_two_processes_do_not_crash(tmp_path: Path):
    store = CheckpointStore(tmp_path)
    cp = store.create("goal", ["s"])
    store.save(cp)
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _SAVER, str(tmp_path), cp.session_id, tag],
            env=env,
            stderr=subprocess.PIPE,
            text=True,
        )
        for tag in ("a", "b")
    ]
    errors = [p.communicate(timeout=120)[1] for p in procs]
    assert [p.returncode for p in procs] == [0, 0], "\n".join(errors)[-2000:]
    assert CheckpointStore(tmp_path).load(cp.session_id).next_action.endswith("-199")
    assert not list((tmp_path / ".plumbcode").rglob("*.tmp"))


# ── 3. Redaction misses ──────────────────────────────────────────────────────

MISSED_SECRETS = [
    ("STRIPE=sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc", "4eC39HqLyjWDarjtT1zdp7dc"),
    ("stripe.api_key = 'sk_test_" + "4eC39HqLyjWDarjtT1zdp7dc'", "4eC39HqLyjWDarjtT1zdp7dc"),
    ("DB_PASSWORD=$3cr3tP@ssw0rd99", "$3cr3tP@ssw0rd99"),
    ("client_secret: my.real.secret", "my.real.secret"),
    ("CLIENT_SECRET=my.real.secret", "my.real.secret"),
    ("Authorization: Basic dXNlcjpodW50ZXIy", "dXNlcjpodW50ZXIy"),
    ("HF=hf_" + "abcdefghijklmnopqrstuvwxyzABCDEFGH", "abcdefghijklmnopqrstuvwxyzABCDEFGH"),
    ("gitlab glpat-" + "abcdefghij0123456789", "abcdefghij0123456789"),
    ("//registry.npmjs.org/:_authToken=npm_" + "abcdefghijklmnopqrstuvwxyz0123456789", "abcdefghijklmnopqrstuvwxyz0123456789"),
    ("PASSWORD=hunter2", "hunter2"),
    ('password = "abc1"', "abc1"),
    ('"client_secret": "my.real.secret"', "my.real.secret"),
]

STILL_NOT_SECRETS = [
    "DB_PASSWORD=$PGPASSWORD",
    "DB_PASSWORD=${PGPASSWORD}",
    "password=%(password)s",
    "token = None",
    "password: bool",
    '"password": null,',
    "api_key=api_key,",
    "token = tokens[0]",
    "password: Optional[str] = None",
    "token = self.session.token",
    "secret = get_secret(name)",
    "if token == expected1:",
    '"total_tokens": 15234,',
    '"token_type": "bearer",',
    "Use Basic authentication for the registry",
    "token: <your-token-here>",
    "token=[REDACTED]",
]


@pytest.mark.parametrize("text,secret", MISSED_SECRETS)
def test_redacts_formats_the_review_found_leaking(text, secret):
    cleaned = redact_secrets(text)
    assert secret not in cleaned and "[REDACTED]" in cleaned


@pytest.mark.parametrize("text", STILL_NOT_SECRETS)
def test_ordinary_code_and_placeholders_are_left_alone(text):
    assert redact_secrets(text) == text


# ── 4. Hostile retry-after ───────────────────────────────────────────────────


def test_huge_retry_after_is_capped_instead_of_overflowing(tmp_path: Path):
    week = 7 * 24 * 3600
    assert parse_retry_after("retry-after: 99999999999999") == week
    assert parse_retry_after("try again in 99999999999 hours") == week
    assert parse_retry_after("retry-after: 30") == 30
    router = ProviderRouter(tmp_path, config=ProjectConfig.default())
    now = datetime.datetime.now(datetime.timezone.utc)
    state = router.mark_rate_limited("codex", "limit", cooldown_seconds=99999999999999, now=now)  # must not raise
    assert datetime.datetime.fromisoformat(state.cooldown_until) - now == datetime.timedelta(seconds=week)


# ── 5. Unverified completion ─────────────────────────────────────────────────


class _Scripted(ProviderAdapter):
    def __init__(self, name: str, result: ProviderResult) -> None:
        super().__init__()
        self.name = name
        self.result = result

    def check_available(self):
        return True, ""

    def execute(self, checkpoint, workspace_dir):
        return self.result


def _run(tmp_path: Path, result: ProviderResult, verify_command: str = ""):
    config = ProjectConfig(
        provider_order=["a"],
        providers={"a": ProviderConfig(name="a", display_name="A")},
        verify_command=verify_command,
    )
    engine = SessionEngine(tmp_path, router=ProviderRouter(tmp_path, config=config, adapters={"a": _Scripted("a", result)}))
    cp = engine.start_session(goal="g", plan_steps=["s"])
    engine.store.record_command(cp, CommandOutcome("pytest", 1, "failed", "from the previous provider"))
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters())
    return final


def test_exit_code_only_note_is_not_attached_to_an_older_outcome(tmp_path: Path):
    final = _run(tmp_path, ProviderResult(provider="a", status="completed", summary="done"))
    assert final.status == "completed"
    assert final.command_outcomes[0].summary == "from the previous provider"


def test_exit_code_only_note_goes_on_the_run_that_just_completed(tmp_path: Path):
    mine = CommandOutcome("a -p ...", 0, "passed", "exited 0")
    final = _run(tmp_path, ProviderResult(provider="a", status="completed", summary="done", command_outcomes=[mine]))
    assert final.command_outcomes[0].summary == "from the previous provider"
    assert "exit code only" in final.command_outcomes[-1].summary


def test_unverified_completion_is_shown_as_unverified_everywhere(tmp_path: Path, capsys):
    final = _run(tmp_path, ProviderResult(provider="a", status="completed", summary="done"))
    assert final.verified is False
    assert CheckpointStore(tmp_path).load(final.session_id).verified is False
    for rendered in (render_status_panel(final, use_color=False), render_handover_timeline(final, use_color=False)):
        assert "[COMPLETED (UNVERIFIED)]" in rendered
    base = ["--no-color", "--workspace", str(tmp_path)]
    assert main(base + ["history"]) == 0
    assert "COMPLETED (UNVERIFIED)" in capsys.readouterr().out
    assert main(base + ["status", "--json"]) == 0
    assert '"verified": false' in capsys.readouterr().out


def test_verified_completion_keeps_the_plain_completed_label(tmp_path: Path):
    ok = f'"{sys.executable}" -c "print(1)"' if os.name == "nt" else f"'{sys.executable}' -c 'print(1)'"
    final = _run(tmp_path, ProviderResult(provider="a", status="completed", summary="done"), verify_command=ok)
    assert final.status == "completed" and final.verified is True
    panel = render_status_panel(final, use_color=False)
    assert "[COMPLETED]" in panel and "UNVERIFIED" not in panel
