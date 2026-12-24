import json
from datetime import date

import pytest
from click.shell_completion import ShellComplete

from conftest import add_post, git
from myweb import migration, talkwork
from myweb.cli import cli
from myweb.config import load


@pytest.fixture
def world(site, tmp_path, monkeypatch):
    """A site with items of each kind and a user configuration, and a
    function giving what completes a command line, value to help."""
    for var in ("MYWEB_CONFIG", "MYWEB_SITE", "MYWEB_TALKS_DEST", "MYWEB_TALKS_SOURCE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("MYWEB_HOST", "here")
    keep = tmp_path / "keep"
    talkwork.new(keep / "talks", "dune", "Geometry", when=date(2026, 1, 2), setupfile=str(tmp_path / "x"),
                 attrs={"keywords": ["gdml", "two words"]})
    conf = tmp_path / "xdg/myweb/config.toml"
    conf.parent.mkdir(parents=True)
    conf.write_text(f"""\
site = "{site}"
[talks]
dest = "{keep}/talks"
group.lab.access = "lab"
[sync]
root = "{keep}"
[sync.peer.there]
url = "https://me:secret@there/keep"
[sync.peer.here]
url = "here:keep"
[target.personal]
base_url = "https://example.org/"
""")
    cfg = load(conf)
    add_post(cfg, "geometry")
    add_post(cfg, "other", title="Other\ttitle")
    doc = site / "docs/dune/paper"
    doc.mkdir(parents=True)
    (doc / "doc.toml").write_text('title = "Paper"\nfile = "paper.pdf"\ntags = ["gdml", "pdf"]\n')
    (doc / "paper.pdf").write_text("%PDF")

    def complete(*args, incomplete=""):
        items = ShellComplete(cli, {}, "myweb", "").get_completions(list(args), incomplete)
        return {i.value: i.help for i in items}

    complete.site, complete.conf, complete.keep = site, conf, keep
    return complete


TALK = "talks/dune/2026/01/02/geometry"


def test_items(world):
    names = {"posts/geometry": "Geometry", "other": "Other title", "paper": "Paper", TALK: "Geometry"}
    for command in ("edit", "list", "commit", "refresh", "pull", "publish"):
        assert world(command) == names, command
    assert set(world("commit", "other")) == {"posts/geometry", "paper", TALK}
    assert set(world("check")) == set(world("ids")) == {"geometry", "other"}  # only one org item has the name
    assert set(world("edit", "-x", "talk")) == set(world("list", "-x", "talks")) == {"geometry"}
    assert set(world("edit", "-D", "dune")) == {"paper", "geometry"}
    # Only a command that lets you choose completes an ambiguous name.
    assert set(world("edit", incomplete="geo")) == {"geometry"}
    assert world("publish", incomplete="geo") == {}
    assert set(world("publish", incomplete="talks/d")) == {TALK}
    assert set(world("publish", incomplete="dune/")) == {"dune/paper", TALK.removeprefix("talks/")}
    assert world("edit", "-x", "nosuch") == {}


def test_item_with_broken_metadata(world):
    (world.keep / TALK / "talk.json").write_text("{")
    assert world("edit")[TALK] is None


def test_taxa_domains_and_tags(world):
    taxa = {"posts", "notes", "talks", "artifacts", "docs"}
    for args in (("create",), ("edit", "-x"), ("status", "-x"), ("migrate", "scan", "-x"), ("migrate", "fields", "-x")):
        assert set(world(*args)) == taxa, args
    assert set(world("list", "-x", "posts", "-x")) == taxa - {"posts"}
    assert world("list", "-D") == {"dune": "2 items"}
    assert world("list", "-x", "post", "-D") == {}
    assert set(world("create", "talk", "-D")) == {"dune", "lab"}
    assert set(world("create", "post", "-D")) == set()
    assert world("status", "-t") == {"gdml": "2 items", "pdf": "1 item"}  # none with a space
    assert set(world("list", "-x", "talk", "-t")) == {"gdml"}
    assert set(world("create", "talk", "-t", "gdml", "-t")) == {"pdf"}


def test_from_the_configuration(world):
    assert set(world("build")) == set(world("check", "--target")) == {"all", "personal"}
    assert world("deploy", "all") == {"personal": "https://example.org/"}
    assert world("edit", "--access") == {"protected": "of all"}
    assert world("sync") == {"there": "https://there/keep"}
    assert world("list", "-c", incomplete="+tags,ta") == {"+tags,taxon": None}
    assert "tags" not in world("list", "-c", incomplete="tags,")


def test_datasets(world):
    git(world.keep, "init", "-q")
    (world.keep / ".gitmodules").write_text('[submodule "talks"]\npath = talks\nurl = ./talks\n')
    (world.site / "myweb.toml").unlink()  # which sync may be about to fetch
    assert world("sync", "--dataset") == {".": None, "talks": "not on this host"}


def test_files(world):
    assert set(world("edit", "paper", "-w")) == {"metadata", "source", "doc.toml", "paper.pdf"}
    assert set(world("edit", "geometry", "-w")) == {"metadata", "source"}  # which is not known
    items = ShellComplete(cli, {}, "myweb", "").get_completions(["create", "doc"], "pa")
    assert [(i.value, i.type) for i in items] == [("pa", "file")]
    assert world("create", "post") == {}


def test_candidates(world):
    top = world.site / "migration/docs"
    (top / "reviews").mkdir(parents=True)
    ids = ("lab/done", "lab/ready", "lab/odd", "lab/new", "lab/gone")
    items = {cid: {"status": "found", "candidate": {"id": cid, "date": "2026-01-02", "fingerprint": "1", "title": "T"}}
             for cid in ids}
    items["lab/done"].update(status="migrated", version=migration.VERSION)
    items["lab/gone"]["gone"] = True
    (top / "inventory.json").write_text(json.dumps({"items": items}))
    for cid in ids[:3]:
        review = {"is_item": True, "problems": ["odd"] if cid == "lab/odd" else []}
        (top / "reviews" / (cid.replace("/", "__") + ".json")).write_text(json.dumps(review))
    before = {p: p.read_text() for p in top.rglob("*.json")}
    assert world("migrate", "run") == {"lab/ready": "T"}
    assert set(world("migrate", "run", "-x", "doc", "--redo")) == {"lab/ready", "lab/done"}
    assert world("migrate", "resolve", "-x", "docs") == {
        "lab/done": "migrated: T", "lab/ready": "ready: T", "lab/odd": "ambiguous: T", "lab/new": "unreviewed: T"}
    assert {p: p.read_text() for p in top.rglob("*.json")} == before


def test_general_options(world, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "site").mkdir(parents=True)
    (home / "site/myweb.toml").write_text("[taxon.essays]\n[target.mine]\n")
    (home / "conf.toml").write_text('site = "~/site"\n')
    assert "essays" in world("-s", str(home / "site"), "create")
    assert set(world("-c", "~/conf.toml", "build")) == {"mine"}  # the shell has yet to expand it
    assert world("-c", "~/none.toml", "build") == {}
    monkeypatch.setenv("MYWEB_SITE", str(home / "site"))
    assert "mine" in world("build")


@pytest.mark.parametrize("text", [None, "not [valid toml", 'site = "/nonexistent"\n'])
def test_no_configuration(world, tmp_path, capfd, text):
    world.conf.unlink()
    if text:
        world.conf.write_text(text)
    before = set(tmp_path.rglob("*"))
    for args in (["edit"], ["edit", "x", "-w"], ["create"], ["create", "doc"], ["build"], ["list", "-t"],
                 ["list", "-D"], ["edit", "--access"], ["migrate", "run"], ["migrate", "resolve"]):
        assert world(*args) == {}, args
    world("sync")
    world("sync", "--dataset")
    assert set(tmp_path.rglob("*")) == before
    assert capfd.readouterr() == ("", "")


def test_summary_from_stdin_is_not_read(world, monkeypatch):
    monkeypatch.setattr("sys.stdin", None)  # reading it would wait for the user
    assert "posts" in world("edit", "other", "--summary", "-", "-x")
