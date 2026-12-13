"""Update check: is there a newer PlumbCode release on GitHub?

Follows PlumbCenter's `updater.py`: one anonymous, read-only GET to the public GitHub API
(`/repos/plumbnote/plumbcode/releases/latest`), https only, redirects only to the same host, no
token, no cookies, and nothing about you or your project in the request (the User-Agent is just
"plumbcode"). Nothing is downloaded or installed; PlumbCode only tells you how to upgrade.

The automatic check runs at most once a day, only in an interactive terminal, never in CI or for
`plumbcode mcp`, and in a background thread so it never delays a command: a result that arrives
late is shown on the next run. Turn it off with `plumbcode update-check --off` or
PLUMBCODE_NO_UPDATE_CHECK=1.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from plumbcode import __version__

REPO = "plumbnote/plumbcode"
API_HOST = "api.github.com"
LATEST_URL = f"https://{API_HOST}/repos/{REPO}/releases/latest"
ENV_OFF = "PLUMBCODE_NO_UPDATE_CHECK"
INTERVAL_SECONDS = 24 * 3600
_VER = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


class UpdateError(Exception):
    pass


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    match = _VER.search(str(text or "").strip().lstrip("vV"))
    return tuple(int(g or 0) for g in match.groups()) if match else None  # type: ignore[return-value]


def is_newer(latest: str | None, current: str | None) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


def _home() -> Path:
    return Path(os.environ.get("PLUMBNOTE_HOME") or Path.home() / ".plumbnote")


def settings_path() -> Path:
    return _home() / "plumbcode-settings.json"


def cache_path() -> Path:
    return _home() / "plumbcode-update.json"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def enabled() -> bool:
    if os.environ.get(ENV_OFF, "") not in ("", "0"):
        return False
    return _read(settings_path()).get("update_check", True) is not False


def set_enabled(on: bool) -> Path:
    data = _read(settings_path())
    data["update_check"] = on
    _write(settings_path(), data)
    return settings_path()


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        if parts.scheme != "https" or (parts.hostname or "").lower() != API_HOST:
            raise UpdateError(f"refusing redirect to {parts.hostname or 'unknown host'}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_latest(timeout: float = 5.0) -> str | None:
    """The latest release tag (e.g. 'v1.2.0'), or None when there is none. Raises UpdateError."""
    request = urllib.request.Request(
        LATEST_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": "plumbcode"}
    )
    try:
        with urllib.request.build_opener(_SameHostRedirect()).open(request, timeout=timeout) as resp:
            data = json.loads(resp.read(1_000_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise UpdateError(f"GitHub returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise UpdateError(f"could not reach GitHub: {exc}") from exc
    tag = data.get("tag_name") if isinstance(data, dict) else None
    return str(tag) if tag else None


def check_now(fetch=fetch_latest) -> dict:
    """Ask GitHub now and remember the answer. Returns the cache record."""
    record = {"checked_at": time.time(), "latest": fetch(), "current": __version__}
    try:
        _write(cache_path(), record)
    except OSError:
        pass
    return record


def notice(latest: str | None, current: str = __version__) -> str | None:
    if not is_newer(latest, current):
        return None
    return (f"PlumbCode {latest.lstrip('vV')} is available (you have {current}). "
            f"Upgrade: pipx upgrade plumbcode  (or: pip install -U plumbcode). "
            f"Release notes: https://github.com/{REPO}/releases/latest  "
            f"Turn off: plumbcode update-check --off")


def should_auto_check(command: str | None) -> bool:
    return (
        command not in ("mcp", "update-check")
        and not os.environ.get("CI")
        and sys.stderr.isatty()
        and enabled()
    )


def start_background_check(fetch=fetch_latest) -> threading.Thread | None:
    """Refresh the cache in a daemon thread when it is older than a day. Never raises or blocks."""
    checked_at = _read(cache_path()).get("checked_at")
    if isinstance(checked_at, (int, float)) and time.time() - checked_at < INTERVAL_SECONDS:
        return None

    def work() -> None:
        try:
            check_now(fetch)
        except Exception:  # offline, rate-limited, read-only home: try again tomorrow
            pass

    thread = threading.Thread(target=work, name="plumbcode-update-check", daemon=True)
    thread.start()
    return thread


def cached_notice() -> str | None:
    return notice(_read(cache_path()).get("latest"))


def status_text() -> str:
    cached = _read(cache_path())
    when = cached.get("checked_at")
    last = (datetime.fromtimestamp(float(when), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if isinstance(when, (int, float)) else "never")
    state = "on" if enabled() else f"off ({ENV_OFF} is set)" if os.environ.get(ENV_OFF, "") not in ("", "0") else "off"
    return f"Automatic update check: {state}. Last check: {last}. Settings: {settings_path()}"
