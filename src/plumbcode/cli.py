from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

from plumbcode import __version__, guide, mcp, reports, updater
from plumbcode.checkpoint import CheckpointStore
from plumbcode.demo import run_demo
from plumbcode.doctor import render_doctor_report, run_doctor
from plumbcode.checkpoint import WorkspaceBusyError, workspace_lock
from plumbcode.engine import ALL_UNAVAILABLE, SessionEngine
from plumbcode.git_utils import is_git_repo
from plumbcode.models import RECORD_STATUSES, CommandOutcome, ProjectConfig
from plumbcode.providers import ProviderRouter, load_config, save_config, setup_help
from plumbcode.runner import resolve_executable
from plumbcode.trust import describe as describe_trust
from plumbcode.trust import is_trusted, needs_trust, record_trust, revoke_trust
from plumbcode.ui import (
    clean_multiline,
    render_handover_replay,
    render_handover_timeline,
    render_providers_table,
    render_table,
    render_status_panel,
    render_streaming_event,
    style,
    supports_color,
)
from plumbcode.wizard import run_init_wizard


# Exit codes shared by the Plumb apps (README, "Exit codes").
EXIT_OK = 0
EXIT_NEGATIVE = 1  # ran fine; the session did not complete, was unverified, or a check failed
EXIT_USAGE = 2  # bad flags, bad or untrusted config, missing session, corrupt state
EXIT_RUNTIME = 3  # no provider CLI could start, provider network failure, I/O error, busy workspace, internal error
EXIT_INTERRUPTED = 130


def _session_exit_code(checkpoint, event_log: list[dict]) -> int:
    """Exit code for a finished `run` / `resume --run`."""
    if checkpoint.status == "completed":
        return EXIT_OK
    if any(e.get("summary") == "Provider execution interrupted" for e in event_log):
        return EXIT_INTERRUPTED  # Ctrl-C reached the provider; the runner recorded it and returned
    reason = checkpoint.pause_reason or ""
    if reason == ALL_UNAVAILABLE or reason.startswith("Network problem"):
        return EXIT_RUNTIME
    return EXIT_NEGATIVE


def _print_setup_help(router: ProviderRouter) -> None:
    """On stderr: which provider CLIs were looked for and how to install one (nothing if one is ready)."""
    text = setup_help(router)
    if text:
        sys.stdout.flush()
        print(text, file=sys.stderr)


def _workspace(value: str) -> Path:
    return Path(value).resolve()


_NO_COLOR = False  # set by main() from --no-color, so errors printed outside a command obey it too


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """argparse's layout, with bold section headings when the terminal takes colour."""

    def start_section(self, heading):
        if heading and supports_color(no_color="--no-color" in sys.argv[1:]):
            heading = style(heading[:1].upper() + heading[1:], "bold", use_color=True)
        super().start_section(heading)

    def _format_action(self, action):
        text = super()._format_action(action)
        if action.nargs == argparse.PARSER:  # drop the lone "COMMAND" row above the command list
            text = text.split("\n", 1)[1]
        return text


def _fail(message: object, code: int = EXIT_USAGE) -> int:
    """Print an actionable error to stderr and return the exit code."""
    text = str(message)
    if "No checkpoint sessions found" in text:
        text += '. Start one with: plumbcode start --goal "..." --plan "..."'
    elif text.startswith("Checkpoint not found"):
        text += ". List sessions with: plumbcode history"
    prefix = style("plumbcode: error:", "danger", "bold", use_color=not _NO_COLOR and supports_color(stream=sys.stderr))
    print(f"{prefix} {text}", file=sys.stderr)
    return code


def _use_color(args: argparse.Namespace) -> bool:
    return supports_color(no_color=getattr(args, "no_color", False))


def _unknown_provider(name: str, config: ProjectConfig) -> int:
    return _fail(f"Unknown provider: {name!r} (known: {', '.join(config.providers)})", 2)


def _parse_order(raw: str, config: ProjectConfig) -> list[str] | int:
    """Validated provider list for --order, or an exit code."""
    names = [p.strip() for p in raw.split(",") if p.strip()]
    if not names:
        return _fail("--order needs at least one provider", 2)
    for name in names:
        if name not in config.providers:
            return _unknown_provider(name, config)
    return names


def _require_trust(args: argparse.Namespace, workspace: Path, config: ProjectConfig) -> int | None:
    """Refuse to execute repo-supplied commands until the user trusts them (None = go ahead)."""
    if is_trusted(workspace, config):
        return None
    listing = describe_trust(config)
    if getattr(args, "trust", False):
        path = record_trust(workspace, config)
        print(f"Trusted this workspace's commands (recorded in {path}).", file=sys.stderr)
        return None
    if sys.stdin.isatty():
        print(f".plumbcode/config.json in {workspace} will run:\n{listing}")
        try:
            answer = input("Trust these commands and continue? [y/N] ")
        except EOFError:  # Ctrl+D / Ctrl+Z, or a terminal stdin with nothing to read: that is a no
            answer = ""
            print()
        if answer.strip().lower() in ("y", "yes"):
            record_trust(workspace, config)
            return None
        # The list is already on screen; do not print it a second time.
        return _fail("Not trusted, so nothing was run. Approve them later with `plumbcode trust`.", 2)
    return _fail(
        ".plumbcode/config.json asks PlumbCode to run commands you have not trusted yet:\n"
        f"{listing}\nReview them, then run `plumbcode trust` (or pass --trust).",
        2,
    )


def _cmd_trust(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    if args.revoke:
        print("Trust revoked." if revoke_trust(workspace) else "This workspace was not trusted.")
        return 0
    config = load_config(workspace)
    if not needs_trust(config):
        print("This config runs only the built-in provider CLIs; nothing to trust.")
        return 0
    print(f"Trusting these commands for {workspace}:\n{describe_trust(config)}")
    print(f"Recorded in {record_trust(workspace, config)}. Any change to them needs `plumbcode trust` again.")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    if args.wizard and (args.order or args.local_only):
        return _fail("--wizard asks for these settings; drop --order/--local-only.", 2)
    existing = workspace / ".plumbcode" / "config.json"
    if existing.exists() and not args.force:
        return _fail(f"PlumbCode config already exists at {existing} (use --force to replace).")
    if args.wizard:
        return _cmd_wizard(args)

    config = ProjectConfig.default()
    if args.order:
        names = _parse_order(args.order, config)
        if isinstance(names, int):
            return names
        config.provider_order = names
    if args.local_only:
        config.local_only = True
        if not args.order:
            config.provider_order = ["ollama"]
    path = save_config(workspace, config)
    print(f"Initialized PlumbCode at {path}")
    return 0


def _cmd_wizard(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    providers_path = (
        Path(args.plumbcenter_file).expanduser() if args.plumbcenter_file else None
    )
    try:
        run_init_wizard(
            workspace,
            providers_json=providers_path,
            non_interactive=args.non_interactive,
            use_color=_use_color(args),
        )
    except EOFError:
        print()
        return _fail("no answer on standard input; configuration not saved (try --non-interactive).")
    return 0


def _parse_bool(value: str) -> bool:
    return value.lower() in ("1", "true", "yes", "on")


def _cmd_config(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    config = load_config(workspace)

    if args.show or not any(
        [
            args.order,
            args.local_only is not None,
            args.cooldown,
            args.enable,
            args.disable,
            args.verify is not None,
            args.clear_cooldown,
            args.timeout,
        ]
    ):
        print(json.dumps(config.to_dict(), indent=2))
        return 0

    # Validate everything before writing anything.
    for name in (args.enable, args.disable, args.clear_cooldown):
        if name and name not in config.providers:
            return _unknown_provider(name, config)
    cooldown = timeout = None
    if args.cooldown:
        provider, seconds = args.cooldown
        if provider not in config.providers:
            return _unknown_provider(provider, config)
        if not seconds.isdigit() or int(seconds) <= 0:
            return _fail(f"--cooldown SECONDS must be a whole number above 0, got {seconds!r}", 2)
        cooldown = (provider, int(seconds))
    if args.timeout:
        provider, seconds = args.timeout
        if provider not in config.providers:
            return _unknown_provider(provider, config)
        if not seconds.isdigit():
            return _fail(f"--timeout SECONDS must be a whole number (0 = no limit), got {seconds!r}", 2)
        timeout = (provider, int(seconds))

    # A user editing a config they already trusted keeps it trusted; a repo's untrusted one does not.
    was_trusted = is_trusted(workspace, config)
    if args.verify is not None:
        # The user typed this verify command; trust it if everything else was already trusted.
        was_trusted = was_trusted or is_trusted(workspace, _without_verify(config))
    if args.order:
        names = _parse_order(args.order, config)
        if isinstance(names, int):
            return names
        config.provider_order = names
    if args.local_only is not None:
        config.local_only = _parse_bool(args.local_only)
    if args.enable:
        config.providers[args.enable].enabled = True
    if args.disable:
        config.providers[args.disable].enabled = False
    if timeout:
        config.providers[timeout[0]].timeout_seconds = timeout[1]
        print(f"Set timeout for {timeout[0]}: {timeout[1]}s" if timeout[1] else f"Removed the timeout for {timeout[0]}")
    if args.verify is not None:
        config.verify_command = args.verify.strip()
    save_config(workspace, config)
    if was_trusted and needs_trust(config):
        record_trust(workspace, config)

    if args.clear_cooldown:
        ProviderRouter(workspace, config=config).clear_cooldown(args.clear_cooldown)
        print(f"Cleared cooldown for {args.clear_cooldown}")
    if cooldown:
        ProviderRouter(workspace, config=config).mark_rate_limited(cooldown[0], cooldown_seconds=cooldown[1])
        print(f"Set cooldown for {cooldown[0]}: {cooldown[1]}s")
    return 0


def _without_verify(config: ProjectConfig) -> ProjectConfig:
    return ProjectConfig.from_dict({**config.to_dict(), "verify_command": ""})


def _cmd_providers(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    router = ProviderRouter(workspace)
    statuses = router.list_statuses(check_availability=args.check)
    if args.json:
        print(json.dumps(statuses, indent=2))
    else:
        print(
            render_providers_table(
                statuses,
                local_only=router.config.local_only,
                use_color=_use_color(args),
            )
        )
        if not args.check:
            print("ENABLED = availability not probed; add --check to test CLIs and Ollama.")
    return 0


def _cmd_start(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    engine = SessionEngine(workspace)
    if args.provider:
        if args.provider not in engine.router.config.providers:
            return _unknown_provider(args.provider, engine.router.config)
        if engine.router.eligible(args.provider) is None:
            # Never silently swap the provider the user asked for.
            return _fail(
                f"Provider {args.provider!r} is not eligible (disabled, cooling down, or blocked by local-only mode). "
                "Omit --provider to let PlumbCode pick the first eligible one.",
                2,
            )
    _ensure_git_repo(workspace)
    plan = args.plan or []
    checkpoint = engine.start_session(
        goal=args.goal,
        plan_steps=plan,
        acceptance_criteria=args.acceptance or [],
        preferred_provider=args.provider,
        next_action=args.next_action or "",
    )
    print(f"Session {checkpoint.session_id} - status={checkpoint.status}")
    if checkpoint.active_provider:
        print(f"Active provider: {checkpoint.active_provider}")
    _print_setup_help(engine.router)
    if checkpoint.pause_reason:
        print(f"Paused: {checkpoint.pause_reason}")
        return EXIT_NEGATIVE
    return EXIT_OK


def _cmd_checkpoint(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    store = CheckpointStore(workspace)
    checkpoint = store.load(args.session)

    if args.brief:
        print(clean_multiline(store.render_handover_brief(checkpoint)))
        return 0

    step_ids = {s.id for s in checkpoint.plan}
    for step_id in (args.step_done, args.step_fail):
        if step_id and step_id not in step_ids:
            return _fail(f"Unknown plan step {step_id!r} (steps: {', '.join(sorted(step_ids)) or 'none'})", 2)
    if args.record_cmd:
        if args.record_cmd[2] not in RECORD_STATUSES:
            return _fail(f"--record-cmd STATUS must be one of {', '.join(RECORD_STATUSES)}", 2)
        try:
            int(args.record_cmd[1])
        except ValueError:
            return _fail(f"--record-cmd EXIT_CODE must be a whole number, got {args.record_cmd[1]!r}", 2)

    changed = False
    if args.step_done:
        store.update_step(checkpoint, args.step_done, "completed")
        checkpoint = store.load(args.session)
        changed = True
    if args.step_fail:
        store.update_step(checkpoint, args.step_fail, "failed")
        checkpoint = store.load(args.session)
        changed = True
    if args.next_action:
        checkpoint.next_action = args.next_action
        store.save(checkpoint)
        changed = True
    if args.decision:
        checkpoint.decisions.append(args.decision)
        store.save(checkpoint)
        changed = True
    if args.record_cmd:
        cmd, exit_code, status, summary = args.record_cmd
        outcome = CommandOutcome(
            command=cmd,
            exit_code=int(exit_code),
            status=status,
            summary=summary,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        store.record_command(checkpoint, outcome)
        checkpoint = store.load(args.session)
        changed = True

    if not changed:
        print(json.dumps(checkpoint.to_dict(), indent=2))
    else:
        print(f"Updated checkpoint {checkpoint.session_id}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    store = CheckpointStore(workspace)
    checkpoint = store.load(args.session)
    if args.json:
        print(json.dumps(status_payload(checkpoint), indent=2))
    else:
        print(render_status_panel(checkpoint, use_color=_use_color(args)))
    return 0


def status_payload(checkpoint) -> dict:
    """`status --json` and the MCP `session_status` tool."""
    return {
        "session_id": checkpoint.session_id,
        "status": checkpoint.status,
        "verified": checkpoint.verified,
        "active_provider": checkpoint.active_provider,
        "pause_reason": checkpoint.pause_reason,
        "goal": checkpoint.goal,
        "next_action": checkpoint.next_action,
        "plan_completed": sum(1 for s in checkpoint.plan if s.status == "completed"),
        "plan_total": len(checkpoint.plan),
        "handovers": len(checkpoint.handover_history),
    }


def _cmd_timeline(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    store = CheckpointStore(workspace)
    checkpoint = store.load(args.session)

    if args.json:
        payload = {
            "session_id": checkpoint.session_id,
            "status": checkpoint.status,
            "active_provider": checkpoint.active_provider,
            "handover_history": [e.to_dict() for e in checkpoint.handover_history],
            "command_outcomes": [c.to_dict() for c in checkpoint.command_outcomes],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(render_handover_timeline(checkpoint, use_color=_use_color(args)))
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    store = CheckpointStore(_workspace(args.workspace))
    sessions = sorted(store.list_sessions(), key=lambda cp: cp.updated_at, reverse=True)
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "session_id": cp.session_id,
                        "status": cp.status,
                        "verified": cp.verified,
                        "active_provider": cp.active_provider,
                        "handovers": len(cp.handover_history),
                        "plan_completed": sum(1 for s in cp.plan if s.status == "completed"),
                        "plan_total": len(cp.plan),
                        "updated_at": cp.updated_at,
                        "goal": cp.goal,
                    }
                    for cp in sessions
                ],
                indent=2,
            )
        )
        return 0
    if not sessions:
        print('No sessions yet. Start one with: plumbcode start --goal "..." --plan "..."')
        return 0
    rows = [
        [
            cp.session_id,
            cp.display_status.upper(),
            cp.active_provider or "-",
            str(len(cp.handover_history)),
            f"{sum(1 for s in cp.plan if s.status == 'completed')}/{len(cp.plan)}",
            cp.updated_at[:19].replace("T", " "),
            cp.goal[:48] + ("..." if len(cp.goal) > 48 else ""),
        ]
        for cp in sessions
    ]
    print(
        render_table(
            ["Session", "Status", "Provider", "Handovers", "Plan", "Updated (UTC)", "Goal"],
            rows,
            title=f"PlumbCode sessions ({len(rows)}, newest first)",
            use_color=_use_color(args),
        )
    )
    print("Details: plumbcode timeline --session ID   Continue: plumbcode resume --session ID")
    return 0


def _cmd_handover(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    engine = SessionEngine(workspace)
    refused = _require_trust(args, workspace, engine.router.config)  # hooks run on handover
    if refused is not None:
        return refused
    checkpoint, provider = engine.handover(
        session_id=args.session,
        reason=args.reason,
        cooldown_seconds=args.cooldown,
        mark_limited=not args.no_limit,
    )
    if provider:
        print(f"Handed over to {provider.name}")
        return EXIT_OK
    print(f"Session paused: {checkpoint.pause_reason}")
    return EXIT_NEGATIVE


def _pick_session_interactive(store: CheckpointStore, use_color: bool) -> tuple[bool, str | None]:
    sessions = store.list_sessions()
    if not sessions:
        return True, None
    if len(sessions) == 1:
        return True, sessions[0].session_id
    print("Available PlumbCode sessions:")
    for idx, cp in enumerate(sessions, start=1):
        goal_preview = cp.goal[:60] + ("..." if len(cp.goal) > 60 else "")
        print(f"  [{idx}] {cp.session_id} ({cp.status} @ {cp.active_provider or 'none'}) - {goal_preview}")
    choice = input(f"Select session [1-{len(sessions)}, default {len(sessions)}, q to cancel]: ").strip()
    if not choice:
        return True, sessions[-1].session_id
    if choice.lower() in ("q", "quit", "exit"):
        print("Interactive resume cancelled.")
        return False, ""
    try:
        index = int(choice)
        if 1 <= index <= len(sessions):
            return True, sessions[index - 1].session_id
    except ValueError:
        pass
    _fail(f"invalid session selection: {choice!r} (expected 1-{len(sessions)} or 'q').")
    return False, None


def _cmd_resume(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    router = ProviderRouter(workspace)
    engine = SessionEngine(workspace, router=router)
    use_color = _use_color(args)

    session_id = args.session
    provider_override = args.provider
    if getattr(args, "interactive", False):
        try:
            if not session_id:
                ok, session_id = _pick_session_interactive(engine.store, use_color=use_color)
                if not ok:
                    # "" = the user cancelled with q; None = an invalid answer (already reported).
                    return EXIT_OK if session_id == "" else EXIT_USAGE
            if not provider_override:
                statuses = router.list_statuses()
                print(render_providers_table(statuses, local_only=router.config.local_only, use_color=use_color))
                entered = input("Provider override (Enter to keep/auto-select, q to cancel): ").strip()
                if entered.lower() in ("q", "quit", "exit"):
                    print("Interactive resume cancelled.")
                    return EXIT_OK
                if entered:
                    provider_override = entered
        except EOFError:
            print()
            return _fail("no answer on standard input; nothing was resumed.")

    if provider_override and provider_override not in router.config.providers:
        return _unknown_provider(provider_override, router.config)
    if provider_override and engine.router.eligible(provider_override) is None:
        # Never silently swap the provider the user asked for.
        row = next(r for r in router.list_statuses() if r["name"] == provider_override) if (
            provider_override in router.config.provider_order
        ) else {"reason": "not in provider_order"}
        return _fail(
            f"Provider {provider_override!r} is not eligible ({row['reason'] or 'unavailable'}). "
            "Omit --provider to let PlumbCode pick the next eligible one.",
            2,
        )

    existing_cp = engine.store.load(session_id)

    run = getattr(args, "run", False)
    if existing_cp.status == "completed":
        if getattr(args, "replay", False) or getattr(args, "interactive", False):
            print(render_handover_replay(existing_cp, use_color=use_color))
        print(f"Session {existing_cp.session_id} is already completed; nothing to resume.")
        return EXIT_OK
    if run:
        refused = _require_trust(args, workspace, router.config)
        if refused is not None:
            return refused

    # --run saves the re-checked session, so take the run lock before that save.
    with workspace_lock(workspace) if run else contextlib.nullcontext():
        # Without --run this only shows the brief: the saved session is left untouched.
        checkpoint, provider, brief = engine.resume_session(
            session_id=existing_cp.session_id,
            provider_override=provider_override,
            persist=run,
        )

        if getattr(args, "replay", False) or getattr(args, "interactive", False):
            print(render_handover_replay(checkpoint, use_color=use_color))
            print("")

        if provider:
            if run:
                print(f"Resumed with provider {provider.name}")
                final_cp, event_log = engine.run_with_handover(
                    checkpoint,
                    router.get_adapters(),
                    max_handovers=getattr(args, "max_handovers", 4),
                    on_event=_stream_printer(args.stream, use_color),
                )
                print(render_handover_timeline(final_cp, use_color=use_color))
                if final_cp.pause_reason == ALL_UNAVAILABLE:
                    _print_setup_help(router)
                return _session_exit_code(final_cp, event_log)
            print(f"Would continue with provider {provider.name} (nothing changed; add --run to execute).")
            print(clean_multiline(brief))
        else:
            print(f"Session remains paused: {checkpoint.pause_reason}")
        return EXIT_OK if provider else EXIT_NEGATIVE


def _stream_printer(enabled: bool, use_color: bool):
    """`--stream`: print each run event as it happens (None = stay quiet)."""
    if not enabled:
        return None
    return lambda ev: print(render_streaming_event(ev, use_color=use_color), flush=True)


def run_session(engine, checkpoint, *, resume=False, provider=None, max_handovers=4, on_event=None, on_not_active=None):
    """`run` (and, with resume=True, `resume --run`) without the printing; the TUI uses it too.

    Takes the run lock before re-checking the session, because the re-check saves it.
    """
    with workspace_lock(engine.workspace_dir):
        # run_with_handover trusts the stored provider, so re-check eligibility here:
        # local-only mode, enabled flags, or cooldowns may have changed since.
        if resume or checkpoint.status == "active":
            checkpoint, _, _ = engine.resume_session(session_id=checkpoint.session_id, provider_override=provider)
        if checkpoint.status != "active" and on_not_active is not None:
            on_not_active(checkpoint)
        return engine.run_with_handover(
            checkpoint, engine.router.get_adapters(), max_handovers=max_handovers, on_event=on_event
        )


def _cmd_run(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    router = ProviderRouter(workspace)
    engine = SessionEngine(workspace, router=router)
    use_color = _use_color(args)
    checkpoint = engine.store.load(args.session)
    refused = _require_trust(args, workspace, router.config)
    if refused is not None:
        return refused

    def not_active(cp) -> None:
        hint = f"Session is {cp.status}; nothing was executed."
        if cp.status == "paused":
            hint += " Verify the workspace, then use `plumbcode resume`."
        print(hint, file=sys.stderr)

    final_cp, event_log = run_session(
        engine,
        checkpoint,
        max_handovers=args.max_handovers,
        on_event=_stream_printer(args.stream and not args.json, use_color),
        on_not_active=not_active,
    )
    if args.json:
        print(json.dumps({"checkpoint": final_cp.to_dict(), "event_log": event_log}, indent=2))
    else:
        print(render_handover_timeline(final_cp, use_color=use_color))
    if final_cp.pause_reason == ALL_UNAVAILABLE:
        _print_setup_help(router)
    return _session_exit_code(final_cp, event_log)


def _cmd_demo(args: argparse.Namespace) -> int:
    demo_dir = Path(args.dir).resolve() if args.dir else None
    try:
        summary = run_demo(
            demo_dir=demo_dir,
            keep=args.keep,
            local_only=args.local_only,
            as_json=args.json,
            use_color=_use_color(args),
        )
    except ValueError as exc:
        return _fail(exc)
    except FileNotFoundError as exc:  # git missing: an environment problem, not a usage error
        return _fail(exc, EXIT_RUNTIME)
    return EXIT_OK if summary["ok"] else EXIT_NEGATIVE


def _cmd_doctor(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    pc_path = Path(args.plumbcenter_file).expanduser() if args.plumbcenter_file else None
    report = run_doctor(
        workspace,
        providers_json=pc_path,
        probe_endpoints=args.probe_endpoints,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(render_doctor_report(report, use_color=_use_color(args)))
    return 0 if report.ok else 1


def _cmd_report(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    data = reports.build(workspace, session_id=args.session)
    if args.out:
        if args.output or args.format != "text":
            return _fail("--out writes every format into a folder; drop --format/--output.")
        for path in reports.write_all(data, Path(args.out)):
            print(f"Wrote {path}")
        return 0
    content = reports.render(data, args.format)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        print(f"Wrote {args.format} report to {out_path}")
    else:
        print(content)
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    if args.mcp_command == "setup":
        return mcp.setup(args.client, args.print_only)
    return mcp.serve()


def _cmd_skill(args: argparse.Namespace) -> int:
    if args.skill_command == "install":
        return mcp.skill_install()
    print(mcp.SKILL_FILE)
    return 0


def _cmd_guide(args: argparse.Namespace) -> int:
    return guide.run(args.topic, print_all=args.print_all, use_color=_use_color(args))


TUI_INSTALL_HINT = 'the full-screen app needs the optional "tui" extra. Install it with: pip install "plumbcode[tui]"'


def _cmd_tui(args: argparse.Namespace) -> int:
    try:
        from plumbcode import tui
    except ImportError as exc:
        if (exc.name or "").split(".")[0] not in ("textual", "rich"):
            raise
        return _fail(TUI_INSTALL_HINT, EXIT_RUNTIME)
    return tui.run(_workspace(args.workspace))


def _cmd_update_check(args: argparse.Namespace) -> int:
    if args.off or args.on:
        path = updater.set_enabled(bool(args.on))
        print(f"Automatic update check turned {'on' if args.on else 'off'} ({path}).")
        return 0
    if args.status:
        print(updater.status_text())
        return 0
    try:
        record = updater.check_now()
    except updater.UpdateError as exc:
        return _fail(f"update check failed: {exc}", EXIT_RUNTIME)
    if record["latest"] is None:
        print(f"No PlumbCode release found on GitHub; you have {__version__}.")
    else:
        print(updater.notice(record["latest"]) or f"PlumbCode {__version__} is up to date (latest release {record['latest']}).")
    return 0


def _ensure_git_repo(workspace: Path) -> None:
    """`start` only: `git init` a folder that is not inside any repository yet (never a nested one)."""
    git = resolve_executable("git", workspace)
    if not git or is_git_repo(workspace):
        return
    subprocess.run([git, "init"], cwd=workspace, capture_output=True, check=False)
    print(f"Initialized a Git repository in {workspace} so PlumbCode can capture diffs.", file=sys.stderr)


def _non_negative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(f"expected a whole number 0 or more, got {value!r}")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plumbcode",
        description=(
            "Keep a coding session alive when an AI coding CLI hits its usage limit: "
            "checkpoint the goal, plan, git diff and test evidence, then hand over to the next provider."
        ),
        epilog=(
            "Try it:  plumbcode demo        (simulated providers, no accounts)\n"
            "App:     plumbcode tui         (full-screen terminal app; pip install \"plumbcode[tui]\")\n"
            "Set up:  plumbcode wizard && plumbcode doctor\n"
            'Use it:  plumbcode start --goal "Fix the parser" --plan "Reproduce" --plan "Fix" && plumbcode run --stream\n'
            "From an AI app or agent:  plumbcode mcp setup  (Claude, Cursor, VS Code, Codex, Gemini CLI, OpenCode)\n"
            "Exit codes (shared by all Plumb apps): 0 ok, 1 the session did not complete (or is unverified) or doctor found a problem, "
            "2 bad input, config or untrusted config, no session, corrupt state; "
            "3 no provider CLI could start, provider network failure, I/O error, busy workspace; 130 interrupted."
        ),
        formatter_class=_HelpFormatter,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--workspace",
        default=".",
        help="Git workspace directory (default: current directory)",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Show the traceback when PlumbCode fails (or set PLUMB_DEBUG=1)",
    )
    sub = parser.add_subparsers(dest="command", required=True, title="commands", metavar="COMMAND")
    # The global flags also work after the subcommand (`plumbcode status --workspace X`).
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--debug", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    def add(*a, **k):
        k.setdefault("description", k.get("help"))  # `plumbcode <cmd> --help` says what <cmd> does
        k.setdefault("formatter_class", _HelpFormatter)
        return sub.add_parser(*a, parents=[common], **k)

    trust_help = "Trust the commands in .plumbcode/config.json (command, extra_args, verify_command, hooks) and run them"

    p_init = add("init", help="Initialize .plumbcode configuration")
    p_init.add_argument("--order", help="Comma-separated provider order")
    p_init.add_argument("--local-only", action="store_true", help="Only ever route to local providers (Ollama)")
    p_init.add_argument("--force", action="store_true", help="Replace an existing config")
    p_init.add_argument("--wizard", action="store_true", help="Launch interactive setup wizard")
    p_init.add_argument("--plumbcenter-file", metavar="PATH", help="Path to PlumbCenter providers.json")
    p_init.add_argument("--non-interactive", action="store_true", help="Accept wizard defaults without prompting")
    p_init.set_defaults(func=_cmd_init)

    p_wizard = add(
        "wizard",
        help="Interactive setup wizard (reads ~/.plumbnote/providers.json or PLUMBNOTE_HOME)",
    )
    p_wizard.add_argument("--plumbcenter-file", metavar="PATH", help="Path to PlumbCenter providers.json")
    p_wizard.add_argument("--non-interactive", action="store_true", help="Accept defaults without prompting")
    p_wizard.set_defaults(func=_cmd_wizard)

    p_config = add("config", help="View or update project configuration")
    p_config.add_argument("--show", action="store_true", help="Print the current config as JSON (default)")
    p_config.add_argument("--order", help="Comma-separated provider order")
    p_config.add_argument("--local-only", metavar="true|false", help="Turn local-only routing on or off")
    p_config.add_argument(
        "--cooldown",
        nargs=2,
        metavar=("PROVIDER", "SECONDS"),
        help="Mark provider as cooling down",
    )
    p_config.add_argument(
        "--timeout",
        nargs=2,
        metavar=("PROVIDER", "SECONDS"),
        help="Stop a provider run after SECONDS (0 = no limit; default 7200)",
    )
    p_config.add_argument("--clear-cooldown", metavar="PROVIDER", help="Make a cooling-down provider eligible again")
    p_config.add_argument(
        "--verify",
        metavar="COMMAND",
        help='Test command PlumbCode runs itself at a limit and after completion, e.g. "pytest -q" ("" to unset)',
    )
    p_config.add_argument("--enable", metavar="PROVIDER", help="Enable a provider")
    p_config.add_argument("--disable", metavar="PROVIDER", help="Disable a provider")
    p_config.set_defaults(func=_cmd_config)

    p_providers = add("providers", help="List provider routing status")
    p_providers.add_argument("--check", action="store_true", help="Probe CLI/server availability")
    p_providers.add_argument("--json", action="store_true", help="Machine-readable output")
    p_providers.set_defaults(func=_cmd_providers)

    p_start = add("start", help="Start a new PlumbCode session")
    p_start.add_argument("--goal", required=True, help="What the session should achieve")
    p_start.add_argument("--plan", action="append", default=[], metavar="STEP", help="A plan step (repeatable, in order)")
    p_start.add_argument("--acceptance", action="append", default=[], metavar="CRITERION", help="An acceptance criterion (repeatable)")
    p_start.add_argument("--provider", metavar="NAME", help="Preferred first provider (default: first eligible in the order)")
    p_start.add_argument("--next-action", default="", metavar="TEXT", help="The first thing the provider should do")
    p_start.set_defaults(func=_cmd_start)

    p_cp = add("checkpoint", help="Inspect or update a session checkpoint")
    p_cp.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_cp.add_argument("--brief", action="store_true", help="Print the handover brief the next provider would receive")
    p_cp.add_argument("--step-done", metavar="ID", help="Mark a plan step completed (e.g. step-0)")
    p_cp.add_argument("--step-fail", metavar="ID", help="Mark a plan step failed")
    p_cp.add_argument("--next-action", metavar="TEXT", help="Set the next action")
    p_cp.add_argument("--decision", metavar="TEXT", help="Record a decision for whoever continues")
    p_cp.add_argument(
        "--record-cmd",
        nargs=4,
        metavar=("CMD", "EXIT_CODE", "STATUS", "SUMMARY"),
        help="Record a command result as evidence (STATUS: passed, failed, interrupted)",
    )
    p_cp.set_defaults(func=_cmd_checkpoint)

    p_status = add("status", help="Show session status")
    p_status.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_status.add_argument("--json", action="store_true", help="Machine-readable output")
    p_status.set_defaults(func=_cmd_status)

    p_timeline = add("timeline", help="Show visual handover timeline")
    p_timeline.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_timeline.add_argument("--json", action="store_true", help="Machine-readable output")
    p_timeline.set_defaults(func=_cmd_timeline)

    p_history = add("history", help="List all sessions in this workspace, newest first")
    p_history.add_argument("--json", action="store_true", help="Machine-readable output")
    p_history.set_defaults(func=_cmd_history)

    p_handover = add("handover", help="Hand session to the next provider")
    p_handover.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_handover.add_argument("--reason", default="usage limit reached", help="Why the session is being handed over")
    p_handover.add_argument("--cooldown", type=int, metavar="SECONDS", help="Cooldown for the current provider (default: its configured cooldown)")
    p_handover.add_argument("--no-limit", action="store_true", help="Hand over without putting the current provider on cooldown")
    p_handover.add_argument("--trust", action="store_true", help=trust_help)
    p_handover.set_defaults(func=_cmd_handover)

    p_resume = add("resume", help="Resume a paused session with optional handover replay")
    p_resume.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_resume.add_argument("--provider", metavar="NAME", help="Resume with this provider (must be enabled and not cooling down)")
    p_resume.add_argument("--replay", action="store_true", help="Display full handover replay before resuming")
    p_resume.add_argument("--interactive", action="store_true", help="Interactively pick session and provider with replay")
    p_resume.add_argument("--run", action="store_true", help="Immediately execute the resumed session")
    p_resume.add_argument("--stream", action="store_true", help="Stream live progress lines while running")
    p_resume.add_argument("--trust", action="store_true", help=trust_help)
    p_resume.add_argument("--max-handovers", type=_non_negative_int, default=4, metavar="N", help="Pause after N automatic handovers (default: 4)")
    p_resume.set_defaults(func=_cmd_resume)

    p_run = add("run", help="Run active session with automatic provider handover")
    p_run.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_run.add_argument("--trust", action="store_true", help=trust_help)
    p_run.add_argument("--max-handovers", type=_non_negative_int, default=4, metavar="N", help="Pause after N automatic handovers (default: 4)")
    p_run.add_argument("--stream", action="store_true", help="Stream live progress lines during execution")
    p_run.add_argument("--json", action="store_true", help="Machine-readable output")
    p_run.set_defaults(func=_cmd_run)

    p_demo = add(
        "demo",
        help="Run the end-to-end handover demo (SIMULATED providers, real repo and tests, no accounts)",
    )
    p_demo.add_argument("--dir", metavar="PATH", help="Create the demo repo here (must be new or empty; default: a temp dir)")
    p_demo.add_argument("--keep", action="store_true", help="Keep the demo repo for inspection")
    p_demo.add_argument("--local-only", action="store_true", help="Run the local-only variant (single simulated local provider)")
    p_demo.add_argument("--json", action="store_true", help="Machine-readable output")
    p_demo.set_defaults(func=_cmd_demo)

    p_doctor = add(
        "doctor",
        help="Verify Git workspace, ~/.plumbnote/providers.json, keyring credentials, and provider/quota health",
    )
    p_doctor.add_argument("--plumbcenter-file", metavar="PATH", help="Path to PlumbCenter providers.json")
    p_doctor.add_argument("--probe-endpoints", action="store_true", help="Probe configured HTTP(S) endpoints")
    p_doctor.add_argument("--json", action="store_true", help="Machine-readable output")
    p_doctor.set_defaults(func=_cmd_doctor)

    p_trust = add(
        "trust",
        help="Review and trust the commands this workspace's .plumbcode/config.json runs",
    )
    p_trust.add_argument("--revoke", action="store_true", help="Forget the trust given to this workspace")
    p_trust.set_defaults(func=_cmd_trust)

    p_report = add(
        "report",
        help="Export the session ledger and each session's result (text, JSON, Markdown, HTML or JUnit XML)",
    )
    p_report.add_argument("--session", metavar="ID", help="Filter report to one session ID")
    p_report.add_argument("--format", choices=reports.FORMATS, default="text")
    p_report.add_argument("--output", metavar="PATH", help="Write report to a file instead of stdout")
    p_report.add_argument(
        "--out", metavar="DIR", help="Write report.html, report.json, junit.xml and report.md into DIR"
    )
    p_report.set_defaults(func=_cmd_report)

    p_mcp = add(
        "mcp",
        help="Run the read-only MCP server (stdio) for Claude, Cursor, VS Code and terminal agents",
    )
    mcp_sub = p_mcp.add_subparsers(dest="mcp_command", metavar="{setup}")
    p_setup = mcp_sub.add_parser(
        "setup",
        help="Connect a client to the MCP server (no --client: show what each client needs)",
        description="Connect a client to PlumbCode's MCP server. Without --client nothing is changed.",
    )
    p_setup.add_argument("--client", choices=mcp.CLIENTS, help="Client to connect")
    p_setup.add_argument("--print", dest="print_only", action="store_true", help="Print the JSON entry; write nothing")
    p_mcp.set_defaults(func=_cmd_mcp)

    p_skill = add("skill", help="Install or locate the PlumbCode skill for Claude")
    skill_sub = p_skill.add_subparsers(dest="skill_command", required=True, metavar="{install,path}")
    skill_sub.add_parser("install", help="Copy the skill to ~/.claude/skills/plumbcode/ (Claude Code)")
    skill_sub.add_parser("path", help="Print where the packaged SKILL.md is (zip it to upload to Claude)")
    p_skill.set_defaults(func=_cmd_skill)

    p_guide = add("guide", help="Step-by-step guides for the main workflows (no topic: list them)")
    p_guide.add_argument("topic", nargs="?", choices=list(guide.TOPICS), metavar="TOPIC",
                         help="One of: " + ", ".join(guide.TOPICS))
    p_guide.add_argument("--print", dest="print_all", action="store_true",
                         help="Print every step at once instead of one step per Enter")
    p_guide.set_defaults(func=_cmd_guide)

    p_tui = add("tui", help='Full-screen terminal app: session, agents, live output, diff and tests (needs plumbcode[tui])')
    p_tui.set_defaults(func=_cmd_tui)

    p_update = add(
        "update-check",
        help="Check GitHub for a newer PlumbCode release now, or turn the daily check on or off",
    )
    toggle = p_update.add_mutually_exclusive_group()
    toggle.add_argument("--off", action="store_true", help="Turn the automatic daily check off")
    toggle.add_argument("--on", action="store_true", help="Turn the automatic daily check back on")
    toggle.add_argument("--status", action="store_true", help="Show whether the check is on and when it last ran")
    p_update.set_defaults(func=_cmd_update_check)

    return parser


def _tolerate_unencodable_output() -> None:
    """Never crash on a legacy console code page (e.g. cp1252 pipes on Windows)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def _debug_enabled(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "debug", False)) or os.environ.get("PLUMB_DEBUG", "") not in ("", "0")


def tui_main() -> int:
    """The `plumbcode-tui` script: `plumbcode tui` with any global flags passed through."""
    return main([*sys.argv[1:], "tui"])


def main(argv: list[str] | None = None) -> int:
    _tolerate_unencodable_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    global _NO_COLOR
    _NO_COLOR = bool(getattr(args, "no_color", False))
    if updater.should_auto_check(args.command):
        updater.start_background_check()  # daemon thread: never delays or blocks the command
    try:
        code = int(args.func(args))
        if updater.should_auto_check(args.command):
            message = updater.cached_notice()
            if message:
                print(message, file=sys.stderr)
        return code
    except KeyboardInterrupt:
        print("\nInterrupted. Checkpoints are written atomically; continue with `plumbcode resume`.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception as exc:
        if _debug_enabled(args):
            traceback.print_exc()
        if isinstance(exc, WorkspaceBusyError):
            return _fail(exc, EXIT_RUNTIME)
        if isinstance(exc, (FileNotFoundError, ValueError)):
            # A missing session, or corrupt .plumbcode JSON: the message names the file and how to recover.
            return _fail(exc, EXIT_USAGE)
        if isinstance(exc, OSError):
            return _fail(f"{exc} (re-run with --debug for details)", EXIT_RUNTIME)
        return _fail(
            f"internal error: {type(exc).__name__}: {exc} (re-run with --debug and report it)", EXIT_RUNTIME
        )
