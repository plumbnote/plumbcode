"""Milestone C tests: plumbcode doctor, session/handover ledger & report, and pre/post-handover hooks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from plumbcode.cli import main
from plumbcode.doctor import render_doctor_report, run_doctor
from plumbcode.engine import SessionEngine
from plumbcode.hooks import run_hooks
from plumbcode.ledger import LedgerEntry, LedgerStore
from plumbcode.models import ProjectConfig, ProviderResult
from plumbcode.plumbcenter import KEYRING_SERVICE_NAME
from plumbcode.providers import ProviderAdapter, ProviderRouter, save_config


class _FakeKeyring:
    def __init__(self, store: dict[tuple[str, str], str]) -> None:
        self._store = store

    def get_password(self, service: str, account: str) -> str | None:
        return self._store.get((service, account))


class TestDoctorDiagnostics:
    def test_doctor_checks_plumbcenter_keyring_and_cooldowns_without_leaking(
        self, tmp_path: Path, monkeypatch
    ):
        ws = tmp_path / "repo"
        ws.mkdir()
        main(["--workspace", str(ws), "init"])

        home = tmp_path / "plumbnote-home"
        home.mkdir()
        pc_file = home / "providers.json"
        pc_file.write_text(
            json.dumps(
                {
                    "providers": {
                        "openai": {
                            "enabled": True,
                            "base_url": "https://api.openai.com/v1",
                            "secret": "keyring",
                        },
                        "groq": {
                            "enabled": True,
                            "base_url": "https://api.groq.com/openai/v1",
                            "secret": "keyring",
                        },
                        "ollama": {
                            "enabled": True,
                            "base_url": "http://127.0.0.1:11434",
                            "default_model": "qwen2.5-coder:14b",
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        router = ProviderRouter(ws)
        router.mark_rate_limited("claude-code", reason="usage limit", cooldown_seconds=600)

        fake_kr = _FakeKeyring({(KEYRING_SERVICE_NAME, "provider.openai"): "sk-super-secret-doctor-test"})
        monkeypatch.delenv("GROQ_API_KEY", raising=False)

        report = run_doctor(ws, providers_json=pc_file, keyring_module=fake_kr)
        assert report.ok is True
        text = render_doctor_report(report, use_color=False)
        assert "sk-super-secret-doctor-test" not in text
        assert "credential present" in text
        assert "cooling down" in text
        assert "PlumbCode doctor" in text

    def test_doctor_cli_json_and_error_exit_on_malformed_providers_json(
        self, tmp_path: Path, capsys
    ):
        ws = tmp_path / "repo"
        ws.mkdir()
        main(["--workspace", str(ws), "init"])

        bad_pc = tmp_path / "bad_providers.json"
        bad_pc.write_text("{not valid json", encoding="utf-8")
        capsys.readouterr()

        rc = main(
            [
                "--workspace",
                str(ws),
                "doctor",
                "--plumbcenter-file",
                str(bad_pc),
                "--json",
            ]
        )
        assert rc == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False
        assert payload["summary"]["error"] >= 1


class TestLedgerAndReportExport:
    def test_engine_records_ledger_and_redacts_secrets(self, tmp_path: Path):
        fake_key = "sk-proj-LedgerSecretTest1234567890"
        router = ProviderRouter(tmp_path, config=ProjectConfig.default())
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(goal="Ledger test", plan_steps=["Finish"])
        engine.handover(
            session_id=cp.session_id,
            reason=f"quota exceeded with {fake_key}",
            cooldown_seconds=120,
        )

        ledger = LedgerStore(tmp_path)
        raw = ledger.ledger_path.read_text(encoding="utf-8")
        assert fake_key not in raw
        assert "[REDACTED]" in raw

        summary = ledger.summarize(session_id=cp.session_id)
        assert summary["total_sessions"] == 1
        assert summary["handovers"] == 1
        assert summary["total_cooldown_seconds"] == 120

        md = ledger.export_markdown(session_id=cp.session_id)
        assert "# PlumbCode Session & Handover Report" in md
        assert "`claude-code`" in md
        assert "`codex`" in md
        assert fake_key not in md

    def test_cli_report_json_markdown_and_output_file(self, tmp_path: Path, capsys):
        ws = tmp_path / "repo"
        ws.mkdir()
        main(["--workspace", str(ws), "init"])
        main(["--workspace", str(ws), "start", "--goal", "Report CLI test", "--plan", "Step 1"])
        main(["--workspace", str(ws), "handover", "--reason", "rate limit", "--cooldown", "90"])
        capsys.readouterr()

        assert main(["--workspace", str(ws), "report", "--format", "json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["handovers"] == 1
        assert payload["total_cooldown_seconds"] == 90

        out_md = tmp_path / "report.md"
        assert (
            main(
                [
                    "--workspace",
                    str(ws),
                    "report",
                    "--format",
                    "markdown",
                    "--output",
                    str(out_md),
                ]
            )
            == 0
        )
        assert out_md.exists()
        assert "## Handover History" in out_md.read_text(encoding="utf-8")


class TestPreAndPostHandoverHooks:
    def test_pre_and_post_handover_hooks_execute_with_env_and_log_to_ledger(self, tmp_path: Path):
        ws = tmp_path / "repo"
        ws.mkdir()
        hook_script = ws / "record_hook.py"
        log_file = ws / "hook_events.jsonl"
        hook_script.write_text(
            "import json, os, pathlib\n"
            f"p = pathlib.Path({str(log_file)!r})\n"
            "entry = {\n"
            "  'hook': os.environ.get('PLUMBCODE_HOOK'),\n"
            "  'session': os.environ.get('PLUMBCODE_SESSION_ID'),\n"
            "  'from': os.environ.get('PLUMBCODE_FROM_PROVIDER'),\n"
            "  'to': os.environ.get('PLUMBCODE_TO_PROVIDER'),\n"
            "  'reason': os.environ.get('PLUMBCODE_HANDOVER_REASON'),\n"
            "}\n"
            "with p.open('a', encoding='utf-8') as f:\n"
            "  f.write(json.dumps(entry) + '\\n')\n",
            encoding="utf-8",
        )

        cfg = ProjectConfig.default()
        cmd = f'"{sys.executable}" "{hook_script}"'
        cfg.hooks = {
            "pre_handover": [cmd],
            "post_handover": [cmd],
        }
        save_config(ws, cfg)

        router = ProviderRouter(ws, config=cfg)
        engine = SessionEngine(ws, router=router)
        cp = engine.start_session(goal="Hook test", plan_steps=["Step 1"])
        cp2, next_provider = engine.handover(
            session_id=cp.session_id,
            reason="usage window closed",
            cooldown_seconds=300,
        )

        assert next_provider is not None
        assert next_provider.name == "codex"
        events = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        assert [e["hook"] for e in events] == ["pre_handover", "post_handover"]
        assert all(e["from"] == "claude-code" and e["to"] == "codex" for e in events)
        assert all(e["session"] == cp2.session_id for e in events)

        summary = LedgerStore(ws).summarize(session_id=cp.session_id)
        assert summary["hook_runs"] == 2

    def test_hook_redacts_secrets_and_handles_failure_resiliently(self, tmp_path: Path):
        fake_key = "sk-proj-HookStdoutLeak1234567890abcd"
        fail_script = tmp_path / "fail_hook.py"
        fail_script.write_text(
            f"import sys; sys.stderr.write('failed with {fake_key}\\n'); sys.exit(2)\n",
            encoding="utf-8",
        )
        outcomes = run_hooks(
            "pre_handover",
            [f'"{sys.executable}" "{fail_script}"'],
            tmp_path,
            session_id="s-1",
            from_provider="claude-code",
            to_provider="codex",
            reason="quota",
        )
        assert len(outcomes) == 1
        assert outcomes[0].passed is False
        assert outcomes[0].exit_code == 2
        assert fake_key not in outcomes[0].stderr_tail
        assert "[REDACTED]" in outcomes[0].stderr_tail


class TestPR7ReviewerRegressions:
    def test_doctor_handles_malformed_config_json_and_non_dict_hooks(self, tmp_path: Path):
        ws1 = tmp_path / "bad-json"
        (ws1 / ".plumbcode").mkdir(parents=True)
        (ws1 / ".plumbcode" / "config.json").write_text("{broken json", encoding="utf-8")
        rep1 = run_doctor(ws1)
        assert rep1.ok is False
        assert any(c.category == "config" and c.status == "error" for c in rep1.checks)

        ws2 = tmp_path / "non-dict-hooks"
        (ws2 / ".plumbcode").mkdir(parents=True)
        (ws2 / ".plumbcode" / "config.json").write_text(
            json.dumps({"provider_order": ["claude-code"], "hooks": ["not-a-dict"]}),
            encoding="utf-8",
        )
        rep2 = run_doctor(ws2)
        assert rep2.ok is True

    def test_doctor_probe_endpoints_handles_bad_port_gracefully(self, tmp_path: Path):
        ws = tmp_path / "repo"
        ws.mkdir()
        pc_file = tmp_path / "providers.json"
        pc_file.write_text(
            json.dumps(
                {
                    "providers": {
                        "openai": {
                            "enabled": True,
                            "base_url": "https://example.invalid:99999",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        report = run_doctor(ws, providers_json=pc_file, probe_endpoints=True)
        assert report.ok is True
        ep_checks = [c for c in report.checks if c.category == "endpoint" and c.name == "openai"]
        assert len(ep_checks) == 1
        assert ep_checks[0].status == "warn"
        assert "unreachable" in ep_checks[0].detail

    def test_non_executable_hook_does_not_abort_handover(self, tmp_path: Path):
        ws = tmp_path / "repo"
        ws.mkdir()
        non_exec = ws / "not_executable.txt"
        non_exec.write_text("plain text file, not a valid executable", encoding="utf-8")

        cfg = ProjectConfig.default()
        cfg.hooks = {"pre_handover": [f'"{non_exec}"']}
        save_config(ws, cfg)

        router = ProviderRouter(ws, config=cfg)
        engine = SessionEngine(ws, router=router)
        cp = engine.start_session(goal="Resilient hook handover", plan_steps=["Step 1"])
        cp2, next_provider = engine.handover(
            session_id=cp.session_id,
            reason="quota",
            cooldown_seconds=120,
        )
        assert next_provider is not None
        assert next_provider.name == "codex"
        assert cp2.active_provider == "codex"
        summary = LedgerStore(ws).summarize(session_id=cp.session_id)
        assert summary["hook_runs"] == 1
        assert summary["handovers"] == 1

    def test_unavailable_cli_skip_records_ledger_and_runs_hooks(self, tmp_path: Path):
        ws = tmp_path / "repo"
        ws.mkdir()
        hook_log = ws / "skip_hooks.txt"
        hook_script = ws / "log_skip.py"
        hook_script.write_text(
            "import os, pathlib\n"
            f"with pathlib.Path({str(hook_log)!r}).open('a', encoding='utf-8') as f:\n"
            "  f.write(os.environ.get('PLUMBCODE_HOOK', '') + '\\n')\n",
            encoding="utf-8",
        )

        cfg = ProjectConfig.default()
        cfg.hooks = {
            "pre_handover": [f'"{sys.executable}" "{hook_script}"'],
            "post_handover": [f'"{sys.executable}" "{hook_script}"'],
        }
        save_config(ws, cfg)

        class MissingAdapter(ProviderAdapter):
            name = "claude-code"
            display_name = "Claude Code"

            def check_available(self):
                return False, "CLI not found"

        class ReadyAdapter(ProviderAdapter):
            name = "codex"
            display_name = "Codex"

            def check_available(self):
                return True, ""

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(provider="codex", status="completed", summary="Done")

        router = ProviderRouter(ws, config=cfg)
        engine = SessionEngine(ws, router=router)
        cp = engine.start_session(goal="Skip CLI with ledger and hooks", plan_steps=["Step 1"])
        final_cp, _ = engine.run_with_handover(
            cp,
            {"claude-code": MissingAdapter(), "codex": ReadyAdapter()},
        )
        assert final_cp.status == "unverified"
        assert final_cp.active_provider == "codex"
        assert hook_log.read_text(encoding="utf-8").splitlines() == [
            "pre_handover",
            "post_handover",
        ]
        summary = LedgerStore(ws).summarize(session_id=cp.session_id)
        assert summary["handovers"] == 1
        assert summary["hook_runs"] == 2


def test_markdown_report_escapes_pipes_and_newlines_in_reason(tmp_path: Path) -> None:
    ledger = LedgerStore(tmp_path)
    ledger.append(
        LedgerEntry(
            timestamp="2026-11-30T00:00:00+00:00",
            session_id="s1",
            event_type="handover",
            from_provider="claude",
            to_provider="codex",
            reason="rate limit | retry\nlater",
        )
    )
    row = [line for line in ledger.export_markdown().splitlines() if "`claude`" in line][0]
    assert r"rate limit \| retry later" in row
    assert row.count(" | ") == 5  # 6 columns, the escaped pipe is not a separator
