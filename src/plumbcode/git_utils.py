from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .models import WorkspaceSnapshot
from .runner import resolve_executable

_SECRET_FILE_EXCLUDES = [
    f":(exclude,glob)**/{pattern}"
    for pattern in (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "credentials*.json")
]
# git's well-known empty tree: the base to diff against before the first commit.
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# The checkout may come from an untrusted archive with its own .git/config: never let it run
# an fsmonitor, hooks, external diff drivers or textconv filters while PlumbCode only reads.
_SAFE_CONFIG = ["-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}", "-c", "diff.external="]


def _git(workspace_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str] | None:
    # PATH only: a `git.exe` planted in the checkout must never run.
    git = resolve_executable("git", workspace_dir)
    if git is None:
        return None
    try:
        return subprocess.run(
            [git, *_SAFE_CONFIG, *args],
            cwd=workspace_dir,
            capture_output=True,
            # Git emits UTF-8; the Windows locale codec would crash on non-ASCII diffs.
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return None


def _out(workspace_dir: Path, args: list[str], strip: bool = True) -> str:
    result = _git(workspace_dir, args)
    if result is None or result.returncode != 0:
        return ""
    return result.stdout.strip() if strip else result.stdout.rstrip("\r\n")


def _repo_filter_overrides(workspace_dir: Path) -> list[str]:
    """`-c` overrides that switch off every filter driver the repository's own config defines.

    `git status` and `git diff` run a `filter.<name>.clean` command from `.git/config` or
    `config.worktree` on files matched by `.gitattributes`, so an untrusted archive could run
    anything. The user's own global drivers (git-lfs) keep working. Reading config never runs a filter.
    """
    # --worktree reads `config.worktree` when extensions.worktreeConfig is on; otherwise it equals --local.
    listing = "\n".join(
        _out(workspace_dir, ["config", scope, "--includes", "--name-only", "--get-regexp", r"^filter\."])
        for scope in ("--local", "--worktree")
    )
    drivers = sorted({name.rsplit(".", 1)[0] for name in listing.splitlines() if name.count(".") >= 2})
    off = ("clean=", "smudge=", "process=", "required=false")
    return [arg for d in drivers for setting in off for arg in ("-c", f"{d}.{setting}")]


def is_git_repo(workspace_dir: Path) -> bool:
    """True inside any work tree, including a subfolder of one."""
    return _out(Path(workspace_dir), ["rev-parse", "--is-inside-work-tree"]) == "true"


def head_commit(workspace_dir: Path) -> str:
    """The commit HEAD points at, or "" before the first commit / outside a repository."""
    return _out(Path(workspace_dir), ["rev-parse", "--verify", "-q", "HEAD"])


def current_branch(workspace_dir: Path) -> str:
    branch = _out(Path(workspace_dir), ["symbolic-ref", "--short", "-q", "HEAD"])
    if branch:
        return branch + ("" if head_commit(workspace_dir) else " (no commits yet)")
    return "(detached)" if head_commit(workspace_dir) else ""


def capture_workspace_snapshot(
    workspace_dir: Path, max_diff_chars: int = 4000, base: str = ""
) -> WorkspaceSnapshot:
    """Capture a git workspace snapshot.

    The diff is taken against `base` (the session's starting commit) when given, else HEAD,
    so staged changes and commits made during the session are included, not only unstaged
    edits.
    """
    workspace_dir = Path(workspace_dir)
    snapshot = WorkspaceSnapshot()
    if not is_git_repo(workspace_dir):
        return snapshot

    snapshot.branch = current_branch(workspace_dir)

    safe = _repo_filter_overrides(workspace_dir)
    # Changed and untracked files under the workspace (porcelain paths are relative to the repository root).
    status_output = _out(workspace_dir, [*safe, "status", "--porcelain", "--", "."], strip=False)
    for line in status_output.splitlines():
        if len(line) >= 3:
            status_code = line[:2]
            filename = line[3:]
            if status_code.strip():
                snapshot.changed_files.append(filename)
            if "?" in status_code:
                snapshot.untracked_files.append(filename)

    head = head_commit(workspace_dir)
    ref = base if base and _out(workspace_dir, ["cat-file", "-t", base]) == "commit" else (head or _EMPTY_TREE)
    if base and ref == base and head:
        snapshot.commits_since_base = _out(workspace_dir, ["log", "--oneline", "-n", "50", f"{base}..HEAD"]).splitlines()

    no_drivers = ["--no-ext-diff", "--no-textconv"]
    snapshot.diff_stat = _out(workspace_dir, [*safe, "diff", *no_drivers, "--stat", ref, "--", "."])
    # Secret-bearing files are listed by name above but their contents never enter a checkpoint.
    full_diff = _out(workspace_dir, [*safe, "diff", *no_drivers, ref, "--", ".", *_SECRET_FILE_EXCLUDES])
    if len(full_diff) > max_diff_chars:
        snapshot.diff_excerpt = full_diff[:max_diff_chars] + "\n... (truncated)"
    else:
        snapshot.diff_excerpt = full_diff

    return snapshot
