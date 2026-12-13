---
name: plumbcode
description: Use when a coding session hit an AI CLI usage limit and must continue with another provider, when the user asks which coding CLIs (Claude Code, Codex, Kimi, OpenCode, Ollama) are ready, or asks for the status or handover brief of a PlumbCode session.
---

# PlumbCode

PlumbCode keeps a coding session alive when an AI coding CLI hits its usage limit. It
checkpoints the goal, plan, Git diff and test evidence in `.plumbcode/`, then hands the
session to the next provider CLI with a handover brief.

## MCP tools (read-only)

All take `workspace`: the absolute path of the project folder.

- `doctor`: which provider CLIs are installed, cooling down or missing, plus Git, config,
  trust and PlumbCenter key checks. Use it first when the user asks "what can I run?" or a
  handover failed. It never starts a provider CLI.
- `session_status` (optional `session`): status, active provider, pause reason, goal, next
  action and plan progress. Use it to answer "where is my session?".
- `handover_brief` (optional `session`): the exact brief the next provider would get. Use it
  to review what will be handed over, or to continue the work yourself from that brief.
- `get_reference` (optional `topic`): PlumbCode's guides, full CLI help with exit codes, the
  `.plumbcode/config.json` JSON Schema and example configs. Call it before suggesting a command.

## MCP resources and prompts

The same reference is served as resources: `plumbcode://guide/<topic>` (first-run, setup,
session, handover, local, agent, reports, ci), `plumbcode://docs/cli`, `plumbcode://schema/config`
and `plumbcode://examples/config-default` / `config-local-only`. Prompts: `check_setup`,
`review_handover` and `continue_session`.

## Equivalent CLI commands

- Health check: `plumbcode doctor`
- Session status: `plumbcode status --json`
- Handover brief: `plumbcode checkpoint --brief`
- List sessions: `plumbcode history`
- Try it with simulated providers: `plumbcode demo`
- Step-by-step guides: `plumbcode guide` (then `plumbcode guide setup`, `session`, ...)
- Reports: `plumbcode report --out plumbcode-report` (HTML, JSON, JUnit XML, Markdown)
- Start a session: `plumbcode start --goal "Fix the parser" --plan "Reproduce" --plan "Fix"`
- Run it with automatic handover: `plumbcode run --stream`

## Never

- Never run `plumbcode run`, `plumbcode resume --run`, `plumbcode handover` or a provider
  CLI (`claude`, `codex`, `kimi`, `opencode`, `ollama run`) unless the user asks for that
  exact run: each starts a paid AI session that edits files.
- Never run `plumbcode trust` or pass `--trust` for the user: it approves commands from the
  repository's `.plumbcode/config.json`, which the user must review first.
- Never print, copy or ask for API keys; `doctor` only says whether a key is present.
- Never edit files under `.plumbcode/` by hand.
