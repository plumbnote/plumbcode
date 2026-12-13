# Roadmap

What we plan next for PlumbCode. Ideas and votes are welcome as
[issues](https://github.com/plumbnote/plumbcode/issues). Nothing here is a release promise.

## Done

- [x] 1.2.0: MCP server for Claude, Cursor, VS Code, Codex, Gemini CLI and OpenCode; Claude skill;
  `verify_command`; trust for repository configs; per-provider `route`; published to PyPI.
- [x] 1.3.0: the full-screen app (`plumbcode tui`, `plumbcode[tui]`) with a Start Menu shortcut
  from the Windows installer; Plumbnote look and feel.
- [x] PlumbCheck parity (1.3.0): MCP resources, prompts and `get_reference`; Claude Code plugin;
  MCP Registry metadata; docs site with guides and a measured benchmark; runnable examples;
  `plumbcode guide`; HTML, JSON, JUnit and Markdown reports; a GitHub Action; an update check
  you can turn off.

## Next

- [ ] Verify each provider adapter with a live session and record it as "verified live"
  (today every adapter is "verified against CLI help only").
- [ ] Publish the first release that includes the Action and list it in the MCP Registry.
- [ ] More usage-limit wordings from real CLI output (send yours in an issue).
- [ ] A Gemini CLI adapter.

## Later

- [ ] Resume a session on another machine from a shared `.plumbcode/` export.
- [ ] Per-step provider choice (for example a local model for tests, a cloud model for edits).
