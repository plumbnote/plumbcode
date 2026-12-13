"""The PlumbCheck-parity features: reports, guide, MCP resources/prompts, update check,
plugin, MCP Registry metadata and the GitHub Action's comment script."""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import shlex
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from plumbcode import __version__, guide, mcp, updater
from plumbcode.checkpoint import CheckpointStore
from plumbcode.cli import build_parser, main
from plumbcode.ledger import LedgerEntry, LedgerStore
from plumbcode.models import CommandOutcome, ProjectConfig, ProviderConfig

ROOT = Path(__file__).resolve().parents[1]


# --- reports -------------------------------------------------------------------------------------

def _workspace(tmp_path: Path) -> Path:
    """One completed+verified session and one paused session, written through the real stores."""
    ws = tmp_path / "ws"
    ws.mkdir()
    store = CheckpointStore(ws)
    good = store.create("Fix the parser <b>", ["Reproduce", "Fix"], session_id="s1")
    good.status, good.verified = "completed", True
    for step in good.plan:
        step.status = "completed"
    good.command_outcomes.append(CommandOutcome(command="pytest -q", exit_code=0, status="passed", summary="2 passed"))
    store.save(good)
    bad = store.create("Add a flag", ["Do it"], session_id="s2")
    bad.status, bad.pause_reason = "paused", "All providers are cooling down"
    bad.command_outcomes.append(CommandOutcome(command="pytest -q", exit_code=1, status="failed",
                                               summary="1 failed", stderr_tail="AssertionError"))
    store.save(bad)
    LedgerStore(ws).append(LedgerEntry(timestamp="", session_id="s2", event_type="handover",
                                       from_provider="claude-code", to_provider="codex", cooldown_seconds=900,
                                       reason="Usage limit reached"))
    return ws


def test_report_out_writes_all_four_formats(tmp_path, capsys):
    ws = _workspace(tmp_path)
    out = tmp_path / "out"
    assert main(["--workspace", str(ws), "report", "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["junit.xml", "report.html", "report.json", "report.md"]

    data = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert [s["session_id"] for s in data["sessions"]] == ["s1", "s2"]
    assert data["handovers"] == 1 and data["plumbcode_version"] == __version__

    suites = ET.parse(out / "junit.xml").getroot()
    assert (suites.get("tests"), suites.get("failures")) == ("4", "2")
    s2 = suites.find("testsuite[@name='s2']")
    assert "cooling down" in s2.find("testcase/failure").text

    page = (out / "report.html").read_text(encoding="utf-8")
    assert "Fix the parser &lt;b&gt;" in page and "Fix the parser <b>" not in page
    assert 'class="ok">passed' in page and 'class="bad">not passed' in page

    md = (out / "report.md").read_text(encoding="utf-8")
    assert "## Handover History" in md and "| PASS | `s1` |" in md and "| FAIL | `s2` |" in md


def test_report_single_format_and_session_filter(tmp_path, capsys):
    ws = _workspace(tmp_path)
    assert main(["--workspace", str(ws), "report", "--format", "junit", "--session", "s1"]) == 0
    root = ET.fromstring(capsys.readouterr().out.strip())
    assert (root.get("tests"), root.get("failures")) == ("2", "0")
    assert main(["--workspace", str(ws), "report", "--format", "html", "--output", str(tmp_path / "r.html")]) == 0
    assert (tmp_path / "r.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_report_out_conflicts_with_format(tmp_path, capsys):
    assert main(["--workspace", str(tmp_path), "report", "--out", "x", "--format", "json"]) == 2
    assert "--out" in capsys.readouterr().err


def test_report_never_creates_state(tmp_path, capsys):
    assert main(["--workspace", str(tmp_path), "report", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["sessions"] == []
    assert not (tmp_path / ".plumbcode").exists()


# --- guide ---------------------------------------------------------------------------------------

def test_every_guide_command_is_a_real_command():
    parser = build_parser()
    commands = [cmd for _, _, steps in guide.TOPICS.values() for _, cmd in steps if cmd]
    assert len(commands) > 20
    for command in commands:
        argv = shlex.split(command)
        assert argv[0] == "plumbcode", command
        parser.parse_args(argv[1:])  # SystemExit (a failed test) on any unknown command or flag


def test_guide_list_print_and_step_through(capsys):
    assert main(["guide"]) == 0
    assert "first-run" in capsys.readouterr().out
    assert main(["guide", "setup", "--print"]) == 0
    assert "$ plumbcode doctor" in capsys.readouterr().out

    class Tty(io.StringIO):
        def isatty(self):
            return True

    out = io.StringIO()
    assert guide.run("session", stdin=Tty("\nq\n"), stdout=out) == 0
    text = out.getvalue()
    assert "Step 1/7" in text and "Step 2/7" in text and "Step 3/7" not in text  # stopped at q


def test_guide_unknown_topic_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["guide", "nope"])
    assert exc.value.code == 2
    assert guide.run("nope") == 2


# --- MCP resources, prompts, get_reference ------------------------------------------------------

def _rpc(*messages: dict) -> list[dict]:
    stdin = "".join(json.dumps(m) + "\n" for m in messages)
    proc = subprocess.run([sys.executable, "-m", "plumbcode", "mcp"], input=stdin.encode(), capture_output=True,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line) for line in proc.stdout.decode().splitlines()]


def test_mcp_resources_prompts_and_reference_over_stdio():
    init, res, read, bad, prompts, prompt, ref_list, ref, tools = _rpc(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "plumbcode://schema/config"}},
        {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "plumbcode://nope"}},
        {"jsonrpc": "2.0", "id": 5, "method": "prompts/list"},
        {"jsonrpc": "2.0", "id": 6, "method": "prompts/get",
         "params": {"name": "review_handover", "arguments": {"workspace": "/w", "session": "s1"}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_reference", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
         "params": {"name": "get_reference", "arguments": {"topic": "guide/local"}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/list"},
    )
    result = init["result"]
    assert result["capabilities"] == {"tools": {}, "resources": {}, "prompts": {}}
    assert "read-only" in result["instructions"]
    uris = {r["uri"] for r in res["result"]["resources"]}
    assert {"plumbcode://docs/cli", "plumbcode://guide/setup", "plumbcode://examples/config-local-only"} <= uris
    assert json.loads(read["result"]["contents"][0]["text"])["title"].startswith("PlumbCode project config")
    assert bad["error"]["code"] == -32002
    assert {p["name"] for p in prompts["result"]["prompts"]} == {"check_setup", "review_handover", "continue_session"}
    assert "workspace /w and session s1" in prompt["result"]["messages"][0]["content"]["text"]
    assert "guide/setup" in ref_list["result"]["content"][0]["text"]
    assert ref["result"]["isError"] is False and "plumbcode init --local-only" in ref["result"]["content"][0]["text"]
    assert "get_reference" in {t["name"] for t in tools["result"]["tools"]}


def test_every_resource_reads_and_examples_are_valid_configs():
    for uri in mcp._resources():
        assert mcp.read_resource(uri), uri
    cli = mcp.read_resource("plumbcode://docs/cli")
    assert "## plumbcode report" in cli and "Exit codes" in cli
    for name in ("config-default", "config-local-only"):
        config = ProjectConfig.from_dict(json.loads(mcp.read_resource(f"plumbcode://examples/{name}")))
        assert config.provider_order
    assert mcp.call_tool("get_reference", {"topic": "nope"})["isError"] is True


def test_prompt_argument_errors():
    with pytest.raises(mcp.ToolError):
        mcp.get_prompt("check_setup", {})
    reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "prompts/get", "params": {"name": "nope"}})
    assert reply["error"]["code"] == -32602


def test_config_schema_matches_the_dataclasses():
    schema = json.loads(mcp.SCHEMA_FILE.read_text(encoding="utf-8"))
    assert set(schema["properties"]) == {f.name for f in dataclasses.fields(ProjectConfig)}
    provider = schema["properties"]["providers"]["additionalProperties"]["properties"]
    assert set(provider) == {f.name for f in dataclasses.fields(ProviderConfig)}
    assert set(ProjectConfig.default().to_dict()) <= set(schema["properties"])


# --- update check --------------------------------------------------------------------------------

@pytest.fixture
def check_on(monkeypatch, tmp_path):
    monkeypatch.delenv("PLUMBCODE_NO_UPDATE_CHECK", raising=False)
    monkeypatch.setenv("PLUMBNOTE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(updater, "fetch_latest", lambda timeout=5.0: pytest.fail("network used"))


def test_version_compare():
    assert updater.is_newer("v1.3.0", "1.2.0") and not updater.is_newer("v1.2.0", "1.2.0")
    assert not updater.is_newer(None, "1.2.0") and not updater.is_newer("garbage", "1.2.0")


def test_update_check_can_be_turned_off(check_on, monkeypatch, capsys):
    assert updater.enabled()
    assert main(["update-check", "--off"]) == 0
    assert not updater.enabled()
    main(["update-check", "--status"])
    assert "check: off" in capsys.readouterr().out
    assert main(["update-check", "--on"]) == 0 and updater.enabled()
    monkeypatch.setenv("PLUMBCODE_NO_UPDATE_CHECK", "1")
    assert not updater.enabled()


def test_check_now_caches_and_notices(check_on, capsys):
    record = updater.check_now(fetch=lambda: "v99.0.0")
    assert record["latest"] == "v99.0.0" and updater.cache_path().exists()
    assert "99.0.0 is available" in updater.cached_notice()
    updater.check_now(fetch=lambda: f"v{__version__}")
    assert updater.cached_notice() is None


def test_background_check_never_blocks_and_skips_fresh_cache(check_on):
    import threading

    gate = threading.Event()
    thread = updater.start_background_check(fetch=lambda: gate.wait(5) and "v99.0.0")
    assert thread is not None and thread.daemon and thread.is_alive()  # returned while the fetch still waits
    gate.set()
    thread.join(5)
    assert updater.start_background_check(fetch=lambda: pytest.fail("fresh cache refetched")) is None


def test_corrupt_cache_never_breaks_startup(check_on):
    updater.cache_path().parent.mkdir(parents=True)
    updater.cache_path().write_text('{"checked_at": "garbage", "latest": 5}', encoding="utf-8")
    assert updater.cached_notice() is None
    updater.start_background_check(fetch=lambda: None).join(5)  # stale-looking cache: refreshed, no crash
    assert updater.status_text().startswith("Automatic update check: on")


def test_background_check_swallows_errors(check_on):
    def boom():
        raise updater.UpdateError("offline")

    updater.start_background_check(fetch=boom).join(5)  # no exception escapes the thread


def test_auto_check_only_for_interactive_non_ci_runs(check_on, monkeypatch):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert updater.should_auto_check("status")
    assert not updater.should_auto_check("mcp")
    monkeypatch.setenv("CI", "true")
    assert not updater.should_auto_check("status")


def test_fetch_latest_sends_only_the_request(monkeypatch):
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def open(self, request, timeout):
            seen["url"], seen["headers"], seen["data"] = request.full_url, dict(request.header_items()), request.data
            return Resp(b'{"tag_name": "v1.9.0"}')

    monkeypatch.setattr(updater.urllib.request, "build_opener", lambda *handlers: Opener())
    assert updater.fetch_latest() == "v1.9.0"
    assert seen["url"] == "https://api.github.com/repos/plumbnote/plumbcode/releases/latest"
    assert seen["data"] is None and seen["headers"]["User-agent"] == "plumbcode"


def test_redirect_off_github_api_is_refused():
    handler = updater._SameHostRedirect()
    with pytest.raises(updater.UpdateError):
        handler.redirect_request(None, None, 302, "", {}, "https://evil.example/x")


# --- plugin, registry metadata, Action ------------------------------------------------------------

def test_plugin_skill_is_the_packaged_skill():
    plugin = (ROOT / "plugins/plumbcode/skills/plumbcode/SKILL.md").read_text(encoding="utf-8")
    assert plugin == mcp.SKILL_FILE.read_text(encoding="utf-8")
    manifest = json.loads((ROOT / "plugins/plumbcode/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
    servers = json.loads((ROOT / "plugins/plumbcode/mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert manifest["mcpServers"] == "./mcp.json" and servers["plumbcode"]["args"] == ["mcp"]
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    assert (ROOT / market["plugins"][0]["source"] / ".claude-plugin" / "plugin.json").exists()


def test_registry_metadata_matches_the_package():
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert server["name"] == "io.github.plumbnote/plumbcode"
    assert server["version"] == server["packages"][0]["version"] == __version__
    assert server["packages"][0]["registryType"] == "pypi"
    assert f"mcp-name: {server['name']}" in (ROOT / "README.md").read_text(encoding="utf-8")
    for path in ("plugins/plumbcode/plugin.json", "plugins/plumbcode/.claude-plugin/plugin.json"):
        assert json.loads((ROOT / path).read_text(encoding="utf-8"))["version"] == __version__


def _action_comment():
    spec = importlib.util.spec_from_file_location("action_comment", ROOT / "scripts" / "action_comment.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_action_comment_posts_then_updates():
    module = _action_comment()
    comments: list[dict] = []
    calls = []

    def request(method, url, token, body=None):
        calls.append(method)
        if method == "GET":
            return 200, comments
        if method == "POST":
            comments.append({"id": 7, "body": body["body"]})
            return 201, comments[-1]
        comments[0]["body"] = body["body"]
        return 200, comments[0]

    assert module.upsert_comment("t", "o/r", 3, "first", request=request) == {"ok": True, "status": 201, "updated": False}
    assert module.upsert_comment("t", "o/r", 3, "second", request=request)["updated"] is True
    assert calls == ["GET", "POST", "GET", "PATCH"] and comments[0]["body"].endswith("second")
    assert module.upsert_comment("t", "o/r", 3, "x", request=lambda *a, **k: (403, None))["ok"] is False


def test_action_comment_skips_non_pull_requests(tmp_path, monkeypatch, capsys):
    event = tmp_path / "event.json"
    event.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    assert _action_comment().main([str(tmp_path / "report.md")]) == 0
    assert "not a pull request" in capsys.readouterr().out
