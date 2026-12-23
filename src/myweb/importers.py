"""Migrating docs, artifacts and org items from old trees of files.

migration.py does the migrating; here is what is particular to each taxon
but talks (see talks.py).  An old tree may hold dates and groups in its
paths as talks do, eg ``dune/2023/06/06/report.pdf``.

- docs :: a PDF or other document.  Only the file itself is taken, as all
  of a doc's directory is served.  It goes to ``[<group>/]<slug>/``.
- artifacts :: a directory with an ``index.html``, taken whole, else a
  lone HTML file with the local files it links.  Likewise placed.
- org taxa :: an org file that is not slides, with the local files it
  links.  It goes to ``<slug>/`` as the item's source, given the keywords of
  the taxon's archetype that it lacks, so it starts as a draft.

The old tree of a taxon is its ``migrate_from`` in the configuration, else
where it was last scanned.  The state of the site's taxa is in
``<site>/migration/<taxon>/``.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tomllib
from datetime import date
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import artifacts, authoring, check, docs, fileitems, itemedit, migration, orgmeta, talks, tomlwrite
from .config import Config, Taxon
from .itemedit import Item
from .migration import (GENERIC, ORG_DATE, PLOTTERS, TEX_DATE, Candidate, Kind, MigrationError, Scan, State,
                        compact_date, generated, head, open_inventory, parse_loose_date, path_info, pdfinfo, set_date, slug,
                        walk)
from .site import Bundle

OFFICE = {".odt", ".doc", ".docx", ".rtf", ".epub", ".djvu", ".ps"}
HTML = {".html", ".htm"}
HTML_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
ORG_TITLE = re.compile(r"^#\+title:\s*(.+)$", re.I | re.M)
ORG_LINK = re.compile(r"\[\[(?:file:)?([^]:]+?)(?:::[^]]*)?\]")


def review_fields(noun: str) -> dict:
    return {
        "is_item": f"true if this belongs on the web site as one of its {noun}s; false for drafts of another, scraps, "
                   "figures, generated files",
        "owner_is_author": "true if the owner is an author, false if it is someone else's, null if unknown",
        "title": "the title, plain text without markup",
        **({"authors": "list of author names as given"} if noun == "doc" else {}),
        "summary": "1 to 3 plain sentences on what it is about, for a web listing and search",
        "keywords": "up to 10 lower case keywords, its tags",
        "date": "its date, YYYY-MM-DD, if the derived date is wrong, else empty",
        "topic_slug": "a better short lower-case-hyphenated name if the derived topic is generic or wrong, else empty",
        "problems": f"list of reasons this {noun} is ambiguous to migrate, empty if none; these block migration",
        "notes": "list of non-blocking remarks",
    }


# ---- finding candidates

def _candidate(root: Path, reldir: str, name: str, kind: str, files: dict[str, str], tree: bool = False,
               pdf=None, title: str = "", grouped: bool = True) -> Candidate:
    """The candidate that is the file NAME in RELDIR or, if TREE, RELDIR."""
    stem = os.path.splitext(name)[0]
    parts = reldir.split("/") if reldir else []
    cand = Candidate(id="/".join([*parts, stem]), dir=reldir, stem=stem, kind=kind, files=files, pdf=pdf, title=title)
    own = parts.pop() if tree else stem  # what names it
    if grouped and parts and not compact_date(parts[0]):
        cand.group = slug(parts.pop(0))
    info = path_info(parts, own)
    text = "".join(head(root / files[r]) for r in ("org", "tex") if r in files)
    if m := ORG_DATE.search(text) or TEX_DATE.search(text):
        cand.source_date = m[1].strip()
    main = root / next(iter(files.values()))
    set_date(cand, info, parse_loose_date(cand.source_date), date.fromtimestamp(main.stat().st_mtime).isoformat())
    dated = compact_date(own)
    cand.topic = (dated[2] if dated else own) or info.topic or own
    if slug(cand.topic) in GENERIC and (info.topic or cand.group):
        cand.topic = info.topic or cand.group
    h = hashlib.md5()
    for path in sorted(p for p in (root / reldir).rglob("*") if p.is_file()) if tree else map(root.joinpath, files.values()):
        h.update(f"{path.relative_to(root)}:{path.stat().st_size}:{int(path.stat().st_mtime)}".encode())
    cand.fingerprint = h.hexdigest()
    return cand


def _place(cand: Candidate, when: str, topic: str) -> str:
    return "/".join(p for p in (cand.group, slug(topic) or "item") if p)


def _regroup(cand: Candidate, old: str) -> str:
    """OLD in the candidate's group, if both have one."""
    group, _, rest = old.rpartition("/")
    return f"{cand.group}/{rest}" if group and cand.group else old


def _settle(result: Scan) -> Scan:
    """Mark copies of the same PDF as duplicates and choose destinations."""
    first: dict[str, Candidate] = {}
    taken: set[str] = set()
    for c in sorted(result.candidates.values(), key=lambda c: (len(c.id), c.id)):
        if c.pdf and first.setdefault(c.pdf.md5, c) is not c:
            c.duplicate_of = first[c.pdf.md5].id
            continue
        base = _place(c, c.date, c.topic)
        c.dest, n = base, 1
        while c.dest in taken:
            n += 1
            c.dest = f"{base}-{n}"
        taken.add(c.dest)
    return result


def _files_of(root: Path):
    """Yield (reldir, names by stem and extension) of the directories of ROOT."""
    for reldir, names in walk(root):
        by_stem: dict[str, dict[str, str]] = {}
        reldir = "" if reldir == "." else reldir
        for name in names:
            path = root / reldir / name
            if not generated(name) and path.is_file() and path.stat().st_size:
                stem, ext = os.path.splitext(name)
                by_stem.setdefault(stem, {})[ext.lower()] = path.relative_to(root).as_posix()
        yield reldir, by_stem


def scan_docs(root: Path, known: dict[str, Candidate]) -> Scan:
    result = Scan(root)
    for reldir, by_stem in _files_of(root):
        for stem, exts in by_stem.items():
            main = next((e for e in (".pdf", *sorted(OFFICE)) if e in exts), "")
            if not main:
                continue
            pdf = None
            if main == ".pdf":
                old = known.get(f"{reldir}/{stem}" if reldir else stem)
                mtime = date.fromtimestamp((root / exts[main]).stat().st_mtime).isoformat()
                same = old and old.pdf and old.pdf.path == exts[main] and old.pdf.mtime == mtime
                pdf = old.pdf if same else pdfinfo(root, exts[main])
                made = f"{pdf.creator} {pdf.producer}".lower()
                if pdf.pages <= 1 and any(tool in made for tool in PLOTTERS):
                    continue  # a figure
            files = {"pdf" if main == ".pdf" else "office": exts[main]}
            files.update({e[1:]: exts[e] for e in (".org", ".tex") if e in exts})
            cand = _candidate(root, reldir, Path(exts[main]).name, main[1:], files, pdf=pdf)
            if pdf and pdf.slides:
                cand.flags.append("slides")  # a talk?
            result.candidates[cand.id] = cand
    return _settle(result)


def scan_artifacts(root: Path, known: dict[str, Candidate]) -> Scan:
    result = Scan(root)
    trees: list[str] = []
    for reldir, by_stem in _files_of(root):
        if any(reldir.startswith(t + "/") for t in trees):
            continue
        # The root's own index.html does not make all of it one artifact.
        tree = bool(reldir) and ".html" in by_stem.get("index", {})
        if tree:
            trees.append(reldir)
        for stem, exts in by_stem.items():
            ext = next((e for e in sorted(HTML, reverse=True) if e in exts), "")
            if not ext or (tree and stem != "index"):
                continue
            files = {"html": exts[ext]}
            m = HTML_TITLE.search(head(root / exts[ext], 200000))
            title = " ".join(unescape(m[1]).split()) if m else ""
            cand = _candidate(root, reldir, Path(exts[ext]).name, "tree" if tree else "html", files, tree, title=title)
            if ".org" in exts:
                cand.flags.append("exported-from-org")
            result.candidates[cand.id] = cand
    return _settle(result)


def scan_org(root: Path, known: dict[str, Candidate]) -> Scan:
    result = Scan(root)
    for reldir, by_stem in _files_of(root):
        for stem, exts in by_stem.items():
            if ".org" not in exts:
                continue
            text = head(root / exts[".org"])
            if talks.BEAMER.search(text):
                continue
            m = ORG_TITLE.search(text)
            cand = _candidate(root, reldir, Path(exts[".org"]).name, "org", {"org": exts[".org"]},
                              title=m[1].strip() if m else "", grouped=False)
            if talks.TEMPLATES.match(stem):
                cand.flags.append("template")
            result.candidates[cand.id] = cand
    return _settle(result)


# ---- the files that go with one

def _main(cand: Candidate) -> str:
    """The name of the candidate's own file."""
    return Path(next(iter(cand.files.values()))).name


def _material(cand: Candidate, material: list[Candidate]) -> list[str]:
    """The files of the MATERIAL in the candidate's directory, relative to it."""
    return [Path(p).name for c in material if c.dir == cand.dir for p in c.files.values()]


def _local(root: Path, cand: Candidate, links: list[str], live: list[Candidate]) -> list[str]:
    """Those of LINKS that are files in the candidate's directory or below,
    but not other candidates."""
    top = (root / cand.dir).resolve()
    others = {(root / p).resolve() for c in live if c.id != cand.id for p in c.files.values()}
    out = []
    for link in links:
        parts = urlsplit(link)
        path = (top / unquote(parts.path)).resolve() if parts.path and not (parts.scheme or parts.netloc) else top
        if path.is_file() and path.is_relative_to(top) and path not in others:
            out.append(path.relative_to(top).as_posix())
    return out


def _unique(names: list[str]) -> list[str]:
    return list(dict.fromkeys(names))


def files_doc(root: Path, cand: Candidate, live: list[Candidate], material: list[Candidate]) -> list[str]:
    return _unique([_main(cand), *_material(cand, material)])


def files_artifact(root: Path, cand: Candidate, live: list[Candidate], material: list[Candidate]) -> list[str]:
    top = root / cand.dir
    if cand.kind == "tree":
        return [os.path.normpath(os.path.join(rel, n)) for rel, names in walk(top) for n in names
                if not generated(n) and (top / rel / n).is_file()]
    links = check.links((top / _main(cand)).read_text(errors="replace"))
    return _unique([_main(cand), *_local(root, cand, links, live), *_material(cand, material)])


def files_org(root: Path, cand: Candidate, live: list[Candidate], material: list[Candidate]) -> list[str]:
    """What the org file links, but not itself: write makes the source of it."""
    text = (root / cand.files["org"]).read_text(errors="replace")
    links = [m[1].strip() for m in ORG_LINK.finditer(text)]
    found = _unique([*_local(root, cand, links, live), *_material(cand, material)])
    return [f for f in found if f != _main(cand)]


# ---- metadata

def _write_toml(cfg: Config, kind: fileitems.Kind, root: Path, item: Path, cand: Candidate, review: dict) -> None:
    """Write the item's TOML.  What it already has is kept."""
    path = item / kind.meta_file
    known = {f.key for f in kind.fields}
    pdf_author = cand.pdf.author if cand.pdf else ""
    data = {
        "title": review.get("title") or cand.best_title,
        "date": review.get("date") or cand.date,
        "authors": review.get("authors") or ([pdf_author] if pdf_author else []),
        "summary": review.get("summary", ""),
        "tags": review.get("keywords") or [],
        **{k: review[k] for k in talks.KEPT_FIELDS if review.get(k)},
    }
    old = tomllib.loads(path.read_text()) if path.exists() else {}
    data.update({k: v for k, v in old.items() if v not in ("", [])})
    data[kind.main] = _main(cand)
    data["origin"] = fileitems.origin(root / next(iter(cand.files.values())))
    extra = {k: v for k, v in data.items() if k not in known and k in old}
    values = fileitems.check(kind, {k: v for k, v in data.items() if k in known})
    path.write_text(fileitems.toml(kind, values) + (("\n" + tomlwrite.dumps(extra)) if extra else ""))


def _set_toml(kind: fileitems.Kind, item: Path, values: dict) -> None:
    path = item / kind.meta_file
    path.write_text(tomlwrite.dumps({**tomllib.loads(path.read_text()), **values}))


def _header(text: str) -> dict[str, str]:
    """The keywords at the start of org TEXT, as written."""
    out: dict[str, str] = {}
    for line in text.splitlines(keepends=True)[:orgmeta.header_end(text)]:
        if m := orgmeta.KEYWORD.match(line):
            out.setdefault(m["key"], m["val"])
    return out


def _write_org(cfg: Config, taxon: Taxon, root: Path, item: Path, cand: Candidate, review: dict) -> None:
    """Write the item's source: the old org file with the keywords the item
    already has, else those of its review, else its own, else the archetype's."""
    bundle = Bundle(taxon, item)
    text = (root / cand.files["org"]).read_text(errors="replace")
    made = authoring.source_text(cfg, taxon, item.name, review.get("title") or cand.best_title,
                                 review.get("keywords") or [], date.fromisoformat(review.get("date") or cand.date))
    wanted = _header(made)
    have = {k.lower() for k in _header(text)}
    tags = {"hugo_tags", "tags[]"}
    given = {"title", "date"} | (tags if review.get("keywords") else set())
    wanted = {k: v for k, v in wanted.items() if k.lower() in given or k.lower() not in have}
    if review.get("access"):
        wanted.update(visibility="protected", access=review["access"])
    if bundle.source.exists():
        wanted.update(_header(bundle.source.read_text()))
    for key, val in reversed(wanted.items()):
        text = orgmeta.set_keyword(text, key, val)
    if review.get("summary") and not orgmeta.summary(text):
        text = orgmeta.set_summary(text, review["summary"], taxon.render)
    bundle.source.write_text(text)


def _protect_org(taxon: Taxon, item: Path, realm: str) -> None:
    source = Bundle(taxon, item).source
    text = orgmeta.set_keyword(source.read_text(), "access", realm)
    source.write_text(orgmeta.set_keyword(text, "visibility", "protected"))


# ---- the kinds

def kind_of(cfg: Config, taxon: str) -> Kind:
    if taxon == talks.KIND.taxon:
        return talks.KIND
    if taxon in cfg.taxa:
        t = cfg.taxa[taxon]
        return Kind(
            taxon=taxon, noun=taxon.removesuffix("s"), scan=scan_org, files=files_org,
            place=lambda cand, when, topic: slug(topic) or "item", regroup=lambda cand, old: old,
            write=lambda root, item, cand, review, copied: _write_org(cfg, t, root, item, cand, review),
            meta_file=lambda item: Bundle(t, item).source,
            protect=lambda item, realm: _protect_org(t, item, realm),
            review_fields=review_fields(taxon.removesuffix("s")),
        )
    kind, scan, files = {
        artifacts.SECTION: (artifacts.KIND, scan_artifacts, files_artifact),
        docs.SECTION: (docs.KIND, scan_docs, files_doc),
    }[taxon]
    return Kind(
        taxon=taxon, noun=kind.name, scan=scan, files=files, place=_place, regroup=_regroup,
        write=lambda root, item, cand, review, copied: _write_toml(cfg, kind, root, item, cand, review),
        meta_file=lambda item: item / kind.meta_file, nests=False,
        protect=lambda item, realm: _set_toml(kind, item, {"visibility": "protected", "access": realm}),
        review_fields=review_fields(kind.name),
    )


def state(cfg: Config, taxon: str) -> State:
    """The state of migrating to TAXON, a canonical name."""
    if taxon == talks.KIND.taxon:
        if not cfg.talks_dest.is_dir():
            raise MigrationError(f"no talks dataset at {cfg.talks_dest}")
        return talks.state(cfg.talks_dest)
    where = cfg.site / "migration" / taxon
    dest = cfg.taxa[taxon].source if taxon in cfg.taxa else {
        artifacts.SECTION: artifacts.root, docs.SECTION: docs.root}[taxon](cfg)
    return State(kind_of(cfg, taxon), dest, where, where / "MIGRATION.org")


def old_tree(cfg: Config, st: State, given: Path | None = None) -> Path:
    """The old tree of ST's taxon: GIVEN, else as configured, else as last scanned."""
    if given:
        return given.expanduser().resolve()
    if st.kind.taxon in cfg.migrate_from:
        return cfg.migrate_from[st.kind.taxon]
    if st.inventory_path.exists() and (source := st.load().get("source")):
        return Path(source)
    raise MigrationError(f"no old tree of {st.kind.taxon}: give --from DIR or set its migrate_from")


def states(cfg: Config, taxa: list[str], known: list[str]) -> list[State]:
    """The states of migrating to TAXA, else to those of KNOWN that have an
    old tree configured or have been scanned."""
    if taxa:
        return [state(cfg, t) for t in taxa]
    out = []
    for name in known:
        if name == talks.KIND.taxon and not cfg.talks_dest.is_dir():
            continue
        st = state(cfg, name)
        if st.inventory_path.exists() or (name in cfg.migrate_from and cfg.migrate_from[name].is_dir()):
            out.append(st)
    return out


def split_ids(sts: list[State], ids: list[str]) -> list[tuple[State, list[str]]]:
    """Each of STS with those of IDS it has candidates for; all of them if no IDS."""
    if not ids:
        return [(st, []) for st in sts]
    have = [(st, st.load()["items"]) for st in sts]
    for cid in ids:
        in_ = [st.kind.taxon for st, items in have if cid in items]
        if len(in_) != 1:
            raise MigrationError(f"{cid!r} is a candidate for {', '.join(in_)}: give -t TAXON" if in_
                                 else f"no candidate {cid!r}")
    return [(st, mine) for st, items in have if (mine := [c for c in ids if c in items])]


# ---- bringing in later changes

def _pull_files(cfg: Config, item: Item, src: Path | None) -> str:
    """Copy again the file an artifact or doc was made from, from SRC if it
    moved, else a whole directory SRC over an artifact's.  Return where from."""
    data, kind = itemedit.toml_of(item)
    if src is None and not data.get("origin"):
        raise MigrationError(f"{item.name} does not say what it was made from; give --from")
    src = (src or Path(data["origin"])).expanduser()
    if src.is_dir() and item.kind == "artifact":
        files = {rel: src / rel for d, names in walk(src) for n in names
                 if not generated(n) and (rel := os.path.normpath(os.path.join(d, n))) != kind.meta_file}
    elif src.is_file():
        files = {src.name: src}
        old = item.dir / (data.get(kind.main) or src.name)
        if old.name != src.name and (old.is_file() or old.is_symlink()):
            old.unlink()
        data[kind.main] = src.name
    else:
        raise MigrationError(f"{src} is not {'a file or directory' if item.kind == 'artifact' else 'a file'} on this host")
    for rel, path in files.items():
        to = item.dir / rel
        to.parent.mkdir(parents=True, exist_ok=True)
        if to.is_symlink():  # into the annex
            to.unlink()
        shutil.copy2(path, to)
    data["origin"] = fileitems.origin(src)
    itemedit.write_toml(item, data)
    return data["origin"]


def pull(cfg: Config, item: Item, src: Path | None = None) -> tuple[str, str]:
    """Bring in the changes made to ITEM where it came from: the old tree if
    it was migrated, else the file an artifact or doc was made from.  SRC is
    where that is now, if it moved.  Return where from and the item's name."""
    if item.taxon != talks.KIND.taxon or cfg.talks_dest.is_dir():
        st = state(cfg, item.taxon)
        place = item.dir.resolve().relative_to(st.dest.resolve()).as_posix()
        if any(e.get("dest") == place for e in st.load()["items"].values()):
            root = old_tree(cfg, st)
            open_inventory(st)
            cid, place = migration.pull(st, root, item.dir, src)
            migration.write_report(st, st.load())
            return cid, f"{item.taxon}/{place}"
    if item.kind in ("artifact", "doc"):
        return _pull_files(cfg, item, src), item.name
    raise MigrationError(f"{item.name} was not migrated, nothing to pull")
