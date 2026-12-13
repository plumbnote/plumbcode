"""The runnable examples in examples/ really run (no provider CLI or AI is involved)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_stub_providers_example_completes_and_reports(tmp_path):
    ws = tmp_path / "stub-demo"
    proc = subprocess.run([sys.executable, str(ROOT / "examples/stub-providers/run_example.py"), str(ws)],
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((tmp_path / "stub-demo-report" / "report.json").read_text(encoding="utf-8"))
    (session,) = report["sessions"]
    assert session["status"] == "completed" and session["verified"] and session["handovers"] == 1
    assert "return a + b" in (ws / "calc.py").read_text(encoding="utf-8")


def test_stub_providers_example_refuses_a_non_empty_folder(tmp_path):
    (tmp_path / "x").write_text("keep me", encoding="utf-8")
    proc = subprocess.run([sys.executable, str(ROOT / "examples/stub-providers/run_example.py"), str(tmp_path)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2 and (tmp_path / "x").read_text(encoding="utf-8") == "keep me"


def test_mcp_client_example(tmp_path):
    proc = subprocess.run([sys.executable, str(ROOT / "examples/mcp-client/client.py"), str(tmp_path)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert "get_reference" in proc.stdout and "plumbcode://guide/setup" in proc.stdout
    assert "doctor on" in proc.stdout


def test_every_example_folder_has_a_readme_with_a_command():
    folders = [p for p in (ROOT / "examples").iterdir() if p.is_dir()]
    assert len(folders) >= 5
    for folder in folders:
        text = (folder / "README.md").read_text(encoding="utf-8")
        assert "## Run it" in text and "```" in text, folder.name
