"""Creating and publishing items."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from string import Template

from . import agenda, artifacts, deploy, docs, export, fileitems, orgmeta, orgsource, vcs, version
from . import editor as editing
from .config import Config, ConfigError, Taxon
from .fileitems import ItemError, Kind
from .site import Bundle, slugify


@dataclass
class Created:
    bundle: Bundle
    in_agenda: bool = False


def archetype(cfg: Config, taxon: Taxon) -> Template:
    adir = cfg.site / "archetypes"
    for name in (f"{taxon.name}.org", f"default-{taxon.render}.org", "default.org"):
        if (adir / name).exists():
            return Template((adir / name).read_text())
    raise ConfigError(f"no archetype for {taxon.name} in {adir}")


def org_date(day: date, active: bool = True) -> str:
    stamp = f"{day.isoformat()} {day.strftime('%a')}"
    return f"<{stamp}>" if active else f"[{stamp}]"


def new(
    cfg: Config,
    taxon_name: str,
    title: str,
    tags: list[str] | None = None,
    deadline: date | None = None,
    body: str = "",
    slug: str | None = None,
    today: date | None = None,
) -> Created:
    taxon = cfg.taxon(taxon_name)
    slug = slug or slugify(title)
    if not slug:
        raise ConfigError(f"can not make a slug from {title!r}")
    bundle = Bundle(taxon, taxon.source / slug)
    if bundle.path.exists():
        raise ConfigError(f"{bundle.name} already exists: {bundle.path}")
    today = today or date.today()
    text = archetype(cfg, taxon).safe_substitute(
        title=title,
        date=today.isoformat(),
        slug=slug,
        section=taxon.section,
        tags=" ".join(tags or []),
        body=body,
    )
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


#: What "myweb new" adds a file as, rather than writing an org item.
FILE_KINDS: dict[str, Kind] = {k.name: k for k in (artifacts.KIND, docs.KIND)}


def _edit_attributes(cfg: Config, kind: Kind, text: str, file: str) -> dict:
    """Let the user edit the skeleton TEXT until it is valid.  Saving
    without change is taken as done, unless TEXT says what is wrong."""
    while True:
        out = editing.edit_text(cfg, text, ".toml")
        if out is None:
            if text.startswith(fileitems.ERROR_MARK):
                raise ItemError("gave up, nothing added")
            out = text
        try:
            return fileitems.parse(kind, out, file)
        except ItemError as err:
            text = fileitems.with_error(out, err)


def new_file(
    cfg: Config,
    kind_name: str,
    file: Path,
    given: dict,
    slug: str | None = None,
    group: str = "",
    edit: bool = True,
    today: date | None = None,
) -> Path:
    """Add FILE as a new item of kind KIND_NAME, with the attributes GIVEN.

    Unless all the kind's attributes are given, or EDIT is false, the user
    first edits a skeleton of them.  Return the item's TOML file."""
    kind = FILE_KINDS[kind_name]
    file = file.expanduser()
    if not file.is_file():
        raise ItemError(f"{file} is not a file")
    slug = slug or slugify(file.stem)
    if not slug:
        raise ItemError(f"can not make a slug from {file.name!r}")
    path = fileitems.destination(kind, kind.root(cfg), slug, group)
    values = fileitems.check(kind, given, file.name)
    values.setdefault(kind.main, file.name)
    values.setdefault("date", (today or date.today()).isoformat())
    if edit and any(f.key not in given and not f.derived for f in kind.fields):
        values = _edit_attributes(cfg, kind, fileitems.skeleton(kind, values, file.name), file.name)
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
    bundle: Bundle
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
    bundle: Bundle,
    targets: list[str] | None = None,
    commit: bool = True,
    deploy_it: bool = True,
) -> Published:
    """Flip draft, export, commit, stamp, tag, build and deploy."""
    site = cfg.site
    result = Published(bundle)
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
    if deploy_it:
        for name in targets or cfg.publish_targets:
            result.results.append(deploy.deploy(cfg, cfg.target(name)))
    return result
