from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from plumbcode.checkpoint import CheckpointStore, redact_secrets, workspace_lock
from plumbcode.git_utils import head_commit
from plumbcode.hooks import run_hooks, split_command
from plumbcode.ledger import LedgerEntry, LedgerStore
from plumbcode.models import Checkpoint, CommandOutcome, HandoverEvent, ProviderConfig, ProviderResult
from plumbcode.providers import ProviderRouter
from plumbcode.runner import SubprocessOutcome, run_subprocess


VERIFY_TIMEOUT_SECONDS = 600
# Pause reason when no provider CLI could be started at all (the CLI maps it to exit 3).
ALL_UNAVAILABLE = "All eligible providers are unavailable"
# Checkpoint fields only the engine sets; never taken from a file a provider may have edited.
_ENGINE_OWNED_FIELDS = ("status", "verified", "pause_reason", "active_provider", "base_commit", "handover_history")


def _tail(text: str, limit: int = 500) -> str:
    """The last ``limit`` characters, starting at a line boundary when the cut lands mid-line."""
    if len(text) <= limit:
        return text
    cut = text[-limit:]
    return cut.split("\n", 1)[1] if "\n" in cut else cut


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionEngine:
    """Session lifecycle: start, handover, resume, and multi-provider execution."""

    def __init__(
        self,
        workspace_dir: Path,
        router: ProviderRouter | None = None,
        store: CheckpointStore | None = None,
        ledger: LedgerStore | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.store = store or CheckpointStore(self.workspace_dir)
        self.router = router or ProviderRouter(self.workspace_dir)
        self.ledger = ledger or LedgerStore(self.workspace_dir)

    def _provider_eligible(self, name: str, now: datetime | None = None) -> ProviderConfig | None:
        return self.router.eligible(name, now=now)

    def _select_eligible(self, exclude: set[str] | None = None) -> ProviderConfig | None:
        return self.router.select_next(exclude=exclude)

    def start_session(
        self,
        goal: str,
        plan_steps: list[str],
        acceptance_criteria: list[str] | None = None,
        preferred_provider: str | None = None,
        next_action: str = "",
    ) -> Checkpoint:
        provider: ProviderConfig | None = None
        if preferred_provider:
            provider = self._provider_eligible(preferred_provider)
        if provider is None:
            provider = self._select_eligible()

        if provider is None:
            checkpoint = self.store.create(
                goal,
                plan_steps,
                acceptance_criteria,
                active_provider=None,
                next_action=next_action,
            )
            checkpoint.status = "paused"
            checkpoint.pause_reason = "No eligible providers available"
            self.store.save(checkpoint)
            return checkpoint

        checkpoint = self.store.create(
            goal,
            plan_steps,
            acceptance_criteria,
            active_provider=provider.name,
            next_action=next_action,
        )
        checkpoint.base_commit = head_commit(self.workspace_dir)
        self.store.refresh_workspace(checkpoint)
        self.store.save(checkpoint)
        self.ledger.append(
            LedgerEntry(
                timestamp=_utc_now(),
                session_id=checkpoint.session_id,
                event_type="session_start",
                provider=provider.name,
                status="active",
                reason=goal[:160],
            )
        )
        return checkpoint

    def _run_configured_hooks(
        self,
        hook_name: str,
        checkpoint: Checkpoint,
        from_provider: str | None,
        to_provider: str | None,
        reason: str,
    ) -> None:
        commands = self.router.config.hooks.get(hook_name) or []
        if not commands:
            return
        outcomes = run_hooks(
            hook_name,
            commands,
            self.workspace_dir,
            session_id=checkpoint.session_id,
            from_provider=from_provider,
            to_provider=to_provider,
            reason=reason,
        )
        for out in outcomes:
            self.ledger.append(
                LedgerEntry(
                    timestamp=_utc_now(),
                    session_id=checkpoint.session_id,
                    event_type="hook_run",
                    provider=to_provider or from_provider,
                    from_provider=from_provider,
                    to_provider=to_provider,
                    status="passed" if out.passed else "failed",
                    reason=f"{hook_name}: {out.command}",
                    duration_seconds=out.duration_seconds,
                )
            )

    def handover(
        self,
        session_id: str | None = None,
        reason: str = "usage limit reached",
        cooldown_seconds: int | None = None,
        mark_limited: bool = True,
        unavailable: set[str] | None = None,
    ) -> tuple[Checkpoint, ProviderConfig | None]:
        checkpoint = self.store.load(session_id)
        self.store.refresh_workspace(checkpoint)
        from_provider = checkpoint.active_provider

        applied_cooldown = 0
        if mark_limited and from_provider:
            if cooldown_seconds is not None and cooldown_seconds > 0:
                applied_cooldown = cooldown_seconds
            else:
                cfg = self.router.config.providers.get(from_provider)
                applied_cooldown = cfg.cooldown_seconds if (cfg and cfg.cooldown_seconds > 0) else 900
            self.router.mark_rate_limited(
                from_provider,
                reason=reason,
                cooldown_seconds=applied_cooldown,
            )

        # Providers the run loop already found missing are never picked again.
        exclude: set[str] = set(unavailable or ())
        if mark_limited and from_provider:
            exclude.add(from_provider)

        next_provider = self._select_eligible(exclude=exclude)
        to_name = next_provider.name if next_provider else None

        self._run_configured_hooks(
            "pre_handover",
            checkpoint,
            from_provider=from_provider,
            to_provider=to_name,
            reason=reason,
        )

        event = HandoverEvent(
            timestamp=_utc_now(),
            from_provider=from_provider,
            to_provider=to_name,
            reason=reason,
            cooldown_seconds=applied_cooldown,
        )
        checkpoint.handover_history.append(event)

        if next_provider is None:
            checkpoint.status = "paused"
            checkpoint.pause_reason = "All providers unavailable or cooling down"
            checkpoint.active_provider = None
            self.store.save(checkpoint)
            self.ledger.append(
                LedgerEntry(
                    timestamp=_utc_now(),
                    session_id=checkpoint.session_id,
                    event_type="handover",
                    from_provider=from_provider,
                    to_provider=None,
                    status="paused",
                    reason=reason,
                    cooldown_seconds=applied_cooldown,
                )
            )
            self._run_configured_hooks(
                "post_handover",
                checkpoint,
                from_provider=from_provider,
                to_provider=None,
                reason=reason,
            )
            return checkpoint, None

        checkpoint.active_provider = next_provider.name
        checkpoint.status = "active"
        checkpoint.pause_reason = None
        self.store.save(checkpoint)
        self.ledger.append(
            LedgerEntry(
                timestamp=_utc_now(),
                session_id=checkpoint.session_id,
                event_type="handover",
                from_provider=from_provider,
                to_provider=next_provider.name,
                status="active",
                reason=reason,
                cooldown_seconds=applied_cooldown,
            )
        )
        self._run_configured_hooks(
            "post_handover",
            checkpoint,
            from_provider=from_provider,
            to_provider=next_provider.name,
            reason=reason,
        )
        return checkpoint, next_provider

    def resume_session(
        self,
        session_id: str | None = None,
        provider_override: str | None = None,
        persist: bool = True,
    ) -> tuple[Checkpoint, ProviderConfig | None, str]:
        """Pick the provider to continue with. With persist=False nothing is written: the
        checkpoint is returned as saved, plus the provider a `--run` would use."""
        checkpoint = self.store.load(session_id)
        if not persist:
            if provider_override:
                selected = self._provider_eligible(provider_override)
            else:
                selected = (
                    self._provider_eligible(checkpoint.active_provider) if checkpoint.active_provider else None
                ) or self._select_eligible()
            return checkpoint, selected, self.store.render_handover_brief(checkpoint)
        self.store.refresh_workspace(checkpoint)

        selected: ProviderConfig | None = None
        if provider_override:
            selected = self._provider_eligible(provider_override)
        elif checkpoint.active_provider:
            selected = self._provider_eligible(checkpoint.active_provider)

        if selected is None:
            selected = self._select_eligible()

        if selected is not None:
            checkpoint.active_provider = selected.name
            checkpoint.status = "active"
            checkpoint.pause_reason = None
        else:
            checkpoint.status = "paused"
            if not checkpoint.pause_reason:
                checkpoint.pause_reason = "No eligible providers available"

        self.store.save(checkpoint)
        brief = self.store.render_handover_brief(checkpoint)
        return checkpoint, selected, brief

    def _apply_provider_result(self, checkpoint: Checkpoint, result: ProviderResult) -> None:
        for outcome in result.command_outcomes:
            self.store.record_command(checkpoint, outcome)
        if result.decisions:
            checkpoint.decisions.extend(result.decisions)
        if result.open_questions:
            checkpoint.open_questions.extend(result.open_questions)
        if result.next_action:
            checkpoint.next_action = result.next_action
        checkpoint.updated_at = _utc_now()
        self.store.save(checkpoint)

    def _verify(self, checkpoint: Checkpoint) -> bool | None:
        """Run the configured ``verify_command`` and record the real result as evidence.

        Returns None when no command is configured, otherwise whether it passed.
        """
        raw = self.router.config.verify_command.strip()
        if not raw:
            return None
        try:
            argv = split_command(raw)
            if not argv:
                raise ValueError("empty command")
            res = run_subprocess(argv, cwd=self.workspace_dir, timeout_seconds=VERIFY_TIMEOUT_SECONDS)
        except ValueError as exc:
            res = SubprocessOutcome(command=[raw], exit_code=2, stderr=f"Invalid verify_command: {exc}")
        # Redact before slicing: a cut through a key would lose the prefix the patterns need.
        res.stdout, res.stderr = redact_secrets(res.stdout), redact_secrets(res.stderr)
        passed = res.exit_code == 0
        status = "interrupted" if (res.timed_out or res.interrupted) else ("passed" if passed else "failed")
        lines = [ln.strip() for ln in (res.stdout.splitlines() + res.stderr.splitlines()) if ln.strip()]
        # Prefer the assertion line (unittest "AssertionError", pytest "E   ...") over the tail.
        summary = next(
            (ln for ln in lines if ln.startswith(("AssertionError", "E  "))),
            lines[-1] if lines else f"exit {res.exit_code}",
        )
        self.store.record_command(
            checkpoint,
            CommandOutcome(
                command=raw,
                exit_code=res.exit_code,
                status=status,
                summary=f"[verify] {summary}"[:240],
                stdout_tail=_tail(res.stdout),
                stderr_tail=_tail(res.stderr),
                timestamp=_utc_now(),
            ),
        )
        return passed

    def run_with_handover(
        self,
        checkpoint: Checkpoint,
        adapters: dict[str, object],
        max_handovers: int = 4,
        max_runs: int = 20,
        on_event: Callable[[dict], None] | None = None,
    ) -> tuple[Checkpoint, list[dict]]:
        """Run providers until the session completes, pauses or fails (one run per workspace at a time)."""
        with workspace_lock(self.workspace_dir):
            return self._run_with_handover(checkpoint, adapters, max_handovers, max_runs, on_event)

    def _run_with_handover(
        self,
        checkpoint: Checkpoint,
        adapters: dict[str, object],
        max_handovers: int,
        max_runs: int,
        on_event: Callable[[dict], None] | None,
    ) -> tuple[Checkpoint, list[dict]]:
        event_log: list[dict] = []
        handovers_done = 0
        runs_done = 0
        unavailable_providers: set[str] = set()

        def _emit(entry: dict, record: bool = True) -> None:
            if record:
                event_log.append(entry)
            if on_event is not None:
                on_event(entry)

        while True:
            if checkpoint.status in ("completed", "unverified", "failed", "paused"):
                break

            provider_name = checkpoint.active_provider
            if (
                not provider_name
                or provider_name in unavailable_providers
                or self._provider_eligible(provider_name) is None
            ):
                fallback = self._select_eligible(exclude=unavailable_providers)
                if fallback is None:
                    checkpoint.status = "paused"
                    checkpoint.pause_reason = (
                        checkpoint.pause_reason
                        or "Active provider is ineligible (disabled, cooling down, or blocked by local-only mode)"
                    )
                    self.store.save(checkpoint)
                    break
                provider_name = fallback.name
                checkpoint.active_provider = provider_name
                self.store.save(checkpoint)

            adapter = adapters.get(provider_name)
            if adapter is None:
                checkpoint.status = "failed"
                checkpoint.pause_reason = f"No adapter for provider {provider_name!r}"
                self.store.save(checkpoint)
                event_log.append(
                    {"provider": provider_name, "status": "error", "summary": "missing adapter"}
                )
                break

            check_fn = getattr(adapter, "check_available", None)
            if callable(check_fn):
                available, avail_reason = check_fn()
                if not available:
                    unavailable_providers.add(provider_name)
                    skip_reason = f"Provider unavailable: {avail_reason or 'CLI not installed'}"
                    next_provider = self._select_eligible(exclude=unavailable_providers)
                    to_name = next_provider.name if next_provider else None
                    self._run_configured_hooks(
                        "pre_handover",
                        checkpoint,
                        from_provider=provider_name,
                        to_provider=to_name,
                        reason=skip_reason,
                    )
                    checkpoint.handover_history.append(
                        HandoverEvent(
                            timestamp=_utc_now(),
                            from_provider=provider_name,
                            to_provider=to_name,
                            reason=skip_reason,
                            cooldown_seconds=0,
                        )
                    )
                    _emit(
                        {
                            "event": "handover",
                            "from": provider_name,
                            "to": to_name,
                            "reason": skip_reason,
                        }
                    )
                    self.ledger.append(
                        LedgerEntry(
                            timestamp=_utc_now(),
                            session_id=checkpoint.session_id,
                            event_type="handover",
                            from_provider=provider_name,
                            to_provider=to_name,
                            status="active" if next_provider else "paused",
                            reason=skip_reason,
                            cooldown_seconds=0,
                        )
                    )
                    if next_provider is None:
                        checkpoint.status = "paused"
                        checkpoint.pause_reason = ALL_UNAVAILABLE
                        checkpoint.active_provider = None
                        self.store.save(checkpoint)
                        self._run_configured_hooks(
                            "post_handover",
                            checkpoint,
                            from_provider=provider_name,
                            to_provider=None,
                            reason=skip_reason,
                        )
                        break
                    checkpoint.active_provider = next_provider.name
                    self.store.save(checkpoint)
                    self._run_configured_hooks(
                        "post_handover",
                        checkpoint,
                        from_provider=provider_name,
                        to_provider=next_provider.name,
                        reason=skip_reason,
                    )
                    continue

            next_step = self.store.first_unfinished_step(checkpoint)
            _emit(
                {
                    "event": "provider_start",
                    "provider": provider_name,
                    "step": next_step.description if next_step else checkpoint.next_action,
                },
                record=False,
            )
            # Hard bound on provider invocations: no status sequence can loop forever.
            if runs_done >= max_runs:
                checkpoint.status = "paused"
                checkpoint.pause_reason = f"Maximum provider runs reached ({max_runs})"
                self.store.save(checkpoint)
                break
            runs_done += 1
            self.store.save(checkpoint)
            result: ProviderResult = adapter.execute(checkpoint, self.workspace_dir)
            try:
                # The provider may have recorded progress through `plumbcode checkpoint`; keep it.
                # The session's own state is PlumbCode's: an agent that edits the checkpoint file
                # must not mark itself completed/verified or move the diff base.
                before = checkpoint
                checkpoint = self.store.load(checkpoint.session_id)
                for name in _ENGINE_OWNED_FIELDS:
                    setattr(checkpoint, name, getattr(before, name))
            except (FileNotFoundError, ValueError):
                pass
            self._apply_provider_result(checkpoint, result)
            self.store.refresh_workspace(checkpoint)
            self.ledger.append(
                LedgerEntry(
                    timestamp=_utc_now(),
                    session_id=checkpoint.session_id,
                    event_type="provider_run",
                    provider=provider_name,
                    status=result.status,
                    reason=result.summary,
                )
            )

            _emit(
                {
                    "provider": provider_name,
                    "status": result.status,
                    "summary": result.summary,
                    "next_action": result.next_action,
                }
            )

            if result.status == "completed":
                verified = self._verify(checkpoint)
                if verified is False:
                    # Never report success the tests contradict.
                    checkpoint.status = "paused"
                    checkpoint.pause_reason = (
                        f"{provider_name} reported completion but verification failed "
                        f"(`{self.router.config.verify_command}`); review, then `plumbcode resume --run`"
                    )
                    self.store.save(checkpoint)
                    _emit({"provider": provider_name, "status": "failed", "summary": checkpoint.pause_reason})
                    break
                if verified is None:
                    # Exit code 0 proves nothing about the work: record it as unverified and leave
                    # the plan steps as the provider (or a person) marked them.
                    if result.command_outcomes:
                        # Annotate this run's own outcome, never an older one left by a previous provider.
                        result.command_outcomes[-1].summary += (
                            " (exit code only; set verify_command to have PlumbCode confirm it)"
                        )
                    checkpoint.verified = False
                    checkpoint.status = "unverified"
                    checkpoint.pause_reason = (
                        f"{provider_name} exited 0 but nothing confirmed the work; review the diff, or set "
                        "`plumbcode config --verify \"<test command>\"`"
                    )
                    self.store.save(checkpoint)
                    break
                checkpoint.verified = True
                checkpoint.status = "completed"
                checkpoint.pause_reason = None
                for step in checkpoint.plan:
                    if step.status != "completed":
                        step.status = "completed"
                self.store.save(checkpoint)
                break

            if result.status == "paused_for_review":
                checkpoint.status = "paused"
                checkpoint.pause_reason = (
                    result.summary or "Advisory output received; review and apply changes manually"
                )
                self.store.save(checkpoint)
                break

            if result.status == "interrupted":
                checkpoint.status = "paused"
                checkpoint.pause_reason = (
                    result.summary or "Execution interrupted; verify command state before resuming"
                )
                self.store.save(checkpoint)
                break

            if result.status in ("failed", "error"):
                checkpoint.status = "failed"
                if result.summary:
                    checkpoint.pause_reason = result.summary
                self.store.save(checkpoint)
                break

            if result.status == "quota_limited":
                checkpoint.status = "active"
                self.store.save(checkpoint)
                # Capture real test evidence for the next provider before handing over.
                self._verify(checkpoint)
                checkpoint, next_provider = self.handover(
                    session_id=checkpoint.session_id,
                    reason=result.summary or "usage limit reached",
                    cooldown_seconds=result.cooldown_seconds,
                    mark_limited=True,
                    unavailable=unavailable_providers,
                )
                _emit(
                    {
                        "event": "handover",
                        "from": provider_name,
                        "to": next_provider.name if next_provider else None,
                        "reason": result.summary,
                    }
                )
                if next_provider is None:
                    break
                handovers_done += 1
                if handovers_done >= max_handovers:
                    checkpoint.status = "paused"
                    checkpoint.pause_reason = "Maximum handovers reached"
                    self.store.save(checkpoint)
                    break
                continue

            if result.status == "progress":
                self.store.save(checkpoint)
                continue

            checkpoint.status = "paused"
            self.store.save(checkpoint)
            break

        return checkpoint, event_log