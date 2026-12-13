"""Terminal rendering for the PlumbCode CLI (standard library only)."""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone

from plumbcode.models import Checkpoint

_RESET = "\033[0m"
_BOLD = "\033[1m"

# PlumbNote design tokens: plumbnote-common DESIGN.md / design.py (branch feat/design-system).
# Copied, not imported: plumbnote-common is not on PyPI and PlumbCode has no runtime dependencies.
# tests/test_look.py checks these against the values documented in docs/UI_AUDIT.md.
TOKENS = {
    "dark": {
        "accent": "#a5b4fc", "text_primary": "#ecedf0", "text_secondary": "#b6b9c1", "text_muted": "#8d919b",
        "success": "#4cc38a", "success_soft": "#14271e", "warning": "#e3b341", "warning_soft": "#2b2413",
        "danger": "#f2766b", "danger_soft": "#2e1a19", "neutral": "#9a9ea8", "neutral_soft": "#23252c",
        "bg_window": "#0e0f12", "bg_sidebar": "#121317", "bg_surface": "#17181d", "border_default": "#2f323a",
    },
    "light": {
        "accent": "#4f46e5", "text_primary": "#15171c", "text_secondary": "#41454e", "text_muted": "#646974",
        "success": "#177340", "success_soft": "#e5f4ea", "warning": "#8a5a00", "warning_soft": "#fdf3d8",
        "danger": "#c4302b", "danger_soft": "#fdeceb", "neutral": "#525862", "neutral_soft": "#eceef1",
        "bg_window": "#f6f7f9", "bg_sidebar": "#eff1f4", "bg_surface": "#ffffff", "border_default": "#d3d6dc",
    },
}
# Terminals without 24-bit colour get the nearest of the 16 standard colours, and no tints.
_BASIC = {
    "accent": "94", "text_primary": "39", "text_secondary": "39", "text_muted": "90",
    "success": "32", "warning": "33", "danger": "31", "neutral": "90",
}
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

# Status word -> tone. The accent never marks a status (DESIGN.md: accent = next action, place, focus).
_BADGE_TONES = {
    "READY": "success", "ACTIVE": "success", "COMPLETED": "success", "PASSED": "success", "OK": "success",
    "UNVERIFIED": "warning", "COOLDOWN": "warning", "PAUSED": "warning", "INTERRUPTED": "warning",
    "WARN": "warning",
    "UNAVAILABLE": "danger", "FAILED": "danger", "ERROR": "danger",
    "ENABLED": "neutral", "DISABLED": "neutral",
}


def theme() -> str:
    """"light" when the terminal says its background is light (COLORFGBG), else "dark"."""
    background = os.environ.get("COLORFGBG", "").rsplit(";", 1)[-1]
    return "light" if background in ("7", "15") else "dark"


def truecolor() -> bool:
    """Whether the terminal takes 24-bit colour (most modern ones say so in the environment)."""
    return (
        os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
        or bool(os.environ.get("WT_SESSION"))
        or os.environ.get("TERM_PROGRAM") in ("vscode", "iTerm.app", "WezTerm", "ghostty")
    )


def _rgb(hex_color: str) -> str:
    return ";".join(str(int(hex_color[i:i + 2], 16)) for i in (1, 3, 5))


def _sgr(role: str) -> str:
    """The escape sequence for a token role ("accent", "success", "warning_soft" ...) or "bold"."""
    if role == "bold":
        return _BOLD
    soft = role.endswith("_soft")
    if truecolor():
        return f"\033[{48 if soft else 38};2;{_rgb(TOKENS[theme()][role])}m"
    return "" if soft else f"\033[{_BASIC[role]}m"

def supports_color(no_color: bool = False, stream=None) -> bool:
    """Return whether ANSI styling should be applied to ``stream`` (default: stdout)."""
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM") == "dumb":
        return False
    try:
        if not (stream or sys.stdout).isatty():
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


def style(text: str, *roles: str, use_color: bool) -> str:
    """Wrap ``text`` in the token roles given ("bold", "accent", "muted", "success" ...)."""
    codes = "".join(_sgr("text_muted" if r == "muted" else r) for r in roles) if use_color else ""
    return codes + text + _RESET if codes else text


def tone(label: str) -> str:
    return _BADGE_TONES.get(label.upper(), "neutral")


def _badge(label: str, use_color: bool) -> str:
    """Plain: ``[READY]``. Colour: a soft tint with coloured text in sentence case, no border."""
    text = _clean(label or "unknown").upper()
    if use_color and truecolor():
        return style(f" {text.capitalize()} ", tone(text) + "_soft", tone(text), "bold", use_color=True)
    return style(f"[{text}]", tone(text), "bold", use_color=use_color)


def status_word(label: str, use_color: bool) -> str:
    """A status cell without brackets (doctor's OK / WARN / ERROR): coloured, or left as is."""
    return style(label, tone(label), "bold", use_color=use_color)


def heading(text: str, use_color: bool) -> str:
    """Section headings are bold primary text; the accent is kept for what to do next."""
    return style(text, "bold", use_color=use_color)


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

    rule = style("│", "muted", use_color=use_color)

    def join(cells: list[str]) -> str:
        return f" {rule} ".join(_pad(c, widths[i]) for i, c in enumerate(cells)).rstrip()

    lines: list[str] = []
    if title:
        lines.append(heading(title, use_color))
    lines.append(join([style(h, "text_secondary", "bold", use_color=use_color) for h in headers]))
    lines.append(style("─┼─".join("─" * width for width in widths), "muted", use_color=use_color))
    lines.extend(join(row) for row in body)
    if not body:
        lines.append(style("(no rows)", "muted", use_color=use_color))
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
    # In progress the bar is "where you are" (accent); once every step is done it is a success.
    return f"{style(bar, 'success' if completed == total else 'accent', use_color=use_color)} {completed}/{total}"


def render_status_panel(checkpoint: Checkpoint, use_color: bool = False) -> str:
    """Structured session summary for ``plumbcode status``."""

    def head(text: str) -> str:
        return heading(text, use_color)

    lines = [
        head("Session"),
        f"  ID:        {style(_clean(checkpoint.session_id), 'muted', use_color=use_color)}",
        f"  Status:    {_badge(checkpoint.display_status, use_color)}",
        f"  Provider:  {style(_clean(checkpoint.active_provider or '(none)'), 'accent', use_color=use_color)}",
        f"  Handovers: {len(checkpoint.handover_history)}",
    ]
    if checkpoint.pause_reason:
        lines.append(f"  Reason:    {_clean(checkpoint.pause_reason, 160)}")

    lines += ["", head("Goal"), f"  {_clean(checkpoint.goal)}"]

    total = len(checkpoint.plan)
    completed = sum(1 for step in checkpoint.plan if step.status == "completed")
    lines += ["", head("Plan"), f"  {_progress_bar(completed, total, use_color)}"]
    marks = {"completed": ("✓", "success"), "failed": ("✗", "danger")}
    for step in checkpoint.plan:
        mark, mark_tone = marks.get(step.status, ("○", "muted"))
        lines.append(
            f"  {style(mark, mark_tone, use_color=use_color)} "
            + style(f"[{_clean(step.id)}]", "muted", use_color=use_color)
            + f" {_clean(step.description)} "
            + style(f"({_clean(step.status)})", "muted", use_color=use_color)
        )

    snapshot = checkpoint.workspace
    changed = set(snapshot.changed_files) | set(snapshot.untracked_files)
    lines += [
        "",
        head("Workspace"),
        f"  Branch:        {_clean(snapshot.branch or '(unknown)')}",
        f"  Changed files: {len(changed)}",
        "",
        head("Next action"),
        f"  {style(_clean(checkpoint.next_action or '(none)'), 'accent', use_color=use_color)}",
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
        heading("Handover timeline", use_color),
        style(f"Session {_clean(checkpoint.session_id)}", "muted", use_color=use_color),
        f"Goal: {_clean(checkpoint.goal, 100)}",
        "",
        style("  ● Start ─► ", "muted", use_color=use_color)
        + style(_clean(initial or "(none)"), "bold", use_color=use_color),
    ]

    # (timestamp, rendered lines); entries without a readable time sort last.
    latest = datetime.max.replace(tzinfo=timezone.utc)
    entries: list[tuple[datetime, list[str]]] = []

    for outcome in checkpoint.command_outcomes:
        rendered = [
            style(f"  ├─ [{_short_time(outcome.timestamp)}]", "muted", use_color=use_color)
            + f" {_badge(outcome.status, use_color)} {_clean(_short_command(outcome.command), 72)}"
        ]
        if outcome.summary:
            rendered.append(style("  │    ", "muted", use_color=use_color) + _clean(outcome.summary, 160))
        entries.append((_parse_time(outcome.timestamp) or latest, rendered))

    for event in history:
        arrow = (
            f"{_clean(event.from_provider or '(none)')} → "
            f"{_clean(event.to_provider or 'paused')}"
        )
        bar = style("  │    ", "muted", use_color=use_color)
        rendered = [
            style(f"  ├─ [{_short_time(event.timestamp)}]", "muted", use_color=use_color)
            + " Handover "
            + style(arrow, "warning", "bold", use_color=use_color),
            f"{bar}Reason: {_clean(event.reason or 'handover', 160)}",
        ]
        if event.cooldown_seconds:
            rendered.append(f"{bar}Cooldown: {_format_duration(event.cooldown_seconds)}")
        entries.append((_parse_time(event.timestamp) or latest, rendered))

    for _, rendered in sorted(entries, key=lambda entry: entry[0]):
        lines.extend(rendered)

    lines.append(
        style("  └─", "muted", use_color=use_color)
        + f" Current: {_badge(checkpoint.display_status, use_color)} "
        f"@ {style(_clean(checkpoint.active_provider or '(none)'), 'accent', use_color=use_color)}"
    )
    if checkpoint.pause_reason:
        lines.append(f"       Reason: {_clean(checkpoint.pause_reason, 160)}")
    if checkpoint.next_action and checkpoint.status != "completed":
        lines.append(f"       Next:   {style(_clean(checkpoint.next_action, 160), 'accent', use_color=use_color)}")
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
                f"{style('▶', 'accent', use_color=use_color)} "
                f"{style(provider, 'bold', 'accent', use_color=use_color)} running{suffix}"
            ]
        )
    if kind == "handover":
        src = _clean(str(event.get("from") or "(none)"))
        dst = _clean(str(event.get("to") or "paused"))
        reason = _clean(str(event.get("reason") or "handover"), 140)
        arrow = style(f"{src} → {dst}", "warning", "bold", use_color=use_color)
        return _finalize([f"{style('↻', 'warning', use_color=use_color)} Handover {arrow}: {reason}"])

    provider = _clean(str(event.get("provider") or "(none)"))
    status = str(event.get("status") or "unknown")
    summary = _clean(str(event.get("summary") or ""), 140)
    badge = _badge(status, use_color)
    suffix = f" — {summary}" if summary else ""
    return _finalize([f"● {provider} {badge}{suffix}"])


def render_handover_replay(checkpoint: Checkpoint, use_color: bool = False) -> str:
    """Render a full interactive handover replay summary for ``plumbcode resume --replay``."""
    def head(text: str) -> str:
        return heading(text, use_color)

    lines = [
        head("Handover replay"),
        f"Session:  {_clean(checkpoint.session_id)}",
        f"Goal:     {_clean(checkpoint.goal, 120)}",
        f"Status:   {_badge(checkpoint.display_status, use_color)}",
        f"Provider: {_clean(checkpoint.active_provider or '(none)')}",
        "",
        render_handover_timeline(checkpoint, use_color=use_color),
    ]

    if checkpoint.workspace.diff_stat:
        lines += ["", head("Workspace diff stat"), f"  {_clean(checkpoint.workspace.diff_stat, 200)}"]

    if checkpoint.decisions:
        lines += ["", head("Recorded decisions")]
        for decision in checkpoint.decisions:
            lines.append(f"  - {_clean(decision, 160)}")

    interrupted = [
        o for o in checkpoint.command_outcomes if o.status in ("interrupted", "unknown")
    ]
    if interrupted:
        lines += [
            "",
            style("Verification required before retrying:", "warning", "bold", use_color=use_color),
        ]
        for outcome in interrupted:
            lines.append(f"  ! {_clean(outcome.command, 100)} ({_clean(outcome.status)})")

    if checkpoint.next_action:
        lines += ["", head("Next action"),
                  f"  {style(_clean(checkpoint.next_action, 180), 'accent', use_color=use_color)}"]

    return _finalize(lines)
