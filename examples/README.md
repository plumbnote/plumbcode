# PlumbCode examples

Each folder is one example with its own README and the exact command to run. None of them needs
an account, an API key or a provider CLI, and none of them calls an AI model.

| Example | What it shows | Run |
| --- | --- | --- |
| [demo-handover](demo-handover/) | The built-in handover demo, kept on disk, turned into reports | `plumbcode demo --dir demo-repo --keep` |
| [local-only](local-only/) | The local-only (Ollama) path, with one simulated local provider | `plumbcode demo --local-only` |
| [stub-providers](stub-providers/) | A real `plumbcode run` in your own repo, with two stub CLIs standing in for Claude Code and Codex | `python examples/stub-providers/run_example.py stub-demo` |
| [mcp-client](mcp-client/) | Talking to `plumbcode mcp` the way an AI app does | `python examples/mcp-client/client.py` |
| [github-action](github-action/) | A workflow that runs the PlumbCode Action on pull requests | copy `workflow.yml` to `.github/workflows/` |

Install PlumbCode first (`pipx install plumbcode`, or `pip install -e .` in a checkout). The
`stub-providers` and `mcp-client` scripts are run by the test suite (`tests/test_examples.py`), so
they keep working.
