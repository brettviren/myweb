from datetime import date

import pytest
from click.testing import CliRunner

from conftest import add_post, git
from myweb import talkwork
from myweb.cli import cli
from myweb.config import load


@pytest.fixture
def world(site, tmp_path, monkeypatch):
    """A site with two posts and a talks dataset with a talk, all committed,
    then a change to each post and the talk.  run() runs myweb."""
    keep = tmp_path / "keep"
    keep.mkdir()
    git(keep, "init", "-q", "-b", "main")
    for repo in (site, keep):
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "user.name", "Test")
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n[talks]\ndest = "{keep}"\n')
    cfg = load(conf, site)
    a, b = add_post(cfg, "a", draft="true"), add_post(cfg, "b")
    talk = talkwork.new(keep, "dune", "Talk", when=date(2026, 1, 2), setupfile=str(tmp_path / "x"))
    for repo in (site, keep):
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "start")
    (a / "fig.svg").write_text("<svg/>")
    (b / "b.org").write_text((b / "b.org").read_text() + "\nmore\n")
    (talk / "notes.org").write_text("* notes\n")
    (site / "myweb.toml").write_text((site / "myweb.toml").read_text() + "\n")  # not of an item

    def run(*args):
        return CliRunner().invoke(cli, ["-c", str(conf), *args])

    run.site, run.keep, run.talk = site, keep, talk
    return run


def dirty(repo):
    return sorted(git(repo, "status", "--porcelain", "--untracked-files=all").splitlines())


def test_status_flags_uncommitted(world):
    out = world("status")
    lines = out.output.splitlines()
    assert lines[0].split() == ["FLAGS", "DEADLINE", "TODO", "WORDS", "FIGS", "CHANGED", "AUDIENCE", "ITEM", "TITLE"]
    assert any(l[:3] in ("D-U", "DSU") and " posts/a " in l for l in lines)
    out = world("status", "-u")
    names = {l.split()[-2] for l in out.output.splitlines()[1:]}
    assert names == {"posts/a", "posts/b", "talks/dune/2026/01/02/talk"}


def test_commit_items_only(world):
    out = world("commit", "a", "talk", "-n")
    assert out.exit_code == 0 and "fig.svg" in out.output and "notes.org" in out.output
    assert len(dirty(world.site)) == 3  # dry run
    out = world("commit", "a", "talk")
    assert out.exit_code == 0, out.output
    assert "committed: myweb commit: posts/a" in out.output
    assert dirty(world.site) == [" M content/posts/b/b.org", " M myweb.toml"]
    assert dirty(world.keep) == []
    assert git(world.keep, "log", "-1", "--format=%s").strip() == "myweb commit: talks/dune/2026/01/02/talk"
    out = world("status", "-u")
    assert out.output.split("\n")[1].split()[-2] == "posts/b"
    assert world("commit", "a").output.strip() == "nothing to commit"


def test_commit_all(world):
    assert world("commit").exit_code == 1
    assert world("commit", "a", "-a").exit_code == 1
    out = world("commit", "-a", "-m", "everything")
    assert out.exit_code == 0, out.output
    assert dirty(world.site) == [] == dirty(world.keep)
    assert git(world.site, "log", "-1", "--format=%s").strip() == "everything"
    assert world("status", "-u").exit_code == 0 and "no uncommitted items" in world("status", "-u").output
