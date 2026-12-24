"""Command line entry point.

Argument parsing, output and exit only.  The work is in the other modules.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import click

from . import __version__, choices
from .completers import (
    TypedPath,
    complete_access,
    complete_candidate,
    complete_columns,
    complete_dataset,
    complete_domain,
    complete_item,
    complete_items,
    complete_new_domain,
    complete_new_tag,
    complete_org_item,
    complete_peer,
    complete_ready,
    complete_tag,
    complete_target,
    complete_taxon,
    complete_title,
    complete_what,
)
from .completions import add_completions
from .config import Config, ConfigError, load
from .lazy import lazy

agenda = lazy("agenda")
artifacting = lazy("artifacts")
authoring = lazy("authoring")
checking = lazy("check")
committing = lazy("commit")
deploy = lazy("deploy")
editing = lazy("editor")
fileitems = lazy("fileitems")
exporting = lazy("export")
hugo = lazy("hugo")
importers = lazy("importers")
installing = lazy("install")
itemediting = lazy("itemedit")
listing = lazy("listing")
migration = lazy("migration")
refreshing = lazy("refresh")
server = lazy("server")
siteindex = lazy("siteindex")
statusing = lazy("status")
syncing = lazy("sync")
talkpages = lazy("talkpages")
talkworking = lazy("talkwork")
vcs = lazy("vcs")

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"], "max_content_width": 96}


def errors() -> tuple[type[Exception], ...]:
    """What the commands report without a traceback.  Looking these up loads
    their modules, which "except errors()" does only when something is raised."""
    return (
        ConfigError,
        exporting.ExportError,
        hugo.HugoError,
        deploy.DeployError,
        siteindex.SearchError,
        migration.MigrationError,
        talkpages.TalkError,
        editing.EditorError,
        itemediting.ItemEditError,
        syncing.SyncError,
        talkworking.TalkWorkError,
        artifacting.ArtifactError,
        fileitems.ItemError,
        vcs.VcsError,
        FileExistsError,
    )


pass_config = click.make_pass_decorator(Config)


def fail(err: Exception) -> None:
    click.secho(f"myweb: {err}", fg="red", err=True)
    sys.exit(1)


@click.group(context_settings=CONTEXT_SETTINGS, no_args_is_help=True)
@click.option(
    "-c", "--config", "config_path",
    type=TypedPath(exists=True, dir_okay=False, path_type=Path),
    help="User configuration file instead of ~/.config/myweb/config.toml.",
)
@click.option(
    "-s", "--site",
    type=TypedPath(exists=True, file_okay=False, path_type=Path),
    help="The site dataset, overriding MYWEB_SITE and the config.",
)
@click.version_option(__version__, "-V", "--version")
@click.pass_context
def cli(ctx: click.Context, config_path: Path | None, site: Path | None) -> None:
    """Author, build and deploy web sites from org sources.

    Items are page bundles in taxa (posts, articles, notes, ...) of the site
    dataset.  Taxa and deployment targets are configured in the site's
    myweb.toml.
    """
    if ctx.invoked_subcommand == "completions":
        return  # needs no config or site, so works even when they are broken
    try:
        # Syncing may be about to fetch the site, so does not need it.
        ctx.obj = load(config_path, site, need_site=ctx.invoked_subcommand != "sync")
    except ConfigError as err:
        fail(err)


add_completions(cli, "myweb")


def _date(ctx, param, value):
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise click.BadParameter("give a date as YYYY-MM-DD") from None


def _text(ctx, param, value):
    """An option's text, read from stdin if it is "-"."""
    return sys.stdin.read().strip() if value == "-" and not ctx.resilient_parsing else value


def _options(*options):
    """A decorator adding OPTIONS, in order."""
    def add(func):
        for option in reversed(options):
            func = option(func)
        return func
    return add


#: Where to look for the items named on the command line.
where_options = _options(
    click.option("-x", "--taxon", shell_complete=complete_taxon, help="Look only in this taxon, singular or plural."),
    click.option("-D", "--domain", default=None, shell_complete=complete_domain,
                 help="Look only in this domain, the top directory of a talk or of a nested artifact or doc."),
)
#: Which items to show.
domain_option = click.option("-D", "--domain", shell_complete=complete_domain,
                             help="Only items in this domain, the top directory of a talk or of a "
                                  "nested artifact or doc.")
#: The attributes "create" and "edit" can give an item.
summary_option = click.option("--summary", callback=_text,
                              help='A sentence or two for listings and search; "-" reads it from stdin.')
access_options = _options(
    click.option("--audience", type=click.Choice(choices.AUDIENCES),
                 help="Which targets get the item: those for work, personal or both."),
    click.option("--visibility", type=click.Choice(choices.VISIBILITIES),
                 help="Whether the item is listed (public), only reachable by its URL (unlisted) "
                      "or behind a password (protected)."),
    click.option("--access", shell_complete=complete_access,
                 help="The access realm of a protected item: one of the realms of the targets that get it."),
)
commit_option = click.option("--commit", is_flag=True, help='Then commit it, as "myweb commit" does.')


def _commit(cfg: Config, items: list[itemediting.Item], message: str) -> None:
    for p in committing.plan(cfg, items):
        click.echo(f"committed: {committing.commit(p, message)}")


FILE_KINDS = choices.FILE_KINDS
#: The kinds of item each option of "myweb create" is for, if not all.
NEW_ONLY = {
    "--deadline": ("bundle",),
    "--message": ("bundle",),
    "--title": FILE_KINDS,
    "--author": ("doc", "talk"),
    "--audience": (*FILE_KINDS, "talk"),
    "--visibility": (*FILE_KINDS, "talk"),
    "--access": (*FILE_KINDS, "talk"),
    "--draft": FILE_KINDS,
    "--domain": (*FILE_KINDS, "talk"),
}


def _open(cfg: Config, path: Path) -> None:
    """Edit PATH with the user's editor, live in a running Emacs if it is one."""
    _, note = editing.open_live(cfg, path)
    if note:
        click.echo(f"note: {note}, edit {path} yourself", err=True)


@cli.command(no_args_is_help=True)
@click.argument("taxon", shell_complete=complete_taxon)
@click.argument("title", metavar="TITLE|FILE", shell_complete=complete_title)
@click.option("-t", "--tag", "tags", multiple=True, shell_complete=complete_new_tag,
              help="A tag (a talk's keyword), listed in the tags taxonomy; may repeat.")
@click.option("--slug",
              help="The item's directory name, its last path part, instead of one made from the title "
                   "or file name.")
@click.option("-D", "--domain", default="", shell_complete=complete_new_domain,
              help="Put the item in this top directory of the taxon, whose settings ([<taxon>.group.<domain>] "
                   "of myweb.toml) are its defaults.  Needed by a talk, optional for an artifact or doc.")
@click.option("-d", "--date", "date_opt", callback=_date, metavar="YYYY-MM-DD",
              help="The item's date, default today.  A talk's date is also in its path.")
@click.option("-T", "--title", "title_opt", help="The title of a FILE, which the editor otherwise asks for.")
@summary_option
@click.option("--author", "authors", multiple=True,
              help="An author of a doc or talk, may repeat.  A talk's default is from its setupfile.")
@access_options
@click.option("--draft", is_flag=True, help="Mark a FILE draft, out of builds without --drafts.")
@click.option("--deadline", callback=_date, metavar="YYYY-MM-DD",
              help="Add a TODO with this deadline to an org item and put it in org-agenda.")
@click.option("-m", "--message", default="", help="Initial body text of an org item, eg a whole note.")
@click.option("--no-edit", is_flag=True,
              help="Do not open your editor: on a FILE's attributes, or on the source of a talk or org item.")
@pass_config
def create(cfg: Config, taxon, title, tags, slug, domain, date_opt, title_opt, summary, authors,
        audience, visibility, access, draft, deadline, message, no_edit):
    """Create a new item of TAXON from TITLE or FILE.

    TAXON is a taxon of the site (posts, notes, ...), talks, artifacts or
    docs, in the singular or plural.  An item goes in the taxon's directory as
    [DOMAIN/]SLUG, the slug made from the title or file name unless --slug
    gives it.  Options are for every kind of item unless their help says
    otherwise.

    For an org taxon, TITLE starts a draft org item from the taxon's
    archetype, which your editor opens.  Its summary starts its text.

    For talk, TITLE starts a draft talk at DOMAIN/YYYY/MM/DD/SLUG of the
    talks dataset: an org-beamer source, which your editor opens, and its
    talk.json.  "myweb refresh" updates it from the built PDF.

    For artifact or doc, FILE is copied in, to be served as it is: an
    artifact (eg an HTML page) or a doc (eg a PDF).  Its attributes go in
    the item's TOML file.  Unless options give all of them, your editor
    opens on a skeleton of them, blank where unknown; save and exit to use
    what it holds.
    """
    try:
        taxon, kind = authoring.kind_of(cfg, taxon)
    except errors() as err:
        fail(err)
    given = {"--deadline": deadline, "--message": message, "--title": title_opt,
             "--author": authors, "--audience": audience, "--visibility": visibility, "--access": access,
             "--draft": draft, "--domain": domain}
    if wrong := [o for o, v in given.items() if v and kind not in NEW_ONLY[o]]:
        fail(click.UsageError(f"{', '.join(wrong)} not for {kind if kind != 'bundle' else 'org item'}s"))
    attrs = {"summary": summary, "authors": list(authors), "audience": audience, "visibility": visibility,
             "access": access}
    try:
        if kind == "bundle":
            made = authoring.new(cfg, taxon, title, list(tags), deadline, message, slug, date_opt,
                                 summary=summary or "")
            click.echo(made.bundle.source)
            if deadline and not made.in_agenda:
                click.echo("note: Emacs did not answer, " + agenda.instructions(made.bundle.source), err=True)
            if not no_edit:
                _open(cfg, made.bundle.source)
            return
        if kind == "talk":
            attrs["keywords"] = list(tags)
            talk = authoring.new_talk(cfg, title, domain, slug, date_opt,
                                      {k: v for k, v in attrs.items() if v})
            click.echo(talk)
            if not no_edit:
                _open(cfg, talkworking.source(talk))
            return
        attrs |= {"title": title_opt, "date": date_opt.isoformat() if date_opt else None, "tags": list(tags),
                  "draft": draft}
        attrs = {k: v for k, v in attrs.items() if v not in (None, [], False)}
        click.echo(authoring.new_file(cfg, kind, Path(title), attrs, slug, domain, not no_edit))
    except errors() as err:
        fail(err)


def _choose(found: list[itemediting.Item]) -> itemediting.Item:
    """The one of FOUND the user selects from a list, if more than one."""
    if len(found) == 1:
        return found[0]
    names = max(len(i.name) for i in found)
    for num, item in enumerate(found, 1):
        click.echo(f"{num:>{len(str(len(found)))}}  {item.name:{names}}  {itemediting.title(item)}".rstrip(), err=True)

    def pick(text: str) -> itemediting.Item | None:
        if text.strip().lower() in ("q", ""):
            return None
        if text.strip().isdecimal() and 1 <= int(text) <= len(found):
            return found[int(text) - 1]
        raise click.UsageError(f"give a number from 1 to {len(found)}, or q")

    chosen = click.prompt(f"Item to edit, 1-{len(found)}, or q to abort", default="q", show_default=False,
                          value_proc=pick, err=True)
    if chosen is None:
        raise click.Abort()
    return chosen


@cli.command(no_args_is_help=True)
@click.argument("item", shell_complete=complete_items)
@where_options
@click.option("-w", "--what", shell_complete=complete_what,
              help="What of ITEM to edit: its metadata (the default), its source, or a path or glob relative to "
                   "its directory.")
@click.option("--no-browser", is_flag=True, help="Do not open a browser on the preview of an org item.")
@click.option("-T", "--title")
@click.option("--subtitle", help="Of a talk.")
@click.option("-d", "--date", "date_opt", callback=_date, metavar="YYYY-MM-DD", help="Not of a talk, whose path has it.")
@click.option("--author", "authors", multiple=True, help="An author of a doc or talk, may repeat; replaces them all.")
@click.option("-t", "--tag", "tags", multiple=True, shell_complete=complete_new_tag,
              help="A tag (a talk's keyword), may repeat; replaces them all.")
@summary_option
@click.option("--venue", help="Where a talk was given.")
@click.option("--url", "event_url", help="The web page of a talk's event.")
@access_options
@click.option("--draft/--no-draft", default=None, help='Whether it is a draft.  "myweb publish" does more.')
@commit_option
@pass_config
def edit(cfg: Config, item, taxon, domain, what, no_browser, date_opt, authors, tags, commit, **attrs):
    """Edit ITEM: its metadata, its source or other files.

    Given options for attributes of ITEM (--title to --draft), set those and
    open no editor.  A blank value clears one.  A migrated talk's also go in
    its review, so migrating it again, or "myweb pull", keeps them.

    ITEM is the slug of an item of any taxon (an org item, a talk, an
    artifact or a doc), or the path of one below its taxon's directory or
    the end of that path; any of them may start with the taxon.  It may also
    be a path in the item.  If it is none of these it is a pattern, ignoring
    case: a part of that path, or a glob ('*', '?', '[...]') for all of it or
    for the slug.  -x and -D narrow the search.  If more than one item is
    found, you select one from a list, or abort.

    WHAT is "metadata" (the default), "source", or a path or glob relative to
    the item's directory, eg '*.org' or index.html.  The metadata of a talk,
    an artifact or a doc is its talk.json, artifact.toml or doc.toml, shown
    as TOML with every attribute, and checked when saved.  The source is the
    org source of an org item or talk, an artifact's entry or a doc's file.
    An org item's metadata is in its org source, so that is what is edited.

    The editor is "editor" of the config, else $EDITOR, else $VISUAL.  An
    org item is previewed by a drafts-included hugo server.  If the editor
    is emacsclient, the source opens in the running Emacs and re-exports on
    each save; any other editor is waited for, then the item is exported.
    """
    attrs = {k: v for k, v in attrs.items() if v is not None}
    if date_opt:
        attrs["date"] = date_opt.isoformat()
    # A blank one among them is how to clear them.
    attrs |= {k: [v for v in vals if v.strip()] for k, vals in (("authors", authors), ("tags", tags)) if vals}
    if attrs and what:
        fail(click.UsageError("give --what or attributes to set, not both"))
    what = what or itemediting.METADATA
    try:
        found = _choose(itemediting.search(cfg, item, taxon, domain))
        if attrs or (what == itemediting.METADATA and found.bundle is None):
            where = itemediting.set_fields(cfg, found, attrs) if attrs else itemediting.edit_metadata(cfg, found)
            click.echo("wrote " + ", ".join(where) if where else "unchanged")
            if commit:
                _commit(cfg, [found], f"myweb edit: {found.name}")
            return
        files = itemediting.paths(found, what)
        preview = found.bundle is not None and found.bundle.source in files
        if preview:
            url = server.ensure(cfg) + found.bundle.url_path
    except errors() as err:
        fail(err)
    if preview:
        click.echo(url)
        if not no_browser:
            import subprocess  # here, as it slows each TAB

            subprocess.Popen([cfg.browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        still_open = False
        for path in files:
            live, note = editing.open_live(cfg, path)
            still_open |= live
            if note:
                click.echo(f"note: {note}", err=True)
            if preview and path == found.bundle.source and not live and not note:
                for done in exporting.export(cfg, [found.bundle]):
                    click.echo(f"exported {done.name}")
        if commit and still_open:
            click.echo(f"note: not committed as Emacs has it open, later: myweb commit {found.name}", err=True)
        elif commit:
            _commit(cfg, [found], f"myweb edit: {found.name}")
    except errors() as err:
        fail(err)


@cli.command("list")
@click.argument("patterns", metavar="[PATTERN]...", nargs=-1, shell_complete=complete_items)
@click.option("-a", "--all", "every", is_flag=True, help="List all items.")
@click.option("-x", "--taxon", "taxa", multiple=True, shell_complete=complete_taxon,
              help="Only items of this taxon, singular or plural; may repeat.")
@domain_option
@click.option("-t", "--tag", "tags", multiple=True, shell_complete=complete_tag,
              help="Only items with this tag (a talk's keyword); with all if repeated.")
@click.option("--audience", type=click.Choice(choices.AUDIENCES), help="Only items for this audience.")
@click.option("--visibility", type=click.Choice(choices.VISIBILITIES), help="Only items of this visibility.")
@click.option("--access", shell_complete=complete_access, help="Only items protected in this access realm.")
@click.option("--draft/--no-draft", default=None, help="Only drafts, or none.")
@click.option("--since", callback=_date, metavar="YYYY-MM-DD", help="Only items dated then or later.")
@click.option("--until", callback=_date, metavar="YYYY-MM-DD", help="Only items dated then or earlier.")
@click.option("-s", "--sort", type=click.Choice(choices.SORTS), help="Order by this.  Default name.")
@click.option("-r", "--reverse", is_flag=True, help="Reverse the order.")
@click.option("-l", "--limit", type=click.IntRange(min=1), help="At most this many items (of each group).")
@click.option("-g", "--group", type=click.Choice(choices.GROUPS), help="Under headings by this, with counts.")
@click.option("-c", "--columns", shell_complete=complete_columns,
              help='Columns of the table, comma separated; starting with "+", add to the default.  '
                   f'Any of {", ".join(choices.COLUMNS)}.')
@click.option("-f", "--format", "fmt", type=click.Choice(choices.FORMATS), default="table", show_default=True,
              help="A table, only the names or paths, JSON with every column, or an org list of links.")
@click.option("--version", "versions", is_flag=True, help="Show versions and the state of version.txt stamps, "
                                                          "of the site too if listing all of it.")
@click.option("--stamp", is_flag=True, help="With --version, write the version.txt that are out of date.")
@pass_config
def list_(cfg: Config, patterns, every, sort, reverse, limit, group, columns, fmt, versions, stamp, **wanted):
    """List the items of the taxa, or with no arguments the taxa.

    Give any option, or PATTERNs, to list items: all or those the options
    and any one of the PATTERNs select.  A PATTERN is as for "myweb edit": an
    item's name, a part of it or a glob.

    FLAGS are D for a draft, S for an org item whose export is stale and U
    for an item with files not committed.  "myweb status" lists what is
    still to do.

    The version of an item is git's description of the last commit that
    changed it, with "-dirty" if it has changes not committed.  Org items
    and the site keep theirs in a version.txt.
    """
    given = click.get_current_context()
    if all(given.get_parameter_source(p.name) == click.core.ParameterSource.DEFAULT for p in given.command.params):
        try:
            click.echo("\n".join(listing.overview(cfg)))
        except errors() as err:
            fail(err)
        return
    if stamp and not versions:
        fail(click.UsageError("--stamp goes with --version"))
    if group and fmt == "json":
        fail(click.UsageError("--group is not for JSON"))
    want = listing.Filter(patterns=patterns, **wanted)
    try:
        shown = listing.columns(columns) if columns else list(listing.VERSIONED if versions else listing.DEFAULT)
        rows = listing.arrange(listing.select(cfg, want), sort or "name", reverse, None if group else limit)
        groups = [(f"{head} ({len(mine)})", mine[:limit]) for head, mine in listing.grouped(rows, group)] if group \
            else [("", rows)]
        listing.add_details(cfg, rows, {"table": shown, "json": None}.get(fmt, []), stamp)
        for num, (head, mine) in enumerate(groups):
            if head:
                click.echo(("\n" if num else "") + (f"* {head}" if fmt == "org" else head))
            for line in listing.render(mine, fmt, shown):
                click.echo(line)
        if versions and fmt == "table" and want == listing.Filter() and limit is None:
            found, state = listing.site_version(cfg, stamp)
            click.echo(f"site: {state} {found}")
    except errors() as err:
        fail(err)
    if not rows:
        click.echo("no items", err=True)


@cli.command()
@click.option("-t", "--tag", shell_complete=complete_tag, help="Only items with this tag (a talk's keyword).")
@click.option("-x", "--taxon", "taxa", multiple=True, shell_complete=complete_taxon,
              help="Only items of this taxon (a taxon of the site, talks, artifacts or docs), may repeat.")
@domain_option
@click.option("-a", "--all", "every", is_flag=True, help="All items, not only drafts.")
@click.option("-u", "--uncommitted", is_flag=True, help="Only items with files not committed, drafts or not.")
@pass_config
def status(cfg: Config, tag, taxa, domain, every, uncommitted):
    """List draft items of every taxon with their deadline, size and state.

    FLAGS are D for a draft, S for an org item whose export is stale and U
    for an item with files not committed ("myweb commit" commits them).
    WORDS and FIGS count its org source.  CHANGED is the date of its newest
    file.  ITEM is its name as "myweb edit" and "myweb commit" take it,
    with its visibility if not public.
    """
    try:
        rows = statusing.rows(cfg, list(taxa) or None, tag, drafts_only=not (every or uncommitted), domain=domain)
    except errors() as err:
        fail(err)
    if uncommitted:
        rows = [r for r in rows if r.uncommitted]
    if rows:
        click.echo("\n".join(listing.table(rows, listing.STATUS)))
    if not rows:
        click.echo("no uncommitted items" if uncommitted else "no drafts" if not every else "no items", err=True)


@cli.command()
@click.argument("items", nargs=-1, shell_complete=complete_item)
@click.option("-a", "--all", "every", is_flag=True,
              help="Commit every change of the site and talks datasets, not only of ITEMS.")
@where_options
@click.option("-m", "--message", default="", help="The commit message, default one naming the items.")
@click.option("-n", "--dry-run", is_flag=True, help="Only list the files that would be committed.")
@pass_config
def commit(cfg: Config, items, every, taxon, domain, message, dry_run):
    """Commit the uncommitted files of ITEMS, or with -a, of everything.

    ITEMS are named as for "myweb edit", but not by pattern.  Only the files in their
    directories are committed: one commit in each dataset holding any of
    them, the site's or the talks', with datalad save if it is a dataset.
    "myweb status -u" lists the items with files not committed.
    """
    if bool(items) == every:
        fail(click.UsageError("name ITEMS or give --all, not both" if every else "name ITEMS or give --all"))
    try:
        found = None if every else [itemediting.find(cfg, i, taxon, domain) for i in items]
        plans = committing.plan(cfg, found)
        if not plans:
            click.echo("nothing to commit")
            return
        for p in plans:
            click.echo(f"{p.repo}: {len(p.files)} file{'s' * (len(p.files) != 1)}")
            for f in p.files:
                click.echo(f"  {f.relative_to(p.repo)}")
            if not dry_run:
                click.echo(f"  committed: {committing.commit(p, message)}")
    except errors() as err:
        fail(err)


@cli.command(no_args_is_help=True)
@click.argument("items", nargs=-1, shell_complete=complete_item)
@click.option("-a", "--all", "every", is_flag=True,
              help="Every item, or those of -x and -D, less org items and talks that are up to date.")
@where_options
@click.option("-n", "--dry-run", is_flag=True, help="Only say what would change.")
@commit_option
@pass_config
def refresh(cfg: Config, items, every, taxon, domain, dry_run, commit):
    """Bring what is derived from the files of ITEMS up to date with them.

    An org item is exported by ox-hugo to markdown (builds do that too).  A
    talk's talk.json gets the title of its org source and the pages and such
    of its PDF, so do this once the PDF is rebuilt.  An artifact or doc with
    no title gets the one in its HTML or PDF.  ITEMS are named as for
    "myweb edit", but not by pattern.
    """
    if bool(items) == every:
        fail(click.UsageError("name ITEMS or give --all" + (", not both" if every else "")))
    try:
        if every:
            found = itemediting.items(cfg, taxon and itemediting.canonical(cfg, taxon), domain)
        else:
            found = [itemediting.find(cfg, i, taxon, domain) for i in items]
        done = refreshing.refresh(cfg, found, force=not every, dry_run=dry_run)
        for res in done:
            for line in res.warnings:
                click.echo(f"warning: {res.item.name}: {line}", err=True)
            if res.changed:
                click.echo(f"{res.item.name}: {'would change' if dry_run else 'changed'} {', '.join(res.changed)}")
            elif not every:
                click.echo(f"{res.item.name}: unchanged")
        if commit and not dry_run and (changed := [r.item for r in done if r.changed]):
            _commit(cfg, changed, "")
    except errors() as err:
        fail(err)


@cli.command(no_args_is_help=True)
@click.argument("item", shell_complete=complete_item)
@where_options
@click.option("--from", "src", type=click.Path(exists=True, path_type=Path),
              help="Where it is now, if it moved: a file or directory.")
@commit_option
@pass_config
def pull(cfg: Config, item, taxon, domain, src, commit):
    """Bring in changes made to ITEM where it came from.

    A migrated item (see "myweb migrate") is migrated again from its old
    tree, keeping its review and attributes; for a talk, artifact or doc a
    new group there moves it.  For an artifact or doc made by "myweb create"
    its file is copied again.
    """
    try:
        found = itemediting.find(cfg, item, taxon, domain)
        came, name = importers.pull(cfg, found, src)
        click.echo(f"pulled {came} -> {name}")
        if commit:
            if came.startswith(("/", "~")):
                _commit(cfg, [found], f"myweb pull: {name}")
            else:  # it may have moved, and the state changed
                migration.commit(importers.state(cfg, found.taxon), f"myweb pull: {came} into {name}")
    except errors() as err:
        fail(err)


@cli.command(no_args_is_help=True)
@click.argument("item", shell_complete=complete_org_item)
@where_options
@click.option("--target", "target_name", default="local", show_default=True, shell_complete=complete_target)
@pass_config
def check(cfg: Config, item, taxon, domain, target_name):
    """Export and build ITEM to a check stage, then check it for problems.

    ITEM is an org item, named as for "myweb edit" but not by pattern.
    The report is also saved as .check.txt in the item's bundle.
    """
    try:
        bundle = itemediting.find(cfg, item, taxon, domain, org=True).bundle
        report = checking.check(cfg, bundle, cfg.target(target_name))
    except errors() as err:
        fail(err)
    checking.save(report)
    click.echo(report.text(), nl=False)
    sys.exit(0 if report.ok else 1)


@cli.command(no_args_is_help=True)
@click.argument("items", nargs=-1, shell_complete=complete_org_item)
@click.option("-a", "--all", "every", is_flag=True, help="Every org item, or those of -x and -D.")
@where_options
@click.option("-n", "--dry-run", is_flag=True, help="Only say what would change.")
@click.option("--commit", is_flag=True, help="Save the changed sources with git.")
@pass_config
def ids(cfg: Config, items, every, taxon, domain, dry_run, commit):
    """Give every headline of ITEMS a CUSTOM_ID, a slug of its heading.

    These become the HTML anchors of sections.  Existing ids are kept
    except org's generated "org1234abc" ones, which are replaced.
    "publish" does this itself.  ITEMS are org items, named as for
    "myweb edit" but not by pattern.
    """
    if bool(items) == every:
        fail(click.UsageError("name ITEMS or give --all" + (", not both" if every else "")))
    try:
        if every:
            found = itemediting.items(cfg, taxon and itemediting.canonical(cfg, taxon), domain)
        else:
            found = [itemediting.find(cfg, i, taxon, domain, org=True) for i in items]
        changed = []
        for bundle in (i.bundle for i in found if i.bundle):
            made = authoring.ensure_ids(bundle, dry_run=dry_run)
            for title, ident in made:
                click.echo(f"{bundle.name}: #{ident}  {title}")
            if made:
                changed.append(bundle.source)
        if commit and changed and not dry_run:
            vcs.save(cfg.site, "headline CUSTOM_IDs", changed)
    except errors() as err:
        fail(err)


@cli.command(no_args_is_help=True)
@click.argument("item", shell_complete=complete_item)
@where_options
@click.option("--target", "targets", multiple=True, shell_complete=complete_target,
              help="Deploy to this target, may repeat.  Default from config.")
@click.option("--no-commit", is_flag=True, help="Do not save, stamp or tag.")
@click.option("--no-deploy", is_flag=True, help="Do not build and deploy.")
@pass_config
def publish(cfg: Config, item, taxon, domain, targets, no_commit, no_deploy):
    """Make ITEM no longer a draft, commit it, then build and deploy.

    ITEM, named as for "myweb edit" but not by pattern, may be of any taxon.
    An org item is also exported, its headlines given ids, and its version
    stamped and, if its taxon says so, tagged.  A talk is first refreshed and
    must have its PDF, an artifact or a doc its file.
    """
    try:
        found = itemediting.find(cfg, item, taxon, domain)
        done = authoring.publish(cfg, found, list(targets), not no_commit, not no_deploy)
    except errors() as err:
        fail(err)
    click.echo(f"published {found.name}")
    if done.tag:
        click.echo(f"tagged {done.tag}")
    for result in done.results:
        click.echo(f"deployed {result.target.name}: {', '.join(result.synced) or result.stage}")


def _report(result: deploy.Result, quiet: bool) -> None:
    for line in result.warnings:
        click.echo(f"warning: {line}", err=True)
    if quiet:
        return
    for bundle in result.exported:
        click.echo(f"exported {bundle.name}")
    for bundle, why in result.plan.excluded:
        click.echo(f"excluded {bundle.name}: {why}")
    for bundle, vis in result.plan.hidden:
        click.echo(f"{vis} {bundle.name}")
    for talk, why in result.plan.talks_excluded:
        click.echo(f"excluded {talk.name}: {why}")
    for line in result.log.splitlines():
        if line.startswith(("WARN", "ERROR")):
            click.echo(line, err=True)
    click.echo(f"built {result.target.name}: {len(result.plan.included)} items "
               f"and {len(result.plan.talks)} talks to {result.stage}")


@cli.command()
@click.argument("target_name", default="local", shell_complete=complete_target)
@click.option("--drafts", is_flag=True, help="Include drafts.")
@click.option("--no-export", is_flag=True, help="Do not export stale ox-hugo items first.")
@click.option("-q", "--quiet", is_flag=True)
@pass_config
def build(cfg: Config, target_name, drafts, no_export, quiet):
    """Build TARGET (default local) to its stage and check it, deploying nothing."""
    try:
        result = deploy.build(cfg, cfg.target(target_name), drafts=drafts, do_export=not no_export)
    except errors() as err:
        fail(err)
    _report(result, quiet)


@cli.command("deploy", no_args_is_help=True)
@click.argument("target_names", nargs=-1, shell_complete=complete_target)
@click.option("-a", "--all", "every", is_flag=True, help="Deploy the configured publish_targets.")
@click.option("--dest", type=click.Path(file_okay=False, path_type=Path), help="Local directory instead of the target's dest.")
@click.option("--rsync", "remote", help="rsync destination (host:path) instead of the target's.")
@click.option("--drafts", is_flag=True, help="Include drafts.")
@click.option("--no-export", is_flag=True, help="Do not export stale ox-hugo items first.")
@click.option("-q", "--quiet", is_flag=True)
@pass_config
def deploy_(cfg: Config, target_names, every, dest, remote, drafts, no_export, quiet):
    """Build each TARGET and deploy it by its configured methods.

    A target deploys by each of its settings, in order: "dest", a local
    directory; "rsync", a host:path receiving dest (else the build); "git",
    a repository URL whose "branch" receives the build as a new commit.
    """
    names = list(target_names) or (cfg.publish_targets if every else [])
    if not names:
        fail("name a TARGET or give --all")
    try:
        targets = [cfg.target(n) for n in names]
        for target in targets:
            result = deploy.build(cfg, target, drafts=drafts, do_export=not no_export)
            _report(result, quiet)
            deploy.ship(cfg, result, dest, remote)
            for where in result.synced:
                click.echo(f"deployed {target.name} to {where}")
    except errors() as err:
        fail(err)


@cli.command(context_settings={"ignore_unknown_options": True}, no_args_is_help=True)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@pass_config
def search(cfg: Config, args):
    """Search the site source, passing ARGS to the configured search command."""
    import subprocess

    sys.exit(subprocess.call([*cfg.search, *args]))


def _sync_report(peer: syncing.Peer, res: syncing.Result, quiet: bool) -> None:
    where = res.dataset or "peer"
    bits = []
    if res.saved:
        bits.append("saved")
    if res.pulled:
        bits.append(f"merged {res.pulled} commit{'s' * (res.pulled != 1)}")
    bits += res.notes
    if res.conflicts:
        what = ", ".join(res.conflicts)
        bits.append(f"conflicts in {what}, " + ("resolved by taking a side" if res.resolved else "merge undone"))
    if res.ok and not bits:
        bits.append("up to date")
    line = f"  {where:<12} {'; '.join(bits)}"
    if res.error:
        click.secho(f"{line}{'; ' if bits else ''}FAILED {res.error}", fg="red", err=True)
    elif res.conflicts and not res.resolved:
        click.secho(line, fg="red", err=True)
        pad = " " * 15
        for c in res.details:
            click.secho(f"{pad}{c.path}: {c.what}", fg="red", err=True)
            for how in c.fix:
                click.echo(f"{pad}  to fix: {how}", err=True)
        for how in res.fix:
            click.echo(f"{pad}to fix: {how}", err=True)
    elif not quiet or res.saved or res.pulled:
        click.echo(line)
    for warning in res.warnings:
        click.secho(f"  {where:<12} warning: {warning}", fg="yellow", err=True)


@cli.command("sync")
@click.argument("peers", nargs=-1, shell_complete=complete_peer)
@click.option("--content/--no-content", default=None, help="Exchange annexed file content, not only history.  Default yes.")
@click.option("--dataset", "datasets", multiple=True, shell_complete=complete_dataset,
              help='Only this dataset, eg talks, "." for the top; may repeat.')
@click.option("--pull", "pull_only", is_flag=True, help="Only take in what the peers have.")
@click.option("--push", "push_only", is_flag=True, help="Only send what we have.")
@click.option("--commit/--no-commit", default=None, help="First commit local changes.  Default yes.")
@click.option("--on-conflict", type=click.Choice(choices.CONFLICT_POLICIES),
              help="For a merge that conflicts: abort it (default), or take our side or theirs.")
@click.option("--clone", is_flag=True, help="First make the datasets we lack from the peer's.")
@click.option("-n", "--dry-run", is_flag=True, help="Only say what would be done.")
@click.option("-q", "--quiet", is_flag=True, help="Say only what changed or failed.")
@pass_config
def sync_(cfg: Config, peers, content, datasets, pull_only, push_only, commit, on_conflict, clone, dry_run, quiet):
    """Sync the ~/keep datasets with PEERS, in both directions.

    A PEER is the name of a [sync.peer.<name>] of the configuration, or a
    git URL of its copy of ~/keep, eg haiku:keep, as a one-off.  With none,
    sync with every configured peer.  Each dataset, subdatasets first, has
    its changes committed, then git-annex merges the peer's history into ours,
    sends ours to its synced/<branch> branch, which it merges when it syncs
    in turn, and copies annexed content missing at either end.  A merge
    that conflicts is undone and reported unless --on-conflict says
    otherwise.  On a host without ~/keep, "myweb sync --clone haiku:keep".
    """
    try:
        st = syncing.settings(cfg)
        chosen = syncing.choose_peers(st, list(peers))
        opts = syncing.Options(
            content=content, save=commit, on_conflict=on_conflict, datasets=list(datasets), clone=clone,
            direction="pull" if pull_only and not push_only else "push" if push_only and not pull_only else "both",
            dry_run=dry_run,
        )
        failed = 0
        shown = None
        with syncing.lock():
            for peer, res in syncing.sync(st, chosen, opts):
                if peer is not shown:
                    click.echo(f"{peer.name} ({peer.url})")
                    shown = peer
                _sync_report(peer, res, quiet)
                failed += not res.ok
    except errors() as err:
        fail(err)
    if failed:
        fail(f"{failed} of the syncs failed")
    if clone and not dry_run and not cfg.sync.get("peer"):
        click.echo("note: to sync again add the peer to ~/.config/myweb/config.toml:\n"
                   + "".join(f'  [sync.peer.{p.name}]\n  url = "{p.url}"\n' for p in chosen))


def _install_sync(method, when, dry_run, force, unitdir, cfg: Config) -> None:
    try:
        if method == "git":
            raise ConfigError("sync runs by systemd or cron, not git hooks")
        if method == "cron":
            line = installing.sync_cron_line(when or "17 3 * * *")
            if dry_run:
                click.echo(line)
            else:
                installing.install_cron(line, installing.SYNC)
                click.echo(f"installed in crontab: {line}")
            return
        units = installing.sync_systemd(cfg, when or "*-*-* 03:00", unitdir)
        if dry_run:
            for unit in units:
                click.echo(f"### {unit.path}\n{unit.text}")
            return
        for path in installing.write(units, force=force):
            click.echo(f"wrote {path}")
        click.echo("enable with: systemctl --user daemon-reload && systemctl --user enable --now myweb-sync.timer")
    except errors() as err:
        fail(err)
    except OSError as err:
        fail(f"{err} (use --dry-run to see what to install)")


@cli.command(no_args_is_help=True)
@click.argument("method", type=click.Choice(["systemd", "cron", "git"]))
@click.option("--target", "target_name", default="local", show_default=True, shell_complete=complete_target)
@click.option("--sync", "for_sync", is_flag=True, help="Install the sync with peers, instead of a deploy, by systemd or cron.")
@click.option("--when", help="systemd OnCalendar or cron schedule.  Default hourly, nightly for --sync.")
@click.option("-n", "--dry-run", is_flag=True, help="Only print what would be installed.")
@click.option("--force", is_flag=True, help="Overwrite files not made by myweb.")
@click.option("--unitdir", type=click.Path(file_okay=False, path_type=Path), default=Path("~/.config/systemd/user").expanduser(), show_default=True)
@pass_config
def install(cfg: Config, method, target_name, for_sync, when, dry_run, force, unitdir):
    """Arrange for "myweb deploy TARGET" to run by systemd, cron or git hook.

    systemd: a user service, a timer and a path unit that fires when the
    site's branch moves.  cron: a crontab line.  git: post-commit,
    post-merge and post-receive hooks in the site repository.

    With --sync, "myweb sync" is what runs, nightly by default, as a
    systemd timer or in the crontab.
    """
    if for_sync:
        _install_sync(method, when, dry_run, force, unitdir, cfg)
        return
    try:
        cfg.target(target_name)
        if method == "cron":
            line = installing.cron_line(target_name, when or "@hourly")
            if dry_run:
                click.echo(line)
            else:
                installing.install_cron(line, target_name)
                click.echo(f"installed in crontab: {line}")
            return
        if method == "systemd":
            units = installing.systemd(cfg, target_name, when or "hourly", unitdir)
        else:
            units = installing.git_hooks(cfg, target_name)
        if dry_run:
            for unit in units:
                click.echo(f"### {unit.path}\n{unit.text}")
            return
        for path in installing.write(units, force=force):
            click.echo(f"wrote {path}")
        if method == "systemd":
            name = f"myweb-deploy-{target_name}"
            click.echo(f"enable with: systemctl --user daemon-reload && "
                       f"systemctl --user enable --now {name}.timer {name}.path")
    except errors() as err:
        fail(err)
    except OSError as err:
        fail(f"{err} (use --dry-run to see what to install)")


@cli.group(no_args_is_help=True)
def migrate():
    """Migrate items from old trees of files into the taxa.

    An old tree is only read.  "scan" finds candidates in it, eg talks, and
    writes a digest of each needing a review.  A review, reviews/<id>.json
    beside the digests, is written by reading the digest ("fields" says
    what it holds).  "run" copies the reviewed candidates to their taxon with
    their metadata, "resolve" decides on those with problems.  Every command
    but "fields" and "todo" rewrites the taxon's report, MIGRATION.org.
    "myweb pull" brings in later changes to a migrated item.

    Each works on the taxa given by -x, else on every one with an old tree:
    its migrate_from in the configuration, or where it was scanned before.
    The state is in migration/ of the talks dataset and in
    migration/<taxon>/ of the site for the others.
    """


taxa_option = click.option("-x", "--taxon", "taxa", multiple=True, shell_complete=complete_taxon,
                           help="The taxon migrated to, singular or plural; may repeat.  Default all with an old tree.")
migrate_commit_option = click.option("--commit", is_flag=True, help="Then commit the items and the state.")


def _states(cfg: Config, taxa) -> list[migration.State]:
    """The states of migrating to TAXA, as given, else to all with an old tree."""
    sts = importers.states(cfg, [itemediting.canonical(cfg, t) for t in taxa], itemediting.taxa(cfg))
    if not sts:
        raise ConfigError("no taxon has an old tree; give -x TAXON")
    return sts


@migrate.command("scan")
@taxa_option
@click.option("--from", "src", type=click.Path(exists=True, file_okay=False, path_type=Path),
              help="The old tree, remembered for the other commands.  Default the taxon's migrate_from.")
@pass_config
def migrate_scan(cfg: Config, taxa, src):
    """Find new and changed candidates, write digests of those needing review."""
    if src and len(taxa) != 1:
        fail(click.UsageError("--from needs one -x TAXON"))
    try:
        for st in _states(cfg, taxa):
            root = importers.old_tree(cfg, st, src)
            migration.open_inventory(st)
            inv, new, changed = migration.update(st, root)
            todo = migration.needs_review(st, inv)
            migration.write_digests(st, root, inv, todo)
            migration.write_report(st, inv)
            click.echo(f"{st.kind.taxon}: {len(inv['items'])} candidates, {len(new)} new, {len(changed)} changed, "
                       f"{len(todo)} need review (digests in {st.dir / 'digests'})")
    except errors() as err:
        fail(err)


@migrate.command("todo")
@taxa_option
@click.option("--paths", is_flag=True, help="Print digest paths instead of ids.")
@pass_config
def migrate_todo(cfg: Config, taxa, paths):
    """List candidates needing a review."""
    try:
        for st in _states(cfg, taxa):
            for cid in migration.needs_review(st, migration.open_inventory(st)):
                click.echo(st.digest_path(cid) if paths else cid)
    except errors() as err:
        fail(err)


@migrate.command("fields", no_args_is_help=True)
@click.option("-x", "--taxon", required=True, shell_complete=complete_taxon,
              help="The taxon migrated to, singular or plural.")
@pass_config
def migrate_fields(cfg: Config, taxon):
    """Describe the fields of a review."""
    try:
        kind = importers.kind_of(cfg, itemediting.canonical(cfg, taxon))
    except errors() as err:
        fail(err)
    import json

    click.echo(json.dumps(kind.review_fields, indent=1))


@migrate.command("run")
@click.argument("ids", nargs=-1, shell_complete=complete_ready)
@taxa_option
@click.option("--redo", is_flag=True, help="Migrate again those already migrated.")
@click.option("-n", "--dry-run", is_flag=True, help="Only say what would be migrated.")
@migrate_commit_option
@pass_config
def migrate_run(cfg: Config, ids, taxa, redo, dry_run, commit):
    """Copy reviewed candidates (IDS, default all) to their taxon."""
    try:
        for st, mine in importers.split_ids(_states(cfg, taxa), list(ids)):
            root = importers.old_tree(cfg, st)
            inv = migration.open_inventory(st)
            done = migration.migrate(st, root, inv, mine or None, redo=redo, dry_run=dry_run)
            if not dry_run:
                migration.write_report(st, inv)
            counts: dict[str, int] = {}
            for cid, status, dest in done:
                counts[status] = counts.get(status, 0) + 1
                if status in ("migrated", "would migrate") and dest and (ids or redo or dry_run):
                    click.echo(f"{status} {cid} -> {st.kind.taxon}/{dest}")
            click.echo(f"{st.kind.taxon}: " + (", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "nothing"))
            if commit and not dry_run:
                migration.commit(st, f"{st.kind.taxon}: migrate from " + str(root).replace(str(Path.home()), "~"))
    except errors() as err:
        fail(err)


@migrate.command("resolve", no_args_is_help=True)
@click.argument("ids", nargs=-1, required=True, shell_complete=complete_candidate)
@taxa_option
@click.option("--accept", "action", flag_value="accept", help="Migrate despite the problems.")
@click.option("--reject", "action", flag_value="reject", help="Never migrate.")
@click.option("--material", "action", flag_value="material", help="Not an item, but copy it with those beside it.")
@click.option("--clear", "action", flag_value="clear", help="Forget an earlier decision.")
@click.option("-m", "--message", default="", help="Why, kept in the review.")
@click.option("-d", "--date", "date_", default="", metavar="YYYY-MM-DD", help="Date to use.")
@click.option("--slug", default="", help="The item's directory name to use.")
@click.option("--remove", is_flag=True, help="With --reject or --material, remove an item already migrated.")
@click.option("--access", "realm", default="", shell_complete=complete_access,
              help="Protect it in this access realm.")
@click.option("--run/--no-run", default=True, show_default=True, help="Migrate what this makes ready.")
@pass_config
def migrate_resolve(cfg: Config, ids, taxa, action, message, date_, slug, remove, realm, run):
    """Decide on candidates listed in MIGRATION.org: IDS are their ~id~s."""
    if not action and not (date_ or slug or realm):
        fail(ConfigError("give --accept, --reject, --material, --clear, --date, --slug or --access"))
    try:
        for st, mine in importers.split_ids(_states(cfg, taxa), list(ids)):
            inv = migration.open_inventory(st)
            for cid in mine:
                migration.resolve(st, inv, cid, action, note=message, date_=date_, topic=slug, remove=remove, realm=realm)
            st.save(inv)
            if run:
                for cid, status, dest in migration.migrate(st, importers.old_tree(cfg, st), inv, mine):
                    click.echo(f"{cid}: {status}" + (f" -> {st.kind.taxon}/{dest}" if dest else ""))
            migration.write_report(st, inv)
    except errors() as err:
        fail(err)


@migrate.command("report")
@taxa_option
@pass_config
def migrate_report(cfg: Config, taxa):
    """Rewrite MIGRATION.org."""
    try:
        for st in _states(cfg, taxa):
            click.echo(migration.write_report(st, migration.open_inventory(st)))
    except errors() as err:
        fail(err)


def main() -> None:
    cli()
