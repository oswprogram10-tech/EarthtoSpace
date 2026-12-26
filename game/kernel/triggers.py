"""Conditions as data: when a journal entry, a decision or an event may happen.

    {"all": [{"read": "country.treasury", "is": ">=", "value": 1000.0},
             {"any": [{"read": "country.technology", "of": {"id": "tech.x"}, "is": "==", "value": true},
                      {"not": {"read": "country.at_war", "is": "==", "value": true}}]}]}

``read`` names a value the host offers (``Reader``). A condition can only read, and only through those names, so the same state
gives the same answer on every machine and in a loaded game. ``date_alone`` finds conditions that a date by itself can fulfil.
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

COMPARE = {"==": operator.eq, "!=": operator.ne, ">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}
MAX_DEPTH = 8
Value = bool | int | float | str


@dataclass(frozen=True)
class Reader:
    """One value of the state. ``fn(state, country row, of)``; ``of`` holds the fields named in ``fields``."""

    fn: Callable[[Any, int, Mapping[str, Any]], Value]
    kind: type  # bool, int, float or str
    fields: Mapping[str, type] = field(default_factory=dict)
    is_date: bool = False


def _leaf_error(c: Mapping[str, Any], readers: Mapping[str, Reader]) -> str:
    if set(c) - {"read", "of", "is", "value"} or not {"read", "is", "value"} <= set(c):
        return f"조건의 항목이 맞지 않습니다 {sorted(c)}"
    r = readers.get(c["read"]) if type(c["read"]) is str else None
    if r is None:
        return f"읽을 수 없는 값입니다: {c['read']!r}"
    of = c.get("of", {})
    if type(of) is not dict or set(of) != set(r.fields) or any(type(of[k]) is not t for k, t in r.fields.items()):
        return f"{c['read']}: 대상이 맞지 않습니다 (필요 {sorted(r.fields)})"
    if c["is"] not in COMPARE or (r.kind in (bool, str) and c["is"] not in ("==", "!=")):
        return f"{c['read']}: 비교 {c['is']!r}를 쓸 수 없습니다"
    v = c["value"]
    if not (type(v) in (int, float) and v == v if r.kind in (int, float) else type(v) is r.kind):
        return f"{c['read']}: {r.kind.__name__} 값이 아닙니다 ({v!r})"
    return ""


def condition_error(c: Any, readers: Mapping[str, Reader], depth: int = 0) -> str:
    """Why ``c`` is not a usable condition ("" = it is)."""
    if type(c) is not dict or depth > MAX_DEPTH:
        return "조건이 아니거나 너무 깊습니다"
    if "read" in c:
        return _leaf_error(c, readers)
    if len(c) != 1 or next(iter(c)) not in ("all", "any", "not"):
        return f"조건의 항목이 맞지 않습니다 {sorted(map(str, c))}"
    word, part = next(iter(c.items()))
    if word == "not":
        return condition_error(part, readers, depth + 1)
    if type(part) is not list or not part:
        return f"{word}: 조건 목록이 비어 있습니다"
    return next((e for x in part if (e := condition_error(x, readers, depth + 1))), "")


def holds(c: Mapping[str, Any], readers: Mapping[str, Reader], state: Any, country: int) -> bool:
    if "read" in c:
        return bool(COMPARE[c["is"]](readers[c["read"]].fn(state, country, c.get("of", {})), c["value"]))
    if "not" in c:
        return not holds(c["not"], readers, state, country)
    word = "all" if "all" in c else "any"
    return (all if word == "all" else any)(holds(x, readers, state, country) for x in c[word])


def _outcomes(c: Mapping[str, Any], readers: Mapping[str, Reader]) -> set[bool | None]:
    """What the condition can come to when only the date is known; None = it still depends on something else."""
    if "read" in c:
        return {True, False} if readers[c["read"]].is_date else {None}
    if "not" in c:
        return {None if v is None else not v for v in _outcomes(c["not"], readers)}
    decides = "any" in c  # one True decides an "any", one False an "all"
    out: set[bool | None] = {not decides}
    for part in c["any" if decides else "all"]:
        out = {decides if decides in (a, b) else None if None in (a, b) else not decides
               for a in out for b in _outcomes(part, readers)}
    return out


def date_alone(c: Mapping[str, Any], readers: Mapping[str, Reader]) -> bool:
    """True when some date is enough, whatever the rest of the state is: such an event would be forced, not caused."""
    return True in _outcomes(c, readers)
