# Contributing to PlumbCode

Thank you for contributing to PlumbCode!

## Development Setup

```bash
git clone https://github.com/plumbnote/plumbcode.git
cd plumbcode
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev,tui]"     # tui: Textual, for the app and its tests
pytest -v
```

PlumbCode intentionally has **zero third-party runtime dependencies** (Python 3.11+ standard library only). The one exception is the optional `tui` extra (Textual), imported only by `plumbcode/tui.py` and only when you run `plumbcode tui`. Keep runtime code dependency-free unless there is an explicit architectural decision to add a dependency.

## Pull Request Workflow

1. Create a feature branch from `main` (never commit directly to `main`):
   ```bash
   git checkout -b feat/your-change main
   ```
2. Add or update unit/integration tests covering your change.
3. Verify the full test suite and handover demo pass locally:
   ```bash
   pytest -v
   plumbcode --version
   plumbcode demo --json
   ```
4. Open a Pull Request against `main` with a clear summary and verification output.

## Adding or Updating a Provider Adapter

- Subclass `ProviderAdapter` in `src/plumbcode/providers.py`.
- Check the command line against the CLI's real `--help` and set `verification` to what you actually did: `verified live on <date>`, `verified against CLI help only on <date>`, or `simulated`. Never claim more.
- Add realistic limit, auth and network outputs for the provider to `FAILURE_SAMPLES` in `tests/test_mvp_hardening.py`.
- Register quota/rate-limit patterns in `src/plumbcode/quota.py` (never match `exit_code == 0` runs as quota limits).
- Keep CLI arguments single-line and deliver multiline handover briefs via UTF-8 `stdin` + `.plumbcode/handover_brief.md` for Windows `.cmd` shim compatibility.
- If the adapter cannot edit workspace files (e.g. text-only inference CLIs), set `can_edit_files = False` so exit 0 pauses for manual review rather than falsely completing plan steps.
- Add mocked and unmocked regression tests in `tests/test_adapters_and_recovery.py` or `tests/test_failover_matrix.py`.
