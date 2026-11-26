# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[1.0.0]: https://github.com/stepan4002/plumbcode/compare/2d75a71...v1.0.0
[0.1.0]: https://github.com/stepan4002/plumbcode/commit/2d75a71
