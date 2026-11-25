from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from plumbcode.engine import SessionEngine
from plumbcode.models import Checkpoint, CommandOutcome, ProjectConfig, ProviderResult
from plumbcode.providers import ProviderAdapter, ProviderRouter, load_config, save_config

CSV_READER_SOURCE = r'''\
"""Minimal CSV parser used by the handover demo."""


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
        if ch in ("\n", "\r"):
            if ch == "\r" and i + 1 < len(text) and text[i + 1] == "\n":
                i += 1
            row.append("".join(field))
            field = []
            if row:
                rows.append(row)
            row = []
            i += 1
            continue
        field.append(ch)
        i += 1
    # Deliberate bug: final row is flushed only when input ends with a newline.
    if text.endswith("\n"):
        row.append("".join(field))
        if row:
            rows.append(row)
    return rows
'''

CSV_READER_FIXED = r'''\
"""Minimal CSV parser used by the handover demo."""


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
        if ch in ("\n", "\r"):
            if ch == "\r" and i + 1 < len(text) and text[i + 1] == "\n":
                i += 1
            row.append("".join(field))
            field = []
            if row:
                rows.append(row)
            row = []
            i += 1
            continue
        field.append(ch)
        i += 1
    if field or row:
        row.append("".join(field))
        if row:
            rows.append(row)
    return rows
'''

INITIAL_TEST_CSV = r'''from src.csv_reader import parse_csv


def test_basic_rows():
    assert parse_csv("a,b\n1,2\n") == [["a", "b"], ["1", "2"]]


def test_quoted_fields():
    assert parse_csv('h,"a,b"\n1,2\n') == [["h", "a,b"], ["1", "2"]]
'''

REGRESSION_TEST = '''

def test_final_row_without_newline():
    """Regression: file without trailing newline must keep the final row."""
    rows = parse_csv("header,val\\nrow1,a")
    assert len(rows) == 2, f"expected 2 rows, got {len(rows)}"
    assert rows[-1] == ["row1", "a"]
'''


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_pytest(workspace_dir: Path, args: list[str]) -> CommandOutcome:
    cmd = [sys.executable, "-m", "pytest", *args]
    completed = subprocess.run(
        cmd,
        cwd=workspace_dir,
        capture_output=True,
        text=True,
    )
    tail = (completed.stdout + completed.stderr)[-2000:]
    status = "passed" if completed.returncode == 0 else "failed"
    summary = f"exit {completed.returncode}"
    if status == "failed" and "AssertionError" in tail:
        for line in tail.splitlines():
            if "expected" in line.lower() or "got" in line.lower():
                summary = line.strip()
                break
    return CommandOutcome(
        command=" ".join(cmd),
        exit_code=completed.returncode,
        status=status,
        summary=summary,
        stdout_tail=completed.stdout[-500:],
        stderr_tail=completed.stderr[-500:],
        timestamp=_utc_now(),
    )


def _init_demo_repo(demo_dir: Path) -> None:
    demo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=demo_dir, capture_output=True, check=True)
    subprocess.run(
        ["git", "checkout", "-b", "fix/csv-eof"],
        cwd=demo_dir,
        capture_output=True,
        check=True,
    )
    (demo_dir / "src").mkdir(exist_ok=True)
    (demo_dir / "tests").mkdir(exist_ok=True)
    (demo_dir / "src" / "csv_reader.py").write_text(CSV_READER_SOURCE, encoding="utf-8")
    (demo_dir / "tests" / "test_csv.py").write_text(INITIAL_TEST_CSV, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=demo_dir, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Add CSV parser with passing newline-terminated tests"],
        cwd=demo_dir,
        capture_output=True,
        check=True,
    )


def _plumbcode_config(local_only: bool) -> ProjectConfig:
    config = ProjectConfig.default()
    config.local_only = local_only
    if local_only:
        config.provider_order = ["ollama"]
    else:
        config.provider_order = ["claude-code", "codex", "kimi-code", "ollama"]
    return config


class SimulatedClaudeCodeAdapter(ProviderAdapter):
    name = "claude-code"
    display_name = "Claude Code"
    is_local = False

    def check_available(self) -> tuple[bool, str]:
        return True, ""

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        return True

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        test_path = workspace_dir / "tests" / "test_csv.py"
        content = test_path.read_text(encoding="utf-8")
        if "test_final_row_without_newline" not in content:
            content = content.rstrip() + REGRESSION_TEST
            test_path.write_text(content, encoding="utf-8")

        outcome = _run_pytest(
            workspace_dir,
            ["-q", "tests/test_csv.py", "-k", "final_row"],
        )
        decision = (
            "Preserve the public parser signature. "
            "Check whether the EOF path flushes the pending row."
        )
        next_action = (
            "Inspect src/csv_reader.py, fix the EOF path, then run the "
            "regression and full parser suite."
        )
        return ProviderResult(
            provider=self.name,
            status="quota_limited",
            summary="Usage window exhausted after reproducing failing test",
            next_action=next_action,
            cooldown_seconds=900,
            command_outcomes=[outcome],
            decisions=[decision],
        )


class SimulatedCodexAdapter(ProviderAdapter):
    name = "codex"
    display_name = "Codex"
    is_local = False

    def check_available(self) -> tuple[bool, str]:
        return True, ""

    def detect_quota_limit(self, output: str, exit_code: int | None = None) -> bool:
        return False

    def execute(self, checkpoint: Checkpoint, workspace_dir: Path) -> ProviderResult:
        reader = workspace_dir / "src" / "csv_reader.py"
        reader.write_text(CSV_READER_FIXED, encoding="utf-8")
        outcome = _run_pytest(workspace_dir, ["-q", "tests/test_csv.py"])
        return ProviderResult(
            provider=self.name,
            status="completed" if outcome.status == "passed" else "failed",
            summary="Parser fixed; full CSV test suite passed"
            if outcome.status == "passed"
            else outcome.summary,
            command_outcomes=[outcome],
        )


class SimulatedOllamaAdapter(SimulatedCodexAdapter):
    name = "ollama"
    display_name = "Ollama"
    is_local = True


def _print_transcript(event_log: list[dict], checkpoint: Checkpoint) -> None:
    print("=" * 60)
    print("PlumbCode handover demo — CSV EOF regression")
    print("=" * 60)
    for idx, entry in enumerate(event_log, start=1):
        if entry.get("event") == "handover":
            print(
                f"\n[Handover {idx}] {entry.get('from')} → {entry.get('to')}: "
                f"{entry.get('reason')}"
            )
            continue
        print(
            f"\n[Step {idx}] Provider: {entry.get('provider')} — "
            f"{entry.get('status')}"
        )
        if entry.get("summary"):
            print(f"  Summary: {entry['summary']}")
        if entry.get("next_action"):
            print(f"  Next action: {entry['next_action']}")
    print("\n" + "-" * 60)
    print(f"Final session status: {checkpoint.status}")
    print(f"Active provider: {checkpoint.active_provider}")
    if checkpoint.next_action:
        print(f"Next action: {checkpoint.next_action}")
    print("=" * 60)


def run_demo(
    demo_dir: Path | None = None,
    keep: bool = False,
    local_only: bool = False,
    as_json: bool = False,
) -> dict:
    """Run the reproducible CSV parser handover demonstration."""
    owns_temp = demo_dir is None
    if demo_dir is None:
        demo_dir = Path(tempfile.mkdtemp(prefix="plumbcode-demo-"))

    try:
        _init_demo_repo(demo_dir)
        config = _plumbcode_config(local_only)
        save_config(demo_dir, config)

        adapters: dict[str, ProviderAdapter] = {
            "claude-code": SimulatedClaudeCodeAdapter(),
            "codex": SimulatedCodexAdapter(),
            "kimi-code": SimulatedCodexAdapter(),
            "ollama": SimulatedOllamaAdapter(),
        }

        router = ProviderRouter(demo_dir, config=config, adapters=adapters)
        engine = SessionEngine(demo_dir, router=router)

        plan = [
            "Reproduce failing regression for final row without newline",
            "Fix EOF flush in src/csv_reader.py",
            "Run full parser test suite",
        ]
        acceptance = [
            "Keep the final CSV row when the file ends without a newline.",
            "Preserve quoted-field behavior.",
        ]
        checkpoint = engine.start_session(
            goal="Fix CSV parser dropping the final row when input has no trailing newline",
            plan_steps=plan,
            acceptance_criteria=acceptance,
            preferred_provider="ollama" if local_only else "claude-code",
            next_action="Add regression test and reproduce the EOF bug",
        )
        initial_provider = checkpoint.active_provider

        checkpoint, event_log = engine.run_with_handover(checkpoint, adapters)

        tests_passed = checkpoint.status == "completed"
        if checkpoint.command_outcomes:
            suite_runs = [
                o
                for o in checkpoint.command_outcomes
                if "pytest" in o.command and "-k" not in o.command
            ]
            if suite_runs:
                tests_passed = suite_runs[-1].status == "passed" and checkpoint.status == "completed"

        summary = {
            "status": checkpoint.status,
            "initial_provider": initial_provider,
            "final_provider": checkpoint.active_provider,
            "handovers": len(checkpoint.handover_history),
            "tests_passed": tests_passed,
            "workspace_dir": str(demo_dir),
            "checkpoint": checkpoint.to_dict(),
            "event_log": event_log,
        }

        if as_json:
            print(json.dumps(summary, indent=2))
        else:
            _print_transcript(event_log, checkpoint)

        return summary
    finally:
        if owns_temp and not keep:
            shutil.rmtree(demo_dir, ignore_errors=True)