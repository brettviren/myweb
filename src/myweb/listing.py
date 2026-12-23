"""Itemized lists of what the taxa hold.

``select`` picks items, ``arrange`` orders them, ``grouped`` splits them
under headings and ``render`` shows them in one of FORMATS: a table of
chosen COLUMNS, names, paths, JSON or an org list.  ``overview`` instead
tells of the taxa themselves.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from . import itemedit, status, vcs, version
from .config import Config, ConfigError
from .status import Row

FORMATS = ("table", "names", "paths", "json", "org")


def flags(r: Row) -> str:
    return ("D" if r.draft else "-") + ("S" if r.stale else "-") + ("U" if r.uncommitted else "-")


def _shown_name(r: Row) -> str:
    return r.name + ("" if r.visibility == "public" else f" [{r.visibility}]")


#: Column name to its text of a row.
COLUMNS: dict[str, Callable[[Row], str]] = {
    "flags": flags,
    "date": lambda r: r.date,
    "deadline": lambda r: r.deadline.isoformat() if r.deadline else "",
    "todo": lambda r: r.todo,
    "words": lambda r: str(r.words),
    "figs": lambda r: str(r.figures),
    "changed": lambda r: f"{r.modified:%Y-%m-%d}",
    "audience": lambda r: r.audience,
    "visibility": lambda r: r.visibility,
    "access": lambda r: r.access,
    "taxon": lambda r: r.taxon,
    "domain": lambda r: r.domain,
    "slug": lambda r: r.slug,
    "tags": lambda r: ",".join(r.tags),
    "stamp": lambda r: r.stamp,
    "version": lambda r: r.version,
    "path": lambda r: str(r.path),
    "item": _shown_name,
    "title": lambda r: r.title,
}
NUMBERS = {"words", "figs", "items", "drafts"}
DEFAULT = ("flags", "date", "item", "title")
VERSIONED = ("stamp", "version", "item")
STATUS = ("flags", "deadline", "todo", "words", "figs", "changed", "audience", "item", "title")

SORTS: dict[str, Callable[[Row], object]] = {
    "name": lambda r: r.name,
    "date": lambda r: (r.date, r.name),
    "title": lambda r: r.title.lower(),
    "changed": lambda r: r.modified,
    "deadline": lambda r: (r.deadline or date.max, r.name),
    "words": lambda r: r.words,
}
GROUPS: dict[str, Callable[[Row], list[str]]] = {
    "taxon": lambda r: [r.taxon],
    "domain": lambda r: [r.domain],
    "year": lambda r: [r.date[:4]],
    "tag": lambda r: r.tags or [""],
    "audience": lambda r: [r.audience],
    "visibility": lambda r: [r.visibility],
}


def columns(names: str) -> list[str]:
    """The columns of a comma separated list of names, which starting with
    "+" adds to the default ones."""
    chosen = [n.strip().lower() for n in names.removeprefix("+").split(",") if n.strip()]
    if unknown := [n for n in chosen if n not in COLUMNS]:
        raise ConfigError(f"unknown column {', '.join(unknown)}, known: {', '.join(COLUMNS)}")
    if names.startswith("+"):
        # The title, of any length, stays last.
        return [c for c in DEFAULT if c != "title" and c not in chosen] + [c for c in chosen if c != "title"] + ["title"]
    return chosen


@dataclass
class Filter:
    """Which items to list, all by default."""

    patterns: tuple[str, ...] = ()
    taxa: tuple[str, ...] = ()
    domain: str | None = None
    tags: tuple[str, ...] = ()
    audience: str | None = None
    visibility: str | None = None
    access: str | None = None
    draft: bool | None = None
    since: date | None = None
    until: date | None = None

    def keeps(self, r: Row) -> bool:
        return (
            (self.domain is None or r.domain == self.domain)
            and set(self.tags) <= set(r.tags)
            and self.audience in (None, r.audience)
            and self.visibility in (None, r.visibility)
            and self.access in (None, r.access)
            and self.draft in (None, r.draft)
            and (self.since is None or r.date >= self.since.isoformat())
            and (self.until is None or "" < r.date <= self.until.isoformat())
        )


def select(cfg: Config, want: Filter) -> list[Row]:
    taxa = [itemedit.canonical(cfg, t) for t in want.taxa]
    out = [r for r in status.every(cfg, set(taxa)) if want.keeps(r)]
    if want.patterns:
        names = {i.name for p in want.patterns for t in taxa or [None]
                 for i in itemedit.matching(cfg, p, t, want.domain)}
        out = [r for r in out if r.name in names]
    return out


def add_details(cfg: Config, rows: list[Row], shown: list[str] | None, stamp: bool = False) -> None:
    """Find what costs time and only the columns SHOWN (None for all) need."""
    if shown is None or "flags" in shown:
        status.add_uncommitted(rows)
    if stamp or shown is None or {"version", "stamp"} & set(shown):
        add_versions(cfg, rows, stamp)


def _version(repo: Path | None, path: Path, stamped: bool, write: bool) -> tuple[str, str]:
    """The version of what is in PATH and the state of its stamp: "ok",
    "stale" or "updated", or "-" if its kind is not STAMPED."""
    if repo is None:
        return "", "-"
    repo, path = repo.resolve(), path.resolve()
    if not stamped:
        return version.compute(repo, path).partition("\n")[0], "-"
    st = version.stamp(repo, path, write=write)
    # What was never committed has no version to stamp.
    state = "-" if not st.new else "ok" if not st.changed else "updated" if write else "stale"
    return st.new.partition("\n")[0], state


def add_versions(cfg: Config, rows: list[Row], write: bool = False) -> None:
    """Find the version of each of ROWS.  Org items keep it in a stamp,
    version.txt, written if out of date and WRITE."""
    tops: dict[Path, Path | None] = {}
    for r in rows:
        if (top := r.path.parent) not in tops:
            tops[top] = vcs.toplevel(r.path)
    # Mostly waiting for git.  Stamps are written one by one.
    with ThreadPoolExecutor(1 if write else 8) as pool:
        found = pool.map(lambda r: _version(tops[r.path.parent], r.path, r.taxon in cfg.taxa, write), rows)
        for row, (row.version, row.stamp) in zip(rows, found):
            row.version = row.version or "(uncommitted)"


def site_version(cfg: Config, write: bool = False) -> tuple[str, str]:
    """The version of the whole site and the state of its stamp."""
    found, state = _version(cfg.site, cfg.site, True, write)
    return found or "(uncommitted)", state


def arrange(rows: list[Row], by: str = "name", reverse: bool = False, limit: int | None = None) -> list[Row]:
    out = sorted(rows, key=SORTS[by], reverse=reverse)
    return out if limit is None else out[:limit]


def grouped(rows: list[Row], by: str) -> list[tuple[str, list[Row]]]:
    """ROWS under the values of BY, in order; one with several tags is under each."""
    out: dict[str, list[Row]] = {}
    for row in rows:
        for key in GROUPS[by](row):
            out.setdefault(key, []).append(row)
    return [(key or f"(no {by})", out[key]) for key in sorted(out, key=lambda k: (k == "", k))]


def align(names: list[str], cells: list[list[str]], numbers: set[str] = NUMBERS) -> list[str]:
    """Lines of a table with column titles; a blank cell shows as "-"."""
    table = [[n.upper() for n in names], *([c or "-" for c in row] for row in cells)]
    widths = [max(len(row[i]) for row in table) for i in range(len(names))]
    return ["  ".join(f"{c:>{w}}" if n in numbers else f"{c:{w}}" for n, c, w in zip(names, row, widths)).rstrip()
            for row in table]


def table(rows: list[Row], shown: list[str] | tuple[str, ...]) -> list[str]:
    return align(list(shown), [[COLUMNS[c](r) for c in shown] for r in rows])


def _org(r: Row) -> str:
    return f"- [[file:{r.path}][{r.title or r.name}]]" + (f" ({r.date})" if r.date else "")


def as_dict(r: Row) -> dict:
    """Every column of a row, as JSON has it."""
    out: dict = {c: fn(r) for c, fn in COLUMNS.items() if c not in ("flags", "item")}
    out.update(item=r.name, tags=r.tags, words=r.words, figs=r.figures, draft=r.draft, stale=r.stale,
               uncommitted=[str(p) for p in r.uncommitted])
    return out


def render(rows: list[Row], fmt: str, shown: list[str]) -> list[str]:
    if fmt == "json":
        return [json.dumps([as_dict(r) for r in rows], indent=1, ensure_ascii=False)]
    if fmt == "table":
        return table(rows, shown) if rows else []
    one = {"names": lambda r: r.name, "paths": lambda r: str(r.path), "org": _org}[fmt]
    return [one(r) for r in rows]


def overview(cfg: Config) -> list[str]:
    """A table of the taxa: how many items and drafts each has, the date of
    the newest and where they are."""
    where = {t: cfg.taxa[t].source for t in cfg.taxa} | {
        "talks": cfg.talks_dest, "artifacts": itemedit.artifacts.root(cfg), "docs": itemedit.docs.root(cfg)}
    rows = status.every(cfg, set())
    have: dict[str, list[Row]] = {t: [] for t in itemedit.taxa(cfg)}
    for row in rows:
        have[row.taxon].append(row)
    return align(["taxon", "items", "drafts", "newest", "directory"], [
        [t, str(len(mine)), str(sum(r.draft for r in mine)), max((r.date for r in mine), default=""), str(where[t])]
        for t, mine in have.items()])
