# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| 1.x | Yes |
| < 1.0 | No |

## Secret Handling

- PlumbCode does not store API keys or tokens in `.plumbcode/config.json`.
- Before saving checkpoints or rendering handover briefs, PlumbCode performs best-effort redaction (`redact_secrets`) on subprocess output, command lines, and error/pause messages for common API key and token formats (`sk-*`, `gsk_*`, `AIza*`, `ghp_*`, `Bearer` tokens, and `api_key`/`token`/`secret`/`password` assignments). Because provider CLIs may echo custom secret formats, avoid passing raw secrets in `extra_args` or stdout.
- When integrating with PlumbCenter (`~/.plumbnote/providers.json` or `PLUMBNOTE_HOME`), PlumbCode reads only allow-listed non-secret metadata and checks credential presence as a boolean (`has_plumbcenter_secret`). Credentials remain in the OS keyring (`service="plumbnote"`) or per-user Windows DPAPI blobs.
- `base_url` entries containing embedded credentials, query strings, fragments, or non-loopback plain HTTP are rejected on load.

## Untrusted Repositories

- `plumbcode run` executes provider commands (`command` and `extra_args`) and `plumbcode handover` executes configured `hooks` (`pre_handover`, `post_handover`) from `.plumbcode/config.json`.
- Always inspect `.plumbcode/config.json` before running `plumbcode run`, `plumbcode handover`, or `plumbcode resume --run` inside an untrusted Git checkout.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on `stepan4002/plumbcode` rather than opening a public issue. Include reproduction steps, affected version, and any suggested mitigation.
