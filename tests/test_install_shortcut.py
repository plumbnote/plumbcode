"""install.ps1 adds a Start Menu shortcut to the full-screen app (stub pipx, temporary APPDATA)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP, NAME = "plumbcode", "PlumbCode"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
PYTHON_OK = any(shutil.which(c) for c in ("py", "python", "python3"))

pytestmark = pytest.mark.skipif(os.name != "nt" or not POWERSHELL or not PYTHON_OK,
                                reason="Windows PowerShell installer")


def _install(tmp_path, with_tui=True, **env_extra):
    fake, tool_bin, appdata = tmp_path / "fake", tmp_path / "toolbin", tmp_path / "appdata"
    for d in (fake, tool_bin, appdata):
        d.mkdir()
    # pipx stub: `environment --value PIPX_BIN_DIR` prints the bin dir, anything else succeeds.
    (fake / "pipx.cmd").write_text(
        f'@if "%1"=="environment" echo {tool_bin}\r\n@exit /b 0\r\n', encoding="ascii")
    if with_tui:
        (tool_bin / f"{APP}-tui.exe").write_bytes(b"")
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "APPDATA": str(appdata),
           f"{APP.upper()}_SOURCE": "unused-by-the-stub", **env_extra}
    res = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          str(ROOT / "install.ps1")], capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{NAME}.lnk"


def test_shortcut_points_at_the_tui(tmp_path):
    link = _install(tmp_path)
    assert link.is_file()
    assert f"{APP}-tui.exe".encode() in link.read_bytes()   # .lnk keeps the target path as ANSI


def test_no_tui_in_the_release_means_no_shortcut(tmp_path):
    assert not _install(tmp_path, with_tui=False).exists()


def test_opt_out(tmp_path):
    assert not _install(tmp_path, **{f"{APP.upper()}_NO_SHORTCUT": "1"}).exists()


def test_default_source_installs_the_tui_extra():
    assert f'"{APP}[tui] @ git+https://github.com/plumbnote/{APP}.git@$ref"' in (ROOT / "install.ps1").read_text(encoding="utf-8")
