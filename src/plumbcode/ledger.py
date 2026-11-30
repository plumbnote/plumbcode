"""Local session usage and handover ledger with JSON & Markdown export."""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plumbcode.checkpoint import redact_secrets


def _md_cell(text: str) -> str:
    """Keep free text (e.g. provider error output) from breaking a Markdown table row."""
    return " ".join(str(text).split()).replace("|", "\\|")


@dataclass
class LedgerEntry:
    """One recorded session, provider execution, handover, or hook event."""

    timestamp: str
    session_id: str
    event_type: str  # session_start | provider_run | handover | quota_limit | hook_run | session_complete | session_pause
    provider: str | None = None
    from_provider: str | None = None
    to_provider: str | None = None
    status: str = ""
    reason: str = ""
    cooldown_seconds: int = 0
    duration_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "session_id": self.session_id,
            "event_type": self.event_type,
            "provider": self.provider,
            "from_provider": self.from_provider,
            "to_provider": self.to_provider,
            "status": self.status,
            "reason": self.reason,
            "cooldown_seconds": self.cooldown_seconds,
            "duration_seconds": self.duration_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LedgerEntry:
        return cls(
            timestamp=str(data.get("timestamp", "")),
            session_id=str(data.get("session_id", "")),
            event_type=str(data.get("event_type", "")),
            provider=data.get("provider"),
            from_provider=data.get("from_provider"),
            to_provider=data.get("to_provider"),
            status=str(data.get("status", "")),
            reason=str(data.get("reason", "")),
            cooldown_seconds=int(data.get("cooldown_seconds") or 0),
            duration_seconds=float(data.get("duration_seconds") or 0.0),
        )


class LedgerStore:
    """Append-only JSONL ledger at ``.plumbcode/ledger.jsonl`` with secret redaction."""

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.ledger_path = self.workspace_dir / ".plumbcode" / "ledger.jsonl"

    def append(self, entry: LedgerEntry) -> Path:
        """Append a secret-redacted LedgerEntry to ``.plumbcode/ledger.jsonl``."""
        if not entry.timestamp:
            entry.timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        entry.reason = redact_secrets(entry.reason)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry.to_dict(), ensure_ascii=False)
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return self.ledger_path

    def load_entries(self, session_id: str | None = None) -> list[LedgerEntry]:
        """Load ledger entries, optionally filtered to a single ``session_id``."""
        if not self.ledger_path.exists():
            return []
        entries: list[LedgerEntry] = []
        for raw_line in self.ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                data = json.loads(raw_line)
                if not isinstance(data, dict):
                    continue
                entry = LedgerEntry.from_dict(data)
                if session_id is None or entry.session_id == session_id:
                    entries.append(entry)
            except ValueError:
                continue
        return entries

    def summarize(self, session_id: str | None = None) -> dict[str, Any]:
        """Compute aggregate usage and handover metrics."""
        entries = self.load_entries(session_id=session_id)
        sessions = sorted({e.session_id for e in entries if e.session_id})
        provider_runs: dict[str, int] = {}
        quota_limits: dict[str, int] = {}
        handovers = 0
        total_cooldown = 0
        hook_runs = 0

        for e in entries:
            if e.event_type == "provider_run" and e.provider:
                provider_runs[e.provider] = provider_runs.get(e.provider, 0) + 1
            elif e.event_type == "handover":
                handovers += 1
                total_cooldown += e.cooldown_seconds
                if e.cooldown_seconds > 0 and e.from_provider:
                    quota_limits[e.from_provider] = quota_limits.get(e.from_provider, 0) + 1
            elif e.event_type == "quota_limit" and e.provider:
                quota_limits[e.provider] = quota_limits.get(e.provider, 0) + 1
            elif e.event_type == "hook_run":
                hook_runs += 1

        return {
            "session_filter": session_id,
            "total_events": len(entries),
            "total_sessions": len(sessions),
            "sessions": sessions,
            "handovers": handovers,
            "total_cooldown_seconds": total_cooldown,
            "hook_runs": hook_runs,
            "provider_runs": provider_runs,
            "quota_limits": quota_limits,
            "entries": [e.to_dict() for e in entries],
        }

    def export_json(self, session_id: str | None = None) -> str:
        """Render the ledger summary as formatted JSON."""
        return json.dumps(self.summarize(session_id=session_id), indent=2)

    def export_markdown(self, session_id: str | None = None) -> str:
        """Render the ledger summary as a clean Markdown report."""
        summary = self.summarize(session_id=session_id)
        lines: list[str] = ["# PlumbCode Session & Handover Report", ""]
        if session_id:
            lines.append(f"**Session:** `{session_id}`")
            lines.append("")

        lines += [
            "## Summary",
            "",
            "| Metric | Value |",
            "| --- | --- |",
            f"| Sessions | {summary['total_sessions']} |",
            f"| Total events | {summary['total_events']} |",
            f"| Handovers | {summary['handovers']} |",
            f"| Total cooldown applied | {summary['total_cooldown_seconds']}s |",
            f"| Hook executions | {summary['hook_runs']} |",
            "",
        ]

        providers = sorted(
            set(summary["provider_runs"].keys()) | set(summary["quota_limits"].keys())
        )
        lines += ["## Per-Provider Breakdown", ""]
        if providers:
            lines += [
                "| Provider | Runs | Quota limits |",
                "| --- | --- | --- |",
            ]
            for name in providers:
                lines.append(
                    f"| `{name}` | {summary['provider_runs'].get(name, 0)} | "
                    f"{summary['quota_limits'].get(name, 0)} |"
                )
        else:
            lines.append("_(no provider runs recorded yet)_")
        lines.append("")

        handover_events = [
            e for e in summary["entries"] if e["event_type"] == "handover"
        ]
        lines += ["## Handover History", ""]
        if handover_events:
            lines += [
                "| Timestamp | Session | From | To | Cooldown | Reason |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for ev in handover_events:
                lines.append(
                    f"| {ev['timestamp']} | `{ev['session_id']}` | "
                    f"`{ev['from_provider'] or '-'}` | `{ev['to_provider'] or 'paused'}` | "
                    f"{ev['cooldown_seconds']}s | {_md_cell(ev['reason'])} |"
                )
        else:
            lines.append("_(no handovers recorded yet)_")

        return "\n".join(lines) + "\n"
