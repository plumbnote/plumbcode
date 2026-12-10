"""Terminal rendering for the PlumbCode CLI (standard library only)."""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone

from plumbcode.models import Checkpoint

_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_CYAN = "\033[36m"

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")

# Decorative glyphs and their ASCII stand-ins for legacy console encodings.
_ASCII_GLYPHS = {
    "│": "|",
    "─": "-",
    "┼": "+",
    "├": "|",
    "└": "`",
    "►": ">",
    "→": "->",
    "✓": "+",
    "✗": "x",
    "○": "o",
    "●": "*",
    "█": "#",
    "░": ".",
    "·": ".",
    "—": "-",
    "▶": ">",
    "↻": "~",
}

_BADGE_TONES = {
    "READY": _GREEN,
    "ENABLED": _DIM,
    "ACTIVE": _GREEN,
    "COMPLETED": _GREEN,
    "COMPLETED (UNVERIFIED)": _YELLOW,
    "PASSED": _GREEN,
    "COOLDOWN": _YELLOW,
    "PAUSED": _YELLOW,
    "INTERRUPTED": _YELLOW,
    "UNAVAILABLE": _RED,
    "FAILED": _RED,
    "ERROR": _RED,
    "DISABLED": _DIM,
}


def supports_color(no_color: bool = False) -> bool:
    """Return whether ANSI styling should be applied to stdout."""
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM") == "dumb":
        return False
    try:
        if not sys.stdout.isatty():
            return False
    except (AttributeError, ValueError):
        return False
    return _enable_windows_ansi()


def _enable_windows_ansi() -> bool:
    """Turn on ANSI processing in the Windows console; True when usable."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # Not a classic console (e.g. mintty); the terminal handles ANSI.
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError):
        return False


def _finalize(lines: list[str]) -> str:
    """Join lines, downgrading glyphs that stdout cannot encode."""
    text = "\n".join(lines)
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        "".join(_ASCII_GLYPHS).encode(encoding)
    except (UnicodeEncodeError, LookupError):
        for glyph, replacement in _ASCII_GLYPHS.items():
            text = text.replace(glyph, replacement)
    return text


_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?")
_CONTROL_KEEP_LINES_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_multiline(text: str) -> str:
    """Strip terminal escape/control sequences (ANSI, OSC titles/links/clipboard) but keep newlines and tabs."""
    text = _OSC_RE.sub("", _ANSI_RE.sub("", text))
    return _CONTROL_KEEP_LINES_RE.sub("", text)


def _clean(value: object, limit: int | None = None) -> str:
    """Flatten untrusted text to one line with no terminal control sequences."""
    text = _ANSI_RE.sub("", str(value))
    text = _CONTROL_RE.sub(" ", text).strip()
    if limit is not None and len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def _style(text: str, *codes: str, use_color: bool) -> str:
    if not use_color or not codes:
        return text
    return "".join(codes) + text + _RESET


def _badge(label: str, use_color: bool) -> str:
    text = _clean(label or "unknown").upper()
    return _style(f"[{text}]", _BADGE_TONES.get(text, _CYAN), _BOLD, use_color=use_color)


def _visible_len(text: str) -> int:
    return len(_ANSI_RE.sub("", text))


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _visible_len(text))


def render_table(
    headers: list[str],
    rows: list[list[str]],
    title: str | None = None,
    use_color: bool = False,
) -> str:
    """Render an aligned table; ANSI codes in cells do not affect alignment."""
    if not headers:
        return title or ""

    def cell_text(cell: str) -> str:
        text = str(cell)
        if not use_color:
            text = _ANSI_RE.sub("", text)
        return text.replace("\r", " ").replace("\n", " ")

    body = [
        [cell_text(row[i]) if i < len(row) else "" for i in range(len(headers))]
        for row in rows
    ]
    widths = [
        max([_visible_len(header)] + [_visible_len(row[i]) for row in body])
        for i, header in enumerate(headers)
    ]

    def join(cells: list[str]) -> str:
        return " │ ".join(_pad(c, widths[i]) for i, c in enumerate(cells)).rstrip()

    lines: list[str] = []
    if title:
        lines.append(_style(title, _BOLD, _CYAN, use_color=use_color))
    lines.append(join([_style(h, _BOLD, use_color=use_color) for h in headers]))
    lines.append("─┼─".join("─" * width for width in widths))
    lines.extend(join(row) for row in body)
    if not body:
        lines.append(_style("(no rows)", _DIM, use_color=use_color))
    return _finalize(lines)


def _format_duration(seconds: int) -> str:
    minutes, secs = divmod(max(0, seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _provider_status(row: dict, local_only: bool) -> str:
    if not row.get("enabled", True) or (local_only and not row.get("is_local")):
        return "DISABLED"
    if row.get("is_cooling_down"):
        return "COOLDOWN"
    if not row.get("is_available", True):
        return "UNAVAILABLE"
    # Not probed (`providers` without --check): enabled is all we know, so do not claim READY.
    return "ENABLED" if row.get("checked") is False else "READY"


def render_providers_table(
    statuses: list[dict],
    local_only: bool = False,
    use_color: bool = False,
) -> str:
    """Render provider routing status in fallback order."""
    title = "PlumbCode providers"
    if local_only:
        title += " (local-only: cloud providers are blocked)"

    rows: list[list[str]] = []
    for order, row in enumerate(statuses, start=1):
        cooldown = "—"
        if row.get("is_cooling_down"):
            cooldown = _format_duration(int(row.get("seconds_until_available") or 0))
        rows.append(
            [
                str(order),
                _clean(row.get("name") or row.get("display_name") or "?"),
                "Local" if row.get("is_local") else "Cloud",
                _badge(_provider_status(row, local_only), use_color),
                cooldown,
                _clean(", ".join(row.get("capabilities") or [])),
            ]
        )

    return render_table(
        ["Order", "Provider", "Type", "Status", "Cooldown", "Capabilities"],
        rows,
        title=title,
        use_color=use_color,
    )


def _progress_bar(completed: int, total: int, use_color: bool, width: int = 24) -> str:
    if total <= 0:
        return f"{'·' * width} no plan steps"
    filled = width * completed // total
    bar = "█" * filled + "░" * (width - filled)
    tone = _GREEN if completed == total else _CYAN
    return f"{_style(bar, tone, use_color=use_color)} {completed}/{total}"


def render_status_panel(checkpoint: Checkpoint, use_color: bool = False) -> str:
    """Structured session summary for ``plumbcode status``."""

    def heading(text: str) -> str:
        return _style(text, _BOLD, _CYAN, use_color=use_color)

    lines = [
        heading("Session"),
        f"  ID:        {_clean(checkpoint.session_id)}",
        f"  Status:    {_badge(checkpoint.display_status, use_color)}",
        f"  Provider:  {_clean(checkpoint.active_provider or '(none)')}",
        f"  Handovers: {len(checkpoint.handover_history)}",
    ]
    if checkpoint.pause_reason:
        lines.append(f"  Reason:    {_clean(checkpoint.pause_reason, 160)}")

    lines += ["", heading("Goal"), f"  {_clean(checkpoint.goal)}"]

    total = len(checkpoint.plan)
    completed = sum(1 for step in checkpoint.plan if step.status == "completed")
    lines += ["", heading("Plan"), f"  {_progress_bar(completed, total, use_color)}"]
    marks = {"completed": "✓", "failed": "✗"}
    for step in checkpoint.plan:
        lines.append(
            f"  {marks.get(step.status, '○')} [{_clean(step.id)}] "
            f"{_clean(step.description)} ({_clean(step.status)})"
        )

    snapshot = checkpoint.workspace
    changed = set(snapshot.changed_files) | set(snapshot.untracked_files)
    lines += [
        "",
        heading("Workspace"),
        f"  Branch:        {_clean(snapshot.branch or '(unknown)')}",
        f"  Changed files: {len(changed)}",
        "",
        heading("Next action"),
        f"  {_clean(checkpoint.next_action or '(none)')}",
    ]
    return _finalize(lines)


def _parse_time(timestamp: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _short_time(timestamp: str) -> str:
    parsed = _parse_time(timestamp)
    if parsed is None:
        return _clean(timestamp, 19) or "—"
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _short_command(command: str) -> str:
    """Show `python.exe -m unittest` instead of a long absolute interpreter path."""
    match = re.match(r""""([^"]+)"|'([^']+)'|(\S+)""", command)
    if not match:
        return command
    first = next(group for group in match.groups() if group)
    if "/" not in first and "\\" not in first:
        return command
    return first.replace("\\", "/").rsplit("/", 1)[-1] + command[match.end():]


def render_handover_timeline(checkpoint: Checkpoint, use_color: bool = False) -> str:
    """Chronological view of handovers and command evidence for one session."""
    history = checkpoint.handover_history
    initial = history[0].from_provider if history else checkpoint.active_provider

    lines = [
        _style("Handover timeline", _BOLD, _CYAN, use_color=use_color),
        f"Session {_clean(checkpoint.session_id)}",
        f"Goal: {_clean(checkpoint.goal, 100)}",
        "",
        "  ● Start ─► "
        + _style(_clean(initial or "(none)"), _BOLD, use_color=use_color),
    ]

    # (timestamp, rendered lines); entries without a readable time sort last.
    latest = datetime.max.replace(tzinfo=timezone.utc)
    entries: list[tuple[datetime, list[str]]] = []

    for outcome in checkpoint.command_outcomes:
        rendered = [
            f"  ├─ [{_short_time(outcome.timestamp)}] "
            f"{_badge(outcome.status, use_color)} {_clean(_short_command(outcome.command), 72)}"
        ]
        if outcome.summary:
            rendered.append(f"  │    {_clean(outcome.summary, 160)}")
        entries.append((_parse_time(outcome.timestamp) or latest, rendered))

    for event in history:
        arrow = (
            f"{_clean(event.from_provider or '(none)')} → "
            f"{_clean(event.to_provider or 'paused')}"
        )
        rendered = [
            f"  ├─ [{_short_time(event.timestamp)}] Handover "
            + _style(arrow, _YELLOW, _BOLD, use_color=use_color),
            f"  │    Reason: {_clean(event.reason or 'handover', 160)}",
        ]
        if event.cooldown_seconds:
            rendered.append(
                f"  │    Cooldown: {_format_duration(event.cooldown_seconds)}"
            )
        entries.append((_parse_time(event.timestamp) or latest, rendered))

    for _, rendered in sorted(entries, key=lambda entry: entry[0]):
        lines.extend(rendered)

    lines.append(
        f"  └─ Current: {_badge(checkpoint.display_status, use_color)} "
        f"@ {_clean(checkpoint.active_provider or '(none)')}"
    )
    if checkpoint.pause_reason:
        lines.append(f"       Reason: {_clean(checkpoint.pause_reason, 160)}")
    if checkpoint.next_action and checkpoint.status != "completed":
        lines.append(f"       Next:   {_clean(checkpoint.next_action, 160)}")
    return _finalize(lines)


def render_streaming_event(event: dict, use_color: bool = False) -> str:
    """Format one live streaming progress line for ``plumbcode run`` / ``resume --run``."""
    kind = event.get("event")
    if kind == "provider_start":
        provider = _clean(str(event.get("provider") or "(none)"))
        step = _clean(str(event.get("step") or ""), 80)
        suffix = f" — {step}" if step else ""
        return _finalize(
            [
                f"▶ {_style(provider, _BOLD, _CYAN, use_color=use_color)} running{suffix}"
            ]
        )
    if kind == "handover":
        src = _clean(str(event.get("from") or "(none)"))
        dst = _clean(str(event.get("to") or "paused"))
        reason = _clean(str(event.get("reason") or "handover"), 140)
        arrow = _style(f"{src} → {dst}", _YELLOW, _BOLD, use_color=use_color)
        return _finalize([f"↻ Handover {arrow}: {reason}"])

    provider = _clean(str(event.get("provider") or "(none)"))
    status = str(event.get("status") or "unknown")
    summary = _clean(str(event.get("summary") or ""), 140)
    badge = _badge(status, use_color)
    suffix = f" — {summary}" if summary else ""
    return _finalize([f"● {provider} {badge}{suffix}"])


def render_handover_replay(checkpoint: Checkpoint, use_color: bool = False) -> str:
    """Render a full interactive handover replay summary for ``plumbcode resume --replay``."""
    def heading(text: str) -> str:
        return _style(text, _BOLD, _CYAN, use_color=use_color)

    lines = [
        heading("Handover replay"),
        f"Session:  {_clean(checkpoint.session_id)}",
        f"Goal:     {_clean(checkpoint.goal, 120)}",
        f"Status:   {_badge(checkpoint.display_status, use_color)}",
        f"Provider: {_clean(checkpoint.active_provider or '(none)')}",
        "",
        render_handover_timeline(checkpoint, use_color=use_color),
    ]

    if checkpoint.workspace.diff_stat:
        lines += ["", heading("Workspace diff stat"), f"  {_clean(checkpoint.workspace.diff_stat, 200)}"]

    if checkpoint.decisions:
        lines += ["", heading("Recorded decisions")]
        for decision in checkpoint.decisions:
            lines.append(f"  - {_clean(decision, 160)}")

    interrupted = [
        o for o in checkpoint.command_outcomes if o.status in ("interrupted", "unknown")
    ]
    if interrupted:
        lines += [
            "",
            _style("Verification required before retrying:", _YELLOW, _BOLD, use_color=use_color),
        ]
        for outcome in interrupted:
            lines.append(f"  ! {_clean(outcome.command, 100)} ({_clean(outcome.status)})")

    if checkpoint.next_action:
        lines += ["", heading("Next action"), f"  {_clean(checkpoint.next_action, 180)}"]

    return _finalize(lines)
