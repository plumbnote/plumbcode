from __future__ import annotations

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


_RETRY_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"retry[-_\s]?after[:\s=]+(\d+)\s*(?:s|sec|secs|seconds?)?\b", re.IGNORECASE), 1),
    (re.compile(r"(?:try\s+again|wait|reset(?:s)?|cooldown)\s+(?:in\s+)?(\d+)\s*(?:h|hr|hrs|hours?)\b", re.IGNORECASE), 3600),
    (re.compile(r"(?:try\s+again|wait|reset(?:s)?|cooldown)\s+(?:in\s+)?(\d+)\s*(?:m|min|mins|minutes?)\b", re.IGNORECASE), 60),
    (re.compile(r"(?:try\s+again|wait|reset(?:s)?|cooldown)\s+(?:in\s+)?(\d+)\s*(?:s|sec|secs|seconds?)\b", re.IGNORECASE), 1),
]

_GENERIC_QUOTA_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bhttp\s*429\b|\bstatus\s*429\b|\berror\s*429\b|\b429\s+too\s+many\s+requests\b", re.IGNORECASE), "HTTP 429 rate limit exceeded"),
    (re.compile(r"\brate\s*limit(?:ed|s|\s+exceeded)?\b", re.IGNORECASE), "Rate limit exceeded"),
    (re.compile(r"\bquota\s*(?:exceeded|exhausted|limit|reached)\b|\bexceeded\s+(?:your\s+)?(?:current\s+)?quota\b", re.IGNORECASE), "Quota exceeded"),
    (re.compile(r"\busage\s*(?:limit|cap|window)\s*(?:reached|exhausted|exceeded|closed)?\b", re.IGNORECASE), "Usage limit reached"),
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


def parse_retry_after(text: str) -> int | None:
    """Extract a retry-after duration in seconds from provider output, if present."""
    if not text:
        return None
    for pattern, multiplier in _RETRY_PATTERNS:
        match = pattern.search(text)
        if match:
            value = int(match.group(1))
            if value > 0:
                return value * multiplier
    return None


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
