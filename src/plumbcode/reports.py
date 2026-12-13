"""`plumbcode report`: the session ledger plus each session's outcome as text, JSON, Markdown,
HTML or JUnit XML. Read-only: nothing under `.plumbcode/` is created or changed."""

from __future__ import annotations

import html
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from plumbcode import __version__
from plumbcode.checkpoint import CheckpointStore
from plumbcode.ledger import LedgerStore, _md_cell

FORMATS = ("text", "json", "markdown", "html", "junit")
# `report --out DIR` writes one file per format (the same names as PlumbCheck's reports).
OUT_FILES = {"json": "report.json", "markdown": "report.md", "html": "report.html", "junit": "junit.xml"}


def _sessions(workspace: Path, session_id: str | None) -> list[dict]:
    if not (workspace / ".plumbcode" / "checkpoints").is_dir():  # CheckpointStore() would create it
        return []
    rows = []
    for cp in sorted(CheckpointStore(workspace).list_sessions(), key=lambda c: c.created_at):
        if session_id and cp.session_id != session_id:
            continue
        rows.append({
            "session_id": cp.session_id,
            "goal": cp.goal,
            "status": cp.display_status,
            "verified": cp.verified,
            "active_provider": cp.active_provider,
            "pause_reason": cp.pause_reason,
            "plan_completed": sum(1 for s in cp.plan if s.status == "completed"),
            "plan_total": len(cp.plan),
            "handovers": len(cp.handover_history),
            "providers": [e.to_provider for e in cp.handover_history if e.to_provider],
            "commands": [c.to_dict() for c in cp.command_outcomes],
            "created_at": cp.created_at,
            "updated_at": cp.updated_at,
        })
    return rows


def build(workspace: Path, session_id: str | None = None) -> dict:
    """The whole report as one JSON-ready dict: the ledger summary plus `sessions`."""
    data = LedgerStore(workspace).summarize(session_id=session_id)
    data["sessions"] = _sessions(workspace, session_id)
    data["plumbcode_version"] = __version__
    return data


def passed(session: dict) -> bool:
    return session["status"] == "completed" and session["verified"]


def render(data: dict, fmt: str) -> str:
    return {"text": _text, "json": _json, "markdown": _markdown, "html": _html, "junit": _junit}[fmt](data)


def _json(data: dict) -> str:
    return json.dumps(data, indent=2)


def _text(data: dict) -> str:
    lines = [
        f"PlumbCode usage & handover report ({data['total_sessions']} session(s), {data['total_events']} event(s))",
        f"  Handovers:       {data['handovers']}",
        f"  Total cooldown:  {data['total_cooldown_seconds']}s",
        f"  Hook runs:       {data['hook_runs']}",
    ]
    if data["provider_runs"]:
        lines.append("  Provider runs:   " + ", ".join(f"{k}={v}" for k, v in sorted(data["provider_runs"].items())))
    if data["quota_limits"]:
        lines.append("  Quota limits:    " + ", ".join(f"{k}={v}" for k, v in sorted(data["quota_limits"].items())))
    return "\n".join(lines)


def _markdown(data: dict) -> str:
    # The ledger part is the long-standing `--format markdown` output; sessions are appended.
    ledger = LedgerStore.render_markdown(data)
    lines = ["", "## Sessions", ""]
    if data["sessions"]:
        lines += ["| Result | Session | Status | Plan | Handovers | Goal |", "| --- | --- | --- | --- | --- | --- |"]
        for s in data["sessions"]:
            mark = "PASS" if passed(s) else "FAIL"
            lines.append(
                f"| {mark} | `{s['session_id']}` | {s['status']} | {s['plan_completed']}/{s['plan_total']} | "
                f"{s['handovers']} | {_md_cell(s['goal'])} |"
            )
    else:
        lines.append("_(no sessions in this workspace)_")
    return ledger + "\n".join(lines) + "\n"


# PlumbNote design tokens (plumbnote-common DESIGN.md): light by default, dark when the reader's
# system is dark. PlumbCode's accent marks only links; results use soft tints, never the accent.
_CSS = """:root{--bg:#f6f7f9;--surface:#ffffff;--text:#15171c;--muted:#646974;--border:#d3d6dc;--accent:#4f46e5;
--ok:#177340;--ok-soft:#e5f4ea;--bad:#c4302b;--bad-soft:#fdeceb;--code:#f3f4f6}
@media (prefers-color-scheme:dark){:root{--bg:#0e0f12;--surface:#17181d;--text:#ecedf0;--muted:#8d919b;
--border:#2f323a;--accent:#a5b4fc;--ok:#4cc38a;--ok-soft:#14271e;--bad:#f2766b;--bad-soft:#2e1a19;--code:#0b0c0f}}
body{font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:1040px;margin:0 auto;padding:2rem 1rem;
background:var(--bg);color:var(--text)}
h1{font-size:1.5rem;font-weight:600;margin:0 0 1.5rem}h2{font-size:1.05rem;font-weight:600;margin:2rem 0 .5rem}
table{border-collapse:collapse;width:100%;background:var(--surface);border:1px solid var(--border);border-radius:8px}
th,td{border-bottom:1px solid var(--border);padding:.45rem .65rem;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:.85rem}tr:last-child td{border-bottom:0}
.ok,.bad{display:inline-block;padding:.05rem .5rem;border-radius:999px;font-size:.85rem;font-weight:600;white-space:nowrap}
.ok{color:var(--ok);background:var(--ok-soft)}.bad{color:var(--bad);background:var(--bad-soft)}
code{font:.88em "Cascadia Mono",Consolas,Menlo,monospace;background:var(--code);padding:.05rem .3rem;border-radius:4px}
a{color:var(--accent)}footer{color:var(--muted);font-size:.85rem;margin-top:2rem}"""


def _html(data: dict) -> str:
    e = html.escape

    def table(head: list[str], rows: list[list[str]]) -> str:
        if not rows:
            return "<p><em>none</em></p>"
        th = "".join(f"<th>{e(h)}</th>" for h in head)
        body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
        return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"

    sessions = [
        [
            '<span class="ok">Passed</span>' if passed(s) else '<span class="bad">Not passed</span>',
            f"<code>{e(s['session_id'])}</code>", e(s["status"]), f"{s['plan_completed']}/{s['plan_total']}",
            str(s["handovers"]), e(s["goal"]), e(s["pause_reason"] or ""),
        ]
        for s in data["sessions"]
    ]
    commands = [
        [f"<code>{e(s['session_id'])}</code>", f"<code>{e(c['command'])}</code>", e(str(c["exit_code"])),
         e(c["status"]), e(c["summary"])]
        for s in data["sessions"] for c in s["commands"]
    ]
    handovers = [
        [e(x["timestamp"]), f"<code>{e(x['session_id'])}</code>", e(x["from_provider"] or "-"),
         e(x["to_provider"] or "paused"), f"{x['cooldown_seconds']}s", e(x["reason"])]
        for x in data["entries"] if x["event_type"] == "handover"
    ]
    runs = [[e(k), str(v), str(data["quota_limits"].get(k, 0))] for k, v in sorted(data["provider_runs"].items())]
    summary = [
        ["Sessions", str(data["total_sessions"])], ["Events", str(data["total_events"])],
        ["Handovers", str(data["handovers"])], ["Total cooldown", f"{data['total_cooldown_seconds']}s"],
        ["Hook runs", str(data["hook_runs"])],
    ]
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>PlumbCode report</title><style>{_CSS}</style></head><body>"
        "<h1>PlumbCode session &amp; handover report</h1>"
        f"<h2>Summary</h2>{table(['Metric', 'Value'], summary)}"
        f"<h2>Sessions</h2>{table(['Result', 'Session', 'Status', 'Plan', 'Handovers', 'Goal', 'Pause reason'], sessions)}"
        f"<h2>Test evidence</h2>{table(['Session', 'Command', 'Exit', 'Status', 'Summary'], commands)}"
        f"<h2>Provider runs</h2>{table(['Provider', 'Runs', 'Quota limits'], runs)}"
        f"<h2>Handovers</h2>{table(['Time', 'Session', 'From', 'To', 'Cooldown', 'Reason'], handovers)}"
        f"<footer>Generated by PlumbCode {e(data['plumbcode_version'])}. "
        "Passed = completed and confirmed by the verify command.</footer></body></html>\n"
    )


def _junit(data: dict) -> str:
    """One <testsuite> per session: a `session` case (passed = completed and verified) plus one
    case per recorded command (failed/interrupted = failure)."""
    root = ET.Element("testsuites", name="plumbcode")
    total = failures = 0
    for s in data["sessions"]:
        suite = ET.SubElement(root, "testsuite", name=s["session_id"], timestamp=s["created_at"])
        cases = 0
        fails = 0
        case = ET.SubElement(suite, "testcase", classname=s["session_id"], name=f"session: {s['goal']}")
        cases += 1
        if not passed(s):
            fails += 1
            ET.SubElement(case, "failure", message=f"status {s['status']}", type=s["status"]).text = (
                s["pause_reason"] or f"Session is {s['status']}, plan {s['plan_completed']}/{s['plan_total']}"
            )
        for i, c in enumerate(s["commands"]):
            case = ET.SubElement(suite, "testcase", classname=s["session_id"], name=f"command {i + 1}: {c['command']}")
            cases += 1
            if c["status"] in ("failed", "interrupted"):
                fails += 1
                ET.SubElement(case, "failure", message=c["summary"] or c["status"], type=c["status"]).text = (
                    c.get("stderr_tail") or c.get("stdout_tail") or ""
                )
        suite.set("tests", str(cases))
        suite.set("failures", str(fails))
        total, failures = total + cases, failures + fails
    root.set("tests", str(total))
    root.set("failures", str(failures))
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def write_all(data: dict, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for fmt, name in OUT_FILES.items():
        path = out_dir / name
        path.write_text(render(data, fmt), encoding="utf-8")
        paths.append(path)
    return paths
