---
layout: home
title: PlumbCode
---

When an AI coding CLI hits its usage limit, PlumbCode hands the task, with its goal, plan, Git
diff and failing tests, to the next CLI (Claude Code, Codex, Kimi Code, OpenCode or a local Ollama
model) in the same working tree.

```bash
pipx install plumbcode
plumbcode demo          # a full handover with simulated providers: no account, key or config
```

## Start here

- [Quickstart](QUICKSTART.md): from install to your first real session, step by step.
- [The app](TUI.md): `plumbcode tui`, a full-screen terminal app for sessions, agents, diff and tests.
- [Connect your agent](CONNECT_YOUR_AGENT.md): Claude Desktop, Claude Code (plugin), Cursor, VS Code, Codex, Gemini CLI, OpenCode.
- [Providers and routing](PROVIDERS_AND_ROUTING.md): order, cooldowns, handover, `route`.
- [Local vs cloud](LOCAL_VS_CLOUD.md): what stays on your machine and what does not.
- [Reports](REPORTS.md): HTML, JSON, JUnit XML and Markdown.
- [GitHub Action](GITHUB_ACTION.md): check PlumbCode in CI with no accounts.
- [Troubleshooting](TROUBLESHOOTING.md) and [Privacy](PRIVACY.md).
- [Benchmark](BENCHMARK.md): measured timings, with the method and machine.
- [Blog](blog.md).

In the terminal, `plumbcode guide` walks you through each workflow step by step.

Source, issues and releases: [github.com/plumbnote/plumbcode](https://github.com/plumbnote/plumbcode).
