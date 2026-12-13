from __future__ import annotations

import datetime
import math
import re
from dataclasses import dataclass


@dataclass
class QuotaSignal:
    """Structured quota or rate-limit detection result."""

    detected: bool
    provider: str
    reason: str = ""
    retry_after_seconds: int | None = None
    matched_pattern: str = ""


_RETRY_AFTER_RE = re.compile(r"retry[-_\s]?after[:\s=]+(\d+)\s*(?:s|sec|secs|seconds?)?\b", re.IGNORECASE)
# "try again in 3 hours 12 minutes", "resets in 15m", "wait 1.2s"
_WAIT_RE = re.compile(
    r"(?:try\s+again|wait|resets?|cooldown)\s+(?:in\s+)?"
    r"((?:\d+(?:\.\d+)?\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b[\s,]*(?:and\s+)?)+)",
    re.IGNORECASE,
)
# "usage limit reached|1750000000": an epoch reset time after a pipe.
_EPOCH_RE = re.compile(r"\|(\d{10})\b")
# "resets 3pm", "resets at 15:30", "try again at 9:05 am" (local time, next occurrence).
_CLOCK_RE = re.compile(
    r"(?:resets?|try\s+again|available)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b(?!\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b)",
    re.IGNORECASE,
)
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([hms])", re.IGNORECASE)
# No provider window is longer than a week; a larger number is a parse artefact or hostile output.
MAX_COOLDOWN_SECONDS = 7 * 24 * 3600
_UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}

_GENERIC_QUOTA_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bhttp\s*429\b|\bstatus\s*429\b|\berror\s*429\b|\b429\s+too\s+many\s+requests\b", re.IGNORECASE), "HTTP 429 rate limit exceeded"),
    # Matches "rate limit", "rate_limit_error", "rate-limited"; not "rate limiter" / "rate limiting".
    (re.compile(r"\brate[\s_-]*limit(?:ed|s)?(?![a-z])", re.IGNORECASE), "Rate limit exceeded"),
    (re.compile(r"\bquota\s*(?:exceeded|exhausted|limit|reached)\b|\bexceeded\s+(?:your\s+)?(?:current\s+)?quota\b", re.IGNORECASE), "Quota exceeded"),
    (re.compile(r"\busage\s*(?:limit|cap|window)\s*(?:reached|exhausted|exceeded|closed)?\b", re.IGNORECASE), "Usage limit reached"),
    (re.compile(r"\b(?:hit|reached|exceeded)\s+your\s+(?:[\w-]+\s+){0,2}limit\b|\b(?:session|weekly|daily|monthly|hourly|plan)\s+limit\s+reached\b", re.IGNORECASE), "Usage limit reached"),
    (re.compile(r"\btoo\s+many\s+requests\b", re.IGNORECASE), "Too many requests"),
    (re.compile(r"\binsufficient[_\s]+quota\b|\bbilling\s+(?:hard\s+)?limit\b|\bcredit\s+balance\s+is\s+too\s+low\b", re.IGNORECASE), "Billing or credit quota exhausted"),
    (re.compile(r"\brequests?\s+per\s+(?:min(?:ute)?|day|hour)\s+(?:limit|exceeded)\b|\bfree-models-per-min\b", re.IGNORECASE), "Per-window request limit exceeded"),
    (re.compile(r"\btoken\s+limit\s+(?:reached|exceeded)\b|\bcontext\s+quota\b", re.IGNORECASE), "Token quota limit reached"),
]

_PROVIDER_PATTERNS: dict[str, list[tuple[re.Pattern[str], str]]] = {
    "claude-code": [
        (re.compile(r"\bclaude\s+usage\s+limit\b|\b5-hour\s+limit\b|\bweekly\s+limit\s+reached\b", re.IGNORECASE), "Claude Code usage window exhausted"),
    ],
    "codex": [
        (re.compile(r"\bcodex\s+usage\s+limit\b|\bchatgpt\s+plan\s+limit\b", re.IGNORECASE), "OpenAI Codex usage limit reached"),
    ],
    "kimi-code": [
        (re.compile(r"\bkimi\s+(?:code\s+)?(?:quota|membership|usage)\s+limit\b", re.IGNORECASE), "Kimi Code usage limit reached"),
    ],
    "opencode": [
        (re.compile(r"\bfree-models-per-min\b|\bopenrouter\s+rate\s+limit\b", re.IGNORECASE), "OpenCode / OpenRouter rate limit exceeded"),
        (re.compile(r"\bRESOURCE_EXHAUSTED\b|\bquota\s+exceeded\s+for\s+quota\s+metric\b", re.IGNORECASE), "Google Gemini quota exhausted"),
        (re.compile(r"\brate_limit_exceeded\b|\btokens\s+per\s+minute\s*\(TPM\)", re.IGNORECASE), "Groq / upstream TPM rate limit exceeded"),
        (re.compile(r"\bconcurrency\s+limit\b|\bcode[:\s\"']*1302\b", re.IGNORECASE), "Z.ai rate/concurrency limit exceeded"),
        (re.compile(r"\bkilo\b.*\b(?:429|rate\s*limit|quota)\b", re.IGNORECASE), "Kilo gateway rate limit exceeded"),
    ],
    "ollama": [
        (re.compile(r"\bout\s+of\s+memory\b|\bcuda\s+out\s+of\s+memory\b|\brequires\s+more\s+system\s+memory\b", re.IGNORECASE), "Local Ollama memory limit exceeded"),
    ],
}


def _seconds_until_clock(match: re.Match[str], now: datetime.datetime) -> int | None:
    hour, minute, meridiem = int(match.group(1)), int(match.group(2) or 0), (match.group(3) or "").lower()
    if not meridiem and match.group(2) is None:
        return None  # a bare number ("resets 15") is too ambiguous
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour > 23 or minute > 59:
        return None
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += datetime.timedelta(days=1)
    return math.ceil((target - now).total_seconds())


def parse_retry_after(text: str, now: datetime.datetime | None = None) -> int | None:
    """Extract a retry-after duration in seconds from provider output, if present."""
    if not text:
        return None
    match = _EPOCH_RE.search(text)
    if match:
        remaining = int(match.group(1)) - int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        if 0 < remaining <= MAX_COOLDOWN_SECONDS:
            return remaining
    match = _RETRY_AFTER_RE.search(text)
    if match and int(match.group(1)) > 0:
        return min(int(match.group(1)), MAX_COOLDOWN_SECONDS)
    match = _WAIT_RE.search(text)
    if match:
        total = sum(
            float(value) * _UNIT_SECONDS[unit.lower()]
            for value, unit in _UNIT_RE.findall(match.group(1))
        )
        if total > 0:
            return math.ceil(min(total, MAX_COOLDOWN_SECONDS))
    match = _CLOCK_RE.search(text)
    if match:
        return _seconds_until_clock(match, now or datetime.datetime.now())
    return None


# Not usage limits: these must never trigger a cooldown or a handover.
_AUTH_RE = re.compile(
    r"invalid[\s_](?:x-)?api[\s_-]?key|incorrect\s+api\s+key|authentication[\s_](?:error|failed)"
    r"|\bunauthorized\b|\b401\b|not\s+logged\s+in|please\s+run\s+/login|\blogin\s+required\b"
    r"|(?:oauth\s+)?token\s+(?:has\s+)?expired|no\s+api\s+key|missing\s+api\s+key|credentials?\s+not\s+found",
    re.IGNORECASE,
)
_NETWORK_RE = re.compile(
    r"\bENOTFOUND\b|\bECONNREFUSED\b|\bECONNRESET\b|\bETIMEDOUT\b|\bEAI_AGAIN\b|getaddrinfo"
    r"|fetch\s+failed|connection\s+(?:error|refused|reset|timed\s+out)|network\s+is\s+unreachable"
    r"|could\s+not\s+resolve\s+host|name\s+resolution|certificate\s+verify\s+failed"
    r"|unable\s+to\s+get\s+local\s+issuer|socket\s+hang\s+up|error\s+sending\s+request|could\s+not\s+connect",
    re.IGNORECASE,
)


def classify_failure(provider: str, output: str, exit_code: int | None = None) -> str:
    """Classify a provider run: "ok", "quota", "auth", "network" or "error"."""
    if exit_code == 0:
        return "ok"
    if detect_quota_signal(provider, output, exit_code=exit_code).detected:
        return "quota"
    if _AUTH_RE.search(output or ""):
        return "auth"
    if _NETWORK_RE.search(output or ""):
        return "network"
    return "error"


def detect_quota_signal(
    provider: str,
    output: str,
    exit_code: int | None = None,
) -> QuotaSignal:
    """Detect whether provider output/exit code indicates a quota or rate limit.

    Successful runs (exit_code == 0) are never treated as quota failures based on
    free-form output text.
    """
    if exit_code == 0:
        return QuotaSignal(detected=False, provider=provider)

    text = output or ""
    retry_after = parse_retry_after(text)

    # Only reachable on Windows: POSIX exit statuses are 0-255 (429 would wrap to 173).
    if exit_code == 429:
        return QuotaSignal(
            detected=True,
            provider=provider,
            reason="HTTP 429 rate limit exceeded",
            retry_after_seconds=retry_after,
            matched_pattern="exit_code==429",
        )

    for pattern, reason in _PROVIDER_PATTERNS.get(provider, []):
        match = pattern.search(text)
        if match:
            return QuotaSignal(
                detected=True,
                provider=provider,
                reason=reason,
                retry_after_seconds=retry_after,
                matched_pattern=match.group(0),
            )

    if provider == "ollama":
        return QuotaSignal(detected=False, provider=provider)

    for pattern, reason in _GENERIC_QUOTA_PATTERNS:
        match = pattern.search(text)
        if match:
            return QuotaSignal(
                detected=True,
                provider=provider,
                reason=reason,
                retry_after_seconds=retry_after,
                matched_pattern=match.group(0),
            )

    return QuotaSignal(detected=False, provider=provider)
