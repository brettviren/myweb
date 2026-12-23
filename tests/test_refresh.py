"""refresh, publish and pull of the kinds of item that are not org bundles."""

import json
import tomllib
from datetime import date

import pytest
from click.testing import CliRunner

from conftest import add_post, git
from myweb import talkwork
from myweb.cli import cli


@pytest.fixture
def world(site, tmp_path, monkeypatch):
    keep = tmp_path / "keep"
    keep.mkdir()
    git(keep, "init", "-q")
    git(keep, "config", "user.email", "t@example.com")
    git(keep, "config", "user.name", "T")
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n[talks]\ndest = "{keep}"\nsource = "{tmp_path / "none"}"\n')
    monkeypatch.setenv("EDITOR", "false")

    def run(*args):
        return CliRunner().invoke(cli, ["-c", str(conf), *args])

    run.site, run.keep = site, keep
    run.talk = talkwork.new(keep, "dune", "Geometry", when=date(2026, 1, 2), setupfile=str(tmp_path / "x"))
    return run


def test_refresh_kinds(world, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("<html><title>Of the\n page</title></html>")
    assert world("create", "artifact", str(page), "--no-edit").exit_code == 0
    org = world.talk / "geometry.org"
    org.write_text(org.read_text().replace("title: Geometry", "title: Geometry II"))

    out = world("refresh", "-a", "-n")
    assert "artifacts/a: would change title" in out.output and "geometry: would change title" in out.output
    assert talkwork.read(world.talk)["title"] == "Geometry"
    out = world("refresh", "talk/geometry", "a", "--commit")
    assert out.exit_code == 0 and out.output.count("committed:") == 2, out.output
    assert "warning: talks/dune/2026/01/02/geometry: no PDF" in out.output
    assert talkwork.read(world.talk)["title"] == "Geometry II"
    toml = world.site / "artifacts/a/artifact.toml"
    assert tomllib.loads(toml.read_text())["title"] == "Of the page"
    assert "artifacts/a: unchanged" in world("refresh", "a").output
    assert world("refresh", "a", "--all").exit_code == 1


def test_publish_talk_and_doc(world, tmp_path):
    out = world("publish", "geometry", "--no-deploy")
    assert out.exit_code == 1 and "without its PDF" in out.output and talkwork.read(world.talk)["draft"]
    (world.talk / "geometry.pdf").write_bytes(b"%PDF-1.4\n")
    out = world("publish", "geometry", "-x", "talk", "--no-deploy")
    assert out.exit_code == 0 and "published talks/dune/2026/01/02/geometry" in out.output, out.output
    data = talkwork.read(world.talk)
    assert "draft" not in data and "geometry.pdf" in data["files"]
    assert git(world.keep, "status", "--porcelain") == ""

    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(b"%PDF")
    world("create", "doc", str(pdf), "--no-edit", "--draft")
    toml = world.site / "docs/p/doc.toml"
    assert tomllib.loads(toml.read_text())["draft"] is True
    assert world("publish", "p", "--no-deploy", "--no-commit").exit_code == 0
    assert "draft" not in tomllib.loads(toml.read_text())
    (world.site / "docs/p/p.pdf").unlink()
    assert "without its p.pdf" in world("publish", "p", "--no-deploy").output


def test_pull_created_file(world, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("one")
    world("create", "artifact", str(page), "--no-edit", "--title", "Mine")
    item = world.site / "artifacts/a"
    page.write_text("two")
    out = world("pull", "a")
    assert out.exit_code == 0 and (item / "a.html").read_text() == "two", out.output
    # From elsewhere under another name, which is remembered.
    other = tmp_path / "b.html"
    other.write_text("three")
    assert world("pull", "a", "--from", str(other)).exit_code == 0
    data = tomllib.loads((item / "artifact.toml").read_text())
    assert data["entry"] == "b.html" and data["origin"] == str(other) and data["title"] == "Mine"
    assert not (item / "a.html").exists() and (item / "b.html").read_text() == "three"
    other.unlink()
    assert "not a file or directory" in world("pull", "a").output
    assert (item / "b.html").read_text() == "three"

    from myweb.config import load
    add_post(load(tmp_path / "config.toml", world.site), "p")
    assert "was not migrated" in world("pull", "posts/p").output
    assert "was not migrated" in world("pull", "geometry").output
    assert json.loads((world.talk / "talk.json").read_text())["topic"] == "geometry"


def test_ids_and_check_find_org_items(world, tmp_path):
    for slug in ("geometry", "other"):  # the first the name of the talk too
        path = world.site / "content/posts" / slug
        path.mkdir(parents=True)
        (path / f"{slug}.org").write_text(f"#+title: {slug}\n\n* Head of {slug}\n")
    out = world("ids", "geometry", "-n")
    assert out.exit_code == 0 and out.output.split()[0] == "posts/geometry:", out.output
    assert world("ids", "-a", "-n", "-x", "post").output.count("#head-of-") == 2
    assert world("ids", "-a", "-n", "-x", "talks").output == ""
    assert "not both" in world("ids", "other", "-a").output
    assert "name ITEMS" in world("ids", "-x", "posts").output
    for command in ("ids", "check"):
        out = world(command, "geometry", "-x", "talk")
        assert out.exit_code == 1 and "talks/dune/2026/01/02/geometry is not an org item" in out.output
        assert "no item 'other' in domain dune" in world(command, "other", "-D", "dune").output
    assert "CUSTOM_ID" not in (world.site / "content/posts/other/other.org").read_text()


def test_create_date_and_deadline(world):
    assert world("create", "post", "Dated", "-d", "2026-01-02", "--deadline", "2026-03-04", "--no-edit").exit_code == 0
    text = (world.site / "content/posts/dated/dated.org").read_text()
    assert "2026-01-02" in text.partition("\n* ")[0] and "DEADLINE: <2026-03-04" in text
