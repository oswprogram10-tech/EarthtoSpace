"""ETS-M5B-SHACKLETON-SUPPLY-R1/R2: read-only supply readiness of the 2035 Shackleton lunar base (opt-in trial).

Nothing here changes the game. ``supply_view`` reads the SimState inside the worker's existing weekly StateDiff build
(``game.core.state_diff.build_state_diff``: the same pass, the same lock, no extra snapshot) and only when the trial is
switched on with ``ETS_M5B_SUPPLY_PANEL=1``. It is built for one base only: the region whose internal code is
``luna_shackleton`` in a game started from the 2035 scenario (``start_year``; both values come from the scenario data and
are saved with the game, never a display name or an array number). Saves, the game state, production, permissions,
markets, transport, automatic orders, the AI and the RNG are untouched; the save format is unchanged.

What is shown, per item (food = goods.packaged_food, plus goods.grain only when the base holds or awaits some; water =
the local.water tank; oxygen = the local.oxygen tank):

* stock now (after this week's processing), the regional emergency reserve (food only: 20% of the storage capacity,
  below which pops and industry may not draw: ``game.economy.market``), and the available amount above it. The O2/H2O
  tanks have no such reserve (stage 6 draws the whole tank). Cargo in transit is never added to the stock; cargo leaving the base was already taken out of it when it was dispatched.
* the consumption basis, when there is one:
  - the game's normal consumption rule, for O2/H2O at a base with no building that makes them: every resident uses 1
    per week (``game.population.lifecycle._stage6_life_support_parallel``), so the net use is the residents' demand;
  - otherwise the recent net use measured from the base's own weekly stock readings in this session's StateDiffs
    (``SupplyTracker``): stock drop plus the cargo the ledger delivered in between, per week, over the last weeks.
    R2: the ledger keeps the cargo's manifest amount, not what the store took (stage 1 stores ``min(qty, cap - stock)``
    and drops the rest unrecorded). An interval counts only when the store provably took the whole manifest: one
    week apart (delivery is the first thing in the step, so the store then held exactly the earlier reading) and
    earlier stock + manifest <= capacity (or no capacity limit). Any interval where overflow could have happened, a
    gap of more than one week, or an inbound ledger entry that vanished from view (its slot reused) is left out; with
    nothing left the basis is unknown, never zero.
  With neither (a save just opened, food), the panel says so and estimates nothing.
* the cargo ledger (``escrow_*``) entries whose FINAL destination is this base, as the ledger records them: on the last
  leg with a known arrival week, on an earlier leg (final arrival not known), waiting at a hub for a launch window
  (not known), past its arrival week, delivered, or lost. A delivered or arriving cargo goes into the stock at the start
  of the weekly step that processes its arrival week, before that step's consumption.

Status order (each kept apart): uncrewed (no residents); actual depletion (O2/H2O only: the game recorded a shortage
this week); packaged food / grain available 0 in two consecutive readings (R2: only that observation; residents
substitute grain, packaged food and fish and may still have bought cargo that arrived in between, so it is never
called food exhaustion); zero (nothing available in this reading); no data; no consumption (net use <= 0); estimate
(for food rows: the trend of that row's stock only, not overall food or survival). A caution is raised only with a
consumption basis AND a known next arrival that comes after the projected shortfall step; the same step is shown as
ambiguous. No known arrival: no caution, only the estimate.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import numpy as np

from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    GOOD_ID_BY_CODE,
    LOCAL_OXYGEN,
    LOCAL_WATER,
    STOCKPILE_OFFSET,
)

ENV_FLAG = "ETS_M5B_SUPPLY_PANEL"
TAB_TITLE = "보급(시험)"

# The regional emergency reserve below which pops and general buildings may not buy a strategic good (food included):
# game.economy.market, "General industry (Tier 3) & pops CANNOT draw below regional emergency reserve (20%)".
FOOD_RESERVE_SHARE = 0.20
# At most this many past weeks feed the measured net use; this many recent ledger receipts are listed per item.
MAX_HISTORY_WEEKS = 4
MAX_RECEIPTS = 3
EPS = 1e-6

# (key, good code, Korean name, unit, local-goods row for the game's normal O2/H2O rule or -1, food?)
ITEMS: tuple[tuple[str, str, str, str, int, bool], ...] = (
    ("food", "goods.packaged_food", "가공 식품", "단위", -1, True),
    ("grain", "goods.grain", "곡물", "단위", -1, True),
    ("water", "local.water", "정제수(H2O)", "L", LOCAL_WATER, False),
    ("oxygen", "local.oxygen", "산소(O2)", "kg", LOCAL_OXYGEN, False),
)
_OPTIONAL = frozenset({"grain"})  # listed only when the base holds or awaits some
# Food rows: short names for the status words (the residents' basket substitutes grain, packaged food and fish).
_FOOD_SHORT = {"food": "가공식품", "grain": "곡물"}
FOOD_BASKET_NOTE = ("주민 식량 바구니는 곡물·가공식품·생선을 서로 대체함 — 이 줄은 {name} 비축만 보여 주며 "
                    "전체 식량 부족·생존 판단이 아님")

CREDIT_FULL = "full"  # the store provably took the whole manifest
CREDIT_OVERFLOW_POSSIBLE = "overflow_possible"
CREDIT_UNKNOWN = "unknown"  # no reading of the week before, or the ledger view of that week is incomplete
CREDIT_TEXT = {
    CREDIT_FULL: "비축 반영량: 전량(넘침 불가 확인)",
    CREDIT_OVERFLOW_POSSIBLE: "비축 반영량 미확인(넘침 가능)",
    CREDIT_UNKNOWN: "비축 반영량 미확인(직전 주 관측·원장 기록으로 확인 불가)",
}

STATUS_UNCREWED = "uncrewed"
STATUS_DEPLETED = "depleted"
STATUS_ZERO_STOCK = "zero_stock"
STATUS_ZERO_TWICE = "zero_available_twice"  # food rows only: available 0 in two consecutive readings (not exhaustion)
STATUS_NO_DATA = "no_data"
STATUS_NO_CONSUMPTION = "no_consumption"
STATUS_ESTIMATE = "estimate"

CAUTION_NONE = ""
CAUTION_LATE = "late"
CAUTION_AMBIGUOUS = "ambiguous"

CARGO_ARRIVING = "arriving"  # last leg, arrival week known
CARGO_VIA = "via"  # an earlier leg: final arrival not known
CARGO_WAITING = "waiting"  # waiting at a hub for a launch window: not known
CARGO_OVERDUE = "overdue"  # in transit past its arrival week: not known
CARGO_DELIVERED = "delivered"
CARGO_LOST = "lost"
CARGO_OUTBOUND = "outbound"  # leaving this base: already out of the stock
CARGO_OUTBOUND_DONE = "outbound_done"  # left this base and arrived or was lost elsewhere (kept for the net-use sums)

_INBOUND_OPEN = frozenset({CARGO_ARRIVING, CARGO_VIA, CARGO_WAITING, CARGO_OVERDUE})

CARGO_TEXT = {
    CARGO_ARRIVING: "운송 중(마지막 구간)",
    CARGO_VIA: "경유 중 — 최종 도착 예정 미상",
    CARGO_WAITING: "경유지에서 발사 창 대기 — 예정 미상",
    CARGO_OVERDUE: "도착 예정 주 경과 — 예정 미상",
    CARGO_DELIVERED: "실제 입고(원장)",
    CARGO_LOST: "손실(원장) — 입고 안 됨",
    CARGO_OUTBOUND: "출고 중 — 이미 비축에서 빠짐",
    CARGO_OUTBOUND_DONE: "출고 완료",
}


def enabled() -> bool:
    """The trial is on only with ETS_M5B_SUPPLY_PANEL=1 (default OFF)."""
    return os.environ.get(ENV_FLAG, "").strip() == "1"


def _base_rule() -> tuple[int, frozenset[str]]:
    """The 2035 Shackleton base rule of ETS-M5-B R3 (game.core.engine), imported late: engine imports state_diff's
    neighbours, so a module-level import here would be circular."""
    from game.core.engine import M5B_LUNAR_BASE_CODES, M5B_LUNAR_BASE_START_YEAR

    return M5B_LUNAR_BASE_START_YEAR, M5B_LUNAR_BASE_CODES


def base_region(st) -> int:
    """The region index of the 2035 Shackleton lunar base, or -1 (another start year, or no such region)."""
    year, codes = _base_rule()
    if int(getattr(st, "start_year", 0)) != year:
        return -1
    for r, code in enumerate(st.region_idx_to_code):
        if code in codes:
            return r
    return -1


def is_base_summary(region_code: str, start_year: int) -> bool:
    """The same base test from a region's internal code and the game's start year (for the UI's region rows)."""
    year, codes = _base_rule()
    return int(start_year) == year and region_code in codes


def week_label(week: int, start_year: int) -> str:
    """The same date words the HUD uses (game.core.state_diff._format_week_date)."""
    return f"{start_year + (week // 52)}년 W{(week % 52) + 1:02d}"


@dataclass(frozen=True, slots=True)
class CargoLine:
    cargo_id: int
    status: str
    qty: float
    eta_week: int  # the ledger's arrival week of the current leg
    in_stock_week: int  # the StateDiff week whose stock includes it (eta + 1) when known, else -1
    hop: int
    path_len: int
    origin_code: str
    dest_code: str


@dataclass(frozen=True, slots=True)
class ItemReading:
    key: str
    good_code: str
    name: str
    unit: str
    stock: float
    capacity: float
    reserve: float  # part the residents cannot use (food: emergency reserve), 0 for the tanks
    available: float
    rule_rate: float  # the game's normal net use per week when it applies (O2/H2O without a producer), else -1
    rule_basis: str
    last_demand: float  # O2/H2O: the residents' demand recorded this week (-1 for food: not recorded per region)
    last_used: float
    deficit_ratio: float  # O2/H2O: shortage share recorded this week (0 for food)
    has_producer: bool
    cargo: tuple[CargoLine, ...]


@dataclass(frozen=True, slots=True)
class SupplyView:
    week: int
    start_year: int
    region_id: int
    region_code: str
    region_name: str
    pop: int
    items: tuple[ItemReading, ...]
    timeline: int = 0
    error: str = ""


def _has_producer(st, r: int, gid: int) -> bool:
    b_idx = np.flatnonzero(np.asarray(st.bldg_region_id) == r)
    for b in b_idx.tolist():
        if int(st.bldg_level[b]) > 0 and gid in [int(g) for g in st.bldg_out_good_ids[b]]:
            return True
    return False


def _cargo_lines(st, r: int, gid: int, now: int) -> list[CargoLine]:
    codes = st.region_idx_to_code
    dest = np.asarray(st.escrow_dest_region)
    orig = np.asarray(st.escrow_origin_region)
    good = np.asarray(st.escrow_good_id)
    status = np.asarray(st.escrow_status)
    idx = np.flatnonzero((good == gid) & ((dest == r) | (orig == r)))
    out: list[CargoLine] = []
    for i in idx.tolist():
        s = int(status[i])
        d, o = int(dest[i]), int(orig[i])
        eta = int(st.escrow_eta_week[i])
        hop, plen = int(st.escrow_current_hop[i]), max(1, int(st.escrow_path_len[i]))
        if d == r:
            if s == ESCROW_IN_TRANSIT:
                if int(st.escrow_waiting_window[i]) == 1:
                    kind, in_wk = CARGO_WAITING, -1
                elif hop + 1 < plen:
                    kind, in_wk = CARGO_VIA, -1
                elif eta < now:
                    kind, in_wk = CARGO_OVERDUE, -1
                else:
                    kind, in_wk = CARGO_ARRIVING, eta + 1
            elif s == ESCROW_DELIVERED:
                kind, in_wk = CARGO_DELIVERED, eta + 1
            elif s == ESCROW_LOST:
                kind, in_wk = CARGO_LOST, -1
            else:
                continue
        elif o == r and s in (ESCROW_IN_TRANSIT, ESCROW_DELIVERED, ESCROW_LOST):
            kind, in_wk = (CARGO_OUTBOUND if s == ESCROW_IN_TRANSIT else CARGO_OUTBOUND_DONE), -1
        else:
            continue
        out.append(CargoLine(
            cargo_id=int(st.escrow_cargo_id[i]), status=kind, qty=float(st.escrow_qty[i]), eta_week=eta,
            in_stock_week=in_wk, hop=hop, path_len=plen,
            origin_code=codes[o] if 0 <= o < len(codes) else str(o),
            dest_code=codes[d] if 0 <= d < len(codes) else str(d)))
    out.sort(key=lambda c: c.cargo_id)
    return out


def supply_view(st) -> SupplyView | None:
    """The base's readings this week, or None when this game has no 2035 Shackleton base. Read-only."""
    r = base_region(st)
    if r < 0:
        return None
    now = int(st.current_week)
    pop_mask = (np.asarray(st.pop_region_id) == r) & (np.asarray(st.pop_size) > 0)
    pop = int(np.asarray(st.pop_size)[pop_mask].sum())
    items: list[ItemReading] = []
    for key, code, name, unit, lg_row, is_food in ITEMS:
        gid = GOOD_ID_BY_CODE[code]
        sp = gid - STOCKPILE_OFFSET
        stock = float(st.region_stockpile[r, sp])
        cap = float(st.region_stockpile_max[r, sp])
        cargo = _cargo_lines(st, r, gid, now)
        if key in _OPTIONAL and stock <= EPS and not cargo:
            continue
        reserve = FOOD_RESERVE_SHARE * cap if is_food else 0.0
        available = max(0.0, stock - reserve)
        producer = _has_producer(st, r, gid)
        if lg_row >= 0:
            lg = st.region_local_goods[r, lg_row]
            last_used, last_demand, deficit = float(lg[0]), float(lg[1]), float(lg[3])
            if producer:
                rule_rate, rule_basis = -1.0, "기지 안에서 생산함 → 게임 규칙만으로는 순소비를 알 수 없음"
            else:
                rule_rate = float(pop)
                rule_basis = "게임 규칙: 주민 1명당 주 1 소비, 이 기지에는 생산 건물 없음"
        else:
            last_used, last_demand, deficit = -1.0, -1.0, 0.0
            rule_rate, rule_basis = -1.0, "지역별 식품 소비 기록 없음(시장 구매)"
        items.append(ItemReading(
            key=key, good_code=code, name=name, unit=unit, stock=stock, capacity=cap, reserve=reserve,
            available=available, rule_rate=rule_rate, rule_basis=rule_basis, last_demand=last_demand,
            last_used=last_used, deficit_ratio=deficit, has_producer=producer, cargo=tuple(cargo)))
    names = getattr(st, "region_display_names", [])
    return SupplyView(
        week=now, start_year=int(st.start_year), region_id=r, region_code=st.region_idx_to_code[r],
        region_name=names[r] if r < len(names) else st.region_idx_to_code[r], pop=pop, items=tuple(items))


def safe_supply_view(st) -> SupplyView | None:
    """supply_view that never raises into the worker: an error becomes a view that says so (and nothing else)."""
    try:
        return supply_view(st)
    except Exception as exc:  # noqa: BLE001 - a display error must never stop the simulation thread
        return SupplyView(week=int(getattr(st, "current_week", 0)), start_year=int(getattr(st, "start_year", 0)),
                          region_id=-1, region_code="", region_name="", pop=0, items=(),
                          error=f"보급 화면 계산 오류: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------------------------- session readings
@dataclass(frozen=True, slots=True)
class ItemStatus:
    key: str
    name: str
    unit: str
    stock: float
    reserve: float
    available: float
    capacity: float
    status: str
    status_text: str
    weeks: float  # -1 when there is no estimate
    rate: float | None  # net use per week (negative: the stock grows), None without a basis
    basis_text: str
    next_arrival: CargoLine | None
    next_arrival_qty: float  # all cargo arriving in that same week
    arrival_text: str
    caution: str
    caution_text: str
    receipts: tuple[CargoLine, ...]
    unknown_eta: tuple[CargoLine, ...]
    lost: tuple[CargoLine, ...]
    outbound: tuple[CargoLine, ...]
    notes: tuple[str, ...] = ()
    receipt_credit: tuple[str, ...] = ()  # per receipt: CREDIT_* (manifest vs what the store provably took)


@dataclass
class SupplyTracker:
    """This session's weekly readings of the base (UI memory only: never saved, reset by a load or a week going back)."""

    samples: list[SupplyView] = field(default_factory=list)

    def ingest(self, view: SupplyView | None) -> None:
        if view is None or view.error:
            return
        if self.samples:
            last = self.samples[-1]
            if view.timeline != last.timeline or view.region_id != last.region_id or view.week < last.week:
                self.samples.clear()
            elif view.week == last.week:
                self.samples[-1] = view
                return
        self.samples.append(view)
        while len(self.samples) > 1 and self.samples[-1].week - self.samples[0].week > MAX_HISTORY_WEEKS:
            self.samples.pop(0)

    def _pair(self, a: SupplyView, b: SupplyView, key: str):
        ia = next((x for x in a.items if x.key == key), None)
        ib = next((x for x in b.items if x.key == key), None)
        return ia, ib

    def interval_check(self, a: SupplyView, b: SupplyView, key: str) -> tuple[bool, float, str]:
        """(trusted, manifest delivered in between, why not) for one pair of readings.

        The ledger records each cargo's manifest amount; the store takes min(qty, capacity - stock) at the start of
        the step and the overflow is not recorded. Trusted only when the whole manifest provably went in."""
        ia, ib = self._pair(a, b, key)
        if ia is None or ib is None or b.week <= a.week:
            return False, 0.0, ""
        span = week_span(a.week, b.week)
        if b.week - a.week != 1:
            return False, 0.0, f"{span}: 빠진 주가 있어(입고·넘침 여부 확인 불가) 계산에서 뺌"
        ids_b = {c.cargo_id for c in ib.cargo}
        if any(c.status in _INBOUND_OPEN and c.cargo_id not in ids_b for c in ia.cargo):
            return False, 0.0, f"{span}: 운송 중이던 화물 기록이 원장에서 사라져(칸 재사용) 입고 여부를 알 수 없어 계산에서 뺌"
        manifest = sum(c.qty for c in ib.cargo if c.status == CARGO_DELIVERED and a.week < c.in_stock_week <= b.week)
        if manifest > EPS and ib.capacity > 0.0 and ia.stock + manifest > ib.capacity + EPS:
            return False, manifest, (f"{span}: 입고 전 비축 {ia.stock:,.1f} + 원장 화물량 {manifest:,.1f} > 저장 용량 "
                                     f"{ib.capacity:,.0f} — 넘쳐 버려졌을 수 있는 양을 알 수 없어 계산에서 뺌")
        return True, manifest, ""

    def credit_of(self, key: str, in_stock_week: int) -> str:
        """Whether the store provably took the whole manifest of the cargo that went in at that week's reading."""
        a = next((v for v in self.samples if v.week == in_stock_week - 1), None)
        b = next((v for v in self.samples if v.week == in_stock_week), None)
        if a is None or b is None:
            return CREDIT_UNKNOWN
        ok, manifest, _why = self.interval_check(a, b, key)
        if ok:
            return CREDIT_FULL
        return CREDIT_OVERFLOW_POSSIBLE if manifest > EPS else CREDIT_UNKNOWN

    def measured_rate(self, key: str) -> tuple[float | None, str, tuple[str, ...]]:
        """(net use per week, basis words, notes) from consecutive readings; (None, words, notes) without a basis.

        Net use over a trusted pair of readings = stock before + manifest the ledger delivered here in between (all
        of it provably stored) - stock after - cargo dispatched from here in between (first seen in the later
        reading; exports are not use). Untrusted pairs add neither weeks nor use: nothing trusted -> unknown."""
        notes: list[str] = []
        used_weeks = 0
        drawn = 0.0
        first = last = -1
        for a, b in zip(self.samples, self.samples[1:]):
            ia, ib = self._pair(a, b, key)
            if ia is None or ib is None or b.week <= a.week:
                continue
            ok, delivered, why = self.interval_check(a, b, key)
            if not ok:
                if why:
                    notes.append(why)
                continue
            seen = {c.cargo_id for c in ia.cargo if c.status in (CARGO_OUTBOUND, CARGO_OUTBOUND_DONE)}
            dispatched = sum(c.qty for c in ib.cargo
                             if c.status in (CARGO_OUTBOUND, CARGO_OUTBOUND_DONE) and c.cargo_id not in seen)
            drawn += ia.stock + delivered - ib.stock - dispatched
            used_weeks += b.week - a.week
            first = a.week if first < 0 else first
            last = b.week
        if used_weeks <= 0:
            if notes:
                return None, "최근 순소비 근거 없음 — 믿을 수 있는 관측 구간이 없음(넘침 가능 구간 제외)", tuple(notes)
            return None, "최근 순소비 근거 없음(이번 세션에서 1주 이상 진행한 기록이 필요)", tuple(notes)
        rate = drawn / used_weeks
        return rate, (f"최근 순소비 실측: {week_span(first, last)} 중 믿을 수 있는 {used_weeks}주 평균"
                      "(비축 감소 + 원장 입고량 - 이 기지에서 출고한 양)"), tuple(notes)


def week_span(a: int, b: int) -> str:
    """Two readings' weeks in the HUD's numbering (R2: the same W01.. as the dates; R1 showed the internal 0-based)."""
    return f"W{(a % 52) + 1:02d}→W{(b % 52) + 1:02d}"


def _depletion_step(available: float, rate: float) -> int:
    """The first weekly step (1 = the next one) whose use the available stock can no longer cover."""
    return int(math.floor(available / rate + 1e-9)) + 1


def _was_dry_last_step(tracker: SupplyTracker, view: SupplyView, key: str) -> bool:
    """True when this session's reading one week before this one also had nothing above the reserve, with residents."""
    prev = next((v for v in reversed(tracker.samples) if v.week == view.week - 1 and v.timeline == view.timeline
                 and v.region_id == view.region_id), None)
    if prev is None or prev.pop <= 0:
        return False
    it = next((x for x in prev.items if x.key == key), None)
    return it is not None and it.available <= EPS


def readiness(view: SupplyView, tracker: SupplyTracker | None = None) -> tuple[ItemStatus, ...]:
    """Per-item status, estimate, arrivals and caution for this week's view (pure; never changes the game)."""
    now = view.week
    out: list[ItemStatus] = []
    for it in view.items:
        arriving = [c for c in it.cargo if c.status == CARGO_ARRIVING]
        unknown = tuple(c for c in it.cargo if c.status in (CARGO_VIA, CARGO_WAITING, CARGO_OVERDUE))
        lost = tuple(c for c in it.cargo if c.status == CARGO_LOST)
        outbound = tuple(c for c in it.cargo if c.status == CARGO_OUTBOUND)
        receipts = tuple(sorted((c for c in it.cargo if c.status == CARGO_DELIVERED),
                                key=lambda c: (-c.in_stock_week, -c.cargo_id))[:MAX_RECEIPTS])
        nxt = min(arriving, key=lambda c: (c.in_stock_week, c.cargo_id)) if arriving else None
        nxt_qty = sum(c.qty for c in arriving if nxt is not None and c.in_stock_week == nxt.in_stock_week)

        notes: tuple[str, ...] = ()
        rate: float | None
        if it.rule_rate >= 0.0:
            rate, basis = it.rule_rate, it.rule_basis
        elif tracker is not None:
            rate, basis, notes = tracker.measured_rate(it.key)
        else:
            rate, basis = None, "최근 순소비 근거 없음"

        weeks = -1.0
        short = _FOOD_SHORT.get(it.key, "")
        if short:
            notes = (FOOD_BASKET_NOTE.format(name=short),) + tuple(notes)
        if view.pop <= 0:
            status, text = STATUS_UNCREWED, "무인 — 주민 소비 없음(유지 주수 계산 안 함)"
        elif not short and it.deficit_ratio > EPS:
            status, text = STATUS_DEPLETED, f"실제 고갈 — 이번 주 게임이 부족을 기록함(부족 {it.deficit_ratio * 100:.0f}%)"
        elif short and it.available <= EPS and tracker is not None and _was_dry_last_step(tracker, view, it.key):
            status, text = STATUS_ZERO_TWICE, f"{short} 가용량 0 (연속 두 관측)"
        elif it.available <= EPS:
            status = STATUS_ZERO_STOCK
            if short:
                text = f"{short} 비축 0 (이번 관측)" if it.stock <= EPS else f"{short} 가용량 0 (이번 관측)"
            else:
                text = "비축 0"
        elif rate is None:
            status, text = STATUS_NO_DATA, "데이터 없음 — 예상 유지 주수를 추정하지 않음"
        elif rate <= EPS:
            status, text = STATUS_NO_CONSUMPTION, "순소비 0 이하(비축 유지·증가) — 소진 예상 없음"
        else:
            weeks = it.available / rate
            status = STATUS_ESTIMATE
            text = (f"{short} 비축 추세 기준 약 {weeks:,.1f}주 ({short}만 — 전체 식량·생존 판단 아님)" if short
                    else f"예상 유지 약 {weeks:,.1f}주")

        if nxt is not None:
            steps = nxt.in_stock_week - now
            arr_text = (f"다음 알려진 도착: 화물 #{nxt.cargo_id} 등 {nxt_qty:,.1f}{it.unit}, "
                        f"{week_label(nxt.in_stock_week, view.start_year)} 갱신분부터 비축 반영({steps}주 뒤)")
        elif unknown:
            arr_text = "알려진 예정 도착 없음(예정 미상 화물만 있음)"
        else:
            arr_text = "알려진 예정 도착 없음"

        caution, c_text = CAUTION_NONE, ""
        if (status in (STATUS_ESTIMATE, STATUS_ZERO_STOCK, STATUS_ZERO_TWICE) and rate is not None and rate > EPS
                and nxt is not None):
            d_step = _depletion_step(it.available, rate)
            a_step = nxt.in_stock_week - now
            when = week_label(nxt.in_stock_week, view.start_year)
            if a_step > d_step and short:
                caution = CAUTION_LATE
                c_text = (f"주의({short}만): {short} 가용량이 {d_step}주 뒤 처리에서 0에 닿을 추세인데, "
                          f"다음 알려진 {short} 도착은 {a_step}주 뒤({when}) — 다른 식품 대체는 계산하지 않음")
            elif a_step > d_step:
                caution = CAUTION_LATE
                c_text = f"주의: 비축은 {d_step}주 뒤 처리에서 모자랄 것으로 보이는데, 다음 알려진 도착은 {a_step}주 뒤({when})"
            elif a_step == d_step and short:
                caution = CAUTION_AMBIGUOUS
                c_text = (f"모호({short}만): {short} 도착과 가용량 0 추세가 같은 주({a_step}주 뒤 처리) — "
                          "추정 오차 안에서 어느 쪽이 먼저일지 알 수 없음")
            elif a_step == d_step:
                caution = CAUTION_AMBIGUOUS
                c_text = f"모호: 도착과 소진 예상이 같은 주({a_step}주 뒤 처리) — 추정 오차 안에서 어느 쪽이 먼저일지 알 수 없음"
        credits = tuple(tracker.credit_of(it.key, c.in_stock_week) if tracker is not None else CREDIT_UNKNOWN
                        for c in receipts)
        out.append(ItemStatus(
            key=it.key, name=it.name, unit=it.unit, stock=it.stock, reserve=it.reserve, available=it.available,
            capacity=it.capacity, status=status, status_text=text, weeks=weeks, rate=rate, basis_text=basis,
            next_arrival=nxt, next_arrival_qty=nxt_qty, arrival_text=arr_text, caution=caution, caution_text=c_text,
            receipts=receipts, unknown_eta=unknown, lost=lost, outbound=outbound, notes=notes, receipt_credit=credits))
    return tuple(out)


def panel_html(view: SupplyView | None, statuses: tuple[ItemStatus, ...]) -> str:
    """The supply tab's text (Korean, HTML)."""
    if view is None:
        return ""
    if view.error:
        return view.error
    sy = view.start_year
    head = (f"<b>{view.region_name}</b> 보급 현황 (읽기 전용 시험 화면 — 게임에 아무것도 바꾸지 않음)<br>"
            f"근거 시점: {week_label(view.week, sy)} 주간 처리 후 비축 | 주민 {view.pop:,}명<br>"
            "운송 중인 화물은 지금 비축에 더하지 않습니다. 원장 화물량은 실려 온 양이며, 저장고가 가득 차면 "
            "실제 비축 반영량은 더 적을 수 있습니다.")
    parts = [head]
    for s in statuses:
        res = (f", 지역 비상 비축분 {s.reserve:,.1f}(저장 용량의 20%) 제외 가용 {s.available:,.1f}" if s.reserve > EPS
               else f", 가용 {s.available:,.1f}")
        cap = f" / 저장 용량 {s.capacity:,.0f}" if s.capacity > EPS else ""
        lines = [f"<b>{s.name}</b> — {s.status_text}",
                 f"비축 {s.stock:,.1f}{s.unit}{cap}{res} ({s.unit})"]
        if s.rate is not None and s.rate < -EPS:
            lines.append(f"비축 순증가 {-s.rate:,.1f}{s.unit}/주 — {s.basis_text}")
        elif s.rate is not None:
            lines.append(f"순소비 {s.rate:,.1f}{s.unit}/주 — {s.basis_text}")
        else:
            lines.append(s.basis_text)
        lines.extend(s.notes)
        lines.append(s.arrival_text)
        if s.caution_text:
            lines.append(f"<b>{s.caution_text}</b>")
        for c in s.unknown_eta:
            lines.append(f"화물 #{c.cargo_id} {c.qty:,.1f}{s.unit}: {CARGO_TEXT[c.status]} (구간 {c.hop + 1}/{c.path_len})")
        for n, c in enumerate(s.receipts):
            credit = s.receipt_credit[n] if n < len(s.receipt_credit) else CREDIT_UNKNOWN
            lines.append(f"화물 #{c.cargo_id} 원장 화물량 {c.qty:,.1f}{s.unit}: {CARGO_TEXT[c.status]}, "
                         f"{week_label(c.in_stock_week, sy)} 갱신분 — {CREDIT_TEXT[credit]}")
        for c in s.lost:
            lines.append(f"화물 #{c.cargo_id} {c.qty:,.1f}{s.unit}: {CARGO_TEXT[c.status]}")
        if s.outbound:
            q = sum(c.qty for c in s.outbound)
            lines.append(f"출고 중 {len(s.outbound)}건 {q:,.1f}{s.unit} — 이미 비축에서 빠졌으므로 다시 더하지 않음")
        parts.append("<br>".join(lines))
    return "<br><br>".join(parts)
