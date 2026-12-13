"""Talk to PlumbCode's MCP server the way an AI app does: JSON-RPC over stdio.

Starts `python -m plumbcode mcp`, runs the MCP handshake, lists the tools, resources and
prompts, reads one guide, and calls the read-only `doctor` tool on a folder. Nothing here
starts a provider CLI or spends credits.

Usage: python client.py [FOLDER]   (default: the current folder)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    folder = str(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve())
    server = subprocess.Popen([sys.executable, "-m", "plumbcode", "mcp"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    next_id = 0

    def call(method: str, params: dict | None = None) -> dict:
        nonlocal next_id
        next_id += 1
        server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": next_id, "method": method, "params": params or {}}) + "\n")
        server.stdin.flush()
        reply = json.loads(server.stdout.readline())
        if "error" in reply:
            raise RuntimeError(reply["error"]["message"])
        return reply["result"]

    init = call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "example-client", "version": "1"}})
    server.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    print(f"Connected to {init['serverInfo']['name']} {init['serverInfo']['version']}")
    print("Instructions:", init["instructions"][:120], "...")
    print("Tools:    ", ", ".join(t["name"] for t in call("tools/list")["tools"]))
    print("Resources:", ", ".join(r["uri"] for r in call("resources/list")["resources"]))
    print("Prompts:  ", ", ".join(p["name"] for p in call("prompts/list")["prompts"]))

    guide = call("resources/read", {"uri": "plumbcode://guide/first-run"})["contents"][0]["text"]
    print("\n" + guide)

    result = call("tools/call", {"name": "doctor", "arguments": {"workspace": folder}})
    report = json.loads(result["content"][0]["text"])
    print(f"doctor on {folder}: ok={report['ok']}")
    for check in report.get("checks", [])[:8]:
        print(f"  [{check.get('status', '?')}] {check.get('name', '')}: {check.get('detail', check.get('message', ''))}")

    server.stdin.close()
    server.wait(timeout=30)
    return 0


if __name__ == "__main__":
    sys.exit(main())
