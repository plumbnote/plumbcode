# The PlumbCode app (`plumbcode tui`)

A full-screen terminal app for the same sessions the CLI works with: the current task, which agent
CLIs are ready, live output while an agent runs, the diff, the test evidence, and the guides. It
reads and writes the same `.plumbcode/` files, so you can switch between the app and the CLI at any
time.

![PlumbCode app, dark](design/tui-dark.svg)

## Install and start

The app uses [Textual](https://textual.textualize.io/), an optional extra, so the CLI itself keeps
zero runtime dependencies:

```bash
pipx install "plumbcode[tui]"     # or: pip install "plumbcode[tui]"
plumbcode tui                     # in your Git repo
plumbcode --workspace path/to/repo tui
```

`plumbcode-tui` is the same as `plumbcode tui`. Without the extra, `plumbcode tui` says how to
install it and exits with code 3.

## What you see

- **Left:** the session (ID, status, active agent, goal, next action, branch), the plan with each
  step's state, and the agents in handover order. The `▶` marks the agent that has the session.
  Agents are looked up on `PATH` (never started); Ollama gets one ping to its server.
- **Live output:** what `plumbcode run --stream` prints, line by line: which agent started, limits,
  handovers and the result.
- **Diff:** the diff stat and diff against the commit the session started from, as saved in the
  checkpoint.
- **Tests:** every command outcome PlumbCode recorded, including its own `verify_command` runs.
- **Timeline**, **Brief**, **Sessions:** the same text as `plumbcode timeline`,
  `plumbcode checkpoint --brief` and `plumbcode history`. Enter on a session opens it.

## Keys

| Key | Does | CLI equivalent |
| --- | --- | --- |
| `n` | Start a session: goal, plan (one step per line), first action | `plumbcode start` |
| `r` | Run the session with automatic handover (resumes a paused one) | `plumbcode run` / `plumbcode resume --run` |
| Enter on an agent | Hand the session to that agent and run it | `plumbcode resume --provider NAME --run` |
| `h` | Hand over now, with a reason; optionally put the agent on cooldown | `plumbcode handover` |
| `F5` | Refresh | |
| `d` | Light or dark (starts from `COLORFGBG`, like the CLI) | |
| `?` | The guides (opens by itself the first time, when there is no session; Esc or **Close** shuts it) | `plumbcode guide` |
| **Try the demo** | On the empty screen and in the command palette (`Ctrl+P`): the full handover with simulated agents in a temporary repo, then its timeline | `plumbcode demo --dir DIR --keep` |
| `q` | Quit (not while an agent runs; `Ctrl+Q` quits anyway) | |

Running an agent is a real, paid AI session that edits files in the workspace, exactly as with
`plumbcode run`. Commands that come from the repository's `.plumbcode/config.json` (a verify
command, hooks, custom CLIs) run only after you trust them: the app shows them and asks, the same
as `plumbcode trust`.

## Look

Colours are the PlumbNote design tokens (`ui.TOKENS`, copied from plumbnote-common): the accent
marks only the next action, the active agent and focus; statuses are soft tints. See
[Look and feel](UI_AUDIT.md). Regenerate the screenshots with
`python scripts/tui_screenshots.py docs/design` (simulated agents, no account or network).
