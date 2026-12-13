# Troubleshooting

Start with `plumbcode doctor`: it checks Git, the config and its trust, PlumbCenter keys and every
provider CLI, and says what to fix. Add `--debug` (or set `PLUMB_DEBUG=1`) to any command to see
the full traceback of an error.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | OK |
| 1 | Ran fine, but the session did not complete (or is unverified), or `doctor` found a problem |
| 2 | Bad flags, bad or untrusted config, no session, corrupt state |
| 3 | No provider CLI could start, provider network failure, I/O error, busy workspace |
| 130 | Interrupted (Ctrl-C) |

## "No provider CLI is ready"

`run` exits 3 and lists the CLIs it looked for and how to install each. Install one, sign in to it
once in your terminal, then check with `plumbcode doctor`. `kimi` is only used with
`allow_auto_approve` (it approves every action by itself). To see a handover without any provider:
`plumbcode demo`.

## "untrusted config" (exit 2)

The repository's `.plumbcode/config.json` sets commands, arguments, hooks, a `verify_command`, a
`route` or `allow_auto_approve`. Review them and approve once:

```bash
plumbcode trust
```

Changing any of those fields asks again. `plumbcode trust --revoke` withdraws the approval.

## The session says `unverified`

The provider exited 0 but nothing confirmed the work. Give PlumbCode your test command:

```bash
plumbcode config --verify "pytest -q"
```

## The CLI ran but changed nothing

Headless runs may not be allowed to edit files under your CLI's permission settings. Grant edit
permission per provider with `extra_args` in `.plumbcode/config.json`, for example
`["--permission-mode", "acceptEdits"]` for `claude` or `["-s", "workspace-write"]` for `codex`,
then `plumbcode trust`.

## Every provider is cooling down

The session pauses. See who is resting and until when:

```bash
plumbcode providers --check
```

Continue later with `plumbcode resume --run`, or make one eligible now with
`plumbcode config --clear-cooldown NAME`.

## A limit was not recognised

PlumbCode matches common usage-limit wordings. If a vendor changes its wording, the run ends as an
ordinary error instead of a handover. Hand over by hand and open an issue with the message:

```bash
plumbcode handover --reason "usage limit"
```

## "Workspace busy" (exit 3)

Another PlumbCode command holds the workspace lock (`.plumbcode/`). Wait for it to finish. A lock
left by a crashed process is released when that process is gone.

## Ollama is not found

`plumbcode providers --check` probes `GET /api/tags` on `OLLAMA_HOST` (default
`http://127.0.0.1:11434`). Start the server with `ollama serve`, or set `OLLAMA_HOST` to the
machine that runs it.

## The MCP server does not show up in my AI app

- Run `plumbcode mcp setup --client NAME --print` and compare it with the app's config file.
- Restart the app after changing its config.
- The entry uses an absolute Python path; if you reinstalled Python or PlumbCode, run
  `plumbcode mcp setup --client NAME` again.
- Check the server by hand: `python examples/mcp-client/client.py` from a checkout.

## Garbled characters on Windows

PlumbCode never crashes on a legacy console code page, but some symbols may print as `?`. Use
Windows Terminal, or `--no-color` for plain output.

## The update notice

PlumbCode checks GitHub for a newer release at most once a day in an interactive terminal. Turn it
off with `plumbcode update-check --off` or `PLUMBCODE_NO_UPDATE_CHECK=1`. See [Privacy](PRIVACY.md).

## Still stuck

See [SUPPORT.md](https://github.com/plumbnote/plumbcode/blob/main/SUPPORT.md). Include the output
of `plumbcode --version` and `plumbcode doctor --json` (it never prints key values).
