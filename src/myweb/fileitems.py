"""Items made of files prepared outside myweb: artifacts and docs.

Each is a directory holding a TOML file (``artifact.toml``, ``doc.toml``)
that describes it and the files it serves.  This module holds what both
kinds share: finding them, their access metadata, copying their files and
making a new one from a file with ``myweb create``.

A new item's TOML is made from a skeleton listing every attribute of its
kind, with what the command line gave filled in and the rest blank.  The
user edits that and the result, less blank values, is the TOML.
"""

from __future__ import annotations

import shutil
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from . import tomlwrite
from .access import defaults
from .config import Config
from .orgmeta import Meta

AUDIENCES = ("both", "personal", "work")
VISIBILITIES = ("public", "unlisted", "protected")
DEFAULTS = {"audience": "both", "visibility": "public", "access": "", "draft": False}


class ItemError(Exception):
    pass


@dataclass(frozen=True)
class Field:
    key: str
    #: "str", "list" (of str), "date", "bool" or "choice"
    type: str
    help: str
    choices: tuple[str, ...] = ()
    #: Set by myweb from the file, not by the user's command line.
    derived: bool = False


def access_fields() -> tuple[Field, ...]:
    return (
        Field("audience", "choice", "which targets get it, blank for the default of myweb.toml", AUDIENCES),
        Field("visibility", "choice", "blank for the default", VISIBILITIES),
        Field("access", "str", "the access realm of a protected item, blank for the default"),
        Field("draft", "bool", "true to keep it out of builds without --drafts"),
    )


TITLE = Field("title", "str", "")
DATE = Field("date", "date", "YYYY-MM-DD")
SUMMARY = Field("summary", "str", "a sentence or two for listings and search")
ORIGIN = Field("origin", "str", "the file it was made from, which \"myweb pull\" takes in again", derived=True)
TAGS = Field("tags", "list", "keywords, listed in the tags taxonomy")


@dataclass(frozen=True)
class Kind:
    name: str  # as given to "myweb create", eg "artifact"
    meta_file: str  # eg "artifact.toml"
    #: The attribute naming the main file, eg "entry"
    main: str
    fields: tuple[Field, ...]
    #: The directory holding the kind's items.
    root: Callable[[Config], Path]


def origin(file: Path) -> str:
    """The path of FILE as an item's TOML keeps it."""
    path, home = file.expanduser().absolute(), Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def scan(root: Path, meta_file: str, error: type[Exception]) -> list[tuple[str, Path, dict]]:
    """The (dest, directory, data) of each META_FILE under ROOT, dest being
    the directory's path relative to ROOT."""
    out = []
    if not root.is_dir():
        return out
    for path in sorted(root.rglob(meta_file)):
        try:
            data = tomllib.loads(path.read_text())
        except (OSError, tomllib.TOMLDecodeError) as err:
            raise error(f"{path}: {err}") from None
        dest = path.parent.relative_to(root).as_posix()
        if dest == ".":
            raise error(f"{path}: needs a directory of its own")
        out.append((dest, path.parent, data))
    return out


def group_of(dest: str) -> str:
    """The group, or domain, of an item: the top directory of its path, when
    nested.  Its [<kind>.group.<name>] settings are the item's defaults."""
    parts = dest.split("/")
    return parts[0] if len(parts) > 1 else ""


def meta(data: dict, dest: str, settings: dict) -> Meta:
    """The page metadata of an item: its TOML, else the group's settings,
    else those of the kind."""
    access = defaults(settings, group_of(dest), DEFAULTS)
    access.update({k: data[k] for k in DEFAULTS if data.get(k) not in (None, "")})
    keywords = {
        "title": str(data.get("title") or dest),
        "date": str(data.get("date", "")),
        "hugo_tags": " ".join(data.get("tags") or []),
        "audience": str(access["audience"]),
        "visibility": str(access["visibility"]),
        "draft": "true" if access["draft"] in (True, "true") else "false",
    }
    if access["access"]:
        keywords["access"] = str(access["access"])
    return Meta(keywords=keywords)


def copy(name: str, source: Path, meta_file: str, main: str, dest: Path) -> list[str]:
    """Copy the files of the item NAME in SOURCE, less its META_FILE, into
    DEST.  Annexed files whose content is not on this host are skipped:
    return warnings."""
    warnings = []
    for src in sorted(source.rglob("*")):
        rel = src.relative_to(source)
        if rel.as_posix() == meta_file or src.is_dir():
            continue
        if not src.exists():  # a dangling annex symlink
            warnings.append(f"{name}: {rel} content not present (git annex get?)")
            continue
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        if not out.exists() or out.stat().st_size != src.stat().st_size or out.stat().st_mtime < src.stat().st_mtime:
            shutil.copyfile(src, out)
    if not (source / main).exists():
        warnings.append(f"{name}: no {main}")
    return warnings


# Making a new item.


def _literal(field: Field, value) -> str:
    if field.type == "bool":
        return "true" if value else "false"
    if value in (None, "", [], ()):
        return "[]" if field.type == "list" else '""'
    if field.type == "date":
        return str(value)
    return tomlwrite.value(value)


def skeleton(kind: Kind, values: dict, heading: str) -> str:
    """TOML text with every attribute of KIND, blank where VALUES lacks it,
    under the comment HEADING."""
    lines = [
        f"# {heading}  Fill in what you know, then save and exit.",
        "# Blank values are left out.  Exit the editor with an error to give up.",
        "",
    ]
    for field in kind.fields:
        note = field.help
        if field.choices:
            note = f"{' | '.join(field.choices)}" + (f", {note}" if note else "")
        if note:
            lines.append(f"# {note}")
        lines.append(f"{field.key} = {_literal(field, values.get(field.key))}")
    return "\n".join(lines) + "\n"


def _clean(field: Field, value):
    """VALUE as FIELD wants it, None if it is blank."""
    if field.type == "bool":
        if not isinstance(value, bool):
            raise ItemError(f"{field.key} must be true or false")
        return True if value else None
    if field.type == "list":
        if isinstance(value, str) or not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ItemError(f'{field.key} must be a list of strings, eg ["a", "b"]')
        return [v.strip() for v in value if v.strip()] or None
    if field.type == "date":
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str) and not value.strip():
            return None
        try:
            return date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            raise ItemError(f"{field.key} must be a date as YYYY-MM-DD") from None
    if not isinstance(value, str):
        raise ItemError(f"{field.key} must be a string")
    value = " ".join(value.split())
    if field.choices and value and value not in field.choices:
        raise ItemError(f"{field.key} must be one of {', '.join(field.choices)}")
    return value or None


def check(kind: Kind, data: dict, file: str | None = None) -> dict:
    """The attributes of KIND in DATA, validated and with blanks dropped.
    If FILE is given, the main attribute may only name it."""
    known = {f.key: f for f in kind.fields}
    unknown = sorted(set(data) - set(known))
    if unknown:
        raise ItemError(f"unknown attribute {', '.join(unknown)}, known: {', '.join(known)}")
    out = {}
    for field in kind.fields:
        if field.key in data and (value := _clean(field, data[field.key])) is not None:
            out[field.key] = value
    if file is not None and out.get(kind.main, file) != file:
        raise ItemError(f"{kind.main} must be {file}, the file that is added")
    return out


def parse(kind: Kind, text: str, file: str | None = None) -> dict:
    """The attributes of KIND from skeleton TEXT as edited."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise ItemError(f"not TOML: {err}") from None
    return check(kind, data, file)


def toml(kind: Kind, values: dict) -> str:
    """The TOML file text of VALUES, in the order of KIND's attributes."""
    lines = []
    for field in kind.fields:
        if field.key in values:
            lines.append(f"{field.key} = {_literal(field, values[field.key])}")
    return "\n".join(lines) + "\n"


def destination(kind: Kind, root: Path, slug: str, domain: str = "") -> Path:
    """Where a new item goes, ROOT/DOMAIN/SLUG, which must not exist nor be
    inside an item."""
    path = root / domain / slug if domain else root / slug
    if path.exists():
        raise ItemError(f"{kind.name} {path.relative_to(root)} already exists: {path}")
    for parent in path.parents:
        if parent == root.parent:
            break
        if (parent / kind.meta_file).exists():
            raise ItemError(f"{path} would be inside {kind.name} {parent}")
    return path


def add(kind: Kind, path: Path, file: Path, values: dict) -> Path:
    """Make the item PATH of FILE and VALUES.  Return its TOML file."""
    path.mkdir(parents=True)
    shutil.copy2(file, path / file.name)
    out = path / kind.meta_file
    out.write_text(toml(kind, values))
    return out
