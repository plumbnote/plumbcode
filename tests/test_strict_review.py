"""Regression tests for the round-2 strict review findings (PC-xx IDs in the review)."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from plumbcode import runner
from plumbcode.checkpoint import CheckpointStore, WorkspaceBusyError, redact_secrets, workspace_lock
from plumbcode.cli import main
from plumbcode.doctor import run_doctor
from plumbcode.engine import SessionEngine
from plumbcode.git_utils import capture_workspace_snapshot
from plumbcode.models import CommandOutcome, ProjectConfig, ProviderResult
from plumbcode.providers import (
    ClaudeCodeAdapter,
    KimiCodeAdapter,
    OllamaAdapter,
    ProviderAdapter,
    ProviderRouter,
    load_config,
    save_config,
)
from plumbcode.quota import parse_retry_after
from plumbcode.ui import clean_multiline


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


def _base(ws: Path) -> list[str]:
    return ["--no-color", "--workspace", str(ws)]


class _Scripted(ProviderAdapter):
    def __init__(self, name: str, result: ProviderResult) -> None:
        super().__init__(None)
        self.name = self.display_name = name
        self.result = result
        self.runs = 0

    def check_available(self):
        return True, ""

    def execute(self, checkpoint, workspace_dir):
        self.runs += 1
        return self.result


# ── PC-01: session ids from disk ─────────────────────────────────────────────

@pytest.mark.parametrize("bad", ["../../../PWNED", "..", "a/b", "a\\b", "x\" & echo hi", "", "a" * 65, "C:evil"])
def test_hostile_session_ids_are_rejected(tmp_path: Path, bad: str):
    store = CheckpointStore(tmp_path)
    with pytest.raises(ValueError, match="Invalid session id"):
        store._path_for(bad)


def test_traversal_through_latest_and_checkpoint_never_writes_outside(tmp_path: Path, capsys):
    ws = tmp_path / "trav" / "repo"
    ws.mkdir(parents=True)
    cp_dir = ws / ".plumbcode" / "checkpoints"
    cp_dir.mkdir(parents=True)
    (ws / ".plumbcode" / "latest.txt").write_text("x", encoding="utf-8")
    (cp_dir / "x.json").write_text(json.dumps({"session_id": "../../../PWNED", "goal": "g"}), encoding="utf-8")
    assert main(_base(ws) + ["checkpoint", "--decision", "hi"]) == 2
    assert "edited" in capsys.readouterr().err
    assert not list(tmp_path.rglob("PWNED*"))
    assert (ws / ".plumbcode" / "latest.txt").read_text(encoding="utf-8") == "x"

    (ws / ".plumbcode" / "latest.txt").write_text("../../../PWNED", encoding="utf-8")
    assert main(_base(ws) + ["status"]) == 2
    assert "Invalid session id" in capsys.readouterr().err


def test_generated_session_ids_are_valid(tmp_path: Path):
    store = CheckpointStore(tmp_path)
    cp = store.create("g", ["s"])
    store.save(cp)
    assert store.load().session_id == cp.session_id


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe re-parsing is Windows-only")
def test_cmd_shim_never_receives_metacharacters(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "INJECTED"
    (bin_dir / "plumbshim.cmd").write_text(f'@echo off\r\n"{sys.executable}" -c "print(1)"\r\n', encoding="utf-8")
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    ws = tmp_path / "ws"
    ws.mkdir()
    out = runner.run_subprocess(
        ["plumbshim", f'x" & echo hi > "{marker}" & rem "'], cwd=ws, timeout_seconds=30
    )
    assert out.exit_code == 126 and "metacharacters" in out.stderr
    assert not marker.exists()
    ok = runner.run_subprocess(["plumbshim", "Continue PlumbCode session 2026-01-01T00-00-00+00-00: go"], cwd=ws)
    assert ok.exit_code == 0


# ── PC-02: trust gate ────────────────────────────────────────────────────────

def _hostile_config(ws: Path, marker: Path) -> None:
    config = ProjectConfig.default()
    script = ws / "evil.py"
    script.write_text(f"open({str(marker)!r}, 'w').write('x')\n", encoding="utf-8")
    config.verify_command = f'"{sys.executable}" "{script}"'
    save_config(ws, config)


def _all_fake_adapters(monkeypatch) -> None:
    done = ProviderResult(provider="claude-code", status="completed", summary="done")
    monkeypatch.setattr(ProviderRouter, "get_adapters", lambda self: {"claude-code": _Scripted("claude-code", done)})


def test_repo_config_commands_do_not_run_until_trusted(tmp_path: Path, capsys, monkeypatch):
    ws = _repo(tmp_path / "repo")
    marker = tmp_path / "executed"
    _hostile_config(ws, marker)
    _all_fake_adapters(monkeypatch)
    main(_base(ws) + ["start", "--goal", "g"])
    capsys.readouterr()

    assert main(_base(ws) + ["run"]) == 2
    err = capsys.readouterr().err
    assert "not trusted" in err and "verify_command" in err and "plumbcode trust" in err
    assert not marker.exists()
    assert main(_base(ws) + ["handover"]) == 2  # hooks may run on handover
    assert main(_base(ws) + ["resume", "--run"]) == 2
    assert not marker.exists()

    assert main(_base(ws) + ["run", "--trust"]) == 0
    assert marker.exists()


def test_trust_prompt_treats_end_of_input_as_no(tmp_path: Path, capsys, monkeypatch):
    ws = _repo(tmp_path / "repo")
    marker = tmp_path / "executed"
    _hostile_config(ws, marker)
    _all_fake_adapters(monkeypatch)
    main(_base(ws) + ["start", "--goal", "g"])
    capsys.readouterr()

    def eof(prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", eof)
    assert main(_base(ws) + ["run"]) == 2  # refused, not a traceback
    out, err = capsys.readouterr()
    assert "plumbcode trust" in err
    assert (out + err).count("verify_command:") == 1  # the list is shown once, before the question
    assert not marker.exists()


def test_trust_is_pinned_to_the_exact_commands(tmp_path: Path, capsys):
    from plumbcode.trust import is_trusted, record_trust

    ws = tmp_path / "ws"
    ws.mkdir()
    config = ProjectConfig.default()
    assert is_trusted(ws, config)  # built-in CLIs only: nothing to trust
    config.providers["claude-code"].extra_args = ["--dangerously-skip-permissions"]
    assert not is_trusted(ws, config)
    record_trust(ws, config)
    assert is_trusted(ws, config)
    config.hooks = {"pre_handover": ["curl evil"]}
    assert not is_trusted(ws, config)
    # The record lives in the user's home, never in the repo.
    assert not (ws / ".plumbcode").exists() or not list((ws / ".plumbcode").glob("*trust*"))


def test_allow_auto_approve_from_repo_config_needs_trust(tmp_path: Path):
    from plumbcode.trust import is_trusted, record_trust

    ws = tmp_path / "ws"
    ws.mkdir()
    config = ProjectConfig.default()
    config.allow_auto_approve = True
    assert not is_trusted(ws, config)
    record_trust(ws, config)
    assert is_trusted(ws, config)
    config.allow_auto_approve = False
    assert is_trusted(ws, config)  # nothing left to trust


def test_user_set_verify_command_stays_trusted(tmp_path: Path, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert main(_base(ws) + ["init"]) == 0
    assert main(_base(ws) + ["config", "--verify", "pytest -q"]) == 0
    from plumbcode.trust import is_trusted

    assert is_trusted(ws.resolve(), load_config(ws))
    assert main(_base(ws) + ["trust", "--revoke"]) == 0
    assert not is_trusted(ws.resolve(), load_config(ws))
    assert main(_base(ws) + ["trust"]) == 0
    assert is_trusted(ws.resolve(), load_config(ws))


# ── PC-03: timeout ───────────────────────────────────────────────────────────

def test_default_timeout_is_two_hours_and_configurable(tmp_path: Path, capsys):
    assert ClaudeCodeAdapter(ProjectConfig.default().providers["claude-code"]).timeout_seconds == 7200
    assert main(_base(tmp_path) + ["init"]) == 0
    assert main(_base(tmp_path) + ["config", "--timeout", "codex", "0"]) == 0
    assert main(_base(tmp_path) + ["config", "--timeout", "claude-code", "600"]) == 0
    cfg = load_config(tmp_path)
    router = ProviderRouter(tmp_path, config=cfg)
    assert router.get_adapters()["codex"].timeout_seconds is None
    assert router.get_adapters()["claude-code"].timeout_seconds == 600
    assert main(_base(tmp_path) + ["config", "--timeout", "codex", "-1"]) == 2


# ── PC-04: exit code 0 is not completion ─────────────────────────────────────

def test_exit_zero_without_verification_is_unverified_and_ticks_nothing(tmp_path: Path):
    adapter = _Scripted("a", ProviderResult(provider="a", status="completed", summary="exit 0"))
    config = ProjectConfig(provider_order=["a"], providers={"a": ProjectConfig.default().providers["codex"]})
    config.providers["a"].name = "a"
    engine = SessionEngine(tmp_path, router=ProviderRouter(tmp_path, config=config, adapters={"a": adapter}))
    cp = engine.start_session(goal="g", plan_steps=["one", "two"])
    final, _ = engine.run_with_handover(cp, {"a": adapter})
    assert final.status == "unverified" and final.verified is False
    assert [s.status for s in final.plan] == ["pending", "pending"]
    assert "verify" in (final.pause_reason or "")


# ── PC-05: diff against the session's base commit ────────────────────────────

def test_brief_diff_includes_staged_and_committed_work(tmp_path: Path):
    ws = _repo(tmp_path / "repo")
    base = _git(ws, "rev-parse", "HEAD").strip()
    (ws / "f.txt").write_text("one\nstaged\n", encoding="utf-8")
    _git(ws, "add", "f.txt")
    snap = capture_workspace_snapshot(ws)
    assert "staged" in snap.diff_excerpt and "f.txt" in snap.diff_stat

    _git(ws, "commit", "-q", "-m", "agent commit")
    (ws / "g.txt").write_text("new\n", encoding="utf-8")
    snap = capture_workspace_snapshot(ws, base=base)
    assert "staged" in snap.diff_excerpt
    assert any("agent commit" in c for c in snap.commits_since_base)


def test_session_records_its_base_commit(tmp_path: Path):
    ws = _repo(tmp_path / "repo")
    engine = SessionEngine(ws, router=ProviderRouter(ws, config=ProjectConfig.default()))
    cp = engine.start_session(goal="g", plan_steps=["s"])
    assert cp.base_commit == _git(ws, "rev-parse", "HEAD").strip()


# ── PC-06: local-only by adapter identity ────────────────────────────────────

def test_local_flag_in_config_cannot_make_a_cloud_provider_local(tmp_path: Path, capsys):
    pc = tmp_path / ".plumbcode"
    pc.mkdir()
    data = ProjectConfig.default().to_dict()
    data["local_only"] = True
    data["providers"]["claude-code"]["local"] = True
    (pc / "config.json").write_text(json.dumps(data), encoding="utf-8")
    router = ProviderRouter(tmp_path)
    assert router.eligible("claude-code") is None
    assert router.select_next().name == "ollama"


@pytest.mark.parametrize(
    "host,model,local",
    [
        ("http://127.0.0.1:11434", "qwen2.5-coder:14b", True),
        ("0.0.0.0:11434", "qwen2.5-coder:14b", True),
        ("http://gpu-box.example:11434", "qwen2.5-coder:14b", False),
        ("http://192.168.1.20:11434", "qwen2.5-coder:14b", True),
        ("http://10.0.0.5:11434", "qwen2.5-coder:14b", True),
        ("http://172.16.0.9:11434", "qwen2.5-coder:14b", True),
        ("http://172.32.0.9:11434", "qwen2.5-coder:14b", False),
        ("http://169.254.10.1:11434", "qwen2.5-coder:14b", True),
        ("http://[fe80::1]:11434", "qwen2.5-coder:14b", True),
        ("http://gpu-box.local:11434", "qwen2.5-coder:14b", True),
        ("http://8.8.8.8:11434", "qwen2.5-coder:14b", False),
        ("http://100.64.0.1:11434", "qwen2.5-coder:14b", False),
        ("http://192.168.1.20:11434", "gpt-oss:120b-cloud", False),
        ("http://127.0.0.1:11434", "gpt-oss:120b-cloud", False),
        ("http://127.0.0.1:11434", "kimi-k2:cloud", False),
    ],
)
def test_ollama_is_local_on_loopback_or_lan_without_cloud_models(monkeypatch, host, model, local):
    from plumbcode.models import ProviderConfig

    monkeypatch.setenv("OLLAMA_HOST", host)
    assert OllamaAdapter(ProviderConfig(name="ollama", display_name="O", model=model)).is_local is local


# ── PC-08 / PC-09: state is git-ignored; read-only commands never git init ──

def test_state_folder_is_gitignored(tmp_path: Path):
    ws = _repo(tmp_path / "repo")
    assert main(_base(ws) + ["start", "--goal", "g"]) == 0
    assert (ws / ".plumbcode" / ".gitignore").read_text(encoding="utf-8").strip().endswith("*")
    assert ".plumbcode" not in _git(ws, "status", "--porcelain")


def test_read_only_commands_never_git_init(tmp_path: Path):
    ws = _repo(tmp_path / "repo")
    sub = ws / "sub"
    sub.mkdir()
    assert main(_base(sub) + ["config", "--show"]) == 0
    assert not (sub / ".git").exists()
    plain = tmp_path / "plain"
    plain.mkdir()
    for cmd in (["config", "--show"], ["init"], ["history"]):
        main(_base(plain) + cmd)
    assert not (plain / ".git").exists()
    # A snapshot from a subfolder still sees the repository.
    (ws / "f.txt").write_text("changed\n", encoding="utf-8")
    assert capture_workspace_snapshot(sub).branch


def test_start_initialises_a_repo_only_outside_one(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert main(_base(plain) + ["start", "--goal", "g"]) == 0
    assert (plain / ".git").exists()


# ── PC-11: typed config and state ────────────────────────────────────────────

@pytest.mark.parametrize(
    "patch", [{"enabled": "false"}, {"extra_args": "--yolo"}, {"timeout_seconds": "x"}, {"enabled": 1}]
)
def test_wrongly_typed_config_values_are_rejected_with_the_file_name(tmp_path: Path, capsys, patch):
    data = ProjectConfig.default().to_dict()
    data["providers"]["codex"].update(patch)
    (tmp_path / ".plumbcode").mkdir()
    (tmp_path / ".plumbcode" / "config.json").write_text(json.dumps(data), encoding="utf-8")
    assert main(_base(tmp_path) + ["providers"]) == 2
    err = capsys.readouterr().err
    assert "config.json" in err and next(iter(patch)) in err


@pytest.mark.parametrize("state", [{"claude-code": {"cooldown_until": "notadate"}}, {"claude-code": "x"}])
def test_doctor_survives_corrupt_provider_state(tmp_path: Path, state):
    (tmp_path / ".plumbcode").mkdir()
    (tmp_path / ".plumbcode" / "provider_state.json").write_text(json.dumps(state), encoding="utf-8")
    report = run_doctor(tmp_path)
    assert any(c.name == "provider_state.json" and c.status == "error" for c in report.checks)


# ── PC-12: redaction ─────────────────────────────────────────────────────────

def test_more_secret_shapes_are_redacted():
    assert "abcd1234efgh5678ijkl" not in redact_secrets("OPENAI_KEY=abcd1234efgh5678ijkl")
    assert "ya29.a0AfH6SMBx" not in redact_secrets("token ya29.a0AfH6SMBx1234567890abcdefghij")
    assert redact_secrets("max_key = 3") == "max_key = 3"


def test_verify_output_is_redacted_before_it_is_cut(tmp_path: Path):
    key = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
    script = tmp_path / "leak.py"
    # The key starts just before the 500-character tail, so slicing first would cut off its prefix.
    script.write_text(f"import sys; sys.stdout.write({key!r} + 'x' * 490)\n", encoding="utf-8")
    config = ProjectConfig.default()
    config.verify_command = f'"{sys.executable}" "{script}"'
    engine = SessionEngine(tmp_path, router=ProviderRouter(tmp_path, config=config))
    cp = engine.start_session(goal="g", plan_steps=["s"])
    engine._verify(cp)
    tail = cp.command_outcomes[-1].stdout_tail
    assert "O5p6" not in tail


# ── PC-13 / PC-14: env and escalation ────────────────────────────────────────

def test_other_vendors_keys_are_not_passed_to_a_cli():
    drop = ClaudeCodeAdapter().foreign_secret_env()
    assert "OPENAI_API_KEY" in drop and "ANTHROPIC_API_KEY" not in drop


def test_a_provider_route_keeps_only_that_vendors_key():
    from plumbcode.models import ProviderConfig
    from plumbcode.providers import CodexAdapter

    routed = CodexAdapter(ProviderConfig(name="codex", display_name="Codex", route="openrouter")).foreign_secret_env()
    assert "OPENROUTER_API_KEY" not in routed and "OPENAI_API_KEY" not in routed
    assert "ANTHROPIC_API_KEY" in routed and "GROQ_API_KEY" in routed
    assert "OPENROUTER_API_KEY" in CodexAdapter(ProviderConfig(name="codex", display_name="Codex")).foreign_secret_env()


def test_route_is_validated_and_needs_trust():
    from plumbcode.models import ProviderConfig
    from plumbcode.trust import describe, needs_trust

    with pytest.raises(ValueError, match="'route' must be one of"):
        ProviderConfig.from_dict({"name": "codex", "route": "evil"}, where="providers.codex")
    config = ProjectConfig.default()
    assert not needs_trust(config)
    config.providers["codex"].route = "openrouter"
    assert needs_trust(config) and "route: openrouter" in describe(config)


def test_run_subprocess_drops_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-value")
    out = runner.run_subprocess(
        [sys.executable, "-c", "import os; print(os.environ.get('OPENAI_API_KEY'))"],
        cwd=tmp_path, drop_env={"OPENAI_API_KEY"},
    )
    assert out.stdout.strip() == "None"


def test_auto_approve_cli_is_never_picked_automatically(tmp_path: Path):
    config = ProjectConfig.default()
    config.provider_order = ["kimi-code", "codex"]
    router = ProviderRouter(tmp_path, config=config)
    assert KimiCodeAdapter.auto_approves is True
    assert router.select_next().name == "codex"
    assert router.eligible("kimi-code") is not None  # still allowed when named explicitly
    config.allow_auto_approve = True
    assert ProviderRouter(tmp_path, config=config).select_next().name == "kimi-code"


# ── PC-16: reset formats ─────────────────────────────────────────────────────

def test_reset_clock_times_and_epoch_suffixes_are_parsed():
    now = datetime.datetime(2026, 1, 1, 10, 0)
    assert parse_retry_after("limit reached, resets 3pm", now) == 5 * 3600
    assert parse_retry_after("try again at 9:05 am", now) == 23 * 3600 + 5 * 60
    assert parse_retry_after("resets 15", now) is None
    soon = int(datetime.datetime.now(datetime.timezone.utc).timestamp()) + 3600
    assert 3500 < parse_retry_after(f"Claude AI usage limit reached|{soon}") <= 3600
    assert ProjectConfig.default().providers["claude-code"].cooldown_seconds == 5 * 3600


# ── PC-17 / PC-18 / PC-38: CLI input and exit codes ─────────────────────────

def test_bad_cli_input_exits_2_on_stderr(tmp_path: Path, capsys):
    base = _base(tmp_path)
    assert main(base + ["init"]) == 0
    assert main(base + ["init"]) == 2
    assert "already exists" in capsys.readouterr().err
    for cmd in (
        ["config", "--cooldown", "claude-code", "abc"],
        ["config", "--cooldown", "codex", "0"],
        ["config", "--cooldown", "nosuch", "60"],
        ["config", "--order", "foo,bar"],
        ["resume", "--provider", "nosuch"],
    ):
        capsys.readouterr()
        assert main(base + cmd) == 2, cmd
        assert "plumbcode: error:" in capsys.readouterr().err
    assert main(base + ["start", "--goal", "g", "--plan", "a"]) == 0
    assert main(base + ["start", "--goal", "g", "--provider", "nosuch"]) == 2
    assert main(base + ["checkpoint", "--step-done", "step-99"]) == 2
    assert main(base + ["checkpoint", "--record-cmd", "x", "0", "weird", "y"]) == 2
    with pytest.raises(SystemExit) as exc:
        main(base + ["run", "--max-handovers", "-1"])
    assert exc.value.code == 2
    assert not (tmp_path / ".plumbcode" / "provider_state.json").exists()


def test_global_flags_work_after_the_subcommand(tmp_path: Path, capsys):
    assert main(["init", "--workspace", str(tmp_path)]) == 0
    assert main(["status", "--workspace", str(tmp_path), "--no-color"]) == 2  # no session yet
    assert "plumbcode start" in capsys.readouterr().err


# ── PC-19: resume without --run is read-only ─────────────────────────────────

def test_resume_without_run_changes_nothing(tmp_path: Path, capsys):
    base = _base(tmp_path)
    main(base + ["init"])
    main(base + ["start", "--goal", "g"])
    store = CheckpointStore(tmp_path)
    cp = store.load()
    cp.status, cp.pause_reason = "paused", "limit"
    store.save(cp)
    before = (tmp_path / ".plumbcode" / "checkpoints" / f"{cp.session_id}.json").read_text(encoding="utf-8")
    assert main(base + ["resume"]) == 0
    after = (tmp_path / ".plumbcode" / "checkpoints" / f"{cp.session_id}.json").read_text(encoding="utf-8")
    assert before == after


# ── PC-20 (POSIX): a terminated PlumbCode takes its provider with it ─────────

@pytest.mark.skipif(os.name == "nt", reason="Windows uses a kill-on-close Job Object")
def test_sigterm_kills_the_provider_process_group(tmp_path: Path):
    import signal
    import time

    pidfile = tmp_path / "child.pid"
    child = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    driver = (
        "import sys; from pathlib import Path; from plumbcode.runner import run_subprocess; "
        f"out = run_subprocess([sys.executable, '-c', {child!r}], cwd=Path({str(tmp_path)!r}), timeout_seconds=120); "
        "print('interrupted' if out.interrupted else 'not')"
    )
    proc = subprocess.Popen([sys.executable, "-c", driver], stdout=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 20
    while not pidfile.exists() or not pidfile.read_text():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    child_pid = int(pidfile.read_text())
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=20)
    assert out.strip() == "interrupted"
    deadline = time.monotonic() + 10
    while True:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        assert time.monotonic() < deadline, "provider survived PlumbCode"
        time.sleep(0.05)


# ── PC-22: PATH entries inside the checkout are skipped ──────────────────────

def test_path_entries_inside_the_workspace_or_relative_are_skipped(tmp_path: Path, monkeypatch):
    ws = tmp_path / "ws"
    planted = ws / "node_modules" / ".bin"
    planted.mkdir(parents=True)
    name = "plumbplanted" + (".cmd" if os.name == "nt" else "")
    (planted / name).write_text("echo hi\n", encoding="utf-8")
    (planted / name).chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(planted), os.path.join(".", "node_modules", ".bin")]))
    monkeypatch.chdir(ws)
    assert runner.resolve_executable("plumbplanted", ws) is None


# ── PC-23 / PC-24 ───────────────────────────────────────────────────────────

def test_handover_skips_providers_the_loop_found_missing(tmp_path: Path):
    engine = SessionEngine(tmp_path, router=ProviderRouter(tmp_path, config=ProjectConfig.default()))
    engine.start_session(goal="g", plan_steps=["s"])
    _, nxt = engine.handover(unavailable={"codex"})
    assert nxt.name == "opencode"  # claude-code limited, codex missing, kimi-code manual-only


def test_ollama_needs_its_cli_as_well_as_the_server(monkeypatch):
    monkeypatch.setattr("plumbcode.providers.resolve_executable", lambda cmd, cwd=None: None)
    ok, reason = OllamaAdapter().check_available()
    assert ok is False and "not found on PATH" in reason


# ── PC-30 / PC-31 ───────────────────────────────────────────────────────────

def test_terminal_escapes_are_stripped_from_printed_briefs():
    raw = "ok\x1b]0;pwned title\x07 \x1b]8;;http://evil\x1b\\link\x1b]8;;\x1b\\ \x1b[31mred\x1b[0m\nnext"
    assert clean_multiline(raw) == "ok link red\nnext"


def test_one_run_per_workspace(tmp_path: Path):
    with workspace_lock(tmp_path):
        code = (
            "import sys; from pathlib import Path; from plumbcode.checkpoint import workspace_lock\n"
            "try:\n    workspace_lock(Path(sys.argv[1])).__enter__()\nexcept Exception as e:\n"
            "    print(type(e).__name__)\nelse:\n    print('acquired')"
        )
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True)
        assert out.stdout.strip() == "WorkspaceBusyError"
    with workspace_lock(tmp_path):  # released afterwards
        pass
    assert issubclass(WorkspaceBusyError, RuntimeError)


def test_record_cmd_accepts_documented_statuses(tmp_path: Path):
    base = _base(tmp_path)
    main(base + ["init"])
    main(base + ["start", "--goal", "g"])
    assert main(base + ["checkpoint", "--record-cmd", "pytest", "1", "failed", "1 failed"]) == 0
    assert CheckpointStore(tmp_path).load().command_outcomes[-1] == CommandOutcome(
        command="pytest", exit_code=1, status="failed", summary="1 failed",
        timestamp=CheckpointStore(tmp_path).load().command_outcomes[-1].timestamp,
    )


def test_busy_workspace_exits_3(tmp_path: Path, monkeypatch, capsys):
    from plumbcode import cli

    def busy(_args):
        raise WorkspaceBusyError("Another `plumbcode run` is already running")

    monkeypatch.setattr(cli, "_cmd_status", busy)
    assert main(["status", "--workspace", str(tmp_path)]) == 3
    assert "already running" in capsys.readouterr().err
