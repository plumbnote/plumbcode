"""`plumbcode tui`: Textual Pilot tests over the demo repo and its SIMULATED agents (no real CLI)."""

from __future__ import annotations

import asyncio
import importlib.util
import sys

import pytest

from plumbcode import cli, demo
from plumbcode.engine import SessionEngine
from plumbcode.providers import ProviderRouter, save_config

needs_textual = pytest.mark.skipif(importlib.util.find_spec("textual") is None, reason="needs plumbcode[tui]")


def test_tui_without_textual_prints_install_hint_and_fails(monkeypatch, capsys, tmp_path):
    monkeypatch.setitem(sys.modules, "textual", None)  # `import textual` now raises ImportError
    monkeypatch.delitem(sys.modules, "plumbcode.tui", raising=False)
    code = cli.main(["--workspace", str(tmp_path), "tui"])
    assert code == cli.EXIT_RUNTIME
    assert 'pip install "plumbcode[tui]"' in capsys.readouterr().err


def test_plumbcode_tui_script_runs_the_tui_command(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "main", lambda argv: seen.setdefault("argv", argv) and 0)
    monkeypatch.setattr(sys, "argv", ["plumbcode-tui", "--workspace", "x"])
    cli.tui_main()
    assert seen["argv"] == ["--workspace", "x", "tui"]


def _demo_engine(tmp_path) -> SessionEngine:
    """The `plumbcode demo` repo and its scripted agents: real git, subprocesses and tests."""
    ws = tmp_path / "ws"
    demo._init_demo_repo(ws)
    config, adapters = demo._demo_config(local_only=False)
    save_config(ws, config)
    return SessionEngine(ws, router=ProviderRouter(ws, config=config, adapters=adapters))


def _app(engine):
    from plumbcode.tui import PlumbCodeApp

    return PlumbCodeApp(engine.workspace_dir, engine=engine)


def _text(app, selector: str) -> str:
    return str(app.query_one(selector).render())


async def _settle(pilot) -> None:
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


@needs_textual
def test_first_run_opens_the_guide_and_new_session_starts_one(tmp_path):
    engine = _demo_engine(tmp_path)

    async def scenario():
        app = _app(engine)
        async with app.run_test(size=(150, 45)) as pilot:
            from plumbcode.tui import GuideScreen, NewSessionScreen

            assert isinstance(app.screen, GuideScreen)  # no session yet: first-run guide
            assert "plumbcode demo" in _text(app.screen, "#guide-body")
            await pilot.press("escape")
            assert "No session yet" in _text(app, "#session")

            await pilot.press("n")
            assert isinstance(app.screen, NewSessionScreen)
            app.screen.query_one("#goal").value = "Fix the CSV parser"
            app.screen.query_one("#plan").text = "Reproduce\nFix it"
            await pilot.click("#ok")
            await _settle(pilot)

            sessions = engine.store.list_sessions()
            assert [s.goal for s in sessions] == ["Fix the CSV parser"]
            assert "Fix the CSV parser" in _text(app, "#session")
            assert "Reproduce" in _text(app, "#plan") and "Fix it" in _text(app, "#plan")
            agents = app.query_one("#agents")
            assert agents.row_count == 3 and "Ready" in str(agents.get_row_at(0)[3])

    asyncio.run(scenario())


@needs_textual
def test_run_asks_for_trust_then_streams_handover_diff_and_tests(tmp_path):
    engine = _demo_engine(tmp_path)
    engine.start_session(goal="Fix CSV EOF", plan_steps=["Reproduce", "Fix", "Test"])

    async def scenario():
        app = _app(engine)
        async with app.run_test(size=(150, 45)) as pilot:
            from plumbcode.tui import ConfirmScreen

            await pilot.press("r")
            assert isinstance(app.screen, ConfirmScreen)  # the verify command is repo-supplied
            await pilot.click("#ok")
            await _settle(pilot)

            cp = engine.store.load()
            assert cp.status == "completed" and cp.verified
            log = "\n".join(line.text for line in app.query_one("#log").lines)
            assert "Handover" in log and "running" in log and "Completed" in log
            assert "csv_reader.py" in _text(app, "#diff")
            assert app.query_one("#evidence").row_count == len(cp.command_outcomes) > 0
            assert "Completed" in _text(app, "#session")

    asyncio.run(scenario())


@needs_textual
def test_handover_moves_the_session_to_the_next_agent(tmp_path):
    engine = _demo_engine(tmp_path)
    first = engine.start_session(goal="Fix CSV EOF", plan_steps=["Fix"]).active_provider
    from plumbcode.trust import record_trust

    record_trust(engine.workspace_dir, engine.router.config)

    async def scenario():
        app = _app(engine)
        async with app.run_test(size=(150, 45)) as pilot:
            await pilot.press("h")
            await pilot.click("#ok")
            await _settle(pilot)
            cp = engine.store.load()
            assert cp.active_provider != first and cp.handover_history[-1].from_provider == first
            assert engine.router.is_cooling_down(first)[0]
            assert cp.active_provider in _text(app, "#session")

    asyncio.run(scenario())


@needs_textual
def test_guide_topics_theme_toggle_and_quit(tmp_path):
    engine = _demo_engine(tmp_path)
    engine.start_session(goal="Fix CSV EOF", plan_steps=["Fix"])

    async def scenario():
        app = _app(engine)
        async with app.run_test(size=(150, 45)) as pilot:
            from plumbcode.tui import GuideScreen

            assert not isinstance(app.screen, GuideScreen)  # sessions exist: no first-run guide
            await pilot.press("question_mark")
            assert isinstance(app.screen, GuideScreen)
            await pilot.press("down")  # second topic: "setup"
            assert "plumbcode doctor" in _text(app.screen, "#guide-body")
            await pilot.press("escape")

            before = app.theme
            await pilot.press("d")
            assert app.theme != before and app.theme.startswith("plumbnote-")

            await pilot.press("q")
            await pilot.pause()
        assert app.return_code in (0, None)

    asyncio.run(scenario())


@needs_textual
def test_guide_has_a_close_button_and_stacks_topics_in_a_narrow_terminal(tmp_path):
    engine = _demo_engine(tmp_path)

    async def scenario(size, narrow):
        app = _app(engine)
        async with app.run_test(size=size) as pilot:
            from plumbcode.tui import GuideScreen

            assert isinstance(app.screen, GuideScreen)  # first run
            assert app.screen.query_one("#guide").has_class("narrow") is narrow
            topics = app.screen.query_one("#guide-topics")
            assert topics.region.right <= app.screen.query_one("#guide").region.right  # no overflow
            await pilot.click("#guide-close")  # mouse users are not stuck
            await pilot.pause()
            assert not isinstance(app.screen, GuideScreen)

    asyncio.run(scenario((150, 45), False))
    asyncio.run(scenario((80, 24), True))


@needs_textual
def test_try_the_demo_runs_the_simulated_handover_and_shows_the_timeline(tmp_path, monkeypatch):
    from plumbcode import tui

    empty = tmp_path / "empty"
    empty.mkdir()
    demo_dir = tmp_path / "demo"
    monkeypatch.setattr(tui.tempfile, "mkdtemp", lambda prefix="": str(demo_dir))

    async def scenario():
        app = tui.PlumbCodeApp(empty)
        async with app.run_test(size=(150, 45)) as pilot:
            assert "Try the demo" in [c.title for c in app.get_system_commands(app.screen)]  # palette
            await pilot.press("escape")  # first-run guide
            assert app.query_one("#try-demo").display
            await pilot.click("#try-demo")
            await _settle(pilot)

            assert app.engine.workspace_dir == demo_dir and "DEMO" in app.sub_title
            cp = app.engine.store.load()
            assert cp.status == "completed" and cp.verified and cp.handover_history
            assert app.query_one("#main").active == "tab-timeline"
            assert "Handover" in _text(app, "#timeline")
            assert not app.query_one("#try-demo").display
        assert not list((empty / ".plumbcode" / "checkpoints").glob("*"))  # the user's workspace is untouched

    asyncio.run(scenario())
