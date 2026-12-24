"""An option's letter means the same in every command."""

from collections import defaultdict

import click
from click.testing import CliRunner

from myweb.cli import cli


def options(command, path="myweb"):
    for param in command.params:
        if isinstance(param, click.Option):
            yield path, param
    for name, sub in getattr(command, "commands", {}).items():
        yield from options(sub, f"{path} {name}")


def test_letters():
    letters, meanings = defaultdict(set), defaultdict(set)
    for path, opt in options(cli):
        if path == "myweb completions":  # has the same options in all of my programs
            continue
        short = [o for o in opt.opts if not o.startswith("--")]
        for name in opt.opts:
            if name.startswith("--") and path != "myweb":  # the general --version is not that of list
                letters[name].add(tuple(short))
                for letter in short:
                    meanings[letter].add(name)
    assert {name: found for name, found in letters.items() if len(found) > 1} == {}
    assert {letter: names for letter, names in meanings.items() if len(names) > 1} == {}
    assert [meanings[c] for c in ("-t", "-T", "-x", "-D")] == [{"--tag"}, {"--title"}, {"--taxon"}, {"--domain"}]


def test_completions(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "conf"))
    monkeypatch.delenv("MYWEB_SITE", raising=False)
    # A broken config must not stop completions from being generated.
    bad = tmp_path / "bad.toml"
    bad.write_text("not [valid toml")
    run = CliRunner().invoke

    res = run(cli, ["-c", str(bad), "completions", "-s", "bash"])
    assert res.exit_code == 0, res.output
    assert "_MYWEB_COMPLETE=bash_complete" in res.output

    out = tmp_path / "x" / "_myweb"
    assert run(cli, ["completions", "-s", "zsh", "-o", str(out)]).exit_code == 0
    assert out.read_text().startswith("#compdef myweb")
    res = run(cli, ["completions", "-s", "zsh", "-o", str(out)])
    assert res.exit_code != 0 and "--force" in res.output
    assert run(cli, ["completions", "-s", "zsh", "-o", str(out), "-f"]).exit_code == 0

    res = run(cli, ["completions", "-s", "fish", "-i"])
    path = tmp_path / "conf" / "fish" / "completions" / "myweb.fish"
    assert res.exit_code == 0 and res.output.strip() == str(path)
    assert "fish_complete" in path.read_text()
    assert run(cli, ["completions", "-s", "zsh", "-i"]).exit_code != 0
    assert run(cli, ["completions", "-s", "bash", "-i", "-o", str(out)]).exit_code != 0
