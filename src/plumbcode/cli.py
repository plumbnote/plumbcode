from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from plumbcode import __version__
from plumbcode.checkpoint import CheckpointStore
from plumbcode.demo import run_demo
from plumbcode.doctor import render_doctor_report, run_doctor
from plumbcode.engine import SessionEngine
from plumbcode.ledger import LedgerStore
from plumbcode.models import CommandOutcome, ProjectConfig
from plumbcode.providers import ProviderRouter, load_config, save_config
from plumbcode.runner import resolve_executable
from plumbcode.ui import (
    render_handover_replay,
    render_handover_timeline,
    render_providers_table,
    render_table,
    render_status_panel,
    render_streaming_event,
    supports_color,
)
from plumbcode.wizard import run_init_wizard


def _workspace(value: str) -> Path:
    return Path(value).resolve()


def _fail(message: object, code: int = 1) -> int:
    """Print an actionable error to stderr and return the exit code."""
    text = str(message)
    if "No checkpoint sessions found" in text:
        text += '. Start one with: plumbcode start --goal "..." --plan "..."'
    elif text.startswith("Checkpoint not found"):
        text += ". List sessions with: plumbcode history"
    print(f"plumbcode: error: {text}", file=sys.stderr)
    return code


def _use_color(args: argparse.Namespace) -> bool:
    return supports_color(no_color=getattr(args, "no_color", False))


def _cmd_init(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    if args.wizard:
        if args.order or args.local_only:
            print("--wizard asks for these settings; drop --order/--local-only.")
            return 1
        existing = workspace / ".plumbcode" / "config.json"
        if existing.exists() and not args.force:
            print(f"PlumbCode config already exists at {existing} (use --force to replace).")
            return 1
        return _cmd_wizard(args)

    existing = workspace / ".plumbcode" / "config.json"
    if existing.exists() and not args.force:
        print(f"PlumbCode config already exists at {existing} (use --force to replace).")
        return 1

    config = ProjectConfig.default()
    if args.order:
        names = [p.strip() for p in args.order.split(",") if p.strip()]
        for name in names:
            if name not in config.providers:
                return _fail(f"Unknown provider: {name} (known: {', '.join(config.providers)})")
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
    except (EOFError, KeyboardInterrupt):
        print()
        print("Setup cancelled; configuration not saved (try --non-interactive).")
        return 1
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
        ]
    ):
        print(json.dumps(config.to_dict(), indent=2))
        return 0

    if args.order:
        config.provider_order = [p.strip() for p in args.order.split(",") if p.strip()]
    if args.local_only is not None:
        config.local_only = _parse_bool(args.local_only)
    if args.enable:
        name = args.enable
        if name in config.providers:
            config.providers[name].enabled = True
        else:
            return _fail(f"Unknown provider: {name} (known: {', '.join(config.providers)})")
    if args.disable:
        name = args.disable
        if name in config.providers:
            config.providers[name].enabled = False
        else:
            return _fail(f"Unknown provider: {name} (known: {', '.join(config.providers)})")

    if args.verify is not None:
        config.verify_command = args.verify.strip()
    save_config(workspace, config)

    if args.clear_cooldown:
        if args.clear_cooldown not in config.providers:
            return _fail(f"Unknown provider: {args.clear_cooldown} (known: {', '.join(config.providers)})")
        ProviderRouter(workspace, config=config).clear_cooldown(args.clear_cooldown)
        print(f"Cleared cooldown for {args.clear_cooldown}")
    if args.cooldown:
        provider, seconds = args.cooldown
        router = ProviderRouter(workspace, config=config)
        router.mark_rate_limited(provider, cooldown_seconds=int(seconds))
        print(f"Set cooldown for {provider}: {seconds}s")
    return 0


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
            print("Availability not probed; add --check to test CLIs and Ollama.")
    return 0


def _cmd_start(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    engine = SessionEngine(workspace)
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
    if checkpoint.pause_reason:
        print(f"Paused: {checkpoint.pause_reason}")
    return 0


def _cmd_checkpoint(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    store = CheckpointStore(workspace)
    try:
        checkpoint = store.load(args.session)
    except FileNotFoundError as exc:
        return _fail(exc)

    if args.brief:
        print(store.render_handover_brief(checkpoint))
        return 0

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
    try:
        checkpoint = store.load(args.session)
    except FileNotFoundError as exc:
        return _fail(exc)

    payload = {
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
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(render_status_panel(checkpoint, use_color=_use_color(args)))
    return 0


def _cmd_timeline(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    store = CheckpointStore(workspace)
    try:
        checkpoint = store.load(args.session)
    except FileNotFoundError as exc:
        return _fail(exc)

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
    checkpoint, provider = engine.handover(
        session_id=args.session,
        reason=args.reason,
        cooldown_seconds=args.cooldown,
        mark_limited=not args.no_limit,
    )
    if provider:
        print(f"Handed over to {provider.name}")
    else:
        print(f"Session paused: {checkpoint.pause_reason}")
    return 0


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
        return False, None
    try:
        index = int(choice)
        if 1 <= index <= len(sessions):
            return True, sessions[index - 1].session_id
    except ValueError:
        pass
    print(f"Invalid session selection: {choice!r} (expected 1-{len(sessions)} or 'q').")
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
                    return 1
            if not provider_override:
                statuses = router.list_statuses()
                print(render_providers_table(statuses, local_only=router.config.local_only, use_color=use_color))
                entered = input("Provider override (Enter to keep/auto-select, q to cancel): ").strip()
                if entered.lower() in ("q", "quit", "exit"):
                    print("Interactive resume cancelled.")
                    return 1
                if entered:
                    provider_override = entered
        except (EOFError, KeyboardInterrupt):
            print("\nInteractive resume cancelled.")
            return 1

    if provider_override and provider_override not in router.config.providers:
        known = ", ".join(router.config.providers.keys())
        return _fail(f"Unknown provider: {provider_override!r} (known: {known})")
    if provider_override and engine._provider_eligible(provider_override) is None:
        # Never silently swap the provider the user asked for.
        row = next(r for r in router.list_statuses() if r["name"] == provider_override) if (
            provider_override in router.config.provider_order
        ) else {"reason": "not in provider_order"}
        return _fail(
            f"Provider {provider_override!r} is not eligible ({row['reason'] or 'unavailable'}). "
            "Omit --provider to let PlumbCode pick the next eligible one."
        )

    try:
        existing_cp = engine.store.load(session_id)
    except FileNotFoundError as exc:
        return _fail(exc)

    if getattr(args, "run", False) and existing_cp.status == "completed":
        if getattr(args, "replay", False) or getattr(args, "interactive", False):
            print(render_handover_replay(existing_cp, use_color=use_color))
        print(f"Session {existing_cp.session_id} is already completed; nothing was executed.")
        return 0

    checkpoint, provider, brief = engine.resume_session(
        session_id=existing_cp.session_id,
        provider_override=provider_override,
    )

    if getattr(args, "replay", False) or getattr(args, "interactive", False):
        print(render_handover_replay(checkpoint, use_color=use_color))
        print("")

    if provider:
        print(f"Resumed with provider {provider.name}")
        if getattr(args, "run", False):
            on_event = (
                (lambda ev: print(render_streaming_event(ev, use_color=use_color), flush=True))
                if getattr(args, "stream", False)
                else None
            )
            final_cp, _ = engine.run_with_handover(
                checkpoint,
                router.get_adapters(),
                max_handovers=getattr(args, "max_handovers", 4),
                on_event=on_event,
            )
            print(render_handover_timeline(final_cp, use_color=use_color))
            return 0 if final_cp.status == "completed" else 1
        print(brief)
    else:
        print(f"Session remains paused: {checkpoint.pause_reason}")
    return 0 if provider else 1


def _cmd_run(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    router = ProviderRouter(workspace)
    engine = SessionEngine(workspace, router=router)
    use_color = _use_color(args)
    try:
        checkpoint = engine.store.load(args.session)
    except FileNotFoundError as exc:
        return _fail(exc)

    # run_with_handover trusts the stored provider, so re-check eligibility here:
    # local-only mode, enabled flags, or cooldowns may have changed since.
    if checkpoint.status == "active":
        checkpoint, _, _ = engine.resume_session(session_id=checkpoint.session_id)

    if checkpoint.status != "active":
        hint = f"Session is {checkpoint.status}; nothing was executed."
        if checkpoint.status == "paused":
            hint += " Verify the workspace, then use `plumbcode resume`."
        print(hint, file=sys.stderr)

    on_event = (
        (lambda ev: print(render_streaming_event(ev, use_color=use_color), flush=True))
        if (not args.json and getattr(args, "stream", False))
        else None
    )
    final_cp, event_log = engine.run_with_handover(
        checkpoint,
        router.get_adapters(),
        max_handovers=args.max_handovers,
        on_event=on_event,
    )
    if args.json:
        print(json.dumps({"checkpoint": final_cp.to_dict(), "event_log": event_log}, indent=2))
    else:
        print(render_handover_timeline(final_cp, use_color=use_color))
    return 0 if final_cp.status == "completed" else 1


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
        print(f"plumbcode demo: {exc}", file=sys.stderr)
        return 2
    return 0 if summary["ok"] else 1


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
    ledger = LedgerStore(workspace)
    fmt = args.format
    if fmt == "json":
        content = ledger.export_json(session_id=args.session)
    elif fmt == "markdown":
        content = ledger.export_markdown(session_id=args.session)
    else:
        summary = ledger.summarize(session_id=args.session)
        lines = [
            f"PlumbCode usage & handover report ({summary['total_sessions']} session(s), {summary['total_events']} event(s))",
            f"  Handovers:       {summary['handovers']}",
            f"  Total cooldown:  {summary['total_cooldown_seconds']}s",
            f"  Hook runs:       {summary['hook_runs']}",
        ]
        if summary["provider_runs"]:
            runs_str = ", ".join(f"{k}={v}" for k, v in sorted(summary["provider_runs"].items()))
            lines.append(f"  Provider runs:   {runs_str}")
        if summary["quota_limits"]:
            ql_str = ", ".join(f"{k}={v}" for k, v in sorted(summary["quota_limits"].items()))
            lines.append(f"  Quota limits:    {ql_str}")
        content = "\n".join(lines)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        print(f"Wrote {fmt} report to {out_path}")
    else:
        print(content)
    return 0


def _ensure_git_repo(workspace: Path) -> None:
    if (workspace / ".git").exists():
        return
    git = resolve_executable("git", workspace)
    if git:
        subprocess.run([git, "init"], cwd=workspace, capture_output=True, check=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plumbcode",
        description=(
            "Keep a coding session alive when an AI coding CLI hits its usage limit: "
            "checkpoint the goal, plan, git diff and test evidence, then hand over to the next provider."
        ),
        epilog=(
            "Try it:  plumbcode demo        (simulated providers, no accounts)\n"
            "Set up:  plumbcode wizard && plumbcode doctor\n"
            'Use it:  plumbcode start --goal "Fix the parser" --plan "Reproduce" --plan "Fix" && plumbcode run --stream\n'
            "Exit codes: 0 ok, 1 not completed / not found, 2 bad input or corrupt state, 130 interrupted."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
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
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize .plumbcode configuration")
    p_init.add_argument("--order", help="Comma-separated provider order")
    p_init.add_argument("--local-only", action="store_true", help="Only ever route to local providers (Ollama)")
    p_init.add_argument("--force", action="store_true", help="Replace an existing config")
    p_init.add_argument("--wizard", action="store_true", help="Launch interactive setup wizard")
    p_init.add_argument("--plumbcenter-file", metavar="PATH", help="Path to PlumbCenter providers.json")
    p_init.add_argument("--non-interactive", action="store_true", help="Accept wizard defaults without prompting")
    p_init.set_defaults(func=_cmd_init)

    p_wizard = sub.add_parser(
        "wizard",
        help="Interactive setup wizard (reads ~/.plumbnote/providers.json or PLUMBNOTE_HOME)",
    )
    p_wizard.add_argument("--plumbcenter-file", metavar="PATH", help="Path to PlumbCenter providers.json")
    p_wizard.add_argument("--non-interactive", action="store_true", help="Accept defaults without prompting")
    p_wizard.set_defaults(func=_cmd_wizard)

    p_config = sub.add_parser("config", help="View or update project configuration")
    p_config.add_argument("--show", action="store_true", help="Print the current config as JSON (default)")
    p_config.add_argument("--order", help="Comma-separated provider order")
    p_config.add_argument("--local-only", metavar="true|false", help="Turn local-only routing on or off")
    p_config.add_argument(
        "--cooldown",
        nargs=2,
        metavar=("PROVIDER", "SECONDS"),
        help="Mark provider as cooling down",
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

    p_providers = sub.add_parser("providers", help="List provider routing status")
    p_providers.add_argument("--check", action="store_true", help="Probe CLI/server availability")
    p_providers.add_argument("--json", action="store_true", help="Machine-readable output")
    p_providers.set_defaults(func=_cmd_providers)

    p_start = sub.add_parser("start", help="Start a new PlumbCode session")
    p_start.add_argument("--goal", required=True, help="What the session should achieve")
    p_start.add_argument("--plan", action="append", default=[], metavar="STEP", help="A plan step (repeatable, in order)")
    p_start.add_argument("--acceptance", action="append", default=[], metavar="CRITERION", help="An acceptance criterion (repeatable)")
    p_start.add_argument("--provider", metavar="NAME", help="Preferred first provider (default: first eligible in the order)")
    p_start.add_argument("--next-action", default="", metavar="TEXT", help="The first thing the provider should do")
    p_start.set_defaults(func=_cmd_start)

    p_cp = sub.add_parser("checkpoint", help="Inspect or update a session checkpoint")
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

    p_status = sub.add_parser("status", help="Show session status")
    p_status.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_status.add_argument("--json", action="store_true", help="Machine-readable output")
    p_status.set_defaults(func=_cmd_status)

    p_timeline = sub.add_parser("timeline", help="Show visual handover timeline")
    p_timeline.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_timeline.add_argument("--json", action="store_true", help="Machine-readable output")
    p_timeline.set_defaults(func=_cmd_timeline)

    p_history = sub.add_parser("history", help="List all sessions in this workspace, newest first")
    p_history.add_argument("--json", action="store_true", help="Machine-readable output")
    p_history.set_defaults(func=_cmd_history)

    p_handover = sub.add_parser("handover", help="Hand session to the next provider")
    p_handover.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_handover.add_argument("--reason", default="usage limit reached", help="Why the session is being handed over")
    p_handover.add_argument("--cooldown", type=int, metavar="SECONDS", help="Cooldown for the current provider (default: its configured cooldown)")
    p_handover.add_argument("--no-limit", action="store_true", help="Hand over without putting the current provider on cooldown")
    p_handover.set_defaults(func=_cmd_handover)

    p_resume = sub.add_parser("resume", help="Resume a paused session with optional handover replay")
    p_resume.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_resume.add_argument("--provider", metavar="NAME", help="Resume with this provider (must be enabled and not cooling down)")
    p_resume.add_argument("--replay", action="store_true", help="Display full handover replay before resuming")
    p_resume.add_argument("--interactive", action="store_true", help="Interactively pick session and provider with replay")
    p_resume.add_argument("--run", action="store_true", help="Immediately execute the resumed session")
    p_resume.add_argument("--stream", action="store_true", help="Stream live progress lines while running")
    p_resume.add_argument("--max-handovers", type=int, default=4, metavar="N", help="Pause after N automatic handovers (default: 4)")
    p_resume.set_defaults(func=_cmd_resume)

    p_run = sub.add_parser("run", help="Run active session with automatic provider handover")
    p_run.add_argument("--session", metavar="ID", help="Session ID (default: latest)")
    p_run.add_argument("--max-handovers", type=int, default=4, metavar="N", help="Pause after N automatic handovers (default: 4)")
    p_run.add_argument("--stream", action="store_true", help="Stream live progress lines during execution")
    p_run.add_argument("--json", action="store_true", help="Machine-readable output")
    p_run.set_defaults(func=_cmd_run)

    p_demo = sub.add_parser(
        "demo",
        help="Run the end-to-end handover demo (SIMULATED providers, real repo and tests, no accounts)",
    )
    p_demo.add_argument("--dir", metavar="PATH", help="Create the demo repo here (must be new or empty; default: a temp dir)")
    p_demo.add_argument("--keep", action="store_true", help="Keep the demo repo for inspection")
    p_demo.add_argument("--local-only", action="store_true", help="Run the local-only variant (single simulated local provider)")
    p_demo.add_argument("--json", action="store_true", help="Machine-readable output")
    p_demo.set_defaults(func=_cmd_demo)

    p_doctor = sub.add_parser(
        "doctor",
        help="Verify Git workspace, ~/.plumbnote/providers.json, keyring credentials, and provider/quota health",
    )
    p_doctor.add_argument("--plumbcenter-file", metavar="PATH", help="Path to PlumbCenter providers.json")
    p_doctor.add_argument("--probe-endpoints", action="store_true", help="Probe configured HTTP(S) endpoints")
    p_doctor.add_argument("--json", action="store_true", help="Machine-readable output")
    p_doctor.set_defaults(func=_cmd_doctor)

    p_report = sub.add_parser(
        "report",
        help="Export local session usage and handover ledger (text, JSON, or Markdown)",
    )
    p_report.add_argument("--session", metavar="ID", help="Filter report to one session ID")
    p_report.add_argument("--format", choices=["text", "json", "markdown"], default="text")
    p_report.add_argument("--output", metavar="PATH", help="Write report to a file instead of stdout")
    p_report.set_defaults(func=_cmd_report)

    return parser


def _tolerate_unencodable_output() -> None:
    """Never crash on a legacy console code page (e.g. cp1252 pipes on Windows)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    _tolerate_unencodable_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace = _workspace(args.workspace)
    if args.command in ("init", "wizard", "start", "checkpoint", "handover", "resume", "config", "run"):
        _ensure_git_repo(workspace)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\nInterrupted. Checkpoints are written atomically; continue with `plumbcode resume`.", file=sys.stderr)
        return 130
    except FileNotFoundError as exc:
        return _fail(exc)
    except ValueError as exc:
        # Corrupt .plumbcode JSON: the message names the file and how to recover.
        return _fail(exc, code=2)
