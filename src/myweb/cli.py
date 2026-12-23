"""Command line entry point.

Argument parsing, output and exit only.  The work is in the other modules.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import click

from . import (
    __version__,
    agenda,
    artifacts as artifacting,
    authoring,
    check as checking,
    commit as committing,
    deploy,
    editor as editing,
    fileitems,
    export as exporting,
    hugo,
    itemedit as itemediting,
    server,
    setup as setting,
    site as sites,
    siteindex,
    status as statusing,
    sync as syncing,
    talkpages,
    talks as talking,
    talkwork as talkworking,
    vcs,
    version as versioning,
)
from .config import Config, ConfigError, load, xdg_dir

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"], "max_content_width": 96}
ERRORS = (
    ConfigError,
    exporting.ExportError,
    hugo.HugoError,
    deploy.DeployError,
    siteindex.SearchError,
    talking.TalksError,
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
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="User configuration file instead of ~/.config/myweb/config.toml.",
)
@click.option(
    "-s", "--site",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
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
    try:
        # Syncing may be about to fetch the site, so does not need it.
        ctx.obj = load(config_path, site, need_site=ctx.invoked_subcommand != "sync")
    except ConfigError as err:
        fail(err)


def _date(ctx, param, value):
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise click.BadParameter("give a date as YYYY-MM-DD") from None


FILE_KINDS = tuple(authoring.FILE_KINDS)
#: The kinds of item each option of "myweb new" is for, if not all.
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
@click.argument("taxon")
@click.argument("title", metavar="TITLE|FILE")
@click.option("-t", "--tag", "tags", multiple=True,
              help="A tag (a talk's keyword), listed in the tags taxonomy; may repeat.")
@click.option("--slug",
              help="The item's directory name, its last path part, instead of one made from the title "
                   "or file name.")
@click.option("-D", "--domain", default="",
              help="Put the item in this top directory of the taxon, whose settings ([<taxon>.group.<domain>] "
                   "of myweb.toml) are its defaults.  Needed by a talk, optional for an artifact or doc.")
@click.option("--date", "date_opt", callback=_date, metavar="YYYY-MM-DD",
              help="The item's date, default today.  A talk's date is also in its path.")
@click.option("--title", "title_opt", help="The title of a FILE, which the editor otherwise asks for.")
@click.option("--summary", help="A sentence or two for listings and search.  It starts the text of an org item.")
@click.option("--author", "authors", multiple=True,
              help="An author of a doc or talk, may repeat.  A talk's default is from its setupfile.")
@click.option("--audience", type=click.Choice(fileitems.AUDIENCES),
              help="Which targets get the item: those for work, personal or both.")
@click.option("--visibility", type=click.Choice(fileitems.VISIBILITIES),
              help="Whether the item is listed (public), only reachable by its URL (unlisted) "
                   "or behind a password (protected).")
@click.option("--access", help="The access realm of a protected item: one of the realms of the targets that get it.")
@click.option("--draft", is_flag=True, help="Mark a FILE draft, out of builds without --drafts.")
@click.option("-d", "--deadline", callback=_date, metavar="YYYY-MM-DD",
              help="Add a TODO with this deadline to an org item and put it in org-agenda.")
@click.option("-m", "--message", default="", help="Initial body text of an org item, eg a whole note.")
@click.option("--no-edit", is_flag=True,
              help="Do not open your editor: on a FILE's attributes, or on the source of a talk or org item.")
@pass_config
def new(cfg: Config, taxon, title, tags, slug, domain, date_opt, title_opt, summary, authors,
        audience, visibility, access, draft, deadline, message, no_edit):
    """Create a new item of TAXON from TITLE or FILE.

    TAXON is a taxon of the site (posts, notes, ...), talks, artifacts or
    docs, in the singular or plural.  An item goes in the taxon's directory as
    [DOMAIN/]SLUG, the slug made from the title or file name unless --slug
    gives it.  Options are for every kind of item unless their help says
    otherwise.

    For an org taxon, TITLE starts a draft org item from the taxon's
    archetype, which your editor opens.

    For talk, TITLE starts a draft talk at DOMAIN/YYYY/MM/DD/SLUG of the
    talks dataset: an org-beamer source, which your editor opens, and its
    talk.json.  "myweb talks refresh" updates it from the built PDF.

    For artifact or doc, FILE is copied in, to be served as it is: an
    artifact (eg an HTML page) or a doc (eg a PDF).  Its attributes go in
    the item's TOML file.  Unless options give all of them, your editor
    opens on a skeleton of them, blank where unknown; save and exit to use
    what it holds.
    """
    try:
        taxon, kind = authoring.kind_of(cfg, taxon)
    except ERRORS as err:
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
    except ERRORS as err:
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
@click.argument("item")
@click.option("-t", "--taxon", help="Look only in this taxon, singular or plural.")
@click.option("-D", "--domain", default=None,
              help="Look only in this domain, the top directory of a talk or of a nested artifact or doc.")
@click.option("-w", "--what", default=itemediting.METADATA, show_default=True,
              help="What of ITEM to edit: its metadata, its source, or a path or glob relative to its "
                   "directory.")
@click.option("--no-browser", is_flag=True, help="Do not open a browser on the preview of an org item.")
@pass_config
def edit(cfg: Config, item, taxon, domain, what, no_browser):
    """Edit ITEM: its metadata, its source or other files.

    ITEM is the slug of an item of any taxon (an org item, a talk, an
    artifact or a doc), or the path of one below its taxon's directory or
    the end of that path; any of them may start with the taxon.  It may also
    be a path in the item.  If it is none of these it is a pattern, ignoring
    case: a part of that path, or a glob ('*', '?', '[...]') for all of it or
    for the slug.  -t and -D narrow the search.  If more than one item is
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
    try:
        found = _choose(itemediting.search(cfg, item, taxon, domain))
        if what == itemediting.METADATA and found.bundle is None:
            where = itemediting.edit_metadata(cfg, found)
            click.echo("wrote " + ", ".join(where) if where else "unchanged")
            return
        files = itemediting.paths(found, what)
        preview = found.bundle is not None and found.bundle.source in files
        if preview:
            url = server.ensure(cfg) + found.bundle.url_path
    except ERRORS as err:
        fail(err)
    if preview:
        click.echo(url)
        if not no_browser:
            subprocess.Popen([cfg.browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for path in files:
            live, note = editing.open_live(cfg, path)
            if note:
                click.echo(f"note: {note}", err=True)
            if preview and path == found.bundle.source and not live and not note:
                for done in exporting.export(cfg, [found.bundle]):
                    click.echo(f"exported {done.name}")
    except ERRORS as err:
        fail(err)


STATUS_COLUMNS = ("FLAGS", "DEADLINE", "TODO", "WORDS", "FIGS", "CHANGED", "AUDIENCE", "ITEM", "TITLE")
STATUS_FORMAT = "{:5} {:10} {:5} {:>6} {:>4} {:10} {:8} {:{width}}  {}"


@cli.command()
@click.option("-t", "--tag", help="Only items with this tag (a talk's keyword).")
@click.option("-x", "--taxon", "taxa", multiple=True,
              help="Only items of this taxon (a taxon of the site, talks, artifacts or docs), may repeat.")
@click.option("-a", "--all", "every", is_flag=True, help="All items, not only drafts.")
@click.option("-u", "--uncommitted", is_flag=True, help="Only items with files not committed, drafts or not.")
@pass_config
def status(cfg: Config, tag, taxa, every, uncommitted):
    """List draft items of every taxon with their deadline, size and state.

    FLAGS are D for a draft, S for an org item whose export is stale and U
    for an item with files not committed ("myweb commit" commits them).
    WORDS and FIGS count its org source.  CHANGED is the date of its newest
    file.  ITEM is its name as "myweb edit" and "myweb commit" take it,
    with its visibility if not public.
    """
    try:
        rows = statusing.rows(cfg, list(taxa) or None, tag, drafts_only=not (every or uncommitted))
    except ERRORS as err:
        fail(err)
    if uncommitted:
        rows = [r for r in rows if r.uncommitted]
    names = [r.name + ("" if r.visibility == "public" else f" [{r.visibility}]") for r in rows]
    width = max(map(len, names), default=0)
    if rows:
        click.echo(STATUS_FORMAT.format(*STATUS_COLUMNS, width=width))
    for r, name in zip(rows, names):
        flags = ("D" if r.draft else "-") + ("S" if r.stale else "-") + ("U" if r.uncommitted else "-")
        due = r.deadline.isoformat() if r.deadline else "-"
        click.echo(STATUS_FORMAT.format(flags, due, r.todo or "-", r.words, r.figures, f"{r.modified:%Y-%m-%d}",
                                        r.audience, name, r.title, width=width))
    if not rows:
        click.echo("no uncommitted items" if uncommitted else "no drafts" if not every else "no items", err=True)


@cli.command()
@click.argument("items", nargs=-1)
@click.option("-a", "--all", "every", is_flag=True,
              help="Commit every change of the site and talks datasets, not only of ITEMS.")
@click.option("-t", "--taxon", help="Look for ITEMS only in this taxon.")
@click.option("-D", "--domain", default=None, help="Look for ITEMS only in this domain.")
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
    except ERRORS as err:
        fail(err)


@cli.command()
@click.argument("items", nargs=-1)
@click.option("-f", "--force", is_flag=True, help="Export even if index.md is newer than the org.")
@pass_config
def export(cfg: Config, items, force):
    """Export ox-hugo ITEMS (default all stale) from org to markdown."""
    try:
        todo = [sites.find(cfg, i) for i in items] if items else sites.bundles(cfg)
        done = exporting.export(cfg, todo, force=force or bool(items))
    except ERRORS as err:
        fail(err)
    for bundle in done:
        click.echo(f"exported {bundle.name}")


@cli.command(no_args_is_help=True)
@click.argument("item")
@click.option("-T", "--target", "target_name", default="local", show_default=True)
@pass_config
def check(cfg: Config, item, target_name):
    """Export and build ITEM to a check stage, then check it for problems.

    The report is also saved as .check.txt in the item's bundle.
    """
    try:
        bundle = sites.find(cfg, item)
        report = checking.check(cfg, bundle, cfg.target(target_name))
    except ERRORS as err:
        fail(err)
    checking.save(report)
    click.echo(report.text(), nl=False)
    sys.exit(0 if report.ok else 1)


@cli.command(no_args_is_help=True)
@click.argument("items", nargs=-1)
@click.option("-a", "--all", "every", is_flag=True, help="All items.")
@click.option("-n", "--dry-run", is_flag=True, help="Only say what would change.")
@click.option("--commit", is_flag=True, help="Save the changed sources with git.")
@pass_config
def ids(cfg: Config, items, every, dry_run, commit):
    """Give every headline of ITEMS a CUSTOM_ID, a slug of its heading.

    These become the HTML anchors of sections.  Existing ids are kept
    except org's generated "org1234abc" ones, which are replaced.
    "publish" does this itself.
    """
    try:
        todo = sites.bundles(cfg) if every else [sites.find(cfg, i) for i in items]
        changed = []
        for bundle in todo:
            made = authoring.ensure_ids(bundle, dry_run=dry_run)
            for title, ident in made:
                click.echo(f"{bundle.name}: #{ident}  {title}")
            if made:
                changed.append(bundle.source)
        if commit and changed and not dry_run:
            vcs.save(cfg.site, "headline CUSTOM_IDs", changed)
    except ERRORS as err:
        fail(err)


@cli.command(no_args_is_help=True)
@click.argument("item")
@click.option("-T", "--target", "targets", multiple=True, help="Deploy to this target, may repeat.  Default from config.")
@click.option("--no-commit", is_flag=True, help="Do not save, stamp or tag.")
@click.option("--no-deploy", is_flag=True, help="Do not build and deploy.")
@pass_config
def publish(cfg: Config, item, targets, no_commit, no_deploy):
    """Make ITEM no longer a draft, record it, then build and deploy."""
    try:
        bundle = sites.find(cfg, item)
        done = authoring.publish(cfg, bundle, list(targets), not no_commit, not no_deploy)
    except ERRORS as err:
        fail(err)
    click.echo(f"published {bundle.name}")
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
@click.argument("target_name", default="local")
@click.option("--drafts", is_flag=True, help="Include drafts.")
@click.option("--no-export", is_flag=True, help="Do not export stale ox-hugo items first.")
@click.option("-q", "--quiet", is_flag=True)
@pass_config
def build(cfg: Config, target_name, drafts, no_export, quiet):
    """Build TARGET (default local) to its stage and check it, deploying nothing."""
    try:
        result = deploy.build(cfg, cfg.target(target_name), drafts=drafts, do_export=not no_export)
    except ERRORS as err:
        fail(err)
    _report(result, quiet)


@cli.command("deploy", no_args_is_help=True)
@click.argument("target_names", nargs=-1)
@click.option("-a", "--all", "every", is_flag=True, help="Deploy the configured publish_targets.")
@click.option("-d", "--dest", type=click.Path(file_okay=False, path_type=Path), help="Local directory instead of the target's dest.")
@click.option("-r", "--rsync", "remote", help="rsync destination (host:path) instead of the target's.")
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
    except ERRORS as err:
        fail(err)


@cli.command()
@click.argument("items", nargs=-1)
@click.option("-u", "--update", is_flag=True, help="Write version.txt files that are out of date.")
@pass_config
def version(cfg: Config, items, update):
    """Show (or update) the version stamps of ITEMS and of the site."""
    try:
        todo = [sites.find(cfg, i) for i in items] if items else sites.bundles(cfg)
        paths = [b.path for b in todo] + ([] if items else [cfg.site])
        for path in paths:
            st = versioning.stamp(cfg.site, path, write=update)
            name = path.relative_to(cfg.site) if path != cfg.site else "(site)"
            first = st.new.split("\n", 1)[0] or "(uncommitted)"
            mark = ("updated" if update else "stale") if st.changed else "ok"
            click.echo(f"{mark:7} {first:30} {name}")
    except ERRORS as err:
        fail(err)


@cli.command(context_settings={"ignore_unknown_options": True}, no_args_is_help=True)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@pass_config
def search(cfg: Config, args):
    """Search the site source, passing ARGS to the configured search command."""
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
@click.argument("peers", nargs=-1)
@click.option("--content/--no-content", default=None, help="Exchange annexed file content, not only history.  Default yes.")
@click.option("-d", "--dataset", "datasets", multiple=True, help='Only this dataset, eg talks, "." for the top; may repeat.')
@click.option("--pull", "pull_only", is_flag=True, help="Only take in what the peers have.")
@click.option("--push", "push_only", is_flag=True, help="Only send what we have.")
@click.option("--save/--no-save", default=None, help="First save local changes.  Default yes.")
@click.option("--on-conflict", type=click.Choice(syncing.CONFLICT_POLICIES),
              help="For a merge that conflicts: abort it (default), or take our side or theirs.")
@click.option("--clone", is_flag=True, help="First make the datasets we lack from the peer's.")
@click.option("-n", "--dry-run", is_flag=True, help="Only say what would be done.")
@click.option("-q", "--quiet", is_flag=True, help="Say only what changed or failed.")
@pass_config
def sync_(cfg: Config, peers, content, datasets, pull_only, push_only, save, on_conflict, clone, dry_run, quiet):
    """Sync the ~/keep datasets with PEERS, in both directions.

    A PEER is the name of a [sync.peer.<name>] of the configuration, or a
    git URL of its copy of ~/keep, eg haiku:keep, as a one-off.  With none,
    sync with every configured peer.  Each dataset, subdatasets first, has
    its changes saved, then git-annex merges the peer's history into ours,
    sends ours to its synced/<branch> branch, which it merges when it syncs
    in turn, and copies annexed content missing at either end.  A merge
    that conflicts is undone and reported unless --on-conflict says
    otherwise.  On a host without ~/keep, "myweb sync --clone haiku:keep".
    """
    try:
        st = syncing.settings(cfg)
        chosen = syncing.choose_peers(st, list(peers))
        opts = syncing.Options(
            content=content, save=save, on_conflict=on_conflict, datasets=list(datasets), clone=clone,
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
    except ERRORS as err:
        fail(err)
    if failed:
        fail(f"{failed} of the syncs failed")
    if clone and not dry_run and not cfg.sync.get("peer"):
        click.echo("note: to sync again add the peer to ~/.config/myweb/config.toml:\n"
                   + "".join(f'  [sync.peer.{p.name}]\n  url = "{p.url}"\n' for p in chosen))


def _setup_sync(method, when, just_print, force, unitdir, cfg: Config) -> None:
    try:
        if method == "git":
            raise ConfigError("sync runs by systemd or cron, not git hooks")
        if method == "cron":
            line = setting.sync_cron_line(when or "17 3 * * *")
            if just_print:
                click.echo(line)
            else:
                setting.install_cron(line, setting.SYNC)
                click.echo(f"installed in crontab: {line}")
            return
        units = setting.sync_systemd(cfg, when or "*-*-* 03:00", unitdir)
        if just_print:
            for unit in units:
                click.echo(f"### {unit.path}\n{unit.text}")
            return
        for path in setting.write(units, force=force):
            click.echo(f"wrote {path}")
        click.echo("enable with: systemctl --user daemon-reload && systemctl --user enable --now myweb-sync.timer")
    except ERRORS as err:
        fail(err)
    except OSError as err:
        fail(f"{err} (use --print to see what to install)")


@cli.command(no_args_is_help=True)
@click.argument("method", type=click.Choice(["systemd", "cron", "git"]))
@click.option("-T", "--target", "target_name", default="local", show_default=True)
@click.option("--sync", "for_sync", is_flag=True, help="Set up the sync with peers, instead of a deploy, by systemd or cron.")
@click.option("-w", "--when", help="systemd OnCalendar or cron schedule.  Default hourly, nightly for --sync.")
@click.option("-p", "--print", "just_print", is_flag=True, help="Print what would be installed.")
@click.option("-f", "--force", is_flag=True, help="Overwrite files not made by myweb.")
@click.option("--unitdir", type=click.Path(file_okay=False, path_type=Path), default=Path("~/.config/systemd/user").expanduser(), show_default=True)
@pass_config
def setup(cfg: Config, method, target_name, for_sync, when, just_print, force, unitdir):
    """Arrange for "myweb deploy TARGET" to run by systemd, cron or git hook.

    systemd: a user service, a timer and a path unit that fires when the
    site's branch moves.  cron: a crontab line.  git: post-commit,
    post-merge and post-receive hooks in the site repository.

    With --sync, "myweb sync" is what runs, nightly by default, as a
    systemd timer or in the crontab.
    """
    if for_sync:
        _setup_sync(method, when, just_print, force, unitdir, cfg)
        return
    try:
        cfg.target(target_name)
        if method == "cron":
            line = setting.cron_line(target_name, when or "@hourly")
            if just_print:
                click.echo(line)
            else:
                setting.install_cron(line, target_name)
                click.echo(f"installed in crontab: {line}")
            return
        if method == "systemd":
            units = setting.systemd(cfg, target_name, when or "hourly", unitdir)
        else:
            units = setting.git_hooks(cfg, target_name)
        if just_print:
            for unit in units:
                click.echo(f"### {unit.path}\n{unit.text}")
            return
        for path in setting.write(units, force=force):
            click.echo(f"wrote {path}")
        if method == "systemd":
            name = f"myweb-deploy-{target_name}"
            click.echo(f"enable with: systemctl --user daemon-reload && "
                       f"systemctl --user enable --now {name}.timer {name}.path")
    except ERRORS as err:
        fail(err)
    except OSError as err:
        fail(f"{err} (use --print to see what to install)")


@cli.group(no_args_is_help=True)
def talks():
    """Work on talks of the talks dataset, and migrate them from the old tree.

    Start a talk with "myweb new talk", edit it with "myweb edit".  Here,
    "refresh" updates its talk.json from its PDF (and --publish puts it on
    the site), "describe" sets its summary and such, "pull" brings in
    changes made to a migrated talk in the old tree.

    "scan" finds talk candidates and writes a digest of each needing a
    review.  A review, migration/reviews/<id>.json, is written by reading
    the digest (fields: "myweb talks fields").  "migrate" copies reviewed
    talks to <domain>/<YYYY>/<MM>/<DD>/<slug>/ with a talk.json.  Every
    command rewrites MIGRATION.org.  The old tree is only read.
    """


def _talks_state(cfg: Config) -> talking.State:
    if not cfg.talks_dest.is_dir():
        raise ConfigError(f"no talks dataset at {cfg.talks_dest}")
    return talking.State(cfg.talks_dest)


def _talks_load(state: talking.State) -> dict:
    """The inventory with new reviews stamped and the owner's guidance
    taken from MIGRATION.org before anything rewrites it."""
    inv = state.load()
    talking.stamp_reviews(state, inv)
    if talking.harvest(state, inv):
        state.save(inv)
    return inv


def _talks_report(state: talking.State, inv: dict) -> None:
    talking.write_report(state, inv)


@talks.command("refresh", no_args_is_help=True)
@click.argument("talk")
@click.option("-p", "--publish", is_flag=True, help="Also clear its draft flag, so builds include it.")
@click.option("--save", is_flag=True, help="datalad save the talks dataset afterwards.")
@pass_config
def talks_refresh(cfg: Config, talk, publish, save):
    """Update TALK's talk.json from its org title and its (rebuilt) PDF."""
    try:
        path = talkworking.find(cfg.talks_dest, talk)
        data, warnings = talkworking.refresh(path, publish)
        for line in warnings:
            click.echo(f"warning: {line}", err=True)
        state = "draft" if data.get("draft") else "published"
        click.echo(f"{path.relative_to(cfg.talks_dest)}: {data['title']}, {data.get('pages', 0)} pages, {state}")
        if save:
            vcs.save(cfg.talks_dest, f"talks: {path.relative_to(cfg.talks_dest)}")
    except ERRORS as err:
        fail(err)


@talks.command("describe", no_args_is_help=True)
@click.argument("talk")
@click.option("-s", "--summary", help='A few sentences for listings and search; "-" reads them from stdin.')
@click.option("--title")
@click.option("--subtitle")
@click.option("-k", "--keyword", "keywords", multiple=True, help="A keyword, may repeat; replaces them all.")
@click.option("--venue", help="Where it was given.")
@click.option("--url", "event_url", help="The event's web page.")
@click.option("-e", "--edit", "use_editor", is_flag=True, help="Edit all of them as text in your editor.")
@click.option("--save", is_flag=True, help="datalad save the talks dataset afterwards.")
@pass_config
def talks_describe(cfg: Config, talk, summary, title, subtitle, keywords, venue, event_url, use_editor, save):
    """Set TALK's summary, title, keywords, venue or event URL.

    With -e, edit them all, set or not, as text in your editor ("editor" of
    the config, else $EDITOR, else $VISUAL).  For a migrated talk they also
    go in its review, so migrating it again (or "pull") keeps them.
    """
    if summary == "-":
        summary = sys.stdin.read().strip()
    fields = dict(summary=summary, title=title, subtitle=subtitle, venue=venue, event_url=event_url,
                  keywords=list(keywords) if keywords else None)
    given = any(v is not None for v in fields.values())
    if use_editor and given:
        fail(ConfigError("give -e or field options, not both"))
    if not (use_editor or given):
        fail(ConfigError("give -e or at least one of --summary, --title, --subtitle, --keyword, --venue, --url"))
    try:
        path = talkworking.find(cfg.talks_dest, talk)
        if use_editor:
            text = talkworking.description_text(path, cfg.talks_dest)
            while True:
                out = editing.edit_text(cfg, text)
                if out is None:
                    click.echo("unchanged")
                    return
                try:
                    fields = talkworking.changes(path, talkworking.parse_description(out))
                    break
                except talkworking.TalkWorkError as err:
                    click.echo(f"myweb: {err}", err=True)
                    if not click.confirm("edit again?", default=True):
                        sys.exit(1)
                    text = out
            if not fields:
                click.echo("unchanged")
                return
            click.echo("setting " + ", ".join(sorted(fields)))
        for where in talkworking.describe(cfg.talks_dest, path, **fields):
            click.echo(f"wrote {where}")
        if save:
            vcs.save(cfg.talks_dest, f"talks: describe {path.relative_to(cfg.talks_dest)}")
    except ERRORS as err:
        fail(err)


@talks.command("pull", no_args_is_help=True)
@click.argument("talk")
@click.option("-f", "--from", "src", type=click.Path(exists=True, file_okay=False, path_type=Path),
              help="Where the talk is now in the old tree, if it moved.")
@click.option("--save", is_flag=True, help="datalad save the talks dataset afterwards.")
@pass_config
def talks_pull(cfg: Config, talk, src, save):
    """Bring in changes made to migrated TALK in the old talks tree."""
    try:
        state = _talks_state(cfg)
        _talks_load(state)
        path = talkworking.find(cfg.talks_dest, talk)
        cid, place = talkworking.pull(state, cfg.talks_source, path, src)
        _talks_report(state, state.load())
        click.echo(f"pulled {cid} -> {place}")
        if save:
            vcs.save(cfg.talks_dest, f"talks: pull {cid} into {place}")
    except ERRORS as err:
        fail(err)


@talks.command("scan")
@pass_config
def talks_scan(cfg: Config):
    """Find new and changed talks, write digests of those needing review."""
    try:
        state = _talks_state(cfg)
        _talks_load(state)
        inv, new, changed = talking.update(state, cfg.talks_source)
        talking.stamp_reviews(state, inv)
        todo = talking.needs_review(state, inv)
        talking.write_digests(state, cfg.talks_source, inv, todo)
        _talks_report(state, inv)
    except ERRORS as err:
        fail(err)
    click.echo(f"{len(inv['talks'])} candidates, {len(new)} new, {len(changed)} changed, "
               f"{len(todo)} need review (digests in {state.dir / 'digests'})")


@talks.command("todo")
@click.option("-p", "--paths", is_flag=True, help="Print digest paths instead of ids.")
@pass_config
def talks_todo(cfg: Config, paths):
    """List talks needing a review."""
    try:
        state = _talks_state(cfg)
        inv = _talks_load(state)
        for cid in talking.needs_review(state, inv):
            click.echo(state.digest_path(cid) if paths else cid)
    except ERRORS as err:
        fail(err)


@talks.command("fields")
def talks_fields():
    """Describe the fields of a review."""
    click.echo(json.dumps(talking.REVIEW_FIELDS, indent=1))


@talks.command("migrate")
@click.argument("ids", nargs=-1)
@click.option("--redo", is_flag=True, help="Migrate again talks already migrated.")
@click.option("-n", "--dry-run", is_flag=True)
@click.option("--save", is_flag=True, help="datalad save the talks dataset afterwards.")
@pass_config
def talks_migrate(cfg: Config, ids, redo, dry_run, save):
    """Copy reviewed talks (IDS, default all) to the talks dataset."""
    try:
        state = _talks_state(cfg)
        inv = _talks_load(state)
        done = talking.migrate(state, cfg.talks_source, inv, list(ids) or None, redo=redo, dry_run=dry_run)
        _talks_report(state, inv)
        counts: dict[str, int] = {}
        for cid, status, dest in done:
            counts[status] = counts.get(status, 0) + 1
            if status in ("migrated", "would migrate") and dest and (ids or redo or dry_run):
                click.echo(f"{status} {cid} -> {dest}")
        click.echo(", ".join(f"{n} {s}" for s, n in sorted(counts.items())))
        if save and not dry_run:
            vcs.save(state.dest, "talks: migrate from " + str(cfg.talks_source).replace(str(Path.home()), "~"))
    except ERRORS as err:
        fail(err)


@talks.command("resolve", no_args_is_help=True)
@click.argument("ids", nargs=-1, required=True)
@click.option("-a", "--accept", "action", flag_value="accept", help="Migrate despite the problems.")
@click.option("-r", "--reject", "action", flag_value="reject", help="Never migrate.")
@click.option("--material", "action", flag_value="material", help="Not a talk, but copy it with the talks beside it.")
@click.option("--clear", "action", flag_value="clear", help="Forget an earlier accept or reject.")
@click.option("-m", "--note", default="", help="Why, kept in the review.")
@click.option("-d", "--date", "date_", default="", help="Date to use, YYYY-MM-DD.")
@click.option("-t", "--topic", default="", help="Topic directory name to use.")
@click.option("--remove", is_flag=True, help="With --reject or --material, remove a talk already migrated.")
@click.option("--access", "realm", default="", help="Protect it in this access realm.")
@click.option("--migrate/--no-migrate", default=True, show_default=True, help="Migrate what this makes ready.")
@pass_config
def talks_resolve(cfg: Config, ids, action, note, date_, topic, remove, realm, migrate):
    """Decide on talks listed in MIGRATION.org: IDS are their ~id~s."""
    if not action and not (date_ or topic or realm):
        fail(ConfigError("give --accept, --reject, --material, --clear, --date, --topic or --access"))
    try:
        state = _talks_state(cfg)
        inv = _talks_load(state)
        for cid in ids:
            talking.resolve(state, inv, cid, action, note=note, date_=date_, topic=topic, remove=remove, realm=realm)
        if migrate:
            for cid, status, dest in talking.migrate(state, cfg.talks_source, inv, list(ids)):
                click.echo(f"{cid}: {status}" + (f" -> {dest}" if dest else ""))
        state.save(inv)
        _talks_report(state, inv)
    except ERRORS as err:
        fail(err)


@talks.command("report")
@pass_config
def talks_report(cfg: Config):
    """Rewrite MIGRATION.org."""
    try:
        state = _talks_state(cfg)
        inv = _talks_load(state)
        _talks_report(state, inv)
    except ERRORS as err:
        fail(err)
    click.echo(state.dest / "MIGRATION.org")


def main() -> None:
    cli()
