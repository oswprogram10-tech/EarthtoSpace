"""ETS-M5B-ARCADIA-R1: read-only resupply and habitation flow of the 2035 European Arcadia base (Mars, opt-in trial).

Nothing here changes the game. ``ArcadiaRecorder`` hangs on ``SimulationCore`` (never on ``SimState``: not hashed, not
saved, unseen by the AI) and only when the trial is switched on with ``ETS_M5B_ARCADIA_FLOW=1`` in a game started from
the 2035 scenario. It reads the state between the existing stages of a weekly step and writes only its own memory. No
order, price, route, resource, permission or save format is added: cargo still comes only from the existing strategic
auto-reorder and trade routes, over the existing edges.

Why inside the step: the cargo ledger (``escrow_*``) has a fixed number of slots, and a slot freed by a delivery in
stage 1 can be taken by a new cargo in stage 4 of the same week, so a week-end reading misses many deliveries. The
ledger also keeps the manifest quantity only; what did not fit in the store is dropped without a record.

What is kept apart, per cargo whose FINAL destination is the base:

* ordered week  - it left its origin (the existing market step dispatched it);
* hub week      - it reached the start of its last leg (Earth low orbit for cargo from Earth);
* waiting weeks - weeks it stood there, each with the reason the game's own rule gives: the launch window was closed
  (phase penalty >= 0.35), or it was open and the leg had no room left for the whole cargo;
* departure and transit of the last leg (8 weeks on the original edge), never mixed with the wait or with the window's
  112-week repeat;
* landing: the manifest, what the store really took and what overflowed. General goods do not enter the base store at
  all: the existing rule adds them to the European market pool, and they are listed as such.

Per week, the store of each strategic good is a closed ledger: opening stock + landed + produced - used - shipped out
(+- commands and other changes) = closing stock. Power, heat, oxygen, water, habitation, resident workers, wages and
facility cash are the values the engine itself wrote that week.

After a load the recorder starts again from the loaded ledger. Cargo still on its first leg or waiting is rebuilt
exactly: a waiting cargo's ``escrow_eta_week`` still holds the week it reached the hub, and the reason for each week
since then follows from the window calendar. Only cargo already on its last leg has lost its earlier waiting history,
and it is counted apart ("이력 불완전"), never as on time.

Weeks are the engine's step weeks: the step taken while the HUD shows week W.
"""

from __future__ import annotations

import math
import os
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_DISPLAY_NAMES,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_INFRA_START,
    LOCAL_OXYGEN,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_WATER,
    PROFESSION_COUNT,
    STOCKPILE_OFFSET,
)

ENV_FLAG = "ETS_M5B_ARCADIA_FLOW"
TAB_TITLE = "화성 보급(시험)"
BASE_CODE = "mars_arcadia"
START_YEAR = 2035
WINDOW_THRESHOLD = 0.35  # the existing launch-window rule (escrow, market, logistics)
FOOD_CODE = "goods.packaged_food"
FOOD_RESERVE_SHARE = 0.20  # the existing market rule: residents cannot draw the last 20% of a strategic store
KEEP_WEEKS = 13  # weekly rows kept for the measured net use
KEEP_LANDED = 12  # finished cargo kept one by one (the window totals count all of them)
SHOW_CARGO = 6  # of those, lines on the screen
EPS = 1e-6

# How a cargo left on its last leg.
ON_TIME, WINDOW, CAPACITY, DIRECT, PARTIAL = "on_time", "window", "capacity", "direct", "partial"
CLASSES = (ON_TIME, WINDOW, CAPACITY, DIRECT, PARTIAL)
CLASS_KO = {
    ON_TIME: "제때 출발",
    WINDOW: "창 닫힘 대기",
    CAPACITY: "용량 부족 대기",
    DIRECT: "중계 없음",
    PARTIAL: "이력 불완전",
}

FIRST_LEGS, WAIT_WINDOW, WAIT_CAPACITY, LAST_LEG, LANDED, LOST = (
    "first_legs", "wait_window", "wait_capacity", "last_leg", "landed", "lost")
OPEN_STAGES = (FIRST_LEGS, WAIT_WINDOW, WAIT_CAPACITY, LAST_LEG)
STAGE_KO = {
    FIRST_LEGS: "중계지로 이동 중",
    WAIT_WINDOW: "대기: 발사 창 닫힘",
    WAIT_CAPACITY: "대기: 용량 부족",
    LAST_LEG: "마지막 구간 운송 중",
    LANDED: "도착",
    LOST: "손실",
}

PROF_KO = {0: "실업자", 1: "농부", 2: "노동자", 3: "광부", 4: "기계 기술자", 5: "사무원", 6: "엔지니어", 7: "학자",
           8: "관료", 9: "자본가"}
SYSTEMS = ((LOCAL_ELECTRICITY, "전력", "발전", "필요"), (LOCAL_THERMAL, "폐열", "방열 능력", "발생"),
           (LOCAL_OXYGEN, "산소", "사용", "필요"), (LOCAL_WATER, "물", "사용", "필요"),
           (LOCAL_HABITATION, "거주 공간", "공급", "주민"), (LOCAL_SHIELDING, "방사선 차폐", "공급", "주민"))


def enabled() -> bool:
    """The trial is on only with ETS_M5B_ARCADIA_FLOW=1 (default OFF)."""
    return os.environ.get(ENV_FLAG, "").strip() == "1"


def base_region(st) -> int:
    """The Arcadia base's region index in a game started from the 2035 scenario, or -1."""
    if int(getattr(st, "start_year", 0)) != START_YEAR:
        return -1
    codes = st.region_idx_to_code
    return codes.index(BASE_CODE) if BASE_CODE in codes else -1


def recorder_for(st) -> "ArcadiaRecorder | None":
    """SimulationCore's hook: None (nothing runs) unless the trial is on and this game has the base."""
    if not enabled() or base_region(st) < 0:
        return None
    return ArcadiaRecorder(st)


def week_label(week: int, start_year: int) -> str:
    """The HUD's date words (game.core.state_diff._format_week_date)."""
    return f"{start_year + (week // 52)}년 W{(week % 52) + 1:02d}"


def good_name(gid: int) -> str:
    code = GOOD_CODE_BY_ID[int(gid)]
    if int(gid) >= LOCAL_GOOD_OFFSET:
        return LOCAL_GOOD_DISPLAY_NAMES[int(gid) - LOCAL_GOOD_OFFSET]
    return GOOD_DISPLAY_NAMES.get(code, code)


def _phase(week: int, offset: int, synodic: int) -> float:
    from game.economy.logistics import compute_edge_phase_penalty

    return compute_edge_phase_penalty(int(week), int(offset), int(synodic))


def window_open(st, e: int, week: int) -> bool:
    return _phase(week, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])) < WINDOW_THRESHOLD


def window_index(st, e: int, week: int) -> int:
    """Which repeat of the window a week belongs to (0 = the one centred on the edge's offset); 0 when always open."""
    syn = int(st.edge_synodic_weeks[e])
    return int(math.floor((week - int(st.edge_window_offset[e])) / syn + 0.5)) if syn > 1 else 0


def window_range(st, e: int, k: int) -> tuple[int, int]:
    """(first, last) open week of repeat ``k``, scanned with the same rule the cargo obeys."""
    syn = int(st.edge_synodic_weeks[e])
    mid = int(st.edge_window_offset[e]) + k * syn
    lo = hi = mid
    while lo - 1 > mid - syn and window_open(st, e, lo - 1):
        lo -= 1
    while hi + 1 < mid + syn and window_open(st, e, hi + 1):
        hi += 1
    return lo, hi


def next_departure_week(st, e: int, week: int) -> int:
    """The first week >= ``week`` in which the edge's window is open."""
    for w in range(week, week + max(1, int(st.edge_synodic_weeks[e])) + 1):
        if window_open(st, e, w):
            return w
    return -1


# ---------------------------------------------------------------------------------------------- what is recorded
@dataclass(slots=True)
class Cargo:
    cargo_id: int
    good_id: int
    origin: str
    qty: float  # manifest
    money: float  # held for the seller until landing (goods + freight; the export duty is not in it)
    goods_value: float  # manifest x the origin market's price of the order week, -1 when ordered before the recorder
    path: tuple[int, ...]
    last_edge: int
    hop: int
    waiting: bool
    eta: int  # arrival week of the current leg (a waiting cargo: the week it reached the hub)
    ordered_week: int = -1  # -1: before the recorder and not derivable
    hub_week: int = -1
    wait_window: int = 0
    wait_capacity: int = 0
    left_week: int = -1
    landed_week: int = -1
    stored: float = 0.0
    overflow: float = 0.0
    stage: str = FIRST_LEGS
    partial: bool = False  # it was already on its last leg when the recorder started: earlier waits unknown
    to_store: bool = True  # strategic goods only; general goods land in the owner's market pool

    @property
    def freight(self) -> float:
        return self.money - self.goods_value if self.goods_value >= 0.0 else -1.0

    @property
    def transit_weeks(self) -> int:
        return self.eta - self.left_week if self.left_week >= 0 else -1

    def departure_class(self) -> str:
        if self.partial:
            return PARTIAL
        if len(self.path) == 1:
            return DIRECT
        if self.wait_window > 0:
            return WINDOW
        return CAPACITY if self.wait_capacity > 0 else ON_TIME


@dataclass(slots=True)
class ClassTotals:
    count: int = 0
    qty: float = 0.0
    wait_window: int = 0  # cargo-weeks
    wait_capacity: int = 0
    landed: int = 0
    manifest: float = 0.0
    stored: float = 0.0
    overflow: float = 0.0
    to_market: float = 0.0
    money: float = 0.0


@dataclass(slots=True)
class WeekRow:
    """One processed week. ``stock`` maps a good id to (open, landed, produced, used, shipped out, other, close)."""

    week: int
    stock: dict[int, tuple[float, ...]]
    systems: tuple[tuple[float, float, float], ...]  # SYSTEMS order: supply, demand, shortage share
    residents: tuple[int, ...]  # by profession, when this week's wages were paid
    employed: tuple[int, ...]
    wages_paid: float
    wages_unpaid: float  # per facility: what it expected to pay this week minus what it paid, never below zero
    input_cost: float
    revenue: float
    taxes: float
    owner_payout: float  # dividends: the state keeps no dividend column, so what the facilities' cash balance leaves
    cash_open: float
    cash_close: float


@dataclass(slots=True)
class Totals:
    weeks: int = 0
    wages_paid: float = 0.0
    wages_unpaid: float = 0.0
    input_cost: float = 0.0
    revenue: float = 0.0
    taxes: float = 0.0
    owner_payout: float = 0.0
    ordered: int = 0
    ordered_money: float = 0.0
    ordered_goods_value: float = 0.0
    landed: int = 0
    landed_money: float = 0.0
    lost: int = 0
    lost_qty: float = 0.0
    refunded: float = 0.0
    shipped_out: float = 0.0


@dataclass(slots=True)
class _Step:
    week: int
    pre_slots: list[int] = field(default_factory=list)
    pre_ids: list[int] = field(default_factory=list)
    stock0: np.ndarray | None = None  # before stage 1
    stock1: np.ndarray | None = None  # after stage 1
    stock4: np.ndarray | None = None
    stock5: np.ndarray | None = None
    stock6: np.ndarray | None = None
    infra: np.ndarray | None = None  # region_local_goods of the base after stage 2 (power, heat, housing, shielding)
    first_new_id: int = 0
    out_qty: dict[int, float] = field(default_factory=dict)
    residents: tuple[int, ...] = ()
    employed: tuple[int, ...] = ()
    cash_open: float = 0.0


class ArcadiaRecorder:
    """The recorder of one running game. Reads ``SimState`` only; an error stops the recorder, never the game."""

    def __init__(self, st) -> None:
        self.error = ""
        self.since_week = int(st.current_week)
        self.open: dict[int, Cargo] = {}
        self.landed: deque[Cargo] = deque(maxlen=KEEP_LANDED)
        self.lost: deque[Cargo] = deque(maxlen=KEEP_LANDED)
        # (edge, window repeat of the departure, class) -> totals
        self.windows: dict[tuple[int, int, str], ClassTotals] = {}
        self.rows: deque[WeekRow] = deque(maxlen=KEEP_WEEKS)
        self.totals = Totals()
        self._step: _Step | None = None
        self._last_stock: np.ndarray | None = None
        self._guard(self._adopt, st)

    # ---------------------------------------------------------------- engine hooks (between existing stages)
    def before_arrivals(self, st) -> None:
        self._guard(self._before_arrivals, st)

    def after_arrivals(self, st) -> None:
        self._guard(self._after_arrivals, st)

    def after_infrastructure(self, st) -> None:
        self._guard(self._after_infrastructure, st)

    def after_market(self, st) -> None:
        self._guard(self._after_market, st)

    def after_production(self, st) -> None:
        self._guard(self._after_production, st)

    def after_life_support(self, st) -> None:
        self._guard(self._after_life_support, st)

    def end_week(self, st) -> None:
        self._guard(self._end_week, st)

    def _guard(self, fn, st) -> None:
        if self.error:
            return
        try:
            fn(st)
        except Exception as exc:  # noqa: BLE001 - a display recorder must never stop the simulation
            self.error = f"{type(exc).__name__}: {exc}"

    # ---------------------------------------------------------------- cargo
    def _inbound(self, st, r: int) -> list[int]:
        return np.flatnonzero((np.asarray(st.escrow_status) == ESCROW_IN_TRANSIT)
                              & (np.asarray(st.escrow_dest_region) == r)).tolist()

    def _cargo_from_slot(self, st, i: int) -> Cargo:
        n = max(1, int(st.escrow_path_len[i]))
        path = tuple(int(e) for e in st.escrow_path_edges[i, :n])
        gid = int(st.escrow_good_id[i])
        o = int(st.escrow_origin_region[i])
        return Cargo(
            cargo_id=int(st.escrow_cargo_id[i]), good_id=gid, origin=st.region_idx_to_code[o] if o >= 0 else "",
            qty=float(st.escrow_qty[i]), money=float(st.escrow_amount_money[i]), goods_value=-1.0, path=path,
            last_edge=path[-1], hop=int(st.escrow_current_hop[i]), waiting=int(st.escrow_waiting_window[i]) == 1,
            eta=int(st.escrow_eta_week[i]), to_store=STOCKPILE_OFFSET <= gid < LOCAL_INFRA_START)

    def _adopt(self, st) -> None:
        """Take over the cargo already in the ledger (a new game: none; a loaded game: see the module text)."""
        r = base_region(st)
        done = int(st.current_week) - 1  # the last processed week
        for i in self._inbound(st, r):
            c = self._cargo_from_slot(st, i)
            last = len(c.path) - 1
            transit = [max(1, int(st.edge_transit_weeks[e])) for e in c.path]
            if c.waiting:
                # escrow_eta_week still holds the week it reached this hub; it has stood here in every week since
                if c.hop == 1:
                    c.ordered_week = c.eta - transit[0]
                if c.hop == last:
                    c.hub_week = c.eta
                    c.wait_window = sum(not window_open(st, c.last_edge, w) for w in range(c.eta, done + 1))
                    c.wait_capacity = done + 1 - c.eta - c.wait_window
                    c.stage = WAIT_CAPACITY if window_open(st, c.last_edge, done) else WAIT_WINDOW
            elif c.hop == last:
                c.partial = last > 0
                self._depart(st, c, c.eta - transit[last])  # counted as departed now, so landed never exceeds departed
                if last == 0:
                    c.ordered_week = c.hub_week = c.left_week
            elif c.hop == 0:
                c.ordered_week = c.eta - transit[0]
            self.open[c.cargo_id] = c

    def _before_arrivals(self, st) -> None:
        r = base_region(st)
        self._step = s = _Step(week=int(st.current_week))
        s.pre_slots = self._inbound(st, r)
        s.pre_ids = [int(st.escrow_cargo_id[i]) for i in s.pre_slots]
        s.stock0 = np.array(st.region_stockpile[r], dtype=np.float64)
        bs = np.asarray(st.bldg_region_id) == r
        s.cash_open = float(st.bldg_cash_reserve[bs].sum() + st.bldg_reserved_cash[bs].sum())

    def _after_arrivals(self, st) -> None:
        r, s = base_region(st), self._step
        level = s.stock0.copy()
        for i, cid in zip(s.pre_slots, s.pre_ids):  # slot order = the order stage 1 stores within one region
            c = self.open[cid]
            status = int(st.escrow_status[i])
            if status == ESCROW_DELIVERED:
                self._land(st, c, s.week, level)
            elif status == ESCROW_LOST:
                c.stage = LOST
                c.landed_week = s.week
                self.totals.lost += 1
                self.totals.lost_qty += c.qty
                self.totals.refunded += c.money
                self.lost.append(self.open.pop(cid))
            else:
                self._advance(st, c, i, s.week)
        s.stock1 = np.array(st.region_stockpile[r], dtype=np.float64)
        if not np.allclose(level, s.stock1, rtol=0.0, atol=1e-6):
            raise RuntimeError("landed quantities do not match the store")
        s.first_new_id = int(st.escrow_next_cargo_id)

    def _advance(self, st, c: Cargo, i: int, week: int) -> None:
        last = len(c.path) - 1
        hop, waiting = int(st.escrow_current_hop[i]), int(st.escrow_waiting_window[i]) == 1
        moved = hop != c.hop
        if moved and hop == last:
            c.hub_week = week
        if hop == last and (moved or c.waiting):
            if waiting:
                if window_open(st, c.last_edge, week):
                    c.wait_capacity += 1
                    c.stage = WAIT_CAPACITY
                else:
                    c.wait_window += 1
                    c.stage = WAIT_WINDOW
            else:
                self._depart(st, c, week)
        c.hop, c.waiting, c.eta = hop, waiting, int(st.escrow_eta_week[i])

    def _window_totals(self, st, c: Cargo) -> ClassTotals:
        key = (c.last_edge, window_index(st, c.last_edge, c.left_week), c.departure_class())
        return self.windows.setdefault(key, ClassTotals())

    def _depart(self, st, c: Cargo, week: int) -> None:
        c.left_week = week
        c.stage = LAST_LEG
        t = self._window_totals(st, c)
        t.count += 1
        t.qty += c.qty
        t.wait_window += c.wait_window
        t.wait_capacity += c.wait_capacity

    def _land(self, st, c: Cargo, week: int, level: np.ndarray) -> None:
        r = base_region(st)
        if c.to_store:
            col = c.good_id - STOCKPILE_OFFSET
            cap = float(st.region_stockpile_max[r, col])
            c.stored = min(c.qty, max(0.0, cap - float(level[col]))) if cap > 0.0 else c.qty
            c.overflow = c.qty - c.stored
            level[col] += c.stored
        c.stage = LANDED
        c.landed_week = week
        t = self._window_totals(st, c)
        t.landed += 1
        t.money += c.money
        if c.to_store:
            t.manifest += c.qty
            t.stored += c.stored
            t.overflow += c.overflow
        else:
            t.to_market += c.qty
        self.totals.landed += 1
        self.totals.landed_money += c.money
        self.landed.append(self.open.pop(c.cargo_id))

    def _after_market(self, st) -> None:
        r, s = base_region(st), self._step
        ids = np.asarray(st.escrow_cargo_id)
        status = np.asarray(st.escrow_status)
        new = (status == ESCROW_IN_TRANSIT) & (ids >= s.first_new_id)
        for i in np.flatnonzero(new & (np.asarray(st.escrow_dest_region) == r)).tolist():
            c = self._cargo_from_slot(st, i)
            m = int(st.region_market_id[int(st.escrow_origin_region[i])])
            c.goods_value = c.qty * float(st.market_current_price[m, c.good_id])
            c.ordered_week = s.week
            self.open[c.cargo_id] = c
            if len(c.path) == 1:
                c.hub_week = s.week
                self._depart(st, c, s.week)
            self.totals.ordered += 1
            self.totals.ordered_money += c.money
            self.totals.ordered_goods_value += c.goods_value
        for i in np.flatnonzero(new & (np.asarray(st.escrow_origin_region) == r)).tolist():
            gid = int(st.escrow_good_id[i])
            if STOCKPILE_OFFSET <= gid < LOCAL_INFRA_START:
                q = float(st.escrow_qty[i])
                s.out_qty[gid] = s.out_qty.get(gid, 0.0) + q
                self.totals.shipped_out += q
        s.stock4 = np.array(st.region_stockpile[r], dtype=np.float64)

    # ---------------------------------------------------------------- store, people and money
    def _after_infrastructure(self, st) -> None:
        # read here, not at the week's end: the market step later overwrites the demand and shortage of these rows
        # with what residents buy, so the facilities' real power need would be lost
        self._step.infra = np.array(st.region_local_goods[base_region(st)], dtype=np.float64)

    def _after_production(self, st) -> None:
        self._step.stock5 = np.array(st.region_stockpile[base_region(st)], dtype=np.float64)

    def _after_life_support(self, st) -> None:
        r, s = base_region(st), self._step
        s.stock6 = np.array(st.region_stockpile[r], dtype=np.float64)
        pops = np.asarray(st.pop_region_id) == r
        by = np.bincount(np.asarray(st.pop_profession)[pops].astype(np.int64),
                         weights=np.maximum(0, np.asarray(st.pop_size)[pops]), minlength=PROFESSION_COUNT)
        s.residents = tuple(int(x) for x in by)
        s.employed = tuple(int(x) for x in st.bldg_employed_by_prof[np.asarray(st.bldg_region_id) == r].sum(axis=0))

    def _end_week(self, st) -> None:
        r, s = base_region(st), self._step
        end = np.array(st.region_stockpile[r], dtype=np.float64)
        opening = s.stock0 if self._last_stock is None else self._last_stock
        stock: dict[int, tuple[float, ...]] = {}
        for col in range(end.shape[0]):
            gid = col + STOCKPILE_OFFSET
            if float(st.region_stockpile_max[r, col]) <= 0.0 and end[col] <= 0.0 and opening[col] <= 0.0:
                continue
            out = s.out_qty.get(gid, 0.0)
            used = float(s.stock1[col] - s.stock4[col]) - out + float(s.stock5[col] - s.stock6[col])
            other = float(s.stock0[col] - opening[col]) + float(end[col] - s.stock6[col])
            stock[gid] = (float(opening[col]), float(s.stock1[col] - s.stock0[col]),
                          float(s.stock5[col] - s.stock4[col]), used, out, other, float(end[col]))
        bs = np.asarray(st.bldg_region_id) == r
        lg = s.infra
        lg[[LOCAL_OXYGEN, LOCAL_WATER]] = st.region_local_goods[r][[LOCAL_OXYGEN, LOCAL_WATER]]  # drawn in stage 6
        row = WeekRow(
            week=s.week, stock=stock,
            systems=tuple((float(lg[k, 0]), float(lg[k, 1]), float(lg[k, 3])) for k, *_ in SYSTEMS),
            residents=s.residents, employed=s.employed,
            wages_paid=float(st.bldg_wages_paid[bs].sum()),
            wages_unpaid=float(np.maximum(0.0, st.bldg_expected_wages[bs] - st.bldg_wages_paid[bs]).sum()),
            input_cost=float(st.bldg_input_cost[bs].sum()), revenue=float(st.bldg_revenue[bs].sum()),
            taxes=float(st.bldg_taxes_paid[bs].sum()), owner_payout=0.0, cash_open=s.cash_open,
            cash_close=float(st.bldg_cash_reserve[bs].sum() + st.bldg_reserved_cash[bs].sum()))
        row.owner_payout = (row.cash_open + row.revenue - row.input_cost - row.wages_paid - row.taxes - row.cash_close)
        self.rows.append(row)
        t = self.totals
        t.weeks += 1
        for name in ("wages_paid", "wages_unpaid", "input_cost", "revenue", "taxes", "owner_payout"):
            setattr(t, name, getattr(t, name) + getattr(row, name))
        self._last_stock = end
        self._step = None


# ---------------------------------------------------------------------------------------------- what the screen gets
@dataclass(frozen=True, slots=True)
class LegView:
    from_name: str
    to_name: str
    transit_weeks: int
    synodic_weeks: int
    capacity: float
    capacity_used: float
    open_now: bool


@dataclass(frozen=True, slots=True)
class StageTotal:
    stage: str
    count: int
    qty: float
    money: float


@dataclass(frozen=True, slots=True)
class WindowRow:
    edge: int
    index: int
    first_week: int
    last_week: int
    from_name: str
    classes: tuple[tuple[str, ClassTotals], ...]


@dataclass(frozen=True, slots=True)
class GoodRow:
    good_id: int
    name: str
    stock: float
    capacity: float
    flow: tuple[float, ...]  # this week's (open, landed, produced, used, shipped out, other, close); () before one
    net_use: float | None  # per week over the kept weeks (used - produced), None before the first processed week
    cover_weeks: float  # -1: no estimate
    in_flight: float
    next_landing: int  # the earliest known landing week, -1 when none is on its last leg
    caution: str


@dataclass(frozen=True, slots=True)
class FacilityRow:
    name: str
    level: int
    employed: int
    jobs: int
    efficiency: float
    bankrupt: bool
    wages: float
    input_cost: float
    revenue: float
    cash: float
    input_ratio: float  # share of the inputs it needed that it got last week (the engine's own number)


@dataclass(frozen=True, slots=True)
class ArcadiaView:
    week: int
    start_year: int
    region_id: int = -1
    region_name: str = ""
    owner: str = ""
    error: str = ""
    since_week: int = 0
    legs: tuple[LegView, ...] = ()
    window_weeks: tuple[tuple[int, int], ...] = ()  # the current or next open weeks, then the one after
    order_now: tuple[int, int, int] = (-1, -1, -1)  # ordered in the next step: hub, departure, landing week
    stages: tuple[StageTotal, ...] = ()
    next_cargo: tuple[Cargo, ...] = ()
    landed: tuple[Cargo, ...] = ()
    lost: tuple[Cargo, ...] = ()
    windows: tuple[WindowRow, ...] = ()
    goods: tuple[GoodRow, ...] = ()
    row: WeekRow | None = None
    residents_now: int = 0
    facilities: tuple[FacilityRow, ...] = ()
    market_inputs: tuple[str, ...] = ()
    totals: Totals = field(default_factory=Totals)


def _supply_path(st, r: int) -> tuple[int, ...]:
    """The existing cargo route from the owner's (or the base market's) Earth port to the base."""
    from game.economy.logistics import build_region_path_tables

    hops, lens = build_region_path_tables(st)
    best: tuple[int, int] | None = None
    for a in range(int(st.region_id.shape[0])):
        if a == r or int(st.region_has_atmosphere[a]) != 1 or int(lens[a, r]) <= 0:
            continue
        if int(st.region_owner_country_id[a]) == int(st.region_owner_country_id[r]) \
                or int(st.region_market_id[a]) == int(st.region_market_id[r]):
            key = (int(lens[a, r]), a)
            best = key if best is None or key < best else best
    if best is None:
        return ()
    return tuple(int(e) for e in hops[best[1], r, : best[0]])


def _copy(c: Cargo) -> Cargo:
    return Cargo(**{k: getattr(c, k) for k in Cargo.__slots__})


def _good_row(st, rec: ArcadiaRecorder, r: int, col: int, landing_now: int) -> GoodRow:
    gid, now = col + STOCKPILE_OFFSET, int(st.current_week)
    stock, cap = float(st.region_stockpile[r, col]), float(st.region_stockpile_max[r, col])
    flows = [w.stock[gid] for w in rec.rows if gid in w.stock]
    net = sum(f[3] - f[2] for f in flows) / len(flows) if flows else None
    usable = max(0.0, stock - FOOD_RESERVE_SHARE * cap) if GOOD_CODE_BY_ID[gid] == FOOD_CODE else stock
    cover = usable / net if net is not None and net > EPS else -1.0
    on_way = [c for c in rec.open.values() if c.good_id == gid]
    known = [c.eta for c in on_way if c.stage == LAST_LEG]
    nxt = min(known) if known else -1
    caution = ""
    if cover >= 0.0:
        gap = (nxt if nxt >= 0 else landing_now) - now
        if (nxt >= 0 or landing_now >= 0) and cover < gap:
            what = "이미 떠난 다음 화물 도착" if nxt >= 0 else "지금 주문할 때 가장 이른 도착"
            caution = f"최근 추세로는 약 {cover:,.0f}주분인데 {what}은 {gap}주 뒤"
    return GoodRow(good_id=gid, name=good_name(gid), stock=stock, capacity=cap, flow=flows[-1] if flows else (),
                   net_use=net, cover_weeks=cover, in_flight=sum(c.qty for c in on_way), next_landing=nxt,
                   caution=caution)


def flow_view(core) -> ArcadiaView | None:
    """This week's view for the screen, copied out of the recorder (None = OFF). Read-only."""
    rec: ArcadiaRecorder | None = getattr(core, "arcadia_flow", None)
    if rec is None:
        return None
    st = core.state
    now, year = int(st.current_week), int(st.start_year)
    if rec.error:
        return ArcadiaView(week=now, start_year=year, error=rec.error, since_week=rec.since_week)
    try:
        return _view(st, rec, now, year)
    except Exception as exc:  # noqa: BLE001 - a display error must never stop the simulation thread
        return ArcadiaView(week=now, start_year=year, error=f"{type(exc).__name__}: {exc}", since_week=rec.since_week)


def _view(st, rec: ArcadiaRecorder, now: int, year: int) -> ArcadiaView:
    r = base_region(st)
    names = st.region_display_names

    def _name(i: int) -> str:
        return names[i] if 0 <= i < len(names) else (st.region_idx_to_code[i] if i >= 0 else "?")

    path = _supply_path(st, r)
    legs: list[LegView] = []
    cur = r
    for e in reversed(path):
        a, b = int(st.edge_from_region[e]), int(st.edge_to_region[e])
        src = a if b == cur else b
        legs.append(LegView(_name(src), _name(cur), max(1, int(st.edge_transit_weeks[e])),
                            int(st.edge_synodic_weeks[e]), float(st.edge_capacity_max[e]),
                            float(st.edge_capacity_used[e]), window_open(st, e, now)))
        cur = src
    legs.reverse()
    windows: tuple[tuple[int, int], ...] = ()
    order = (-1, -1, -1)
    if path:
        last = path[-1]
        hub = now + sum(max(1, int(st.edge_transit_weeks[e])) for e in path[:-1])
        leave = next_departure_week(st, last, hub)
        order = (hub, leave, leave + max(1, int(st.edge_transit_weeks[last])) if leave >= 0 else -1)
        if int(st.edge_synodic_weeks[last]) > 1:
            k = window_index(st, last, now)
            k += 1 if window_range(st, last, k)[1] < now else 0
            windows = (window_range(st, last, k), window_range(st, last, k + 1))
    opened = sorted(rec.open.values(), key=lambda c: c.cargo_id)
    stages = []
    for name in OPEN_STAGES:
        part = [c for c in opened if c.stage == name]
        stages.append(StageTotal(name, len(part), sum(c.qty for c in part), sum(c.money for c in part)))
    by_window: dict[tuple[int, int], dict[str, ClassTotals]] = {}
    for (e, k, cls), t in rec.windows.items():
        by_window.setdefault((k, e), {})[cls] = ClassTotals(**{n: getattr(t, n) for n in ClassTotals.__slots__})
    win_rows = []
    for (k, e), part in sorted(by_window.items()):
        a, b = int(st.edge_from_region[e]), int(st.edge_to_region[e])
        lo, hi = window_range(st, e, k)
        win_rows.append(WindowRow(e, k, lo, hi, _name(a if b == r else b),
                                  tuple((c, part[c]) for c in CLASSES if c in part)))
    goods = tuple(_good_row(st, rec, r, col, order[2]) for col in range(int(st.region_stockpile.shape[1]))
                  if float(st.region_stockpile_max[r, col]) > 0.0)
    facilities, market_in = [], set()
    for b in np.flatnonzero(np.asarray(st.bldg_region_id) == r).tolist():
        nm = st.bldg_display_names[b] if b < len(st.bldg_display_names) else st.bldg_idx_to_key[b]
        facilities.append(FacilityRow(
            nm, int(st.bldg_level[b]), int(st.bldg_employed_by_prof[b].sum()), int(st.bldg_job_slots[b].sum()),
            float(st.bldg_efficiency[b]), int(st.bldg_is_bankrupt[b]) != 0, float(st.bldg_wages_paid[b]),
            float(st.bldg_input_cost[b]), float(st.bldg_revenue[b]), float(st.bldg_cash_reserve[b]),
            float(st.bldg_min_input_ratio[b])))
        market_in |= {int(g) for g in st.bldg_in_good_ids[b] if 0 <= int(g) < STOCKPILE_OFFSET}
    owner = int(st.region_owner_country_id[r])
    return ArcadiaView(
        week=now, start_year=year, region_id=r, region_name=_name(r),
        owner=st.country_display_names[owner] if 0 <= owner < len(st.country_display_names) else "",
        since_week=rec.since_week, legs=tuple(legs), window_weeks=windows, order_now=order, stages=tuple(stages),
        next_cargo=tuple(_copy(c) for c in sorted((c for c in opened if c.stage == LAST_LEG),
                                                  key=lambda c: (c.eta, c.cargo_id))[:KEEP_LANDED]),
        landed=tuple(_copy(c) for c in reversed(rec.landed)), lost=tuple(_copy(c) for c in reversed(rec.lost)),
        windows=tuple(sorted(win_rows, key=lambda w: (w.first_week, w.edge))), goods=goods, row=rec.rows[-1] if rec.rows else None,
        residents_now=int(np.asarray(st.pop_size)[np.asarray(st.pop_region_id) == r].sum()),
        facilities=tuple(facilities), market_inputs=tuple(good_name(g) for g in sorted(market_in)),
        totals=Totals(**{n: getattr(rec.totals, n) for n in Totals.__slots__}))


# ---------------------------------------------------------------------------------------------- words (Korean, HTML)
# The region window is about 400 px wide: few short columns, long facts in sentences.
def _table(head: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    if not rows:
        return ""
    th = "".join(f"<th align='left'>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table cellspacing='0' cellpadding='3'><tr>{th}</tr>{body}</table>"


def _n(x: float, digits: int = 1) -> str:
    """A number for the screen; a tiny negative rounding remainder never shows as -0.0."""
    return f"{0.0 if abs(x) < 0.5 * 10 ** -digits else x:,.{digits}f}"


def _route_html(v: ArcadiaView) -> str:
    if not v.legs:
        return "<b>1. 경로와 발사 창</b><br>소유국 지구 항구에서 이 기지로 가는 화물 경로가 없습니다."
    lab = lambda w: week_label(w, v.start_year)
    out = ["<b>1. 경로와 발사 창</b>"]
    for g in v.legs:
        win = "창 항상 열림" if g.synodic_weeks <= 1 else (
            f"창 {g.synodic_weeks}주마다 반복, 지금 <b>{'열림' if g.open_now else '닫힘'}</b>")
        out.append(f"{g.from_name} → {g.to_name}<br>&nbsp;&nbsp;운송 {g.transit_weeks}주 · {win} · 지난주 용량 "
                   f"{_n(g.capacity_used, 0)}/{_n(g.capacity, 0)}")
    if v.window_weeks:
        (a, b), (a2, b2) = v.window_weeks
        now = f"지금 창: {lab(b)}까지 {b - v.week + 1}주 남음" if a <= v.week <= b \
            else f"다음 창: {a - v.week}주 뒤, {lab(a)} ~ {lab(b)}({b - a + 1}주 동안)"
        out.append(f"{now}<br>그다음 창: {lab(a2)} ~ {lab(b2)}")
    hub, leave, land = v.order_now
    if leave >= 0:
        out.append(f"이번 주에 지구를 떠나면: 중계지 {lab(hub)} → 창 대기 {leave - hub}주 → 화성행 출발 {lab(leave)} → "
                   f"도착 {lab(land)} (용량이 모자라면 더 늦음)")
    return "<br>".join(out)


def _cargo_html(v: ArcadiaView) -> str:
    lab = lambda w: week_label(w, v.start_year) if w >= 0 else "기록 없음"
    rows = [(STAGE_KO[s.stage], f"{s.count:,}건", _n(s.qty), _n(s.money, 0)) for s in v.stages]
    out = ["<b>2. 오고 있는 화물</b> (아직 비축이 아님)"
           + _table(("상태", "건수", "실린 양", "묶인 대금"), rows)]
    if v.next_cargo:
        out.append("<b>도착 예정</b>" + _table(("품목", "실린 양", "도착 예정"), [
            (f"{good_name(c.good_id)} #{c.cargo_id}", _n(c.qty), lab(c.eta)) for c in v.next_cargo[:SHOW_CARGO]]))
    if v.landed:
        out.append("<b>최근 도착</b>")
    for c in v.landed[:SHOW_CARGO]:
        wait = "대기 이력 없음(불러오기 전)" if c.partial else ("중계 없음" if len(c.path) == 1 else
                                                    f"대기 창 {c.wait_window}주 + 용량 {c.wait_capacity}주")
        got = (f"실린 {_n(c.qty)} 중 비축 {_n(c.stored)}, 넘침 {_n(c.overflow)}" if c.to_store
               else f"{_n(c.qty)} — 기지 비축이 아니라 소유국 시장 물량")
        out.append(f"{good_name(c.good_id)} #{c.cargo_id}: {got}<br>&nbsp;&nbsp;{lab(c.ordered_week)} 출발 · {wait} · "
                   f"운송 {c.transit_weeks}주 · {lab(c.landed_week)} 도착")
    for c in v.lost[:SHOW_CARGO]:
        out.append(f"손실: {good_name(c.good_id)} #{c.cargo_id} {_n(c.qty)} — {lab(c.landed_week)}, 대금 "
                   f"{_n(c.money, 0)} 환불")
    return "<br>".join(out)


def _window_html(v: ArcadiaView) -> str:
    lab = lambda w: week_label(max(0, w), v.start_year)
    out = ["<b>3. 발사 창별 대조</b> (대기는 화물 한 건 평균)"]
    for w in v.windows:
        rows = []
        for cls, t in w.classes:
            waits = "-" if cls in (DIRECT, PARTIAL) or t.count == 0 else (
                f"창 {t.wait_window / t.count:,.1f} + 용량 {t.wait_capacity / t.count:,.1f}주")
            rows.append((CLASS_KO[cls], f"{t.landed:,}/{t.count:,}", waits, _n(t.stored, 0), _n(t.overflow, 0)))
        out.append(f"{w.from_name} 출발, {lab(w.first_week)} ~ {lab(w.last_week)}"
                   + _table(("방식", "도착/출발", "대기", "비축", "넘침"), rows))
    if len(out) == 1:
        out.append("아직 이 기지로 떠난 화물이 없습니다.")
    return "<br>".join(out)


def _store_html(v: ArcadiaView) -> str:
    rows, extra, cautions = [], [], []
    for g in v.goods:
        f = g.flow
        cover = "-" if g.cover_weeks < 0.0 else ("1,000주 넘음" if g.cover_weeks > 1000.0
                                                 else f"약 {_n(g.cover_weeks, 0)}주")
        rows.append((g.name, f"{_n(g.stock, 0)}/{_n(g.capacity, 0)}",
                     *((_n(f[1]), _n(f[2]), _n(f[3])) if f else ("-",) * 3), cover))
        if f and (abs(f[4]) > EPS or abs(f[5]) > EPS):
            extra.append(f"{g.name}: 지난주 다른 곳으로 반출 {_n(f[4])}, 기타 {_n(f[5])}")
        if g.caution:
            cautions.append(f"<b>주의({g.name}): {g.caution}</b>")
    note = (f"도착·생산·사용은 지난주 값, 유지는 최근 최대 {KEEP_WEEKS}주 순사용(사용 - 생산) 평균 기준입니다. 가공 식품은 주민이 "
            "살 수 없는 비상 비축 20%를 뺐고 다른 식품 대체는 계산하지 않습니다.")
    if v.market_inputs:
        note += (f" {'·'.join(v.market_inputs)}: 기존 규칙대로 소유국 시장에서 바로 사므로 이 기지행 화물로 나타나지 "
                 "않습니다.")
    return "<br>".join(["<b>4. 기지 비축</b>" + _table(("품목", "비축/용량", "도착", "생산", "사용", "유지"), rows),
                        *cautions, *extra, note])


def _system_html(v: ArcadiaView) -> str:
    if v.row is None:
        return "<b>5. 생명유지와 인력</b><br>한 주를 진행하면 기록이 시작됩니다."
    w = v.row
    rows = [(name, f"{a} {_n(s[0], 0)}", f"{b} {_n(s[1], 0)}", "부족 없음" if s[2] <= EPS else f"<b>부족 {s[2]:.0%}</b>")
            for (_, name, a, b), s in zip(SYSTEMS, w.systems)]
    people = [(PROF_KO.get(p, str(p)), f"{n:,}", f"{e:,}", f"{max(0, n - e):,}",
               f"<b>{e - n:,}</b>" if e > n else "0")
              for p, (n, e) in enumerate(zip(w.residents, w.employed)) if n or e]
    fac = [(f"{f.name} {f.level}단계", f"{f.employed:,}/{f.jobs:,}", "파산" if f.bankrupt else f"{f.efficiency:.0%}",
            _n(f.wages, 0), _n(f.cash, 0)) for f in v.facilities]
    starved = [f"<b>주의({f.name}): 지난주 필요한 재료의 {f.input_ratio:.0%}만 받음 — 다음 주 가동이 그만큼 줄 수 있습니다."
               "</b> 비축이 남아 있다면 값이 갑자기 올라 떼어 둔 재료비로 다 사지 못한 것입니다."
               for f in v.facilities if f.level > 0 and not f.bankrupt and f.input_ratio < 0.995]
    return "<br>".join([
        "<b>5. 전력·폐열·산소·물·거주</b>" + _table(("항목", "공급", "수요", "상태"), rows),
        f"<b>6. 실제 주민과 인력</b> — 지금 주민 {v.residents_now:,}명"
        + _table(("임금 지급 때", "실거주", "고용", "미고용", "초과 고용"), people),
        "초과 고용은 그 직업 주민보다 많은 고용 인원입니다(0이 정상).",
        "<b>7. 시설</b>" + _table(("시설", "고용/자리", "가동", "임금", "현금"), fac), *starved])


def _money_html(v: ArcadiaView) -> str:
    t, w = v.totals, v.row
    rows = [("임금 지급", _n(w.wages_paid) if w else "-", _n(t.wages_paid, 0)),
            ("임금 미지급", _n(w.wages_unpaid) if w else "-", _n(t.wages_unpaid, 0)),
            ("투입 재화 구입", _n(w.input_cost) if w else "-", _n(t.input_cost, 0)),
            ("수입(정부 유지 계약·판매)", _n(w.revenue) if w else "-", _n(t.revenue, 0)),
            ("세금", _n(w.taxes) if w else "-", _n(t.taxes, 0)),
            ("소유국 배당(현금 잔액으로 계산)", _n(w.owner_payout) if w else "-", _n(t.owner_payout, 0))]
    out = ["<b>8. 비용 원장</b> — 시설 운영" + _table(("항목", "지난주", "누계"), rows)]
    out.append(
        f"화물 대금(출발할 때 국고에서 묶임): {t.ordered:,}건 {_n(t.ordered_money, 0)} = 물건값 "
        f"{_n(t.ordered_goods_value, 0)} + 운송비 {_n(t.ordered_money - t.ordered_goods_value, 0)}.<br>도착해 판매국에 "
        f"지급: {t.landed:,}건 {_n(t.landed_money, 0)}. 손실 환불: {t.lost:,}건 {_n(t.refunded, 0)}.<br>수출 관세는 "
        "화물별 기록이 없어 넣지 않았습니다.")
    return "<br>".join(out)


def panel_html(v: ArcadiaView | None) -> str:
    """The whole tab (Korean, HTML)."""
    if v is None:
        return ""
    if v.error:
        return (f"화성 보급 기록을 멈췄습니다: {v.error}<br>게임 진행과 저장에는 영향이 없습니다. "
                "저장한 뒤 불러오면 기록을 다시 시작합니다.")
    head = (f"<b>{v.region_name}</b> ({v.owner}) — 읽기 전용 시험 화면이며 게임을 바꾸지 않습니다. 누계와 대조표는 "
            f"{week_label(v.since_week, v.start_year)}부터 이번 실행에서 기록한 값이고 저장 파일에는 넣지 않습니다.")
    return "<br><br>".join([head, _route_html(v), _cargo_html(v), _window_html(v), _store_html(v), _system_html(v),
                            _money_html(v)])
