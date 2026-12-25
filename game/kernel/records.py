"""The saved record of a module that came after the kernel: one shape for all of them.

    {"version": 3, "accounts": {"fund": 120.0}, "stock": {"47": 5.0}, "data": {...the module's own...}}

``accounts`` is money and ``stock`` goods (good id as text) of the closed system. They stand apart from ``data`` so the host can
count them without asking the module, also in a save whose module is not installed. They change only through the host's ledgers.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import Any

from game.kernel.canon import canonical_json, plain_data_error

KEYS = frozenset({"version", "accounts", "stock", "data"})


def new_record(version: int, data: dict) -> dict:
    return {"version": int(version), "accounts": {}, "stock": {}, "data": data}


def record_errors(records: Any) -> list[str]:
    """Everything wrong with the shape of the records (what is inside ``data`` is judged by the module itself)."""
    if not records:
        return []
    if type(records) is not dict:
        return ["모듈 기록이 사전이 아닙니다"]
    out: list[str] = []
    for mid, rec in records.items():
        if type(mid) is not str or type(rec) is not dict or set(rec) != KEYS:
            out.append(f"모듈 {mid!r}: 기록의 항목이 맞지 않습니다")
            continue
        if type(rec["version"]) is not int or rec["version"] < 1:
            out.append(f"모듈 {mid}: 판 번호가 맞지 않습니다 ({rec['version']!r})")
        for name in ("accounts", "stock"):
            part = rec[name]
            if type(part) is not dict or any(type(k) is not str or type(v) is not float or not math.isfinite(v) or v < 0.0
                                             for k, v in part.items()):
                out.append(f"모듈 {mid}: {name}에 음수이거나 숫자가 아닌 값이 있습니다")
            elif name == "stock" and any(not k.isdecimal() or str(int(k)) != k for k in part):
                out.append(f"모듈 {mid}: stock의 재화 번호가 맞지 않습니다")
        why = "data: 사전이 아닙니다" if type(rec["data"]) is not dict else plain_data_error(rec["data"])
        if why:
            out.append(f"모듈 {mid}: {why}")
    return out


class RecordRules:
    """``BlockRules`` of the one state field that holds all module records."""

    def __init__(self, field: str) -> None:
        self.field = field

    def encode(self, state: Any) -> dict:
        return copy.deepcopy(getattr(state, self.field))

    def decode(self, raw: Any, state: Any) -> dict:
        errs = record_errors(raw)
        if errs:
            raise ValueError("; ".join(errs[:3]))
        return copy.deepcopy(raw)

    def errors(self, state: Any) -> list[str]:
        return record_errors(getattr(state, self.field))

    def hash_update(self, h: Any, state: Any) -> None:
        h.update(b"modules")
        h.update(canonical_json(getattr(state, self.field)))

    def money(self, state: Any) -> float:
        recs = getattr(state, self.field)
        return math.fsum(v for mid in sorted(recs) for _k, v in sorted(recs[mid]["accounts"].items()))

    def goods(self, state: Any) -> Iterator[tuple[int, float]]:
        recs = getattr(state, self.field)
        for mid in sorted(recs):
            for gid, qty in sorted(recs[mid]["stock"].items(), key=lambda x: int(x[0])):
                yield int(gid), qty


def freeze(value: Any) -> Any:
    """A read-only copy: mappings and lists become read-only mappings and tuples, all the way down."""
    if isinstance(value, Mapping):
        return MappingProxyType({k: freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    return value
