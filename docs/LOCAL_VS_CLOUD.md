# Local vs cloud

PlumbCode itself runs on your machine and keeps its state in your repository's `.plumbcode/`
folder. What leaves your machine depends only on which provider CLIs you let it start.

In the terminal: `plumbcode guide local`.

| | Cloud CLIs (Claude Code, Codex, Kimi Code, OpenCode) | Local (Ollama) |
| --- | --- | --- |
| Where the model runs | The vendor's servers | Your machine, or an Ollama server on your network |
| What the CLI sends | The handover brief (goal, plan, decisions, Git diff excerpt, test output) plus whatever the CLI reads from your repo | Nothing leaves the Ollama host |
| Edits files | Yes | No: advisory, the session pauses for you to apply the suggestion |
| Usage limits | Yes, which is why PlumbCode exists | No vendor limit; speed depends on your hardware |
| Account or key | The CLI's own sign-in | None |

## Local only

```bash
plumbcode init --local-only           # new config: only Ollama, local_only on
plumbcode config --local-only true    # or switch an existing config
plumbcode providers --check           # does the Ollama server answer?
```

With `local_only`, PlumbCode never routes to a cloud CLI, also not on a handover. Ollama counts as
local on loopback, RFC 1918 private addresses, link-local addresses and `*.local` hosts, so a GPU
box on your LAN works. Point PlumbCode at it with `OLLAMA_HOST` (default
`http://127.0.0.1:11434`); the availability probe is a `GET /api/tags` to that host.

Ollama's cloud models (names ending in `:cloud` or `-cloud`, such as `gpt-oss:120b-cloud`) run on
ollama.com, so PlumbCode does not count them as local and `local_only` never routes to them.

The default model is `qwen2.5-coder:14b`; change it in the `ollama` provider's `model` field. A
model from another registry (a name with `/`) has to be trusted with `plumbcode trust`.

Try the local path without Ollama installed:

```bash
plumbcode demo --local-only
```

## Mixing both

The default order puts the cloud CLIs first and Ollama last, so when every cloud CLI is cooling
down the session can still get advice locally. Turn `local_only` off to allow that:

```bash
plumbcode config --local-only false
plumbcode config --order claude-code,codex,ollama
```

## What PlumbCode itself sends

Nothing to any AI vendor. Its own network use is the Ollama probe above, `doctor
--probe-endpoints` (an unauthenticated reachability `GET` to endpoints in PlumbCenter's
providers.json, only when you pass that flag) and the daily update check. Details:
[Privacy](PRIVACY.md).
