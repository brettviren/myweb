"""Finding talks in an old talks tree, to migrate them to the talks dataset.

The old tree (eg ~/sync/talks) is only read.  migration.py does the
migrating; here is what is particular to talks: what looks like one, its
group, date and topic, the files that go with it and its ``talk.json``.
A talk goes to ``<group>/<YYYY>/<MM>/<DD>/<topic>/`` of the dataset, whose
``migration/`` holds the state and ``MIGRATION.org`` the report.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

from .migration import (GENERIC, ORG_DATE, TEX_DATE, VERSION, Candidate, Kind, Scan, State, generated, head,
                        parse_loose_date, path_info, pdfinfo, set_date, skip_dir, slug, walk)

#: talk.json fields a person may set, which migrating again keeps.
KEPT_FIELDS = ("audience", "visibility", "access", "draft")
SLIDE_SOURCES = {".org": "org-beamer", ".tex": "latex-beamer", ".odp": "impress", ".sxi": "impress",
                 ".ppt": "powerpoint", ".pptx": "powerpoint", ".key": "keynote"}
OFFICE = {".odp", ".sxi", ".ppt", ".pptx", ".key"}
#: Directories holding other people's material, copied with a talk but
#: never themselves holding a talk of the owner.
OTHERS_DIRS = {"other", "others"}
#: Directories of build products: anything found under one is a copy.
BUILD_DIRS = {"build"}
#: Top level files that are templates, not talks.
TEMPLATES = re.compile(r"^(setup.*|empty-talk|skel|test|readme)$", re.I)
BEAMER = re.compile(r"\\documentclass(\[[^]]*\])?\{beamer\}|^#\+(setupfile:.*talks/setup|beamer_|startup:.*beamer|latex_class:\s*beamer)", re.I | re.M)


def _is_slide_source(path: Path, ext: str) -> bool:
    if ext in OFFICE:
        return True
    if ext in (".org", ".tex"):
        return bool(BEAMER.search(head(path)))
    return False


def scan(root: Path, known: dict[str, Candidate] | None = None) -> Scan:
    """Find talk candidates under ROOT.  Unchanged PDFs reuse KNOWN's pdfinfo."""
    known = known or {}
    result = Scan(root)
    for reldir, files in walk(root):
        reldir = "" if reldir == "." else reldir
        parts = reldir.split("/") if reldir else []
        if any(p in OTHERS_DIRS for p in parts):
            continue
        by_stem: dict[str, dict[str, str]] = {}
        for name in files:
            if generated(name):
                continue
            stem, ext = os.path.splitext(name)
            ext = ext.lower()
            if ext == ".pdf" or ext in SLIDE_SOURCES:
                path = root / reldir / name
                if not path.exists():  # dangling symlink
                    continue
                by_stem.setdefault(stem, {})[ext] = f"{reldir}/{name}" if reldir else name
        for stem, exts in by_stem.items():
            cand = _candidate(root, reldir, parts, stem, exts, known)
            if cand:
                result.candidates[cand.id] = cand
    _place(result)
    return result


def _candidate(root, reldir, parts, stem, exts, known) -> Candidate | None:
    sources = {e: p for e, p in exts.items() if e != ".pdf" and _is_slide_source(root / p, e)}
    pdf = None
    empty = ".pdf" in exts and (root / exts[".pdf"]).stat().st_size == 0
    if ".pdf" in exts and not empty:
        rel = exts[".pdf"]
        old = known.get(f"{reldir}/{stem}" if reldir else stem)
        mtime = date.fromtimestamp((root / rel).stat().st_mtime).isoformat()
        if old and old.pdf and old.pdf.path == rel and old.pdf.mtime == mtime:
            pdf = old.pdf
        else:
            pdf = pdfinfo(root, rel)
    if not sources and not (pdf and pdf.slides):
        return None
    cid = f"{reldir}/{stem}" if reldir else stem
    cand = Candidate(id=cid, dir=reldir, stem=stem, pdf=pdf)
    if empty:
        cand.flags.append("empty-pdf")
    if any(p in BUILD_DIRS for p in parts):
        cand.flags.append("in-build-dir")
    if pdf:
        cand.files["pdf"] = pdf.path
    for ext, path in sources.items():
        role = "office" if ext in OFFICE else ext[1:]
        cand.files[role] = path
    if ".org" in sources:
        cand.kind = "org-beamer"
        if ".tex" in exts:
            cand.files["tex"] = exts[".tex"]
    elif ".tex" in sources:
        cand.kind = "latex-beamer"
    elif sources:
        cand.kind = SLIDE_SOURCES[next(iter(sources))]
    if ".org" in exts and "org" not in cand.files:
        cand.files["org"] = exts[".org"]  # an org next to a PDF, eg notes for it
    h = hashlib.md5()
    for role in sorted(cand.files):
        p = root / cand.files[role]
        h.update(f"{role}:{p.stat().st_size}:{int(p.stat().st_mtime)}".encode())
    cand.fingerprint = h.hexdigest()

    if not parts:
        cand.flags.append("top-level" if not TEMPLATES.match(stem) else "template")
        return cand
    cand.group = parts[0]
    info = path_info(parts[1:], stem)
    srcdate = ""
    for role in ("org", "tex"):
        if role in cand.files:
            text = head(root / cand.files[role])
            m = (ORG_DATE if role == "org" else TEX_DATE).search(text)
            if m and m[1].strip():
                cand.source_date = m[1].strip()
                srcdate = parse_loose_date(cand.source_date)
                break
    set_date(cand, info, srcdate)
    cand.series = info.series
    cand.topic = info.topic
    if info.extra:
        cand.flags.append("nested")
        cand.topic = info.extra[-1]
    if not cand.topic or slug(cand.topic) in GENERIC:
        cand.topic = stem if slug(stem) not in GENERIC else (cand.topic or stem)
    return cand


def _rank(c: Candidate) -> tuple:
    """Prefer, among duplicates: a full path date in a date tree, sources,
    a short path."""
    return (c.date_precision != "day", not re.match(r"^[^/]+/\d{4}/", c.id), "org" not in c.files and "tex" not in c.files
            and "office" not in c.files, len(c.id))


def place(cand: Candidate, when: str, topic: str) -> str:
    return f"{cand.group}/{when.replace('-', '/')}/{slug(topic)}"


def _place(result: Scan) -> None:
    """Find duplicates, flag shared directories, choose unique destinations."""
    cands = list(result.candidates.values())
    by_md5: dict[str, list[Candidate]] = {}
    for c in cands:
        if c.pdf:
            by_md5.setdefault(c.pdf.md5, []).append(c)
    by_key: dict[tuple, list[Candidate]] = {}
    for c in cands:
        by_key.setdefault((c.group, c.date, c.stem), []).append(c)
    for groups in (by_md5.values(), by_key.values()):
        for same in groups:
            if len(same) > 1:
                best = min(same, key=_rank)
                for c in same:
                    if c is not best and not c.duplicate_of:
                        c.duplicate_of = best.id
    by_dir: dict[str, list[Candidate]] = {}
    for c in cands:
        if not c.duplicate_of:
            by_dir.setdefault(c.dir, []).append(c)
    for same in by_dir.values():
        if len(same) > 1:
            for c in same:
                c.flags.append("shared-dir")
                if c.topic != c.stem and slug(c.stem) not in GENERIC:
                    c.series = c.series or c.topic
                    c.topic = c.stem
    taken: set[str] = set()
    for c in sorted(cands, key=lambda c: c.id):
        if c.duplicate_of or not c.group or not c.date:
            continue
        base = place(c, c.date, c.topic if slug(c.topic) else c.stem if slug(c.stem) else "talk")
        dest, n = base, 1
        while dest in taken:
            n += 1
            dest = f"{base}-{n}"
        taken.add(dest)
        c.dest = dest


REVIEW_FIELDS = {
    "is_talk": "true if this is a presentation (slides) given or prepared by the owner; false for figures, notes, posters, papers, templates",
    "owner_is_author": "true if Brett Viren is an author or presenter, false if it is someone else's talk, null if unknown",
    "title": "the talk title, plain text without LaTeX",
    "subtitle": "subtitle if one is used, else empty",
    "short_title": "short title if one is given, else empty",
    "authors": "list of author names as given",
    "venue": "meeting, workshop, conference, institution or event where given, if it can be determined, else empty",
    "event_url": "URL of the event (eg indico) if given, else empty",
    "slide_date": "date shown in the talk (title slide), ISO YYYY-MM-DD if possible, else empty",
    "summary": "2 to 4 plain sentences on what the talk is about and its main points, for a web listing and search",
    "keywords": "5 to 10 lower case keywords",
    "topic_slug": "a better short lower-case-hyphenated topic name if the derived topic is generic or wrong, else empty",
    "problems": "list of reasons this talk is ambiguous to migrate (eg unsure it is a talk, wrong date, someone else's), empty if none; these block migration",
    "notes": "list of non-blocking remarks, eg slide date differs from the path date, overlaps another talk",
}


def copy_set(root: Path, cand: Candidate, others: list[Candidate], material: list[Candidate] | None = None) -> list[str]:
    """Relative paths (under the candidate's dir) to copy for a talk: its
    directory less generated files, the own files of the OTHERS (every
    other candidate but the MATERIAL, those the owner calls that) and any
    subdirectory holding one of them."""
    folder = root / cand.dir
    other_files = {Path(p).name for o in others if o.dir == cand.dir and o.id != cand.id
                   for p in o.files.values()}
    other_stems = {o.stem for o in others if o.dir == cand.dir and o.id != cand.id}
    other_dirs = {o.dir for o in others if o.dir != cand.dir and o.dir.startswith(cand.dir + "/" if cand.dir else "")}
    out = []
    for top, dirs, files in os.walk(folder):
        rel = os.path.relpath(top, folder)
        keep = []
        for d in sorted(dirs):
            sub = os.path.normpath(os.path.join(cand.dir, rel, d))
            if skip_dir(d) or os.path.islink(os.path.join(top, d)):
                continue
            if any(od == sub or od.startswith(sub + "/") for od in other_dirs) and d not in OTHERS_DIRS:
                continue
            keep.append(d)
        dirs[:] = keep
        for name in sorted(files):
            if generated(name):
                continue
            if rel == "." and (name in other_files or os.path.splitext(name)[0] in other_stems):
                continue
            path = Path(top) / name
            if not path.exists():
                continue
            out.append(os.path.normpath(os.path.join(rel, name)))
    return out


def write_json(talk: Path, data: dict) -> None:
    (talk / "talk.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def talk_json(cand: Candidate, review: dict, copied: list[str]) -> dict:
    pdf = cand.pdf
    topic = review.get("topic_slug") or ""
    data = {
        "group": cand.group,
        "date": review.get("date") or cand.date,
        "date_source": "owner" if review.get("date") else cand.date_source,
        "topic": slug(topic) if topic else slug(cand.topic),
        "series": cand.series,
        "title": review.get("title") or (pdf.title if pdf else "") or cand.stem,
        "subtitle": review.get("subtitle", ""),
        "short_title": review.get("short_title", ""),
        "authors": review.get("authors") or [],
        "venue": review.get("venue", ""),
        "event_url": review.get("event_url", ""),
        "slide_date": review.get("slide_date", ""),
        "summary": review.get("summary", ""),
        "notes": review.get("notes") or [],
        "keywords": review.get("keywords") or [],
        "kind": cand.kind,
        "pdf": Path(cand.files["pdf"]).name if "pdf" in cand.files else "",
        "pages": pdf.pages if pdf else 0,
        "aspect": round(pdf.width / pdf.height, 3) if pdf and pdf.height else 0,
        "sources": {r: Path(p).name for r, p in cand.files.items() if r != "pdf"},
        "origin": cand.id,
        "origin_dir": cand.dir,
        "origin_files": cand.files,
        "files": copied,
        "pdf_meta": {k: getattr(pdf, k) for k in ("title", "author", "subject", "keywords", "creator",
                                                  "producer", "created", "mtime", "md5")} if pdf else {},
        "source_date": cand.source_date,
        "flags": cand.flags,
        **{k: review[k] for k in KEPT_FIELDS if review.get(k) not in (None, "")},
        "migration": {"version": VERSION, "reviewed_by": review.get("reviewed_by", ""),
                      "at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
    }
    return data




def _read(talk: Path) -> dict:
    path = talk / "talk.json"
    return json.loads(path.read_text()) if path.exists() else {}


def _write(root: Path, talk: Path, cand: Candidate, review: dict, copied: list[str]) -> None:
    """Write talk.json, keeping what a person set for the web (see talkpages.py)."""
    data = talk_json(cand, review, copied)
    old = _read(talk)
    data.update({k: old[k] for k in KEPT_FIELDS if k in old})
    write_json(talk, data)


def _regroup(cand: Candidate, old: str) -> str:
    group, _, rest = old.partition("/")
    return f"{cand.group or group}/{rest}"


def _edited(talk: Path) -> dict:
    data = _read(talk)
    return {"date": data.get("date", ""), "topic_slug": data.get("topic", "")}


KIND = Kind(
    taxon="talks", noun="talk", key="talks", is_field="is_talk", grouped=True,
    scan=scan, files=copy_set, place=place, regroup=_regroup, write=_write,
    meta_file=lambda talk: talk / "talk.json",
    protect=lambda talk, realm: write_json(talk, {**_read(talk), "visibility": "protected", "access": realm}),
    copied=lambda talk: _read(talk).get("files", []),
    edited=_edited, review_fields=REVIEW_FIELDS,
)


def state(dest: Path) -> State:
    """The state of migrating to the talks dataset DEST."""
    return State(KIND, dest, dest / "migration", dest / "MIGRATION.org")
