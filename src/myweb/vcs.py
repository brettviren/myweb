"""git and datalad operations on the site dataset."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class VcsError(Exception):
    pass


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True
    )
    if check and proc.returncode:
        raise VcsError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def is_repo(path: Path) -> bool:
    return (path / ".git").exists()


def save(repo: Path, message: str, paths: list[Path] | None = None) -> None:
    """Record changes, with datalad if this is a dataset, else plain git.
    With PATHS, only those (files or directories) are recorded, whatever
    else is staged."""
    rels = [str(p.relative_to(repo)) if p.is_absolute() else str(p) for p in paths or []]
    if (repo / ".datalad").is_dir() and shutil.which("datalad"):
        cmd = ["datalad", "save", "-d", str(repo), "-m", message, *rels]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode:
            raise VcsError(f"datalad save: {proc.stderr.strip() or proc.stdout.strip()}")
        return
    git(repo, "add", "-A", "--", *(rels or ["."]))
    if git(repo, "diff", "--cached", "--name-only", "--", *rels):
        git(repo, "commit", "-q", "-m", message, *(["--", *rels] if rels else []))


def toplevel(path: Path) -> Path | None:
    """The top of the repository holding PATH, None if none does."""
    path = path if path.is_dir() else path.parent
    proc = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return Path(proc.stdout.strip()) if proc.returncode == 0 else None


def ignored(path: Path) -> bool:
    """True if git ignores PATH, in an existing directory, or no repository holds it."""
    return subprocess.run(["git", "-C", str(path.parent), "check-ignore", "-q", str(path)],
                          capture_output=True).returncode != 1


def changes(repo: Path) -> list[Path]:
    """The files of REPO not committed: changed, staged, deleted or new
    (less those ignored), as absolute paths."""
    # Not git(), whose strip would eat the leading blank of " M path".
    proc = subprocess.run(["git", "-C", str(repo), "status", "--porcelain=v1", "-z", "--untracked-files=all",
                           "--no-renames", "--ignore-submodules=all"], capture_output=True, text=True)
    if proc.returncode:
        raise VcsError(f"git status in {repo}: {proc.stderr.strip()}")
    out = proc.stdout
    return [repo / entry[3:] for entry in out.split("\0") if len(entry) > 3]


class Changes:
    """The uncommitted files under directories, asking git once per repository."""

    def __init__(self) -> None:
        self._repos: dict[Path, list[Path]] = {}

    def under(self, path: Path) -> list[Path]:
        top = toplevel(path)
        if top is None:
            return []
        if top not in self._repos:
            self._repos[top] = changes(top)
        path = path.resolve()
        # Not resolving the file itself: an annexed one links into .git.
        return [f for f in self._repos[top] if (f.parent.resolve() / f.name).is_relative_to(path)]


def tags(repo: Path, pattern: str) -> list[str]:
    out = git(repo, "tag", "--list", pattern)
    return out.split() if out else []


def tag(repo: Path, name: str, message: str) -> None:
    git(repo, "tag", "-a", name, "-m", message)
