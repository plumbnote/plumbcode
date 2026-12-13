# Providers and routing

PlumbCode does not talk to any AI vendor itself. It starts the coding CLIs you already use, in an
order you choose, and moves the session to the next one when a CLI hits its usage limit.

In the terminal: `plumbcode guide setup` and `plumbcode guide handover`.

## The providers

| Name in config | CLI | Runs | Edits files |
| --- | --- | --- | --- |
| `claude-code` | `claude` | `claude -p <instruction>` | yes (with the CLI's permission settings) |
| `codex` | `codex` | `codex exec <instruction>` | yes (with the CLI's permission settings) |
| `kimi-code` | `kimi` | `kimi --print --prompt <instruction>` | yes; auto-approves, so never picked automatically unless `allow_auto_approve` is true |
| `opencode` | `opencode` | `opencode run <instruction>` | yes |
| `ollama` | `ollama` | `ollama run <model> <instruction>` | no: advisory, the session pauses for you to apply the suggestion |

The full handover brief goes to the CLI on stdin; the argument is a one-line instruction. Each
adapter's command line was checked against the CLI's own `--help`; none has been verified with a
live, paid session yet (`plumbcode doctor` shows the level per provider).

## Order

`plumbcode init` writes the default order `claude-code, codex, kimi-code, opencode, ollama`.

```bash
plumbcode wizard                                 # choose interactively
plumbcode config --order codex,claude-code,ollama
plumbcode config --disable kimi-code
plumbcode config --enable kimi-code
plumbcode providers --check                      # the order, who is ready, who is cooling down
```

`plumbcode start --provider NAME` picks the first provider for one session.

## What happens at a limit

1. The running CLI prints a usage-limit message (PlumbCode recognises the common wordings, and a
   "try again in N minutes" sets the cooldown).
2. PlumbCode runs your `verify_command`, if set, and records the real test output.
3. It saves a checkpoint: goal, plan progress, Git diff, test evidence, decisions.
4. The provider goes on cooldown (default 15 minutes; 5 hours for Claude Code, whose limits are
   5-hour windows).
5. The next eligible provider starts with the handover brief. After `--max-handovers` automatic
   handovers (default 4) the session pauses.

Auth failures and network failures stop with the reason instead of handing over: another provider
would not fix them. When every provider is cooling down, the session pauses; `plumbcode resume
--run` continues it later.

## Steering it by hand

```bash
plumbcode handover --reason "switching model" --no-limit   # hand over now, no cooldown
plumbcode config --cooldown codex 3600                     # rest a provider for an hour
plumbcode config --clear-cooldown codex                    # make it eligible again
plumbcode config --timeout codex 1800                      # stop a run after 30 minutes (0 = no limit)
plumbcode resume --provider opencode --replay              # continue with a chosen provider
plumbcode checkpoint --decision "Keep the public API unchanged"
plumbcode checkpoint --next-action "Run the slow tests"
```

## Routing a CLI through another vendor: `route`

Each CLI gets your environment minus other vendors' API keys, so a prompt injection in one CLI
cannot read another vendor's key. If a CLI calls another vendor, for example Codex or Kimi Code
through OpenRouter, add a `route` to that provider's entry under `providers` in
`.plumbcode/config.json`:

```json
"codex": { "name": "codex", "display_name": "Codex", "command": "codex", "route": "openrouter" }
```

Allowed values: `anthropic`, `openai`, `moonshot`, `gemini`, `groq`, `openrouter`, `mistral`,
`deepseek`, `xai`, `zai`. That vendor's key is then kept for this CLI. A `route` must be trusted,
like a custom `command`.

## Trust

`command`, `extra_args`, `route`, `verify_command`, `hooks`, `allow_auto_approve` and an Ollama
`model` from another registry are read from `.plumbcode/config.json` and executed. A config that
sets any of them beyond the built-in CLI names runs only after you approve it:

```bash
plumbcode trust            # review the commands and approve them
plumbcode trust --revoke   # forget the approval
```

The approval lives in `~/.plumbnote/plumbcode-trust.json`, pinned to a SHA-256 of those fields,
so any change asks again. `--trust` on `run`, `resume` or `handover` approves for that run.

## Hooks

`hooks.pre_handover` and `hooks.post_handover` are lists of commands (run without a shell) with
`PLUMBCODE_HOOK` and `PLUMBCODE_SESSION_ID` in their environment. Their runs appear in the ledger
and in `plumbcode report`.

## The config file

The full format is the JSON Schema served by the MCP server as `plumbcode://schema/config`
([src/plumbcode/schema/config.schema.json](https://github.com/plumbnote/plumbcode/blob/main/src/plumbcode/schema/config.schema.json)).
`plumbcode config --show` prints the current one.

PlumbCenter users: `plumbcode wizard` reads `~/.plumbnote/providers.json` (or `PLUMBNOTE_HOME`) to
preselect the providers you set up there. See [Local vs cloud](LOCAL_VS_CLOUD.md) for local-only
routing.
