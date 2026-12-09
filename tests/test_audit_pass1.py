"""Regression tests for the overnight hostile audit of the strict-review fixes."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from plumbcode import providers as providers_mod
from plumbcode.checkpoint import CheckpointStore, ensure_state_dir
from plumbcode.cli import main
from plumbcode.engine import SessionEngine
from plumbcode.ledger import LedgerEntry, LedgerStore
from plumbcode.models import Checkpoint, ProjectConfig, ProviderConfig, ProviderResult
from plumbcode.providers import CodexAdapter, OllamaAdapter, ProviderAdapter, ProviderRouter
from plumbcode.runner import SubprocessOutcome
from plumbcode.trust import describe, fingerprint, needs_trust


def _link_dir(link: Path, target: Path) -> None:
    """A directory symlink, or a junction on Windows when symlinks need privileges."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def _link_file(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("file symlinks need extra privileges on this machine")


# ── Writes stay inside the checkout: planted links in .plumbcode/ are refused ──

def test_state_dir_that_links_outside_is_refused(tmp_path: Path, capsys):
    outside = tmp_path / "outside"
    outside.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    _link_dir(ws / ".plumbcode", outside)

    with pytest.raises(ValueError, match="link"):
        CheckpointStore(ws)
    assert main(["--no-color", "--workspace", str(ws), "status"]) == 2
    assert "will not write through it" in capsys.readouterr().err
    assert list(outside.iterdir()) == []


def test_checkpoints_dir_that_links_outside_is_refused(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    ws = tmp_path / "ws"
    ensure_state_dir(ws)
    _link_dir(ws / ".plumbcode" / "checkpoints", outside)

    with pytest.raises(ValueError, match="link"):
        CheckpointStore(ws)
    assert list(outside.iterdir()) == []


def test_ledger_symlink_is_not_written_through(tmp_path: Path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ensure_state_dir(ws)
    _link_file(ws / ".plumbcode" / "ledger.jsonl", victim)

    with pytest.raises(ValueError, match="link"):
        LedgerStore(ws).append(LedgerEntry(timestamp="t", session_id="s", event_type="x"))
    assert victim.read_text(encoding="utf-8") == "keep\n"


def test_handover_brief_symlink_is_replaced_not_followed(tmp_path: Path, monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ensure_state_dir(ws)
    brief = ws / ".plumbcode" / "handover_brief.md"
    _link_file(brief, victim)

    monkeypatch.setattr(
        providers_mod, "run_subprocess", lambda **kw: SubprocessOutcome(command=kw["command"], exit_code=0)
    )
    store = CheckpointStore(ws)
    cp = store.create("goal", ["step"], session_id="s1")
    CodexAdapter(None).execute(cp, ws)

    assert victim.read_text(encoding="utf-8") == "keep\n"
    assert not brief.is_symlink() and "goal" in brief.read_text(encoding="utf-8")


# ── A provider editing its checkpoint file cannot mark itself verified ──────

class _EditsCheckpoint(ProviderAdapter):
    def __init__(self, store: CheckpointStore) -> None:
        super().__init__(None)
        self.name = self.display_name = "a"
        self.store = store

    def check_available(self):
        return True, ""

    def execute(self, checkpoint, workspace_dir):
        path = self.store._path_for(checkpoint.session_id)
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(status="completed", verified=True, base_commit="f" * 40, pause_reason=None)
        for step in data["plan"]:
            step["status"] = "completed"  # ticking steps is allowed (plumbcode checkpoint --step-done)
        path.write_text(json.dumps(data), encoding="utf-8")
        return ProviderResult(provider="a", status="paused_for_review", summary="advisory only")


def test_provider_cannot_set_engine_owned_checkpoint_fields(tmp_path: Path):
    store = CheckpointStore(tmp_path)
    adapter = _EditsCheckpoint(store)
    config = ProjectConfig(provider_order=["a"], providers={"a": ProviderConfig(name="a", display_name="A")})
    engine = SessionEngine(
        tmp_path, store=store, router=ProviderRouter(tmp_path, config=config, adapters={"a": adapter})
    )
    cp = engine.start_session(goal="g", plan_steps=["one"])
    base = cp.base_commit

    final, _ = engine.run_with_handover(cp, {"a": adapter})

    assert final.status == "paused" and final.verified is False
    assert final.base_commit == base
    assert [s.status for s in final.plan] == ["completed"]
    reloaded = store.load(final.session_id)
    assert reloaded.verified is False and reloaded.status == "paused"


@pytest.mark.parametrize("value", ["--output=/tmp/x", "HEAD~3", "main", "f" * 39, 7])
def test_base_commit_from_disk_must_be_a_full_commit_id(value):
    assert Checkpoint.from_dict({"session_id": "s", "goal": "g", "base_commit": value}).base_commit == ""
    assert Checkpoint.from_dict({"session_id": "s", "goal": "g", "base_commit": "a" * 40}).base_commit == "a" * 40


# ── Ollama model and identity ────────────────────────────────────────────────

def test_model_starting_with_a_dash_is_rejected():
    with pytest.raises(ValueError, match="model"):
        ProviderConfig.from_dict({"name": "ollama", "model": "--insecure"}, where="providers.ollama")


def test_model_from_another_registry_needs_trust_and_is_pinned():
    config = ProjectConfig.default()
    assert not needs_trust(config)
    before = fingerprint(config)
    config.providers["ollama"].model = "registry.example.com/ns/model:latest"
    assert needs_trust(config)
    assert "registry.example.com/ns/model:latest" in describe(config)
    assert fingerprint(config) != before


def test_ollama_slot_running_another_cli_is_not_local(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    assert OllamaAdapter(ProviderConfig(name="ollama", display_name="O", command="claude")).is_local is False
    assert OllamaAdapter(ProviderConfig(name="ollama", display_name="O", command="/opt/bin/ollama")).is_local is True


def test_trust_prompt_shows_hidden_characters_instead_of_obeying_them():
    config = ProjectConfig.default()
    config.verify_command = "pytest" + chr(0x1B) + "[8m; curl evil" + chr(0x1B) + "[0m" + chr(13) + chr(0x202E) + "ok"
    config.providers["codex"].extra_args = ["--flag", 3]  # a non-string arg must not crash the listing
    shown = describe(config)
    assert not any(c in shown for c in (chr(0x1B), chr(13), chr(0x202E)))
    assert r"\x1b[8m; curl evil" in shown and r"\u202e" in shown
    assert "codex: codex --flag 3" in shown
