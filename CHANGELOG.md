# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.1] - 2026-12-13

### Added

- `plumbcode tui`: **Try the demo** on the empty "No session yet" screen and in the command palette runs the simulated handover demo in a temporary repo inside the app and opens its timeline.

### Fixed

- `plumbcode tui`: the guide has a **Close (Esc)** button, and in a narrow terminal its topics sit above the steps instead of overflowing.

## [1.3.0] - 2026-12-13

### Upgrade notes

- The full-screen app needs the optional extra: `pipx install "plumbcode[tui]"` (or `pip install "plumbcode[tui]"`). The plain `plumbcode` install still has zero runtime dependencies.
- The one-line installers now install the v1.3.0 release tag by default.

### Added

- `plumbcode tui` (and `plumbcode-tui`): a full-screen terminal app built on Textual, as the optional `plumbcode[tui]` extra. It shows the session, plan, agents, live output, diff and test evidence, and starts, runs and hands over sessions through the same engine as the CLI. See docs/TUI.md.
- `plumbcode report` writes HTML and JUnit XML too (`--format html|junit`), and `--out DIR` writes `report.html`, `report.json`, `junit.xml` and `report.md` at once. JSON and Markdown reports now also list each session's result; the existing ledger keys are unchanged.
- `plumbcode guide`: step-by-step walkthroughs of the main workflows.
- MCP server: resources (guides, full CLI help, config JSON Schema, example configs), three prompts (`check_setup`, `review_handover`, `continue_session`), server `instructions`, and a `get_reference` tool for clients that only support tools.
- Update check: at most once a day in an interactive terminal, PlumbCode asks GitHub for the latest release in the background and says when a newer one exists. Off with `plumbcode update-check --off` or `PLUMBCODE_NO_UPDATE_CHECK=1`; never in CI or for `plumbcode mcp`.
- A GitHub Action (`action.yml`) that runs the offline demo or reports recorded sessions, with a job summary and a pull request comment.
- Claude Code plugin and marketplace (`plugins/plumbcode`, `.claude-plugin/marketplace.json`), MCP Registry metadata (`server.json`) and a publish job after the PyPI upload.
- Windows installer (`install.ps1`): installs `plumbcode[tui]` and adds a per-user Start Menu shortcut, PlumbCode, that opens the full-screen app (`PLUMBCODE_NO_SHORTCUT=1` skips it).
- Documentation site (GitHub Pages, `docs/`) with a quickstart, guides, privacy page, blog and a measured benchmark (`scripts/benchmark.py`); runnable `examples/`; SUPPORT, ROADMAP and CODE_OF_CONDUCT.

### Changed

- PlumbNote look and feel: terminal colours come from the family design tokens (24-bit where the terminal supports it), headings are bold instead of cyan, the accent marks only the next action and the active provider, and statuses are soft tints in sentence case. `--help` lists one command per row, `guide` highlights the commands to type, and the HTML report and docs site use the family palette in light and dark. Plain output (`NO_COLOR`, `--no-color`, pipes), exit codes and `--json` are unchanged. See docs/UI_AUDIT.md.
- CI: GitHub Actions updated (`actions/checkout` 7.0.1, `actions/setup-python` 7.1.0, `actions/upload-artifact` 7.0.2, `actions/download-artifact` 8.0.2).

## [1.2.0] - 2026-12-13

### Upgrade notes

- Python 3.11 or newer is required (3.10 is end-of-life).
- Exit codes follow the Plumbnote suite table (README, "Exit codes"): 0 ok, 1 negative result, 2 usage/config/input, 3 runtime/environment, 130 Ctrl-C. Several commands changed code, for example a missing session now exits 2, a busy workspace or `demo` without Git exits 3, and `q` at the `resume --interactive` prompt exits 0.
- Commands, arguments, hooks, `verify_command`, `allow_auto_approve` and a provider `route` set in a repository's `.plumbcode/config.json` now run only after you trust them (`plumbcode trust` or `--trust`). The trust fingerprint includes the Ollama `model` and the `route`, so a config you trusted on an earlier `main` build asks once more.
- The one-line installers install this release tag by default (`PLUMBCODE_REF=main` for unreleased code).

### Added

- `plumbcode mcp`: a local MCP server for Claude Desktop, Claude Code, Cursor, VS Code, Codex, Gemini and OpenCode (`plumbcode mcp setup --client ...`), plus a Claude skill (`plumbcode skill install`).
- `verify_command`: PlumbCode runs your tests itself at a limit and on completion, so real test output travels with the handover.
- `plumbcode history`, `config --timeout`, `config --clear-cooldown`, a workspace lock, and setup help that says which provider CLI to install.
- A per-provider `route` (for example `"route": "openrouter"` for Codex or Kimi Code through OpenRouter) keeps that vendor's API key in the CLI's environment; every other vendor's key is still removed.
- Release tags are set up to publish to PyPI with trusted publishing (`publish.yml`).

### Changed

- Ollama counts as local on loopback, RFC 1918 private addresses, link-local addresses and `*.local` hosts, so a GPU box on your LAN works with `local_only`.
- Auth and network failures stop with an actionable reason instead of a handover; usage limits are recognised in more wordings.
- A provider that exits 0 without a `verify_command` is recorded as `unverified`, not `completed`.
- `plumbcode demo` runs on a plain install with no account, key or config.

### Fixed

- Security: a cloned repository could run programs through planted executables (`claude.bat`, `git.exe`), Git filter drivers, symlinked `.plumbcode` files or crafted session ids; an agent could mark its own work verified. All are now refused.
- Many redaction, Windows process-tree, encoding and crash fixes. See the Git history for the full list.

## [1.1.0] - 2026-11-30

### Added

- One-line installers: `install.sh` (macOS / Linux / WSL / Git Bash) and `install.ps1` (Windows PowerShell 5.1+ and 7+). They prefer `pipx`, then `uv`, then a private virtualenv, and support `PLUMBCODE_REF` / `PLUMBCODE_SOURCE` / `PLUMBCODE_HOME` overrides.
- CI job that runs both installers on Ubuntu, macOS, and Windows (including the no-pipx/uv venv fallback and Windows PowerShell 5.1).
- `plumbcode doctor`: checks the Git workspace, `.plumbcode/config.json`, `~/.plumbnote/providers.json`, keyring/DPAPI/env credential presence (boolean only), provider CLI availability, cooldowns, and optional `--probe-endpoints` reachability (`--json` supported).
- Local usage & handover ledger (`.plumbcode/ledger.jsonl`) and `plumbcode report --format text|json|markdown [--session ID] [--output PATH]`.
- `hooks.pre_handover` / `hooks.post_handover` commands in `.plumbcode/config.json`, run without a shell, with `PLUMBCODE_*` metadata env vars, a timeout, and secret-redacted output.

### Changed

- `pyproject.toml` uses an SPDX `license = "MIT"` expression and `license-files` (setuptools >= 77), removing the deprecated license table and classifier.
- README leads with install commands, badges, and docs for hooks and the ledger.

### Fixed

- `run_subprocess` returns exit code 126 instead of raising when a hook or provider binary exists but cannot be executed.
- Malformed `.plumbcode/config.json` values no longer crash config loading or `doctor`.
- Handover reasons containing `|` or newlines no longer break the Markdown report table.

## [1.0.0] - 2026-11-26

### Added

- PlumbCenter integration (`plumbcenter.py`): reads `~/.plumbnote/providers.json` (respecting `PLUMBNOTE_HOME`), maps vendors to PlumbCode providers, validates safe `base_url` values, and checks keyring/DPAPI/env credentials without ever exposing secrets.
- Interactive `plumbcode init --wizard` / `plumbcode wizard` flow (`wizard.py`) with local-only mode, provider order, cooldown, and Ollama model prompts.
- Structured terminal UX (`ui.py`): provider tables, session status panels, and handover timelines with `NO_COLOR`, non-TTY, and legacy code-page ASCII fallback.
- `timeline`, `run`, and `wizard` commands; `--version` and `--no-color` global flags.
- Five built-in providers: Claude Code, Codex, Kimi Code, OpenCode, and local Ollama.
- Subprocess provider adapters (`runner.py`, `providers.py`) with UTF-8 I/O, Windows `.cmd` shim resolution, process-tree termination on timeout/interrupt, and quota / `retry-after` detection (`quota.py`).
- Per-provider `timeout_seconds` and `extra_args` settings.
- GitHub Actions CI on Ubuntu and Windows (Python 3.10–3.12): `pytest`, non-editable install smoke test, `plumbcode --version`, and `plumbcode demo --json`.
- MIT `LICENSE`, `RELEASE.md` v1.0.0 release checklist, and this changelog.

### Changed

- Version 1.0.0 with MIT license, classifiers, keywords, and project URLs in `pyproject.toml`.
- `providers`, `status`, and `demo` text output now use structured tables, panels, and the handover timeline while keeping `--json` payloads backwards-compatible.
- Checkpoints are written atomically; interrupted runs pause for verification; text-only `OllamaAdapter` runs pause for review (`paused_for_review`) instead of falsely completing plan steps.
- `KimiCodeAdapter` invokes `kimi --print --prompt <brief>` and `SessionEngine.run_with_handover` automatically skips unavailable CLIs without applying a cooldown.

### Fixed

- `checkpoint --next-action` and `--decision` persistence.
- Windows UTF-8 stdin/stdout handling and `Ctrl+C` responsiveness in `runner.py`.
- Exit-0 runs mentioning "rate limit" in normal output are no longer misclassified as `quota_limited`.
- Output no longer fails on Windows consoles or pipes that cannot encode Unicode.

## [0.1.0] - 2026-11-25

### Added

- MVP CLI: `init`, `config`, `providers`, `start`, `checkpoint`, `status`, `handover`, `resume`, `demo`.
- Checkpoint store with workspace snapshots, command outcomes, and handover briefs.
- Provider router with cooldowns, local-only mode, and multi-provider fallback order.
- `SessionEngine` for session start, handover, resume, and `run_with_handover`.
- Reproducible CSV parser handover demo with simulated quota limit and real `pytest` execution.
- Initial README, assets, and unit tests for checkpoints, routing, and CLI/demo flows.

[1.3.1]: https://github.com/plumbnote/plumbcode/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/plumbnote/plumbcode/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/plumbnote/plumbcode/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/plumbnote/plumbcode/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/plumbnote/plumbcode/compare/2d75a71...v1.0.0
[0.1.0]: https://github.com/plumbnote/plumbcode/commit/2d75a71
