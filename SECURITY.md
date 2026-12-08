# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| 1.x | Yes |
| < 1.0 | No |

## Secret Handling

- PlumbCode does not store API keys or tokens in `.plumbcode/config.json`.
- Before saving checkpoints, ledger entries or handover briefs, PlumbCode performs best-effort redaction (`redact_secrets`) on the goal, plan, git diff excerpt, subprocess output, command lines, and error/pause messages. Covered: `sk-*`, `gsk_*`, `AIza*`, `ghp_*`/`github_pat_*`, `AKIA*`, Slack `xox*-`, JWTs, `Bearer` tokens, PEM private key blocks, passwords inside URLs, `--api-key VALUE` style flags, and assignments whose name contains `api_key`, `token`, `secret`, `password` or `passwd` (for example `OPENAI_API_KEY=...`, `token=...`, `secret: ...`). Values that are clearly code or placeholders (`os.environ.get(...)`, `settings.key`, `$VAR`, `${{ secrets.X }}`) are left alone so diffs stay readable.
- Diffs of `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*` and `credentials*.json` are never copied into a checkpoint; only the file names are listed.
- Redaction is pattern based and cannot recognise every secret format. Review `.plumbcode/` before sharing it, and avoid passing raw secrets in `extra_args`.
- Provider CLIs and hooks inherit your environment (they need their own credentials). PlumbCode never writes environment variables into a checkpoint.
- When integrating with PlumbCenter (`~/.plumbnote/providers.json` or `PLUMBNOTE_HOME`), PlumbCode reads only allow-listed non-secret metadata and checks credential presence as a boolean (`has_plumbcenter_secret`). Credentials remain in the OS keyring (`service="plumbnote"`) or per-user Windows DPAPI blobs.
- `base_url` entries containing embedded credentials, query strings, fragments, or non-loopback plain HTTP are rejected on load.

## Untrusted Repositories

- `plumbcode run` and `plumbcode resume --run` execute provider commands (`command` and `extra_args`) and `verify_command`; `plumbcode handover` executes configured `hooks` (`pre_handover`, `post_handover`). All come from `.plumbcode/config.json`, run without a shell, and run with your privileges.
- `plumbcode doctor`, `status`, `history`, `timeline` and `report` never execute anything taken from that file. `doctor` only runs `--version` on the built-in CLI names (`claude`, `codex`, `kimi`, `opencode`) found on your `PATH`.
- Programs are looked up on `PATH` only. A file in the checkout or the current directory (`claude.bat`, `git.exe`) is never run for a bare command name, including for `git`; a `command` written with an explicit path is used as given.
- `plumbcode demo --dir PATH` refuses a directory that is not empty.
- Always inspect `.plumbcode/config.json` before running `plumbcode run`, `plumbcode handover`, or `plumbcode resume --run` inside an untrusted Git checkout.

## Your Working Tree

PlumbCode reads Git state with `git status`, `git diff` and `git rev-parse` only. It never runs `reset`, `clean`, `checkout`, `stash` or any other command that can discard changes. The only write is `git init` when a session is started in a folder that is not yet a repository. The handover brief tells the next provider not to discard uncommitted changes either, but PlumbCode cannot enforce what a provider CLI does.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on `plumbnote/plumbcode` rather than opening a public issue. Include reproduction steps, affected version, and any suggested mitigation.
