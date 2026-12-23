"""Working on talks in the talks dataset: start, refresh, describe.

A talk is a directory ``<domain>/<YYYY>/<MM>/<DD>/<slug>/`` of the talks
dataset (default ~/keep/talks) holding its sources, its PDF and a
``talk.json`` the web build reads (see talkpages.py).  talk.json, the
site's taxonomies and myweb.toml's ``[talks.group.<name>]`` call the domain
the talk's "group" and the slug its "topic".

- ``new`` starts one: an org-beamer source and a draft talk.json.
- ``refreshed`` is talk.json made up to date with the talk's org title and
  PDF, after the PDF is (re)built.
- ``describe`` sets its summary, title and such, in talk.json and, for a
  migrated talk, in its review, which migrating again writes from.
"""

from __future__ import annotations

import json
import re
import tomllib
from datetime import date, datetime
from pathlib import Path

from . import talks as talking
from . import tomlwrite
from .config import expand
from .fileitems import AUDIENCES, VISIBILITIES
from .migration import generated, md5, pdfinfo, skip_dir, slug as slugify

TALK = "talk.json"
ORG_TITLE = re.compile(r"^#\+title:\s*(.+)$", re.I | re.M)
ORG_AUTHOR = re.compile(r"^#\+author:\s*(.+)$", re.I | re.M)
SETUPFILE = "~/sync/talks/setup.org"

SKELETON = """\
#+title: {title}
#+setupfile: {setupfile}

* {title}

- A first slide.

# Local Variables:
# eval: (fix-latex-previews)
# End:
"""


class TalkWorkError(Exception):
    pass


def talk_dirs(dest: Path) -> list[Path]:
    return sorted(p.parent for p in dest.glob(f"*/[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*/{TALK}"))


def read(talk: Path) -> dict:
    try:
        return json.loads((talk / TALK).read_text())
    except (OSError, json.JSONDecodeError) as err:
        raise TalkWorkError(f"{talk / TALK}: {err}") from None


def write(talk: Path, data: dict) -> None:
    (talk / TALK).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def source(talk: Path, data: dict | None = None) -> Path:
    """The talk's org (else first) source file."""
    data = data or read(talk)
    srcs = data.get("sources") or {}
    name = srcs.get("org") or next(iter(srcs.values()), "")
    if not name:
        raise TalkWorkError(f"{talk}: talk.json names no source")
    return talk / name


#: talk.json attributes a new talk may be given, beyond its place and title.
NEW_ATTRS = ("summary", "keywords", "authors", "audience", "visibility", "access")


def new(dest: Path, domain: str, title: str, slug: str = "", when: date | None = None,
        setupfile: str = SETUPFILE, attrs: dict | None = None) -> Path:
    """Start a talk at DOMAIN/YYYY/MM/DD/SLUG: a draft talk.json and an
    org-beamer source.  ATTRS sets those of NEW_ATTRS in talk.json."""
    attrs = attrs or {}
    if unknown := sorted(set(attrs) - set(NEW_ATTRS)):
        raise TalkWorkError(f"a new talk can not be given {', '.join(unknown)}")
    domain, slug = slugify(domain), slugify(slug or title)
    if not domain or not slug:
        raise TalkWorkError("a talk needs a domain and a title or slug")
    when = when or date.today()
    talk = dest / domain / f"{when:%Y/%m/%d}" / slug
    if talk.exists():
        raise TalkWorkError(f"{talk} exists")
    setup = expand(setupfile)
    author = ORG_AUTHOR.search(setup.read_text()) if setup.is_file() else None
    talk.mkdir(parents=True)
    org = f"{slug}.org"
    (talk / org).write_text(SKELETON.format(title=title, setupfile=setupfile))
    data = {
        # talk.json calls the domain "group" and the slug "topic".
        "group": domain, "date": when.isoformat(), "date_source": "owner", "topic": slug,
        "title": title, "authors": [author[1].strip()] if author else [], "summary": "",
        "keywords": [], "kind": "org-beamer", "pdf": f"{slug}.pdf", "pages": 0,
        "sources": {"org": org}, "files": [org], "draft": True,
    }
    data.update({k: v for k, v in attrs.items() if not _blank(v)})
    write(talk, data)
    return talk


def _files(talk: Path) -> list[str]:
    out = []
    for path in sorted(talk.rglob("*")):
        rel = path.relative_to(talk)
        if rel.as_posix() == TALK or not (path.is_file() or path.is_symlink()):
            continue
        if any(skip_dir(p) for p in rel.parts[:-1]) or generated(path.name):
            continue
        out.append(rel.as_posix())
    return out


def refreshed(talk: Path) -> tuple[dict, list[str]]:
    """The talk.json of TALK brought up to date with its org title, its PDF
    and its files, not written, and warnings."""
    data, warnings = read(talk), []
    org = source(talk, data)
    if org.suffix == ".org" and org.exists():
        if m := ORG_TITLE.search(org.read_text()):
            data["title"] = m[1].strip()
    pdf = pdf_path(talk, data)
    if pdf:
        info = pdfinfo(talk, data["pdf"])
        data["pages"] = info.pages
        data["aspect"] = round(info.width / info.height, 3) if info.height else 0
        data["pdf_meta"] = {k: getattr(info, k) for k in ("title", "author", "subject", "keywords", "creator",
                                                          "producer", "created", "mtime", "md5")}
    else:
        warnings.append(f"no PDF {data.get('pdf') or '(none named)'} yet: build it from {org.name}")
    data["files"] = _files(talk)
    return data, warnings


def pdf_path(talk: Path, data: dict) -> Path | None:
    """The talk's PDF, None if it has none on this host."""
    path = talk / data["pdf"] if data.get("pdf") else None
    return path if path and path.exists() else None


def stale(talk: Path) -> bool:
    """True if TALK's PDF is not the one its talk.json tells of, or it is a draft."""
    data = read(talk)
    pdf = pdf_path(talk, data)
    return bool(data.get("draft")) or bool(pdf and md5(pdf) != (data.get("pdf_meta") or {}).get("md5"))


#: Text a person gives a talk, in talk.json and a migrated talk's review.
DESCRIBED = ("title", "subtitle", "summary", "keywords", "venue", "event_url")


def describe(dest: Path, talk: Path, **fields) -> list[str]:
    """Set FIELDS (of DESCRIBED, None to leave) of TALK.  Return where written."""
    fields = {k: v for k, v in fields.items() if v is not None}
    unknown = set(fields) - set(DESCRIBED)
    if unknown:
        raise TalkWorkError(f"cannot describe {', '.join(sorted(unknown))}")
    data = read(talk)
    data.update(fields)
    write(talk, data)
    out = [str(talk / TALK)]
    origin = data.get("origin")
    if origin:
        state = talking.state(dest)
        inv = state.load()
        place = talk.resolve().relative_to(dest.resolve()).as_posix()
        if inv["items"].get(origin, {}).get("dest") == place:
            review = state.review(origin) or state.new_review(origin)
            review.update(fields)
            out.append(str(state.write_review(origin, review)))
    return out


#: The attributes people set, shown in metadata text even if talk.json lacks
#: them.  Others in talk.json are shown too, most made by myweb.
LISTS = ("authors", "keywords", "notes")
SETTABLE = ("group", "date", "topic", "series", "title", "subtitle", "short_title", "authors", "venue",
            "event_url", "summary", "keywords", "notes", "audience", "visibility", "access", "draft")
METADATA_HELP = """\
# Metadata of the talk {place}, all of talk.json.  Save and exit to apply.
# Exit the editor with an error, or save unchanged after an error, to give up.
# Deleting an attribute removes it.  Blank ones talk.json lacks are not added.
# audience is both, personal or work; visibility is public, unlisted or protected.
# Changing group, date or topic does not move the talk's directory.
# Most of the rest is made by myweb (see "myweb refresh") and best left.

"""


def _blank(val) -> bool:
    return val in ("", [], {}, False, None)


def metadata_text(talk: Path, dest: Path) -> str:
    """talk.json of TALK as TOML to edit, with every attribute of SETTABLE."""
    data = read(talk)
    for key in SETTABLE:
        data.setdefault(key, [] if key in LISTS else False if key == "draft" else "")
    place = talk.resolve().relative_to(dest.resolve()).as_posix()
    return METADATA_HELP.format(place=place) + tomlwrite.dumps(data)


def _plain(val):
    """VAL with the dates tomllib makes as the ISO strings talk.json has."""
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    if isinstance(val, list):
        return [_plain(v) for v in val]
    if isinstance(val, dict):
        return {k: _plain(v) for k, v in val.items()}
    return val


def parse_metadata(talk: Path, text: str) -> dict:
    """The talk.json that TEXT, edited metadata_text, makes of TALK's."""
    try:
        new = _plain(tomllib.loads(text))
    except tomllib.TOMLDecodeError as err:
        raise TalkWorkError(f"not TOML: {err}") from None
    for key in SETTABLE:
        if key not in new:
            continue
        val = new[key]
        want = list if key in LISTS else bool if key == "draft" else str
        if not isinstance(val, want) or (want is list and not all(isinstance(v, str) for v in val)):
            raise TalkWorkError(f"{key} must be {'a list of strings' if want is list else 'true or false' if want is bool else 'a string'}")
    for key, choices in (("audience", AUDIENCES), ("visibility", VISIBILITIES)):
        if new.get(key) and new[key] not in choices:
            raise TalkWorkError(f"{key} must be one of {', '.join(choices)}")
    if new.get("date"):
        try:
            date.fromisoformat(new["date"])
        except ValueError:
            raise TalkWorkError("date must be YYYY-MM-DD") from None
    old = read(talk)
    # Order as in talk.json; of what it lacked only the not blank is new.
    out = {k: new[k] for k in old if k in new}
    out.update({k: v for k, v in new.items() if k not in old and not _blank(v)})
    return out


def set_metadata(dest: Path, talk: Path, data: dict) -> list[str]:
    """Write DATA as TALK's talk.json, and what describe sets in its review
    too.  Return where written, none if nothing changed."""
    old = read(talk)
    if data == old:
        return []
    write(talk, data)
    described = {k: data[k] for k in DESCRIBED if k in data and data[k] != old.get(k)}
    return describe(dest, talk, **described) if described else [str(talk / TALK)]
