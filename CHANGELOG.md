# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-11-25

### Added

- PlumbCenter integration via `plumbcenter.py`: reads `~/.plumbnote/providers.json`, maps vendors to PlumbCode providers, never exposes secrets.
- Interactive `plumbcode init --wizard` / `plumbcode wizard` flow (`wizard.py`) with local-only mode, provider order, cooldown, and Ollama model prompts.
- Structured terminal UX (`ui.py`): provider tables, session status panels, and handover timelines with `NO_COLOR` / non-TTY fallback.
- `timeline`, `run`, and `wizard` commands; `--version` and `--no-color` global flags.
- Five built-in providers: Claude Code, Codex, Kimi Code, OpenCode (new), and Ollama.
- Subprocess provider adapters with timeout/interruption handling and quota / `retry-after` detection.
- Per-provider `timeout_seconds` and `extra_args` settings.
- GitHub Actions CI on Ubuntu and Windows (Python 3.10–3.12): `pytest`, `plumbcode --version`, `plumbcode demo --json`.
- MIT `LICENSE` and this changelog.

### Changed

- Version 1.0.0 with license, classifiers, keywords, and project URLs in `pyproject.toml`.
- `providers`, `status`, and `demo` text output now use tables, panels, and the handover timeline. `--json` payloads keep their existing fields.
- Checkpoints are written atomically; interrupted runs pause the session for verification.

### Fixed

- `checkpoint --next-action` and `--decision` are now saved.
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