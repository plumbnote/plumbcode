# MCP client

`client.py` starts `python -m plumbcode mcp` and talks to it over stdio with newline-delimited
JSON-RPC, exactly as Claude Desktop, Cursor or VS Code do: the `initialize` handshake (with the
server's instructions), `tools/list`, `resources/list`, `prompts/list`, `resources/read` of a
guide, and a `doctor` tool call on a folder.

## Run it

```bash
python examples/mcp-client/client.py            # doctor on the current folder
python examples/mcp-client/client.py path/to/repo
```

It exits 0 and prints the server's tools, resources and prompts, the first-run guide and the
doctor checks. Every tool is read-only: nothing starts a provider CLI.

To connect a real AI app instead, see [docs/CONNECT_YOUR_AGENT.md](../../docs/CONNECT_YOUR_AGENT.md).
