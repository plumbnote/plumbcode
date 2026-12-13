"""The PlumbNote look: token colours when the terminal takes colour, unchanged plain text otherwise."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from plumbcode import guide, ui
from plumbcode.cli import main

ESC = "\x1b["
ACCENT_DARK = "38;2;165;180;252"  # #a5b4fc


@pytest.fixture
def git_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "repo"
    ws.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    return ws


@pytest.fixture
def colour_env(monkeypatch):
    for name in ("NO_COLOR", "COLORTERM", "WT_SESSION", "TERM_PROGRAM", "COLORFGBG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    return monkeypatch


def test_tokens_match_plumbnote_common():
    # plumbnote-common DESIGN.md: PlumbCode accent #a5b4fc (dark) / #4f46e5 (light), shared neutrals.
    assert ui.TOKENS["dark"]["accent"] == "#a5b4fc" and ui.TOKENS["light"]["accent"] == "#4f46e5"
    assert ui.TOKENS["dark"]["success_soft"] == "#14271e" and ui.TOKENS["light"]["danger"] == "#c4302b"
    assert ui.TOKENS["dark"].keys() == ui.TOKENS["light"].keys()
    for palette in ui.TOKENS.values():
        assert all(re.fullmatch(r"#[0-9a-f]{6}", value) for value in palette.values())


def test_truecolor_badge_is_a_soft_tint_in_sentence_case(colour_env):
    colour_env.setenv("COLORTERM", "truecolor")
    badge = ui._badge("ready", use_color=True)
    assert "48;2;20;39;30" in badge and "38;2;76;195;138" in badge  # success_soft / success
    assert " Ready " in re.sub(r"\x1b\[[0-9;]*m", "", badge)


def test_basic_terminals_keep_brackets_and_16_colours(colour_env):
    badge = ui._badge("failed", use_color=True)
    assert badge.startswith("\x1b[31m") and "[FAILED]" in badge and "38;2" not in badge


def test_light_terminal_uses_light_tokens(colour_env):
    colour_env.setenv("COLORTERM", "truecolor")
    colour_env.setenv("COLORFGBG", "0;15")
    assert ui.theme() == "light"
    assert "38;2;79;70;229" in ui.style("next", "accent", use_color=True)  # #4f46e5


def test_the_accent_never_marks_a_status(colour_env):
    colour_env.setenv("COLORTERM", "truecolor")
    for label in [*ui._BADGE_TONES, "SOMETHING-NEW"]:
        assert ACCENT_DARK not in ui._badge(label, use_color=True)


def test_plain_output_has_no_escape_codes():
    statuses = [{"name": "codex", "enabled": True, "is_cooling_down": True, "seconds_until_available": 60}]
    text = ui.render_providers_table(statuses, use_color=False)
    assert ESC not in text and "[COOLDOWN]" in text
    assert ESC not in guide.render("first-run") and ESC not in guide.overview()


def test_no_color_wins_over_force_color(colour_env, git_workspace, capsys):
    colour_env.setenv("NO_COLOR", "1")
    main(["--workspace", str(git_workspace), "init"])
    assert main(["--workspace", str(git_workspace), "providers"]) == 0
    assert ESC not in capsys.readouterr().out


def test_no_color_flag_is_plain(colour_env, git_workspace, capsys):
    main(["--workspace", str(git_workspace), "init"])
    assert main(["--workspace", str(git_workspace), "--no-color", "providers"]) == 0
    assert ESC not in capsys.readouterr().out


def test_json_and_exit_codes_are_unchanged_by_colour(colour_env, git_workspace, capsys):
    colour_env.setenv("COLORTERM", "truecolor")
    main(["--workspace", str(git_workspace), "init"])
    capsys.readouterr()
    assert main(["--workspace", str(git_workspace), "providers", "--json"]) == 0
    out = capsys.readouterr().out
    assert ESC not in out
    assert isinstance(json.loads(out), (list, dict))
    assert main(["--workspace", str(git_workspace), "status"]) == 2  # no session: still a usage error


def test_errors_are_plain_when_stderr_is_not_a_terminal(colour_env, git_workspace, capsys):
    colour_env.delenv("FORCE_COLOR")
    assert main(["--workspace", str(git_workspace), "status"]) == 2
    assert capsys.readouterr().err.startswith("plumbcode: error: ")


def test_help_headings(colour_env, capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    coloured = capsys.readouterr().out
    assert "\x1b[1mCommands" in coloured and "COMMAND\n" not in coloured.split("Commands", 1)[1]
    colour_env.setenv("NO_COLOR", "1")
    with pytest.raises(SystemExit):
        main(["--help"])
    plain = capsys.readouterr().out
    assert ESC not in plain and "\ncommands:\n    init " in plain


def test_guide_commands_use_the_accent(colour_env):
    colour_env.setenv("COLORTERM", "truecolor")
    text = guide.render("first-run", use_color=True)
    assert f"\x1b[{ACCENT_DARK}mplumbcode " in text


def test_screenshot_renderer_reads_truecolor_and_clips():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "screenshots.py"
    spec = importlib.util.spec_from_file_location("screenshots", path)
    shots = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shots)
    runs = shots.spans("a \x1b[48;2;20;39;30m\x1b[38;2;76;195;138m\x1b[1m Ready \x1b[0m b")
    assert runs[1] == (" Ready ", "#4cc38a", "#14271e", True, False)
    assert shots.clip("x" * 20, 10) == "x" * 9 + "…\x1b[0m"
    svg = shots.to_svg("\x1b[31mred <tag>\x1b[0m", "t")
    assert "&lt;tag&gt;" in svg and 'fill="#c50f1f"' in svg
