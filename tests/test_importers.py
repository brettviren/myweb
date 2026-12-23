"""Migrating to the taxa other than talks, from the command line."""

import json
import tomllib

import pytest
from click.testing import CliRunner

from conftest import git
from myweb import importers, migration, orgmeta
from myweb.cli import cli
from myweb.config import load


@pytest.fixture
def world(site, tmp_path):
    old = tmp_path / "old"
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n[talks]\ndest = "{tmp_path / "talks"}"\n'
                    f'[taxon.posts]\nmigrate_from = "{old}"\n')

    def run(*args):
        return CliRunner().invoke(cli, ["-c", str(conf), *args])

    def put(rel, text="x"):
        path = old / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def review(taxon, cid, **fields):
        path = importers.state(load(conf, site), taxon).review_path(cid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"id": cid, "is_item": True, "problems": [], **fields}))

    run.site, run.old, run.put, run.review, run.cfg = site, old, put, review, load(conf, site)
    return run


def ok(out):
    assert out.exit_code == 0, out.output
    return out.output


def test_docs(world):
    world.put("dune/2023/06/07/response.pdf", "%PDF one")
    world.put("dune/2023/06/07/response.tex", "\\title{Response}")
    world.put("copy/response.pdf", "%PDF one")
    world.put("20200304-memo.odt")
    world.put("dune/2023/06/07/fig.png")
    out = ok(world("migrate", "scan", "-x", "doc", "--from", str(world.old)))
    assert "docs: 3 candidates, 3 new, 0 changed, 2 need review" in out
    # The old tree is now known, and this taxon is one with an old tree.
    assert ok(world("migrate", "todo", "-x", "docs")).split() == ["20200304-memo", "copy/response"]
    assert "title{Response}" not in ok(world("migrate", "fields", "-x", "docs"))

    ok(world("migrate", "resolve", "20200304-memo", "--accept"))
    toml = world.site / "docs/memo/doc.toml"
    data = tomllib.loads(toml.read_text())
    assert str(data["date"]) == "2020-03-04" and data["file"] == "20200304-memo.odt" and data["title"] == "20200304-memo"
    assert data["origin"] == str(world.old / "20200304-memo.odt")

    world.review("docs", "copy/response", title="The Response", summary="S.", keywords=["a"], authors=["A. Person"],
                 topic_slug="field-response", date="2023-06-07")
    assert "would migrate copy/response -> docs/copy/field-response" in ok(world("migrate", "run", "-x", "doc", "-n"))
    assert "docs: 1 duplicate, 2 migrated" in ok(world("migrate", "run", "-x", "doc", "--commit"))
    data = tomllib.loads((world.site / "docs/copy/field-response/doc.toml").read_text())
    assert data["title"] == "The Response" and data["authors"] == ["A. Person"] and data["tags"] == ["a"]
    assert not git(world.site, "status", "--porcelain", "docs", "migration")
    assert "digests" not in git(world.site, "ls-files", "migration")
    report = (world.site / "migration/docs/MIGRATION.org").read_text()
    assert "[[file:../../docs/memo/doc.toml][memo]]" in report and "* Duplicates (1)" in report


def test_edits_survive_pull(world):
    ok(world("migrate", "scan", "-x", "doc", "--from", str(world.put("dune/a.odt", "one").parent.parent)))
    ok(world("migrate", "resolve", "dune/a", "--accept", "--access", "edg"))
    item = world.site / "docs/dune/a"
    assert tomllib.loads((item / "doc.toml").read_text())["access"] == "edg"
    ok(world("edit", "docs/a", "--title", "Mine"))
    world.put("dune/a.odt", "two and more")
    assert "pulled dune/a -> docs/dune/a" in ok(world("pull", "docs/a", "--commit"))
    assert (item / "a.odt").read_text() == "two and more"
    assert tomllib.loads((item / "doc.toml").read_text())["title"] == "Mine"
    # Moved to another group, the item follows.
    moved = world.old / "edg/a.odt"
    moved.parent.mkdir()
    (world.old / "dune/a.odt").rename(moved)
    assert "docs/edg/a" in ok(world("pull", "docs/dune/a", "--from", str(moved)))
    assert not item.exists()
    assert tomllib.loads((world.site / "docs/edg/a/doc.toml").read_text())["title"] == "Mine"
    assert ok(world("migrate", "todo", "-x", "docs")) == ""


def test_artifacts(world):
    world.put("dune/study/index.html", "<title>A &amp; B</title>")
    world.put("dune/study/js/app.js")
    world.put("dune/study/sub/page.html")
    world.put("one.html", '<title>One</title><img src="img/a.png"><a href="two.html">x</a><a href="../out.txt">')
    world.put("two.html", "<title>Two</title>")
    world.put("img/a.png")
    world.put("img/unused.png")
    out = ok(world("migrate", "scan", "-x", "artifacts", "--from", str(world.old)))
    assert "3 candidates" in out
    ok(world("migrate", "resolve", "dune/study/index", "one", "--accept"))
    study, one = world.site / "artifacts/dune/study", world.site / "artifacts/one"
    assert sorted(p.relative_to(study).as_posix() for p in study.rglob("*") if p.is_file()) == [
        "artifact.toml", "index.html", "js/app.js", "sub/page.html"]
    assert tomllib.loads((study / "artifact.toml").read_text())["title"] == "A & B"
    assert sorted(p.relative_to(one).as_posix() for p in one.rglob("*") if p.is_file()) == [
        "artifact.toml", "img/a.png", "one.html"]
    # Said to be material, two goes along with those beside it.
    ok(world("migrate", "resolve", "two", "--material"))
    ok(world("migrate", "run", "one", "--redo"))
    assert (one / "two.html").exists()
    ok(world("migrate", "resolve", "one", "--reject", "--remove", "-m", "Not mine."))
    assert not one.exists()
    assert "Not mine." in (world.site / "migration/artifacts/MIGRATION.org").read_text()


def test_org_items(world):
    world.put("2019/05/old-post.org", "#+title: Old Post\n#+date: <2019-05-06 Mon>\n#+options: toc:nil\n\n"
              "Text [[file:fig/a.png]] and [[./gone.png][gone]] and [[https://example.org/x.png]].\n\n* Head\n")
    world.put("2019/05/fig/a.png")
    world.put("slides.org", "#+startup: beamer\n#+title: Slides\n* S\n")
    # Something is there already, and is left alone.
    here = world.site / "content/posts/other/other.org"
    here.parent.mkdir()
    here.write_text("#+title: Here\n")
    world.put("other.org", "#+title: Other\n#+filetags: x\n\nOther.\n")
    assert "posts: 2 candidates" in ok(world("migrate", "scan"))  # by its migrate_from
    world.review("posts", "2019/05/old-post", title="Old Post, Again", summary="Short.", keywords=["k1", "k2"])
    ok(world("migrate", "resolve", "other", "--accept"))
    assert "posts: 2 migrated" in ok(world("migrate", "run"))
    item = world.site / "content/posts/old-post"
    text = (item / "old-post.org").read_text()
    meta = orgmeta.parse(text)
    assert (meta.title, meta.date, meta.tags, meta.draft) == ("Old Post, Again", "2019-05-06", ["k1", "k2"], True)
    assert meta.keywords["hugo_bundle"] == "old-post" and meta.keywords["options"] == "toc:nil"
    assert orgmeta.summary(text) == "Short." and text.endswith("* Head\n")
    assert (item / "fig/a.png").exists()
    assert here.read_text() == "#+title: Here\n"
    assert orgmeta.parse((world.site / "content/posts/other-2/other-2.org").read_text()).title == "Other"

    # Later changes come in under the keywords set here.
    ok(world("edit", "old-post", "--no-draft", "--title", "Mine"))
    world.put("2019/05/old-post.org", "#+title: Old Post\n\nChanged.\n")
    ok(world("pull", "old-post"))
    text = (item / "old-post.org").read_text()
    meta = orgmeta.parse(text)
    assert meta.title == "Mine" and not meta.draft and "Changed." in text and "Text" not in text
    assert not (item / "fig/a.png").exists()


def test_artifacts_do_not_nest(world):
    (world.site / "artifacts/dune").mkdir(parents=True)
    (world.site / "artifacts/dune/artifact.toml").write_text('title = "D"\n')
    world.put("dune/x.html")
    ok(world("migrate", "scan", "-x", "artifact", "--from", str(world.old)))
    assert "dune/x: ambiguous" in ok(world("migrate", "resolve", "dune/x", "--accept"))
    assert "would be inside the artifact dune" in (world.site / "migration/artifacts/MIGRATION.org").read_text()


def test_refusals(world):
    assert "needs one -x" in world("migrate", "scan", "--from", str(world.site)).output
    assert "no old tree of docs" in world("migrate", "scan", "-x", "docs").output
    assert "no taxon has an old tree" in world("migrate", "run").output
    world.put("a.org", "#+title: A\n")
    world.put("a.html")
    ok(world("migrate", "scan"))
    ok(world("migrate", "scan", "-x", "artifact", "--from", str(world.old)))
    assert "no candidate 'zz'" in world("migrate", "resolve", "zz", "--accept").output
    assert "give -x TAXON" in world("migrate", "resolve", "a", "--accept").output
    ok(world("migrate", "resolve", "a", "--accept", "-x", "post"))
    st = importers.state(world.cfg, "posts")
    assert st.load()["items"]["a"]["status"] == "migrated"
    with pytest.raises(migration.MigrationError):
        migration.migrate(st, world.old, migration.update(st, world.old / "gone")[0])
