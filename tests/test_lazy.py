"""That starting the program, as each TAB does, imports little."""

import subprocess
import sys

from myweb import authoring, choices, listing


def test_cli_loads_no_work_modules():
    code = ("import sys, myweb.cli; print(*(n for n, m in sys.modules.items()"
            " if n.startswith('myweb.') and type(m).__name__ != '_LazyModule'))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert set(out.split()) == {f"myweb.{n}" for n in ("cli", "choices", "completers", "completions", "config", "lazy")}


def test_choices_are_those_of_the_modules():
    assert choices.FILE_KINDS == tuple(authoring.FILE_KINDS)
    assert choices.SORTS == tuple(listing.SORTS)
    assert choices.GROUPS == tuple(listing.GROUPS)
    assert choices.COLUMNS == tuple(listing.COLUMNS)
