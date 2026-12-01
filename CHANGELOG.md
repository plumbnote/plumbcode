# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `plumbcode demo` now runs on a plain install: its throwaway test suite uses stdlib `unittest` instead of pytest (which the installers do not install), and its initial commit no longer needs a configured git identity.
- Workspace snapshots read git output as UTF-8, so non-ASCII diffs no longer crash on Windows.

### Changed

- Removed unused imports; added `.gitleaks.toml` and a broader `.gitignore`.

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

[Unreleased]: https://github.com/stepan4002/plumbcode/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/stepan4002/plumbcode/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/stepan4002/plumbcode/compare/2d75a71...v1.0.0
[0.1.0]: https://github.com/stepan4002/plumbcode/commit/2d75a71
