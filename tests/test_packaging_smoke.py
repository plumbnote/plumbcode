"""Phase 3 tests: packaging metadata, install smoke checks, and documentation privacy audit."""

from __future__ import annotations

import importlib.metadata
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from plumbcode import __version__

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPackagingAndInstallSmoke:
    def test_pyproject_metadata_matches_runtime_version(self):
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = data["project"]
        assert project["name"] == "plumbcode"
        assert project["version"] == __version__ == "1.0.0"
        assert project["scripts"]["plumbcode"] == "plumbcode.cli:main"
        assert project.get("dependencies", []) == []

    def test_console_script_entry_point_registered(self):
        eps = importlib.metadata.entry_points(group="console_scripts")
        matches = [ep for ep in eps if ep.name == "plumbcode"]
        assert matches, "plumbcode console script entry point not installed"
        assert matches[0].value == "plumbcode.cli:main"

    def test_cli_module_version_and_demo_smoke(self):
        ver = subprocess.run(
            [sys.executable, "-m", "plumbcode", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert ver.returncode == 0
        assert ver.stdout.strip() == "plumbcode 1.0.0"

        demo = subprocess.run(
            [sys.executable, "-m", "plumbcode", "demo", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert demo.returncode == 0
        payload = json.loads(demo.stdout)
        assert payload["status"] == "completed"
        assert payload["tests_passed"] is True
        assert payload["handovers"] == 1

    def test_release_files_exist_and_are_privacy_scrubbed(self):
        required_docs = ["README.md", "CHANGELOG.md", "RELEASE.md", "LICENSE", "pyproject.toml"]
        forbidden_patterns = [
            re.compile(r"[A-Za-z]:\\Users\\", re.IGNORECASE),
            re.compile(r"/Users/[a-zA-Z0-9._-]+/"),
            re.compile(r"/home/[a-zA-Z0-9._-]+/"),
            re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
            re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
        ]
        for rel in required_docs:
            path = REPO_ROOT / rel
            assert path.is_file(), f"Missing required release file: {rel}"
            text = path.read_text(encoding="utf-8")
            for pat in forbidden_patterns:
                assert not pat.search(text), f"Privacy violation {pat.pattern!r} found in {rel}"
