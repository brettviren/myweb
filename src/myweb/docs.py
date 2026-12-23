"""Docs: documents prepared outside myweb, served like talks.

A doc is any directory under the site's docs source (default
``<site>/docs``) holding a ``doc.toml``, eg::

    title = "Wire-Cell field response"
    date = 2026-11-25
    authors = ["A. Person", "B. Person"]
    summary = "A note on ..."
    tags = ["dune", "wire-cell"]
    file = "field-response.pdf"    # the document, linked from its page
    # audience, visibility, access, draft as for any page

For each build myweb writes a page for each doc the target gets, as a
leaf bundle in the cache mounted as ``content/docs`` (as for talks), and
the deploy copies the doc's files, but doc.toml, beside the page.  Docs
are listed and searchable as any page, in the tags taxonomy.

A doc's group is the top directory of its path, when it is nested.  Its
audience, visibility and access realm come from its doc.toml, else
``[docs.group.<group>]``, else ``[docs]`` of myweb.toml, so one realm on a
group protects every doc below it.  A protected doc's page directory gets
the realm's .htaccess, which covers its files too.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import fileitems
from .config import Config
from .fileitems import ItemError
from .orgmeta import Meta

SECTION = "docs"
META = "doc.toml"


class DocError(ItemError):
    pass


@dataclass
class Doc:
    dest: str  # path relative to the docs source
    data: dict
    source: Path
    meta: Meta = field(default_factory=Meta)

    @property
    def name(self) -> str:
        return f"{SECTION}/{self.dest}"

    @property
    def url_path(self) -> str:
        return f"{SECTION}/{self.dest}/"

    @property
    def section(self) -> str:
        return SECTION

    @property
    def file(self) -> str:
        return str(self.data.get("file") or "")

    @property
    def group(self) -> str:
        return fileitems.group_of(self.dest)


def source_dir(site: Path, settings: dict) -> Path:
    path = Path(settings.get("source", SECTION)).expanduser()
    return path if path.is_absolute() else site / path


def load(root: Path, settings: dict | None = None) -> list[Doc]:
    """Every doc under ROOT, newest first."""
    settings = settings or {}
    out = []
    for dest, source, data in fileitems.scan(root, META, DocError):
        doc = Doc(dest, data, source)
        doc.meta = fileitems.meta(data, dest, settings)
        out.append(doc)
    out.sort(key=lambda d: (d.meta.date, d.dest), reverse=True)
    return out


def front_matter(doc: Doc) -> dict:
    vis = doc.meta.visibility
    fm = {
        "title": doc.meta.title,
        "date": doc.meta.date or None,
        "summary": str(doc.data.get("summary", "")),
        "tags": doc.meta.tags,
        "params": {
            "doc": True,
            "authors": doc.data.get("authors") or [],
            "file": doc.file,
        },
    }
    if not fm["date"]:
        del fm["date"]
    if vis != "public":
        fm["build"] = {"list": "never"}
        fm["params"]["visibility"] = vis
        fm["tags"] = []
    return fm


SECTION_PAGE = {"title": "Docs", "params": {"doclist": True}}


def write(docs: list[Doc], where: Path) -> Path:
    """Write the docs as Hugo leaf bundles under WHERE, replacing it."""
    if where.exists():
        shutil.rmtree(where)
    where.mkdir(parents=True)
    (where / "_index.md").write_text(json.dumps(SECTION_PAGE) + "\n")
    for doc in docs:
        page = where / doc.dest
        page.mkdir(parents=True, exist_ok=True)
        fm = json.dumps(front_matter(doc), indent=1, ensure_ascii=False)
        (page / "index.md").write_text(fm + "\n\n" + str(doc.data.get("summary", "")) + "\n")
    return where


def copy(doc: Doc, dest: Path) -> list[str]:
    """Copy the doc's files, less doc.toml, into DEST.  Annexed files whose
    content is not on this host are skipped: return warnings."""
    warnings = fileitems.copy(doc.name, doc.source, META, doc.file or META, dest)
    if not doc.file:
        warnings.append(f"{doc.name}: no file, the page links nothing")
    return warnings


def root(cfg: Config) -> Path:
    return source_dir(cfg.site, cfg.docs)


KIND = fileitems.Kind(
    "doc", META, "file",
    (
        fileitems.TITLE,
        fileitems.Field("authors", "list", "who wrote it"),
        fileitems.DATE,
        fileitems.SUMMARY,
        fileitems.TAGS,
        fileitems.Field("file", "str", "the document, linked from its page", derived=True),
        fileitems.ORIGIN,
        *fileitems.access_fields(),
    ),
    root,
)
