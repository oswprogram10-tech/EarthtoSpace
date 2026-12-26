"""Data packs: definitions from one JSON file, without code. What a mod of data, texts or a new scenario entry is.

    {"pack": "ets.pack", "pack_version": 1, "id": "mod.example", "version": 1, "title": "...", "kernel_api": 1,
     "requires": [], "needs": [], "definitions": [{"kind": "text", "id": "ui.save", "schema": 1, "data": {"ko": "저장"}}]}

A pack becomes a ``ModuleSpec`` with definitions only. It can name nothing to import or run, and an unknown key is refused.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from game.kernel.catalog import Definition
from game.kernel.errors import RegistrationError
from game.kernel.modules import ModuleSpec

MARK, PACK_VERSION, MAX_BYTES = "ets.pack", 1, 16 * 1024 * 1024
_NEED = {"pack": str, "pack_version": int, "id": str, "version": int, "title": str, "kernel_api": int, "definitions": list}
_MAY = {"requires": list, "conflicts": list, "needs": list}
_DEF_NEED, _DEF_MAY = {"kind": str, "id": str, "data": dict}, {"schema": int, "number": int}


def _shape(raw: Any, need: dict, may: dict, what: str) -> dict:
    if type(raw) is not dict:
        raise RegistrationError(f"{what}: not an object")
    fields = {**need, **may}
    bad = sorted((set(need) - set(raw)) | (set(raw) - set(fields)) | {k for k in raw if k in fields and type(raw[k]) is not fields[k]})
    if bad:
        raise RegistrationError(f"{what}: missing, unknown or wrong {bad}")
    return raw


def _no_repeated_keys(items: list) -> dict:
    out = dict(items)
    if len(out) != len(items):
        raise RegistrationError("pack: a key twice in one object")
    return out


def spec_of(raw: Any) -> ModuleSpec:
    p = _shape(raw, _NEED, _MAY, "pack")
    if p["pack"] != MARK or p["pack_version"] != PACK_VERSION:
        raise RegistrationError(f"pack: {p['pack']!r} version {p['pack_version']} is not {MARK} version {PACK_VERSION}")
    lists = {k: p.get(k, []) for k in _MAY}
    if any(type(x) is not str for v in lists.values() for x in v):
        raise RegistrationError("pack: requires, conflicts and needs are lists of text")
    defs = [_shape(d, _DEF_NEED, _DEF_MAY, "pack definition") for d in p["definitions"]]
    return ModuleSpec(
        id=p["id"], version=p["version"], title=p["title"], kernel_api=p["kernel_api"],
        **{k: tuple(v) for k, v in lists.items()},
        provides=tuple(Definition(d["kind"], d["id"], d["data"], p["id"], d.get("number"), d.get("schema", 1)) for d in defs))


def read_pack(path: str | Path) -> ModuleSpec:
    data = Path(path).read_bytes()
    if len(data) > MAX_BYTES:
        raise RegistrationError(f"pack: larger than {MAX_BYTES} bytes")
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_no_repeated_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RegistrationError(f"pack: not readable JSON ({exc})") from exc
    return spec_of(raw)
