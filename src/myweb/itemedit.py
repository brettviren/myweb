"""Finding an item of any taxon and editing its metadata or a file of it.

The items are the org bundles of the site's taxa (posts, notes, ...), the
talks, the artifacts and the docs.  A name is the slug of a bundle, the
topic of a talk or the path of an artifact or a doc, or the end of one,
with an optional leading taxon, or a path in the item.  The same name in
more than one taxon is refused: the taxon then has to be given.  The
domain, the top directory of a talk, artifact or doc nested in one, may
narrow the search too.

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
from pathlib import Path

from . import artifacts, docs, editor, fileitems, talkpages, talkwork, tomlwrite
from .config import Config, ConfigError
from .site import Bundle, bundles

METADATA = "metadata"
SOURCE = "source"
#: Taxa that are not org bundles, and what each may be called.
KINDS = {"talks": "talk", "artifacts": "artifact", "docs": "doc"}
ALIASES = {**{v: k for k, v in KINDS.items()}, **{k: k for k in KINDS}}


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
    """TAXON's name, also given as the singular of talks, artifacts or docs."""
    name = cfg.taxa[taxon].name if taxon in cfg.taxa else ALIASES.get(taxon, "")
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


def _bundles(cfg: Config, name: str, taxon: str | None) -> list[Item]:
    if taxon and taxon not in cfg.taxa:
        return []
    above = _ancestors(name)
    return [Item(b.taxon.name, b.name, b.path, b)
            for b in bundles(cfg, [taxon] if taxon else None)
            if b.slug == name or b.path.resolve() in above]


def _talks(cfg: Config, name: str, taxon: str | None) -> list[Item]:
    if taxon not in (None, "talks"):
        return []
    dest = cfg.talks_dest.resolve()
    out = []
    for path in talkwork.matches(cfg.talks_dest, name):
        place = path.resolve().relative_to(dest).as_posix()
        out.append(Item("talks", f"talks/{place}", path, domain=place.split("/")[0]))
    return out


def _tomls(cfg: Config, mod, taxon: str | None, name: str) -> list[Item]:
    """The artifacts or docs (MOD) NAME names, by its path, the end of its
    path or a path in it."""
    if taxon not in (None, mod.SECTION):
        return []
    above = _ancestors(name)
    out = []
    for dest, source, _ in fileitems.scan(mod.root(cfg), mod.META, fileitems.ItemError):
        full = f"{mod.SECTION}/{dest}"
        if full == name or full.endswith("/" + name) or source.resolve() in above:
            out.append(Item(mod.SECTION, full, source, domain=fileitems.group_of(dest)))
    return out


def _candidates(cfg: Config, name: str, taxon: str | None, domain: str | None) -> list[Item]:
    hits = [*_bundles(cfg, name, taxon), *_talks(cfg, name, taxon),
            *_tomls(cfg, artifacts, taxon, name), *_tomls(cfg, docs, taxon, name)]
    return [h for h in hits if domain is None or h.domain == domain]


def find(cfg: Config, name: str, taxon: str | None = None, domain: str | None = None) -> Item:
    """The one item NAME names, among those of TAXON and DOMAIN if given."""
    taxon = canonical(cfg, taxon) if taxon else None
    hits = _candidates(cfg, name, taxon, domain)
    head, _, rest = name.partition("/")
    if not hits and rest:
        # "posts/slug" and "talks/group/..." name the taxon first.
        try:
            lead = canonical(cfg, head)
        except ConfigError:
            lead = None
        if lead and taxon in (None, lead):
            hits = _candidates(cfg, rest, lead, domain)
    if not hits:
        where = " and ".join(w for w in (taxon, domain and f"domain {domain}") if w)
        raise ConfigError(f"no item {name!r}" + (f" in {where}" if where else ""))
    if len(hits) > 1:
        found = ", ".join(h.name for h in hits)
        if len({h.taxon for h in hits}) > 1:
            raise ConfigError(f"{name!r} is in several taxa: {found}; choose one with -t TAXON")
        raise ConfigError(f"{name!r} is ambiguous: {found}; give more of its path or a domain")
    return hits[0]


def source(item: Item) -> Path:
    """ITEM's main file: the org source of a bundle or talk, an artifact's
    entry, a doc's file."""
    if item.bundle is not None:
        return item.bundle.source
    if item.kind == "talk":
        return talkwork.source(item.dir)
    kind = artifacts.KIND if item.kind == "artifact" else docs.KIND
    try:
        data = tomllib.loads((item.dir / kind.meta_file).read_text())
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise fileitems.ItemError(f"{item.dir / kind.meta_file}: {err}") from None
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


def _edit_toml_item(cfg: Config, item: Item, kind: fileitems.Kind) -> list[str]:
    """Edit the artifact.toml or doc.toml of ITEM."""
    path = item.dir / kind.meta_file
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise fileitems.ItemError(f"{path}: {err}") from None
    known = {f.key for f in kind.fields}
    mine = fileitems.check(kind, {k: v for k, v in data.items() if k in known})

    def parse(text: str) -> dict:
        values = fileitems.parse(kind, text)
        if (name := values.get(kind.main)) and not (item.dir / name).is_file():
            raise fileitems.ItemError(f"{kind.main} {name} is not a file of {item.name}")
        return values

    skeleton = fileitems.skeleton(kind, mine, f"Metadata of {item.name}, all of {kind.meta_file}.")
    values = editor.edit_valid(cfg, skeleton, parse, (fileitems.ItemError,))
    if values == mine:
        return []
    # Attributes the kind does not know are kept as they were.
    extra = {k: v for k, v in data.items() if k not in known}
    path.write_text(fileitems.toml(kind, values) + (("\n" + tomlwrite.dumps(extra)) if extra else ""))
    return [str(path)]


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
        return _edit_toml_item(cfg, item, artifacts.KIND if item.kind == "artifact" else docs.KIND)
    raise ItemEditError(f"{item.name} keeps its metadata in its org source")
