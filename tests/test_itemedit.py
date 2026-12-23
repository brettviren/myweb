import json
import tomllib
from datetime import date

import pytest
from click.testing import CliRunner

from conftest import add_post, fake_editor, git
from myweb import artifacts, docs, itemedit, orgmeta, talkwork, tomlwrite
from myweb.cli import cli
from myweb.config import ConfigError, load, match_name


def test_tomlwrite_round_trip():
    data = {
        "a": 1, "b": 1.5, "c": True, "d": "q\"uote\\ \n é", "e": ["x", "y"], "f": [], "g": {},
        "when": date(2026, 1, 2), "odd key": "v",
        "t": {"x": 1, "u": {"y": [1, 2]}},
        "rows": [{"n": 1}, {"n": 2, "sub": {"z": "z"}}],
        "last": "after the tables in the source, before them in the text",
    }
    assert tomllib.loads(tomlwrite.dumps(data)) == data
    assert tomlwrite.dumps({"k": None, "j": 1}) == "j = 1\n"


@pytest.fixture
def world(site, tmp_path, monkeypatch):
    """A site with a post, a talk, an artifact and a doc, and a runner of
    "myweb edit" whose editor is a script run on each file."""
    keep = tmp_path / "keep"
    talk = talkwork.new(keep, "dune", "Geometry", when=date(2026, 1, 2), setupfile=str(tmp_path / "x"))
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n[talks]\ndest = "{keep}"\n')
    add_post(load(conf, site), "geometry")  # the name of the talk too
    (site / "content/posts/geometry/fig.svg").write_text("<svg/>")
    art = site / "artifacts/field"
    art.mkdir(parents=True)
    (art / "artifact.toml").write_text('title = "Field"\ncustom = "kept"\n')
    (art / "index.html").write_text("<html/>")
    (art / "js").mkdir()
    (art / "js/app.js").write_text("1")
    (art / "js/lib.js").write_text("2")
    doc = site / "docs/dune/paper"
    doc.mkdir(parents=True)
    (doc / "doc.toml").write_text('title = "Paper"\nfile = "paper.pdf"\n')
    (doc / "paper.pdf").write_text("%PDF")
    seen = tmp_path / "seen"

    def run(*args, script=None, input=None):
        monkeypatch.setenv("EDITOR", fake_editor(tmp_path, script or f'echo "$1" >> {seen}'))
        return CliRunner().invoke(cli, ["-c", str(conf), "edit", *args], input=input)

    run.talk, run.art, run.doc, run.seen, run.site = talk, art, doc, seen, site
    return run


def test_several_are_selected_from(world):
    talk = "talks/dune/2026/01/02/geometry"
    for answer in ("q\n", "\n", ""):
        out = world("geometry", input=answer)
        assert out.exit_code == 1 and "Aborted" in out.output, out.output
        assert "1  posts/geometry" in out.output and f"2  {talk}" in out.output and "Geometry" in out.output
        assert not world.seen.exists()
    out = world("geometry", "-w", "source", input="3\nx\n2\n")  # asked again after a mistake
    assert out.exit_code == 0 and out.output.count("from 1 to 2") == 2, out.output
    assert world.seen.read_text().strip() == str(world.talk / "geometry.org")


@pytest.mark.parametrize("pattern, taxon, names", [
    ("GEOM", None, ["posts/geometry", "talks/dune/2026/01/02/geometry"]),
    ("geom", "post", ["posts/geometry"]), ("geom", "talk", ["talks/dune/2026/01/02/geometry"]),
    ("post/geom", None, ["posts/geometry"]), ("dune", None, ["talks/dune/2026/01/02/geometry", "docs/dune/paper"]),
    ("f*d", None, ["artifacts/field"]), ("dune/*", "docs", ["docs/dune/paper"]), ("*/p?per", None, ["docs/dune/paper"]),
    ("geometry", "posts", ["posts/geometry"]),
])
def test_search_by_pattern(world, pattern, taxon, names):
    cfg = load(world.site.parent / "config.toml", world.site)
    add_post(cfg, "geometry-two")  # an exact name is not taken as a pattern
    if pattern.lower().endswith("geom") and taxon != "talk":
        names = ["posts/geometry", "posts/geometry-two", *names[1:]]
    assert [i.name for i in itemedit.search(cfg, pattern, taxon)] == names


def test_pattern_edits_but_find_wants_a_name(world):
    out = world("fiel", "-w", "source")
    assert out.exit_code == 0 and world.seen.read_text().strip() == str(world.art / "index.html")
    assert "no item 'nonesuch'" in world("nonesuch").output
    cfg = load(world.site.parent / "config.toml", world.site)
    with pytest.raises(ConfigError, match="no item"):
        itemedit.find(cfg, "fiel")
    with pytest.raises(ConfigError, match="several taxa.*-t TAXON"):
        itemedit.find(cfg, "geometry")


def test_taxon_in_singular_or_plural(world):
    for taxon in ("talks", "talk"):
        out = world("geometry", "-t", taxon)
        assert out.exit_code == 0 and out.output.strip() == "unchanged", out.output
    assert world("geometry", "-t", "nonesuch").exit_code == 1
    known = ["posts", "about", "category"]
    assert [match_name(n, known) for n in ("post", "posts", "about", "categories", "pos", "")] == [
        "posts", "posts", "about", "category", "", ""]


@pytest.mark.parametrize("name, taxon", [
    ("dune/2026/01/02/geometry", "talks"), ("talks/dune/2026/01/02/geometry", "talks"),
    ("field", "artifacts"), ("artifacts/field", "artifacts"), ("paper", "docs"), ("dune/paper", "docs"),
    ("docs/dune/paper", "docs"),
])
def test_find_by_name(world, name, taxon):
    assert itemedit.find(load(world.site.parent / "config.toml", world.site), name).taxon == taxon


def test_find_by_path(world, tmp_path):
    cfg = load(tmp_path / "config.toml", world.site)
    assert itemedit.find(cfg, str(world.art / "js/app.js")).name == "artifacts/field"
    assert itemedit.find(cfg, str(world.talk / "talk.json")).taxon == "talks"
    assert itemedit.find(cfg, str(world.doc)).name == "docs/dune/paper"
    assert itemedit.find(cfg, str(world.site / "content/posts/geometry")).name == "posts/geometry"


def test_talk_metadata(world):
    # Everything of talk.json is there, and what it lacks.
    shown = world.seen.parent / "shown"
    out = world("geometry", "-t", "talks", script=f'cp "$1" {shown}')
    assert out.exit_code == 0 and "unchanged" in out.output
    data = tomllib.loads(shown.read_text())
    assert set(talkwork.read(world.talk)) <= set(data) and data["visibility"] == "" and data["draft"] is True

    edit = r"""sed -i 's/^summary = .*/summary = "Edited."/; s/^visibility = .*/visibility = "protected"/; s/^access = .*/access = "edg"/; /^series/d; s/^draft = .*/draft = false/; s/^keywords = .*/keywords = ["a", "b"]/; s/^date = .*/date = 2026-01-03/' "$1" """
    out = world("geometry", "-t", "talks", script=edit)
    assert out.exit_code == 0 and out.output.startswith("wrote"), out.output
    new = talkwork.read(world.talk)
    assert new["summary"] == "Edited." and new["visibility"] == "protected" and new["access"] == "edg"
    assert new["keywords"] == ["a", "b"] and new["date"] == "2026-01-03" and new["draft"] is False
    assert "series" not in new and "audience" not in new  # deleted, and blank so not added
    assert list(new)[:3] == ["group", "date", "date_source"]  # order kept


def test_talk_metadata_mistake_edits_again(world):
    n = world.seen.parent / "n"
    script = (f'echo >> {n}; if [ "$(wc -l < {n})" = 1 ]; then sed -i \'s/^visibility = .*/visibility = "secret"/\' "$1"; '
              f'else sed -i \'/^# ERROR/d; s/^visibility = .*/visibility = "unlisted"/\' "$1"; fi')
    out = world("geometry", "-t", "talks", script=script)
    assert out.exit_code == 0, out.output
    assert talkwork.read(world.talk)["visibility"] == "unlisted"
    for bad in ('^date = .*/date = "soon"', '^authors = .*/authors = "me"', '^pages = .*/pages = '):
        before = talkwork.read(world.talk)
        out = world("geometry", "-t", "talks", script=f"sed -i 's/{bad}/' \"$1\"")  # saved bad, then unchanged: give up
        assert out.exit_code == 1 and "gave up" in out.output, bad
        assert talkwork.read(world.talk) == before


def test_talk_metadata_reaches_the_review(world, tmp_path):
    """As "talks describe", editing the described fields also sets the
    review of a migrated talk, so migrating again keeps them."""
    from myweb import talks
    data = talkwork.read(world.talk)
    data["origin"] = "dune/geometry"
    talkwork.write(world.talk, data)
    state = talks.state(tmp_path / "keep")
    inv = state.load()
    inv["items"]["dune/geometry"] = {"dest": "dune/2026/01/02/geometry"}
    state.save(inv)
    out = world("geometry", "-t", "talks", script="sed -i 's/^venue = .*/venue = \"CM\"/; s/^pages = .*/pages = 9/' \"$1\"")
    assert out.exit_code == 0, out.output
    assert talkwork.read(world.talk)["venue"] == "CM" and talkwork.read(world.talk)["pages"] == 9
    review = state.review("dune/geometry")
    assert review["venue"] == "CM" and "pages" not in review


def test_artifact_and_doc_metadata(world):
    out = world("field", script=r"""sed -i 's/^summary = .*/summary = "Plots."/; s/^tags = .*/tags = ["dune"]/' "$1" """)
    assert out.exit_code == 0 and out.output.startswith("wrote"), out.output
    data = tomllib.loads((world.art / artifacts.META).read_text())
    assert data == {"title": "Field", "summary": "Plots.", "tags": ["dune"], "custom": "kept"}

    shown = world.seen.parent / "shown"
    assert world("paper", script=f'cp "$1" {shown}').output.strip() == "unchanged"
    assert set(tomllib.loads(shown.read_text())) == {f.key for f in docs.KIND.fields}
    bad = world("paper", script="sed -i 's/^file = .*/file = \"gone.pdf\"/' \"$1\"")
    assert bad.exit_code == 1 and "gave up" in bad.output
    assert tomllib.loads((world.doc / docs.META).read_text())["file"] == "paper.pdf"


def test_what_paths_and_globs(world):
    out = world("field", "-w", "js/*.js")
    assert out.exit_code == 0
    assert [l.rsplit("/", 2)[-2:] for l in world.seen.read_text().split()] == [["js", "app.js"], ["js", "lib.js"]]
    world.seen.unlink()
    assert world("field", "-w", "index.html").exit_code == 0
    assert world.seen.read_text().strip() == str(world.art / "index.html")
    world.seen.unlink()
    assert world("geometry", "-t", "talks", "-w", "*.org").exit_code == 0
    assert world.seen.read_text().strip() == str(world.talk / "geometry.org")
    world.seen.unlink()
    assert world("geometry", "-t", "posts", "-w", "*.svg").exit_code == 0  # no preview of a figure
    assert world.seen.read_text().strip().endswith("posts/geometry/fig.svg")

    out = world("field", "-w", "*.css")
    assert out.exit_code == 1 and "no file '*.css'" in out.output and "index.html" in out.output
    for what in ("../x", "/etc/passwd"):
        assert "relative" in world("field", "-w", what).output


def test_org_metadata_is_the_source(world):
    cfg = load(world.site.parent / "config.toml", world.site)
    item = itemedit.find(cfg, "geometry", "posts")
    assert itemedit.paths(item, "metadata") == [item.bundle.source]
    with pytest.raises(itemedit.ItemEditError):
        itemedit.edit_metadata(cfg, item)


def test_domain_narrows(world):
    assert world("geometry", "-D", "dune").exit_code == 0  # the talk, not the post
    out = world("geometry", "-D", "other")
    assert out.exit_code == 1 and "no item 'geometry' in domain other" in out.output
    cfg = load(world.site.parent / "config.toml", world.site)
    assert itemedit.find(cfg, "paper", domain="dune").domain == "dune"
    assert itemedit.find(cfg, "field", domain="").domain == ""


def test_what_source(world):
    for name, want in (("talks/geometry", world.talk / "geometry.org"), ("field", world.art / "index.html"),
                       ("paper", world.doc / "paper.pdf")):
        assert world(name, "-w", "source").exit_code == 0, name
        assert world.seen.read_text().strip() == str(want)
        world.seen.unlink()
    cfg = load(world.site.parent / "config.toml", world.site)
    post = itemedit.find(cfg, "geometry", "posts")
    assert itemedit.paths(post, "source") == [post.bundle.source]


def test_edit_sets_attributes_of_any_kind(world):
    """No editor runs: it would leave its mark in world.seen."""
    both = ["--summary", "New words.", "-k", "a", "-k", "b", "--visibility", "protected", "--access", "edg"]
    for name in ("talks/geometry", "field", "paper", "posts/geometry"):
        out = world(name, "--title", "New", *both)
        assert out.exit_code == 0 and out.output.startswith("wrote"), out.output
        assert world(name, "--title", "New", *both).output.strip() == "unchanged"
    talk = talkwork.read(world.talk)
    assert (talk["title"], talk["summary"], talk["keywords"], talk["access"]) == ("New", "New words.", ["a", "b"], "edg")
    for path in (world.art / artifacts.META, world.doc / docs.META):
        data = tomllib.loads(path.read_text())
        assert (data["title"], data["summary"], data["tags"], data["access"]) == ("New", "New words.", ["a", "b"], "edg")
    assert tomllib.loads((world.art / artifacts.META).read_text())["custom"] == "kept"
    text = (world.site / "content/posts/geometry/geometry.org").read_text()
    meta = orgmeta.parse(text)
    assert (meta.title, meta.tags, meta.access) == ("New", ["a", "b"], "edg")
    assert orgmeta.summary(text) == "New words." and text.endswith("\n\nBody of Geometry.\n")

    assert world("paper", "--tag", "", "--summary", "-", input="From\nstdin.\n").exit_code == 0
    data = tomllib.loads((world.doc / docs.META).read_text())
    assert "tags" not in data and data["summary"] == "From stdin."
    assert world("talks/geometry", "--venue", "CM", "--no-draft").exit_code == 0
    assert talkwork.read(world.talk)["venue"] == "CM" and "draft" not in talkwork.read(world.talk)
    assert not world.seen.exists()


def test_edit_attributes_refused(world):
    assert "venue can not be set of posts/geometry" in world("posts/geometry", "--venue", "CM").output
    assert "date can not be set of talks/" in world("talks/geometry", "--date", "2026-01-01").output
    assert "title can not be blank" in world("field", "--title", " ").output
    assert "not both" in world("field", "--title", "X", "-w", "source").output


def test_edit_commits_only_the_item(world):
    git(world.site, "add", "myweb.toml")
    git(world.site, "commit", "-q", "-m", "first")
    out = world("field", "--title", "X", "--commit")
    assert out.exit_code == 0 and "committed: myweb edit: artifacts/field" in out.output
    names = git(world.site, "show", "--name-only", "--format=").split()
    assert names and all(n.startswith("artifacts/field/") for n in names)
