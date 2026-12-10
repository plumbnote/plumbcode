"""Diagnostic health checks for ``plumbcode doctor``."""

from __future__ import annotations

import functools
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from plumbcode.git_utils import capture_workspace_snapshot, is_git_repo
from plumbcode.models import ProjectConfig
from plumbcode.plumbcenter import (
    default_providers_path,
    has_plumbcenter_secret,
    load_plumbcenter_providers,
)
from plumbcode.providers import ProviderRouter, load_config
from plumbcode.runner import run_subprocess
from plumbcode.trust import is_trusted, needs_trust
from plumbcode.ui import render_table


@dataclass
class DoctorCheck:
    """One diagnostic check result."""

    category: str
    name: str
    status: str  # "ok" | "warn" | "error"
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "category": self.category,
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
        }


@dataclass
class DoctorReport:
    """Aggregated health report from ``plumbcode doctor``."""

    workspace: str
    checks: list[DoctorCheck] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.status != "error" for c in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "workspace": self.workspace,
            "summary": {
                "ok": sum(1 for c in self.checks if c.status == "ok"),
                "warn": sum(1 for c in self.checks if c.status == "warn"),
                "error": sum(1 for c in self.checks if c.status == "error"),
            },
            "checks": [c.to_dict() for c in self.checks],
        }


_AGENT_CONFIG_FILES = (".claude", ".codex", ".mcp.json", "opencode.json", "AGENTS.md", "CLAUDE.md")


def _probe_http_endpoint(url: str, timeout: float = 2.0) -> tuple[bool, str]:
    """Perform an unauthenticated reachability probe (never sends credentials)."""
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, f"reachable (HTTP {resp.status})"
    except urllib.error.HTTPError as exc:
        # 401/403/404/405 still proves the endpoint host is reachable over HTTPS
        if exc.code in (401, 403, 404, 405):
            return True, f"reachable (HTTP {exc.code})"
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"unreachable ({exc.__class__.__name__})"


def _cli_version(adapter: Any) -> str:
    """Return " (version text)" from `<cli> --version`, or "" when it cannot be read.

    Only the adapter's built-in command name is probed: `command` in a project config is
    untrusted input, and `doctor` must be safe to run in any checkout.
    """
    command = getattr(adapter, "command_name", "")
    if not command or command != adapter.default_command or adapter.name == "ollama":
        return ""
    return _probe_version(command)


@functools.lru_cache(maxsize=None)
def _probe_version(command: str) -> str:
    outcome = run_subprocess([command, "--version"], cwd=Path.cwd(), timeout_seconds=15)
    lines = [ln.strip() for ln in (outcome.stdout.splitlines() + outcome.stderr.splitlines()) if ln.strip()]
    if outcome.exit_code != 0 or not lines:
        return ""
    return f" ({lines[0][:60]})"


def run_doctor(
    workspace_dir: Path,
    *,
    providers_json: Path | None = None,
    probe_endpoints: bool = False,
    keyring_module: Any | None = None,
) -> DoctorReport:
    """Run workspace, PlumbCenter, keyring, CLI, and quota/cooldown health checks."""
    workspace = Path(workspace_dir).resolve()
    checks: list[DoctorCheck] = []

    # 1. Git workspace check
    snapshot = capture_workspace_snapshot(workspace)
    if is_git_repo(workspace):
        changed_count = len(set(snapshot.changed_files) | set(snapshot.untracked_files))
        checks.append(
            DoctorCheck(
                category="workspace",
                name="git",
                status="ok",
                detail=f"branch={snapshot.branch or '(detached)'}, {changed_count} modified/untracked",
            )
        )
    else:
        checks.append(
            DoctorCheck(
                category="workspace",
                name="git",
                status="warn",
                detail="not a Git repository (run `git init` for diff capture)",
            )
        )

    # Headless provider runs (`claude -p`, `codex exec`) skip the CLIs' own workspace-trust prompts,
    # so repo-supplied agent settings, hooks, instructions and MCP servers apply without asking.
    agent_files = [n for n in _AGENT_CONFIG_FILES if (workspace / n).exists()]
    if agent_files:
        checks.append(
            DoctorCheck(
                "workspace",
                "agent config",
                "warn",
                f"{', '.join(agent_files)} present: provider CLIs apply them without a prompt when PlumbCode runs "
                "them headless; review them in a repo you did not write",
            )
        )

    # 2. Project .plumbcode/config.json check
    cfg_path = workspace / ".plumbcode" / "config.json"
    if cfg_path.exists():
        try:
            raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(raw_cfg, dict):
                raise ValueError("top-level JSON must be an object")
            config = load_config(workspace)
            mode = "local-only" if config.local_only else "multi-provider"
            if needs_trust(config) and not is_trusted(workspace, config):
                checks.append(
                    DoctorCheck(
                        "config",
                        "trust",
                        "warn",
                        "config runs commands you have not trusted yet (review: `plumbcode trust`)",
                    )
                )
            checks.append(
                DoctorCheck(
                    category="config",
                    name=".plumbcode/config.json",
                    status="ok",
                    detail=(
                        f"{mode}, order={', '.join(config.provider_order)}, "
                        + (
                            f"verify_command={config.verify_command}"
                            if config.verify_command
                            else "no verify_command (completion is taken from the CLI exit code)"
                        )
                    ),
                )
            )
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            checks.append(
                DoctorCheck(
                    category="config",
                    name=".plumbcode/config.json",
                    status="error",
                    detail=f"malformed config: {exc}",
                )
            )
            config = ProjectConfig.default()
    else:
        config = ProjectConfig.default()
        checks.append(
            DoctorCheck(
                category="config",
                name=".plumbcode/config.json",
                status="warn",
                detail="not initialized (using defaults; run `plumbcode init` or `plumbcode wizard`)",
            )
        )

    # 3. PlumbCenter providers.json + boolean-only keyring/DPAPI/env checks
    pc_path = Path(providers_json) if providers_json else default_providers_path()
    if pc_path.exists():
        pc_data = load_plumbcenter_providers(pc_path)
        if pc_data:
            checks.append(
                DoctorCheck(
                    category="plumbcenter",
                    name="providers.json",
                    status="ok",
                    detail=f"loaded {len(pc_data)} provider(s) from {pc_path}",
                )
            )
            for vendor, entry in pc_data.items():
                if entry.get("enabled") is False:
                    checks.append(
                        DoctorCheck(
                            category="keyring",
                            name=vendor,
                            status="ok",
                            detail="disabled in PlumbCenter",
                        )
                    )
                    continue
                if vendor == "ollama":
                    url = entry.get("base_url") or "http://127.0.0.1:11434"
                    if probe_endpoints:
                        ok, detail = _probe_http_endpoint(f"{url.rstrip('/')}/api/tags")
                        checks.append(
                            DoctorCheck(
                                category="endpoint",
                                name="ollama",
                                status="ok" if ok else "warn",
                                detail=f"{url} — {detail}",
                            )
                        )
                    else:
                        checks.append(
                            DoctorCheck(
                                category="keyring",
                                name="ollama",
                                status="ok",
                                detail="local provider (no API key required)",
                            )
                        )
                    continue

                has_key = has_plumbcenter_secret(
                    vendor,
                    home=pc_path.parent,
                    keyring_module=keyring_module,
                )
                checks.append(
                    DoctorCheck(
                        category="keyring",
                        name=vendor,
                        status="ok" if has_key else "warn",
                        detail=(
                            "credential present"
                            if has_key
                            else "no keyring/DPAPI/env credential detected (keyring needs the optional "
                            "`keyring` package; CLIs that use their own login are unaffected)"
                        ),
                    )
                )
                if probe_endpoints and entry.get("base_url"):
                    ok, detail = _probe_http_endpoint(entry["base_url"])
                    checks.append(
                        DoctorCheck(
                            category="endpoint",
                            name=vendor,
                            status="ok" if ok else "warn",
                            detail=f"{entry['base_url']} — {detail}",
                        )
                    )
        else:
            checks.append(
                DoctorCheck(
                    category="plumbcenter",
                    name="providers.json",
                    status="error",
                    detail=f"file exists at {pc_path} but is empty or malformed JSON",
                )
            )
    else:
        checks.append(
            DoctorCheck(
                category="plumbcenter",
                name="providers.json",
                status="warn",
                detail=f"not found at {pc_path} (optional; set PLUMBNOTE_HOME or run PlumbCenter)",
            )
        )

    # 4. Provider CLI availability & quota/cooldown health
    router = ProviderRouter(workspace, config=config)
    try:
        statuses = router.list_statuses(check_availability=True)
    except ValueError as exc:
        # Corrupt provider_state.json: report it instead of dying, so doctor can still diagnose.
        checks.append(DoctorCheck("quota", "provider_state.json", "error", str(exc)))
        router.load_states = lambda: {}  # type: ignore[method-assign]
        statuses = router.list_statuses(check_availability=True)
    adapters = router.get_adapters()
    any_ready = False
    looked_for: list[str] = []
    for row in statuses:
        name = row["name"]
        adapter = adapters.get(name)
        # Say how far each adapter has been checked against the real CLI; never imply more.
        level = f"; adapter {adapter.verification}" if adapter else ""
        if not row["enabled"]:
            checks.append(DoctorCheck("provider", name, "ok", f"disabled{level}"))
        elif row["is_cooling_down"]:
            checks.append(
                DoctorCheck(
                    "quota",
                    name,
                    "warn",
                    f"cooling down ({row['seconds_until_available']}s remaining){level}",
                )
            )
        elif row["is_available"]:
            any_ready = True
            timeout = config.providers[name].timeout_seconds if name in config.providers else 0
            if 0 < timeout < 1800:
                checks.append(
                    DoctorCheck(
                        "provider",
                        f"{name} timeout",
                        "warn",
                        f"runs are stopped after {timeout}s; coding tasks often take longer "
                        f"(`plumbcode config --timeout {name} 7200`, or 0 for no limit)",
                    )
                )
            checks.append(
                DoctorCheck("provider", name, "ok", f"{'server responding' if name == 'ollama' else 'installed'}{_cli_version(adapter)}{level}")
            )
        else:
            reason = row.get("reason") or "unavailable"
            if adapter and ("not found on PATH" in reason or "not responding" in reason):
                if not adapter.auto_approves or config.allow_auto_approve:  # manual-only ones are never picked
                    looked_for.append(f"`{adapter.command_name}`")
                hint = "start it: `ollama serve`" if "not responding" in reason else f"install: {adapter.install_hint}"
                reason += f" ({hint})"
            checks.append(DoctorCheck("provider", name, "warn", f"{reason}{level}"))

    # 5. Session checkpoints: corrupt files and leftovers from an interrupted write
    ckpt_dir = workspace / ".plumbcode" / "checkpoints"
    if ckpt_dir.exists():
        files = sorted(ckpt_dir.glob("*.json"))
        corrupt = []
        for path in files:
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                corrupt.append(path.name)
        stale = [p.name for p in ckpt_dir.glob("*.tmp")]
        detail = f"{len(files) - len(corrupt)} readable session(s)"
        if corrupt:
            detail += f"; corrupt: {', '.join(corrupt)} (other sessions: `plumbcode history`)"
        if stale:
            detail += f"; {len(stale)} leftover .tmp file(s) from an interrupted write (safe to delete)"
        checks.append(DoctorCheck("sessions", "checkpoints", "warn" if (corrupt or stale) else "ok", detail))

    if not any_ready:
        checks.append(
            DoctorCheck(
                "routing",
                "eligibility",
                "warn",
                (
                    f"no provider is ready to run; looked for {', '.join(looked_for)} on PATH. "
                    if looked_for
                    else "no provider is ready to run. "
                )
                + "Install one (see the provider rows) and sign in to it once, or wait for cooldowns; "
                "`plumbcode demo` works without any provider",
            )
        )

    return DoctorReport(workspace=str(workspace), checks=checks)


def render_doctor_report(report: DoctorReport, use_color: bool = False) -> str:
    """Render a DoctorReport as a structured Unicode/ASCII table."""
    rows = [
        [c.category, c.name, c.status.upper(), c.detail]
        for c in report.checks
    ]
    summary = report.to_dict()["summary"]
    title = (
        f"PlumbCode doctor — {summary['ok']} ok, "
        f"{summary['warn']} warn, {summary['error']} error"
    )
    return render_table(
        ["Category", "Check", "Status", "Detail"],
        rows,
        title=title,
        use_color=use_color,
    )
