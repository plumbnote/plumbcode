from __future__ import annotations

import subprocess
from pathlib import Path

from .models import WorkspaceSnapshot
from .runner import resolve_executable

_SECRET_FILE_EXCLUDES = [
    f":(exclude,glob)**/{pattern}"
    for pattern in (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "credentials*.json")
]


def capture_workspace_snapshot(
    workspace_dir: Path, max_diff_chars: int = 4000
) -> WorkspaceSnapshot:
    """Capture a git workspace snapshot.

    Args:
        workspace_dir: Path to the workspace directory.
        max_diff_chars: Maximum characters to include in diff excerpt.

    Returns:
        WorkspaceSnapshot with branch, changed files, untracked files,
        diff stat, and truncated diff.
    """
    snapshot = WorkspaceSnapshot()

    # Check if it's a git repository
    git_dir = workspace_dir / ".git"
    if not git_dir.exists():
        return snapshot

    # PATH only: a `git.exe` planted in the checkout must never run.
    git = resolve_executable("git", workspace_dir)
    if git is None:
        return snapshot

    def run_git(args: list[str], strip_leading: bool = True) -> str:
        """Run git command and return stdout."""
        try:
            result = subprocess.run(
                [git] + args,
                cwd=workspace_dir,
                capture_output=True,
                # Git emits UTF-8; the Windows locale codec would crash on non-ASCII diffs.
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            return result.stdout.strip() if strip_leading else result.stdout.rstrip("\r\n")
        except (subprocess.SubprocessError, FileNotFoundError):
            return ""

    # Get branch name
    snapshot.branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"])

    # Get changed and untracked files
    status_output = run_git(["status", "--porcelain"], strip_leading=False)
    for line in status_output.splitlines():
        if len(line) >= 3:
            status_code = line[:2]
            filename = line[3:]
            if status_code.strip():
                snapshot.changed_files.append(filename)
            if "?" in status_code:
                snapshot.untracked_files.append(filename)

    # Get diff stat
    snapshot.diff_stat = run_git(["diff", "--stat"])

    # Get truncated diff
    # Secret-bearing files are listed by name above but their contents never enter a checkpoint.
    full_diff = run_git(["diff", "--", ".", *_SECRET_FILE_EXCLUDES])
    if len(full_diff) > max_diff_chars:
        snapshot.diff_excerpt = full_diff[:max_diff_chars] + "\n... (truncated)"
    else:
        snapshot.diff_excerpt = full_diff

    return snapshot