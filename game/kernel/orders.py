"""One way in for every order.

Whoever gives it, player or AI, an order is an immutable record that waits in one queue, is sorted by one rule and meets one
handler. The handler either applies it completely (``sheet.done``) or refuses it with a reason code (``sheet.reject``); it has no
other way to answer. An order type nobody registered is refused with ``UNKNOWN_ORDER``, never dropped in silence.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from game.kernel.errors import RegistrationError

UNKNOWN_ORDER = "UNKNOWN_ORDER"
Handler = Callable[["OrderSheet", Any], None]


class OrderSheet:
    """What the handlers of one week write their answers on. A host extends it with its own services."""

    def __init__(self) -> None:
        self.applied: list[Any] = []
        self.rejections: list[tuple[Any, str]] = []

    def done(self, order: Any) -> None:
        self.applied.append(order)

    def reject(self, order: Any, reason: str) -> None:
        self.rejections.append((order, str(reason)))


class OrderDesk:
    """Order type -> handler. Fixed once built."""

    def __init__(self, handlers: Iterable[tuple[type, Handler]]) -> None:
        table: dict[type, Handler] = {}
        for kind, fn in handlers:
            if kind in table:
                raise RegistrationError(f"order type registered twice: {kind.__name__}")
            table[kind] = fn
        self._table: Mapping[type, Handler] = table

    @property
    def types(self) -> frozenset[type]:
        return frozenset(self._table)

    def handler_of(self, kind: type) -> Handler | None:
        """The handler of the type itself, else of the nearest base type (as ``isinstance`` would find it)."""
        for k in kind.__mro__:
            fn = self._table.get(k)
            if fn is not None:
                return fn
        return None

    def run(self, orders: Iterable[Any], sheet: OrderSheet, admit: Callable[[Any], str | None] | None = None) -> None:
        """Handles ``orders`` in the order given. ``admit`` is asked first about each: a reason code refuses it."""
        for order in orders:
            why = admit(order) if admit is not None else None
            if why is None:
                fn = self.handler_of(type(order))
                if fn is not None:
                    fn(sheet, order)
                    continue
                why = UNKNOWN_ORDER
            sheet.reject(order, why)
