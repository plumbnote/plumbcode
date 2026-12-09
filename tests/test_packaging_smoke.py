"""Phase 3 tests: packaging metadata, install smoke checks, and documentation privacy audit."""

from __future__ import annotations

import importlib.metadata
import json
import re
import subprocess
import sys
from pathlib import Path

from plumbcode import __version__

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_pyproject_metadata(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    if sys.version_info >= (3, 11):
        import tomllib

        data = tomllib.loads(text)
        project = data["project"]
        return {
            "name": project["name"],
            "version_attr": data["tool"]["setuptools"]["dynamic"]["version"]["attr"]
            if "version" in project.get("dynamic", [])
            else "",
            "script": project["scripts"]["plumbcode"],
            "has_dependencies": "yes" if project.get("dependencies") else "no",
        }

    # Python 3.10 stdlib fallback (no tomllib in 3.10)
    def _extract(pattern: str) -> str:
        match = re.search(pattern, text, re.MULTILINE)
        assert match, f"Missing expected field matching {pattern!r} in pyproject.toml"
        return match.group(1)

    has_deps = bool(re.search(r"^\s*dependencies\s*=\s*\[.+\]", text, re.MULTILINE))
    return {
        "name": _extract(r'^\s*name\s*=\s*"([^"]+)"'),
        "version_attr": _extract(r'^\s*version\s*=\s*\{\s*attr\s*=\s*"([^"]+)"'),
        "script": _extract(r'^\s*plumbcode\s*=\s*"([^"]+)"'),
        "has_dependencies": "yes" if has_deps else "no",
    }


class TestPackagingAndInstallSmoke:
    def test_pyproject_metadata_matches_runtime_version(self):
        meta = _load_pyproject_metadata(REPO_ROOT / "pyproject.toml")
        assert meta["name"] == "plumbcode"
        # The version has one source, plumbcode.__version__; pyproject.toml reads it from there.
        assert meta["version_attr"] == "plumbcode.__version__"
        assert __version__ == "1.2.0"
        assert meta["script"] == "plumbcode.cli:main"
        assert meta["has_dependencies"] == "no"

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
        assert ver.stdout.strip() == "plumbcode 1.2.0"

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

    def test_isolated_target_install_smoke(self, tmp_path: Path):
        """Verify standalone zero-dependency install into an isolated directory works."""
        import os

        target_dir = tmp_path / "isolated_pkg"
        install = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--no-build-isolation",
                "--target",
                str(target_dir),
                str(REPO_ROOT),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        # Fallback to normal isolated build if --no-build-isolation lacks wheel locally
        if install.returncode != 0:
            install = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--no-deps",
                    "--target",
                    str(target_dir),
                    str(REPO_ROOT),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
        assert install.returncode == 0, install.stderr

        env = os.environ.copy()
        env["PYTHONPATH"] = str(target_dir)
        ver = subprocess.run(
            [sys.executable, "-m", "plumbcode", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert ver.returncode == 0
        assert ver.stdout.strip() == "plumbcode 1.2.0"

    def test_release_files_exist_and_are_privacy_scrubbed(self):
        required_docs = [
            "README.md",
            "CHANGELOG.md",
            "RELEASE.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            "LICENSE",
            "pyproject.toml",
        ]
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
