"""ETS-M5B-ROUTE-BOARDING-R3: in which order waiting cargo is asked to board a crowded leg. An experiment, OFF by default.

The cargo rule (``economy.escrow._stage1_advance_multihop_and_mark``) lets food, grain, ice, propellants, fuel, oxygen and water go first and
then everything else; inside each of the two classes it goes by the ROWS of the cargo table. A new cargo takes the first free row, so
its row says nothing about how long it has been waiting: a load sent last week can stand before one sent a year ago.

Two orders to be compared, inside the two classes only:

``BS``  "sent":  as they were sent. The permanent cargo id is given once, in the order of sending, so the id is the order; no two are equal.
``BR``  "ready": as they became ready for the leg they stand before; the same week: as they were sent. While a cargo waits,
        ``escrow_eta_week`` keeps the week it reached this hub (economy.cargo_eta), so this too is known without a new column.

Both keys are columns every save already has: nothing is added to the table or the save but the word in the experiment's block.

The rule itself is not written a second time. ``advance`` hands the SAME function the table in another order and puts the results back
in their rows. Windows, limits of a leg, travel time, the two classes, what is paid and where it lands are its own. As before, a load too
large for the room left lets a smaller one behind it go (nothing is kept free for it). The outlook of rule B runs through ``advance``
too, so what is foreseen and what happens is one rule. Settling landed cargo still goes by rows: it does not decide who boards."""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT
from game.economy.escrow import _stage1_advance_multihop_and_mark
from game.economy.inbound import goes_first

ROWS, SENT, READY = 0, 1, 2
CODES = {"sent": SENT, "ready": READY}


def order_of(state) -> int:
    """ROWS (the normal game) unless this game was started with one of the two candidates."""
    block = state.m5b_route_intake
    return CODES[block["boarding"]] if block and "boarding" in block else ROWS


@njit(fastmath=False, cache=True)
def asked(by, status, cargo_id, eta):
    """Rows of the cargo in flight in the order ``by``; loads with equal keys (never in a sound table) stay in the order of their rows."""
    at = np.flatnonzero(status == ESCROW_IN_TRANSIT)
    if by == SENT or by == READY:
        at = at[np.argsort(cargo_id[at], kind="mergesort")]
    if by == READY:
        at = at[np.argsort(eta[at], kind="mergesort")]
    return at


@njit(fastmath=False, cache=True)
def advance(by, week, status, cargo_id, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, used, flags):
    """The cargo rule for one week, the table gone through in the order ``by``."""
    if by == ROWS:
        _stage1_advance_multihop_and_mark(week, status, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, used, flags)
        return
    flags[:] = 0
    at = asked(by, status, cargo_id, eta)
    eta_, edge_, hop_, waiting_, flags_ = eta[at], edge[at], hop[at], waiting[at], np.zeros(at.size, dtype=np.int8)
    _stage1_advance_multihop_and_mark(week, status[at], good[at], eta_, edge_, qty[at], path[at], plen[at], hop_, waiting_, transit, synodic, offset,
                                      cap_max, used, flags_)
    for k in range(at.size):
        i = at[k]
        eta[i], edge[i], hop[i], waiting[i], flags[i] = eta_[k], edge_[k], hop_[k], waiting_[k], flags_[k]


@njit(fastmath=False, cache=True)
def weeks_ahead(by, week, last, status, cargo_id, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, landed, booked):
    """``inbound._weeks_ahead`` with ``advance`` in place of the rule by rows."""
    n = status.shape[0]
    used, flags = np.zeros_like(cap_max), np.zeros(n, dtype=np.int8)
    landed[:] = last + 1
    t = week
    while t <= last:
        used[:] = 0.0
        was = eta.copy()
        advance(by, t, status, cargo_id, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, used, flags)
        nxt = last + 1
        for i in range(n):
            if status[i] != ESCROW_IN_TRANSIT:
                continue
            if flags[i] != 0:
                landed[i] = t if flags[i] == 1 else -1
                status[i] = ESCROW_DELIVERED
                continue
            if eta[i] != was[i]:
                booked[0, t - week + 1, edge[i]] += np.float32(qty[i])
                if goes_first(good[i]) != 0:
                    booked[1, t - week + 1, edge[i]] += np.float32(qty[i])
            nxt = min(nxt, t + 1 if waiting[i] == 1 else max(t + 1, int(eta[i])))
        t = nxt
