import json

import pytest
from click.testing import CliRunner

from conftest import add_post, git
from myweb import listing
from myweb.cli import cli
from myweb.config import ConfigError
from test_status import _world


@pytest.fixture
def run(site, tmp_path):
    cfg, conf = _world(site, tmp_path)
    add_post(cfg, "hidden", visibility="unlisted")

    def go(*args):
        return CliRunner().invoke(cli, ["-c", str(conf), "list", *args])

    go.cfg = cfg
    return go


def names(out):
    assert out.exit_code == 0, out.output
    return out.output.split()


def test_bare_lists_the_taxa(run):
    lines = [l.split() for l in run().output.splitlines()]
    assert lines[0] == ["TAXON", "ITEMS", "DRAFTS", "NEWEST", "DIRECTORY"]
    assert ["posts", "2", "0", "2026-01-02"] in [l[:4] for l in lines]
    assert ["talks", "2", "1", "2026-01-02"] in [l[:4] for l in lines]
    assert ["docs", "0", "0", "-"] in [l[:4] for l in lines]


def test_selecting(run):
    draft, given = "talks/dune/2026/01/02/draft-talk", "talks/dune/2025/01/02/given-talk"
    f = ("-f", "names")
    assert names(run("-a", *f)) == ["artifacts/field", "posts/a-post", "posts/hidden", given, draft]
    assert names(run("-x", "talk", *f)) == [given, draft]
    assert names(run("-x", "post", "-x", "artifacts", *f)) == ["artifacts/field", "posts/a-post", "posts/hidden"]
    assert names(run("talk", *f)) == [given, draft]  # a part of a name
    assert names(run("a-*", "field", *f)) == ["artifacts/field", "posts/a-post"]
    assert names(run("-t", "geo", *f)) == ["artifacts/field", draft]
    assert names(run("--draft", *f)) == ["artifacts/field", draft]
    assert names(run("-D", "dune", "--no-draft", *f)) == [given]
    assert names(run("--visibility", "unlisted", *f)) == ["posts/hidden"]
    assert names(run("--audience", "work", "--until", "2025-12-31", *f)) == [given]
    assert names(run("--since", "2026-01-01", "-x", "talk", *f)) == [draft]
    assert names(run("-x", "talk", "-s", "date", "-r", "-n", "1", *f)) == [draft]
    assert "no items" in run("nonesuch").output
    assert run("-x", "nonesuch").exit_code == 1


def test_formats(run):
    out = run("-x", "talk")
    assert out.output.splitlines()[0].split() == ["FLAGS", "DATE", "ITEM", "TITLE"]
    assert "talks/dune/2026/01/02/draft-talk  Draft Talk" in out.output
    assert "posts/hidden [unlisted]" in run("-x", "posts").output
    assert run("field", "-c", "slug,tags").output.split() == ["SLUG", "TAGS", "field", "geo"]
    assert run("field", "-c", "+tags").output.splitlines()[0].split() == ["FLAGS", "DATE", "ITEM", "TAGS", "TITLE"]
    assert "unknown column colour" in run("-c", "colour").output
    data = json.loads(run("draft-talk", "-f", "json").output)
    assert data[0]["item"] == "talks/dune/2026/01/02/draft-talk" and data[0]["tags"] == ["geo"] and data[0]["draft"]
    assert json.loads(run("-t", "nonesuch", "-f", "json").stdout) == []
    path = run("field", "-f", "paths").output.strip()
    assert run("field", "-f", "org").output.strip() == f"- [[file:{path}][Field]]"


def test_grouping(run):
    out = run("-g", "tag", "-f", "names").output
    assert out.startswith("geo (2)\nartifacts/field\ntalks/") and "\n(no tag) (3)\n" in out
    assert run("-x", "talk", "-g", "year", "-f", "org").output.startswith("* 2025 (1)\n- [[file:")
    assert "2 " not in run("-x", "talk", "-g", "domain", "-n", "1", "-f", "names").output.splitlines()[1]
    with pytest.raises(ConfigError):
        listing.columns("nope")


def test_versions_and_stamps(run, site):
    post = site / "content/posts/a-post"
    git(site, "add", "content/posts/a-post", "artifacts")
    git(site, "commit", "-q", "-m", "one")
    lines = {l.split()[2]: l.split() for l in run("--version").output.splitlines() if not l.startswith("site:")}
    assert lines["posts/a-post"][0] == "stale" and lines["artifacts/field"][0] == "-"
    assert lines["posts/hidden"][:2] == ["-", "(uncommitted)"]
    assert not (post / "version.txt").exists()
    assert run("--version", "--stamp", "a-post").output.splitlines()[1].startswith("updated")
    assert (post / "version.txt").read_text().startswith(lines["posts/a-post"][1].removesuffix("-dirty"))
    assert run("--version", "a-post").output.splitlines()[1].startswith("ok")
    assert not (site / "version.txt").exists() and not (site / "artifacts/field/version.txt").exists()
    out = run("--version", "--stamp").output
    assert "site: updated" in out and (site / "version.txt").exists()
    assert "goes with --version" in run("--stamp").output
