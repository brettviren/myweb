"""What the shell can complete from the configuration and the items.

Each completer is the ``shell_complete`` of a parameter in cli.py.  They run
while a command line is being typed, so they only read, and whatever goes
wrong they say nothing.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from functools import wraps
from itertools import islice
from pathlib import Path

import click
from click.shell_completion import CompletionItem

from . import choices
from .config import Config, ConfigError, load, methods
from .lazy import lazy

authoring = lazy("authoring")
importers = lazy("importers")
itemedit = lazy("itemedit")
migration = lazy("migration")
status = lazy("status")
sync = lazy("sync")

#: At most this many are offered, the first that a completer finds.
MANY = 200


class TypedPath(click.Path):
    """A path that, while completing, may still have the "~" that the shell
    is to expand, and is not checked."""

    def convert(self, value, param, ctx):
        if ctx is not None and ctx.resilient_parsing:
            return Path(value).expanduser()
        return super().convert(value, param, ctx)


def _config(ctx: click.Context) -> Config:
    """The configuration as the command would have it."""
    given = ctx.find_root().params  # click does not run the group itself to complete
    path = given.get("config_path")
    if path and not path.is_file():
        raise ConfigError(f"no {path}")
    return load(path, given.get("site"), need_site=ctx.command.name != "sync")


def completer(find: Callable[[Config, click.Context, str], Iterable[tuple[str, str]]]):
    """Make a ``shell_complete`` of a function that finds values, each with
    a help text, the most wanted first."""

    @wraps(find)
    def shell_complete(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
        many = param.nargs == -1 or getattr(param, "multiple", False)
        given = (ctx.params.get(param.name) or ()) if many else ()
        try:
            # The shell would split a value with a space.
            hits = ((v, h) for v, h in find(_config(ctx), ctx, incomplete)
                    if v.startswith(incomplete) and v not in given and v.split() == [v])
            found = dict(islice(hits, MANY))
        except Exception:  # a traceback would garble the command line being typed
            return []
        return [CompletionItem(v, help=" ".join(h.split()) or None) for v, h in sorted(found.items())]

    return shell_complete


def _argument(ctx: click.Context, name: str) -> str | None:
    """The first argument, called NAME.  Click leaves it in ctx.args when
    completing the value of an option after it."""
    return ctx.params.get(name) or next(iter(ctx.args), None)


def _taxa(cfg: Config, ctx: click.Context) -> list[str]:
    """The taxa given on the command line, none if any will do."""
    given = ctx.params.get("taxa") or [ctx.params.get("taxon")]
    return [itemedit.canonical(cfg, t) for t in given if t]


def _items(cfg: Config, ctx: click.Context) -> list[itemedit.Item]:
    """The items of the taxa and domain given, the talks last and newest first."""
    domain = ctx.params.get("domain") or None
    found = [i for t in _taxa(cfg, ctx) or [None] for i in itemedit.items(cfg, t, domain)]
    talks = sorted((i for i in found if i.kind == "talk"), key=lambda i: i.name.split("/")[2:], reverse=True)
    return [i for i in found if i.kind != "talk"] + talks


def _title(item: itemedit.Item) -> str:
    try:
        return itemedit.title(item)
    except Exception:  # noqa: BLE001  the item can be named all the same
        return ""


def _tails(name: str) -> list[str]:
    """What names an item, best first: its slug, its whole name, other ends of it."""
    parts = name.split("/")
    ends = ["/".join(parts[n:]) for n in range(len(parts))]
    return [ends[-1], *ends[:-1]]


def _names(items: list[itemedit.Item], incomplete: str, several: bool = False) -> Iterator[tuple[str, str]]:
    """A name of each of ITEMS that starts with INCOMPLETE and is of no other
    item or, with SEVERAL, may be."""
    count = Counter(tail for i in items for tail in _tails(i.name))
    for item in items:
        tails = [t for t in _tails(item.name) if t.startswith(incomplete)]
        if name := next((t for t in tails if count[t] == 1), tails[0] if tails and several else ""):
            yield name, _title(item)


@completer
def complete_item(cfg: Config, ctx, incomplete):
    """Items, by a name that is of one only."""
    return _names(_items(cfg, ctx), incomplete)


@completer
def complete_org_item(cfg: Config, ctx, incomplete):
    """Likewise, but only org items."""
    return _names([i for i in _items(cfg, ctx) if i.bundle], incomplete)


@completer
def complete_items(cfg: Config, ctx, incomplete):
    """Items, for a command that takes a name of several."""
    return _names(_items(cfg, ctx), incomplete, several=True)


@completer
def complete_taxon(cfg: Config, ctx, incomplete):
    return [(t, "") for t in itemedit.taxa(cfg)]


@completer
def complete_domain(cfg: Config, ctx, incomplete):
    """Domains that have items."""
    count = Counter(i.domain for i in _items(cfg, ctx) if i.domain)
    return [(d, f"{n} item{'s' * (n != 1)}") for d, n in count.most_common()]


@completer
def complete_new_domain(cfg: Config, ctx, incomplete):
    """Domains that have items of the taxon or settings for them."""
    taxon = itemedit.canonical(cfg, _argument(ctx, "taxon") or "")
    if taxon in itemedit.KINDS:  # org items have no domain
        yield from ((d, "") for d in getattr(cfg, taxon).get("group", {}))
        yield from ((i.domain, "") for i in itemedit.items(cfg, taxon) if i.domain)


def complete_title(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
    """The FILE of "myweb create", if the taxon is one that takes a file."""
    try:
        _, kind = authoring.kind_of(_config(ctx), ctx.params["taxon"])
    except Exception:  # as for completer
        return []
    return [CompletionItem(incomplete, type="file")] if kind in choices.FILE_KINDS else []


def _tag_counts(cfg: Config, taxa: list[str]) -> list[tuple[str, str]]:
    count = Counter(t for row in status.every(cfg, set(taxa)) for t in row.tags)
    return [(t, f"{n} item{'s' * (n != 1)}") for t, n in count.most_common()]


@completer
def complete_tag(cfg: Config, ctx, incomplete):
    """Tags of the items of the taxa given, the most used first."""
    return _tag_counts(cfg, _taxa(cfg, ctx))


@completer
def complete_new_tag(cfg: Config, ctx, incomplete):
    """Tags of any item, as all taxa share them."""
    return _tag_counts(cfg, [])


@completer
def complete_access(cfg: Config, ctx, incomplete):
    """Realms of the targets that take protected items."""
    where: dict[str, list[str]] = {}
    for target in cfg.targets.values():
        for realm in target.realms if target.auth else ():
            where.setdefault(realm, []).append(target.name)
    return [(r, f"of {', '.join(names)}") for r, names in where.items()]


@completer
def complete_target(cfg: Config, ctx, incomplete):
    return [(t.name, t.base_url or ", ".join(methods(t))) for t in cfg.targets.values()]


@completer
def complete_what(cfg: Config, ctx, incomplete):
    """What of an item to edit, its files once it is known."""
    yield itemedit.METADATA, "its attributes"
    yield itemedit.SOURCE, "its main file"
    if not (name := _argument(ctx, "item")):
        return
    found = itemedit.search(cfg, name, ctx.params.get("taxon"), ctx.params.get("domain"))
    if len(found) == 1:
        top = found[0].dir
        yield from ((p.relative_to(top).as_posix(), "") for p in top.rglob("*") if p.is_file())


@completer
def complete_columns(cfg: Config, ctx, incomplete):
    """The last of comma separated columns."""
    before = re.match(r"\+?(?:.*,)?", incomplete)[0]
    given = before.lstrip("+").split(",")
    return [(before + c, "") for c in choices.COLUMNS if c not in given]


@completer
def complete_peer(cfg: Config, ctx, incomplete):
    """Configured peers but this host, with their URL less any user and password."""
    st = sync.settings(cfg)
    return [(p.name, re.sub(r"//[^/@]*@", "//", p.url)) for p in st.peers.values() if p.name != st.me]


@completer
def complete_dataset(cfg: Config, ctx, incomplete):
    return [(rel, "" if here else "not on this host") for rel, here in sync.datasets(sync.settings(cfg).root)]


def _candidates(cfg: Config, ctx: click.Context) -> Iterator[tuple[str, str, bool, str]]:
    """The id, status, if it is migrated, and title of each candidate for the taxa given."""
    for st in importers.states(cfg, _taxa(cfg, ctx), itemedit.taxa(cfg)):
        inv = st.load()  # open_inventory would write
        for cid, cand in migration.candidates(inv).items():
            entry = inv["items"][cid]
            if entry.get("gone"):
                continue
            review = st.review(cid)
            if review and review.get("fingerprint", cand.fingerprint) != cand.fingerprint \
                    and review.get("resolution") != "reject":
                review = None  # stale, as migration.migrate has it
            done = entry.get("status") == "migrated" and entry.get("version") == migration.VERSION
            yield cid, migration.decide(st.kind, cand, review)[0], done, (review or {}).get("title") or cand.best_title


@completer
def complete_ready(cfg: Config, ctx, incomplete):
    """Candidates that "myweb migrate run" would copy."""
    return [(cid, title) for cid, state, done, title in _candidates(cfg, ctx)
            if state == "ready" and (ctx.params.get("redo") or not done)]


@completer
def complete_candidate(cfg: Config, ctx, incomplete):
    """Candidates there is something to decide on, the undecided first."""
    found = [(cid, "migrated" if done else state, title) for cid, state, done, title in _candidates(cfg, ctx)
             if state not in ("duplicate", "template")]
    found.sort(key=lambda c: c[1] not in ("ambiguous", "unreviewed"))
    return [(cid, f"{state}: {title}") for cid, state, title in found]
