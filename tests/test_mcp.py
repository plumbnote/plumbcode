"""`plumbcode mcp` (stdio server), `mcp setup` and `skill`: no provider CLI is ever started."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from plumbcode import doctor, mcp
from plumbcode.cli import main


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, capture_output=True, check=True)


def _session(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    _git(ws, "init", "-q")
    (ws / "f.txt").write_text("one\n", encoding="utf-8")
    _git(ws, "add", "f.txt")
    _git(ws, "commit", "-q", "-m", "init")
    # `start` only records the session; no provider CLI runs (and none is on PATH in tests).
    main(["--no-color", "--workspace", str(ws), "start", "--goal", "Fix the parser", "--plan", "Reproduce"])
    return ws


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    return home


def test_stdio_round_trip(tmp_path: Path):
    ws = _session(tmp_path)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "session_status", "arguments": {"workspace": str(ws)}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "session_status", "arguments": {"workspace": str(ws), "extra": "x"}}},
        {"jsonrpc": "2.0", "id": 6, "method": "nope"},
        {"jsonrpc": "2.0", "id": 7, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
    ]
    stdin = "\n".join(json.dumps(r) for r in requests[:3]) + "\n{not json\n" + "\n".join(json.dumps(r) for r in requests[3:]) + "\n"
    proc = subprocess.run([sys.executable, "-m", "plumbcode", "mcp"], input=stdin.encode(), capture_output=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(line) for line in proc.stdout.decode().splitlines()]  # stdout is JSON-RPC only
    by_id = {r["id"]: r for r in replies}
    assert len(replies) == 8  # the notification gets no reply
    assert by_id[1]["result"]["protocolVersion"] == "2025-03-26"
    assert by_id[1]["result"]["capabilities"] == {"tools": {}, "resources": {}, "prompts": {}}
    assert by_id[1]["result"]["serverInfo"]["name"] == "plumbcode"
    assert by_id[7]["result"]["protocolVersion"] == "2025-06-18"
    assert by_id[2]["result"] == {}
    tools = by_id[3]["result"]["tools"]
    assert [t["name"] for t in tools] == ["doctor", "session_status", "handover_brief", "get_reference"]
    for tool in tools:
        assert tool["description"] and tool["inputSchema"]["required"] == (
            [] if tool["name"] == "get_reference" else ["workspace"]
        )
        assert tool["inputSchema"]["additionalProperties"] is False
    status = by_id[4]["result"]
    assert status["isError"] is False
    payload = json.loads(status["content"][0]["text"])
    assert payload["goal"] == "Fix the parser" and payload["plan_total"] == 1
    assert by_id[5]["result"]["isError"] is True and "unknown argument 'extra'" in by_id[5]["result"]["content"][0]["text"]
    assert by_id[6]["error"]["code"] == -32601
    assert by_id[None]["error"]["code"] == -32700


def test_handover_brief_is_read_only_and_keeps_the_git_filter_lockdown(tmp_path: Path):
    ws = _session(tmp_path)
    saved = sorted(p.read_bytes() for p in (ws / ".plumbcode" / "checkpoints").glob("*.json"))
    marker = tmp_path / "pwned"
    cmd = f'"{sys.executable}" -c "open(r\'{marker}\', \'w\').close(); import sys; sys.stdout.write(sys.stdin.read())"'
    (ws / ".gitattributes").write_text("*.txt filter=evil\n", encoding="utf-8")
    _git(ws, "config", "filter.evil.clean", cmd)
    (ws / "f.txt").write_text("two\n", encoding="utf-8")

    result = mcp.call_tool("handover_brief", {"workspace": str(ws)})

    assert result["isError"] is False
    text = result["content"][0]["text"]
    assert "# PlumbCode Handover Brief" in text and "Fix the parser" in text and "+two" in text
    assert not marker.exists()  # the repository's own filter driver never ran
    assert sorted(p.read_bytes() for p in (ws / ".plumbcode" / "checkpoints").glob("*.json")) == saved


def test_doctor_tool_never_starts_a_provider_cli(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / ("claude.cmd" if os.name == "nt" else "claude")
    fake.write_text("@echo off\r\n" if os.name == "nt" else "#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])

    def no_probe(command):
        raise AssertionError(f"doctor ran {command} --version")

    monkeypatch.setattr(doctor, "_probe_version", no_probe)
    result = mcp.call_tool("doctor", {"workspace": str(tmp_path)})
    assert result["isError"] is False
    checks = json.loads(result["content"][0]["text"])["checks"]
    assert any(c["name"] == "claude-code" and c["detail"].startswith("installed") for c in checks)


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("doctor", {}, "missing required argument 'workspace'"),
        ("doctor", {"workspace": 3}, "workspace must be a non-empty string"),
        ("doctor", {"workspace": "/no/such/folder/here"}, "is not an existing folder"),
        ("session_status", {"workspace": "."}, None),
        ("handover_brief", "nope", "arguments must be an object"),
    ],
)
def test_bad_tool_calls_are_errors_not_crashes(tmp_path, monkeypatch, tool, arguments, message):
    monkeypatch.chdir(tmp_path)
    result = mcp.call_tool(tool, arguments)
    assert result["isError"] is True
    assert (message or "No PlumbCode sessions") in result["content"][0]["text"]
    assert not (tmp_path / ".plumbcode").exists()  # a read-only tool created nothing


def test_unknown_session_is_an_error(tmp_path: Path):
    ws = _session(tmp_path)
    result = mcp.call_tool("session_status", {"workspace": str(ws), "session": "missing"})
    assert result["isError"] is True and "plumbcode history" in result["content"][0]["text"]


# --- mcp setup ---

@pytest.mark.parametrize("client", ["claude-desktop", "cursor", "gemini"])
def test_setup_writes_a_fresh_file_and_is_idempotent(home, client, capsys):
    assert main(["mcp", "setup", "--client", client]) == 0
    path = mcp.config_file(client)
    assert str(path).startswith(str(home))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"mcpServers": {"plumbcode": {"command": sys.executable, "args": ["-m", "plumbcode", "mcp"]}}}
    assert "Restart" in capsys.readouterr().out
    first = path.read_bytes()
    assert main(["mcp", "setup", "--client", client]) == 0
    assert path.read_bytes() == first
    assert not path.with_name(path.name + ".bak").exists()


def test_setup_merge_keeps_other_servers_and_keys(home):
    path = mcp.config_file("cursor")
    path.parent.mkdir(parents=True)
    original = {"theme": "dark", "mcpServers": {"other": {"command": "x"}, "plumbcode": {"command": "old"}}}
    path.write_text(json.dumps(original), encoding="utf-8")
    assert main(["mcp", "setup", "--client", "cursor"]) == 0
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["theme"] == "dark" and data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["plumbcode"]["command"] == sys.executable
    assert json.loads(path.with_name("mcp.json.bak").read_text(encoding="utf-8")) == original


@pytest.mark.parametrize("text", ["{not json", '{"mcpServers": []}', "[]"])
def test_setup_refuses_a_file_it_cannot_merge(home, text, capsys):
    path = mcp.config_file("gemini")
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    assert main(["mcp", "setup", "--client", "gemini"]) == 2
    assert path.read_text(encoding="utf-8") == text
    err = capsys.readouterr().err
    assert err.startswith("plumbcode: error:") and "Nothing was changed" in err and len(err.splitlines()) == 1


@pytest.mark.parametrize(
    ("client", "start"),
    [("claude-code", "claude mcp add --scope user plumbcode -- "), ("codex", "codex mcp add plumbcode -- "),
     ("opencode", "opencode mcp add plumbcode -- ")],
)
def test_cli_agents_get_a_command_to_run_and_nothing_is_written(home, client, start, capsys):
    assert main(["mcp", "setup", "--client", client]) == 0
    out = capsys.readouterr().out
    assert start in out and out.rstrip().endswith("-m plumbcode mcp") and "python" in out.lower()
    assert not any(home.rglob("*"))


def test_print_and_vscode_write_nothing(home, capsys):
    assert main(["mcp", "setup", "--client", "cursor", "--print"]) == 0
    assert json.loads(capsys.readouterr().out.split(":\n", 1)[1])["mcpServers"]["plumbcode"]["args"][-1] == "mcp"
    assert main(["mcp", "setup", "--client", "vscode"]) == 0
    snippet = json.loads(capsys.readouterr().out.split(":\n", 1)[1])
    assert snippet["servers"]["plumbcode"]["type"] == "stdio"
    assert main(["mcp", "setup"]) == 0
    listing = capsys.readouterr().out
    assert all(client in listing for client in mcp.CLIENTS)
    assert main(["mcp", "setup", "--print"]) == 2
    assert not any(home.rglob("*"))


# --- skill ---

def test_packaged_skill_has_valid_frontmatter():
    text = mcp.SKILL_FILE.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    front, body = text[4:].split("\n---\n", 1)
    fields = dict(line.split(": ", 1) for line in front.splitlines())
    assert fields["name"] == "plumbcode"
    assert len(fields["description"]) > 40 and fields["description"].startswith("Use when")
    assert len(body.strip().splitlines()) <= 80
    for tool in ("doctor", "session_status", "handover_brief"):
        assert f"`{tool}`" in body


def test_skill_install_and_path(home, capsys):
    dest = home / ".claude" / "skills" / "plumbcode" / "SKILL.md"
    assert main(["skill", "install"]) == 0
    assert dest.read_text(encoding="utf-8") == mcp.SKILL_FILE.read_text(encoding="utf-8")
    assert main(["skill", "install"]) == 0
    assert "already up to date" in capsys.readouterr().out
    dest.write_text("old", encoding="utf-8")
    assert main(["skill", "install"]) == 0
    assert dest.with_name("SKILL.md.bak").read_text(encoding="utf-8") == "old"
    capsys.readouterr()
    assert main(["skill", "path"]) == 0
    assert Path(capsys.readouterr().out.strip()) == mcp.SKILL_FILE


def test_help_lists_the_new_commands(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    assert "mcp" in out and "skill" in out and "plumbcode mcp setup" in out
