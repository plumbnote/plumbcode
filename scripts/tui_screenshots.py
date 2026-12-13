"""Screenshots of `plumbcode tui` (dark and light) as SVG, for the README and docs/design/.

Usage: python scripts/tui_screenshots.py OUT_DIR      (needs: pip install -e ".[tui]")

Builds the `plumbcode demo` repo with its SIMULATED agents (scripted local CLI, no account, no
network), runs the session from inside the TUI, and saves Textual's own SVG export.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from plumbcode import __version__, demo
from plumbcode.engine import SessionEngine
from plumbcode.providers import ProviderRouter, save_config
from plumbcode.trust import record_trust
from plumbcode.tui import PlumbCodeApp


async def shoot(out: Path) -> None:
    ws = Path(tempfile.mkdtemp(prefix="plumbcode-tui-")) / "csv-parser"
    demo._init_demo_repo(ws)
    config, adapters = demo._demo_config(local_only=False)
    save_config(ws, config)
    record_trust(ws, config)
    engine = SessionEngine(ws, router=ProviderRouter(ws, config=config, adapters=adapters))
    engine.start_session(
        goal="Fix CSV parser dropping the final row when input has no trailing newline",
        plan_steps=["Reproduce failing regression for final row without newline",
                    "Fix EOF flush in src/csv_reader.py", "Run full parser test suite"],
        next_action="Add regression test and reproduce the EOF bug",
    )
    app = PlumbCodeApp(ws, engine=engine)
    app.tokens_name = "dark"
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.sub_title = "~/code/csv-parser  ·  v" + __version__  # not the temp path
        await pilot.pause()
        app.save_screenshot("tui-dark.svg", str(out))
        await pilot.press("d")
        app.query_one("#main").active = "tab-diff"
        await pilot.pause()
        app.save_screenshot("tui-light.svg", str(out))


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/design").resolve()
    target.mkdir(parents=True, exist_ok=True)
    asyncio.run(shoot(target))
    print(f"Wrote {target / 'tui-dark.svg'} and {target / 'tui-light.svg'}")
