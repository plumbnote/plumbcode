# GitHub Action

`workflow.yml` runs the PlumbCode Action on every pull request. With `check: demo` it installs
PlumbCode from PyPI, runs the offline handover demo (simulated providers, no keys), writes
`report.html`, `report.json`, `junit.xml` and `report.md`, adds the Markdown report to the job
summary, uploads the reports as an artifact and posts one comment on the pull request (updated,
not repeated, on later pushes).

With `check: report` it reports the sessions already recorded in the repository's `.plumbcode/`
folder instead, and fails when one did not complete with passing tests.

## Run it

Copy the file into your repository and open a pull request:

```bash
mkdir -p .github/workflows
cp examples/github-action/workflow.yml .github/workflows/plumbcode.yml
```

This repository runs the same Action on its own pull requests: [.github/workflows/action.yml](../../.github/workflows/action.yml).
All inputs and outputs: [docs/GITHUB_ACTION.md](../../docs/GITHUB_ACTION.md).
