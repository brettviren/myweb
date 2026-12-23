"""Migrating items from an old tree of files into a taxon.

The old tree (eg ~/sync/talks) is only read.  Each item found there is a
*candidate*, identified by its directory and file stem, eg
``dune/2023/06/06/framework``.  Its group, date and topic are derived
from its path and its files.  A *review* of each candidate, made
separately (by reading a digest of it), says whether it really is one and
gives its title, summary and such.  Migration copies a reviewed candidate
to its place in the taxon with the metadata the taxon's items have.

What is particular to a taxon, how candidates are found, where they go and
what metadata is written, is a :class:`Kind`: see talks.py for talks and
importers.py for the rest.  This module is what they share.

A :class:`State` says where things are.  Its directory holds:

- ``inventory.json`` :: every candidate ever found, and its status
- ``reviews/<id>.json`` :: one review per candidate, kept across scans
- ``digests/<id>.txt`` :: what a reviewer reads (not kept in git)

and its report, ``MIGRATION.org``, tells it all to a person.  Scanning
again finds new or changed candidates; migrating again rewrites metadata.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from html import unescape
from pathlib import Path
from typing import Callable

from . import vcs

#: Bumped when what migrate writes changes, so old migrations show as stale.
VERSION = 1

#: Directories never scanned or copied: generated or tool state.
GENERATED_DIRS = {"auto", "latexmk-out", "ltximg", "svg-inkscape", ".git", "__pycache__", "_region_"}
GENERATED_EXT = {".aux", ".log", ".nav", ".snm", ".toc", ".out", ".vrb", ".fls", ".fdb_latexmk",
                 ".bbl", ".blg", ".synctex.gz", ".dvi", ".bak", ".pyc"}
#: File stems that do not name a topic.
GENERIC = {"notes", "talk", "slides", "presentation", "main", "index", "cut", "test", "short",
           "junk", "junk2", "readme", "draft", "new", "old", "tmp"}
PLOTTERS = ("matplotlib", "cairo", "root", "gnuplot", "graphviz", "inkscape", "pyx")
ORG_DATE = re.compile(r"^#\+date:\s*(.+)$", re.I | re.M)
TEX_DATE = re.compile(r"\\date(?:\[[^]]*\])?\{([^}]*)\}")


@dataclass
class Pdf:
    path: str
    pages: int = 0
    width: float = 0.0
    height: float = 0.0
    title: str = ""
    author: str = ""
    subject: str = ""
    keywords: str = ""
    creator: str = ""
    producer: str = ""
    created: str = ""  # ISO date from CreationDate
    mtime: str = ""  # ISO date of the file's modification
    md5: str = ""

    @property
    def slides(self) -> bool:
        """Looks like a slide deck on its own: several landscape pages not
        made by a plotting tool."""
        made = f"{self.creator} {self.producer}".lower()
        if any(tool in made for tool in PLOTTERS):
            return False
        return self.pages >= 5 and self.width > 1.15 * self.height


@dataclass
class Candidate:
    id: str
    group: str = ""
    dir: str = ""
    stem: str = ""
    kind: str = "pdf"
    #: Relative paths of the talk's own files by role: pdf, org, tex, office.
    files: dict[str, str] = field(default_factory=dict)
    pdf: Pdf | None = None
    date: str = ""  # YYYY-MM-DD
    date_source: str = ""  # path, filename, source, pdfinfo, mtime
    date_precision: str = ""  # of the path or name: day, month, year, none
    topic: str = ""
    series: str = ""  # eg the topics/<series>/ a talk is in
    dest: str = ""
    flags: list[str] = field(default_factory=list)
    duplicate_of: str = ""
    fingerprint: str = ""
    source_date: str = ""  # #+date or \date{} text, as written
    title: str = ""  # as its files have it, if not in the PDF

    def as_dict(self) -> dict:
        out = asdict(self)
        if not self.title:
            del out["title"]
        return out

    @property
    def best_title(self) -> str:
        return self.title or (self.pdf.title if self.pdf else "") or self.stem

    @classmethod
    def from_dict(cls, d: dict) -> "Candidate":
        d = dict(d)
        if d.get("pdf"):
            d["pdf"] = Pdf(**d["pdf"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


# ---- reading files

def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pdfdate(text: str) -> str:
    """ISO date of pdfinfo's CreationDate, eg 'Tue Sep 10 09:03:26 2024 EDT'."""
    m = re.search(r"(\w{3}) +(\d{1,2}) +[\d:]+ +(\d{4})", text)
    if not m:
        return ""
    try:
        return datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%b %d %Y").date().isoformat()
    except ValueError:
        return ""


def pdfinfo(root: Path, rel: str) -> Pdf:
    path = root / rel
    pdf = Pdf(rel, mtime=date.fromtimestamp(path.stat().st_mtime).isoformat())
    try:
        out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=60,
                             errors="replace").stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    info = {}
    for line in out.splitlines():
        key, sep, val = line.partition(":")
        if sep:
            info[key.strip()] = val.strip()
    pdf.pages = int(info.get("Pages", "0") or 0)
    if m := re.match(r"([\d.]+) x ([\d.]+)", info.get("Page size", "")):
        pdf.width, pdf.height = float(m[1]), float(m[2])
        if info.get("Page rot", "0") in ("90", "270"):
            pdf.width, pdf.height = pdf.height, pdf.width
    for key in ("title", "author", "subject", "keywords", "creator", "producer"):
        setattr(pdf, key, info.get(key.capitalize(), ""))
    pdf.created = _pdfdate(info.get("CreationDate", ""))
    pdf.md5 = md5(path)
    return pdf


def head(path: Path, size: int = 20000) -> str:
    try:
        with open(path, errors="replace") as fp:
            return fp.read(size)
    except OSError:
        return ""


# ---- dates and topics from paths

def _valid(y: int, m: int, d: int = 1) -> bool:
    try:
        date(y, m, d)
    except ValueError:
        return False
    return 1990 <= y <= 2100


def _yy(yy: str) -> int:
    return 2000 + int(yy) if int(yy) < 90 else 1900 + int(yy)


def compact_date(name: str) -> tuple[tuple[int, int, int], str, str] | None:
    """Parse a name like 090401-upgrades, 201405-sc, 0910-nnn09,
    20131003-sc, 0704xx.  Return ((y, m, d), precision, rest)."""
    m = re.match(r"^(\d{4,8}|\d{4}xx)(?:[-_.](.*))?$", name)
    if not m:
        return None
    digits, rest = m[1], m[2] or ""
    if digits.endswith("xx"):
        y, mo = _yy(digits[:2]), int(digits[2:4])
        return ((y, mo, 1), "month", rest) if _valid(y, mo) else None
    if len(digits) == 8:
        y, mo, d = int(digits[:4]), int(digits[4:6]), int(digits[6:])
        return ((y, mo, d), "day", rest) if _valid(y, mo, d) else None
    if len(digits) == 6:
        # 201405 is May 2014; 090401 is 2009-04-01.
        y4, m2 = int(digits[:4]), int(digits[4:])
        if 1995 <= y4 <= 2035 and 1 <= m2 <= 12:
            return (y4, m2, 1), "month", rest
        y, mo, d = _yy(digits[:2]), int(digits[2:4]), int(digits[4:])
        return ((y, mo, d), "day", rest) if _valid(y, mo, d) else None
    if len(digits) == 4:
        y, mo = _yy(digits[:2]), int(digits[2:])
        return ((y, mo, 1), "month", rest) if _valid(y, mo) else None
    return None


@dataclass
class PathInfo:
    ymd: tuple[int, int, int] | None = None
    precision: str = "none"
    source: str = ""  # path or filename
    topic: str = ""  # from the path, "" if none
    series: str = ""
    extra: list[str] = field(default_factory=list)  # deeper dirs


def path_info(parts: list[str], stem: str) -> PathInfo:
    """Date and topic from a talk's directory parts below its group."""
    info = PathInfo()
    i = 0
    if len(parts) > 0 and re.fullmatch(r"\d{4}", parts[0]) and 1990 <= int(parts[0]) <= 2100:
        y, mo, d, prec = int(parts[0]), 1, 1, "year"
        i = 1
        if len(parts) > 1 and re.fullmatch(r"\d{2}", parts[1]) and 1 <= int(parts[1]) <= 12:
            mo, prec, i = int(parts[1]), "month", 2
            if len(parts) > 2 and re.fullmatch(r"\d{2}", parts[2]) and _valid(y, mo, int(parts[2])):
                d, prec, i = int(parts[2]), "day", 3
        info.ymd, info.precision, info.source = (y, mo, d), prec, "path"
    elif parts and (c := compact_date(parts[0])):
        info.ymd, info.precision, info.source = c[0], c[1], "path"
        info.topic = c[2]
        i = 1
    elif parts and parts[0] == "topics":
        info.series = parts[1] if len(parts) > 1 else ""
        info.topic = info.series
        i = 2
    rest = parts[i:]
    if rest and not info.topic:
        info.topic = rest[0]
        rest = rest[1:]
    elif not info.topic and parts and info.ymd is None and parts[0] != "topics":
        info.topic = parts[0]
    info.extra = rest
    if info.ymd is None or info.precision != "day":
        c = compact_date(stem)
        if not c and (m := re.search(r"(?:^|[-_])(\d{8})(?:$|[-_])", stem)):
            c = compact_date(m[1])
        if c and (info.ymd is None or c[0][:2] == info.ymd[:2] or info.precision == "none"):
            info.ymd, info.precision, info.source = c[0], c[1], "filename"
    return info


def parse_loose_date(text: str) -> str:
    """ISO date from free text like '2021-02-10', 'Feb 10, 2021', '10 February 2021'."""
    text = re.sub(r"<|>|\[|\]|\\today", " ", text)
    if m := re.search(r"(\d{4})-(\d{2})-(\d{2})", text):
        y, mo, d = map(int, m.groups())
        return date(y, mo, d).isoformat() if _valid(y, mo, d) else ""
    for fmt in ("%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
        m = re.search(r"([A-Za-z]+\.? +\d{1,2},? +\d{4}|\d{1,2} +[A-Za-z]+\.? +\d{4})", text)
        if not m:
            return ""
        try:
            return datetime.strptime(m[1].replace(",", "").replace(".", ""), fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def slug(text: str) -> str:
    from .orgsource import slugify
    return slugify(text.replace("+", "p").replace("/", " ").replace(".", " "))


# ---- scanning

@dataclass
class Scan:
    root: Path
    candidates: dict[str, Candidate] = field(default_factory=dict)


def skip_dir(name: str) -> bool:
    return name in GENERATED_DIRS or name.startswith("_minted") or name.startswith(".")


def generated(name: str) -> bool:
    return (any(name.endswith(e) for e in GENERATED_EXT) or name.endswith("~")
            or name.startswith(".#") or name.startswith("#") or ".sync-conflict-" in name)


def walk(root: Path):
    """Yield (reldir, filenames) below root, skipping generated dirs and dir symlinks."""
    for top, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not skip_dir(d) and not os.path.islink(os.path.join(top, d)))
        yield os.path.relpath(top, root), sorted(files)


def set_date(cand: Candidate, info: PathInfo, srcdate: str, mtime: str = "") -> None:
    """Date from the path or name, else the source, pdfinfo, file mtime.
    A partial path date (no day) is completed by a fallback that agrees
    with it, else the 1st with a flag."""
    pdf = cand.pdf
    fallbacks = [(srcdate, "source"), (pdf.created if pdf else "", "pdfinfo"),
                 (pdf.mtime if pdf else mtime, "mtime")]
    cand.date_precision = info.precision
    if info.ymd and info.precision == "day":
        cand.date, cand.date_source = date(*info.ymd).isoformat(), info.source
        return
    if info.ymd:
        y, mo, _ = info.ymd
        prefix = f"{y:04d}-{mo:02d}" if info.precision == "month" else f"{y:04d}"
        for value, how in fallbacks:
            if value and value.startswith(prefix):
                cand.date, cand.date_source = value, f"{info.source}+{how}"
                return
        cand.date = f"{y:04d}-{mo:02d}-01"
        cand.date_source = info.source
        cand.flags.append("day-unknown" if info.precision == "month" else "month-unknown")
        return
    for value, how in fallbacks:
        if value:
            cand.date, cand.date_source = value, how
            return
    if cand.files:
        cand.flags.append("no-date")


# ---- digests for review

def digest(root: Path, cand: Candidate, pages: int = 4, chars: int = 6000) -> str:
    """What a reviewer reads to judge a candidate."""
    lines = [f"id: {cand.id}", f"group: {cand.group}", f"kind: {cand.kind}",
             f"derived date: {cand.date} (from {cand.date_source})", f"derived topic: {cand.topic}",
             f"files: {json.dumps(cand.files)}", f"flags: {', '.join(cand.flags) or '-'}"]
    if cand.source_date:
        lines.append(f"date written in source: {cand.source_date}")
    if cand.pdf:
        p = cand.pdf
        lines += [f"pdf: {p.pages} pages {p.width:.0f}x{p.height:.0f}pt, title={p.title!r}, "
                  f"author={p.author!r}, subject={p.subject!r}, creator={p.creator!r}, "
                  f"producer={p.producer!r}, created={p.created}"]
    folder = root / cand.dir
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        names = []
    lines.append("directory: " + " ".join(n for n in names if not generated(n))[:800])
    for role in ("org", "tex"):
        if role in cand.files:
            text = head(root / cand.files[role], 200000)
            if role == "tex":
                macros = re.findall(r"^\s*\\(?:title|subtitle|author|date|institute|event)\b.*$", text, re.M)
                body = text.partition("\\begin{document}")[2] or text
                text = "\n".join(macros) + "\n...\n" + body[:2500]
            lines += [f"--- start of {cand.files[role]}", text[:4000], "---"]
            break
    if cand.pdf:
        try:
            text = subprocess.run(["pdftotext", "-l", str(pages), "-layout", str(root / cand.pdf.path), "-"],
                                  capture_output=True, text=True, timeout=60, errors="replace").stdout
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n", text)
        lines += [f"--- text of first {pages} pages of {cand.pdf.path}", text[:chars], "---"]
    elif "html" in cand.files:
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]*>", " ", head(root / cand.files["html"], 400000))
        text = re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t]+", " ", unescape(text)))
        lines += [f"--- text of {cand.files['html']}", text.strip()[:chars], "---"]
    elif "office" in cand.files:
        lines.append("(no PDF; office source only)")
    return "\n".join(lines) + "\n"


# ---- state

class MigrationError(Exception):
    pass


@dataclass(frozen=True)
class Kind:
    """What is particular to migrating to one taxon."""

    taxon: str  # eg "talks"
    noun: str  # eg "talk"
    #: Find the candidates in an old tree, given those known.
    scan: Callable[[Path, dict], "Scan"]
    #: The files, relative to the candidate's directory, that go with it,
    #: given the old tree, it, and the other live and material candidates.
    files: Callable[[Path, Candidate, list, list], list[str]]
    #: Its place in the taxon, given its date and topic.
    place: Callable[[Candidate, str, str], str]
    #: Its place given its old one, which a new group may change.
    regroup: Callable[[Candidate, str], str]
    #: Write its metadata in its directory, given the old tree, that
    #: directory, it, its review and the files copied.
    write: Callable[[Path, Path, Candidate, dict, list], None]
    #: The metadata file of an item, given its directory.
    meta_file: Callable[[Path], Path]
    #: Put a migrated item, given its directory, in an access realm.
    protect: Callable[[Path, str], None]
    #: What a review holds, field name to its meaning.
    review_fields: dict
    #: The review field saying if the candidate is one.
    is_field: str = "is_item"
    #: Whether every item has to be in a group.
    grouped: bool = False
    #: Whether an item may not be inside another.
    nests: bool = True
    #: The key of the candidates in inventory.json.
    key: str = "items"
    #: The files a migrated item was copied, from its directory.  Without it
    #: they are kept in the inventory.
    copied: Callable[[Path], list[str]] | None = None
    #: The review fields a person's later edit of an item set, from its directory.
    edited: Callable[[Path], dict] = lambda path: {}

    @property
    def not_one(self) -> str:
        """The status of a candidate that is not one, eg "not-a-talk"."""
        return f"not-{'an' if self.noun[0] in 'aeiou' else 'a'}-{self.noun}"


@dataclass
class State:
    kind: Kind
    dest: Path  # the directory of the taxon's items
    dir: Path  # where the inventory, reviews and digests are
    report_path: Path

    @property
    def inventory_path(self) -> Path:
        return self.dir / "inventory.json"

    def review_path(self, cid: str) -> Path:
        return self.dir / "reviews" / (cid.replace("/", "__") + ".json")

    def digest_path(self, cid: str) -> Path:
        return self.dir / "digests" / (cid.replace("/", "__") + ".txt")

    def load(self) -> dict:
        if self.inventory_path.exists():
            inv = json.loads(self.inventory_path.read_text())
            inv["items"] = inv.pop(self.kind.key)
            return inv
        return {"version": VERSION, "items": {}}

    def save(self, inv: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        data = {self.kind.key if k == "items" else k: v for k, v in inv.items()}
        self.inventory_path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")

    def review(self, cid: str) -> dict | None:
        path = self.review_path(cid)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError as err:
            raise MigrationError(f"{path}: {err}") from None

    def write_review(self, cid: str, review: dict) -> Path:
        path = self.review_path(cid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(review, indent=1, ensure_ascii=False) + "\n")
        return path

    def new_review(self, cid: str) -> dict:
        """The review of a candidate that has none, by the owner."""
        return {"id": cid, "reviewed_by": "owner", self.kind.is_field: True, "problems": []}


def open_inventory(state: State) -> dict:
    """The inventory with new reviews stamped and the owner's guidance
    taken from MIGRATION.org before anything rewrites it."""
    inv = state.load()
    stamp_reviews(state, inv)
    if harvest(state, inv):
        state.save(inv)
    return inv


def commit(state: State, message: str) -> None:
    """Commit what migrating changed: the taxon's items and the state."""
    repo = vcs.toplevel(state.dest if state.dest.is_dir() else state.dir)
    if repo is None:
        raise MigrationError(f"{state.dest} is in no repository")
    paths = [p.resolve() for p in (state.dest, state.dir) if p.is_dir()]
    vcs.save(repo, message, None if repo.resolve() in paths else [p.relative_to(repo.resolve()) for p in paths])


def candidates(inv: dict) -> dict[str, Candidate]:
    return {cid: Candidate.from_dict(t["candidate"]) for cid, t in inv["items"].items()}


def update(state: State, root: Path) -> tuple[dict, list[str], list[str]]:
    """Scan ROOT into the inventory.  Return it and the new and changed ids."""
    inv = state.load()
    known = candidates(inv)
    if not root.is_dir():
        raise MigrationError(f"no old tree {root}")
    found = state.kind.scan(root, known)
    new, changed = [], []
    for cid, cand in found.candidates.items():
        entry = inv["items"].setdefault(cid, {"status": "found"})
        old = known.get(cid)
        if old is None:
            new.append(cid)
        elif old.fingerprint != cand.fingerprint:
            changed.append(cid)
            if entry.get("status") == "migrated":
                entry["status"] = "changed"
        entry["candidate"] = cand.as_dict()
        entry.pop("gone", None)
    for cid, entry in inv["items"].items():
        if cid not in found.candidates:
            entry["gone"] = True
    inv["scanned"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    inv["source"] = str(root)
    state.save(inv)
    return inv, new, changed


def write_digests(state: State, root: Path, inv: dict, ids: list[str] | None = None) -> list[Path]:
    out = []
    for cid, cand in candidates(inv).items():
        if ids is not None and cid not in ids:
            continue
        path = state.digest_path(cid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(digest(root, cand))
        out.append(path)
    if out and not vcs.ignored(out[0]):
        (state.dir / ".gitignore").write_text("digests/\n")
    return out


def stamp_reviews(state: State, inv: dict) -> int:
    """Mark new reviews (those without one) with the fingerprint of the
    candidate they reviewed, so later changes to it make them stale."""
    n = 0
    for cid, entry in inv["items"].items():
        rev = state.review(cid)
        if rev is not None and "fingerprint" not in rev:
            rev["fingerprint"] = entry["candidate"]["fingerprint"]
            state.write_review(cid, rev)
            n += 1
    return n


def needs_review(state: State, inv: dict) -> list[str]:
    """Ids lacking a review, or whose review predates a change."""
    out = []
    for cid, entry in inv["items"].items():
        cand = Candidate.from_dict(entry["candidate"])
        if entry.get("gone") or cand.duplicate_of or "template" in cand.flags:
            continue
        rev = state.review(cid)
        if rev is not None and rev.get("resolution") == "reject":
            continue
        if rev is None or rev.get("fingerprint") != cand.fingerprint:
            out.append(cid)
    return sorted(out)


# ---- migrating

def decide(kind: Kind, cand: Candidate, review: dict | None) -> tuple[str, list[str]]:
    """Status a candidate should get and the problems blocking it."""
    grouped = cand.group or not kind.grouped
    if "template" in cand.flags:
        return "template", []
    if cand.duplicate_of:
        return "duplicate", []
    if "in-build-dir" in cand.flags:
        return "rejected", ["under a build/ directory"]
    if review is None:
        return "unreviewed", []
    if review.get("resolution") == "reject":
        return "rejected", [review.get("resolution_note") or "rejected by owner"]
    if review.get("resolution") == "material":
        return "material", []
    if review.get("resolution") == "accept":
        return ("ready", []) if grouped and (review.get("date") or cand.date) else \
            ("ambiguous", ["accepted but has no group or date; give --date"])
    if review.get(kind.is_field) is False:
        return kind.not_one, list(review.get("problems") or [])
    problems = list(review.get("problems") or [])
    if review.get("owner_is_author") is False:
        problems.append(f"someone else's {kind.noun}")
    if not grouped:
        problems.append("not in a group directory")
    if not (review.get("date") or cand.date):
        problems.append("no date found")
    if problems:
        return "ambiguous", problems
    return "ready", []


RESOLUTIONS = ("accept", "reject", "material", "clear")


def resolve(state: State, inv: dict, cid: str, action: str | None, note: str = "",
            date_: str = "", topic: str = "", remove: bool = False, realm: str = "") -> dict:
    """Record the owner's decision on a candidate in its review: accept
    (migrate despite problems), reject (never migrate), material (not an
    item, but copied with those beside it), clear (undo) or
    None (keep any earlier decision).  DATE and TOPIC override where it goes, if it is not yet migrated."""
    if cid not in inv["items"]:
        raise MigrationError(f"no {state.kind.noun} candidate {cid!r}")
    if action is not None and action not in RESOLUTIONS:
        raise MigrationError(f"resolution must be one of {RESOLUTIONS}")
    entry = inv["items"][cid]
    if action in ("reject", "material") and entry.get("status") == "migrated":
        if not remove:
            raise MigrationError(f"{cid} is migrated to {entry.get('dest')}; give --remove to remove it")
        target = state.dest / entry["dest"]
        if target.is_dir():
            shutil.rmtree(target)
        entry["status"] = "rejected" if action == "reject" else "material"
        entry["removed"] = entry.pop("dest")
    if (date_ or topic) and entry.get("status") == "migrated":
        raise MigrationError(f"{cid} is migrated to {entry.get('dest')}; move it there instead")
    if date_ and not parse_loose_date(date_):
        raise MigrationError(f"bad date {date_!r}, give YYYY-MM-DD")
    review = state.review(cid) or state.new_review(cid)
    review.setdefault("fingerprint", entry["candidate"]["fingerprint"])
    if action == "clear":
        for key in ("resolution", "resolution_note"):
            review.pop(key, None)
    elif action:
        review["resolution"] = action
        review["resolution_note"] = note
        if action == "accept":  # as it is now, so a change since is not stale
            review["fingerprint"] = entry["candidate"]["fingerprint"]
    if date_:
        review["date"] = parse_loose_date(date_)
    if topic:
        review["topic_slug"] = slug(topic)
    if realm:
        review["visibility"], review["access"] = "protected", realm
        if entry.get("status") == "migrated":  # the item's own is the one read
            state.kind.protect(state.dest / entry["dest"], realm)
    state.write_review(cid, review)
    return review


def _inside(state: State, dest: str) -> str:
    """The item that DEST, relative to the taxon, would be inside, if any."""
    for parent in Path(dest).parents[:-1]:
        if state.kind.meta_file(state.dest / parent).exists():
            return parent.as_posix()
    return ""


def _free(state: State, base: str, used: set[str]) -> str:
    """BASE, else it with the first number that makes it free: of USED, of
    an item on disk and, for items that may not nest, of ones inside it."""
    def taken(dest: str) -> bool:
        path = state.dest / dest
        if dest in used or state.kind.meta_file(path).exists():
            return True
        return not state.kind.nests and path.is_dir() and any(path.rglob(state.kind.meta_file(path).name))

    dest, n = base, 1
    while taken(dest):
        n += 1
        dest = f"{base}-{n}"
    return dest


def _copy(root: Path, cand: Candidate, copied: list[str], target: Path, old: list[str]) -> None:
    """Copy the files COPIED of CAND to TARGET, dropping those of OLD, what
    an earlier migration copied, that are not among them."""
    target.mkdir(parents=True, exist_ok=True)
    for rel in copied:
        to = target / rel
        to.parent.mkdir(parents=True, exist_ok=True)
        if to.is_symlink():
            to.unlink()
        shutil.copy2(root / cand.dir / rel, to)  # follows symlinks
    for rel in set(old) - set(copied):
        if (target / rel).is_file() or (target / rel).is_symlink():
            (target / rel).unlink()


def migrate(state: State, root: Path, inv: dict, ids: list[str] | None = None,
            redo: bool = False, dry_run: bool = False) -> list[tuple[str, str, str]]:
    """Copy ready candidates to their destination.  Return (id, status, dest)."""
    kind = state.kind
    cands = candidates(inv)
    live, material = [], []  # by whether their files are their own or go with others
    for cid, c in cands.items():
        if inv["items"][cid].get("gone") or c.duplicate_of:
            continue
        rev = state.review(cid)
        (material if rev and rev.get("resolution") == "material" else live).append(c)
    out = []
    try:
        for cid, cand in sorted(cands.items()):
            entry = inv["items"][cid]
            if ids is not None and cid not in ids:
                continue
            if entry.get("gone"):
                continue
            review = state.review(cid)
            if review and review.get("fingerprint") != cand.fingerprint and review.get("resolution") != "reject":
                review = None  # stale, except that a rejection stands
            status, problems = decide(kind, cand, review)
            dest = entry.get("dest", "")
            if status == "ready" and not dest:
                base = cand.dest
                if review.get("topic_slug") or review.get("date"):
                    base = kind.place(cand, review.get("date") or cand.date, review.get("topic_slug") or cand.topic)
                used = {e.get("dest") for k, e in inv["items"].items() if k != cid}
                used |= {c.dest for c in live if c.id != cid}
                dest = _free(state, base, used)
                if not kind.nests and (outer := _inside(state, dest)):
                    status, problems = "ambiguous", [f"{dest} would be inside the {kind.noun} {outer}"]
            entry["problems"] = problems
            if status != "ready":
                if entry.get("status") != "migrated":
                    entry["status"] = status
                out.append((cid, status, ""))
                continue
            if entry.get("status") == "migrated" and not redo and entry.get("version") == VERSION:
                out.append((cid, "migrated", dest))
                continue
            copied = kind.files(root, cand, live, material)
            if not dry_run:
                target = state.dest / dest
                _copy(root, cand, copied, target, kind.copied(target) if kind.copied else entry.get("files", []))
                kind.write(root, target, cand, review, copied)
                entry.update(status="migrated", dest=dest, version=VERSION,
                             migrated=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                if not kind.copied:
                    entry["files"] = copied
            out.append((cid, "would migrate" if dry_run else "migrated", dest))
    finally:
        # Even if one fails, so those done are not migrated a second time.
        if not dry_run:
            state.save(inv)
    return out


def pull(state: State, root: Path, item: Path, src: Path | None = None) -> tuple[str, str]:
    """Migrate the item in the directory ITEM again from the old tree, from
    SRC if it moved there.

    The old tree is scanned first.  The candidate at SRC (else the item's
    origin) is taken as the item's, accepted by the owner as it is now,
    with the item's review and place, so it is neither reviewed again nor
    migrated a second time elsewhere.  Return (candidate id, place).
    """
    inv, _, _ = update(state, root)
    top = state.dest.resolve()
    item = item.resolve()
    place = item.relative_to(top).as_posix()
    old = [cid for cid, e in inv["items"].items() if e.get("dest") == place]
    if not old:
        raise MigrationError(f"{place} was not migrated, nothing to pull")
    old_id = old[0]
    if src is None:
        new_id = old_id
        if inv["items"][old_id].get("gone"):
            raise MigrationError(f"{old_id} is gone from {root}; give where it is now")
    else:
        new_id = _candidate_at(inv, root, src, state.kind.noun)
    cand = Candidate.from_dict(inv["items"][new_id]["candidate"])
    review = dict(state.review(old_id) or {})
    review.update(id=new_id, fingerprint=cand.fingerprint, resolution="accept",
                  resolution_note=f"pulled into {place}")
    for key, val in state.kind.edited(item).items():
        review.setdefault(key, val)
    state.write_review(new_id, review)
    # The place keeps its date and topic; a new group moves it.
    new_place = state.kind.regroup(cand, place)
    if new_place != place:
        target = top / new_place
        if target.exists():
            raise MigrationError(f"{new_place} exists, will not move {place} there")
        target.parent.mkdir(parents=True, exist_ok=True)
        item.rename(target)
        for parent in item.parents:
            if parent == top or any(parent.iterdir()):
                break
            parent.rmdir()
    entry = inv["items"][new_id]
    entry.update(dest=new_place, status="changed")
    if old_id != new_id:
        if "files" in inv["items"][old_id]:
            entry["files"] = inv["items"][old_id].pop("files")
        inv["items"][old_id].update(moved_to=new_id)
        inv["items"][old_id].pop("dest", None)
    done = migrate(state, root, inv, [new_id], redo=True)
    if not done or done[0][1] != "migrated":
        raise MigrationError(f"{new_id}: {done[0][1] if done else 'not migrated'}")
    return new_id, new_place


def _candidate_at(inv: dict, root: Path, src: Path, noun: str) -> str:
    """The id of the one candidate that is the file SRC, or in the directory SRC."""
    src = src.expanduser().resolve()
    try:
        rel = src.relative_to(root.resolve()).as_posix()
    except ValueError:
        raise MigrationError(f"{src} is not in the old tree {root}") from None
    here = [(cid, c) for cid, c in candidates(inv).items() if not inv["items"][cid].get("gone")
            and (rel in c.files.values() if src.is_file() else c.dir == rel)]
    # Of several in a directory, one with a PDF is preferred.
    here = [h for h in here if h[1].pdf] or here
    if len(here) != 1:
        raise MigrationError(f"{len(here)} {noun} candidates in {rel}: " + (", ".join(cid for cid, _ in here) or "none"))
    return here[0][0]


# ---- report

def _home(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


REPORT_BASE = "report-base.org"
ITEM_LINE = re.compile(r"^- \[[ X]\] ~(.+?)~(?= ::| →|$)")
HEADING_LINE = re.compile(r"^\* (.+?)(?: \(\d+\))?\s*$")
TOP = "_top"


def _anchors(lines: list[str]) -> list[str]:
    """For each report line, the item id, "* heading" or _top it is under."""
    out, anchor = [], TOP
    for line in lines:
        if m := ITEM_LINE.match(line):
            anchor = m[1]
        elif m := HEADING_LINE.match(line):
            anchor = f"* {m[1]}"
        out.append(anchor)
    return out


def _trim(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return lines


def harvest(state: State, inv: dict) -> bool:
    """Take the owner's guidance from MIGRATION.org into the inventory.

    Guidance is every line of the file that the report would not write
    itself (added or edited lines), kept by the item, heading or top it
    follows.  Return True if any guidance changed."""
    path = state.report_path
    if not path.exists():
        return False
    have = path.read_text().splitlines()
    # Compare with what was last written, not what would be written now:
    # the inventory may have changed since.
    base = state.dir / REPORT_BASE
    made = (base.read_text() if base.exists() else report(state, inv, guidance=False)).splitlines()
    anchors = _anchors(have)
    found: dict[str, list[str]] = {}
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(None, made, have, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            for j in range(j1, j2):
                if not have[j].lower().startswith("#+date:"):
                    found.setdefault(anchors[j], []).append(have[j])
    found = {k: v for k, v in ((k, _trim(v)) for k, v in found.items()) if v}
    old = {k: v for k, v in inv.get("guidance", {}).items()}
    old.update({cid: e["guidance"] for cid, e in inv["items"].items() if e.get("guidance")})
    if found == old:
        return False
    inv["guidance"] = {k: v for k, v in found.items() if k not in inv["items"]}
    for cid, entry in inv["items"].items():
        if cid in found:
            entry["guidance"] = found[cid]
        else:
            entry.pop("guidance", None)
    return True


def write_report(state: State, inv: dict) -> Path:
    """Write MIGRATION.org, and beside the inventory the same without
    guidance, which harvest compares the file with."""
    path = state.report_path
    state.dir.mkdir(parents=True, exist_ok=True)
    path.write_text(report(state, inv))
    (state.dir / REPORT_BASE).write_text(report(state, inv, guidance=False))
    return path


def report(state: State, inv: dict, guidance: bool = True) -> str:
    """MIGRATION.org: every candidate and its status, problems first, with
    the owner's guidance (see harvest) where it was written."""
    notes = inv.get("guidance", {}) if guidance else {}
    where = os.path.relpath(state.dir, state.report_path.parent).removeprefix("./")

    def add(out: list[str], lines: list[str] | None) -> None:
        if guidance and lines:
            out += ["", *lines, ""]

    rows = []
    for cid, entry in sorted(inv["items"].items()):
        cand = Candidate.from_dict(entry["candidate"])
        review = state.review(cid) or {}
        status = "gone" if entry.get("gone") else entry.get("status", "found")
        rows.append((status, cid, cand, review, entry))
    counts: dict[str, int] = {}
    for status, *_ in rows:
        counts[status] = counts.get(status, 0) + 1
    kind = state.kind
    out = [f"#+title: {kind.taxon.capitalize()} migration",
           f"#+date: {inv.get('scanned', '')}",
           "",
           f"Source: {_home(inv.get('source', ''))}/, "
           f"written by ~myweb migrate report -x {kind.taxon}~ from ~{where}/inventory.json~ and ~{where}/reviews/~.",
           "",
           "| status | count |", "|-"]
    out += [f"| {s} | {n} |" for s, n in sorted(counts.items())]
    add(out, notes.get(TOP))
    sections = [
        ("ambiguous", "Ambiguous: guidance wanted",
         "Not migrated.  Say what to do with each; problems are from the scan and the review."),
        (kind.not_one, f"Judged not to be {kind.taxon}", f"Not migrated.  Correct any that are {kind.taxon}."),
        ("rejected", "Rejected by the owner", ""),
        ("material", f"Material of other {kind.taxon}", f"Not {kind.taxon}; copied with the {kind.taxon} in their directory."),
        ("unreviewed", "Not yet reviewed", ""),
        ("found", "Not yet reviewed", ""),
        ("changed", "Changed since migration", "Source changed; review and migrate again."),
        ("migrated", "Migrated", ""),
        ("duplicate", "Duplicates", "Same PDF (or same group, date and name) as another, not migrated."),
        ("template", "Templates", ""),
        ("gone", "Gone from the source", ""),
    ]
    done = set()
    for status, heading, note in sections:
        mine = [r for r in rows if r[0] == status]
        if not mine or heading in done:
            continue
        mine += [r for r in rows if r[0] != status and dict((s, h) for s, h, _ in sections).get(r[0]) == heading]
        done.add(heading)
        out += ["", f"* {heading} ({len(mine)})", ""]
        if note:
            out += [note, ""]
        add(out, notes.get(f"* {heading}"))
        for status_, cid, cand, review, entry in mine:
            title = review.get("title") or cand.best_title
            if status_ == "migrated":
                link = os.path.relpath(state.kind.meta_file(state.dest / entry["dest"]), state.report_path.parent)
                out.append(f"- [X] ~{cid}~ → [[file:{link}][{entry.get('dest')}]] :: {title}")
                add(out, entry.get("guidance"))
                continue
            box = "- [ ]"
            out.append(f"{box} ~{cid}~ :: {title}")
            info = [f"{cand.kind}", f"date {cand.date or '?'} ({cand.date_source or '-'})",
                    f"would go to {cand.dest or '?'}"]
            if cand.duplicate_of:
                info = [f"duplicate of ~{cand.duplicate_of}~"]
            if cand.flags:
                info.append("flags: " + ", ".join(cand.flags))
            out.append("  " + "; ".join(info))
            for p in entry.get("problems") or []:
                out.append(f"  - {p}")
            add(out, entry.get("guidance"))
    return "\n".join(out) + "\n"
