# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

Work since 1.1.0, on `main`; not tagged or published.

### Upgrade notes (breaking)

- Exit codes follow the suite table (README, "Exit codes"): 0 ok, 1 negative result, 2 usage/config/input, 3 runtime/environment, 130 interrupted. A missing session or checkpoint exits `2` (was `1`); `init` over an existing config and a closed stdin at a prompt exit `2`. A busy workspace, no installed provider CLI, a provider network failure, I/O and internal errors exit `3`. Ctrl-C while a provider runs exits `130` (was `1`). `handover` and `start` that leave the session paused exit `1` (were `0`). Unexpected errors print one line; `--debug` or `PLUMB_DEBUG=1` shows the traceback.

### Added

- `plumbcode mcp`: a local MCP server (stdio, standard library only) with three read-only tools: `doctor` (never starts a provider CLI), `session_status` and `handover_brief`. `plumbcode mcp setup --client {claude-desktop,cursor,vscode,claude-code,codex,gemini,opencode}` writes the client's config (keeping other servers, with a `.bak`) or prints the command to run; `--print` writes nothing. `plumbcode skill install` / `skill path` ship a Claude skill inside the package.
- When no provider CLI is ready, `doctor`, `start` and `run`/`resume --run` (exit 3) list the CLIs PlumbCode looked for on `PATH`, in routing order, with an install command or link for each, and point to `plumbcode demo`.
- `plumbcode <command> --help` now describes the command, not only its flags.
- Trust gate for executable config: `command`, `extra_args`, `verify_command`, `hooks` and `allow_auto_approve` set in `.plumbcode/config.json` only run after you approve them (`plumbcode trust`, `--trust`, or a prompt). Approvals are hash-pinned in your home folder, so a cloned repo cannot pre-approve itself.
- `plumbcode config --timeout PROVIDER SECONDS`; the default provider timeout is now 2 hours (0 means no limit).
- `ProjectConfig.allow_auto_approve`: adapters that approve their own tool calls (kimi) are used only for an explicit `--provider` unless you opt in.
- `.plumbcode/.gitignore` (`*`) keeps session state out of Git.
- A workspace lock stops two `run`/`resume --run` processes editing one checkout at once.
- `verify_command` (`plumbcode config --verify "pytest -q"`): PlumbCode runs your tests itself when a provider hits a limit, so real test output travels with the handover, and again when a provider reports completion. A failing check pauses the session instead of marking it completed.
- Failure classification: usage and rate limits start a handover; authentication and network failures stop the session with an actionable reason and no cooldown. Tested against a table of sample CLI outputs.
- `plumbcode history` lists every session in the workspace.
- `plumbcode config --clear-cooldown PROVIDER`.
- `doctor` shows each provider CLI's version, the adapter's verification level ("verified against CLI help only on 2026-12-08" for all five; none is "verified live"), and corrupt or half-written checkpoints.
- The handover brief now includes the uncommitted diff and tells the next provider how to record progress and not to discard uncommitted changes.

### Changed

- `plumbcode providers` without `--check` shows `[ENABLED]` instead of `[READY]`, because availability was not probed. `--json` rows gain `"checked"`.
- A provider that exits 0 without a `verify_command` is recorded as `unverified`, not `completed`, and no plan steps are ticked. Configure `verify_command` to get `completed`.
- The handover diff is taken against the commit the session started from, so work an agent committed is included.
- "Local only" is decided by the adapter (and, for Ollama, a loopback host and a non-cloud model), not by a config flag.
- Read-only commands (`status`, `doctor`, `history`, `resume` without `--run`...) never run `git init`; only `start` does. `resume` without `--run` changes nothing.
- Each provider runs without other vendors' API keys in its environment.
- CI runs Python 3.10 to 3.13 on Ubuntu and Windows and 3.12 on macOS, plus Ruff; GitHub Actions are pinned by commit SHA; release notes come from this file and releases carry `SHA256SUMS`. The package version is read from `plumbcode.__version__` only.
- `plumbcode demo` runs its two simulated providers as real subprocesses through the same adapter pipeline as a provider CLI. They are named `simulated-*` everywhere, the second one refuses to act without the handed-over evidence, and the pass/fail evidence comes from PlumbCode's own test runs.
- Project status is stated as beta; the PyPI classifier is `4 - Beta`.
- Errors go to stderr with a next step. Exit codes are listed under "Upgrade notes" above.
- Links, installers and package metadata point at `github.com/plumbnote/plumbcode`.
- Removed unused imports; added `.gitleaks.toml` and a broader `.gitignore`.
- README opens with one-line install per OS (plus `pipx`), a no-setup first run (`plumbcode demo`) and next steps. `plumbcode demo` and the installers end with the next command to run.
- Internal cleanup with no behaviour change: shared handover recording in the engine, one result builder in the provider adapters, and removed unused helpers (`ProviderAdapter.detect_quota_limit`, `ProviderResult.from_dict`, `HookOutcome.to_dict`).
- `resume` without `--run` on a completed session says it is completed instead of naming a provider it would use.

### Fixed

- Security: `git status`/`git diff` in a checkout could run a `filter.<name>.clean` command defined in that repo's own `.git/config` (for example from `doctor`). Filter drivers from the repo config (including a per-worktree `config.worktree`) are now switched off while PlumbCode reads Git state; your global ones (git-lfs) still work.
- A second `run` or `resume --run` in a busy workspace could re-check and save the session (changing its provider or status) before it was refused. The run lock is now taken first.
- A workspace inside a larger repository listed changed files from outside the workspace in the brief and in `doctor`.
- A session started while no provider was eligible never recorded its base commit, so later diffs missed committed work.
- Verify output made of one long line was stored as empty in the brief; a `null` output tail in a checkpoint crashed the brief.
- The `UNVERIFIED` badge lost its warning colour; an epoch reset time (`|1750000000`) ignored the given clock.
- `plumbcode demo` errors now use the `plumbcode: error:` prefix.
- PlumbCenter keys are found under the contract names: keyring account `<id>` and DPAPI file `secrets/<id>.bin`, with the older `provider.<id>` and `.dpapi` names still read.
- Session ids are validated, so `--session ../../x` can no longer write outside `.plumbcode/`.
- Security: a checkout could commit `.plumbcode`, `.plumbcode/checkpoints`, `handover_brief.md` or `ledger.jsonl` as a symlink (or a Windows junction), and PlumbCode wrote through it to a file outside the repository. Such links are now refused (exit 2) or replaced, never followed.
- Security: a provider that edited its own checkpoint file during a run could set `verified`, `status`, `base_commit` or `active_provider`. Those fields are now kept from PlumbCode's own copy; ticked plan steps, decisions and recorded evidence are still taken from the file. `base_commit` read from disk must be a full commit id.
- Security: an Ollama `model` starting with `-` is rejected (it would become a CLI option), a `model` with a `/` (pulled from a registry) needs trust like `command`, and the model is part of the trust fingerprint. An `ollama` entry whose `command` is another CLI no longer counts as local.
- On Windows, arguments with cmd.exe metacharacters are refused for `.cmd`/`.bat` provider shims instead of being re-parsed by cmd.exe.
- Config and state files with wrong types are rejected with the file name instead of crashing later.
- Security: a program planted in the checkout (`claude.bat`, `git.exe`) could be executed by `doctor`, `run`, hooks and `verify_command` on Windows. Bare command names, `git` included, are now resolved on `PATH` only.
- Two PlumbCode processes saving in one repo no longer crash with `PermissionError` (unique temp files, short retry).
- Redaction now covers Stripe `sk_live_`/`sk_test_`, `hf_`, `glpat-`, `npm_` tokens, `Authorization: Basic`, values starting with `$` that are not `$VAR`, dotted values, and short values of exact secret names (`PASSWORD=hunter2`).
- A huge `retry-after` no longer raises `OverflowError`; cooldowns are capped at 7 days.
- Windows: grandchild processes whose parent had already exited survived a timeout or Ctrl-C. Provider CLIs now run in a Job Object (#2).
- Progress an agent recorded with `plumbcode checkpoint` during a run was overwritten when the run ended.
- A provider that kept returning `progress` could loop forever; provider runs per `run` are now capped.
- `resume --provider NAME` silently used another provider when NAME was disabled or cooling down (#6).
- Redaction missed `token=...`, `secret: ...`, `--api-key VALUE`, AWS keys, PEM blocks, Slack tokens, JWTs and URL passwords, and mangled ordinary code such as `api_key = os.environ.get(...)` (#6). `.env` and key files are now kept out of diffs.
- `plumbcode demo --dir PATH` ran `git add .` and committed in an existing directory; it now refuses a non-empty one.
- The demo's buggy fixture parser failed its own baseline tests.
- Corrupt `.plumbcode` JSON produced a traceback; the error now names the file and how to recover.
- `OLLAMA_HOST=0.0.0.0` (a bind address) made the availability probe fail.
- Model output that merely mentioned "rate limit" in a failing run could be taken for a usage limit; only the end of the output is scanned now.
- "You've hit your session limit", "weekly limit reached", `rate_limit_error` and "try again in 3 hours 12 minutes" are now recognised.
- `plumbcode demo` now runs on a plain install: its throwaway test suite uses stdlib `unittest` instead of pytest (which the installers do not install), and its initial commit no longer needs a configured git identity.
- Workspace snapshots read git output as UTF-8, so non-ASCII diffs no longer crash on Windows.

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

[Unreleased]: https://github.com/plumbnote/plumbcode/compare/v1.1.0...HEAD
[1.2.0]: https://github.com/plumbnote/plumbcode/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/plumbnote/plumbcode/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/plumbnote/plumbcode/compare/2d75a71...v1.0.0
[0.1.0]: https://github.com/plumbnote/plumbcode/commit/2d75a71
