"""An option's letter means the same in every command."""

from collections import defaultdict

import click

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
        short = [o for o in opt.opts if not o.startswith("--")]
        for name in opt.opts:
            if name.startswith("--") and path != "myweb":  # the general --version is not that of list
                letters[name].add(tuple(short))
                for letter in short:
                    meanings[letter].add(name)
    assert {name: found for name, found in letters.items() if len(found) > 1} == {}
    assert {letter: names for letter, names in meanings.items() if len(names) > 1} == {}
    assert [meanings[c] for c in ("-t", "-T", "-x", "-D")] == [{"--tag"}, {"--title"}, {"--taxon"}, {"--domain"}]
