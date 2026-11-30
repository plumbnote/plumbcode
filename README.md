<img src="assets/plumbcode.png" alt="PlumbCode" width="580">

# PlumbCode

**Multi-provider AI coding handover CLI for a shared Git workspace.**

Choose an order for **Claude Code**, **OpenAI Codex**, **Kimi Code**, **OpenCode**, and a local **Ollama** model. When the active provider hits a usage or rate limit, PlumbCode places it on cooldown, captures an atomic checkpoint (goal, plan, git diff, changed files, and test evidence), and hands the session to the next eligible provider in the same Git working tree.

**Project status · Production 1.0.0 CLI.** Zero third-party runtime dependencies, real subprocess provider adapters, structured quota/rate-limit signal detection, interactive setup wizard with PlumbCenter integration, and a reproducible end-to-end handover demo.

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

```bash
git clone https://github.com/stepan4002/plumbcode.git
cd plumbcode
pip install -e ".[dev]"

plumbcode --version
plumbcode wizard          # interactive setup (reads ~/.plumbnote/providers.json if present)
plumbcode demo            # run the reproducible CSV EOF quota-handover demo
```

The demo uses **simulated providers** (no accounts or API calls); the Git repository and `pytest` runs are real.

Use `plumbcode demo --json` for machine-readable output, `--local-only` to route strictly to local Ollama, or `--keep --dir /path/to/dir` to inspect the generated demo repository afterward.

## Interactive wizard

```bash
plumbcode wizard                       # or: plumbcode init --wizard
plumbcode wizard --non-interactive     # accept the defaults, for scripts
```

The wizard asks for local-only mode, the provider fallback order, a default cooldown (900 seconds unless you have changed it), and the Ollama model, then saves `.plumbcode/config.json` and prints the provider table. Run it again at any time: it starts from your existing config, and a blank answer keeps the current value. `init --wizard` refuses to touch an existing config unless you add `--force`.

## PlumbCenter integration (`~/.plumbnote/providers.json`)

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
  ├─ [2026-11-26 00:48:51] [FAILED] python -m pytest -q tests/test_csv.py -k final_row
  │    >       assert len(rows) == 2, f"expected 2 rows, got {len(rows)}"
  ├─ [2026-11-26 00:48:52] Handover claude-code → codex
  │    Reason: Usage window exhausted after reproducing failing test
  │    Cooldown: 15m 0s
  ├─ [2026-11-26 00:48:53] [PASSED] python -m pytest -q tests/test_csv.py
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

## Running tests & CI

```bash
pip install -e ".[dev]"
pytest -v
```

GitHub Actions CI (`.github/workflows/ci.yml`) runs the full `pytest` suite, `plumbcode --version`, and `plumbcode demo --json` across Python 3.10, 3.11, and 3.12 on Ubuntu and Windows.

## Release, Contributing & Security

- See [CHANGELOG.md](CHANGELOG.md) for version history.
- See [RELEASE.md](RELEASE.md) for the v1.0.0 release & packaging verification checklist.
- See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and PR guidelines.
- See [SECURITY.md](SECURITY.md) for secret isolation (`~/.plumbnote/providers.json` / `PLUMBNOTE_HOME`) and vulnerability reporting.

## License

MIT License — see [LICENSE](LICENSE).

## Repository topics

`ai-coding` · `coding-agent` · `multi-provider` · `agent-handoff` · `llm-orchestration` · `claude-code` · `openai-codex` · `kimi-code` · `opencode` · `ollama` · `local-llm` · `cli`
