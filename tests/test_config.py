import pytest

from myweb import sync as syncing
from myweb.config import Config, ConfigError, host_name, load


@pytest.fixture
def conf(tmp_path, site):
    """A user config file shared by hosts, and a function to load it as a host."""
    path = tmp_path / "config.toml"
    path.write_text(f'''site = "{site}"
publish_targets = ["local"]
[emacs]
command = "emacs"
client = ["emacsclient", "-s", "/tmp/shared"]
[sync]
content = true
[sync.peer.hokum]
url = "hokum:keep"
[sync.peer.haiku]
url = "haiku:keep"
''')

    def as_host(host, **env):
        return load(path, env={"MYWEB_HOST": host, **env})

    as_host.path = path
    return as_host


def test_host_name():
    assert host_name({"MYWEB_HOST": "box.example.org"}) == "box"
    assert host_name({}) and "." not in host_name({})


def test_override_for_this_host_only(conf):
    conf.path.with_name("config-haiku.toml").write_text('''publish_targets = ["local", "work"]
[emacs]
client = ["emacsclient", "-s", "/tmp/haiku"]
[sync.peer.hokum]
datasets = ["talks"]
''')
    shared = conf("hokum")
    assert shared.publish_targets == ["local"] and shared.host == "hokum"
    assert shared.emacsclient == ["emacsclient", "-s", "/tmp/shared"]
    mine = conf("haiku")
    assert mine.host == "haiku"
    assert mine.publish_targets == ["local", "work"]  # a value is replaced,
    assert mine.emacsclient == ["emacsclient", "-s", "/tmp/haiku"]
    assert mine.emacs == "emacs"  # a table is merged into,
    assert mine.sync["content"] is True and mine.sync["peer"]["hokum"] == {"url": "hokum:keep", "datasets": ["talks"]}
    assert mine.sync["peer"]["haiku"] == {"url": "haiku:keep"}


def test_override_without_a_shared_file(tmp_path, site):
    (tmp_path / "config-box.toml").write_text(f'site = "{site}"\npublish_targets = ["x"]\n')
    assert load(tmp_path / "config.toml", env={"MYWEB_HOST": "box"}).publish_targets == ["x"]


def test_bad_override_is_reported(conf):
    conf.path.with_name("config-haiku.toml").write_text("publish_targets = \n")
    with pytest.raises(ConfigError, match="config-haiku.toml"):
        conf("haiku")
    conf("hokum")  # other hosts do not read it


def test_a_host_is_not_its_own_peer(conf):
    for host, other in (("hokum", "haiku"), ("haiku", "hokum")):
        st = syncing.settings(conf(host))
        assert st.me == host
        assert [p.name for p in syncing.choose_peers(st, [])] == [other]
        with pytest.raises(ConfigError, match="is this host"):
            syncing.choose_peers(st, [host])
        with pytest.raises(ConfigError, match="is this host"):
            syncing.choose_peers(st, [f"{host}:keep"])  # a one-off URL of itself
        assert [p.name for p in syncing.choose_peers(st, [other])] == [other]
    # With only itself listed, there is nothing to do, and it says why.
    st = syncing.settings(Config(site=conf.path, host="hokum", sync={"peer": {"hokum": {"url": "hokum:keep"}}}))
    with pytest.raises(ConfigError, match=r"no peers.*hokum is this host"):
        syncing.choose_peers(st, [])


def test_self_overrides_the_host_name(conf):
    cfg = conf("laptop-17")
    cfg.sync["self"] = "haiku"
    st = syncing.settings(cfg)
    assert [p.name for p in syncing.choose_peers(st, [])] == ["hokum"]
