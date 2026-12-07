"""MVP hardening: failure classification, redaction, verification, bounded loops, durable checkpoints."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from plumbcode.checkpoint import CheckpointStore, redact_secrets
from plumbcode.engine import SessionEngine
from plumbcode.models import ProjectConfig, ProviderConfig, ProviderResult
from plumbcode.providers import ClaudeCodeAdapter, OllamaAdapter, ProviderAdapter, ProviderRouter
from plumbcode.quota import classify_failure, detect_quota_signal, parse_retry_after
from plumbcode.runner import SubprocessOutcome

# (provider, exit code, realistic CLI output, expected kind, expected retry-after seconds)
FAILURE_SAMPLES = [
    # --- real usage / rate limits -------------------------------------------------
    ("claude-code", 1, "Claude AI usage limit reached|1765238400", "quota", None),
    ("claude-code", 1, "5-hour limit reached ∙ resets 3pm", "quota", None),
    ("claude-code", 1, "You've hit your session limit · resets 3:45pm (Europe/Athens)", "quota", None),
    ("claude-code", 1, "Weekly limit reached ∙ resets Mon 9am", "quota", None),
    ("claude-code", 1, "Credit balance is too low", "quota", None),
    (
        "claude-code",
        1,
        'API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":'
        '"This request would exceed your organization\'s rate limit of 30,000 input tokens per minute"}}',
        "quota",
        None,
    ),
    (
        "codex",
        1,
        "ERROR: You've hit your usage limit. Upgrade to Pro or try again in 3 hours 12 minutes.",
        "quota",
        3 * 3600 + 12 * 60,
    ),
    ("codex", 1, "stream error: exceeded retry limit, last status: 429 Too Many Requests", "quota", None),
    (
        "codex",
        1,
        "Rate limit reached for gpt-5 in organization org-abc on tokens per min (TPM): "
        "Limit 30000, Used 29500, Requested 1200. Please try again in 1.2s.",
        "quota",
        2,
    ),
    ("kimi-code", 1, "Error: Kimi Code membership limit reached, resets in 45 minutes", "quota", 45 * 60),
    ("opencode", 1, "429 RESOURCE_EXHAUSTED: Quota exceeded for quota metric 'Generate Content API requests per minute'", "quota", None),
    ("opencode", 1, "ProviderError: Rate limit exceeded: free-models-per-min. Retry-After: 90", "quota", 90),
    ("ollama", 1, "Error: model requires more system memory (10.2 GiB) than is available (7.9 GiB)", "quota", None),
    # --- authentication failures: never a cooldown --------------------------------
    ("claude-code", 1, "Invalid API key · Please run /login", "auth", None),
    ("claude-code", 1, 'API Error: 401 {"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}', "auth", None),
    ("claude-code", 1, "OAuth token has expired. Please run /login", "auth", None),
    ("codex", 1, "ERROR: Not logged in. Run `codex login` first.", "auth", None),
    ("codex", 1, "unexpected status 401 Unauthorized: Incorrect API key provided", "auth", None),
    ("kimi-code", 1, "LLM not set. Login required: run `kimi login`", "auth", None),
    # --- network problems ----------------------------------------------------------
    ("claude-code", 1, "API Error: Connection error.", "network", None),
    ("claude-code", 1, "Error: getaddrinfo ENOTFOUND api.anthropic.com", "network", None),
    ("codex", 1, "stream error: error sending request for url (https://api.openai.com/v1/responses)", "network", None),
    ("opencode", 1, "TypeError: fetch failed\n  cause: Error: connect ECONNREFUSED 127.0.0.1:4096", "network", None),
    ("ollama", 1, "Error: could not connect to ollama app, is it running?", "network", None),
    ("kimi-code", 1, "httpx.ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", "network", None),
    # --- ordinary errors -------------------------------------------------------------
    ("claude-code", 1, 'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}', "error", None),
    ("claude-code", 1, "Error: unknown option '--frobnicate'", "error", None),
    ("codex", 2, "error: unexpected argument '--bogus' found", "error", None),
    ("codex", 1, "Traceback (most recent call last):\n  File \"x.py\", line 1\nValueError: boom", "error", None),
    ("opencode", 1, "Error: the rate limiter module failed to import; rate limiting tests skipped", "error", None),
    ("ollama", 1, 'Error: pull model manifest: file does not exist', "error", None),
    ("codex", 0, "Done. I added rate limit handling and a 429 retry path.", "ok", None),
]


@pytest.mark.parametrize("provider,exit_code,output,kind,retry", FAILURE_SAMPLES)
def test_failure_classification_table(provider, exit_code, output, kind, retry):
    assert classify_failure(provider, output, exit_code) == kind
    assert detect_quota_signal(provider, output, exit_code).detected is (kind == "quota")
    if retry is not None:
        assert parse_retry_after(output) == retry


def _adapter_result(adapter: ProviderAdapter, exit_code: int, stdout: str = "", stderr: str = "") -> ProviderResult:
    return adapter._outcome_to_result(
        SubprocessOutcome(command=["x"], exit_code=exit_code, stdout=stdout, stderr=stderr)
    )


def test_auth_and_network_failures_are_errors_with_actionable_reason():
    adapter = ClaudeCodeAdapter()
    auth = _adapter_result(adapter, 1, stderr="Invalid API key · Please run /login")
    assert auth.status == "error" and auth.cooldown_seconds is None
    assert auth.summary.startswith("Authentication failure")
    net = _adapter_result(adapter, 1, stderr="Error: getaddrinfo ENOTFOUND api.anthropic.com")
    assert net.status == "error" and net.summary.startswith("Network problem")


def test_early_model_text_about_rate_limits_is_not_a_quota_signal():
    """Only the output tail is scanned: the model discussing rate limits must not cause a handover."""
    chatter = "I will now implement the rate limit middleware and handle HTTP 429.\n" + ("x" * 80 + "\n") * 40
    result = _adapter_result(ClaudeCodeAdapter(), 1, stdout=chatter, stderr="SyntaxError: invalid syntax")
    assert result.status == "error"


def test_ollama_bind_address_is_dialled_on_loopback(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11434")
    assert OllamaAdapter()._server_url() == "http://127.0.0.1:11434"


# ── Redaction ────────────────────────────────────────────────────────────────

REDACTION_SAMPLES = [
    ("token=abcdef1234567890", "abcdef1234567890"),
    ("secret: hunter2hunter2", "hunter2hunter2"),
    ("OPENAI_API_KEY=sk-proj-abcdefghijklmnop1234", "sk-proj-abcdefghijklmnop1234"),
    ('DB_PASSWORD="correcthorsebattery"', "correcthorsebattery"),
    ("mytool --api-key ZXCVBNM1234567 --verbose", "ZXCVBNM1234567"),
    ("postgres://admin:s3cretpw@db.internal:5432/app", "s3cretpw"),
    ("aws_access_key_id AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
    ("+-----BEGIN RSA PRIVATE KEY-----\n+MIIEowIBAAKCAQEA\n+-----END RSA PRIVATE KEY-----", "MIIEowIBAAKCAQEA"),
    ("Authorization: Bearer abcdefghijklmnopqrstuv", "abcdefghijklmnopqrstuv"),
    ("SLACK=xoxb-123456789012-abcdefghij", "xoxb-123456789012-abcdefghij"),
]

CODE_NOT_SECRETS = [
    'api_key = os.environ.get("OPENAI_API_KEY")',
    "api_key = settings.openai_key",
    "max_tokens=4096",
    "password: str = Field(default=None)",
    "token: ${{ secrets.GITHUB_TOKEN }}",
    "git clone https://github.com/plumbnote/plumbcode.git",
]


@pytest.mark.parametrize("text,secret", REDACTION_SAMPLES)
def test_redacts_secret_formats(text, secret):
    cleaned = redact_secrets(text)
    assert secret not in cleaned and "[REDACTED]" in cleaned


@pytest.mark.parametrize("text", CODE_NOT_SECRETS)
def test_does_not_mangle_ordinary_code(text):
    assert redact_secrets(text) == text


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _two_provider_config(**kwargs) -> ProjectConfig:
    return ProjectConfig(
        provider_order=["a", "b"],
        providers={
            "a": ProviderConfig(name="a", display_name="A"),
            "b": ProviderConfig(name="b", display_name="B"),
        },
        **kwargs,
    )


class _Scripted(ProviderAdapter):
    """In-process test double: returns canned results, optionally running a side effect first."""

    def __init__(self, name: str, results: list[ProviderResult], effect=None) -> None:
        super().__init__()
        self.name = name
        self.results = results
        self.effect = effect
        self.calls = 0

    def check_available(self):
        return True, ""

    def execute(self, checkpoint, workspace_dir):
        self.calls += 1
        if self.effect:
            self.effect(checkpoint, workspace_dir)
        return self.results[min(self.calls, len(self.results)) - 1]


def test_secrets_in_diff_env_file_and_goal_never_reach_checkpoint_or_brief(tmp_path: Path):
    _git(tmp_path, "init")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".env").write_text("PLACEHOLDER=1\n", encoding="utf-8")
    _git(tmp_path, "add", "-f", ".")
    _git(tmp_path, "commit", "-m", "init")
    (tmp_path / "app.py").write_text('x = 1\nSTRIPE_SECRET_KEY = "sk-live-abcdefghijklmnop1234"\n', encoding="utf-8")
    (tmp_path / ".env").write_text("WEIRD_VENDOR_CREDENTIAL=zz-opaque-vendor-value-999\n", encoding="utf-8")

    config = _two_provider_config()
    engine = SessionEngine(tmp_path, router=ProviderRouter(tmp_path, config=config))
    cp = engine.start_session(goal="Deploy with token=ghp_abcdefghijklmnopqrstuvwx", plan_steps=["one"])
    cp, _ = engine.handover(reason="limit; env dump: ANTHROPIC_API_KEY=sk-ant-abcdefghijklmnop1234")

    stored = (tmp_path / ".plumbcode" / "checkpoints" / f"{cp.session_id}.json").read_text(encoding="utf-8")
    prompt = ClaudeCodeAdapter().build_handover_prompt(cp, tmp_path)
    ledger = (tmp_path / ".plumbcode" / "ledger.jsonl").read_text(encoding="utf-8")
    for blob in (stored, prompt, ledger):
        assert "sk-live-abcdefghijklmnop1234" not in blob
        assert "ghp_abcdefghijklmnopqrstuvwx" not in blob
        assert "sk-ant-abcdefghijklmnop1234" not in blob
        # .env content is excluded from the diff entirely, even for formats no pattern knows.
        assert "zz-opaque-vendor-value-999" not in blob
    assert ".env" in cp.workspace.changed_files
    assert "app.py" in prompt and "STRIPE_SECRET_KEY" in prompt


# ── Engine: verification, bounded loops, durable progress ────────────────────

def _engine(tmp_path: Path, adapters: dict, **config_kwargs) -> tuple[SessionEngine, dict]:
    config = _two_provider_config(**config_kwargs)
    router = ProviderRouter(tmp_path, config=config, adapters=adapters)
    return SessionEngine(tmp_path, router=router), adapters


def _verify_cmd(tmp_path: Path) -> str:
    """A real command that passes only once `fixed.flag` exists in the workspace."""
    script = tmp_path / "check.py"
    script.write_text(
        "import pathlib, sys\n"
        "ok = pathlib.Path('fixed.flag').exists()\n"
        "print('OK' if ok else 'AssertionError: expected fixed.flag')\n"
        "sys.exit(0 if ok else 1)\n",
        encoding="utf-8",
    )
    return f'"{sys.executable}" check.py' if os.name == "nt" else f"'{sys.executable}' check.py"


def test_completion_is_not_accepted_when_verification_fails(tmp_path: Path):
    liar = _Scripted("a", [ProviderResult(provider="a", status="completed", summary="all done!")])
    engine, _ = _engine(tmp_path, {"a": liar}, verify_command=_verify_cmd(tmp_path))
    cp = engine.start_session(goal="g", plan_steps=["fix it"])
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters())
    assert final.status == "paused"
    assert "verification failed" in final.pause_reason
    assert final.plan[0].status != "completed"
    assert final.command_outcomes[-1].status == "failed"
    assert "expected fixed.flag" in final.command_outcomes[-1].summary


def test_quota_handover_records_real_failing_then_passing_evidence(tmp_path: Path):
    limited = _Scripted("a", [ProviderResult(provider="a", status="quota_limited", summary="usage limit reached")])
    fixer = _Scripted(
        "b",
        [ProviderResult(provider="b", status="completed", summary="fixed")],
        effect=lambda cp, ws: (ws / "fixed.flag").write_text("1", encoding="utf-8"),
    )
    engine, _ = _engine(tmp_path, {"a": limited, "b": fixer}, verify_command=_verify_cmd(tmp_path))
    cp = engine.start_session(goal="g", plan_steps=["fix it"])
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters())
    assert final.status == "completed" and final.active_provider == "b"
    verify_runs = [o for o in final.command_outcomes if o.summary.startswith("[verify]")]
    assert [o.status for o in verify_runs] == ["failed", "passed"]
    assert all(step.status == "completed" for step in final.plan)


def test_unverified_completion_is_labelled(tmp_path: Path):
    done = _Scripted("a", [ProviderResult(provider="a", status="completed", summary="done")])
    engine, _ = _engine(tmp_path, {"a": done})
    cp = engine.start_session(goal="g", plan_steps=["s"])
    engine.store.record_command(
        cp, __import__("plumbcode.models", fromlist=["CommandOutcome"]).CommandOutcome("x", 0, "passed", "ran")
    )
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters())
    assert final.status == "completed"
    assert "exit code only" in final.command_outcomes[-1].summary


def test_progress_status_cannot_loop_forever(tmp_path: Path):
    spinner = _Scripted("a", [ProviderResult(provider="a", status="progress", summary="still going")])
    engine, _ = _engine(tmp_path, {"a": spinner})
    cp = engine.start_session(goal="g", plan_steps=["s"])
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters(), max_runs=5)
    assert spinner.calls == 5
    assert final.status == "paused" and "Maximum provider runs" in final.pause_reason


def test_quota_ping_pong_is_bounded_by_max_handovers(tmp_path: Path):
    """Both providers stay limited with a 1s retry-after, so each becomes eligible again immediately."""
    import time

    def wait(cp, ws):
        time.sleep(1.1)

    limited = ProviderResult(provider="x", status="quota_limited", summary="rate limit", cooldown_seconds=1)
    a, b = _Scripted("a", [limited], effect=wait), _Scripted("b", [limited], effect=wait)
    engine, _ = _engine(tmp_path, {"a": a, "b": b})
    cp = engine.start_session(goal="g", plan_steps=["s"])
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters(), max_handovers=3)
    assert final.status == "paused"
    assert a.calls + b.calls <= 4
    assert len(final.handover_history) == 3


def test_progress_recorded_by_the_provider_survives_the_run(tmp_path: Path):
    """A provider that calls `plumbcode checkpoint` mid-run must not have its update overwritten."""

    def record(cp, ws):
        store = CheckpointStore(ws)
        on_disk = store.load(cp.session_id)
        store.update_step(on_disk, "step-0", "completed")
        on_disk.decisions.append("keep the public signature")
        store.save(on_disk)

    limited = _Scripted("a", [ProviderResult(provider="a", status="quota_limited", summary="usage limit reached")], effect=record)
    paused = _Scripted("b", [ProviderResult(provider="b", status="paused_for_review", summary="review")])
    engine, _ = _engine(tmp_path, {"a": limited, "b": paused})
    cp = engine.start_session(goal="g", plan_steps=["reproduce", "fix"])
    final, _ = engine.run_with_handover(cp, engine.router.get_adapters())
    assert final.plan[0].status == "completed" and final.plan[1].status == "pending"
    assert "keep the public signature" in final.decisions
    assert "keep the public signature" in engine.store.render_handover_brief(final)


def test_checkpoint_survives_a_crash_during_save(tmp_path: Path, monkeypatch):
    store = CheckpointStore(tmp_path)
    cp = store.create("original goal", ["s"])
    store.save(cp)

    def crash(src, dst):
        raise OSError("simulated power loss")

    cp.goal = "half-written goal"
    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        store.save(cp)
    monkeypatch.undo()

    recovered = CheckpointStore(tmp_path).load()
    assert recovered.goal == "original goal"
    json.loads((tmp_path / ".plumbcode" / "checkpoints" / f"{cp.session_id}.json").read_text(encoding="utf-8"))
    assert [s.session_id for s in CheckpointStore(tmp_path).list_sessions()] == [cp.session_id]
