"""SIMULATED provider CLI, used only by ``plumbcode demo``.

It stands in for a coding-agent CLI so the demo needs no account, network or model. It runs
as a real subprocess, so everything around it is the real product: the adapter pipeline, the
brief on stdin, exit codes, limit detection from stderr, checkpoints, cooldown and handover.
Its "intelligence" is a scripted edit; nothing here is a real provider.

Usage: python _demo_agent.py {limited|finisher|solo}   (cwd = the demo workspace)
"""

from __future__ import annotations

import sys
from pathlib import Path

# Run as a script file, so make the package importable however PlumbCode was installed.
sys.path[0] = str(Path(__file__).resolve().parents[1])

from plumbcode.cli import main as plumbcode_cli  # noqa: E402

TEST_FILE = Path("tests/test_csv.py")
PARSER_FILE = Path("src/csv_reader.py")

REGRESSION_TEST = '''
    def test_final_row_without_newline(self):
        """Regression: file without trailing newline must keep the final row."""
        rows = parse_csv("header,val\\nrow1,a")
        self.assertEqual(len(rows), 2, f"expected 2 rows, got {len(rows)}")
        self.assertEqual(rows[-1], ["row1", "a"])
'''

EOF_RETURN = "    return rows\n"
EOF_FLUSH = (
    "    # Flush the last row when the input does not end with a newline.\n"
    "    if field or row:\n"
    '        row.append("".join(field))\n'
    "        rows.append(row)\n"
)


def _say(message: str) -> None:
    print(f"[simulated agent] {message}", flush=True)


def _record(*args: str) -> None:
    """Record progress through the real ``plumbcode checkpoint`` command."""
    plumbcode_cli(["--workspace", ".", "checkpoint", *args])


def _write_regression_test() -> None:
    content = TEST_FILE.read_text(encoding="utf-8")
    if "test_final_row_without_newline" not in content:
        TEST_FILE.write_text(content.rstrip("\n") + "\n" + REGRESSION_TEST, encoding="utf-8")
    _say(f"added regression test to {TEST_FILE.as_posix()}")
    _record(
        "--step-done", "step-0",
        "--decision", "Preserve the public parse_csv signature; the bug is in the end-of-input path.",
        "--next-action", "Fix the EOF flush in src/csv_reader.py, then run the full parser suite.",
    )


def _fix_parser() -> int:
    source = PARSER_FILE.read_text(encoding="utf-8")
    if EOF_FLUSH not in source:
        if source.count(EOF_RETURN) != 1:
            print("[simulated agent] parser does not look like the demo fixture; not editing", file=sys.stderr)
            return 2
        PARSER_FILE.write_text(source.replace(EOF_RETURN, EOF_FLUSH + EOF_RETURN), encoding="utf-8")
    _say(f"fixed the EOF flush in {PARSER_FILE.as_posix()}")
    _record("--step-done", "step-1", "--next-action", "Run the full parser suite.")
    return 0


def main(argv: list[str]) -> int:
    role = argv[1] if len(argv) > 1 else ""
    brief = sys.stdin.read()

    if role == "limited":
        _write_regression_test()
        # Wording modelled on a real usage-limit message; PlumbCode must detect it from stderr.
        print("Claude usage limit reached. Your limit will reset in 15 minutes.", file=sys.stderr)
        return 1

    if role == "finisher":
        # Work only from what the handover actually delivered: the diff and the failing test.
        missing = [
            needle
            for needle in ("test_final_row_without_newline", "expected 2 rows, got 1")
            if needle not in brief
        ]
        if missing:
            print(f"[simulated agent] handover brief is missing {missing}; refusing to guess", file=sys.stderr)
            return 2
        _say(f"received handover brief ({len(brief)} chars) with the failing regression test")
        return _fix_parser()

    if role == "solo":
        _write_regression_test()
        return _fix_parser()

    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
