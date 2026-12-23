"""What the game really did with every cargo that ended, one record per cargo id (diagnosis only, ETS-M5B-PAID-PRESTOCK-R2).

A row of the cargo table is used again in the very week its cargo ends (stage 1 settles, stage 4 sends), so whoever looks at the
table at the end of a week finds the id of the NEXT cargo there. The records below are therefore taken around stage 1 itself: the
table is read before it, the real stage 1 runs, and what ended is written down before any facility or resident can use it.

  nominal    what was sent and paid for
  accepted   what the store really took in (a general good goes to the market of the region: all of it)
  overflow   landed, but the full store had no room
  lost       the leg was closed: nothing landed, the price went back to the buyer (``refund``)
  paid_out   what the seller got for a cargo that landed, whether or not it fitted

Nothing is changed: stage 1 gets the same state and its flags are handed on. The records are added up and compared with what the
stage did to the stores, the treasuries and the week's loss and use counters; a difference, or an id that ends twice, is an error.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

import numpy as np

import game.core.engine as engine
from game.core.constants import (
    ESCROW_DELIVERED, ESCROW_IN_TRANSIT, ESCROW_LOST, GENERAL_GOOD_END, LOCAL_INFRA_START, OWNER_COUNTRY, STOCKPILE_OFFSET,
)

DELIVERED, LOST = "DELIVERED", "LOST"


@dataclass(frozen=True, slots=True)
class Receipt:
    id: int
    slot: int
    week: int
    status: str
    origin: int
    dest: int
    good: int
    nominal: float
    accepted: float
    overflow: float
    lost: float
    price: float
    paid_out: float
    refund: float

    def row(self) -> dict:
        return asdict(self)


class Receipts:
    """``with Receipts(state) as r: core.step_week()``; several may be open at once, each sees its own state only."""

    def __init__(self, state) -> None:
        self.state, self.ended, self.week, self.errors = state, {}, [], []
        self.ms = 0.0  # time the writing down itself took this week, to be left out of any timing of the game

    # ---------------------------------------------------------------------------------------- around the real stage 1
    def open(self) -> "Receipts":
        if self not in _OPEN:
            _OPEN.append(self)
        if engine.stage1_clear_escrows is not _around:
            _REAL.append(engine.stage1_clear_escrows)
            engine.stage1_clear_escrows = _around
        self.week, self.ms = [], 0.0
        return self

    def close(self) -> None:
        if self in _OPEN:
            _OPEN.remove(self)
        if not _OPEN and engine.stage1_clear_escrows is _around:
            engine.stage1_clear_escrows = _REAL.pop()

    __enter__ = open

    def __exit__(self, *_a) -> None:
        self.close()

    def _before(self) -> dict:
        st = self.state
        at = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        cols = {n: getattr(st, "escrow_" + n)[at].copy()
                for n in ("cargo_id", "origin_region", "dest_region", "good_id", "qty", "amount_money", "buyer_entity_id", "seller_entity_id")}
        return {"at": at, "store": st.region_stockpile.copy(), "cash": st.country_treasury.copy(),
                "used": st.tick_goods_consumed.copy(), "gone": st.tick_goods_lost.copy(), **cols}

    def _after(self, was: dict) -> None:
        st, week = self.state, int(self.state.current_week)
        store, cash, used, gone = was["store"], was["cash"], was["used"], was["gone"]
        status = st.escrow_status[was["at"]]
        over = np.flatnonzero(status != ESCROW_IN_TRANSIT)
        # the stage settles region by region and, within one, row by row: with little room left the order decides who fits
        for k in sorted(over.tolist(), key=lambda k: (int(was["dest_region"][k]), int(was["at"][k]))):
            cid, r, g = int(was["cargo_id"][k]), int(was["dest_region"][k]), int(was["good_id"][k])
            qty, price = float(was["qty"][k]), float(was["amount_money"][k])
            landed = int(status[k]) == ESCROW_DELIVERED
            took = 0.0
            if landed and STOCKPILE_OFFSET <= g < LOCAL_INFRA_START:
                cap = float(st.region_stockpile_max[r, g - STOCKPILE_OFFSET])
                took = min(qty, max(0.0, cap - float(store[r, g - STOCKPILE_OFFSET]))) if cap > 0.0 else qty
                store[r, g - STOCKPILE_OFFSET] += took
                used[g] += qty - took
            elif landed:
                took = qty if g < GENERAL_GOOD_END else 0.0
            elif int(status[k]) == ESCROW_LOST:
                gone[g] += qty
            else:
                self.errors.append(f"W{week} cargo {cid} ended with status {int(status[k])}")
            owner = int(was["seller_entity_id" if landed else "buyer_entity_id"][k])
            if (owner >> 56) & 0xFF == OWNER_COUNTRY:
                cash[owner & 0xFFFFFFFF] += price
            if int(st.escrow_cargo_id[was["at"][k]]) != cid:
                self.errors.append(f"W{week} row {int(was['at'][k])} changed its cargo inside stage 1")
            if cid in self.ended:
                self.errors.append(f"W{week} cargo {cid} ended twice")
            rec = Receipt(cid, int(was["at"][k]), week, DELIVERED if landed else LOST, int(was["origin_region"][k]), r, g, qty, took,
                          qty - took if landed else 0.0, 0.0 if landed else qty, price, price if landed else 0.0, 0.0 if landed else price)
            self.ended[cid] = rec
            self.week.append(rec)
        for what, mine, real in (("stores", store, st.region_stockpile), ("treasuries", cash, st.country_treasury),
                                 ("goods used", used, st.tick_goods_consumed), ("goods lost", gone, st.tick_goods_lost)):
            if not np.allclose(mine, real, rtol=1e-9, atol=1e-6):
                self.errors.append(f"W{week} {what}: the records do not add up to what stage 1 did")


_OPEN: list[Receipts] = []
_REAL: list = []


def _around(state):
    t0 = time.perf_counter()
    mine = [(r, r._before()) for r in _OPEN if r.state is state]
    t1 = time.perf_counter()
    flags = _REAL[-1](state)
    t2 = time.perf_counter()
    for r, was in mine:
        r._after(was)
        r.ms += (t1 - t0 + time.perf_counter() - t2) * 1e3
    return flags


def totals(rows) -> dict:
    """Over receipts of any kind of cargo; ``positive``: landed and at least partly taken in."""
    rows = list(rows)
    down = [x for x in rows if x.status == DELIVERED]
    return {"ended": len(rows), "landed": len(down), "positive": sum(x.accepted > 0.0 for x in down),
            "landed_full_store": sum(x.accepted <= 0.0 for x in down), "lost": len(rows) - len(down),
            **{k: round(sum(getattr(x, a) for x in rows), 6) for k, a in (
                ("nominal", "nominal"), ("accepted", "accepted"), ("overflow", "overflow"), ("lost_qty", "lost"),
                ("paid_out", "paid_out"), ("refund", "refund"))}}
