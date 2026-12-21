"""Minimal reader for NAIF text kernels (PCK, FK, LSK): only the ``\\begindata`` blocks count.

Supports ``NAME = value`` and ``NAME = ( v1 v2 ... )`` (values separated by blanks or commas), numbers with
``D``/``E`` exponents, quoted strings and ``@``-dates (kept as strings). A later assignment replaces an
earlier one, as in SPICE; ``+=`` appends. No network, no SPICE dependency.
"""

from __future__ import annotations

import re
from pathlib import Path

_TOKEN = re.compile(r"'(?:[^']|'')*'|@[^\s,()]+|[^\s,()]+")


def _value(tok: str):
    if tok.startswith("'"):
        return tok[1:-1].replace("''", "'")
    if tok.startswith("@"):
        return tok
    try:
        return float(tok.replace("D", "E").replace("d", "e"))
    except ValueError:
        return tok


def parse_text_kernel(text: str) -> dict[str, list]:
    data_lines: list[str] = []
    in_data = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("\\begindata"):
            in_data = True
            continue
        if s.startswith("\\begintext"):
            in_data = False
            continue
        if in_data:
            data_lines.append(line)
    out: dict[str, list] = {}
    body = "\n".join(data_lines)
    # split into assignments: NAME (+)= value...
    for m in re.finditer(r"([A-Za-z0-9_/\-]+)\s*(\+?=)\s*(\([^)]*\)|'(?:[^']|'')*'|[^\s]+)", body, re.S):
        name, op, raw = m.group(1), m.group(2), m.group(3)
        if raw.startswith("("):
            vals = [_value(t) for t in _TOKEN.findall(raw[1:-1])]
        else:
            vals = [_value(raw)]
        if op == "+=" and name in out:
            out[name] = out[name] + vals
        else:
            out[name] = vals
    return out


def load_text_kernel(path: str | Path) -> dict[str, list]:
    return parse_text_kernel(Path(path).read_text(encoding="latin-1"))
