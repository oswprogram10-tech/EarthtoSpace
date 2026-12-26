"""Save envelopes: which form a game is written in, and which form a file is opened by.

A game with a test setting on is never written as a normal save, because a version or a window without the setting would drop
what it does not know. It gets an envelope of its own. ``SaveKind`` describes one envelope, ``SaveDesk`` holds the three orders
that decide about old files and must not change by accident: which envelope is written when several could be, in which order the
marks of a file are looked at, and in which order the strict second decoding runs.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import msgpack

from game.kernel.errors import RegistrationError


@dataclass(frozen=True)
class SaveKind:
    id: str
    is_payload: Callable[[Any], bool]  # do the marks of the unpacked file say it is of this kind
    unwrap: Callable[[dict, Any], tuple[dict, dict]]  # (envelope, session context) -> (inner save, player record); refuses
    find_player: Callable[[Any, dict], int]  # the player's row by permanent number; refuses
    wanted: Callable[[Any], bool] | None = None  # is this running game written in this kind (None: never written)
    wrap: Callable[[Any, dict], dict] | None = None  # (running game, normal save payload) -> envelope
    marks_raw: Callable[[bytes], bool] | None = None  # a mark anywhere in the raw bytes, also one hidden by a repeated key
    strict_unpack: Callable[[bytes], dict] | None = None  # decodes again and refuses a repeated key
    owns: frozenset[str] = frozenset()  # state blocks that may be in this envelope


@dataclass(frozen=True)
class PlainBlock:
    """A state block that must never lie open in a save: only its own envelope may carry it."""

    field: str
    message: Callable[[Any], str]
    only_without_envelope: bool = False  # True: asked only when the file has no envelope at all (the envelopes check it)


@dataclass(frozen=True)
class SaveDesk:
    write_order: tuple[SaveKind, ...]
    strict_order: tuple[SaveKind, ...]
    read_order: tuple[SaveKind, ...]
    plain: tuple[PlainBlock, ...]

    def __post_init__(self) -> None:
        for name in ("write_order", "strict_order", "read_order"):
            ids = [k.id for k in getattr(self, name)]
            if len(set(ids)) != len(ids):
                raise RegistrationError(f"save desk: a kind twice in {name}")
        if any(k.wanted is None or k.wrap is None for k in self.write_order):
            raise RegistrationError("save desk: a kind in write_order cannot be written")
        if any(k.marks_raw is None or k.strict_unpack is None for k in self.strict_order):
            raise RegistrationError("save desk: a kind in strict_order has no strict decoding")
        if {k.id for k in self.write_order} - {k.id for k in self.read_order}:
            raise RegistrationError("save desk: a kind is written that nothing opens")

    def wrap(self, core: Any, payload: dict) -> dict:
        """The payload in the first envelope the running game wants, or as it is (a normal save)."""
        for kind in self.write_order:
            if kind.wanted(core):
                return kind.wrap(core, payload)
        return payload

    def decode_again(self, payload: Any, raw: bytes) -> Any:
        """The payload, decoded once more with the repeated-key check where the marks of a strict kind are found."""
        for kind in self.strict_order:
            if kind.is_payload(payload) or kind.marks_raw(raw):
                payload = kind.strict_unpack(raw)
        return payload

    def kind_of(self, payload: Any) -> SaveKind | None:
        return next((k for k in self.read_order if k.is_payload(payload)), None)

    def open_block(self, kind: SaveKind | None, payload: Any) -> str | None:
        """Why the (unwrapped) payload is refused because a block lies outside its own envelope, or None."""
        if not isinstance(payload, dict):
            return None
        for p in self.plain:
            if p.field in payload and (kind is None or (not p.only_without_envelope and p.field not in kind.owns)):
                return p.message(payload[p.field])
        return None


class RepeatedKey(ValueError):
    """A map of the file has a key twice; an ordinary decoding would keep one value and drop the other in silence."""


def unpack_strict(raw: bytes) -> Any:
    """msgpack decoding that refuses a repeated key in any map (else equal to the normal decoding)."""

    def pairs(items: list) -> dict:
        out = dict(items)
        if len(out) != len(items):
            seen: set = set()
            raise RepeatedKey(next(k for k, _v in items if k in seen or seen.add(k)))
        return out

    return msgpack.unpackb(raw, raw=False, object_pairs_hook=pairs)


def top_level_marks(raw: bytes, keys: tuple[str, ...]) -> list[tuple[str, Any]]:
    """Every top-level (key, value) with one of ``keys``, repeated ones included; [] for bytes that are no map."""
    out: list[tuple[str, Any]] = []
    try:
        up = msgpack.Unpacker(raw=False, max_buffer_size=max(len(raw), 1))
        up.feed(raw)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if isinstance(key, str) and key in keys:
                out.append((key, up.unpack()))
            else:
                up.skip()
    except Exception:  # noqa: BLE001 - whatever the bytes are, they carry no readable mark
        return out
    return out
