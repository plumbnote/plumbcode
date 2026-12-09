"""Read the shared PlumbCenter provider file and keyring metadata without exposing secrets.

PlumbCenter stores configuration at ``~/.plumbnote/providers.json`` (overridable via
``PLUMBNOTE_HOME``) and stores API keys in the OS keyring (service ``"plumbnote"``,
account ``"<id>"``) or per-user Windows DPAPI blobs under
``<PLUMBNOTE_HOME>/secrets/<id>.bin``. Older names (``provider.<id>``, ``.dpapi``)
are still read.

This module copies only allow-listed non-secret metadata fields and exposes
boolean-only secret presence checks, so raw credentials are never returned,
logged, or written into ``.plumbcode/config.json``.
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from plumbcode.models import ProjectConfig

KEYRING_SERVICE_NAME = "plumbnote"
DEFAULT_PLUMBCENTER_PATH = Path.home() / ".plumbnote" / "providers.json"

# PlumbCenter vendor id -> PlumbCode provider name
_VENDOR_TO_PLUMBCODE: dict[str, str] = {
    "anthropic": "claude-code",
    "claude": "claude-code",
    "openai": "codex",
    "codex": "codex",
    "kimi": "kimi-code",
    "moonshot": "kimi-code",
    "openrouter": "opencode",
    "groq": "opencode",
    "google": "opencode",
    "gemini": "opencode",
    "zai": "opencode",
    "z.ai": "opencode",
    "kilo": "opencode",
    "opencode": "opencode",
    "ollama": "ollama",
}

# PlumbCenter catalog env var names (aligned with plumbcenter.providers.catalog)
_VENDOR_KEY_ENV: dict[str, str] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "google": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "groq": "GROQ_API_KEY",
    "zai": "ZAI_API_KEY",
    "z.ai": "ZAI_API_KEY",
    "kilo": "KILO_API_KEY",
}

# Suggested fallback order: cloud first, local Ollama last.
_ORDER_PRIORITY: list[str] = [
    "claude-code",
    "codex",
    "kimi-code",
    "opencode",
    "ollama",
]

_IDENTITY_KEYS = ("type", "provider", "vendor", "id", "name", "slug")
_MODEL_KEYS = ("model", "default_model", "defaultModel", "ollama_model")
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def plumbnote_home(override: Path | str | None = None) -> Path:
    """Resolve the shared Plumbnote home directory (respecting ``PLUMBNOTE_HOME``)."""
    if override is not None:
        return Path(override).expanduser().resolve()
    env = os.environ.get("PLUMBNOTE_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".plumbnote").resolve()


def default_providers_path(home: Path | str | None = None) -> Path:
    """Return the path to ``providers.json`` under the active Plumbnote home."""
    return plumbnote_home(home) / "providers.json"


def _normalize_vendor_key(name: str) -> str:
    return name.strip().lower().replace(" ", "")


def _map_vendor_to_plumbcode(vendor: str) -> str | None:
    key = _normalize_vendor_key(vendor)
    if key in _VENDOR_TO_PLUMBCODE:
        return _VENDOR_TO_PLUMBCODE[key]
    # Compound ids such as "openrouter-free" or "google_gemini".
    for token in re.split(r"[^a-z0-9]+", key):
        if token in _VENDOR_TO_PLUMBCODE:
            return _VENDOR_TO_PLUMBCODE[token]
    return None


def _sanitize_base_url(value: Any) -> str | None:
    """Allow-list clean http(s) base_url values without embedded credentials."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or any(ch in raw for ch in ("\n", "\r", "\t", " ")):
        return None
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.username or parts.password or parts.query or parts.fragment:
        return None
    if not host:
        return None
    if parts.scheme == "https":
        return raw.rstrip("/")
    if parts.scheme == "http" and host in _LOOPBACK_HOSTS:
        return raw.rstrip("/")
    return None


def _safe_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Copy only non-secret metadata out of a provider entry."""
    safe: dict[str, Any] = {}
    for key in _IDENTITY_KEYS + _MODEL_KEYS:
        value = entry.get(key)
        if isinstance(value, str):
            safe[key] = value
    if isinstance(entry.get("enabled"), bool):
        safe["enabled"] = entry["enabled"]
    base_url = _sanitize_base_url(entry.get("base_url"))
    if base_url:
        safe["base_url"] = base_url
    # Preserve PlumbCenter's literal "keyring" marker only; never copy raw secrets.
    if entry.get("secret") == "keyring":
        safe["secret"] = "keyring"
    models = entry.get("models")
    if isinstance(models, list):
        names = []
        for item in models:
            if isinstance(item, dict):
                item = item.get("name") or item.get("id")
            if isinstance(item, str):
                names.append(item)
        safe["models"] = names
    return safe


def _list_entry_key(entry: dict[str, Any]) -> str | None:
    """Pick the key for a list entry, preferring one that names a known vendor."""
    names = [
        _normalize_vendor_key(entry[key])
        for key in _IDENTITY_KEYS
        if isinstance(entry.get(key), str) and entry[key].strip()
    ]
    for name in names:
        if _map_vendor_to_plumbcode(name):
            return name
    return names[0] if names else None


def has_plumbcenter_secret(
    vendor_id: str,
    home: Path | str | None = None,
    keyring_module: Any | None = None,
) -> bool:
    """Check whether a PlumbCenter credential exists without ever returning the secret.

    Checks, in order, under the contract name ``<id>`` first and PlumbCenter's legacy
    ``provider.<id>`` name second (keys saved before PlumbCenter's migration):
    1. OS keyring (service ``"plumbnote"``, account ``"<id>"`` / ``"provider.<id>"``)
    2. Windows DPAPI blob: ``<PLUMBNOTE_HOME>/secrets/<id>.bin`` (the contract name), then the
       legacy ``<id>.dpapi``, ``provider.<id>.bin`` and ``provider.<id>.dpapi``
    3. Standard vendor environment variable (e.g. ``OPENAI_API_KEY``)

    The keyring lookup has to fetch the value to see whether it is empty; it is discarded
    at once and never stored, logged or returned.
    """
    key = _normalize_vendor_key(vendor_id)
    if not key:
        return False

    accounts = (key, f"provider.{key}")
    kr = keyring_module
    if kr is None:
        try:
            import keyring as kr  # type: ignore[no-redef]
        except ImportError:
            kr = None

    if kr is not None:
        for account in accounts:
            try:
                val = kr.get_password(KEYRING_SERVICE_NAME, account)
                if isinstance(val, str) and bool(val.strip()):
                    return True
            except Exception:
                pass

    for name in (f"{a}{ext}" for a in accounts for ext in (".bin", ".dpapi")):
        dpapi_path = plumbnote_home(home) / "secrets" / name
        try:
            if dpapi_path.is_file() and dpapi_path.stat().st_size > 0:
                return True
        except OSError:
            pass

    env_var = _VENDOR_KEY_ENV.get(key)
    if env_var and os.environ.get(env_var, "").strip():
        return True

    return False


def load_plumbcenter_providers(path: Path | None = None) -> dict[str, dict]:
    """Load provider metadata from ``providers.json``.

    Respects ``PLUMBNOTE_HOME`` when ``path`` is not given. Accepts
    ``{"providers": {...}}``, ``{"providers": [...]}``, a bare list, or a bare
    mapping. Returns ``{}`` if the file is absent, unreadable, or malformed.
    """
    target = Path(path) if path is not None else default_providers_path()
    try:
        # utf-8-sig tolerates the BOM that Windows editors and PowerShell add.
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}

    if isinstance(data, dict) and "providers" in data:
        data = data["providers"]

    result: dict[str, dict] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, dict):
                result[_normalize_vendor_key(key)] = _safe_entry(value)
    elif isinstance(data, list):
        for value in data:
            if not isinstance(value, dict):
                continue
            key = _list_entry_key(value)
            if key is None:
                continue
            # Several accounts may share a vendor; an enabled one wins.
            if key not in result or result[key].get("enabled") is False:
                result[key] = _safe_entry(value)
    return result


def _extract_ollama_model(entry: dict) -> str | None:
    for key in _MODEL_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    models = entry.get("models")
    if isinstance(models, list) and models and isinstance(models[0], str):
        return models[0].strip() or None
    return None


def recommend_plumbcode_config(
    plumbcenter_data: dict[str, dict],
    base: ProjectConfig | None = None,
    *,
    check_secrets: bool = False,
    home: Path | str | None = None,
    keyring_module: Any | None = None,
) -> tuple[ProjectConfig, list[str]]:
    """Map PlumbCenter entries to a PlumbCode config plus human-readable notes.

    ``base`` is not modified. Only the fallback order, the ``enabled`` flag of
    detected providers, and the Ollama model change; providers PlumbCenter does
    not mention keep their settings (a CLI may be signed in without it).
    """
    config = copy.deepcopy(base) if base is not None else ProjectConfig.default()
    defaults = ProjectConfig.default().providers
    notes: list[str] = []
    detected: set[str] = set()

    for key, entry in plumbcenter_data.items():
        name = None
        for candidate in (
            entry.get("type"),
            entry.get("provider"),
            entry.get("vendor"),
            key,
        ):
            if isinstance(candidate, str):
                name = _map_vendor_to_plumbcode(candidate)
                if name:
                    break
        if name is None or (name not in config.providers and name not in defaults):
            notes.append(f"Skipped unsupported PlumbCenter provider {key!r}.")
            continue
        if entry.get("enabled") is False:
            notes.append(f"Skipped {key!r}: disabled in PlumbCenter.")
            continue

        if name not in config.providers:
            config.providers[name] = copy.deepcopy(defaults[name])
        config.providers[name].enabled = True
        detected.add(name)

        cred_note = ""
        if check_secrets and name != "ollama":
            present = has_plumbcenter_secret(key, home=home, keyring_module=keyring_module)
            cred_note = " (credential present)" if present else " (no keyring/env credential detected)"
        notes.append(f"Imported PlumbCenter {key!r} → PlumbCode {name!r}{cred_note}.")

        if name == "ollama":
            model = _extract_ollama_model(entry)
            if model:
                config.providers[name].model = model
                notes.append(f"Set Ollama model from PlumbCenter: {model}.")

    if detected:
        config.provider_order = [name for name in _ORDER_PRIORITY if name in detected]
        notes.append(
            "Recommended fallback order: " + ", ".join(config.provider_order) + "."
        )
    else:
        notes.append("No supported PlumbCenter providers; kept the current order.")

    return config, notes
