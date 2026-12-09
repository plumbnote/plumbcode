from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import tempfile
import time
from pathlib import Path

from .models import (
    Checkpoint,
    CommandOutcome,
    PlanStep,
    WorkspaceSnapshot,
)
from .ui import _short_command

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"),
    re.compile(r"\bsk-(?:ant-|proj-|or-v1-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{10,}\b"),  # Stripe
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),  # Hugging Face
    re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}"),  # GitLab
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bya29\.[A-Za-z0-9_-]{20,}"),  # Google OAuth access token
    # OPENAI_KEY=..., SERVICE_KEY: ... (an upper-case env-style name ending in _KEY)
    re.compile(r"\b([A-Z][A-Z0-9_]*_KEY[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]{8,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]{16,}"),
    re.compile(r"(?i)(Authorization[\"']?\s*[:=]\s*[\"']?Basic\s+)[A-Za-z0-9+/=_-]{8,}"),
    # user:password@host in URLs
    re.compile(r"(://[^/\s:@]+:)[^@\s/]{3,}(?=@)"),
    # --api-key VALUE / --token=VALUE command-line flags
    re.compile(r"(?i)(--?(?:api[_-]?key|token|secret|password)[=\s]+)[^\s\"']{8,}"),
)

# NAME=value / "name": "value" where NAME mentions a key, token, secret or password.
# Groups: 1 prefix kept in the output, 2 key, 3 what follows the secret word in the key
# (`s` in max_tokens), 4 separator, 5 opening quote, 6 value.
_ASSIGNMENT_RE = re.compile(
    r"(?i)(([\w.-]*(?:api[_-]?key|token|secret|password|passwd)([\w-]*))[\"']?\s*([:=])(?!=)\s*)([\"']?)([^\s\"',;]{4,})"
)
# Placeholders, not secrets: $VAR, ${VAR}, ${{ secrets.X }}, $(cmd), <your-key>, {name}, %VAR%, %(name)s.
# Anything else starting with `$` is a real value (`$3cr3tP@ss`).
_PLACEHOLDER_RE = re.compile(r"\$[A-Za-z_]\w*|\$[{(].*|<.*|\{.*|%\w+%|%\(\w+\)s|%s|\[REDACTED\].*")
# Unquoted code: a call `get_secret(name)` or a subscript `tokens[0]`, `Optional[str]`.
_CALL_OR_SUBSCRIPT_RE = re.compile(r"[A-Za-z_][\w.]*[(\[].*")
# Unquoted attribute access `settings.api_key`.
_DOTTED_NAME_RE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def _redact_assignment(match: re.Match[str]) -> str:
    prefix, key, key_suffix, separator, quote, value = match.groups()
    keep = bool(_PLACEHOLDER_RE.fullmatch(value))
    if not quote:
        keep = keep or bool(_CALL_OR_SUBSCRIPT_RE.fullmatch(value))
        # `api_key = settings.key` is code; `client_secret: a.b.c` and `CLIENT_SECRET=a.b.c` are values.
        keep = keep or (separator == "=" and not key.isupper() and bool(_DOTTED_NAME_RE.fullmatch(value)))
    if len(value) < 8:
        # Short values are redacted only for an exact secret name (PASSWORD=hunter2), not for
        # max_tokens=4096 or token_type, and not for bare words (token = None, api_key=api_key).
        # shortcut: an unquoted all-letter password under 8 chars is not redacted; indistinguishable from code.
        keep = keep or bool(key_suffix) or (not quote and value.replace("_", "").isalpha())
    if keep:
        return match.group(0)
    return f"{prefix}{quote}[REDACTED]"


def redact_secrets(text: str) -> str:
    """Scrub API keys, bearer tokens, and secret assignments before persisting logs or checkpoints."""
    if not text:
        return text
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return _ASSIGNMENT_RE.sub(_redact_assignment, cleaned)


# Session ids name files and appear on a provider's command line, and they are read back from
# files in the repo (latest.txt, checkpoint JSON), so only a plain, short charset is accepted.
_SESSION_ID_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z_.+-]{0,63}")


def validate_session_id(session_id: object) -> str:
    """Return the id if it is safe to use as a file name and on argv, else raise ValueError."""
    if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id) or ".." in session_id:
        raise ValueError(
            f"Invalid session id {str(session_id)[:80]!r}: use 1-64 letters, digits, '_', '.', '+', '-'. "
            "If .plumbcode/latest.txt or a checkpoint was edited, pick a session with `plumbcode history`."
        )
    return session_id


def refuse_redirect(path: Path, workspace_dir: Path) -> Path:
    """Raise ValueError if `path` (inside the workspace) is, or sits under, a link that leads elsewhere.

    A cloned repo can commit `.plumbcode`, `.plumbcode/checkpoints` or a file such as
    `.plumbcode/handover_brief.md` as a symlink (or, on Windows, a junction); writing through it
    would overwrite a file outside the checkout.
    """
    expected = os.path.join(os.path.realpath(workspace_dir), os.path.relpath(path, workspace_dir))
    actual = os.path.realpath(path)
    if os.path.islink(path) or os.path.normcase(actual) != os.path.normcase(expected):
        raise ValueError(
            f"{path} is a link (to {actual}); PlumbCode will not write through it. "
            "Remove it, or work in a checkout you trust."
        )
    return Path(path)


def ensure_state_dir(workspace_dir: Path) -> Path:
    """Create `.plumbcode/` with a `.gitignore` of `*`, so state, diffs and output are never committed."""
    state_dir = Path(workspace_dir) / ".plumbcode"
    if os.path.islink(state_dir):
        refuse_redirect(state_dir, workspace_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    refuse_redirect(state_dir, workspace_dir)
    ignore = state_dir / ".gitignore"
    if not os.path.lexists(ignore):
        ignore.write_text("# Created by PlumbCode: keep session state out of Git.\n*\n", encoding="utf-8")
    return state_dir


class WorkspaceBusyError(RuntimeError):
    """Another PlumbCode run holds this workspace."""


@contextlib.contextmanager
def workspace_lock(workspace_dir: Path):
    """Exclusive per-workspace run lock. The OS drops it when the process dies, so it never goes stale."""
    path = refuse_redirect(ensure_state_dir(workspace_dir) / "run.lock", workspace_dir)
    handle = open(path, "a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise WorkspaceBusyError(
            f"Another `plumbcode run` is already running in {workspace_dir}; wait for it to finish."
        ) from None
    try:
        yield
    finally:
        try:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        handle.close()


def atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` through a unique temp file and an atomic rename.

    The temp name is unique per call, so two PlumbCode processes in one repo cannot
    collide on it. On Windows `os.replace` fails with PermissionError while another
    process holds the destination open, so that is retried briefly.
    """
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(50):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.02)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _sanitize_checkpoint(checkpoint: Checkpoint) -> None:
    """Redact any secret-like tokens in checkpoint text fields in-place before writing."""
    checkpoint.goal = redact_secrets(checkpoint.goal)
    checkpoint.acceptance_criteria = [redact_secrets(c) for c in checkpoint.acceptance_criteria]
    for step in checkpoint.plan:
        step.description = redact_secrets(step.description)
    checkpoint.next_action = redact_secrets(checkpoint.next_action)
    if checkpoint.pause_reason:
        checkpoint.pause_reason = redact_secrets(checkpoint.pause_reason)
    checkpoint.decisions = [redact_secrets(d) for d in checkpoint.decisions]
    checkpoint.open_questions = [redact_secrets(q) for q in checkpoint.open_questions]
    if checkpoint.workspace and checkpoint.workspace.diff_excerpt:
        checkpoint.workspace.diff_excerpt = redact_secrets(checkpoint.workspace.diff_excerpt)
    for outcome in checkpoint.command_outcomes:
        outcome.command = redact_secrets(outcome.command)
        outcome.summary = redact_secrets(outcome.summary)
        outcome.stdout_tail = redact_secrets(outcome.stdout_tail)
        outcome.stderr_tail = redact_secrets(outcome.stderr_tail)
    for event in checkpoint.handover_history:
        event.reason = redact_secrets(event.reason)


class CheckpointStore:
    """Persistent checkpoint store for PlumbCode sessions."""

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.checkpoint_dir = ensure_state_dir(self.workspace_dir) / "checkpoints"
        self.latest_file = self.workspace_dir / ".plumbcode" / "latest.txt"
        if os.path.islink(self.checkpoint_dir):
            refuse_redirect(self.checkpoint_dir, self.workspace_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        refuse_redirect(self.checkpoint_dir, self.workspace_dir)

    def _path_for(self, session_id: str) -> Path:
        path = self.checkpoint_dir / f"{validate_session_id(session_id)}.json"
        # Belt and braces: the charset already excludes separators.
        if path.resolve().parent != self.checkpoint_dir.resolve():
            raise ValueError(f"Invalid session id {session_id!r}")
        return path

    def create(
        self,
        goal: str,
        plan_steps: list[str],
        acceptance_criteria: list[str] | None = None,
        active_provider: str | None = None,
        next_action: str = "",
        session_id: str | None = None,
    ) -> Checkpoint:
        """Create a new checkpoint."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if session_id is None:
            session_id = now.replace(":", "-").replace(".", "-")

        plan = [
            PlanStep(id=f"step-{i}", description=desc)
            for i, desc in enumerate(plan_steps)
        ]

        return Checkpoint(
            session_id=session_id,
            goal=goal,
            acceptance_criteria=acceptance_criteria or [],
            plan=plan,
            workspace=WorkspaceSnapshot(),
            command_outcomes=[],
            decisions=[],
            open_questions=[],
            next_action=next_action,
            active_provider=active_provider,
            status="active",
            pause_reason=None,
            handover_history=[],
            created_at=now,
            updated_at=now,
        )

    def save(self, checkpoint: Checkpoint) -> Path:
        """Atomically save a secret-redacted checkpoint to disk and update latest pointer."""
        _sanitize_checkpoint(checkpoint)
        checkpoint.updated_at = datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
        path = self._path_for(checkpoint.session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(checkpoint.to_dict(), indent=2))
        atomic_write_text(self.latest_file, checkpoint.session_id)

        return path

    def load(self, session_id: str | None = None) -> Checkpoint:
        """Load a checkpoint by session ID, or the latest if None."""
        if session_id is None:
            session_id = self._read_latest()
        if not session_id:
            raise FileNotFoundError("No checkpoint sessions found")

        path = self._path_for(session_id)
        if not path.exists():
            raise FileNotFoundError(f"Checkpoint not found: {session_id}")

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{path} is not valid JSON ({exc}). "
                "Pick another session with `plumbcode history` and `plumbcode resume --session ID`."
            ) from exc

        if not isinstance(data, dict):
            raise ValueError(f"{path} does not contain a checkpoint object.")
        if data.get("session_id") != session_id:
            raise ValueError(
                f"{path} names session {str(data.get('session_id'))[:80]!r}, not {session_id!r}; "
                "the file was edited. Pick another session with `plumbcode history`."
            )
        return Checkpoint.from_dict(data)

    def _read_latest(self) -> str | None:
        """Read the latest session ID from latest.txt."""
        if self.latest_file.exists():
            try:
                return self.latest_file.read_text(encoding="utf-8").strip() or None
            except OSError:
                return None
        return None

    def list_sessions(self) -> list[Checkpoint]:
        """List all saved checkpoints."""
        sessions: list[Checkpoint] = []
        if not self.checkpoint_dir.exists():
            return sessions
        for path in sorted(self.checkpoint_dir.glob("*.json")):
            try:
                sessions.append(self.load(path.stem))
            except Exception:
                continue
        return sessions

    def refresh_workspace(self, checkpoint: Checkpoint) -> Checkpoint:
        """Refresh the workspace snapshot from disk."""
        from .git_utils import capture_workspace_snapshot

        snapshot = capture_workspace_snapshot(self.workspace_dir, base=checkpoint.base_commit)
        snapshot.captured_at = datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
        checkpoint.workspace = snapshot
        checkpoint.updated_at = datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
        self.save(checkpoint)
        return checkpoint

    def record_command(self, checkpoint: Checkpoint, outcome: CommandOutcome) -> Checkpoint:
        """Record a command outcome in the checkpoint."""
        checkpoint.command_outcomes.append(outcome)
        checkpoint.updated_at = datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
        self.save(checkpoint)
        return checkpoint

    def update_step(self, checkpoint: Checkpoint, step_id: str, status: str) -> Checkpoint:
        """Update a plan step's status."""
        for step in checkpoint.plan:
            if step.id == step_id:
                step.status = status
                break
        checkpoint.updated_at = datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
        self.save(checkpoint)
        return checkpoint

    def first_unfinished_step(self, checkpoint: Checkpoint) -> PlanStep | None:
        """Return the first plan step that is not completed."""
        for step in checkpoint.plan:
            if step.status != "completed":
                return step
        return None

    def has_interrupted_commands(self, checkpoint: Checkpoint) -> bool:
        """Return True if any command outcome has interrupted or unknown status."""
        return any(
            outcome.status in ("interrupted", "unknown")
            for outcome in checkpoint.command_outcomes
        )

    def render_handover_brief(self, checkpoint: Checkpoint) -> str:
        """Render a markdown/text handover brief for the checkpoint."""
        lines: list[str] = []
        lines.append("# PlumbCode Handover Brief")
        lines.append("")
        lines.append(f"Session: {checkpoint.session_id}")
        lines.append(f"Status: {checkpoint.status}")
        lines.append(f"Created: {checkpoint.created_at}")
        lines.append(f"Updated: {checkpoint.updated_at}")
        lines.append("")
        if checkpoint.pause_reason:
            lines.append(f"**Paused:** {checkpoint.pause_reason}")
            lines.append("")
        lines.append("## Goal")
        lines.append(checkpoint.goal)
        lines.append("")
        lines.append("## Acceptance Criteria")
        if checkpoint.acceptance_criteria:
            for criterion in checkpoint.acceptance_criteria:
                lines.append(f"- {criterion}")
        else:
            lines.append("(none)")
        lines.append("")
        lines.append("## Active Provider")
        lines.append(checkpoint.active_provider or "(none)")
        lines.append("")
        lines.append("## Next Action")
        lines.append(checkpoint.next_action or "(none)")
        lines.append("")
        lines.append("## Plan Progress")
        total = len(checkpoint.plan)
        completed = sum(1 for s in checkpoint.plan if s.status == "completed")
        for step in checkpoint.plan:
            lines.append(f"- [{step.id}] {step.description} — {step.status}")
        lines.append(f"Total: {completed}/{total} completed")
        lines.append("")
        lines.append("## Workspace & Edits")
        workspace = checkpoint.workspace
        lines.append(f"Branch: {workspace.branch}")
        if workspace.changed_files:
            lines.append("Changed files:")
            for f in workspace.changed_files:
                lines.append(f"  - {f}")
        else:
            lines.append("Changed files: (none)")
        if workspace.untracked_files:
            lines.append("Untracked files:")
            for f in workspace.untracked_files:
                lines.append(f"  - {f}")
        else:
            lines.append("Untracked files: (none)")
        if workspace.commits_since_base:
            lines.append(f"Commits since the session started ({checkpoint.base_commit[:12]}):")
            for commit in workspace.commits_since_base:
                lines.append(f"  - {commit}")
        against = (
            f"the session's base commit {checkpoint.base_commit[:12]}" if checkpoint.base_commit else "HEAD"
        )
        if workspace.diff_stat:
            lines.append(f"Diff stat (against {against}; staged, unstaged and committed):")
            lines.append(workspace.diff_stat)
        if workspace.diff_excerpt:
            lines.append(f"Diff against {against} (secret files excluded, long diffs truncated):")
            lines.append("```diff")
            lines.append(workspace.diff_excerpt)
            lines.append("```")
        lines.append("")
        lines.append("## Evidence / Command Outcomes")
        if checkpoint.command_outcomes:
            for outcome in checkpoint.command_outcomes:
                flag = ""
                if outcome.status in ("interrupted", "unknown"):
                    flag = " ⚠️ verify before retrying"
                # Same short form as the timeline: no absolute interpreter path (user name) in the brief.
                lines.append(f"- `{_short_command(outcome.command)}` → {outcome.status}{flag}")
                if outcome.summary:
                    lines.append(f"  Summary: {outcome.summary}")
                for label, tail in (("stdout", outcome.stdout_tail), ("stderr", outcome.stderr_tail)):
                    if tail.strip():
                        lines.append(f"  {label}:")
                        lines.extend(f"    {ln}" for ln in tail.strip("\n").splitlines())
        else:
            lines.append("(none)")
        lines.append("")
        lines.append("## Decisions")
        if checkpoint.decisions:
            for decision in checkpoint.decisions:
                lines.append(f"- {decision}")
        else:
            lines.append("(none)")
        lines.append("")
        lines.append("## Open Questions")
        if checkpoint.open_questions:
            for question in checkpoint.open_questions:
                lines.append(f"- {question}")
        else:
            lines.append("(none)")
        lines.append("")
        if self.has_interrupted_commands(checkpoint):
            lines.append("## ⚠️ Verification Required")
            lines.append(
                "Some commands had interrupted or unknown results. "
                "Verify their state before retrying."
            )
            lines.append("")

        # Checkpoints are redacted on save; redact again here so a brief rendered from an
        # unsaved checkpoint can never carry a secret to the next provider.
        return redact_secrets("\n".join(lines))