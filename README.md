<img src="assets/plumbcode.png" alt="PlumbCode" width="580">

# PlumbCode

PlumbCode is a planned command-line tool for coding with several AI subscriptions in one Git workspace. Choose an order for Claude Code, OpenAI Codex, Kimi Code, and a local Ollama model. When the active provider reaches its usage limit, the next eligible provider picks up the same task with the edits, test results, and next step already recorded.

**Project status · Design stage.** This repository describes the proposed workflow. The animation is a concept preview. The CLI and provider adapters are roadmap items.

![Concept animation showing Claude Code reaching its limit after a failing test, then Codex continuing from that test in the same workspace.](assets/handover.gif)

## What happens when a limit hits?

Imagine you ask Claude Code to fix a parser that drops the last row of a CSV file. It writes a regression test and reproduces the bug. Then its usage window closes before it can edit the parser.

1. **Record progress while the agent works.** PlumbCode keeps a local checkpoint after meaningful edits and tool results. By the time the limit arrives, the failing test and the current diff are already available.
2. **Choose the next eligible provider.** PlumbCode follows your project’s fallback order, skips providers still cooling down, and checks that the next one can perform the remaining work. Several providers can be connected at once. One agent at a time owns edits in the shared workspace.
3. **Resume at the first unfinished step.** Codex reads the checkpoint, inspects the working tree, and opens the parser. If an interrupted command has an unknown result, it checks what happened before retrying. When every provider is unavailable, the session pauses with its checkpoint intact.

### Example handover

| What the next agent receives | Example from the parser fix |
| --- | --- |
| Goal and acceptance criteria | Keep the final CSV row when the file ends without a newline. Preserve quoted-field behavior. |
| Workspace and edits | Branch `fix/csv-eof`. New regression in `tests/test_csv.py`. Parser implementation still untouched. |
| Evidence | `pytest -q tests/test_csv.py -k final_row` failed. Expected two rows and got one. |
| Decision and open question | Preserve the public parser signature. Check whether the EOF path flushes the pending row. |
| Next action | Inspect `src/csv_reader.py`, fix the EOF path, then run the regression and full parser suite. |

The checkpoint would contain project facts the next agent can verify. Credentials stay with the provider client. Each project would control which providers may receive its code and handover notes, including the option to keep a task entirely local.

## Planned provider connections

| Provider | Proposed connection | Access to verify |
| --- | --- | --- |
| Anthropic | Hand work to the official Claude Code client under the user’s existing sign-in. | An account with Claude Code access. [Claude Code authentication](https://code.claude.com/docs/en/authentication) |
| OpenAI | Hand work to Codex signed in with ChatGPT. | A ChatGPT plan with Codex access. [Codex authentication](https://developers.openai.com/codex/auth/) |
| Kimi | Use the official Kimi Code CLI with the user’s Kimi Code account. | A membership with coding access. [Kimi Code getting started](https://www.kimi.com/code/docs/en/kimi-code-cli/guides/getting-started) |
| Ollama | Connect to a downloaded model through the local Ollama server. | A model that fits the machine and supports the task’s required capabilities. [Ollama local API](https://docs.ollama.com/api/introduction) |

The first integration milestone is to verify each client’s supported automation interface, account eligibility, permission handling, and signals for exhausted usage. Separately billed API access would require explicit opt-in.

## Roadmap

- [ ] **Checkpoint and resume.** Save a task, plan, changed-file inventory, and command outcomes. Restart a session and recover the first unfinished step.
- [ ] **First automatic handover.** Connect two eligible clients. Interrupt a coding task at a simulated quota limit and verify that the second client completes it in the same working tree.
- [ ] **Four-provider routing.** Validate all four connections, configurable provider order, cooldowns, local-only projects, and pause/resume when every route is unavailable.
- [ ] **First preview release.** Publish setup instructions and a reproducible demo that starts with a failing test, switches providers mid-task, and finishes with a passing test.

## Contributing during design

The most useful early contribution is a real interruption case. Describe the client, what the agent had already changed, what the limit looked like, and the information you needed to continue. Redact code or account details that are private.

## Repository topics

`ai-coding` · `coding-agent` · `multi-provider` · `agent-handoff` · `llm-orchestration` · `claude-code` · `openai-codex` · `kimi-code` · `ollama` · `local-llm` · `cli`
