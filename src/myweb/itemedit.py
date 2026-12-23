"""Finding an item of any taxon and editing its metadata or a file of it.

The items are the org bundles of the site's taxa (posts, notes, ...), the
talks, the artifacts and the docs.  A name is the slug of a bundle, the
topic of a talk or the path of an artifact or a doc, or the end of one,
with an optional leading taxon, or a path in the item.  ``find`` wants
the name of one item and refuses one in more than one taxon: the taxon
then has to be given.  ``search`` returns every item of the name, else
every item it matches as a pattern, to choose from.  The domain, the top
directory of a talk, artifact or doc nested in one, may narrow both.

What of an item to edit is its "metadata", its "source" (an org bundle's or
talk's org source, an artifact's entry, a doc's file), else a path or glob
relative to the item's directory.  The metadata of a talk, an artifact or a doc is its
talk.json, artifact.toml or doc.toml shown as TOML with every attribute,
and checked on saving.  An org bundle keeps its metadata in the keywords
of its org source, which is therefore what its metadata is.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from . import artifacts, docs, editor, fileitems, orgmeta, talkwork, tomlwrite
from .config import Config, ConfigError, match_name
from .site import Bundle, bundles

METADATA = "metadata"
SOURCE = "source"
#: Taxa that are not org bundles, and the kind of their items.
KINDS = {"talks": "talk", "artifacts": "artifact", "docs": "doc"}


class ItemEditError(Exception):
    pass


@dataclass
class Item:
    taxon: str  # a taxon of the site, or talks, artifacts or docs
    name: str  # taxon/place, unique among items
    dir: Path
    bundle: Bundle | None = None
    #: The top directory of a talk, or of an artifact or doc nested in one.
    domain: str = ""

    @property
    def kind(self) -> str:
        """"bundle" or the singular of the taxon: talk, artifact, doc."""
        return KINDS.get(self.taxon, "bundle")


def taxa(cfg: Config) -> list[str]:
    return [*cfg.taxa, *KINDS]


def canonical(cfg: Config, taxon: str) -> str:
    """The name of TAXON, which may be given in the singular or plural."""
    name = match_name(taxon, taxa(cfg))
    if not name:
        raise ConfigError(f"unknown taxon {taxon!r}, known: {', '.join(taxa(cfg))}")
    return name


def _ancestors(name: str) -> set[Path]:
    """If NAME is an existing path, its directory and the ones above."""
    path = Path(name).expanduser()
    if not path.exists():
        return set()
    path = path.resolve()
    path = path if path.is_dir() else path.parent
    return {path, *path.parents}


def items(cfg: Config, taxon: str | None = None, domain: str | None = None) -> list[Item]:
    """Every item, or those of TAXON (a canonical name) and DOMAIN if given."""
    out = []
    if taxon is None or taxon in cfg.taxa:
        out += [Item(b.taxon.name, b.name, b.path, b) for b in bundles(cfg, [taxon] if taxon else None)]
    if taxon in (None, "talks"):
        for path in talkwork.talk_dirs(cfg.talks_dest):
            place = path.relative_to(cfg.talks_dest).as_posix()
            out.append(Item("talks", f"talks/{place}", path, domain=place.split("/")[0]))
    for mod in (artifacts, docs):
        if taxon in (None, mod.SECTION):
            for dest, path, _ in fileitems.scan(mod.root(cfg), mod.META, fileitems.ItemError):
                out.append(Item(mod.SECTION, f"{mod.SECTION}/{dest}", path, domain=fileitems.group_of(dest)))
    return [i for i in out if domain is None or i.domain == domain]


def _named(have: list[Item], name: str) -> list[Item]:
    """The items of HAVE that NAME names: by the item's name, the end of it
    or a path in the item."""
    above = _ancestors(name)
    return [i for i in have if ("/" + i.name).endswith("/" + name) or i.dir.resolve() in above]


def _matching(have: list[Item], pattern: str) -> list[Item]:
    """The items of HAVE whose name PATTERN matches, ignoring case: a glob
    for the whole name, the name less its taxon or the last part of it, else
    a part of the name."""
    pattern = pattern.lower()
    if not any(c in pattern for c in "*?["):
        return [i for i in have if pattern in i.name.lower()]
    out = []
    for item in have:
        name = item.name.lower()
        if any(fnmatchcase(n, pattern) for n in (name, name.partition("/")[2], name.rpartition("/")[2])):
            out.append(item)
    return out


def _lookup(cfg: Config, name: str, taxon: str | None, domain: str | None, by) -> list[Item]:
    """The items of TAXON and DOMAIN that BY, one of the above, finds for
    NAME, or for the rest of NAME if it starts with a taxon."""
    taxon = canonical(cfg, taxon) if taxon else None
    have = items(cfg, taxon, domain)
    if hits := by(have, name):
        return hits
    head, _, rest = name.partition("/")
    lead = match_name(head, taxa(cfg)) if rest else ""
    return by([i for i in have if i.taxon == lead], rest) if lead else []


def matching(cfg: Config, pattern: str, taxon: str | None = None, domain: str | None = None) -> list[Item]:
    """Every item, perhaps none, that PATTERN names or matches."""
    named = _lookup(cfg, pattern, taxon, domain, _named)
    names = {i.name for i in named}
    return named + [i for i in _lookup(cfg, pattern, taxon, domain, _matching) if i.name not in names]


def _none(cfg: Config, name: str, taxon: str | None, domain: str | None) -> ConfigError:
    where = " and ".join(w for w in (taxon and canonical(cfg, taxon), domain and f"domain {domain}") if w)
    return ConfigError(f"no item {name!r}" + (f" in {where}" if where else ""))


def search(cfg: Config, pattern: str, taxon: str | None = None, domain: str | None = None) -> list[Item]:
    """The items, at least one, that PATTERN names, else those it matches,
    among those of TAXON and DOMAIN if given."""
    hits = (_lookup(cfg, pattern, taxon, domain, _named)
            or _lookup(cfg, pattern, taxon, domain, _matching))
    if not hits:
        raise _none(cfg, pattern, taxon, domain)
    return hits


def find(cfg: Config, name: str, taxon: str | None = None, domain: str | None = None,
         org: bool = False) -> Item:
    """The one item NAME names, among those of TAXON and DOMAIN if given and,
    with ORG, only the org items."""
    hits = _lookup(cfg, name, taxon, domain, _named)
    if not hits:
        raise _none(cfg, name, taxon, domain)
    if org:
        other = hits[0].name
        hits = [h for h in hits if h.bundle]
        if not hits:
            raise ConfigError(f"{other} is not an org item")
    if len(hits) > 1:
        found = ", ".join(h.name for h in hits)
        if len({h.taxon for h in hits}) > 1:
            raise ConfigError(f"{name!r} is in several taxa: {found}; choose one with -x TAXON")
        raise ConfigError(f"{name!r} is ambiguous: {found}; give more of its path or a domain")
    return hits[0]


def title(item: Item) -> str:
    """ITEM's title, "" if it has none."""
    if item.bundle is not None:
        return item.bundle.meta().title
    if item.kind == "talk":
        return str(talkwork.read(item.dir).get("title") or "")
    return str(toml_of(item)[0].get("title") or "")


def toml_of(item: Item) -> tuple[dict, fileitems.Kind]:
    """The content of the TOML file of ITEM, an artifact or doc, and its kind."""
    kind = artifacts.KIND if item.kind == "artifact" else docs.KIND
    path = item.dir / kind.meta_file
    try:
        return tomllib.loads(path.read_text()), kind
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise fileitems.ItemError(f"{path}: {err}") from None


def source(item: Item) -> Path:
    """ITEM's main file: the org source of a bundle or talk, an artifact's
    entry, a doc's file."""
    if item.bundle is not None:
        return item.bundle.source
    if item.kind == "talk":
        return talkwork.source(item.dir)
    data, kind = toml_of(item)
    name = data.get(kind.main) or (artifacts.ENTRY if item.kind == "artifact" else "")
    if not name:
        raise ItemEditError(f"{item.name} names no {kind.main} in {kind.meta_file}")
    return item.dir / name


def paths(item: Item, what: str) -> list[Path]:
    """The files of ITEM that WHAT, other than "metadata", names: "source",
    else a path or glob relative to its directory.  An org bundle's metadata
    is its source."""
    if what == METADATA:
        if item.bundle is None:
            raise ItemEditError("metadata of this kind is edited as text, not as a file")
        return [item.bundle.source]
    if what == SOURCE:
        path = source(item)
        if not path.is_file():
            raise ItemEditError(f"{item.name} has no {path.name}")
        return [path]
    pattern = Path(what)
    if pattern.is_absolute() or ".." in pattern.parts:
        raise ConfigError(f"{what!r} must be relative to {item.dir} and stay inside it")
    hits = sorted(p for p in item.dir.glob(what) if p.is_file())
    if not hits:
        have = sorted(p.relative_to(item.dir).as_posix() for p in item.dir.rglob("*") if p.is_file())
        shown = ", ".join(have[:12]) + (", ..." if len(have) > 12 else "")
        raise ConfigError(f"no file {what!r} in {item.dir}" + (f", it has: {shown}" if have else ""))
    return hits


# Metadata as text.


def write_toml(item: Item, data: dict) -> list[str]:
    """Write DATA as ITEM's TOML: the attributes of its kind, checked, then
    any others as they are.  Return where written, none if unchanged."""
    old, kind = toml_of(item)
    path = item.dir / kind.meta_file
    known = {f.key for f in kind.fields}
    values, was = (fileitems.check(kind, {k: v for k, v in d.items() if k in known}) for d in (data, old))
    extra, had = ({k: v for k, v in d.items() if k not in known} for d in (data, old))
    if (values, extra) == (was, had):
        return []
    path.write_text(fileitems.toml(kind, values) + (("\n" + tomlwrite.dumps(extra)) if extra else ""))
    return [str(path)]


def _edit_toml_item(cfg: Config, item: Item) -> list[str]:
    """Edit the artifact.toml or doc.toml of ITEM."""
    data, kind = toml_of(item)
    known = {f.key for f in kind.fields}
    mine = fileitems.check(kind, {k: v for k, v in data.items() if k in known})

    def parse(text: str) -> dict:
        values = fileitems.parse(kind, text)
        if (name := values.get(kind.main)) and not (item.dir / name).is_file():
            raise fileitems.ItemError(f"{kind.main} {name} is not a file of {item.name}")
        return values

    skeleton = fileitems.skeleton(kind, mine, f"Metadata of {item.name}, all of {kind.meta_file}.")
    values = editor.edit_valid(cfg, skeleton, parse, (fileitems.ItemError,))
    return write_toml(item, {k: v for k, v in data.items() if k not in known} | values)


def _edit_talk(cfg: Config, item: Item) -> list[str]:
    text = talkwork.metadata_text(item.dir, cfg.talks_dest)
    data = editor.edit_valid(cfg, text, lambda t: talkwork.parse_metadata(item.dir, t), (talkwork.TalkWorkError,))
    return talkwork.set_metadata(cfg.talks_dest, item.dir, data)


def edit_metadata(cfg: Config, item: Item) -> list[str]:
    """Let the user edit ITEM's metadata as text, a talk, artifact or doc.
    Return where it was written, none if unchanged."""
    if item.kind == "talk":
        return _edit_talk(cfg, item)
    if item.kind in ("artifact", "doc"):
        return _edit_toml_item(cfg, item)
    raise ItemEditError(f"{item.name} keeps its metadata in its org source")


#: The attributes set_fields can set of each kind of item.
SETTABLE = {
    "bundle": ("title", "date", "tags", "summary", "audience", "visibility", "access", "draft"),
    "talk": ("title", "subtitle", "authors", "tags", "summary", "venue", "event_url", "audience", "visibility",
             "access", "draft"),
    "artifact": ("title", "date", "tags", "summary", "audience", "visibility", "access", "draft"),
    "doc": ("title", "date", "authors", "tags", "summary", "audience", "visibility", "access", "draft"),
}


def set_fields(cfg: Config, item: Item, fields: dict) -> list[str]:
    """Set FIELDS, by the names of SETTABLE, of ITEM whatever its kind.  A
    blank value clears one.  Return where written, none if unchanged."""
    if wrong := [k for k in fields if k not in SETTABLE[item.kind]]:
        raise ItemEditError(f"{', '.join(wrong)} can not be set of {item.name}, of {item.kind}s only: "
                            + ", ".join(SETTABLE[item.kind]))
    if not fields.get("title", "x").strip():
        raise ItemEditError("a title can not be blank")
    if item.kind == "bundle":
        return _set_org(item, fields)
    if item.kind == "talk":
        data = talkwork.read(item.dir)
        for key, val in fields.items():
            key = {"tags": "keywords"}.get(key, key)
            if key == "draft" and not val:
                data.pop("draft", None)
            elif key in data or val:
                data[key] = val
        return talkwork.set_metadata(cfg.talks_dest, item.dir, data)
    return write_toml(item, toml_of(item)[0] | fields)


def _set_org(item: Item, fields: dict) -> list[str]:
    render = item.bundle.taxon.render
    keys = {"tags": "tags[]", "draft": "draft"} if render == "hugo" else {"tags": "hugo_tags", "draft": "hugo_draft"}
    old = text = item.bundle.source.read_text()
    for key, val in fields.items():
        if key == "summary":
            text = orgmeta.set_summary(text, val, render)
            continue
        val = " ".join(val) if key == "tags" else str(val).lower() if key == "draft" else " ".join(str(val).split())
        text = orgmeta.set_keyword(text, keys.get(key, key), val)
    if text == old:
        return []
    item.bundle.source.write_text(text)
    return [str(item.bundle.source)]
