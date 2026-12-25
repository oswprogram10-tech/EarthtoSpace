"""State blocks: parts of the state that exist only while the module that owns them is on.

A block is one field of the host state that holds a dict. Empty = OFF: it is not hashed, not saved, not checked and costs
nothing, so a game without the module has the hash and the save bytes of a game that never knew it. The host used to repeat
this rule by hand for every block in the hash, the save, the load, the checks and the money count; here it is written once and
a block is one entry of a ``BlockSet``. The order of the set is part of the hash and of the order of error texts.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from game.kernel.errors import RegistrationError


class BlockRules(Protocol):
    """What the module that owns a block provides (functions of a Python module, or methods of an object)."""

    def encode(self, state: Any) -> dict: ...  # the block as plain data for a save
    def decode(self, raw: Any, state: Any) -> dict: ...  # the block of a save, checked; raises on damage, changes nothing
    def errors(self, state: Any) -> list[str]: ...  # every problem of the block in this state, [] when OFF or sound
    def hash_update(self, h: Any, state: Any) -> None: ...  # feeds the block into the state hash


@dataclass(frozen=True)
class StateBlock:
    id: str  # permanent id of the module, e.g. "economy.farm_pilot"
    field_name: str  # field of the host state
    rules: Callable[[], BlockRules]  # returns the rules; called only when needed, so an unused module is never imported
    label: str | Callable[[Any], str]  # what the damage text calls the block (Korean), or a function of the raw block
    catches: tuple[type[Exception], ...] = (KeyError, TypeError, ValueError)  # what decode raises on a damaged block
    money: Callable[[Any], float] | None = None  # money of the closed system that is kept in the block
    goods: Callable[[Any], Iterable[tuple[int, float]]] | None = None  # goods kept in the block: (good id, quantity)
    views: Mapping[str, Callable[[Any], Any]] = field(default_factory=dict)  # snapshot field -> its read-only view

    def on(self, state: Any) -> bool:
        return bool(getattr(state, self.field_name, None))

    def name_of(self, raw: Any) -> str:
        return self.label(raw) if callable(self.label) else self.label


@dataclass(frozen=True)
class BlockSet:
    """The blocks a host state can carry, in one fixed order."""

    blocks: tuple[StateBlock, ...]
    by_field: dict[str, StateBlock] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        ids = [b.id for b in self.blocks]
        fields = [b.field_name for b in self.blocks]
        for what, names in (("id", ids), ("field", fields)):
            twice = sorted({n for n in names if names.count(n) > 1})
            if twice:
                raise RegistrationError(f"state block {what} registered twice: {', '.join(twice)}")
        object.__setattr__(self, "by_field", {b.field_name: b for b in self.blocks})

    def __iter__(self) -> Iterator[StateBlock]:
        return iter(self.blocks)

    @property
    def fields(self) -> frozenset[str]:
        return frozenset(self.by_field)

    def active(self, state: Any) -> tuple[StateBlock, ...]:
        return tuple(b for b in self.blocks if b.on(state))

    def any_on(self, state: Any) -> bool:
        return any(b.on(state) for b in self.blocks)

    def hash_update(self, h: Any, state: Any) -> None:
        for b in self.blocks:
            if b.on(state):
                b.rules().hash_update(h, state)

    def encode(self, field_name: str, state: Any) -> dict | None:
        """The saved form of one block, or None when it is OFF (nothing is written then)."""
        b = self.by_field[field_name]
        return b.rules().encode(state) if b.on(state) else None

    def decode_into(self, state: Any, payload: dict, fail: Callable[[str], Exception]) -> None:
        """Puts every block of a save into ``state``. A damaged one raises ``fail(text)``; the state is then thrown away."""
        for b in self.blocks:
            raw = payload.get(b.field_name)
            if not raw:
                continue
            try:
                value = b.rules().decode(raw, state)
            except b.catches as exc:
                raise fail(f"{b.name_of(raw)} 저장 블록이 손상되었습니다 ({exc})") from exc
            setattr(state, b.field_name, value)

    def errors(self, state: Any) -> list[str]:
        out: list[str] = []
        for b in self.blocks:
            out.extend(b.rules().errors(state))
        return out

    def add_money(self, total: float, state: Any) -> float:
        for b in self.blocks:
            if b.money is not None and b.on(state):
                total += b.money(state)
        return total

    def add_goods(self, totals: Any, state: Any) -> None:
        for b in self.blocks:
            if b.goods is not None and b.on(state):
                for gid, qty in b.goods(state):
                    totals[gid] += qty

    def views(self, state: Any) -> dict[str, Any]:
        """The read-only views of the blocks that are on, by snapshot field."""
        return {name: make(state) for b in self.blocks if b.on(state) for name, make in b.views.items()}
