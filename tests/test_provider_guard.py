"""Self-test of the conftest guard that stops tests from launching real provider CLIs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from plumbcode import runner


@pytest.mark.parametrize("name", ["claude", "codex", "kimi", "opencode", "ollama", "gemini"])
def test_bare_provider_name_cannot_be_launched(name):
    with pytest.raises(RuntimeError, match="real provider CLI"):
        subprocess.Popen([name, "-p", "hello"])


def test_provider_behind_a_shell_cannot_be_launched():
    with pytest.raises(RuntimeError, match="real provider CLI"):
        subprocess.Popen(["cmd", "/c", "claude -p hi"])
    with pytest.raises(RuntimeError, match="real provider CLI"):
        subprocess.Popen("codex exec hi", shell=True)


def test_absolute_path_outside_tmp_cannot_be_launched():
    fake = os.path.join(os.path.dirname(sys.executable), "claude.exe")
    with pytest.raises(RuntimeError, match="real provider CLI"):
        subprocess.Popen([fake, "--version"])


def test_provider_clis_are_not_on_path_for_this_process_or_children():
    for name in ("claude", "codex", "kimi", "opencode", "ollama"):
        assert shutil.which(name) is None
        assert runner.resolve_executable(name) is None
    out = subprocess.run(
        [sys.executable, "-c", "import shutil; print([shutil.which(n) for n in ('claude','codex','kimi','opencode')])"],
        capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == "[None, None, None, None]"


def test_fake_cli_in_tmp_is_still_allowed(tmp_path):
    script = tmp_path / ("claude.cmd" if os.name == "nt" else "claude")
    if os.name == "nt":
        script.write_text(f'@echo off\r\n"{sys.executable}" -c "print(42)"\r\n', encoding="utf-8")
    else:
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" -c "print(42)"\n', encoding="utf-8")
        script.chmod(0o755)
    out = subprocess.run([str(script)], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "42"


def test_shell_command_lines_are_checked_word_by_word():
    for line in ("echo hi && claude -p x", "echo hi;codex exec x", "(kimi --print)"):
        with pytest.raises(RuntimeError, match="real provider CLI"):
            subprocess.Popen(line, shell=True)
    with pytest.raises(RuntimeError, match="real provider CLI"):
        subprocess.Popen(["env", "FOO=1", "opencode", "run", "x"])


def test_executable_override_is_checked():
    with pytest.raises(RuntimeError, match="real provider CLI"):
        subprocess.Popen(["harmless"], executable="claude")


@pytest.mark.parametrize(
    "launch",
    [
        lambda: os.system("claude -p hi"),
        lambda: os.system("echo hi & codex exec hi"),
        lambda: getattr(os, "spawnlp", os.spawnl)(os.P_WAIT, "ollama", "ollama", "run", "m", "hi"),
        lambda: os.execvp("kimi", ["kimi", "--print"]),
    ],
)
def test_os_level_launchers_are_guarded(launch):
    with pytest.raises(RuntimeError, match="real provider CLI"):
        launch()


def test_asyncio_subprocess_goes_through_the_guard():
    import asyncio

    async def go():
        await asyncio.create_subprocess_exec("claude", "-p", "hi")

    with pytest.raises(RuntimeError, match="real provider CLI"):
        asyncio.run(go())
