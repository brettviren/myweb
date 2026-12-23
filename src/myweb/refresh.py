"""Bringing what myweb derives from an item's files up to date with them.

- an org item :: its markdown, exported by ox-hugo (one that hugo renders
  itself needs none)
- a talk :: the title of its talk.json from its org source, the pages and
  such from its PDF, and its list of files
- an artifact or a doc :: a title, if it has none, from its HTML or PDF
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import export, itemedit, talkwork
from .config import Config
from .importers import HTML, HTML_TITLE
from .itemedit import Item
from .migration import head, pdfinfo


@dataclass
class Refreshed:
    item: Item
    #: What of it changed, or with a dry run would: "export" or attributes.
    changed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _talk(cfg: Config, item: Item, dry_run: bool) -> Refreshed:
    old = talkwork.read(item.dir)
    data, warnings = talkwork.refreshed(item.dir)
    changed = [k for k in data if data[k] != old.get(k)]
    if changed and not dry_run:
        talkwork.write(item.dir, data)
    return Refreshed(item, changed, warnings)


def _file(cfg: Config, item: Item, dry_run: bool) -> Refreshed:
    out = Refreshed(item)
    main = itemedit.source(item)
    if not main.exists():
        out.warnings.append(f"no {main.name} on this host")
    elif not itemedit.title(item):
        title = ""
        if main.suffix.lower() == ".pdf":
            title = pdfinfo(item.dir, main.name).title
        elif main.suffix.lower() in HTML and (m := HTML_TITLE.search(head(main, 200000))):
            title = m[1]
        if title := " ".join(title.split()):
            out.changed.append("title")
            if not dry_run:
                itemedit.set_fields(cfg, item, {"title": title})
        else:
            out.warnings.append(f"no title, and none in {main.name}")
    return out


def refresh(cfg: Config, items: list[Item], force: bool = True, dry_run: bool = False) -> list[Refreshed]:
    """Refresh ITEMS, less, without FORCE, the org items and talks that are
    not stale."""
    orgs = [i for i in items if i.bundle is not None and i.bundle.output is not None
            and (force or i.bundle.stale())]
    if not dry_run:
        export.export(cfg, [i.bundle for i in orgs], force=True)
    names = {i.name for i in orgs}
    out = []
    for item in items:
        if item.bundle is not None:
            out.append(Refreshed(item, ["export"] if item.name in names else []))
        elif item.kind == "talk":
            out.append(_talk(cfg, item, dry_run) if force or talkwork.stale(item.dir) else Refreshed(item))
        else:
            out.append(_file(cfg, item, dry_run))
    return out
