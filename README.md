# PlumbCode

<!-- mcp-name: io.github.plumbnote/plumbcode -->

<img src="https://raw.githubusercontent.com/plumbnote/plumbcode/main/assets/plumbcode.png" alt="PlumbCode" width="580">

![The PlumbCode app (plumbcode tui): session, plan, agents in handover order, live output, diff and test evidence.](https://raw.githubusercontent.com/plumbnote/plumbcode/main/docs/design/tui-dark.svg)

![Concept animation showing Claude Code reaching its limit after a failing test, then Codex continuing from that test in the same workspace.](https://raw.githubusercontent.com/plumbnote/plumbcode/main/assets/handover.gif)

*The app, then a concept animation (not a recording; for the real thing, run `plumbcode demo`).*

When an AI coding CLI hits its usage limit, PlumbCode hands the task, with its goal, plan, Git diff and failing tests, to the next CLI (Claude Code, Codex, Kimi Code, OpenCode or a local Ollama model) in the same working tree.

[![CI](https://github.com/plumbnote/plumbcode/actions/workflows/ci.yml/badge.svg)](https://github.com/plumbnote/plumbcode/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/plumbnote/plumbcode)](https://github.com/plumbnote/plumbcode/releases)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Zero dependencies](https://img.shields.io/badge/runtime%20deps-0-brightgreen)

**Docs:** [plumbnote.github.io/plumbcode](https://plumbnote.github.io/plumbcode/) · [Quickstart](docs/QUICKSTART.md) · [App (TUI)](docs/TUI.md) · [Connect your agent](docs/CONNECT_YOUR_AGENT.md) · [Providers and routing](docs/PROVIDERS_AND_ROUTING.md) · [Local vs cloud](docs/LOCAL_VS_CLOUD.md) · [Reports](docs/REPORTS.md) · [GitHub Action](docs/GITHUB_ACTION.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Privacy](docs/PRIVACY.md) · [Benchmark](docs/BENCHMARK.md) · [Look and feel](docs/UI_AUDIT.md) · [Examples](examples/) · [Blog](https://plumbnote.github.io/plumbcode/blog.html)

## Install

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/plumbnote/plumbcode/main/install.ps1 | iex
```

macOS / Linux / WSL:

```bash
curl -fsSL https://raw.githubusercontent.com/plumbnote/plumbcode/main/install.sh | sh
```

Or from PyPI with pipx (or pip) on any OS:

```bash
pipx install "plumbcode[tui]"     # the CLI and the full-screen app
pipx install plumbcode            # the CLI only, zero runtime dependencies
```

You need Python 3.11+ and Git. The two installers install the v1.3.1 release tag; pipx installs the latest release on PyPI. The Windows installer includes the app and adds a **PlumbCode** entry to the Start Menu that opens it; `install.sh` installs the CLI only; on macOS and Linux use `pipx install "plumbcode[tui]"` to get the app as well (see [Installer details](#installer-details)).

## The app

```bash
plumbcode tui            # in your Git repo; or plumbcode-tui, or the Start Menu entry on Windows
```

`plumbcode tui` is the main way to use PlumbCode: a full-screen terminal app over the same
sessions and `.plumbcode/` files as the CLI, so you can switch between the two at any time.

- **Left:** the session (ID, status, active agent, goal, next action, branch), the plan with each
  step's state, and the agent CLIs in handover order (looked up on `PATH`, never started; Ollama
  gets one ping to its server).
- **Tabs:** live output while an agent runs, the diff since the session started, the test
  evidence (including PlumbCode's own `verify_command` runs), the timeline, the handover brief and
  every session in the workspace (Enter opens one).

| Key | Does | CLI equivalent |
| --- | --- | --- |
| `n` | Start a session: goal, plan (one step per line), first action | `plumbcode start` |
| `r` | Run the session with automatic handover (resumes a paused one) | `plumbcode run` / `plumbcode resume --run` |
| Enter on an agent | Hand the session to that agent and run it | `plumbcode resume --provider NAME --run` |
| `h` | Hand over now, with a reason; optionally put the agent on cooldown | `plumbcode handover` |
| `F5` | Refresh | |
| `d` | Light or dark | |
| `?` | The guides (opens by itself the first time, when there is no session) | `plumbcode guide` |
| `q` | Quit (not while an agent runs; `Ctrl+Q` quits anyway) | |

Running an agent is a real AI session that edits files, exactly as with `plumbcode run`, and
commands from a repository's config run only after you trust them (the app shows them and asks).
Textual is an optional extra, so the CLI keeps zero runtime dependencies; without it
`plumbcode tui` prints the install command and exits `3`. More in [The app](docs/TUI.md).

## First run

```bash
plumbcode demo
```

No account, API key or config needed. It takes a few seconds and runs anywhere. `plumbcode guide` then walks you through each workflow step by step (`plumbcode guide setup`, `session`, `local`, `agent`, `reports`, `ci`). PlumbCode builds a throwaway Git repo with a CSV bug. A simulated Claude Code writes a failing test, then hits its usage limit. PlumbCode puts it on cooldown and runs the tests itself (they fail). Then it hands the brief to a simulated Codex, which fixes the bug, and runs the tests again (they pass). [Sample output](#terminal-output).

## Use it from Claude, Cursor, VS Code or your terminal agent

`plumbcode mcp` is a local MCP server (stdio, no extra dependency) with four read-only tools, the docs as resources, and three prompts. Connect a client once:

```bash
plumbcode mcp setup                          # what each client needs; changes nothing
plumbcode mcp setup --client claude-desktop  # adds PlumbCode to Claude Desktop's config, then restart it
plumbcode mcp setup --client cursor          # adds it to ~/.cursor/mcp.json
plumbcode mcp setup --client vscode          # prints the .vscode/mcp.json entry to paste
plumbcode mcp setup --client claude-code     # prints the `claude mcp add` command to run
plumbcode mcp setup --client codex           # prints the `codex mcp add` command to run
plumbcode mcp setup --client gemini          # adds it to ~/.gemini/settings.json (Gemini CLI)
plumbcode mcp setup --client opencode        # prints the `opencode mcp add` command to run
plumbcode skill install                      # Claude Code skill: when and how to use PlumbCode
```

**Claude Code plugin** (MCP server and skill in one step, after `pipx install plumbcode`): `/plugin marketplace add plumbnote/plumbcode`, then `/plugin install plumbcode@plumbnote`. Files: [plugins/plumbcode](plugins/plumbcode/). PlumbCode is also described for the official MCP Registry as `io.github.plumbnote/plumbcode` ([server.json](server.json)).

Add `--print` to see the JSON and write nothing. An existing config keeps its other servers and gets a `.bak` copy first. For Claude.ai or Claude Desktop, zip the folder `plumbcode skill path` shows and upload it as a skill.

Tools (each takes the project folder as `workspace`):

- `doctor`: which provider CLIs are installed, cooling down or missing, and what to fix (never starts one).
- `session_status`: a session's status, active provider, pause reason, goal and plan progress.
- `handover_brief`: the brief the next provider CLI would get, with the current Git diff.
- `get_reference`: the guides, full CLI help, config JSON Schema and example configs, for clients that only support tools.

Resources (`plumbcode://guide/<topic>`, `plumbcode://docs/cli`, `plumbcode://schema/config`, `plumbcode://examples/...`), prompts (`check_setup`, `review_handover`, `continue_session`) and server instructions are described in [Connect your agent](docs/CONNECT_YOUR_AGENT.md).

No tool runs a session, hands over, trusts a config or starts a provider CLI. ChatGPT and Grok only connect to MCP servers on the internet, which PlumbCode does not offer, and there is no official local Grok CLI to set up.

## Next steps

Inside your own Git repo:

```bash
plumbcode doctor                          # which provider CLIs are ready, and how to install one
plumbcode wizard                          # choose your provider order
plumbcode config --verify "pytest -q"     # PlumbCode runs your tests to confirm the work
plumbcode start --goal "Fix the parser" --plan "Reproduce the bug" --plan "Fix it"
plumbcode run --stream                    # runs the first provider, hands over at a limit
```

`plumbcode status`, `timeline` and `history` show where a session is. `plumbcode resume --run` continues a paused one.

**Project status: beta.** The engine (checkpoints, limit detection, cooldowns, handover, resume) is covered by an automated test suite and by `plumbcode demo`, which runs the whole flow with simulated providers. The five provider adapters build command lines that were checked against each CLI's own `--help` on 2026-12-08. **No adapter has been verified with a live, paid session yet**; see [Supported provider adapters](#supported-provider-adapters) for the exact level of each. Zero third-party runtime dependencies.

### Installer details

The installers use `pipx` or `uv` when available, otherwise a private virtualenv (`~/.local/share/plumbcode` or `%LOCALAPPDATA%\plumbcode`), and never touch your system Python. By default they install the v1.3.1 release tag. `PLUMBCODE_REF=main` installs the unreleased `main` branch instead; do not pin v1.1.0: it can run a program planted in the checkout (`claude.bat`, `git.exe`), which 1.2.0 fixes. `install.ps1` installs `plumbcode[tui]` and adds a per-user Start Menu shortcut, `PlumbCode`, that opens the app in a console (no admin rights; `PLUMBCODE_NO_SHORTCUT=1` skips it). `install.sh` installs the CLI without the app. Prefer to read before you pipe? Both scripts are short: [install.sh](install.sh) · [install.ps1](install.ps1).

No provider CLI installed yet? `doctor`, `start` and `run` say which CLIs PlumbCode looked for on `PATH` (`claude`, `codex`, `opencode`, `ollama`; `kimi` only with `allow_auto_approve`) and how to install each one, for example `npm install -g @openai/codex`. `run` then exits `3`. `demo` needs none of them.

From source instead (for development):

```bash
git clone https://github.com/plumbnote/plumbcode.git
cd plumbcode
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q
```

## What happens when a limit hits?

Imagine you ask Claude Code to fix a parser that drops the last row of a CSV file. It writes a regression test and reproduces the bug. Then its usage window closes before it can edit the parser.

1. **Tell a limit from an ordinary failure.** PlumbCode reads the CLI's exit code and the end of its output. Usage and rate limits start a handover. A login problem or a network error does not: the session stops with a reason you can act on, and no provider is put on cooldown.
2. **Checkpoint what exists.** The goal, acceptance criteria, plan progress, the git diff since the session started (staged, unstaged and committed work, plus the list of new commits) and the changed files are written atomically to `.plumbcode/checkpoints/`. If you set a `verify_command` (for example `pytest -q`), PlumbCode runs it itself and stores the real result, so the failing test travels with the session. Agents can record progress as they go with `plumbcode checkpoint --step-done ...`.
3. **Choose the next eligible provider.** PlumbCode follows your fallback order, skips disabled or cooling-down providers, and enforces `local_only` when enabled. Handovers per run are capped (`--max-handovers`, default 4), so two limited providers cannot bounce a session forever.
4. **Resume, then check.** Codex (or Kimi Code, OpenCode, or local Ollama) receives the handover brief in the same working tree. When it reports it is done, PlumbCode runs `verify_command` again. A failing check pauses the session instead of marking it completed. Without a `verify_command`, an exit code of 0 is recorded as `unverified`, not `completed`, and no plan step is ticked. If every provider is unavailable, the session pauses with its checkpoint intact.

PlumbCode only reads your Git state (`status`, `diff`, `log`, `rev-parse`), with repository hooks, fsmonitor, external diff drivers and the repository's own filter drivers switched off. It never resets, cleans, stashes or checks out anything in your working tree. The one Git write is `git init`, run only by `plumbcode start` in a folder that is not inside any repository. Its own state lives in `.plumbcode/`, which gets a `.gitignore` of `*` so checkpoints, diffs and provider output are never committed by accident.

### Example handover

| What the next agent receives | Example from the parser fix |
| --- | --- |
| Goal and acceptance criteria | Keep the final CSV row when the file ends without a newline. Preserve quoted-field behavior. |
| Workspace and edits | Branch `fix/csv-eof`. New regression in `tests/test_csv.py`. Parser implementation still untouched. |
| Evidence | `python -m unittest -q tests/test_csv.py` failed: `AssertionError: 1 != 2 : expected 2 rows, got 1`. |
| Decision and open question | Preserve the public parser signature. Check whether the EOF path flushes the pending row. |
| Next action | Inspect `src/csv_reader.py`, fix the EOF path, then run the regression and full parser suite. |

### What the demo proves, and what it does not

`plumbcode demo` creates a temporary Git repository with a CSV parser that drops the last row of a file with no trailing newline. Then:

1. `simulated-claude-code` adds a regression test and exits with a usage-limit message on stderr.
2. PlumbCode detects the limit, starts a 15 minute cooldown, runs the tests itself (they **fail**) and writes the checkpoint.
3. `simulated-codex` receives the brief on stdin. It refuses to act unless the brief contains the diff and the failing test. It fixes the parser.
4. PlumbCode runs the tests itself again (they **pass**) and only then marks the session completed.

**Simulated:** the two providers. They are one scripted local program ([`_demo_agent.py`](src/plumbcode/_demo_agent.py)) with no model, account or network call. **Real:** everything else, including the Git repository, the subprocess pipeline every provider CLI goes through, limit detection, the checkpoint, the cooldown, the brief and both test runs. The demo does not show that a real Claude Code or Codex session behaves this way.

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
$ plumbcode --no-color demo
PlumbCode handover demo: CSV parser bug, usage limit, provider handover
Providers are SIMULATED (a scripted local CLI: no account, no network, no model).
Real: the Git repo, subprocess pipeline, limit detection, checkpoint, brief and test runs.

Handover timeline
Session 2026-12-07T23-32-10-315164+00-00
Goal: Fix CSV parser dropping the final row when input has no trailing newline

  ● Start ─► simulated-claude-code
  ├─ [2026-12-08 00:32:10] [FAILED] simulated-claude-code (scripted demo agent: limited)
  │    Usage limit reached
  ├─ [2026-12-08 00:32:11] [FAILED] python.exe -m unittest -q tests/test_csv.py
  │    [verify] AssertionError: 1 != 2 : expected 2 rows, got 1
  ├─ [2026-12-08 00:32:11] Handover simulated-claude-code → simulated-codex
  │    Reason: Usage limit reached
  │    Cooldown: 15m 0s
  ├─ [2026-12-08 00:32:11] [PASSED] simulated-codex (scripted demo agent: finisher)
  │    simulated-codex completed successfully
  ├─ [2026-12-08 00:32:12] [PASSED] python.exe -m unittest -q tests/test_csv.py
  │    [verify] OK
  └─ Current: [COMPLETED] @ simulated-codex

Result: the regression test FAILED before the handover and PASSES after it.
Look inside: plumbcode demo --keep   (repo, .plumbcode/checkpoints, handover_brief.md, ledger.jsonl)
Next: in your own Git repo, run `plumbcode doctor` to see which provider CLIs are ready.
```

This is unedited output from a real run.

## Supported provider adapters

| Provider | Command PlumbCode runs | Mode | Verification |
| --- | --- | --- | --- |
| Anthropic Claude Code | `claude -p <instruction>` | Cloud | verified against CLI help only (Claude Code 2.1.334, 2026-12-08) |
| OpenAI Codex | `codex exec <instruction>` | Cloud | verified against CLI help only (codex-cli 0.172.0, 2026-12-08) |
| Kimi Code | `kimi --print --prompt <instruction>` | Cloud | verified against CLI help only (kimi 1.12.0, 2026-12-08) |
| OpenCode | `opencode run <instruction>` | Cloud / Multi-API | verified against CLI help only (opencode 2.3.0, 2026-12-08) |
| Local Ollama | `ollama run <model> <instruction>` + `/api/tags` probe | Local (`local_only` safe, advisory) | verified against CLI help only (ollama 0.40.18, 2026-12-08) |
| `simulated-*` (demo only) | the scripted `_demo_agent.py` | none | simulated |

There are three levels: **verified live** (a real session was handed over end to end), **verified against CLI help only** (the flags and argument order match the installed CLI's `--help`; no prompt was sent), and **simulated**. No adapter is at the first level yet. `plumbcode doctor` prints the level and the installed version of each CLI. The usage-limit patterns come from each provider's published and commonly reported messages and are tested against a table of sample outputs ([tests/test_mvp_hardening.py](tests/test_mvp_hardening.py)); a provider can change its wording at any time, in which case the run ends as an ordinary error rather than a handover.

The full handover brief goes to the CLI on stdin and is also saved to `.plumbcode/handover_brief.md`; the command-line argument is a one-line instruction that points at it.

Depending on your CLI settings, a non-interactive run may not be allowed to edit files (not verified against live sessions). If so, the CLI can exit 0 without changing anything; PlumbCode then records the session as `unverified`, so set a `verify_command`. Grant edit permission explicitly per provider with `extra_args` in `.plumbcode/config.json`, for example `["--permission-mode", "acceptEdits"]` for `claude`, `["-s", "workspace-write"]` for `codex`, or `["--auto"]` for `opencode`.

> **Check permissions and untrusted checkouts before running `plumbcode run`.**
> - `KimiCodeAdapter` invokes `kimi --print --prompt`, where `--print` implies `--yolo` (auto-approves actions). PlumbCode therefore never routes to Kimi Code automatically (at start or on a handover) unless the config sets `"allow_auto_approve": true`; `--provider kimi-code` still selects it explicitly.
> - `OllamaAdapter` runs `ollama run`, which prints advisory text without editing files; PlumbCode pauses the session for review (`paused`) instead of marking plan steps completed.
> - `command`, `extra_args`, `route`, `verify_command`, `hooks`, `allow_auto_approve` and an Ollama `model` from another registry (a name with `/`) are read from `.plumbcode/config.json` and executed by `run`, `handover` and `resume --run`. A config that sets any of them beyond the built-in CLI names is **untrusted until you approve it**: PlumbCode shows the commands and asks (on a terminal), or refuses with exit 2 until you run `plumbcode trust` or pass `--trust`. The approval is stored in `~/.plumbnote/plumbcode-trust.json` (not in the repo), pinned to a SHA-256 of those fields, so any change needs approving again. Changes you make with `plumbcode config` keep an already trusted config trusted. `doctor`, `status`, `history` and `timeline` never execute anything from it.
> - Headless runs (`claude -p`, `codex exec`) skip each CLI's own workspace-trust prompt, so a repo's `.claude/` settings and hooks, `CLAUDE.md`/`AGENTS.md` instructions and `.mcp.json` servers apply without asking. `plumbcode doctor` warns when such files are present.
> - Each provider CLI gets your environment minus other vendors' API keys (for example `codex` does not see `ANTHROPIC_API_KEY`; OpenCode, which routes to many vendors, sees all of them). If a CLI calls another vendor, say Codex or Kimi Code set up to use OpenRouter, set that provider's `route` (`"route": "openrouter"`; also `anthropic`, `openai`, `moonshot`, `gemini`, `groq`, `mistral`, `deepseek`, `xai`, `zai`) and it keeps that vendor's key too; a `route` needs trust like `command`. Other credentials such as `GITHUB_TOKEN` or `AWS_*` are still passed.
> - Full multiline handover briefs are delivered via UTF-8 `stdin` and saved to `.plumbcode/handover_brief.md` so Windows `.cmd` shims work cleanly without argument truncation.

All adapters execute via `plumbcode.runner.run_subprocess` with timeout & interruption handling and feed output through `plumbcode.quota.detect_quota_signal` (including automatic `retry-after` duration parsing).

## CLI command reference

| Command | Purpose |
| --- | --- |
| `plumbcode init` | Create `.plumbcode/config.json` (supports `--order`, `--local-only`, `--force`, `--wizard`) |
| `plumbcode wizard` | Interactive setup wizard with PlumbCenter `~/.plumbnote/providers.json` detection |
| `plumbcode config` | View or update provider order, `local_only`, enable/disable, `--verify COMMAND`, `--timeout PROVIDER SECONDS`, `--cooldown` / `--clear-cooldown` |
| `plumbcode trust` | Review and approve the commands a workspace's config runs (`--revoke` to forget) |
| `plumbcode providers` | Render structured provider table with cooldowns; without `--check` an enabled provider shows `[ENABLED]` (not probed), with `--check` `[READY]` or `[UNAVAILABLE]` |
| `plumbcode start` | Start a new session with goal, plan steps, and acceptance criteria |
| `plumbcode checkpoint` | Inspect, render handover brief (`--brief`), or update steps, decisions, and command outcomes |
| `plumbcode status` | Render structured session status panel with plan progress bar |
| `plumbcode timeline` | Render visual chronological handover & command evidence timeline |
| `plumbcode history` | List every session in the workspace, newest first (`--json`) |
| `plumbcode handover` | Hand the active session to the next eligible provider (or pause if none eligible) |
| `plumbcode resume` | Show the brief and the provider a resume would use, changing nothing; `--run` resumes and executes (`--replay`, `--interactive`, `--stream`, `--provider`) |
| `plumbcode run` | Execute the active session through configured provider adapters with automatic handover (`--session`, `--max-handovers`, `--stream`, `--json`) |
| `plumbcode doctor` | Verify Git workspace, `~/.plumbnote/providers.json` (`PLUMBNOTE_HOME`), keyring credentials, and provider/quota health |
| `plumbcode report` | Export the session & handover ledger plus each session's result as text, JSON, Markdown, HTML or JUnit XML (`--format`, `--output FILE`); `--out DIR` writes `report.html`, `report.json`, `junit.xml` and `report.md` ([Reports](docs/REPORTS.md)) |
| `plumbcode tui` | Full-screen terminal app: session, plan, agents, live output, diff and test evidence; start, run and hand over from it (needs `plumbcode[tui]`; [The app](docs/TUI.md)) |
| `plumbcode guide` | Step-by-step guides for the main workflows (`plumbcode guide TOPIC`, `--print` for all steps at once) |
| `plumbcode update-check` | Check GitHub for a newer release now; `--off` / `--on` the daily check, `--status` ([Privacy](docs/PRIVACY.md)) |
| `plumbcode demo` | Run the reproducible CSV parser quota-handover demo |
| `plumbcode mcp` | Run the read-only MCP server on stdio; `mcp setup --client NAME` connects Claude Desktop, Cursor, VS Code, Claude Code, Codex, Gemini CLI or OpenCode (`--print` writes nothing) |
| `plumbcode skill` | `install` copies the Claude skill to `~/.claude/skills/plumbcode/`; `path` prints the packaged `SKILL.md` |

Scripts: `plumbcode` and `plumbcode-tui` (the same as `plumbcode tui`). Global flags: `--workspace PATH`, `--no-color` and `--debug` (before or after the command), `--version`. `providers`, `history`, `status`, `timeline`, `run`, and `demo` accept `--json`.

## Exit codes

The same table in every Plumb app:

| Code | Meaning |
|---|---|
| 0 | Success; nothing wrong found |
| 1 | Ran fine, and the result is negative: a problem/finding/alert/regression was found, a check failed, or a gated call was denied |
| 2 | Usage, configuration or input error (bad flags, bad config file, unreadable/invalid/empty input) |
| 3 | Runtime/environment error the user did not cause directly (network, I/O, missing dependency or tool, unexpected internal error) |
| 130 | Interrupted (Ctrl-C) |

Errors go to stderr as one line, never a traceback; add `--debug` (or set `PLUMB_DEBUG=1`) to see one.

In PlumbCode:

- `1`: the session did not complete. That includes `unverified` (exit 0 with no `verify_command`), a failed `verify_command`, a provider error or timeout, a session paused for review or by cooldowns, `handover` or `start` ending with the session paused, `doctor` finding a problem, and a failed `demo`. `q` at the `resume --interactive` prompt cancels and exits `0`.
- `2`: bad flags or values, a config already present (`init` without `--force`), a missing session or checkpoint, a corrupt state file (the message names it), a `.plumbcode` link that points outside the checkout, no answer on a closed stdin, and a repo config whose commands you have not trusted.
- `3`: no provider CLI could be started (none installed or found on `PATH`), `demo` without Git, a network failure reported by the provider CLI, another PlumbCode run holding the workspace, an I/O error, or an internal error.
- `130`: Ctrl-C, including Ctrl-C while a provider CLI runs (PlumbCode kills it, saves the checkpoint, then exits 130).

## Multi-provider configuration

Project configuration lives at `.plumbcode/config.json`:

- **`provider_order`** — fallback sequence (default: `claude-code`, `codex`, `kimi-code`, `opencode`, `ollama`)
- **`local_only`** — when `true`, only local providers are eligible; cloud providers are never invoked, including by `run` on a session that started on one. Whether a provider is local is decided by its adapter, not by a config flag: only Ollama counts, and only with an `OLLAMA_HOST` on this machine or your local network (loopback, RFC 1918 private ranges `10.x`, `172.16-31.x`, `192.168.x`, link-local, or a `*.local` name) and a model that is not an Ollama cloud model (`:cloud` / `-cloud`)
- **`verify_command`** — optional test command (for example `pytest -q`). PlumbCode runs it itself when a provider hits a limit, so the next provider gets real test output, and again when a provider reports completion. If it fails, the session is paused, not completed. Without it, an exit code of 0 is recorded as `unverified` (exit code 1 from `run`), and plan steps stay as the agent marked them. Set it with `plumbcode config --verify "pytest -q"`.
- **`allow_auto_approve`** — `false` by default; set `true` to let automatic routing pick CLIs whose headless mode approves every action (Kimi Code)
- **Per-provider settings** — `enabled`, `cooldown_seconds` (default 900, 5 hours for `claude-code`), `command`, `model`, `timeout_seconds` (default 7200; `0` = no limit; `plumbcode config --timeout PROVIDER SECONDS`), `extra_args`, `route`, `capabilities` (display only). Values of the wrong type are rejected with an error that names the file and field.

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
plumbcode report --out plumbcode-report            # HTML, JSON, JUnit XML and Markdown
plumbcode report --format markdown --output report.md
plumbcode report --format json --session ID
```

### GitHub Action

`uses: plumbnote/plumbcode@main` (pin a release tag once one includes `action.yml`) installs PlumbCode from PyPI, runs the offline handover demo (or reports the sessions in `.plumbcode/`), writes the four reports, adds a job summary and comments on the pull request. See [docs/GITHUB_ACTION.md](docs/GITHUB_ACTION.md) and [examples/github-action](examples/github-action/); this repository runs it in [.github/workflows/action.yml](.github/workflows/action.yml).

### Environment variables

All optional. PlumbCode has no `.env` file; it reads these from the process environment.

| Variable | Used by | Effect |
| --- | --- | --- |
| `PLUMBNOTE_HOME` | `wizard`, `doctor`, trust | Directory holding `providers.json` and `plumbcode-trust.json` (default `~/.plumbnote`) |
| `OLLAMA_HOST` | Ollama adapter | Ollama server URL for the availability probe (default `http://127.0.0.1:11434`) |
| `NO_COLOR` / `FORCE_COLOR` | all output | Disable / force ANSI color |
| `PLUMBCODE_NO_UPDATE_CHECK` | all commands | `1` turns off the daily check for a newer release on GitHub (also `plumbcode update-check --off`) |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `ZAI_API_KEY`, `KILO_API_KEY` | `doctor` | Only checked for presence (never logged) when reporting PlumbCenter credentials |
| `PLUMBCODE_REF`, `PLUMBCODE_SOURCE`, `PLUMBCODE_HOME` | installers | Git ref to install (default `v1.3.1`; `main` for unreleased code), alternate pip source, venv location for the fallback install |
| `PLUMBCODE_NO_SHORTCUT` | `install.ps1` | `1` skips the Start Menu shortcut to the app |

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
  trust.py        hash-pinned approval of the commands a workspace config runs
  ledger.py       usage & handover ledger
  reports.py      `report` in text, JSON, Markdown, HTML and JUnit XML
  guide.py        `guide` walkthroughs (also served as MCP resources)
  updater.py      the GitHub-release update check
  doctor.py       `doctor` health checks
  mcp.py          `mcp` stdio server (tools, resources, prompts), `mcp setup` and `skill`
  skill/SKILL.md  the Claude skill shipped in the package
  schema/         JSON Schema for .plumbcode/config.json
  plumbcenter.py  optional PlumbCenter import (metadata only, never secrets)
  wizard.py       interactive setup
  ui.py           dependency-free tables, panels and timeline rendering
  demo.py         self-contained handover demo with simulated providers
  tui.py          `tui`, the full-screen app (optional Textual extra)
tests/            pytest suite (no network, no real provider accounts)
docs/             guides and the GitHub Pages site (Jekyll), blog and benchmark
examples/         runnable examples, each with a README
plugins/plumbcode Claude Code plugin (MCP server + skill); .claude-plugin/ is the marketplace
scripts/          benchmark, screenshots and the Action's pull request comment
action.yml        the GitHub Action
server.json       MCP Registry metadata
install.sh, install.ps1   one-line installers
```

## Failure handling

| What the provider CLI did | What PlumbCode does |
| --- | --- |
| Usage, quota or rate limit (non-zero exit and a limit message) | Cooldown for that provider (its `retry-after` if it gave one), checkpoint, handover |
| Login or API key problem | Session stops as `failed` with "Authentication failure"; no cooldown, no handover |
| DNS, TLS or connection error | Session stops as `failed` with "Network problem"; no cooldown, no handover |
| Any other non-zero exit | Session stops as `failed` with the CLI's own message |
| Timeout (default 2 hours, configurable) or Ctrl-C | The whole process tree is killed (a Job Object on Windows, a process group elsewhere); session `paused`, the command is flagged "verify before retrying" |
| CLI not installed | Skipped without cooldown; next provider in the order |
| Exit 0 | `verify_command` decides; without one the session is `unverified` |

`plumbcode resume --run` continues a paused or failed session. Checkpoints are written to a temporary file and renamed, so an interruption leaves the previous checkpoint intact; `plumbcode doctor` reports corrupt or half-written files.

## Known limits

- No handover between two real provider CLIs has been verified live (see the verification column above).
- Limit detection is pattern matching on CLI output. An unrecognised message ends the run as an ordinary error; nothing is handed over by guesswork.
- Secret redaction is best effort (known key formats, `token=`/`secret:`/`password=` assignments, PEM blocks, URL passwords; `.env` and key files are left out of diffs). Review `.plumbcode/` before sharing it.
- The next provider gets a brief, not the previous provider's conversation.
- Ollama is advisory: `ollama run` prints text and cannot edit files, so such a session pauses for review.
- A CLI that prints its limit message but exits 0 is not detected as limited (not verified whether any current CLI does this).
- On POSIX, closing the terminal or `kill` stops the provider's process group; `kill -9` of PlumbCode itself does not.
- One `plumbcode run` per workspace at a time; a second one is refused.

## Running tests & CI

```bash
pip install -e ".[dev]"
pytest -v
```

GitHub Actions CI (`.github/workflows/ci.yml`) runs the full `pytest` suite, `plumbcode --version`, and `plumbcode demo --json` across Python 3.11 to 3.13 on Ubuntu and Windows (and 3.12 on macOS), and runs both one-line installers on Ubuntu, macOS, and Windows (including Windows PowerShell 5.1).

## Release, Contributing & Security

- See [CHANGELOG.md](CHANGELOG.md) for version history.
- See [RELEASE.md](RELEASE.md) for the release & packaging verification checklist.
- See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and PR guidelines.
- See [SUPPORT.md](SUPPORT.md) for help, [ROADMAP.md](ROADMAP.md) for what is next and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- See [docs/PRIVACY.md](docs/PRIVACY.md) for every network request PlumbCode makes (no telemetry).
- See [SECURITY.md](SECURITY.md) for secret isolation (`~/.plumbnote/providers.json` / `PLUMBNOTE_HOME`) and vulnerability reporting.

## More from Plumbnote

- **[PlumbDoctor](https://github.com/plumbnote/plumbdoctor)**: finds the first broken handoff in a failed automation run and proves the fix.
- **[PlumbScout](https://github.com/plumbnote/plumbscout)**: watches a supplier's price list and tells you what changed.
- **[PlumbStudio](https://github.com/plumbnote/plumbstudio)**: turns one product brief into reviewed, scheduled marketing copy, kept on your machine.
- **[PlumbGate](https://github.com/plumbnote/plumbgate)**: allows, denies or holds an AI agent's tool call for human approval, with a tamper-evident log.
- **[PlumbCenter](https://github.com/plumbnote/plumbcenter)**: one window and one CLI to install, run and update every Plumbnote app.
- **[PlumbBridge](https://github.com/plumbnote/plumbbridge)**: turns an OpenAPI description into tools an AI agent can call, as a local MCP server.
- **[PlumbCheck](https://github.com/plumbnote/plumbcheck)**: unit tests for what your AI agent *does*: tool calls, approvals and prompt injection, replayed from fixtures in CI.
- All projects: [github.com/plumbnote](https://github.com/plumbnote) · [plumbnote.com](https://plumbnote.com)

## License

MIT License — see [LICENSE](LICENSE).
