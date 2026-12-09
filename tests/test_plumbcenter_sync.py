"""Phase 2 tests: PlumbCenter providers.json + keyring/DPAPI sync, quota signals, and failover."""

from __future__ import annotations

import json
from pathlib import Path

from plumbcode.engine import SessionEngine
from plumbcode.models import ProviderResult
from plumbcode.plumbcenter import (
    KEYRING_SERVICE_NAME,
    default_providers_path,
    has_plumbcenter_secret,
    load_plumbcenter_providers,
    plumbnote_home,
    recommend_plumbcode_config,
)
from plumbcode.providers import ProviderAdapter, ProviderRouter
from plumbcode.quota import detect_quota_signal


class _FakeKeyring:
    def __init__(self, store: dict[tuple[str, str], str]) -> None:
        self._store = store

    def get_password(self, service: str, account: str) -> str | None:
        return self._store.get((service, account))


class TestPlumbCenterSchemaAndKeyringSync:
    def test_plumbnote_home_env_override(self, tmp_path: Path, monkeypatch):
        custom_home = tmp_path / "custom-plumbnote"
        custom_home.mkdir()
        monkeypatch.setenv("PLUMBNOTE_HOME", str(custom_home))

        assert plumbnote_home() == custom_home.resolve()
        assert default_providers_path() == (custom_home / "providers.json").resolve()

        (custom_home / "providers.json").write_text(
            json.dumps(
                {
                    "providers": {
                        "openai": {
                            "enabled": True,
                            "base_url": "https://api.openai.com/v1",
                            "default_model": "gpt-4.1-mini",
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
        loaded = load_plumbcenter_providers()
        assert set(loaded.keys()) == {"openai", "ollama"}
        assert loaded["openai"]["secret"] == "keyring"
        assert loaded["openai"]["base_url"] == "https://api.openai.com/v1"
        assert loaded["ollama"]["default_model"] == "qwen2.5-coder:14b"

    def test_sanitizes_base_url_with_embedded_credentials_and_raw_secrets(self, tmp_path: Path):
        pfile = tmp_path / "providers.json"
        pfile.write_text(
            json.dumps(
                {
                    "providers": {
                        "openai": {
                            "enabled": True,
                            "base_url": "https://user:supersecret@api.openai.com/v1",
                            "secret": "sk-raw-secret-must-be-dropped",
                            "api_key": "sk-also-dropped",
                        },
                        "ollama": {
                            "enabled": True,
                            "base_url": "http://192.168.1.50:11434",
                            "default_model": "llama3.2",
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        loaded = load_plumbcenter_providers(pfile)
        assert "base_url" not in loaded["openai"]
        assert "secret" not in loaded["openai"]
        assert "api_key" not in loaded["openai"]
        # Non-loopback http base_url is rejected
        assert "base_url" not in loaded["ollama"]

    def test_has_plumbcenter_secret_checks_keyring_dpapi_and_env_without_leaking(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)

        fake_kr = _FakeKeyring({(KEYRING_SERVICE_NAME, "provider.openai"): "sk-live-secret-123"})

        # 1. Keyring hit
        assert has_plumbcenter_secret("openai", home=tmp_path, keyring_module=fake_kr) is True
        # 2. Missing key
        assert has_plumbcenter_secret("anthropic", home=tmp_path, keyring_module=fake_kr) is False

        # 3. DPAPI file fallback
        secrets_dir = tmp_path / "secrets"
        secrets_dir.mkdir()
        (secrets_dir / "provider.anthropic.dpapi").write_bytes(b"encrypted-dpapi-blob")
        assert has_plumbcenter_secret("anthropic", home=tmp_path, keyring_module=fake_kr) is True

        # 4. Env var fallback
        monkeypatch.setenv("GROQ_API_KEY", "gsk-secret-456")
        assert has_plumbcenter_secret("groq", home=tmp_path, keyring_module=fake_kr) is True

        # Verify recommend_plumbcode_config notes never contain any secret value
        loaded = {
            "openai": {"enabled": True, "secret": "keyring"},
            "anthropic": {"enabled": True, "secret": "keyring"},
            "groq": {"enabled": True, "secret": "keyring"},
        }
        cfg, notes = recommend_plumbcode_config(
            loaded, check_secrets=True, home=tmp_path, keyring_module=fake_kr
        )
        joined = "\n".join(notes)
        assert "sk-live-secret-123" not in joined
        assert "gsk-secret-456" not in joined
        assert "credential present" in joined
        assert cfg.provider_order == ["claude-code", "codex", "opencode"]

    def test_full_eight_provider_plumbcenter_catalog_failover(self, tmp_path: Path):
        pfile = tmp_path / "providers.json"
        pfile.write_text(
            json.dumps(
                {
                    "providers": {
                        "anthropic": {"enabled": True, "default_model": "claude-sonnet-4-20250514", "secret": "keyring"},
                        "openai": {"enabled": True, "default_model": "gpt-4.1-mini", "secret": "keyring"},
                        "gemini": {"enabled": True, "default_model": "gemini-2.5-flash", "secret": "keyring"},
                        "openrouter": {"enabled": True, "default_model": "openai/gpt-4.1-mini", "secret": "keyring"},
                        "groq": {"enabled": True, "default_model": "llama-3.3-70b-versatile", "secret": "keyring"},
                        "zai": {"enabled": True, "default_model": "glm-4.6", "secret": "keyring"},
                        "kilo": {"enabled": True, "default_model": "kilo-auto/efficient", "secret": "keyring"},
                        "ollama": {"enabled": True, "default_model": "qwen2.5-coder:14b"},
                    }
                }
            ),
            encoding="utf-8",
        )
        loaded = load_plumbcenter_providers(pfile)
        cfg, _ = recommend_plumbcode_config(loaded)
        assert cfg.provider_order == ["claude-code", "codex", "opencode", "ollama"]
        assert cfg.providers["ollama"].model == "qwen2.5-coder:14b"

        class FailoverAdapter(ProviderAdapter):
            def __init__(self, name: str, status: str, summary: str):
                super().__init__()
                self.name = name
                self.display_name = name
                self._status = status
                self._summary = summary

            def check_available(self):
                return True, ""

            def execute(self, checkpoint, workspace_dir):
                return ProviderResult(
                    provider=self.name,
                    status=self._status,
                    summary=self._summary,
                    cooldown_seconds=300 if self._status == "quota_limited" else None,
                )

        router = ProviderRouter(tmp_path, config=cfg)
        engine = SessionEngine(tmp_path, router=router)
        cp = engine.start_session(goal="PlumbCenter failover", plan_steps=["Complete task"])
        final_cp, _ = engine.run_with_handover(
            cp,
            {
                "claude-code": FailoverAdapter("claude-code", "quota_limited", "Claude usage limit"),
                "codex": FailoverAdapter("codex", "quota_limited", "Codex 429 rate limit"),
                "opencode": FailoverAdapter("opencode", "completed", "OpenCode completed via Groq/Gemini"),
            },
        )
        assert final_cp.status == "unverified"
        assert final_cp.active_provider == "opencode"
        assert len(final_cp.handover_history) == 2


class TestPlumbCenterUpstreamQuotaSignals:
    def test_detects_gemini_groq_zai_kilo_limits(self):
        assert detect_quota_signal("opencode", "429 RESOURCE_EXHAUSTED: quota exceeded", exit_code=1).detected is True
        assert detect_quota_signal("opencode", "rate_limit_exceeded: tokens per minute (TPM)", exit_code=1).detected is True
        assert detect_quota_signal("opencode", 'Z.ai error code: "1302" concurrency limit', exit_code=1).detected is True
        assert detect_quota_signal("opencode", "Kilo gateway returned 429 rate limit", exit_code=1).detected is True
        assert detect_quota_signal("opencode", "RESOURCE_EXHAUSTED handled in tests", exit_code=0).detected is False


class TestPR3ReviewerRegressions:
    def test_malformed_base_url_does_not_crash_loader_or_wizard(self, tmp_path: Path):
        from plumbcode.wizard import run_init_wizard

        pfile = tmp_path / "providers.json"
        pfile.write_text(
            json.dumps(
                {
                    "providers": {
                        "openai": {
                            "enabled": True,
                            "base_url": "https://[broken",
                            "default_model": "gpt-4.1-mini",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        loaded = load_plumbcenter_providers(pfile)
        assert "openai" in loaded
        assert "base_url" not in loaded["openai"]

        ws = tmp_path / "ws"
        ws.mkdir()
        cfg = run_init_wizard(ws, providers_json=pfile, output_fn=lambda _: None, non_interactive=True)
        assert cfg.provider_order == ["codex"]

    def test_cli_wizard_respects_plumbnote_home_and_checks_secrets(
        self, tmp_path: Path, monkeypatch, capsys
    ):
        from plumbcode.cli import main

        home = tmp_path / "plumbnote-home"
        home.mkdir()
        (home / "providers.json").write_text(
            json.dumps(
                {
                    "providers": {
                        "openai": {"enabled": True, "secret": "keyring"},
                        "ollama": {"enabled": True, "default_model": "qwen2.5-coder:7b"},
                    }
                }
            ),
            encoding="utf-8",
        )
        secrets_dir = home / "secrets"
        secrets_dir.mkdir()
        (secrets_dir / "provider.openai.dpapi").write_bytes(b"encrypted-blob")

        monkeypatch.setenv("PLUMBNOTE_HOME", str(home))
        ws = tmp_path / "repo"
        ws.mkdir()
        rc = main(["--workspace", str(ws), "--no-color", "wizard", "--non-interactive"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "credential present" in out
        assert "codex" in out
        assert "qwen2.5-coder:7b" in out


def test_secret_lookup_reads_contract_name_first_and_legacy_name_second(tmp_path: Path, monkeypatch):
    """SU-01: PlumbCenter stores keys as `<id>`; older installs still have `provider.<id>`."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    seen: list[str] = []

    class _RecordingKeyring(_FakeKeyring):
        def get_password(self, service, account):
            seen.append(account)
            return super().get_password(service, account)

    kr = _RecordingKeyring({(KEYRING_SERVICE_NAME, "openai"): "sk-contract-name"})
    assert has_plumbcenter_secret("openai", home=tmp_path, keyring_module=kr) is True
    assert seen == ["openai"]

    empty = _FakeKeyring({})
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    # Contract name first (secrets/<id>.bin), then every legacy name.
    for name in ("anthropic.bin", "anthropic.dpapi", "provider.anthropic.bin"):
        (secrets_dir / name).write_bytes(b"blob")
        assert has_plumbcenter_secret("anthropic", home=tmp_path, keyring_module=empty) is True, name
        (secrets_dir / name).unlink()
    (secrets_dir / "anthropic.bin").write_bytes(b"")  # empty file is not a key
    assert has_plumbcenter_secret("anthropic", home=tmp_path, keyring_module=empty) is False
    (secrets_dir / "anthropic.bin").unlink()
    (secrets_dir / "provider.anthropic.dpapi").write_bytes(b"blob")
    assert has_plumbcenter_secret("anthropic", home=tmp_path, keyring_module=empty) is True
    (secrets_dir / "provider.anthropic.dpapi").unlink()
    assert has_plumbcenter_secret("anthropic", home=tmp_path, keyring_module=empty) is False
