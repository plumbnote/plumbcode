"""Read the shared PlumbCenter provider file without ever handling secrets.

PlumbCenter keeps API keys in the OS keyring / Windows DPAPI. This reader copies
only the allow-listed metadata fields below, so a credential that does end up in
``providers.json`` under any other field is dropped on load.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from plumbcode.models import ProjectConfig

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


def _safe_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Copy only non-secret metadata out of a provider entry."""
    safe: dict[str, Any] = {}
    for key in _IDENTITY_KEYS + _MODEL_KEYS:
        value = entry.get(key)
        if isinstance(value, str):
            safe[key] = value
    if isinstance(entry.get("enabled"), bool):
        safe["enabled"] = entry["enabled"]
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


def load_plumbcenter_providers(path: Path | None = None) -> dict[str, dict]:
    """Load provider metadata from ``providers.json``.

    Accepts ``{"providers": {...}}``, ``{"providers": [...]}``, a bare list, or a
    bare mapping. Returns ``{}`` if the file is absent, unreadable, or malformed.
    """
    target = Path(path) if path is not None else DEFAULT_PLUMBCENTER_PATH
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
        notes.append(f"Imported PlumbCenter {key!r} → PlumbCode {name!r}.")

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
