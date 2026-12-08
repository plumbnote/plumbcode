"""Tests for the ProviderRouter and related provider functionality."""

from __future__ import annotations

import datetime
import json
import tempfile
from pathlib import Path


from plumbcode.models import (
    ProviderConfig,
    ProjectConfig,
)
from plumbcode.providers import (
    ClaudeCodeAdapter,
    CodexAdapter,
    KimiCodeAdapter,
    OllamaAdapter,
    ProviderRouter,
    load_config,
    save_config,
)


# ── Config / State file tests ───────────────────────────────────────────────


class TestLoadSaveConfig:
    def test_load_and_save_config(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            cfg = ProjectConfig.default()
            path = save_config(workspace, cfg)
            assert Path(path).exists()

            loaded = load_config(workspace)
            assert loaded.provider_order == ["claude-code", "codex", "kimi-code", "opencode", "ollama"]
            # ollama should have local=True and model="qwen2.5-coder:14b"
            assert loaded.providers["ollama"].local is True
            assert loaded.providers["ollama"].model == "qwen2.5-coder:14b"

    def test_save_config_updates_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            cfg = ProjectConfig(
                provider_order=["x"],
                providers={"y": ProviderConfig(name="y", display_name="Y")},
            )
            path = save_config(workspace, cfg)
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            assert data["providers"]["y"]["name"] == "y"

    def test_load_default_config_when_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            loaded = load_config(workspace)
            assert loaded.provider_order == ["claude-code", "codex", "kimi-code", "opencode", "ollama"]


# ── ProviderAdapter base & concrete adapters ────────────────────────────────


class TestProviderAdapters:
    def test_claude_code_available(self, monkeypatch):
        monkeypatch.setattr("plumbcode.providers.resolve_executable", lambda cmd, cwd=None: "/usr/bin/claude" if cmd == "claude" else None)
        adapter = ClaudeCodeAdapter()
        ok, reason = adapter.check_available()
        assert ok is True
        assert reason == ""

    def test_codex_available(self, monkeypatch):
        monkeypatch.setattr("plumbcode.providers.resolve_executable", lambda cmd, cwd=None: "/usr/bin/codex" if cmd == "codex" else None)
        adapter = CodexAdapter()
        ok, reason = adapter.check_available()
        assert ok is True

    def test_kimi_code_available(self, monkeypatch):
        monkeypatch.setattr("plumbcode.providers.resolve_executable", lambda cmd, cwd=None: "/usr/bin/kimi" if cmd == "kimi" else None)
        adapter = KimiCodeAdapter()
        ok, reason = adapter.check_available()
        assert ok is True

    def test_ollama_not_available_without_server(self, monkeypatch):
        monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
        adapter = OllamaAdapter()
        ok, reason = adapter.check_available()
        assert ok is False
        assert "not responding" in reason

    def test_detect_quota_limit_claude_code(self):
        adapter = ClaudeCodeAdapter()
        result = adapter.detect_quota_limit("output text", exit_code=0)
        assert result is False

    def test_detect_quota_limit_codex(self):
        adapter = CodexAdapter()
        result = adapter.detect_quota_limit("output text", exit_code=0)
        assert result is False

    def test_detect_quota_limit_kimi(self):
        adapter = KimiCodeAdapter()
        result = adapter.detect_quota_limit("output text", exit_code=0)
        assert result is False

    def test_detect_quota_limit_ollama(self):
        adapter = OllamaAdapter()
        result = adapter.detect_quota_limit("output text", exit_code=0)
        assert result is False


# ── Router: load/save states ────────────────────────────────────────────────


class TestRouterLoadSaveStates:
    def test_load_empty_states(self):
        router = ProviderRouter(Path("."))
        states = router.load_states()
        assert states == {}

    def test_save_states_creates_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            router.save_states({})
            assert router.load_states() == {}


# ── Router: is_cooling_down ─────────────────────────────────────────────────


class TestIsCoolingDown:
    def test_not_cooling_down_without_state(self):
        router = ProviderRouter(Path("."))
        cooling, remaining = router.is_cooling_down("claude-code")
        assert cooling is False
        assert remaining == 0

    def test_cooling_down_within_window(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            now = datetime.datetime.now(datetime.timezone.utc)
            router.mark_rate_limited(
                "codex",
                reason="quota exceeded",
                cooldown_seconds=300,
                now=now,
            )
            # Check within the cooldown window
            cooling, remaining = router.is_cooling_down("codex", now=now)
            assert cooling is True
            assert remaining > 0

    def test_not_cooling_down_after_expiry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            # Mark rate limited in the past
            past = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)
            router.mark_rate_limited("codex", cooldown_seconds=60, now=past)
            # Now it should not be cooling down
            cooling, remaining = router.is_cooling_down("codex")
            assert cooling is False
            assert remaining == 0


# ── Router: mark_rate_limited / clear_cooldown ───────────────────────────────


class TestMarkRateLimitedClearCooldown:
    def test_mark_rate_limited(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            state = router.mark_rate_limited("codex", reason="rate limited")
            assert state.name == "codex"
            assert state.cooldown_until is not None
            assert state.last_limit_reason == "rate limited"

    def test_clear_cooldown(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            router.mark_rate_limited("codex", cooldown_seconds=60)
            router.clear_cooldown("codex")
            cooling, _ = router.is_cooling_down("codex")
            assert cooling is False

    def test_clear_cooldown_nonexistent_provider(self):
        router = ProviderRouter(Path("."))
        # Should not raise
        router.clear_cooldown("nonexistent")


# ── Router: select_next ──────────────────────────────────────────────────────


class TestSelectNext:
    def test_selects_first_eligible(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            result = router.select_next()
            assert result is not None
            # Should be claude-code (first in default order)
            assert result.name == "claude-code"

    def test_excludes_provider(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            result = router.select_next(exclude={"claude-code"})
            assert result is not None
            assert result.name == "codex"

    def test_skips_cooling_down_providers(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            # Cool down claude-code
            now = datetime.datetime.now(datetime.timezone.utc)
            router.mark_rate_limited("claude-code", cooldown_seconds=300, now=now)
            result = router.select_next(now=now)
            assert result is not None
            assert result.name == "codex"

    def test_required_capabilities_filtered(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            # All default providers have code/edit/test, so requiring "code" returns first
            result = router.select_next(required_capabilities=["code"])
            assert result is not None

    def test_no_providers_available(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            # Create config with only one provider, then exclude it
            cfg = ProjectConfig(
                provider_order=["a"],
                providers={"a": ProviderConfig(name="a", display_name="A")},
            )
            router = ProviderRouter(workspace, config=cfg)
            result = router.select_next(exclude={"a"})
            assert result is None


# ── Router: list_statuses ────────────────────────────────────────────────────


class TestListStatuses:
    def test_list_statuses_basic(self):
        router = ProviderRouter(Path("."))
        statuses = router.list_statuses()
        assert len(statuses) == 5
        assert statuses[0]["name"] == "claude-code"

    def test_list_statuses_with_availability(self, monkeypatch):
        monkeypatch.setattr("plumbcode.providers.resolve_executable", lambda cmd, cwd=None: f"/usr/bin/{cmd}")
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            statuses = router.list_statuses(check_availability=True)
            assert len(statuses) == 5
            claude = next(s for s in statuses if s["name"] == "claude-code")
            assert claude["is_available"] is True

    def test_list_statuses_cooling_down(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            router = ProviderRouter(workspace)
            router.mark_rate_limited("codex", cooldown_seconds=300)
            statuses = router.list_statuses()
            codex = next(s for s in statuses if s["name"] == "codex")
            assert codex["is_cooling_down"] is True
            assert codex["seconds_until_available"] > 0


# ── Router init ──────────────────────────────────────────────────────────────


class TestRouterInit:
    def test_router_with_custom_config(self):
        cfg = ProjectConfig(
            provider_order=["local"],
            providers={"local": ProviderConfig(name="local", display_name="Local")},
        )
        router = ProviderRouter(Path("."), config=cfg)
        assert router.config is cfg

    def test_router_with_custom_adapters(self):
        from plumbcode.providers import ClaudeCodeAdapter

        custom = {"claude-code": ClaudeCodeAdapter()}
        router = ProviderRouter(Path("."), adapters=custom)
        # The router should have all 4 default adapters plus any overrides
        assert "claude-code" in router._default_adapters