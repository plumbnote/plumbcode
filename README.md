<img src="assets/plumbcode.png" alt="PlumbCode" width="580">

# PlumbCode

[![CI](https://github.com/stepan4002/plumbcode/actions/workflows/ci.yml/badge.svg)](https://github.com/stepan4002/plumbcode/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/stepan4002/plumbcode)](https://github.com/stepan4002/plumbcode/releases)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Zero dependencies](https://img.shields.io/badge/runtime%20deps-0-brightgreen)

**Never lose a coding session to a rate limit again.** PlumbCode hands your task from Claude Code to Codex, Kimi Code, OpenCode, or a local Ollama model the moment one hits its usage limit, in the same Git working tree, with the goal, plan, diff, and failing-test evidence intact.

### Install

**macOS / Linux / WSL**

```bash
curl -fsSL https://raw.githubusercontent.com/stepan4002/plumbcode/main/install.sh | sh
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/stepan4002/plumbcode/main/install.ps1 | iex
```

Then, inside any Git repo:

```bash
plumbcode wizard     # pick your provider order (auto-detects PlumbCenter)
plumbcode demo       # watch a real quota handover end-to-end, no accounts needed
```

The installers need Python 3.10+ and Git. They use `pipx` or `uv` when available, otherwise a private virtualenv (`~/.local/share/plumbcode` or `%LOCALAPPDATA%\plumbcode`), and never touch your system Python. Pin a version with `PLUMBCODE_REF=v1.1.0`. Prefer to read before you pipe? Both scripts are short: [install.sh](install.sh) · [install.ps1](install.ps1).

Choose an order for **Claude Code**, **OpenAI Codex**, **Kimi Code**, **OpenCode**, and a local **Ollama** model. When the active provider hits a usage or rate limit, PlumbCode places it on cooldown, captures an atomic checkpoint (goal, plan, git diff, changed files, and test evidence), and hands the session to the next eligible provider in the same Git working tree.

**Project status · Production 1.1 CLI.** Zero third-party runtime dependencies, real subprocess provider adapters, structured quota/rate-limit signal detection, interactive setup wizard with PlumbCenter integration, `doctor` health checks, a local usage & handover ledger, pre/post-handover hooks, and a reproducible end-to-end handover demo.

![Concept animation showing Claude Code reaching its limit after a failing test, then Codex continuing from that test in the same workspace.](assets/handover.gif)

## What happens when a limit hits?

Imagine you ask Claude Code to fix a parser that drops the last row of a CSV file. It writes a regression test and reproduces the bug. Then its usage window closes before it can edit the parser.

1. **Record progress while the agent works.** PlumbCode writes atomic local checkpoints after meaningful edits and command outcomes. By the time the limit arrives, the failing test and current git diff are already captured.
2. **Choose the next eligible provider.** PlumbCode follows your project's fallback order, skips disabled or cooling-down providers, enforces `local_only` rules when enabled, and checks required capabilities.
3. **Resume at the first unfinished step.** Codex (or Kimi Code, OpenCode, or local Ollama) receives the structured handover brief, inspects the working tree, verifies any interrupted commands before retrying, and finishes the fix. If every provider is unavailable, the session pauses cleanly with its checkpoint intact.

### Example handover

| What the next agent receives | Example from the parser fix |
| --- | --- |
| Goal and acceptance criteria | Keep the final CSV row when the file ends without a newline. Preserve quoted-field behavior. |
| Workspace and edits | Branch `fix/csv-eof`. New regression in `tests/test_csv.py`. Parser implementation still untouched. |
| Evidence | `pytest -q tests/test_csv.py -k final_row` failed. Expected two rows and got one. |
| Decision and open question | Preserve the public parser signature. Check whether the EOF path flushes the pending row. |
| Next action | Inspect `src/csv_reader.py`, fix the EOF path, then run the regression and full parser suite. |

## Quickstart

After [installing](#install):

```bash
plumbcode --version
plumbcode wizard          # interactive setup (reads ~/.plumbnote/providers.json if present)
plumbcode doctor          # check git, config, credentials, and which provider CLIs are on PATH
plumbcode demo            # run the reproducible CSV EOF quota-handover demo
```

From source instead (for development):

```bash
git clone https://github.com/stepan4002/plumbcode.git
cd plumbcode
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q
```

The demo uses **simulated providers** (no accounts or API calls); the Git repository and the test runs are real.

PlumbCode itself never needs an API key. Each provider CLI (`claude`, `codex`, `kimi`, `opencode`, `ollama`) keeps its own login; PlumbCode only decides which one to run and what to tell it.

Use `plumbcode demo --json` for machine-readable output, `--local-only` to route strictly to local Ollama, or `--keep --dir /path/to/dir` to inspect the generated demo repository afterward.

## Interactive wizard

```bash
plumbcode wizard                       # or: plumbcode init --wizard
plumbcode wizard --non-interactive     # accept the defaults, for scripts
```

The wizard asks for local-only mode, the provider fallback order, a default cooldown (900 seconds unless you have changed it), and the Ollama model, then saves `.plumbcode/config.json` and prints the provider table. Run it again at any time: it starts from your existing config, and a blank answer keeps the current value. `init --wizard` refuses to touch an existing config unless you add `--force`.

## PlumbCenter integration (`~/.plumbnote/providers.json`)

PlumbCenter is an optional companion tool from the same Plumbnote family that keeps a list of your AI providers in `~/.plumbnote/providers.json` and their API keys in the OS keyring. You do not need it: without that file the wizard simply asks for your provider order.

If you use **PlumbCenter**, `plumbcode wizard` (or `plumbcode init --wizard`) automatically reads `~/.plumbnote/providers.json` to detect your configured providers (OpenAI, Anthropic, Google Gemini, OpenRouter, Groq, Z.ai, Ollama, Kilo) and recommend an optimal PlumbCode fallback order and local Ollama model. Use `--plumbcenter-file PATH` to read a different file.

| PlumbCenter provider | PlumbCode provider |
| --- | --- |
| `anthropic` | `claude-code` |
| `openai` | `codex` |
| `openrouter`, `groq`, `google` / `gemini`, `zai` / `z.ai`, `kilo` | `opencode` |
| `ollama` (with its model, if listed) | `ollama` |

The file may be `{"providers": {...}}`, `{"providers": [...]}`, a bare list, or a bare mapping. Secrets stay in your OS keyring / Windows DPAPI: PlumbCode reads only names, types, enabled flags, and model names, and never copies anything else.

## Terminal output

`providers`, `status`, and `timeline` render plain tables and panels with no third-party dependencies. Color is used only on a terminal; `--no-color` or `NO_COLOR` turns it off, and consoles that cannot print Unicode get ASCII.

```text
$ plumbcode --no-color timeline
Handover timeline
Session 2026-11-25T23-48-50-083183+00-00
Goal: Fix CSV parser dropping the final row when input has no trailing newline

  ● Start ─► claude-code
  ├─ [2026-11-26 00:48:51] [FAILED] python -m unittest -q tests/test_csv.py -k final_row
  │    AssertionError: 1 != 2 : expected 2 rows, got 1
  ├─ [2026-11-26 00:48:52] Handover claude-code → codex
  │    Reason: Usage window exhausted after reproducing failing test
  │    Cooldown: 15m 0s
  ├─ [2026-11-26 00:48:53] [PASSED] python -m unittest -q tests/test_csv.py
  │    exit 0
  └─ Current: [COMPLETED] @ codex
```

## Supported provider adapters

| Provider | Adapter | CLI / Endpoint | Mode |
| --- | --- | --- | --- |
| Anthropic Claude Code | `ClaudeCodeAdapter` | `claude -p <brief>` | Cloud |
| OpenAI Codex | `CodexAdapter` | `codex exec <brief>` | Cloud |
| Kimi Code | `KimiCodeAdapter` | `kimi --print --prompt <brief>` | Cloud |
| OpenCode | `OpenCodeAdapter` | `opencode run <brief>` | Cloud / Multi-API |
| Local Ollama | `OllamaAdapter` | `ollama run <model> <brief>` + `/api/tags` probe | Local (`local_only` safe, advisory) |

> **Check permissions and untrusted checkouts before running `plumbcode run`.**
> - `KimiCodeAdapter` invokes `kimi --print --prompt`, where `--print` implies `--yolo` (auto-approves actions).
> - `OllamaAdapter` runs `ollama run`, which prints advisory text without editing files; PlumbCode pauses the session for review (`paused`) instead of marking plan steps completed.
> - `command` and `extra_args` are read from `.plumbcode/config.json`; inspect that file before running `plumbcode run` in an untrusted checkout.
> - Full multiline handover briefs are delivered via UTF-8 `stdin` and saved to `.plumbcode/handover_brief.md` so Windows `.cmd` shims work cleanly without argument truncation.

All adapters execute via `plumbcode.runner.run_subprocess` with timeout & interruption handling and feed output through `plumbcode.quota.detect_quota_signal` (including automatic `retry-after` duration parsing).

## CLI command reference

| Command | Purpose |
| --- | --- |
| `plumbcode init` | Create `.plumbcode/config.json` (supports `--order`, `--local-only`, `--force`, `--wizard`) |
| `plumbcode wizard` | Interactive setup wizard with PlumbCenter `~/.plumbnote/providers.json` detection |
| `plumbcode config` | View or update provider order, `local_only`, enable/disable, and cooldowns |
| `plumbcode providers` | Render structured provider table with readiness, cooldowns, and `--check` live probes |
| `plumbcode start` | Start a new session with goal, plan steps, and acceptance criteria |
| `plumbcode checkpoint` | Inspect, render handover brief (`--brief`), or update steps, decisions, and command outcomes |
| `plumbcode status` | Render structured session status panel with plan progress bar |
| `plumbcode timeline` | Render visual chronological handover & command evidence timeline |
| `plumbcode handover` | Hand the active session to the next eligible provider (or pause if none eligible) |
| `plumbcode resume` | Resume a paused session (`--replay`, `--interactive`, `--run`, `--stream`, `--provider`) |
| `plumbcode run` | Execute the active session through configured provider adapters with automatic handover (`--session`, `--max-handovers`, `--stream`, `--json`) |
| `plumbcode doctor` | Verify Git workspace, `~/.plumbnote/providers.json` (`PLUMBNOTE_HOME`), keyring credentials, and provider/quota health |
| `plumbcode report` | Export the local session & handover ledger (`.plumbcode/ledger.jsonl`) as text, JSON, or Markdown |
| `plumbcode demo` | Run the reproducible CSV parser quota-handover demo |

Global flags go before the command: `--workspace PATH`, `--no-color`, `--version`. `providers`, `status`, `timeline`, `run`, and `demo` accept `--json`.

## Multi-provider configuration

Project configuration lives at `.plumbcode/config.json`:

- **`provider_order`** — fallback sequence (default: `claude-code`, `codex`, `kimi-code`, `opencode`, `ollama`)
- **`local_only`** — when `true`, only local providers (`ollama`) are eligible; cloud providers are never invoked, including by `run` on a session that started on one
- **Per-provider settings** — `enabled`, `cooldown_seconds`, `command`, `model`, `timeout_seconds`, `extra_args`, `capabilities`

Cooldown timestamps persist in `.plumbcode/provider_state.json`. Atomic session checkpoints live under `.plumbcode/checkpoints/`.

### Handover hooks

Run your own commands around every handover, for example to post to chat, snapshot the branch, or run a linter before the next agent starts:

```json
{
  "hooks": {
    "pre_handover": ["git stash list"],
    "post_handover": ["python scripts/notify.py"]
  }
}
```

Hooks run in the workspace without a shell, time out after 30 seconds, get `PLUMBCODE_HOOK`, `PLUMBCODE_SESSION_ID`, `PLUMBCODE_FROM_PROVIDER`, `PLUMBCODE_TO_PROVIDER`, and `PLUMBCODE_HANDOVER_REASON` in their environment, and have their output secret-redacted before it is logged.

### Usage & handover ledger

Every session start, provider run, handover, and hook run is appended to `.plumbcode/ledger.jsonl`. Summarize it with:

```bash
plumbcode report                                   # text summary
plumbcode report --format markdown --output report.md
plumbcode report --format json --session <ID>
```

### Environment variables

All optional. PlumbCode has no `.env` file; it reads these from the process environment.

| Variable | Used by | Effect |
| --- | --- | --- |
| `PLUMBNOTE_HOME` | `wizard`, `doctor` | Directory holding `providers.json` (default `~/.plumbnote`) |
| `OLLAMA_HOST` | Ollama adapter | Ollama server URL for the availability probe (default `http://127.0.0.1:11434`) |
| `NO_COLOR` / `FORCE_COLOR` | all output | Disable / force ANSI color |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `ZAI_API_KEY`, `KILO_API_KEY` | `doctor` | Only checked for presence (never read or logged) when reporting PlumbCenter credentials |
| `PLUMBCODE_REF`, `PLUMBCODE_SOURCE`, `PLUMBCODE_HOME` | installers | Git ref to install, alternate pip source, venv location for the fallback install |

## Project structure

```text
src/plumbcode/
  cli.py          argparse entry point for every `plumbcode` command
  engine.py       session lifecycle: start, run with automatic handover, resume, pause
  models.py       dataclasses for config, checkpoints, provider results (JSON round-trip)
  providers.py    provider adapters (claude, codex, kimi, opencode, ollama) and the fallback router
  quota.py        rate-limit / usage-limit detection and retry-after parsing
  checkpoint.py   atomic checkpoint store, handover brief, secret redaction
  runner.py       subprocess runner with timeouts and process-tree kill
  git_utils.py    branch / changed files / diff snapshot of the workspace
  hooks.py        pre/post-handover hooks
  ledger.py       usage & handover ledger and `report` exports
  doctor.py       `doctor` health checks
  plumbcenter.py  optional PlumbCenter import (metadata only, never secrets)
  wizard.py       interactive setup
  ui.py           dependency-free tables, panels and timeline rendering
  demo.py         self-contained handover demo with simulated providers
tests/            pytest suite (no network, no real provider accounts)
install.sh, install.ps1   one-line installers
```

## Running tests & CI

```bash
pip install -e ".[dev]"
pytest -v
```

GitHub Actions CI (`.github/workflows/ci.yml`) runs the full `pytest` suite, `plumbcode --version`, and `plumbcode demo --json` across Python 3.10, 3.11, and 3.12 on Ubuntu and Windows, and runs both one-line installers on Ubuntu, macOS, and Windows (including Windows PowerShell 5.1).

## Release, Contributing & Security

- See [CHANGELOG.md](CHANGELOG.md) for version history.
- See [RELEASE.md](RELEASE.md) for the release & packaging verification checklist.
- See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and PR guidelines.
- See [SECURITY.md](SECURITY.md) for secret isolation (`~/.plumbnote/providers.json` / `PLUMBNOTE_HOME`) and vulnerability reporting.

## More from Plumbnote

- **[PlumbCheck](https://github.com/stepan4002/plumbcheck)**: unit tests for what your AI agent *does*: tool calls, approvals and prompt injection, replayed from fixtures in CI.
- All projects: [github.com/stepan4002](https://github.com/stepan4002) · [plumbnote.com](https://plumbnote.com)

## License

MIT License — see [LICENSE](LICENSE).
