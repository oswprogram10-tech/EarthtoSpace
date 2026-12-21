"""Strict reader for NAIF text kernels (PCK, FK, LSK): only proper ``\\begindata`` blocks count.

Rules (NAIF "Kernel Required Reading", text kernel format), enforced strictly so that documentation can never
leak into the data:

* A block marker is a line that holds ``\\begindata`` or ``\\begintext`` and nothing else (surrounding blanks
  allowed). A line that merely starts with the marker word ("\\begindata token. In order ...") is text.
* Everything before the first ``\\begindata`` and inside ``\\begintext`` blocks is ignored.
* Inside a data block every token must be part of ``NAME = value`` / ``NAME += value`` with value a number
  (``D``/``E`` exponents), a quoted string (``''`` escapes a quote), an ``@`` date, or a parenthesised list of
  those (which may span lines). Anything else raises ``TextKernelError``.
* A variable holds either numbers (``@`` dates count as numbers) or quoted strings, never both.
* A later ``=`` replaces an earlier value, ``+=`` appends (as in SPICE).
* ``load_text_kernel(..., kind="PCK")`` also requires the ``KPL/<kind>`` id word on the first line.
"""

from __future__ import annotations

import re
from pathlib import Path


class TextKernelError(ValueError):
    pass


_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_/\-.:]{0,31}$")
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][+-]?\d+)?$")
_LEX = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<op>\+=|=)|(?P<lp>\()|(?P<rp>\))|(?P<comma>,)|(?P<word>[^\s,()='][^\s,()=]*))")

_BEGIN_DATA = "\\begindata"
_BEGIN_TEXT = "\\begintext"


def _data_blocks(text: str) -> list[tuple[int, str]]:
    """(line number, line) pairs that lie inside proper data blocks."""
    out: list[tuple[int, str]] = []
    in_data = False
    for no, line in enumerate(text.splitlines(), start=1):
        s = line.strip()
        if s == _BEGIN_DATA:
            in_data = True
            continue
        if s == _BEGIN_TEXT:
            in_data = False
            continue
        if in_data:
            out.append((no, line))
    return out


def _tokens(lines: list[tuple[int, str]]):
    for no, line in lines:
        pos = 0
        while pos < len(line):
            if not line[pos:].strip():
                break
            m = _LEX.match(line, pos)
            if m is None or m.end() == pos:
                raise TextKernelError(f"line {no}: cannot read {line[pos:].strip()[:40]!r}")
            pos = m.end()
            kind = m.lastgroup
            yield no, kind, m.group(kind)


def _value(no: int, kind: str, tok: str):
    if kind == "str":
        return tok[1:-1].replace("''", "'")
    if kind == "word":
        if tok.startswith("@") and len(tok) > 1:
            return tok
        if _NUMBER.match(tok):
            return float(tok.replace("D", "E").replace("d", "e"))
    raise TextKernelError(f"line {no}: {tok!r} is not a number, quoted string or @date")


def _is_char(v) -> bool:
    """Character value? (@dates are numeric in SPICE: they become seconds past J2000.)"""
    return isinstance(v, str) and not v.startswith("@")


def parse_text_kernel(text: str) -> dict[str, list]:
    toks = list(_tokens(_data_blocks(text)))
    out: dict[str, list] = {}
    i = 0
    while i < len(toks):
        no, kind, name = toks[i]
        if kind != "word" or not _NAME.match(name):
            raise TextKernelError(f"line {no}: expected a variable name, got {name!r}")
        if i + 1 >= len(toks) or toks[i + 1][1] != "op":
            raise TextKernelError(f"line {no}: {name!r} is not followed by = or +=")
        op = toks[i + 1][2]
        i += 2
        if i >= len(toks):
            raise TextKernelError(f"line {no}: {name} has no value")
        vno, vkind, vtok = toks[i]
        if vkind == "lp":
            vals: list = []
            i += 1
            while True:
                if i >= len(toks):
                    raise TextKernelError(f"line {vno}: unclosed '(' in {name}")
                tno, tkind, ttok = toks[i]
                i += 1
                if tkind == "rp":
                    break
                if tkind == "comma":
                    continue
                vals.append(_value(tno, tkind, ttok))
        else:
            vals = [_value(vno, vkind, vtok)]
            i += 1
        if not vals:
            raise TextKernelError(f"line {vno}: {name} has an empty value list")
        if len({_is_char(v) for v in vals}) > 1:
            raise TextKernelError(f"line {vno}: {name} mixes numbers and strings")
        if op == "+=" and name in out:
            if _is_char(out[name][0]) != _is_char(vals[0]):
                raise TextKernelError(f"line {vno}: {name} += changes the value type")
            out[name] = out[name] + vals
        else:
            out[name] = vals
    return out


def parse_text_kernel_checked(text: str, kind: str) -> dict[str, list]:
    """parse_text_kernel plus the ``KPL/<kind>`` id word on the first line."""
    first = text.splitlines()[0].strip() if text else ""
    if first != f"KPL/{kind}":
        raise TextKernelError(f"first line {first[:20]!r} is not 'KPL/{kind}'")
    return parse_text_kernel(text)


def load_text_kernel(path: str | Path, kind: str | None = None) -> dict[str, list]:
    text = Path(path).read_text(encoding="latin-1")
    return parse_text_kernel(text) if kind is None else parse_text_kernel_checked(text, kind)
