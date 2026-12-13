# A real run with stub provider CLIs

`run_example.py` does what you would do in your own repo, with two tiny stub programs in place of
the paid CLIs:

1. creates a Git repo with a bug in `calc.py` and a test that catches it;
2. `plumbcode init --order claude-code,codex`, then points the two providers' `command` at the
   stubs and sets `verify_command` to the test;
3. `plumbcode start` and `plumbcode run --trust`: the Claude Code stub stops with a usage-limit
   message, PlumbCode runs the tests (they fail), puts it on cooldown and hands the brief to the
   Codex stub, which fixes the bug; PlumbCode runs the tests again (they pass);
4. `plumbcode timeline` and `plumbcode report --out ...`.

## Run it

```bash
python examples/stub-providers/run_example.py stub-demo
```

The folder must be new or empty. It exits 0 when the session completed and the tests passed, and
leaves `stub-demo/` (the repo), `stub-demo-stub-bin/` (the stubs) and `stub-demo-report/`
(HTML, JSON, JUnit and Markdown reports) next to each other.

`--trust` is needed because the config now runs custom commands; in your own repo, review them
with `plumbcode trust` instead. Nothing here calls an AI model.
