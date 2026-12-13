"""``plumbcode demo``: a real handover between two SIMULATED providers.

Real: the temporary Git repository, the subprocess adapter pipeline, usage-limit detection
from stderr, the atomic checkpoint, the cooldown, the handover brief and every test run.
Simulated: the two "providers" are the scripted local CLI in ``_demo_agent.py``.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from plumbcode.engine import SessionEngine
from plumbcode.models import Checkpoint, ProjectConfig, ProviderConfig, ProviderResult
from plumbcode.providers import ProviderAdapter, ProviderRouter, save_config
from plumbcode.runner import resolve_executable
from plumbcode.ui import render_handover_timeline, supports_color

CSV_READER_SOURCE = '''"""Minimal CSV parser used by the handover demo."""


def parse_csv(text: str) -> list[list[str]]:
    """Parse CSV text into rows of fields (quoted fields supported)."""
    rows: list[list[str]] = []
    row: list[str] = []
    field: list[str] = []
    in_quotes = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_quotes:
            if ch == '"':
                if i + 1 < len(text) and text[i + 1] == '"':
                    field.append('"')
                    i += 2
                    continue
                in_quotes = False
                i += 1
                continue
            field.append(ch)
            i += 1
            continue
        if ch == '"':
            in_quotes = True
            i += 1
            continue
        if ch == ",":
            row.append("".join(field))
            field = []
            i += 1
            continue
        if ch in ("\\n", "\\r"):
            if ch == "\\r" and i + 1 < len(text) and text[i + 1] == "\\n":
                i += 1
            row.append("".join(field))
            field = []
            rows.append(row)
            row = []
            i += 1
            continue
        field.append(ch)
        i += 1
    return rows
'''

# Stdlib unittest, so the demo runs in any install (pytest is not a dependency).
INITIAL_TEST_CSV = '''import unittest

from src.csv_reader import parse_csv


class CsvReaderTests(unittest.TestCase):
    def test_basic_rows(self):
        self.assertEqual(parse_csv("a,b\\n1,2\\n"), [["a", "b"], ["1", "2"]])

    def test_quoted_fields(self):
        self.assertEqual(parse_csv('h,"a,b"\\n1,2\\n'), [["h", "a,b"], ["1", "2"]])
'''

SIM = "simulated-"
AGENT_SCRIPT = Path(__file__).with_name("_demo_agent.py")


def _init_demo_repo(demo_dir: Path) -> None:
    demo_dir.mkdir(parents=True, exist_ok=True)
    # The demo runs `git add .` and commits: only ever do that in a directory it created.
    if any(demo_dir.iterdir()):
        raise ValueError(f"demo directory is not empty: {demo_dir} (pass a new or empty --dir)")
    git = resolve_executable("git", demo_dir)
    if git is None:
        raise FileNotFoundError("git was not found on PATH; install Git (https://git-scm.com/downloads) and run `plumbcode demo` again")
    subprocess.run([git, "init"], cwd=demo_dir, capture_output=True, check=True)
    subprocess.run(
        [git, "checkout", "-b", "fix/csv-eof"],
        cwd=demo_dir,
        capture_output=True,
        check=True,
    )
    (demo_dir / "src").mkdir()
    (demo_dir / "tests").mkdir()
    (demo_dir / "src" / "csv_reader.py").write_text(CSV_READER_SOURCE, encoding="utf-8")
    (demo_dir / "tests" / "test_csv.py").write_text(INITIAL_TEST_CSV, encoding="utf-8")
    # Keep PlumbCode's own state out of the workspace diff the next provider receives.
    (demo_dir / ".gitignore").write_text(".plumbcode/\n__pycache__/\n", encoding="utf-8")
    subprocess.run([git, "add", "."], cwd=demo_dir, capture_output=True, check=True)
    # Throwaway repo: don't depend on (or change) the user's git identity or signing setup.
    subprocess.run(
        [
            git, "-c", "user.name=PlumbCode Demo", "-c", "user.email=demo@plumbcode.invalid",
            "-c", "commit.gpgsign=false",
            "commit", "-m", "Add CSV parser with passing newline-terminated tests",
        ],
        cwd=demo_dir,
        capture_output=True,
        check=True,
    )


class SimulatedCliAdapter(ProviderAdapter):
    """Runs the scripted demo agent through the same subprocess pipeline as a real provider CLI."""

    verification = "simulated"

    def __init__(self, config: ProviderConfig, role: str) -> None:
        super().__init__(config)
        self.name = config.name
        self.display_name = config.display_name
        self.is_local = config.name.endswith("ollama")
        self.role = role

    def check_available(self) -> tuple[bool, str]:
        return True, ""

    def build_command(self, prompt: str, checkpoint: Checkpoint, workspace_dir: Path) -> list[str]:
        return [sys.executable, str(AGENT_SCRIPT), self.role]

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        result = super().execute(checkpoint, workspace_dir)
        for outcome in result.command_outcomes:
            # Record a portable, clearly labelled command, not this machine's interpreter path.
            outcome.command = f"{self.name} (scripted demo agent: {self.role})"
        return result


def _demo_config(local_only: bool) -> tuple[ProjectConfig, dict[str, ProviderAdapter]]:
    roles = (
        {f"{SIM}ollama": "solo"}
        if local_only
        else {f"{SIM}claude-code": "limited", f"{SIM}codex": "finisher", f"{SIM}ollama": "finisher"}
    )
    providers = {
        name: ProviderConfig(
            name=name,
            display_name=name,
        )
        for name in roles
    }
    python = f'"{sys.executable}"' if sys.platform == "win32" else shlex.quote(sys.executable)
    config = ProjectConfig(
        provider_order=list(roles),
        local_only=local_only,
        providers=providers,
        verify_command=f"{python} -m unittest -q tests/test_csv.py",
    )
    adapters = {name: SimulatedCliAdapter(providers[name], role) for name, role in roles.items()}
    return config, adapters


def _print_transcript(summary: dict, checkpoint: Checkpoint, use_color: bool, kept_at: Path | None = None) -> None:
    print("PlumbCode handover demo: CSV parser bug, usage limit, provider handover")
    print("Providers are SIMULATED (a scripted local CLI: no account, no network, no model).")
    print("Real: the Git repo, subprocess pipeline, limit detection, checkpoint, brief and test runs.")
    print()
    print(render_handover_timeline(checkpoint, use_color=use_color))
    print()
    if summary["ok"] and summary["handovers"]:
        print("Result: the regression test FAILED before the handover and PASSES after it.")
    elif summary["ok"]:
        print("Result: the regression test PASSES; no handover was needed in local-only mode.")
    else:
        print(f"Result: demo did not complete (status={summary['status']}).")
    if kept_at is not None:
        print(f"Kept at: {kept_at}   (repo, .plumbcode/checkpoints, handover_brief.md, ledger.jsonl)")
    else:
        print("Look inside: plumbcode demo --keep   (repo, .plumbcode/checkpoints, handover_brief.md, ledger.jsonl)")
    print("Next: in your own Git repo, run `plumbcode doctor` to see which provider CLIs are ready.")


def start_demo_session(demo_dir: Path, local_only: bool = False) -> tuple[SessionEngine, Checkpoint]:
    """Create the demo repo with its simulated agents and start (not run) the session.

    `plumbcode demo` and the TUI's "Try the demo" both run it. Raises ValueError if ``demo_dir``
    is not empty, FileNotFoundError without Git.
    """
    _init_demo_repo(demo_dir)
    config, adapters = _demo_config(local_only)
    save_config(demo_dir, config)

    router = ProviderRouter(demo_dir, config=config, adapters=adapters)
    engine = SessionEngine(demo_dir, router=router)

    checkpoint = engine.start_session(
        goal="Fix CSV parser dropping the final row when input has no trailing newline",
        plan_steps=[
            "Reproduce failing regression for final row without newline",
            "Fix EOF flush in src/csv_reader.py",
            "Run full parser test suite",
        ],
        acceptance_criteria=[
            "Keep the final CSV row when the file ends without a newline.",
            "Preserve quoted-field behavior.",
        ],
        next_action="Add regression test and reproduce the EOF bug",
    )
    return engine, checkpoint


def run_demo(
    demo_dir: Path | None = None,
    keep: bool = False,
    local_only: bool = False,
    as_json: bool = False,
    use_color: bool | None = None,
) -> dict:
    """Run the reproducible CSV parser handover demonstration.

    Raises ValueError if ``demo_dir`` exists and is not empty.
    """
    owns_temp = demo_dir is None
    if demo_dir is None:
        demo_dir = Path(tempfile.mkdtemp(prefix="plumbcode-demo-"))

    try:
        engine, checkpoint = start_demo_session(demo_dir, local_only)
        initial_provider = checkpoint.active_provider

        checkpoint, event_log = engine.run_with_handover(checkpoint, engine.router.get_adapters())

        # Evidence comes from PlumbCode's own test runs, never from what an agent claimed.
        verify_runs = [o for o in checkpoint.command_outcomes if o.summary.startswith("[verify]")]
        tests_passed = bool(verify_runs) and verify_runs[-1].status == "passed"
        failed_before = len(verify_runs) > 1 and verify_runs[0].status == "failed"
        completed = checkpoint.status == "completed" and tests_passed

        summary = {
            "ok": completed and (local_only or failed_before),
            "simulated_providers": True,
            "status": checkpoint.status,
            "initial_provider": initial_provider,
            "final_provider": checkpoint.active_provider,
            "handovers": len(checkpoint.handover_history),
            "tests_failed_before_handover": failed_before,
            "tests_passed": completed,
            "workspace_dir": str(demo_dir),
            "checkpoint": checkpoint.to_dict(),
            "event_log": event_log,
        }

        if as_json:
            print(json.dumps(summary, indent=2))
        else:
            _print_transcript(
                summary,
                checkpoint,
                use_color=supports_color() if use_color is None else use_color,
                kept_at=demo_dir if (keep or not owns_temp) else None,
            )

        return summary
    finally:
        if owns_temp and not keep:
            shutil.rmtree(demo_dir, ignore_errors=True)
