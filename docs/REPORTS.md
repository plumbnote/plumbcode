# Reports

`plumbcode report` turns the sessions in a repository into a report: the usage and handover
ledger (`.plumbcode/ledger.jsonl`) plus each session's result and test evidence. It only reads;
it never creates or changes `.plumbcode/`.

In the terminal: `plumbcode guide reports`.

```bash
plumbcode report                                        # text summary on screen
plumbcode report --out plumbcode-report                 # all four formats into a folder
plumbcode report --format junit --output junit.xml      # one format to a file
plumbcode report --format html --session ID --output s.html
```

`--out DIR` writes:

| File | Format | For |
| --- | --- | --- |
| `report.html` | HTML, one self-contained page | people: open it in a browser or attach it |
| `report.json` | JSON | scripts: the ledger summary, every ledger entry and a `sessions` list |
| `junit.xml` | JUnit XML | CI test views (GitHub, GitLab, Jenkins, Azure) |
| `report.md` | Markdown | job summaries and pull request comments |

`--format` takes `text`, `json`, `markdown`, `html` or `junit`; `--output PATH` writes it to a
file instead of the screen. `--out` cannot be combined with them.

## What counts as passed

A session passes when it is `completed` and verified: PlumbCode ran your `verify_command` itself
and it passed. A provider that exits 0 without a `verify_command` leaves the session
`unverified`, which does not pass. In `junit.xml` each session is a `<testsuite>` with one
`session` test case (failed unless passed, with the pause reason) and one test case per recorded
command (failed when the command failed or was interrupted).

## Ledger fields

`report.json` keeps the long-standing ledger summary keys (`total_sessions`, `total_events`,
`handovers`, `total_cooldown_seconds`, `hook_runs`, `provider_runs`, `quota_limits`, `entries`)
and adds `sessions` and `plumbcode_version`.
