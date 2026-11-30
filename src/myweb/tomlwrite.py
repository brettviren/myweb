"""Writing TOML: what tomllib, which only reads it, lacks.

Values are str, int, float, bool, dates, lists and dicts, as tomllib
reads them.  A dict becomes a table and a list of dicts an array of
tables, and those follow the plain values of their parent.  None has no
TOML form and is left out.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime

BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def key(name: str) -> str:
    return name if BARE.match(name) else json.dumps(name, ensure_ascii=False)


def value(val) -> str:
    """VAL as a TOML value on one line."""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return repr(val)
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    if isinstance(val, (list, tuple)):
        return "[" + ", ".join(value(v) for v in val if v is not None) + "]"
    if isinstance(val, dict):
        return "{" + ", ".join(f"{key(k)} = {value(v)}" for k, v in val.items() if v is not None) + "}"
    raise TypeError(f"no TOML form for {val!r}")


def _is_table_array(val) -> bool:
    return isinstance(val, list) and bool(val) and all(isinstance(v, dict) for v in val)


def dumps(data: dict, path: tuple[str, ...] = ()) -> str:
    """DATA as TOML text, the keys in order but plain values before tables."""
    lines, tables = [], []
    for name, val in data.items():
        if val is None:
            continue
        if (isinstance(val, dict) and val) or _is_table_array(val):
            tables.append((name, val))
        else:
            lines.append(f"{key(name)} = {value(val)}")
    out = "\n".join(lines) + "\n" if lines else ""
    for name, val in tables:
        where = (*path, name)
        head = ".".join(key(p) for p in where)
        for item in val if isinstance(val, list) else [val]:
            brackets = f"[[{head}]]" if isinstance(val, list) else f"[{head}]"
            out += f"\n{brackets}\n" + dumps(item, where)
    return out
