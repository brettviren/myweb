"""Summaries of items, for the status command.

Every kind of item is summarized: the org bundles of the site's taxa, the
talks, the artifacts and the docs.  Words, figures and TODOs are counted in
an org source, so a talk has them from its org-beamer source and an
artifact or a doc has none.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import artifacts, docs, itemedit, orgmeta, talkpages, talkwork, vcs
from .config import Config
from .site import bundles


@dataclass
class Row:
    name: str  # taxon/place, as "myweb edit" takes it
    path: Path  # the item's directory
    title: str
    draft: bool
    todo: str
    deadline: date | None
    words: int
    figures: int
    audience: str
    visibility: str
    modified: datetime
    #: An ox-hugo export missing or older than its source.
    stale: bool = False
    #: Its files not committed: changed, new or deleted.
    uncommitted: list[Path] = field(default_factory=list)
    date: str = ""  # YYYY-MM-DD
    #: The access realm of a protected item.
    access: str = ""
    tags: list[str] = field(default_factory=list)
    #: Its version, as a stamp would have it, and the state of its stamp.
    version: str = ""
    stamp: str = ""

    @property
    def taxon(self) -> str:
        return self.name.partition("/")[0]

    @property
    def slug(self) -> str:
        return self.name.rpartition("/")[2]

    @property
    def domain(self) -> str:
        """The top directory of a talk, or of an artifact or doc nested in one."""
        parts = self.name.split("/")
        return parts[1] if len(parts) > 2 else ""


def _modified(path: Path) -> datetime:
    times = [p.stat().st_mtime for p in path.iterdir() if p.is_file()]
    return datetime.fromtimestamp(max(times, default=path.stat().st_mtime))


def _row(name: str, path: Path, meta: orgmeta.Meta, tags: list[str], org: orgmeta.Meta | None = None,
         stale: bool = False) -> Row:
    """The row of an item whose page metadata is META, with the counts of
    the org source ORG (default META's own)."""
    org = org or meta
    day = re.search(r"\d{4}-\d{2}-\d{2}", meta.date)
    return Row(name=name, path=path, title=meta.title, draft=meta.draft, todo=org.todo, deadline=org.deadline,
               words=org.words, figures=org.figures, audience=meta.audience, visibility=meta.visibility,
               modified=_modified(path), stale=stale, date=day[0] if day else "", access=meta.access, tags=tags)


def _talk_org(path: Path) -> orgmeta.Meta | None:
    try:
        src = talkwork.source(path)
    except talkwork.TalkWorkError:
        return None
    return orgmeta.read(src) if src.suffix == ".org" and src.is_file() else None


def every(cfg: Config, taxa: set[str]):
    """The row of every item of TAXA, canonical names (all if empty), less
    what is uncommitted and its version."""
    want = lambda name: not taxa or name in taxa  # noqa: E731
    for bundle in bundles(cfg, [t for t in taxa if t in cfg.taxa] if taxa else None):
        if want(bundle.taxon.name):
            meta = bundle.meta()
            yield _row(bundle.name, bundle.path, meta, meta.tags, stale=bundle.stale())
    if want(talkpages.SECTION):
        for talk in talkpages.load(cfg.talks_dest, cfg.talks):
            path = cfg.talks_dest / talk.dest
            yield _row(talk.name, path, talk.meta, talk.data.get("keywords") or [], _talk_org(path))
    for mod, settings in ((artifacts, cfg.artifacts), (docs, cfg.docs)):
        if want(mod.SECTION):
            for item in mod.load(mod.source_dir(cfg.site, settings), settings):
                yield _row(item.name, item.source, item.meta, item.data.get("tags") or [], orgmeta.Meta())


def add_uncommitted(rows: list[Row]) -> None:
    changes = vcs.Changes()
    for row in rows:
        row.uncommitted = changes.under(row.path)


def rows(
    cfg: Config,
    taxa: list[str] | None = None,
    tag: str | None = None,
    drafts_only: bool = True,
    domain: str | None = None,
) -> list[Row]:
    """The rows of the items of TAXA (default all) and DOMAIN with TAG, only drafts if
    DRAFTS_ONLY, by deadline then age."""
    chosen = {itemedit.canonical(cfg, t) for t in taxa or []}
    out = [row for row in every(cfg, chosen)
           if (row.draft or not drafts_only) and (not tag or tag in row.tags)
           and domain in (None, row.domain)]
    add_uncommitted(out)
    out.sort(key=lambda r: (r.deadline or date.max, r.modified))
    return out
