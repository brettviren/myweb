import json
import shutil
from datetime import date

import pytest

from myweb import migration, talks, talkwork

ORG = "#+title: {title}\n#+setupfile: ~/sync/talks/setup.org\n#+date: 2026-11-20\n* Slide\n{text}\n"


def test_new_and_refreshed(tmp_path):
    setup = tmp_path / "setup.org"
    setup.write_text("#+author: Ann Author\n")
    talk = talkwork.new(tmp_path / "keep", "DUNE", "Geometry Plans", when=date(2026, 12, 1), setupfile=str(setup))
    assert talk == tmp_path / "keep/dune/2026/12/01/geometry-plans"
    data = talkwork.read(talk)
    assert data["draft"] is True and data["authors"] == ["Ann Author"] and data["pdf"] == "geometry-plans.pdf"
    assert f"#+setupfile: {setup}" in (talk / "geometry-plans.org").read_text()
    assert talkwork.talk_dirs(tmp_path / "keep") == [talk]
    with pytest.raises(talkwork.TalkWorkError):
        talkwork.new(tmp_path / "keep", "dune", "Geometry Plans", when=date(2026, 12, 1))

    org = talk / "geometry-plans.org"
    org.write_text(org.read_text().replace("#+title: Geometry Plans", "#+title: Geometry, Planned"))
    data, warnings = talkwork.refreshed(talk)
    assert data["title"] == "Geometry, Planned" and warnings and data["draft"]
    assert talkwork.read(talk)["title"] == "Geometry Plans"  # not written
    (talk / "geometry-plans.pdf").write_bytes(b"%PDF-1.4\n")
    (talk / "geometry-plans.aux").write_text("junk")
    data, warnings = talkwork.refreshed(talk)
    assert not warnings and data["files"] == ["geometry-plans.org", "geometry-plans.pdf"]
    del data["draft"]
    talkwork.write(talk, data)
    assert not talkwork.stale(talk)
    (talk / "geometry-plans.pdf").write_bytes(b"%PDF-1.5\n")
    assert talkwork.stale(talk)


def _migrated(tmp_path):
    old, keep = tmp_path / "old", tmp_path / "keep"
    src = old / "wire-cell/topics/phlex/geom"
    src.mkdir(parents=True)
    (src / "geom.org").write_text(ORG.format(title="Geometry", text="First."))
    (src / "fig.png").write_text("png")
    keep.mkdir()
    state = talks.state(keep)
    inv, _, _ = migration.update(state, old)
    cid = "wire-cell/topics/phlex/geom/geom"
    state.review_path(cid).parent.mkdir(parents=True)
    state.review_path(cid).write_text(json.dumps(
        {"id": cid, "is_talk": True, "owner_is_author": True, "title": "Geometry", "summary": "S.",
         "keywords": [], "problems": [], "topic_slug": "phlex-geometry"}))
    migration.stamp_reviews(state, inv)
    done = migration.migrate(state, old, inv, [cid])
    place = done[0][2]
    assert place == "wire-cell/2026/11/20/phlex-geometry"
    tj = keep / place / "talk.json"
    tj.write_text(tj.read_text().replace('"group": "wire-cell"', '"audience": "both", "group": "wire-cell"'))
    return old, keep, state, src, place


def test_pull_in_place(tmp_path):
    old, keep, state, src, place = _migrated(tmp_path)
    (src / "geom.org").write_text(ORG.format(title="Geometry", text="Second."))
    cid, where = migration.pull(state, old, keep / place)
    assert (cid, where) == ("wire-cell/topics/phlex/geom/geom", place)
    assert "Second." in (keep / place / "geom.org").read_text()
    assert talkwork.read(keep / place)["audience"] == "both"
    # Nothing is left to review or to migrate a second time.
    inv = state.load()
    assert cid not in migration.needs_review(state, inv)
    assert [d for _, s, d in migration.migrate(state, old, inv) if s == "migrated"] == [place]


def test_pull_moved(tmp_path):
    old, keep, state, src, place = _migrated(tmp_path)
    moved = old / "dune/topics/phlex/geom"
    moved.parent.mkdir(parents=True)
    shutil.move(src, moved)
    (moved / "geom.org").write_text(ORG.format(title="Geometry", text="Moved and changed."))
    (moved / "fig.png").unlink()
    (moved / "new.png").write_text("new")
    cid, where = migration.pull(state, old, keep / place, moved)
    assert cid == "dune/topics/phlex/geom/geom"
    assert where == "dune/2026/11/20/phlex-geometry"
    assert not (keep / "wire-cell").exists()
    talk = keep / where
    assert "Moved and changed." in (talk / "geom.org").read_text()
    assert (talk / "new.png").exists() and not (talk / "fig.png").exists()
    data = talkwork.read(talk)
    assert data["group"] == "dune" and data["audience"] == "both" and data["summary"] == "S."
    inv = state.load()
    assert inv["items"]["wire-cell/topics/phlex/geom/geom"]["moved_to"] == cid
    assert cid not in migration.needs_review(state, inv)
    assert [d for _, s, d in migration.migrate(state, old, inv) if s == "migrated"] == [where]


def test_describe_survives_pull(tmp_path):
    old, keep, state, src, place = _migrated(tmp_path)
    written = talkwork.describe(keep, keep / place, summary="Mine.", keywords=["a", "b"])
    assert len(written) == 2
    (src / "geom.org").write_text(ORG.format(title="Geometry", text="Again."))
    migration.pull(state, old, keep / place)
    data = talkwork.read(keep / place)
    assert data["summary"] == "Mine." and data["keywords"] == ["a", "b"]
    # A talk that was never migrated has only its talk.json.
    talk = talkwork.new(keep, "dune", "Fresh", when=date(2026, 12, 2), setupfile=str(tmp_path / "none.org"))
    assert talkwork.describe(keep, talk, summary="New.") == [str(talk / "talk.json")]
    with pytest.raises(talkwork.TalkWorkError):
        talkwork.describe(keep, talk, pages=3)


def test_new_talk_command(site, tmp_path, monkeypatch):
    from click.testing import CliRunner

    from conftest import fake_editor
    from myweb.cli import cli
    keep = tmp_path / "keep"
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n[talks]\ndest = "{keep}"\nsetupfile = "{tmp_path / "none.org"}"\n')
    seen = tmp_path / "seen"
    monkeypatch.setenv("EDITOR", fake_editor(tmp_path, f'echo "$1" > {seen}'))

    def run(*args):
        return CliRunner().invoke(cli, ["-c", str(conf), "create", *args])

    out = run("talk", "Geometry Plans", "-D", "DUNE", "--slug", "geom", "--date", "2026-12-01",
              "-t", "wire-cell", "--summary", "Plans.", "--author", "A. Person", "--visibility", "protected",
              "--access", "dune")
    talk = keep / "dune/2026/12/01/geom"
    assert out.exit_code == 0 and out.output.strip() == str(talk), out.output
    assert seen.read_text().strip() == str(talk / "geom.org")  # the editor opened the source
    data = talkwork.read(talk)
    assert data["group"] == "dune" and data["topic"] == "geom" and data["title"] == "Geometry Plans"
    assert data["keywords"] == ["wire-cell"] and data["summary"] == "Plans." and data["authors"] == ["A. Person"]
    assert data["visibility"] == "protected" and data["access"] == "dune" and data["draft"] is True

    seen.unlink()
    assert run("talks", "Other", "-D", "dune", "--no-edit").exit_code == 0
    assert not seen.exists()
    assert "needs a domain" in run("talk", "No Domain").output
    assert "--draft not for talks" in run("talk", "X", "-D", "d", "--draft").output
