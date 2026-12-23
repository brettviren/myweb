import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from myweb import sync as syncing
from myweb.cli import cli
from myweb.config import Config, ConfigError

pytestmark = [pytest.mark.annex, pytest.mark.skipif(not shutil.which("git-annex"), reason="needs git-annex")]

ATTRIBUTES = "* annex.largefiles=((mimeencoding=binary)and(largerthan=0))\n"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def annex_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "master")
    git(path, "annex", "init", "-q", path.name)
    (path / ".gitattributes").write_text(ATTRIBUTES)
    git(path, "add", ".gitattributes")
    git(path, "commit", "-qm", "attributes")


def commit(repo, files, message="work"):
    for name, data in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data if isinstance(data, bytes) else data.encode())
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


@pytest.fixture(autouse=True)
def identity(monkeypatch, tmp_path):
    for var, val in (("NAME", "T"), ("EMAIL", "t@example.org")):
        monkeypatch.setenv(f"GIT_AUTHOR_{var}", val)
        monkeypatch.setenv(f"GIT_COMMITTER_{var}", val)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("GIT_SSH_COMMAND", "false")  # these peers are local paths


@pytest.fixture
def hokum(tmp_path):
    """A superdataset with subdatasets web and talks, as ~/keep is."""
    root = tmp_path / "hokum" / "keep"
    annex_repo(root)
    for name in ("web", "talks"):
        annex_repo(root / name)
        commit(root / name, {f"{name}.txt": f"first {name}\n", "slides.pdf": b"\x00pdf of " + name.encode()})
    (root / ".gitmodules").write_text("".join(
        f'[submodule "{n}"]\n\tpath = {n}\n\turl = ./{n}\n' for n in ("web", "talks")))
    git(root, "-c", "advice.addEmbeddedRepo=false", "add", "-A")
    git(root, "commit", "-qm", "datasets")
    return root


def settings(root, **peers):
    raw = {"root": str(root), "peer": {n: {"url": str(u)} for n, u in peers.items()}}
    return syncing.settings(Config(site=root, sync=raw))


def sync(st, *specs, **opts):
    """Run a sync, return {(peer, dataset): Result}."""
    out = {}
    for peer, res in syncing.sync(st, syncing.choose_peers(st, list(specs)), syncing.Options(**opts)):
        out[peer.name, res.dataset] = res
    return out


def assert_ok(results):
    bad = {k: r.error or r.conflicts for k, r in results.items() if not r.ok}
    assert not bad, bad


@pytest.fixture
def haiku(hokum, tmp_path):
    """A second host, cloned from the first, with content."""
    st = settings(tmp_path / "haiku" / "keep", hokum=hokum)
    assert_ok(sync(st, "hokum", clone=True))
    return st


def test_clone_brings_everything(hokum, haiku):
    root = haiku.root
    assert (root / "talks/talks.txt").read_text() == "first talks\n"
    assert (root / "web/slides.pdf").read_bytes() == b"\x00pdf of web"  # annexed content, not a pointer
    for rel in ("web", "talks"):
        assert git(root / rel, "symbolic-ref", "--short", "HEAD") == "master"
        assert git(root / rel, "config", "remote.hokum.url") == str(hokum / rel)
    assert git(root, "config", "remote.hokum.url") == str(hokum)
    assert git(root, "status", "--short") == ""


def test_changes_flow_both_ways(hokum, haiku, tmp_path):
    hst = settings(hokum, haiku=haiku.root)
    # New talk, with a PDF, started on haiku and not saved; an edit on hokum.
    (haiku.root / "talks/dune/new").mkdir(parents=True)
    (haiku.root / "talks/dune/new/talk.json").write_text("{}\n")
    (haiku.root / "talks/dune/new/new.pdf").write_bytes(b"\x00new pdf")
    commit(hokum / "web", {"web.txt": "edited on hokum\n"})
    first = sync(haiku, "hokum")
    assert_ok(first)
    assert first["hokum", "talks"].saved and not first["hokum", "web"].saved
    assert first["hokum", "web"].pulled == 1
    assert (haiku.root / "web/web.txt").read_text() == "edited on hokum\n"
    # hokum took in haiku's talk when it syncs, content too.
    second = sync(hst, "haiku")
    assert_ok(second)
    assert second["haiku", "talks"].pulled >= 1 and second["haiku", "."].saved
    assert (hokum / "talks/dune/new/new.pdf").read_bytes() == b"\x00new pdf"
    # And at rest both agree and are clean, the superdataset included.
    assert_ok(sync(haiku, "hokum"))
    for rel in (".", "web", "talks"):
        assert git(haiku.root / rel, "rev-parse", "HEAD") == git(hokum / rel, "rev-parse", "HEAD"), rel
        assert git(hokum / rel, "status", "--short") == "" == git(haiku.root / rel, "status", "--short"), rel
    assert "+" not in git(hokum, "submodule", "status")[:1]


def test_both_sides_advance_a_subdataset(hokum, haiku):
    hst = settings(hokum, haiku=haiku.root)
    (hokum / "talks/a.txt").write_text("a\n")
    (haiku.root / "talks/b.txt").write_text("b\n")
    assert_ok(sync(haiku, "hokum"))
    assert_ok(sync(hst, "haiku"))
    assert_ok(sync(haiku, "hokum"))
    for root in (hokum, haiku.root):
        assert (root / "talks/a.txt").exists() and (root / "talks/b.txt").exists()
    assert git(hokum, "ls-tree", "HEAD", "talks").split()[2] == git(hokum / "talks", "rev-parse", "HEAD")


def test_commit_graph_does_not_make_pointers_conflict(hokum, haiku):
    """git fails to fast-forward a subdataset pointer when the subdataset
    has a commit-graph, unless sync turns commit-graphs off."""
    hst = settings(hokum, haiku=haiku.root)
    for i in range(3):
        commit(haiku.root / "talks", {f"h{i}.txt": f"{i}\n"})
    assert_ok(sync(haiku, "hokum"))  # haiku's top records its talks, sent to hokum
    (hokum / "talks/new-talk.txt").write_text("started on hokum\n")
    assert_ok(sync(hst, "haiku", datasets=["talks"]))
    git(hokum / "talks", "commit-graph", "write", "--reachable")
    res = sync(hst, "haiku")["haiku", "."]
    assert res.ok and not res.conflicts, (res.conflicts, res.error)
    assert not res.notes  # git fast-forwarded it, there was nothing to settle
    assert git(hokum, "ls-tree", "HEAD", "talks").split()[2] == git(hokum / "talks", "rev-parse", "HEAD")


def test_diverged_pointers_take_the_merged_subdataset(hokum, haiku):
    """Each end records its own talks commit, neither containing the
    other; the talks merged here contains both, so the top records it."""
    commit(haiku.root / "talks", {"b.txt": "b\n"})
    git(haiku.root, "commit", "-qam", "haiku's talks")
    commit(hokum / "talks", {"a.txt": "a\n"})
    git(hokum, "commit", "-qam", "hokum's talks")
    assert_ok(sync(haiku, "hokum", direction="push"))
    results = sync(settings(hokum, haiku=haiku.root), "haiku", save=False)
    assert_ok(results)
    assert results["haiku", "."].notes == ["merged subdataset pointers of talks"]
    assert git(hokum, "ls-tree", "HEAD", "talks").split()[2] == git(hokum / "talks", "rev-parse", "HEAD")
    assert git(hokum, "status", "--short") == ""


def test_unsettled_pointer_says_how_to_fix(hokum, haiku):
    """A subdataset that lacks the peer's commit can not settle its pointer."""
    commit(haiku.root / "talks", {"b.txt": "b\n"})
    git(haiku.root, "commit", "-qam", "haiku's talks")
    commit(hokum / "talks", {"a.txt": "a\n"})
    git(hokum, "commit", "-qam", "hokum's talks")
    assert_ok(sync(haiku, "hokum", direction="push"))
    res = sync(settings(hokum, haiku=haiku.root), "haiku", datasets=["."])["haiku", "."]
    assert res.conflicts == ["talks"] and not res.ok
    (c,) = res.details
    assert "subdataset talks" in c.what and "neither contains the other" in c.what
    assert c.fix == [f"sync talks first, it lacks haiku's {git(haiku.root / 'talks', 'rev-parse', 'HEAD')[:8]}: "
                     "myweb sync haiku --dataset talks, then sync again"]
    assert git(hokum, "status", "--short") == ""


def test_conflicts_are_undone_unless_told(hokum, haiku):
    (hokum / "talks/talks.txt").write_text("hokum's line\n")
    (haiku.root / "talks/talks.txt").write_text("haiku's line\n")
    assert_ok(sync(settings(hokum, haiku=haiku.root), "haiku", datasets=["talks"], direction="push"))  # hokum saved, sent
    res = sync(haiku, "hokum", datasets=["talks"])["hokum", "talks"]
    assert res.conflicts == ["talks.txt"] and not res.ok and not res.resolved
    assert [(c.path, c.what) for c in res.details] == [("talks.txt", "changed here and on hokum")]
    assert "--on-conflict ours" in res.fix[0] and "git merge hokum/master" in res.fix[1]
    repo = haiku.root / "talks"
    assert git(repo, "status", "--short") == "" and (repo / "talks.txt").read_text() == "haiku's line\n"
    assert subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", "MERGE_HEAD"]).returncode == 1

    res = sync(haiku, "hokum", datasets=["talks"], on_conflict="theirs")["hokum", "talks"]
    assert res.ok and res.resolved and res.conflicts == ["talks.txt"], res
    assert (repo / "talks.txt").read_text() == "hokum's line\n"
    assert_ok(sync(settings(hokum, haiku=haiku.root), "haiku", datasets=["talks"]))
    assert (hokum / "talks/talks.txt").read_text() == "hokum's line\n"  # and ours is sent: no divergence


def test_ours_wins_on_request(hokum, haiku):
    (hokum / "talks/talks.txt").write_text("hokum's line\n")
    (haiku.root / "talks/talks.txt").write_text("haiku's line\n")
    assert_ok(sync(settings(hokum, haiku=haiku.root), "haiku", datasets=["talks"], direction="push"))
    assert_ok(sync(haiku, "hokum", datasets=["talks"], on_conflict="ours"))
    assert (haiku.root / "talks/talks.txt").read_text() == "haiku's line\n"


def test_dry_run_changes_nothing(hokum, haiku):
    (haiku.root / "talks/new.txt").write_text("x\n")
    before = git(haiku.root / "talks", "rev-parse", "HEAD")
    res = sync(haiku, "hokum", dry_run=True)
    assert "would save its changes" in res["hokum", "talks"].notes
    assert git(haiku.root / "talks", "rev-parse", "HEAD") == before
    assert (haiku.root / "talks/new.txt").exists() and git(haiku.root / "talks", "status", "--short")


def test_directions_and_datasets(hokum, haiku):
    hst = settings(hokum, haiku=haiku.root)
    commit(hokum / "web", {"w.txt": "w\n"})
    (haiku.root / "web/h.txt").write_text("h\n")
    res = sync(haiku, "hokum", datasets=["web"], direction="pull")
    assert set(res) == {("hokum", "web")}
    assert (haiku.root / "web/w.txt").exists()
    assert not (hokum / "web/h.txt").exists()
    # Pushed, it waits on hokum's side as a synced branch until hokum syncs.
    assert_ok(sync(haiku, "hokum", datasets=["web"], direction="push"))
    assert git(hokum / "web", "show", "synced/master:h.txt") == "h"
    assert not (hokum / "web/h.txt").exists()
    assert_ok(sync(hst, "haiku", datasets=["web"], direction="pull"))
    assert (hokum / "web/h.txt").exists()


def test_unreachable_peer_does_not_stop_the_others(hokum, haiku, tmp_path):
    st = settings(haiku.root, hokum=hokum, gone=tmp_path / "nowhere")
    res = sync(st)
    assert "cannot reach" in res["gone", ""].error and not res["gone", ""].ok
    assert res["hokum", "."].ok


def test_detached_head_is_reported(hokum, haiku):
    git(haiku.root / "web", "checkout", "-q", "--detach")
    res = sync(haiku, "hokum")
    assert "no branch" in res["hokum", "web"].error and res["hokum", "talks"].ok


def test_uninstalled_dataset_is_skipped_without_clone(hokum, tmp_path):
    st = settings(tmp_path / "h2" / "keep", hokum=hokum)
    assert_ok(sync(st, "hokum", clone=True, datasets=["talks"]))
    assert not (st.root / "web/.git").exists() and (st.root / "talks/.git").exists()
    res = sync(st, "hokum")
    assert "not installed" in res["hokum", "web"].notes[0] and res["hokum", "web"].ok


def test_no_clone_without_asking(hokum, tmp_path):
    res = sync(settings(tmp_path / "h3" / "keep", hokum=hokum), "hokum")
    assert "--clone" in res["hokum", ""].error


def test_lock_refuses_a_second_sync(tmp_path):
    with syncing.lock():
        with pytest.raises(syncing.SyncError, match="another"):
            with syncing.lock():
                pass


def test_cli_one_off_peer_and_exit_status(hokum, haiku, tmp_path):
    conf = tmp_path / "haiku.toml"
    conf.write_text(f'site = "{tmp_path}/no-site"\n[sync]\nroot = "{haiku.root}"\n')
    runner = CliRunner()
    (haiku.root / "talks/n.txt").write_text("n\n")
    out = runner.invoke(cli, ["-c", str(conf), "sync", str(hokum), "--no-commit"])
    assert out.exit_code == 0 and "saved" not in out.output, out.output
    assert git(haiku.root / "talks", "status", "--porcelain") == "?? n.txt"
    out = runner.invoke(cli, ["-c", str(conf), "sync", str(hokum)])  # a path is a URL
    assert out.exit_code == 0, out.output
    assert "saved" in out.output and "(" + str(hokum) + ")" in out.output
    (haiku.root / "talks/talks.txt").write_text("1\n")
    commit(hokum / "talks", {"talks.txt": "2\n"})
    runner.invoke(cli, ["-c", str(conf), "sync", str(hokum), "--dataset", "talks", "--push"])
    out = runner.invoke(cli, ["-c", str(conf), "sync", str(hokum), "--dataset", "talks"])
    assert out.exit_code == 1 and "talks.txt" in out.output and "merge undone" in out.output
    out = runner.invoke(cli, ["-c", str(conf), "sync"])
    assert out.exit_code == 1 and "no peers" in out.output


def test_cli_clone_on_a_new_host(hokum, tmp_path):
    root = tmp_path / "new" / "keep"
    conf = tmp_path / "new.toml"
    conf.write_text(f'site = "{root}/web"\n[sync]\nroot = "{root}"\n')  # no myweb.toml there yet
    out = CliRunner().invoke(cli, ["-c", str(conf), "sync", "--clone", str(hokum)])
    assert out.exit_code == 0, out.output
    assert (root / "web/slides.pdf").read_bytes() == b"\x00pdf of web"
    assert "[sync.peer." in out.output  # how to make it permanent


def test_settings_and_peers(tmp_path):
    cfg = Config(site=tmp_path, sync={
        "root": "~/k", "content": False, "on_conflict": "ours",
        "peer": {"haiku": {"url": "haiku:keep", "datasets": ["talks"], "content": True, "annex_shell": "~/bin/s"}}})
    st = syncing.settings(cfg)
    assert str(st.root).endswith("/k") and st.content is False and st.on_conflict == "ours"
    peer = st.peers["haiku"]
    assert (peer.url, peer.datasets, peer.content) == ("haiku:keep", ["talks"], True)
    assert peer.dataset_url(".") == "haiku:keep" and peer.dataset_url("talks") == "haiku:keep/talks"
    assert [p.name for p in syncing.choose_peers(st, [])] == ["haiku"]
    one_off = syncing.choose_peers(st, ["bv@box.example.org:keep", "ssh://other/home/bv/keep"])
    assert [p.name for p in one_off] == ["box-example-org", "other"]
    assert syncing.peer_name("/mnt/usb/keep") == "path-mnt-usb-keep"
    with pytest.raises(ConfigError, match="unknown peer"):
        syncing.choose_peers(st, ["nobody"])
    for bad in ({"on_conflict": "merge"}, {"content": "yes"}, {"peer": {"x": {}}}, {"datasets": "talks"}):
        with pytest.raises(ConfigError):
            syncing.settings(Config(site=tmp_path, sync=bad))
