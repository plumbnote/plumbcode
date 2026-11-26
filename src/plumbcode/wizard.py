"""Interactive project setup for ``plumbcode wizard`` / ``init --wizard``."""

from __future__ import annotations

from pathlib import Path

from plumbcode.models import ProjectConfig
from plumbcode.plumbcenter import (
    default_providers_path,
    load_plumbcenter_providers,
    recommend_plumbcode_config,
)
from plumbcode.providers import ProviderRouter, load_config, save_config
from plumbcode.ui import render_providers_table, supports_color

_DEFAULT_COOLDOWN = 900


def _parse_yes_no(value: str, default: bool) -> bool:
    cleaned = value.strip().lower()
    if cleaned in ("y", "yes", "1", "true"):
        return True
    if cleaned in ("n", "no", "0", "false"):
        return False
    return default


def _known_order(names: list[str], config: ProjectConfig, output_fn) -> list[str]:
    """Drop unknown and duplicate provider names, keeping the given order."""
    order: list[str] = []
    for name in names:
        if name not in config.providers:
            output_fn(f"Warning: unknown provider {name!r} — skipped.")
        elif name not in order:
            order.append(name)
    return order


def run_init_wizard(
    workspace_dir: Path,
    providers_json: Path | None = None,
    input_fn=input,
    output_fn=print,
    non_interactive: bool = False,
    use_color: bool | None = None,
) -> ProjectConfig:
    """Build and save ``.plumbcode/config.json``, starting from any existing one."""
    workspace_dir = Path(workspace_dir)
    plumbcenter_path = Path(providers_json) if providers_json else default_providers_path()
    plumbcenter_data = load_plumbcenter_providers(plumbcenter_path)

    config = load_config(workspace_dir)
    # Configs written by 0.1.0 predate some built-in providers.
    for name, provider in ProjectConfig.default().providers.items():
        config.providers.setdefault(name, provider)

    if plumbcenter_data:
        output_fn(f"PlumbCenter providers found: {plumbcenter_path}")
        use_import = True
        if not non_interactive:
            answer = input_fn("Import recommended settings from PlumbCenter? [Y/n]: ")
            use_import = _parse_yes_no(str(answer), default=True)
        if use_import:
            config, notes = recommend_plumbcode_config(
                plumbcenter_data,
                config,
                check_secrets=True,
                home=plumbcenter_path.parent,
            )
            for note in notes:
                output_fn(f"  - {note}")
    elif providers_json:
        output_fn(f"No usable providers in {plumbcenter_path}; continuing without import.")

    local_only = config.local_only
    requested = list(config.provider_order)
    cooldown: int | None = None  # None keeps each provider's current value
    ollama_model = config.providers["ollama"].model

    if not non_interactive:
        output_fn("")
        hint = "Y/n" if local_only else "y/N"
        answer = input_fn(f"Local-only project (no cloud providers)? [{hint}]: ")
        local_only = _parse_yes_no(str(answer), default=local_only)

        shown_order = ", ".join(config.provider_order)
        answer = str(input_fn(f"Provider fallback order [{shown_order}]: "))
        typed = [part.strip() for part in answer.split(",") if part.strip()]
        if typed:
            requested = typed

        first = config.providers.get(requested[0]) if requested else None
        shown_cooldown = first.cooldown_seconds if first else _DEFAULT_COOLDOWN
        answer = str(input_fn(f"Default cooldown seconds [{shown_cooldown}]: ")).strip()
        if answer:
            try:
                cooldown = int(answer)
            except ValueError:
                cooldown = 0
            if cooldown <= 0:
                output_fn(f"Cooldown must be a positive number; keeping {shown_cooldown}.")
                cooldown = None

        answer = str(input_fn(f"Ollama model name [{ollama_model}]: ")).strip()
        ollama_model = answer or ollama_model

    order = _known_order(requested, config, output_fn)
    if local_only:
        order = [name for name in order if config.providers[name].local] or ["ollama"]
    elif not order:
        output_fn("No known providers given; using the default order.")
        order = list(ProjectConfig.default().provider_order)

    config.local_only = local_only
    config.provider_order = order
    for name in order:
        config.providers[name].enabled = True
        if cooldown is not None:
            config.providers[name].cooldown_seconds = cooldown
    config.providers["ollama"].model = ollama_model

    path = save_config(workspace_dir, config)
    output_fn("")
    output_fn(f"Saved {path}")
    output_fn(
        render_providers_table(
            ProviderRouter(workspace_dir, config=config).list_statuses(),
            local_only=config.local_only,
            use_color=supports_color() if use_color is None else use_color,
        )
    )
    return config
