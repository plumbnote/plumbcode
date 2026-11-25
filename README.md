<img src="assets/plumbcode.png" alt="PlumbCode" width="580">

# PlumbCode

PlumbCode is a command-line tool for coding with several AI subscriptions in one Git workspace. Choose an order for Claude Code, OpenAI Codex, Kimi Code, and a local Ollama model. When the active provider reaches its usage limit, the next eligible provider picks up the same task with the edits, test results, and next step already recorded.

**Project status · Working MVP.** Install the CLI, configure provider order in your repo, and run a reproducible handover demo that switches providers mid-task in a real Git working tree.

![Concept animation showing Claude Code reaching its limit after a failing test, then Codex continuing from that test in the same workspace.](assets/handover.gif)

## What happens when a limit hits?

Imagine you ask Claude Code to fix a parser that drops the last row of a CSV file. It writes a regression test and reproduces the bug. Then its usage window closes before it can edit the parser.

1. **Record progress while the agent works.** PlumbCode keeps a local checkpoint after meaningful edits and tool results. By the time the limit arrives, the failing test and the current diff are already available.
2. **Choose the next eligible provider.** PlumbCode follows your project's fallback order, skips providers still cooling down, and checks that the next one can perform the remaining work. Several providers can be connected at once. One agent at a time owns edits in the shared workspace.
3. **Resume at the first unfinished step.** Codex reads the checkpoint, inspects the working tree, and opens the parser. If an interrupted command has an unknown result, it checks what happened before retrying. When every provider is unavailable, the session pauses with its checkpoint intact.

### Example handover

| What the next agent receives | Example from the parser fix |
| --- | --- |
| Goal and acceptance criteria | Keep the final CSV row when the file ends without a newline. Preserve quoted-field behavior. |
| Workspace and edits | Branch `fix/csv-eof`. New regression in `tests/test_csv.py`. Parser implementation still untouched. |
| Evidence | `pytest -q tests/test_csv.py -k final_row` failed. Expected two rows and got one. |
| Decision and open question | Preserve the public parser signature. Check whether the EOF path flushes the pending row. |
| Next action | Inspect `src/csv_reader.py`, fix the EOF path, then run the regression and full parser suite. |

The checkpoint contains project facts the next agent can verify. Credentials stay with the provider client. Each project controls which providers may receive its code and handover notes, including the option to keep a task entirely local.

## Quickstart

```bash
git clone <this-repository>
cd plumbcode
pip install -e ".[dev]"
plumbcode init
plumbcode demo
```

Use `plumbcode demo --json` for machine-readable output, or `--keep --dir /path/to/dir` to inspect the demo repository after the run.

## Reproducible handover demo

The `plumbcode demo` command builds a temporary Git repo on branch `fix/csv-eof` with a deliberately buggy CSV parser, runs a simulated Claude Code session that adds a failing regression test and hits a quota limit, then hands over to Codex (or Ollama in `--local-only` mode) to fix the parser and pass pytest—all using the real checkpoint store, router cooldowns, and subprocess test execution.

## CLI command reference

| Command | Purpose |
| --- | --- |
| `plumbcode init` | Create `.plumbcode/config.json` with default provider order |
| `plumbcode config` | Show or update provider order, `local_only`, enable/disable, cooldowns |
| `plumbcode providers` | List providers with cooldown and availability status |
| `plumbcode start` | Start a session with a goal, plan steps, and acceptance criteria |
| `plumbcode checkpoint` | Print or update checkpoints (steps, commands, decisions) |
| `plumbcode status` | Summarize the active or latest session |
| `plumbcode handover` | Move the session to the next eligible provider |
| `plumbcode resume` | Resume a paused session |
| `plumbcode demo` | Run the CSV parser handover demonstration |

Global flag: `--workspace PATH` (default: current directory).

## Multi-provider configuration

Config lives at `.plumbcode/config.json`:

- **`provider_order`** — fallback sequence (default: `claude-code`, `codex`, `kimi-code`, `ollama`)
- **`local_only`** — when `true`, only local providers (Ollama) are eligible
- **Per-provider settings** — enable/disable, cooldown duration, model name (Ollama)

Cooldown state is stored in `.plumbcode/provider_state.json` after a quota or rate limit. Checkpoints are under `.plumbcode/checkpoints/`.

## Running tests

```bash
pip install -e ".[dev]"
pytest
```

## Provider connections

| Provider | Connection | Access to verify |
| --- | --- | --- |
| Anthropic | Hand work to the official Claude Code client under the user's existing sign-in. | An account with Claude Code access. [Claude Code authentication](https://code.claude.com/docs/en/authentication) |
| OpenAI | Hand work to Codex signed in with ChatGPT. | A ChatGPT plan with Codex access. [Codex authentication](https://developers.openai.com/codex/auth/) |
| Kimi | Use the official Kimi Code CLI with the user's Kimi Code account. | A membership with coding access. [Kimi Code getting started](https://www.kimi.com/code/docs/en/kimi-code-cli/guides/getting-started) |
| Ollama | Connect to a downloaded model through the local Ollama server. | A model that fits the machine and supports the task's required capabilities. [Ollama local API](https://docs.ollama.com/api/introduction) |

The MVP uses simulated adapters in `plumbcode demo`; production integrations will call each client's supported automation interface and detect exhausted usage from real tool output.

## Roadmap

- [x] **Checkpoint and resume.** Save a task, plan, changed-file inventory, and command outcomes. Restart a session and recover the first unfinished step.
- [x] **First automatic handover.** Connect two eligible clients. Interrupt a coding task at a simulated quota limit and verify that the second client completes it in the same working tree.
- [x] **Four-provider routing.** Configurable provider order, cooldowns, local-only projects, and pause/resume when every route is unavailable.
- [x] **First preview release.** Setup instructions and a reproducible demo that starts with a failing test, switches providers mid-task, and finishes with a passing test.
- [ ] **Live provider adapters.** Wire Claude Code, Codex, Kimi Code, and Ollama through each tool's real CLI/API automation.
- [ ] **Hardening and packaging.** PyPI release, richer handover brief export, and editor integrations.

## Contributing

The most useful contribution is a real interruption case: which client, what had already changed, what the limit looked like, and what you needed to continue. Redact private code or account details. For MVP work, run `pytest` and `plumbcode demo` before opening a pull request.

## Repository topics

`ai-coding` · `coding-agent` · `multi-provider` · `agent-handoff` · `llm-orchestration` · `claude-code` · `openai-codex` · `kimi-code` · `ollama` · `local-llm` · `cli`