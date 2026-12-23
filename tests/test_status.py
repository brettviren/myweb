from datetime import date

from click.testing import CliRunner

from conftest import add_post
from myweb import status, talkwork
from myweb.cli import cli
from myweb.config import load


def _world(site, tmp_path):
    keep = tmp_path / "keep"
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n[talks]\ndest = "{keep}"\n')
    cfg = load(conf, site)
    add_post(cfg, "a-post")
    draft = talkwork.new(keep, "dune", "Draft Talk", when=date(2026, 1, 2), setupfile=str(tmp_path / "x"),
                         attrs={"keywords": ["geo"]})
    (draft / "draft-talk.org").write_text("#+title: Draft Talk\n* TODO Slides\nDEADLINE: <2026-01-01 Thu>\nsome words here\n")
    done = talkwork.new(keep, "dune", "Given Talk", when=date(2025, 1, 2), setupfile=str(tmp_path / "x"))
    data = talkwork.read(done)
    data.pop("draft")
    talkwork.write(done, data)
    art = site / "artifacts/field"
    art.mkdir(parents=True)
    (art / "artifact.toml").write_text('title = "Field"\ndraft = true\ntags = ["geo"]\n')
    return cfg, conf


def test_talks_and_artifacts_are_listed(site, tmp_path):
    cfg, conf = _world(site, tmp_path)
    names = [r.name for r in status.rows(cfg)]
    # The deadline first, then by age.
    assert names[0] == "talks/dune/2026/01/02/draft-talk"
    assert "artifacts/field" in names and "talks/dune/2025/01/02/given-talk" not in names
    talk = status.rows(cfg, ["talk"])[0]
    assert talk.draft and talk.todo == "TODO" and talk.deadline == date(2026, 1, 1) and talk.words > 0
    assert talk.audience == "work"  # the talks default
    every = {r.name for r in status.rows(cfg, ["talks"], drafts_only=False)}
    assert every == {"talks/dune/2026/01/02/draft-talk", "talks/dune/2025/01/02/given-talk"}
    assert {r.name for r in status.rows(cfg, tag="geo")} == {"talks/dune/2026/01/02/draft-talk", "artifacts/field"}

    out = CliRunner().invoke(cli, ["-c", str(conf), "status", "-x", "talks"])
    assert out.exit_code == 0 and "talks/dune/2026/01/02/draft-talk  Draft Talk" in out.output
    out = CliRunner().invoke(cli, ["-c", str(conf), "status", "-x", "nonesuch"])
    assert out.exit_code == 1 and "unknown taxon" in out.output
    out = CliRunner().invoke(cli, ["-c", str(conf), "status", "-D", "dune"])
    assert "draft-talk" in out.output and "artifacts/field" not in out.output
    assert "no drafts" in CliRunner().invoke(cli, ["-c", str(conf), "status", "-D", "other"]).output
