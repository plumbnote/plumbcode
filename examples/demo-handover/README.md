# Demo handover, kept on disk

`plumbcode demo` builds a throwaway Git repo with a CSV parser bug. A simulated Claude Code writes
a failing test and hits its usage limit; PlumbCode puts it on cooldown, runs the tests itself
(they fail) and hands the brief to a simulated Codex, which fixes the bug; PlumbCode runs the
tests again (they pass). The providers are simulated (scripted programs), everything around them
is the real product: the subprocesses, limit detection, checkpoints, cooldown and the brief.

## Run it

```bash
plumbcode demo --dir demo-repo --keep
plumbcode report --workspace demo-repo --out demo-report
```

The first command exits 0 when the handover worked and the tests pass. `--dir` must be a new or
empty folder. The second writes `demo-report/report.html`, `report.json`, `junit.xml` and
`report.md`.

## Look around

```bash
plumbcode --workspace demo-repo timeline              # every handover and test run
plumbcode --workspace demo-repo checkpoint --brief    # the brief the second provider got
plumbcode --workspace demo-repo history
```

Add `--json` to `plumbcode demo` for a machine-readable summary.
