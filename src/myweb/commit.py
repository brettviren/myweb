"""Committing items: their uncommitted files, or all of the datasets'.

An item lives in the site dataset (org bundles, artifacts, docs) or the
talks dataset (talks), so a commit of items makes one commit in each
dataset holding any of them, of only the files in their directories.
Committing everything commits all changes of the site and talks datasets.
Each commit is a ``datalad save`` in a dataset, else a git commit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import vcs
from .config import Config
from .itemedit import Item


@dataclass
class Plan:
    """One commit: in REPO, of the directories DIRS (all of it if none)."""

    repo: Path
    dirs: list[Path] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    #: The uncommitted files it would commit.
    files: list[Path] = field(default_factory=list)


def plan(cfg: Config, items: list[Item] | None = None) -> list[Plan]:
    """The commits of ITEMS, else of all of the site and talks datasets,
    less those with nothing to commit."""
    plans: dict[Path, Plan] = {}
    if items is None:
        for repo in (cfg.site, cfg.talks_dest):
            top = vcs.toplevel(repo) if repo.is_dir() else None
            if top and top not in plans:
                plans[top] = Plan(top, files=vcs.changes(top))
        return [p for p in plans.values() if p.files]
    changes = vcs.Changes()
    for item in items:
        top = vcs.toplevel(item.dir)
        if top is None:
            continue
        p = plans.setdefault(top, Plan(top))
        if item.dir not in p.dirs:
            p.dirs.append(item.dir)
            p.names.append(item.name)
            p.files += changes.under(item.dir)
    return [p for p in plans.values() if p.files]


def message(p: Plan, given: str = "") -> str:
    """GIVEN, else a message naming what P commits."""
    if given:
        return given
    if not p.names:
        return "myweb commit: all changes"
    shown = ", ".join(p.names[:5]) + (f" and {len(p.names) - 5} more" if len(p.names) > 5 else "")
    return f"myweb commit: {shown}"


def commit(p: Plan, given: str = "") -> str:
    """Make the commit P plans.  Return its message."""
    text = message(p, given)
    vcs.save(p.repo, text, [d.resolve().relative_to(p.repo.resolve()) for d in p.dirs] or None)
    return text
