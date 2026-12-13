# Connect your agent

`plumbcode mcp` is a local MCP server (stdio, standard library only). Your AI app starts it on
your machine; nothing is hosted. Everything it offers is read-only: no tool runs a session, hands
over, trusts a config or starts a provider CLI.

In the terminal: `plumbcode guide agent`.

## One command per client

```bash
plumbcode mcp setup                          # what each client needs; changes nothing
plumbcode mcp setup --client claude-desktop  # adds PlumbCode to Claude Desktop's config, then restart it
plumbcode mcp setup --client cursor          # adds it to ~/.cursor/mcp.json
plumbcode mcp setup --client gemini          # adds it to ~/.gemini/settings.json (Gemini CLI)
plumbcode mcp setup --client vscode          # prints the .vscode/mcp.json entry to paste
plumbcode mcp setup --client claude-code     # prints the `claude mcp add` command to run
plumbcode mcp setup --client codex           # prints the `codex mcp add` command to run
plumbcode mcp setup --client opencode        # prints the `opencode mcp add` command to run
```

Add `--print` to see the JSON and write nothing. An existing config keeps its other servers and
gets a `.bak` copy first. The entry uses the absolute path of the Python that runs PlumbCode,
because AI apps start servers without your shell's PATH.

## Claude Code plugin (MCP server and skill in one step)

This repository is a Claude Code plugin marketplace. In Claude Code:

```text
/plugin marketplace add plumbnote/plumbcode
/plugin install plumbcode@plumbnote
```

The plugin adds the MCP server and the PlumbCode skill (when and how Claude should use
PlumbCode). It runs the `plumbcode` command, so install PlumbCode first (`pipx install
plumbcode`). Without the plugin, the skill alone is:

```bash
plumbcode skill install      # copies SKILL.md to ~/.claude/skills/plumbcode/
plumbcode skill path         # where SKILL.md is: zip that folder to upload it to Claude.ai
```

The plugin files are in [plugins/plumbcode](https://github.com/plumbnote/plumbcode/tree/main/plugins/plumbcode).

## MCP Registry

PlumbCode is described for the official MCP Registry as `io.github.plumbnote/plumbcode`
([server.json](https://github.com/plumbnote/plumbcode/blob/main/server.json)): a PyPI package run
with the argument `mcp`. Clients that read the registry can install it from there once a release
has been published to it.

## What your agent gets

**Tools** (each takes the project folder as `workspace`):

| Tool | What it returns |
| --- | --- |
| `doctor` | Which provider CLIs are installed, cooling down or missing, plus Git, config, trust and PlumbCenter key checks (present or not, never the values). Never starts a provider. |
| `session_status` | A session's status, active provider, pause reason, goal, next action and plan progress (optional `session`). |
| `handover_brief` | The brief the next provider CLI would get, with the current Git diff. |
| `get_reference` | The reference below, for clients that only support tools. Without `topic` it lists the topics. |

**Resources:**

| URI | Content |
| --- | --- |
| `plumbcode://guide/<topic>` | The step-by-step guides: `first-run`, `setup`, `session`, `handover`, `local`, `agent`, `reports`, `ci` |
| `plumbcode://docs/cli` | `--help` of every command, with the exit codes |
| `plumbcode://docs/skill` | The skill text: what PlumbCode does and what an agent must never run |
| `plumbcode://schema/config` | JSON Schema for `.plumbcode/config.json` |
| `plumbcode://examples/config-default`, `config-local-only` | The configs `plumbcode init` and `plumbcode init --local-only` write |

**Prompts:** `check_setup` (explain what to fix, from `doctor`), `review_handover` (what the next
provider would get and what is missing), `continue_session` (continue the work yourself from the
brief, without starting a provider CLI).

The `initialize` reply carries short instructions for the agent, including the rule that it must
never run `plumbcode run`, `resume --run`, `handover`, `trust` or a provider CLI unless you ask for
that exact run.

## Try it without an AI app

```bash
python examples/mcp-client/client.py
```

[examples/mcp-client](https://github.com/plumbnote/plumbcode/tree/main/examples/mcp-client)
does the handshake, lists everything above and calls `doctor`.

## Not supported

ChatGPT and Grok only connect to MCP servers on the internet, which PlumbCode does not offer, and
there is no official local Grok CLI to set up.
