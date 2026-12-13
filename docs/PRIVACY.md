# Privacy

PlumbCode is a command-line program that runs on your machine. It has no account, no server of
its own and **no telemetry**: it never sends usage data, crash reports or analytics anywhere.
This page lists every network request PlumbCode makes and what reaches AI providers.

## Network requests PlumbCode itself makes

| Request | When | What is sent |
| --- | --- | --- |
| `GET https://api.github.com/repos/plumbnote/plumbcode/releases/latest` | The update check: at most once a day, only in an interactive terminal, never in CI (`CI` set), never for `plumbcode mcp`; or when you run `plumbcode update-check` | The request itself: no token, no cookie, nothing about you or your project. The User-Agent is `plumbcode`. Like any HTTPS request it reveals your IP address to GitHub. Redirects to other hosts are refused. |
| `GET <OLLAMA_HOST>/api/tags` | Checking whether Ollama is available (`doctor`, `providers --check`, routing) | Nothing but the request, to your own Ollama server (default `http://127.0.0.1:11434`) |
| `GET <endpoint>/api/tags` | Only with `plumbcode doctor --probe-endpoints`: the HTTP(S) endpoints listed in PlumbCenter's providers.json | An unauthenticated reachability check: no credentials |

Turn the update check off with either:

```bash
plumbcode update-check --off          # stored in ~/.plumbnote/plumbcode-settings.json
```

or the environment variable `PLUMBCODE_NO_UPDATE_CHECK=1`. `plumbcode update-check --status`
shows whether it is on and when it last ran. The last answer is cached in
`~/.plumbnote/plumbcode-update.json` (the latest version and the time of the check). The check
runs in a background thread and never delays a command; nothing is downloaded or installed.

PlumbCode makes no other network requests. Installing it (pip, pipx, the one-line installers)
downloads it from PyPI or GitHub, as any install does.

## What goes to AI providers

PlumbCode does not call any AI API. It starts the provider CLIs you installed (`claude`, `codex`,
`kimi`, `opencode`, `ollama`) and gives each one, on stdin, a **handover brief**:

- the goal, plan, acceptance criteria, decisions and next action you or earlier providers recorded;
- the Git branch, changed files and a diff excerpt of the working tree (files that look like
  secrets, such as `.env` or key files, are left out);
- recent test and command output (the last lines), with values that look like secrets redacted.

The CLI then sends that brief, and whatever else it reads from your repository, to its vendor
under that vendor's terms. Cloud CLIs send it to the vendor's servers; Ollama keeps it on the
Ollama host. With `local_only` on, PlumbCode only ever starts Ollama on your machine or local
network. See [Local vs cloud](LOCAL_VS_CLOUD.md).

Each CLI gets your environment minus other vendors' API keys (unless you set a `route`). PlumbCode
never prints, logs or stores key values; `doctor` only reports whether a key is present.

## What PlumbCode stores

- In your repository, `.plumbcode/`: the config, checkpoints (goal, plan, diff excerpt, test
  evidence), the handover brief, provider cooldown state and the ledger (`ledger.jsonl`). Secrets
  in recorded output are redacted before they are written. PlumbCode puts a `.gitignore` of `*`
  inside `.plumbcode/`, so none of it is committed unless you force it.
- In `~/.plumbnote/` (or `PLUMBNOTE_HOME`): `plumbcode-trust.json` (approved config fingerprints),
  `plumbcode-settings.json` and `plumbcode-update.json` (the update check).

## The MCP server and the GitHub Action

`plumbcode mcp` talks only over stdio to the app that started it and opens no network connection.
The GitHub Action installs PlumbCode from PyPI and, when commenting, calls the GitHub API with the
workflow's own token; it turns the update check off.
