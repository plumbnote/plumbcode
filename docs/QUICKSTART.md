# Quickstart

From nothing to a real session that survives a usage limit. Every step says what you should see.
The same steps are in the terminal: `plumbcode guide first-run`, `plumbcode guide setup` and
`plumbcode guide session`.

## 1. Install

You need Python 3.11 or newer and Git.

```bash
pipx install plumbcode          # or: pip install plumbcode
plumbcode --version
```

You should see `plumbcode 1.3.0` (or newer). The one-line installers in the
[README](https://github.com/plumbnote/plumbcode#install) do the same without pipx.

## 2. Watch a handover (no account needed)

```bash
plumbcode demo
```

PlumbCode builds a throwaway Git repo with a CSV parser bug. A simulated Claude Code writes a
failing test and hits its usage limit. PlumbCode puts it on cooldown, runs the tests itself (they
fail), and hands the brief to a simulated Codex, which fixes the bug; the tests pass. It takes a
few seconds and exits 0.

The providers are scripted programs, not AI. Everything around them is the real product.

To keep the repo and turn the session into reports:

```bash
plumbcode demo --dir plumbcode-demo --keep
plumbcode report --workspace plumbcode-demo --out plumbcode-report
```

Open `plumbcode-report/report.html` in a browser.

## 3. Check your own repo

In your project folder:

```bash
plumbcode doctor
```

`doctor` lists Git state, which provider CLIs (`claude`, `codex`, `kimi`, `opencode`, `ollama`)
are on your PATH, and how to install a missing one. It never starts a provider. It exits 1 when
something needs fixing, for example no provider CLI at all.

Install and sign in to at least one provider CLI (two or more make handover useful), then run
`plumbcode doctor` again.

## 4. Choose the order and give PlumbCode your tests

```bash
plumbcode wizard                          # pick the provider order interactively
plumbcode config --verify "pytest -q"     # your test command
plumbcode providers --check               # the order, and who is ready
```

With `--verify`, PlumbCode runs your tests itself at every limit and when a provider says it is
done, so a session only counts as completed when the tests pass. Without it, a finished session is
recorded as `unverified`.

## 5. Start and run a session

```bash
plumbcode start --goal "Fix the parser" --plan "Reproduce the bug" --plan "Fix it"
plumbcode run --stream
```

`start` only records the goal and plan. `run` starts the first eligible provider CLI. This is a
real, paid AI session that edits files in this folder. When the CLI hits its usage limit,
PlumbCode checkpoints the goal, plan, Git diff and test output, puts that provider on cooldown and
starts the next one with a handover brief.

## 6. Follow it

```bash
plumbcode status          # where the session is now
plumbcode timeline        # every handover and test run
plumbcode history         # all sessions in this repo
plumbcode checkpoint --brief   # what the next provider would receive
```

If every provider is cooling down, the session pauses. Continue later with:

```bash
plumbcode resume --run
```

## 7. Share the result

```bash
plumbcode report --out plumbcode-report
```

You get `report.html`, `report.json`, `junit.xml` and `report.md`. See [Reports](REPORTS.md).

## Next

- [The app](TUI.md): `plumbcode tui` shows all of the above in one screen (`pip install "plumbcode[tui]"`).
- [Connect your agent](CONNECT_YOUR_AGENT.md) to ask Claude, Cursor or VS Code about your sessions.
- [Providers and routing](PROVIDERS_AND_ROUTING.md) for cooldowns, manual handovers and `route`.
- [Troubleshooting](TROUBLESHOOTING.md) if something does not work.
