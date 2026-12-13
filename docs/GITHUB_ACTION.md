# GitHub Action

`plumbnote/plumbcode` is also a GitHub Action. It installs PlumbCode from PyPI, runs a check that
needs no account, key or network beyond PyPI, writes the four [reports](REPORTS.md), adds the
Markdown report to the job summary, uploads the reports as an artifact and, on pull requests,
posts one results comment (updated on later pushes, not repeated).

```yaml
permissions:
  contents: read
  pull-requests: write   # only for the comment
jobs:
  plumbcode:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-python@v6
        with:
          python-version: "3.12"
      - uses: plumbnote/plumbcode@main   # pin a release tag once one includes action.yml
        with:
          python: python
```

A copy-paste workflow is in [examples/github-action](https://github.com/plumbnote/plumbcode/tree/main/examples/github-action).
This repository runs the Action on its own pull requests in
[.github/workflows/action.yml](https://github.com/plumbnote/plumbcode/blob/main/.github/workflows/action.yml).

## Checks

- `check: demo` (default): `plumbcode demo` in a temporary folder. Two simulated providers, one
  real handover, real Git and real unit tests. It proves PlumbCode installs and hands over on the
  runner. No provider CLI or AI is involved.
- `check: report`: reports the sessions already recorded in `workspace` (default `.`), for
  example a `.plumbcode/` folder an earlier step produced or restored from a cache or artifact
  (PlumbCode keeps `.plumbcode/` out of Git). It fails when a session did not complete with
  passing tests.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `check` | `demo` | `demo` or `report` |
| `workspace` | `.` | Repository folder for `check: report` |
| `package` | PyPI `plumbcode` at this Action's version | What pip installs; a path such as `.` tests a checkout |
| `python` | `python3` | Interpreter used to create the virtual environment (3.11+) |
| `out` | `plumbcode-report` | Folder for the reports |
| `summary` | `true` | Add `report.md` to the job summary |
| `upload` | `true` | Upload the reports as an artifact |
| `artifact-name` | `plumbcode-report` | Artifact name; also keeps comments of several jobs apart |
| `comment` | `auto` | `auto` (pull request events), `true` or `false` |
| `github-token` | `github.token` | Token for the comment |
| `fail-on-error` | `true` | Fail the job when a session did not pass |

## Outputs

`passed` (`"true"` or `"false"`), `exit-code` (0 passed, 1 a session did not pass, 2 bad input,
3 runtime error) and `report-dir`.

## Notes

- On pull requests from forks the token is read-only: the comment step prints a warning and the
  check still runs.
- The Action never calls a provider CLI and needs no secrets.
- The automatic update check is off inside the Action.
