"""The one way a content module moves money or goods (ETS-20-E01).

A module never writes a treasury, a wallet or a stockpile: those arrays are locked while it runs. It names two places and an amount;
both sides change together, so nothing is created and nothing lost. Every write is noted, and an order or step that fails puts all
of them back exactly.

    ("treasury", country row)  ("pool", country row)  ("corp", corp row)  ("building", building row)  ("pop", pop row)
    ("own", "name of the account")      money the module itself holds; counted in ``SimState.total_system_money``

Goods move between ("region", region row) and ("own", ""), for the goods regions can store. ``use`` is the only sink: it is booked as
consumption of the week. There is no source here: goods come from production, money from nobody.
"""

from __future__ import annotations

import math
from typing import Any

from game.core.constants import STOCKPILE_COUNT, STOCKPILE_OFFSET
from game.kernel.errors import Refused, WriteDenied
from game.kernel.guard import WriteGuard

Place = tuple[str, Any]
PURSES = {"treasury": "country_treasury", "pool": "country_investment_pool", "corp": "corp_capital", "building": "bldg_cash_reserve",
          "pop": "pop_cash"}
NO_MONEY, NO_GOODS, NO_ROOM, NO_PLACE, BAD_AMOUNT = "LEDGER_NO_MONEY", "LEDGER_NO_GOODS", "LEDGER_NO_ROOM", "LEDGER_NO_PLACE", "LEDGER_BAD_AMOUNT"
REASON_KO = {NO_MONEY: "돈이 모자랍니다", NO_GOODS: "물자가 모자랍니다", NO_ROOM: "창고에 자리가 없습니다", NO_PLACE: "없는 계좌나 창고입니다",
             BAD_AMOUNT: "양은 0보다 큰 숫자여야 합니다"}


class Ledger:
    def __init__(self, state: Any, record: dict, guard: WriteGuard | None) -> None:
        self._state, self._record, self._guard = state, record, guard
        self._undo: list[tuple[Any, Any, float]] = []

    # --- reading ------------------------------------------------------------------------------------
    def _purse(self, place: Place) -> tuple[Any, Any]:
        kind, key = place
        if kind == "own":
            if type(key) is not str or not key:
                raise Refused(NO_PLACE)
            return self._record["accounts"], key
        arr = getattr(self._state, PURSES[kind]) if kind in PURSES else ()
        if type(key) is bool or not (0 <= int(key) < len(arr)):
            raise Refused(NO_PLACE)
        return arr, int(key)

    def _store(self, place: Place, good: int) -> tuple[Any, Any]:
        kind, key = place
        slot = int(good) - STOCKPILE_OFFSET
        if kind == "own":
            return self._record["stock"], str(int(good))
        if kind != "region" or not (0 <= int(key) < self._state.region_stockpile.shape[0]) or not (0 <= slot < STOCKPILE_COUNT):
            raise Refused(NO_PLACE)
        return self._state.region_stockpile, (int(key), slot)

    def money(self, place: Place) -> float:
        store, key = self._purse(place)
        return float(store.get(key, 0.0) if isinstance(store, dict) else store[key])

    def goods(self, place: Place, good: int) -> float:
        store, key = self._store(place, good)
        return float(store.get(key, 0.0) if isinstance(store, dict) else store[key])

    # --- moving -------------------------------------------------------------------------------------
    def _put(self, field: str, store: Any, key: Any, value: float) -> None:
        if self._guard is None:
            raise WriteDenied("원장은 단계와 명령 실행 중에만 움직일 수 있습니다")
        if isinstance(store, dict):
            self._undo.append((store, key, store.get(key, math.nan)))
            store[key] = value
            return
        self._undo.append((store, key, float(store[key])))
        with self._guard.unlocked(field):
            store[key] = value

    @staticmethod
    def _amount(x: float) -> float:
        if type(x) is bool or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0.0:
            raise Refused(BAD_AMOUNT)
        return float(x)

    def pay(self, source: Place, target: Place, amount: float) -> None:
        """Moves money. Refuses (``Refused``) when the source has less; nothing has changed then."""
        amount = self._amount(amount)
        a, i = self._purse(source)
        b, j = self._purse(target)
        have = self.money(source)
        if have < amount:
            raise Refused(NO_MONEY)
        if a is b and i == j:
            return
        got = self.money(target)
        self._put(PURSES.get(source[0], ""), a, i, have - amount)
        self._put(PURSES.get(target[0], ""), b, j, got + amount)

    def ship(self, source: Place, target: Place, good: int, qty: float) -> None:
        """Moves goods between a region's store and the module's own. Refuses when they are not there or do not fit."""
        qty = self._amount(qty)
        if {source[0], target[0]} != {"region", "own"}:
            raise Refused(NO_PLACE)  # region to region is transport: it takes weeks and a route (game.economy.market)
        a, i = self._store(source, good)
        b, j = self._store(target, good)
        have, got = self.goods(source, good), self.goods(target, good)
        if have < qty:
            raise Refused(NO_GOODS)
        if target[0] == "region":
            cap = float(self._state.region_stockpile_max[j])
            if cap > 0.0 and got + qty > cap:
                raise Refused(NO_ROOM)
        self._put("region_stockpile", a, i, have - qty)
        self._put("region_stockpile", b, j, got + qty)

    def use(self, good: int, qty: float) -> None:
        """Uses up goods the module holds; booked as consumption of the week."""
        qty = self._amount(qty)
        have = self.goods(("own", ""), good)
        if have < qty:
            raise Refused(NO_GOODS)
        store, key = self._store(("own", ""), good)
        self._put("", store, key, have - qty)
        used = self._state.tick_goods_consumed
        self._put("tick_goods_consumed", used, int(good), float(used[int(good)]) + qty)

    def undo(self) -> None:
        """Every amount as it was before the first move, bit by bit."""
        for store, key, was in reversed(self._undo):
            if isinstance(store, dict) and math.isnan(was):
                store.pop(key, None)
            else:
                store[key] = was
        self._undo.clear()
