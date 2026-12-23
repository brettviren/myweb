"""Creating and publishing items."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from string import Template

from . import (agenda, artifacts, commit as committing, deploy, docs, export, fileitems, itemedit, orgmeta, orgsource,
               talkwork, vcs, version)
from . import editor as editing
from .config import Config, ConfigError, Taxon
from .fileitems import ItemError, Kind
from .itemedit import Item, ItemEditError
from .site import Bundle, slugify


@dataclass
class Created:
    bundle: Bundle
    in_agenda: bool = False


#: Where an archetype's summary goes, if it has no $summary.
SUMMARY_PLACEHOLDER = "Summary sentence."


def archetype(cfg: Config, taxon: Taxon) -> Template:
    adir = cfg.site / "archetypes"
    for name in (f"{taxon.name}.org", f"default-{taxon.render}.org", "default.org"):
        if (adir / name).exists():
            text = (adir / name).read_text()
            if "summary" not in Template(text).get_identifiers():
                text = text.replace(SUMMARY_PLACEHOLDER, "$summary", 1)
            return Template(text)
    raise ConfigError(f"no archetype for {taxon.name} in {adir}")


def org_date(day: date, active: bool = True) -> str:
    stamp = f"{day.isoformat()} {day.strftime('%a')}"
    return f"<{stamp}>" if active else f"[{stamp}]"


def source_text(cfg: Config, taxon: Taxon, slug: str, title: str, tags: list[str], when: date,
                body: str = "", summary: str = "") -> str:
    """The org source of a new item, from its taxon's archetype."""
    template = archetype(cfg, taxon)
    text = template.safe_substitute(
        title=title, date=when.isoformat(), slug=slug, section=taxon.section, tags=" ".join(tags),
        body=body, summary=summary or SUMMARY_PLACEHOLDER)
    if summary and "summary" not in template.get_identifiers():
        text = orgmeta.set_summary(text, summary, taxon.render)
    return text


def new(
    cfg: Config,
    taxon_name: str,
    title: str,
    tags: list[str] | None = None,
    deadline: date | None = None,
    body: str = "",
    slug: str | None = None,
    today: date | None = None,
    summary: str = "",
) -> Created:
    """Start a draft org item of TAXON_NAME from its archetype.  SUMMARY
    goes where the archetype has $summary or the placeholder sentence, else
    before the body."""
    taxon = cfg.taxon(taxon_name)
    slug = slug or slugify(title)
    if not slug:
        raise ConfigError(f"can not make a slug from {title!r}")
    bundle = Bundle(taxon, taxon.source / slug)
    if bundle.path.exists():
        raise ConfigError(f"{bundle.name} already exists: {bundle.path}")
    today = today or date.today()
    text = source_text(cfg, taxon, slug, title, tags or [], today, body, summary)
    if deadline:
        text = text.rstrip("\n") + (
            f'\n\n* TODO Write "{title}"{" " * 8}:noexport:\n'
            f"DEADLINE: {org_date(deadline)}\n"
        )
    bundle.path.mkdir(parents=True)
    bundle.source.write_text(text)
    created = Created(bundle)
    if deadline:
        created.in_agenda = agenda.add(cfg, bundle.source)
    return created


#: What "myweb create" adds a file as, rather than writing an org item.
FILE_KINDS: dict[str, Kind] = {k.name: k for k in (artifacts.KIND, docs.KIND)}


def kind_of(cfg: Config, taxon: str) -> tuple[str, str]:
    """TAXON's canonical name and the kind of its items: "bundle" for an org
    taxon of the site, else "talk", "artifact" or "doc"."""
    name = itemedit.canonical(cfg, taxon)
    return name, itemedit.KINDS.get(name, "bundle")


def new_talk(
    cfg: Config,
    title: str,
    domain: str,
    slug: str | None = None,
    when: date | None = None,
    attrs: dict | None = None,
) -> Path:
    """Start a talk titled TITLE in DOMAIN of the talks dataset: an
    org-beamer source and a draft talk.json with ATTRS.  Return its directory."""
    if not domain:
        raise ConfigError("a talk needs a domain, the top directory it goes in")
    setupfile = cfg.talks.get("setupfile", talkwork.SETUPFILE)
    return talkwork.new(cfg.talks_dest, domain, title, slug or "", when, setupfile, attrs)


def new_file(
    cfg: Config,
    kind_name: str,
    file: Path,
    given: dict,
    slug: str | None = None,
    domain: str = "",
    edit: bool = True,
    today: date | None = None,
) -> Path:
    """Add FILE as a new item of kind KIND_NAME, in DOMAIN if given, with
    the attributes GIVEN.

    Unless all the kind's attributes are given, or EDIT is false, the user
    first edits a skeleton of them.  Return the item's TOML file."""
    kind = FILE_KINDS[kind_name]
    file = file.expanduser()
    if not file.is_file():
        raise ItemError(f"{file} is not a file")
    slug = slug or slugify(file.stem)
    if not slug:
        raise ItemError(f"can not make a slug from {file.name!r}")
    path = fileitems.destination(kind, kind.root(cfg), slug, domain)
    values = fileitems.check(kind, given, file.name)
    values.setdefault(kind.main, file.name)
    values.setdefault("origin", fileitems.origin(file))
    values.setdefault("date", (today or date.today()).isoformat())
    if edit and any(f.key not in given and not f.derived for f in kind.fields):
        values = editing.edit_valid(
            cfg, fileitems.skeleton(kind, values, f"New {kind.name} {file.name}."),
            lambda text: fileitems.parse(kind, text, file.name), (ItemError,))
        # The derived attributes are the file's, whatever the edit left.
        values.setdefault(kind.main, file.name)
    return fileitems.add(kind, path, file, values)


def ensure_ids(bundle: Bundle, dry_run: bool = False) -> list[tuple[str, str]]:
    """Give BUNDLE's headlines slug CUSTOM_IDs, return (title, id) of those made."""
    text = bundle.source.read_text()
    ids = orgsource.ensure_ids(text)
    if ids.made and not dry_run:
        bundle.source.write_text(ids.text)
    return ids.made


@dataclass
class Published:
    item: Item
    tag: str = ""
    stamps: list[version.Stamp] = field(default_factory=list)
    results: list[deploy.Result] = field(default_factory=list)


def _set_draft(bundle: Bundle, draft: bool) -> None:
    key = "draft" if bundle.taxon.render == "hugo" else "hugo_draft"
    text = bundle.source.read_text()
    text = orgmeta.set_keyword(text, key, "true" if draft else "false")
    if not draft:
        text = orgmeta.close_todos(text)
    bundle.source.write_text(text)


def publish(
    cfg: Config,
    item: Item,
    targets: list[str] | None = None,
    commit: bool = True,
    deploy_it: bool = True,
) -> Published:
    """Make ITEM no longer a draft, commit it, then build and deploy.

    An org item is also exported, stamped and, if its taxon says so, tagged.
    A talk is refreshed and needs its PDF, an artifact or a doc its file."""
    result = Published(item)
    if item.bundle is not None:
        _publish_bundle(cfg, item.bundle, result, commit)
    else:
        _publish_files(cfg, item)
        if commit:
            for plan in committing.plan(cfg, [item]):
                committing.commit(plan, f"publish {item.name}")
    if deploy_it:
        for name in targets or cfg.publish_targets:
            result.results.append(deploy.deploy(cfg, cfg.target(name)))
    return result


def _publish_files(cfg: Config, item: Item) -> None:
    if item.kind == "talk":
        data, _ = talkwork.refreshed(item.dir)
        if not talkwork.pdf_path(item.dir, data):
            raise ItemEditError(f"{item.name}: will not publish a talk without its PDF")
        data.pop("draft", None)
        talkwork.write(item.dir, data)
        return
    main = itemedit.source(item)
    if not main.exists():
        raise ItemEditError(f"{item.name}: will not publish it without its {main.name}")
    itemedit.set_fields(cfg, item, {"draft": False})


def _publish_bundle(cfg: Config, bundle: Bundle, result: Published, commit: bool) -> None:
    site = cfg.site
    problems = bundle.meta().problems()
    if problems:
        raise ConfigError(f"{bundle.name}: " + "; ".join(problems))
    _set_draft(bundle, False)
    ensure_ids(bundle)
    export.export(cfg, [bundle], force=True)
    agenda.remove(cfg, bundle.source)
    if commit:
        vcs.save(site, f"publish {bundle.name}", [bundle.path])
        result.stamps = [version.stamp(site, bundle.path), version.stamp(site, site)]
        changed = [s.path for s in result.stamps if s.changed]
        if changed:
            vcs.save(site, f"version stamps for {bundle.name}", changed)
        if bundle.taxon.tag:
            prefix = f"{bundle.name}/v"
            num = len(vcs.tags(site, prefix + "*")) + 1
            result.tag = f"{prefix}{num}"
            vcs.tag(site, result.tag, f"publish {bundle.name} revision {num}")
