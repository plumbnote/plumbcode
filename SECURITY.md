# Security Policy

## Supported Versions

Only the latest release gets security fixes.

## Secret Handling

- PlumbCode does not store API keys or tokens in `.plumbcode/config.json`.
- Before saving checkpoints, ledger entries or handover briefs, PlumbCode performs best-effort redaction (`redact_secrets`) on the goal, plan, git diff excerpt, subprocess output, command lines, and error/pause messages. Covered: `sk-*`, `gsk_*`, Google OAuth `ya29.*`, upper-case `*_KEY=` assignments, `AIza*`, `ghp_*`/`github_pat_*`, `AKIA*`, Slack `xox*-`, JWTs, `Bearer` tokens, PEM private key blocks, passwords inside URLs, `--api-key VALUE` style flags, and assignments whose name contains `api_key`, `token`, `secret`, `password` or `passwd` (for example `OPENAI_API_KEY=...`, `token=...`, `secret: ...`). Values that are clearly code or placeholders (`os.environ.get(...)`, `settings.key`, `$VAR`, `${{ secrets.X }}`) are left alone so diffs stay readable.
- Diffs of `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*` and `credentials*.json` are never copied into a checkpoint; only the file names are listed.
- Redaction is pattern based and cannot recognise every secret format. Review `.plumbcode/` before sharing it, and avoid passing raw secrets in `extra_args`.
- Hooks and `verify_command` inherit your environment. Provider CLIs inherit it minus other vendors' API keys (for example `codex` does not get `ANTHROPIC_API_KEY`), except the vendor named by that provider's `route` (which needs trust); other credentials such as `GITHUB_TOKEN` or `AWS_*` are still passed. PlumbCode never writes environment variables into a checkpoint.
- When integrating with PlumbCenter (`~/.plumbnote/providers.json` or `PLUMBNOTE_HOME`), PlumbCode reads only allow-listed non-secret metadata and reports credential presence as a boolean (`has_plumbcenter_secret`), looking under the contract name `<id>` first and the legacy `provider.<id>` second. The keyring lookup has to fetch the value to see whether it is empty (on macOS this can show a keychain prompt); it is discarded at once. That check needs the optional `keyring` package, which PlumbCode does not install, so without it only DPAPI blobs and environment variables are checked. Credentials remain in the OS keyring (`service="plumbnote"`) or per-user Windows DPAPI blobs (`secrets/<id>.bin`; the older `.dpapi` and `provider.<id>` names are still read).
- `base_url` entries containing embedded credentials, query strings, fragments, or non-loopback plain HTTP are rejected on load.

## Untrusted Repositories

- `plumbcode run` and `plumbcode resume --run` execute provider commands (`command` and `extra_args`) and `verify_command`; `plumbcode handover` executes configured `hooks` (`pre_handover`, `post_handover`). All come from `.plumbcode/config.json`, run without a shell, and run with your privileges.
- Such a config is untrusted by default. Before executing any of those fields beyond the built-in CLI names, honoring `allow_auto_approve` or a provider `route`, or running an Ollama `model` from another registry (a name with `/`), PlumbCode asks on a terminal, or refuses with exit 2 until you run `plumbcode trust` or pass `--trust`. The approval is a SHA-256 of the fields, stored per workspace in `~/.plumbnote/plumbcode-trust.json` (`PLUMBNOTE_HOME`), never in the repository; any change to the fields needs a new approval.
- Session ids read from `.plumbcode/latest.txt` and checkpoint files must be 1-64 characters of letters, digits, `_ . + -`, and must match their file name, so a crafted checkout cannot make PlumbCode write outside `.plumbcode/checkpoints/`. A `.plumbcode` folder, `checkpoints` folder, ledger or run lock that is a symlink or junction is refused (exit 2); the handover brief and JSON state are written by atomic rename, which replaces a planted link instead of following it.
- Trust covers the command lines, not the files they run. A trusted `verify_command` such as `pytest -q` still executes the repository's own code (`conftest.py`, scripts), which can change with every pull without a new prompt.
- An agent can edit `.plumbcode/` during a run. PlumbCode keeps a session's status, `verified` flag, base commit and active provider from its own copy, so an agent cannot mark its work verified; it can still tick plan steps and record evidence, as `plumbcode checkpoint` allows. On Windows, PlumbCode refuses to pass an argument containing cmd.exe metacharacters to a `.cmd`/`.bat` shim.
- Automatic routing never picks a CLI whose headless mode approves every action (Kimi Code) unless the config sets `allow_auto_approve`.
- Headless provider runs skip the CLIs' own workspace-trust prompts, so a repository's `.claude/` settings and hooks, `CLAUDE.md`/`AGENTS.md` and `.mcp.json` apply without asking. `plumbcode doctor` warns when they are present.
- `plumbcode doctor`, `status`, `history`, `timeline` and `report` never execute anything taken from that file. `doctor` only runs `--version` on the built-in CLI names (`claude`, `codex`, `kimi`, `opencode`) found on your `PATH`.
- Programs are looked up on `PATH` only. A file in the checkout or the current directory (`claude.bat`, `git.exe`) is never run for a bare command name, including for `git`; relative `PATH` entries and entries inside the checkout (`./node_modules/.bin`) are skipped. A `command` written with an explicit path is used as given (and needs trust).
- Git runs with `core.fsmonitor`, repository hooks, external diff drivers, textconv filters and the filter drivers (`clean`, `smudge`, `process`) defined in the repository's own config switched off, so a crafted `.git/config` cannot execute anything while PlumbCode reads the workspace.
- `plumbcode demo --dir PATH` refuses a directory that is not empty.
- Still read what `plumbcode trust` shows you before approving it inside an untrusted Git checkout.

## Your Working Tree

PlumbCode reads Git state with `git status`, `git diff`, `git log` and `git rev-parse` only. It never runs `reset`, `clean`, `checkout`, `stash` or any other command that can discard changes. The only Git write is `git init`, run only by `plumbcode start` in a folder that is not inside any repository (never for read-only commands, never nested inside an existing repository). PlumbCode's own state goes to `.plumbcode/`, which it gives a `.gitignore` of `*`. The handover brief tells the next provider not to discard uncommitted changes either, but PlumbCode cannot enforce what a provider CLI does.

## Reporting a Vulnerability

Report it privately through GitHub private vulnerability reporting: <https://github.com/plumbnote/plumbcode/security/advisories/new>. Please do not open a public issue. Include reproduction steps, the affected version and any suggested mitigation. You get a first reply within 7 days.
