"""1836 civilian cash-flow root audit (developer diagnostic, read-only, OFF unless run by hand).

Follows every unit of money through one week, stage by stage, and adds the weeks up into windows:

* **Account matrix.** Before and after each engine stage function the tool reads the balance of every money account:
  pop cash by profession, the cash of pop rows with 0 people, building cash by building type, each treasury, the
  investment pools, corporations, cargo money in transit, construction deposits and the stage-4 sales a building
  has been paid but not yet booked (``bldg_revenue`` between stage 4 and the stage-7 PnL). The change of each
  account in each stage, summed over a window, gives the stock-flow table. Per stage, the changes of all accounts
  must add up to that stage's minted minus burned money, and per window the start balance plus all changes must
  give the end balance. Both identities are checked.
* **Stage 7.** The income ledger's own rows (wages, dividends, taxes, public pay, transfers, levies) are summed by
  payer class -> payee class (building type, profession, treasury, pool).
* **Stage 4.** Household purchases are valued good by good. The base price goes to the goods' sellers, split
  exactly as the market splits it (local producers by their supplied quantity, arrivals to the market owner's
  treasury). The tariff goes to the treasury.
* **Wages.** Per building type: jobs held when wages were paid, wage rate, wages due, wages paid.
* **Checkpoints.** Balances by account, profession and country; the richest 10 % of living people (the boundary
  cohort counts in part; rows with 0 people are outside the group and the denominator and shown apart); rows with 0
  people that still hold cash or own a facility.
* **Dividends to rows with 0 people.** The first week (and the number of weeks) in which a stage-7 dividend row
  pays a pop row that has 0 people.

The tool adds no simulation rule, sets no target and changes no state. The engine's stage functions are called
unchanged. They are wrapped only while an audited game runs, and the wrappers only copy numbers. Hashes and save
bytes are compared with a run that has no tool (``--compare``), or with an earlier run's hash file
(``--hash-reference``).

Usage (repository root)::

    python tools/cash_flow_root_audit.py --weeks 52 --seed 42 --compare --out cf.json
    python tools/cash_flow_root_audit.py --weeks 2600 --seed 42 --out cf_ai.json --hash-reference r2_ai.json
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    LOCAL_GOOD_OFFSET,
    MARKET_GOOD_COUNT,
    PROF_FARMER,
    PROF_NAME_BY_ID,
    PROFESSION_COUNT,
)
from game.population import income_ledger as il  # noqa: E402

MAX_WEEKS = 2600
STAGES = (
    "stage1_clear_escrows",
    "stage2_tiered_infrastructure",
    "stage3_aggregate_orders",
    "stage3_compute_pop_orders",
    "stage4_clear_markets_and_trade",
    "stage5_finalize_production",
    "stage6_life_support_judgment",
    "stage6_release_reserved_cash",
    "stage7_accounting_and_dividends",
    "stage7_public_payroll",
    "stage7_recirculate_savings",
    "stage7_public_spending",
    "stage8_pops_lifecycle",
)
DEFAULT_WINDOWS = ((1, 52), (53, 104), (105, 156), (157, 208), (209, 260), (261, 390), (391, 520), (521, 1040),
                   (1041, 2600))
KIND_NAME = {il.WAGE: "wage", il.WAGE_UNPLACED: "wage_unplaced", il.DIVIDEND: "dividend",
             il.DIVIDEND_WITHHOLD: "dividend_withheld_to_pool", il.DIVIDEND_RETAINED: "dividend_retained",
             il.TAX: "tax", il.ADMIN_SALARY: "public_pay", il.MILITARY_PAY: "public_pay",
             il.EDUCATION_PAY: "public_pay", il.RELIGION_PUBLIC: "public_pay", il.PUBLIC_TRANSFER: "public_transfer",
             il.SAVINGS_LEVY: "savings_levy", il.POOL_RETURN: "pool_return"}
STAPLE_CODES = ("goods.grain", "goods.packaged_food", "goods.fish")


def _staple_ids() -> np.ndarray:
    from game.population.baskets import BASKET_GOOD_IDS

    g = np.asarray(BASKET_GOOD_IDS[0], dtype=np.int64)
    return g[g >= 0]


def _type_names(st) -> list[str]:
    """Building type names, each once. ``bldg_idx_to_key`` has one entry per building definition and many
    definitions share a type key, so the same name appears many times there."""
    out: list[str] = []
    for k in st.bldg_idx_to_key:
        n = str(k).replace("building.", "")
        if n not in out:
            out.append(n)
    return out


class Accounts:
    """Names and balances of every money account (the same accounts ``total_system_money`` counts)."""

    def __init__(self, st):
        self.types = _type_names(st)
        self.codes = list(st.country_idx_to_code)
        self.names = ([f"pop:{PROF_NAME_BY_ID[q]}" for q in range(PROFESSION_COUNT)] + ["pop_rows_with_0_people"]
                      + [f"bldg:{t}" for t in self.types] + ["bldg_sales_not_yet_booked"]
                      + [f"treasury:{c}" for c in self.codes]
                      + ["investment_pool", "corp_capital", "cargo_money_in_transit", "construction_deposits",
                         "construction_deposits_spent_not_yet_debited"])
        self.n = len(self.names)
        self._defmap = np.zeros(0, dtype=np.int64)

    def tid(self, st) -> np.ndarray:
        """Type index (into ``self.types``) of every building, from its definition id."""
        keys = st.bldg_idx_to_key
        if self._defmap.shape[0] != len(keys):
            m = np.empty(len(keys), dtype=np.int64)
            for i, k in enumerate(keys):
                n = str(k).replace("building.", "")
                if n not in self.types:
                    raise RuntimeError(f"building type {n!r} appeared after the start; the account list is fixed")
                m[i] = self.types.index(n)
            self._defmap = m
        return self._defmap[np.asarray(st.bldg_def_id, dtype=np.int64)]

    def read(self, st, pending: bool, constr_pending: float = 0.0) -> np.ndarray:
        n_t, n_c = len(self.types), len(self.codes)
        out = np.zeros(self.n, dtype=np.float64)
        sz = np.asarray(st.pop_size)
        cash = np.asarray(st.pop_cash, dtype=np.float64)
        alive = sz > 0
        out[:PROFESSION_COUNT] = np.bincount(np.asarray(st.pop_profession)[alive], weights=cash[alive],
                                             minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]
        out[PROFESSION_COUNT] = float(cash[~alive].sum())
        o = PROFESSION_COUNT + 1
        tid = self.tid(st)
        bc = np.asarray(st.bldg_cash_reserve, dtype=np.float64) + np.asarray(st.bldg_reserved_cash, dtype=np.float64)
        out[o:o + n_t] = np.bincount(tid, weights=bc, minlength=n_t)[:n_t]
        o += n_t
        out[o] = float(np.asarray(st.bldg_revenue, dtype=np.float64).sum()) if pending else 0.0
        o += 1
        out[o:o + n_c] = np.asarray(st.country_treasury, dtype=np.float64)[:n_c]
        o += n_c
        out[o] = float(np.sum(st.country_investment_pool))
        out[o + 1] = float(np.sum(st.corp_capital))
        tr = st.escrow_status == ESCROW_IN_TRANSIT
        out[o + 2] = float(np.asarray(st.escrow_amount_money, dtype=np.float64)[tr].sum()) if np.any(tr) else 0.0
        out[o + 3] = float(sum(float(it.get("escrow_cash", 0.0)) for it in st.construction_queue))
        # stage 4 pays construction materials from a copy of the deposits; the queue is debited at the
        # construction step after stage 6. In between, the spent part is carried here as a negative amount.
        out[o + 4] = constr_pending
        return out


class _Window:
    def __init__(self, acc: Accounts, lo: int, hi: int):
        self.lo, self.hi = lo, hi
        self.flow: dict[str, np.ndarray] = {}
        self.resid: dict[str, float] = {}
        self.start: np.ndarray | None = None
        self.end: np.ndarray | None = None
        self.ledger: dict[tuple[str, str, str], float] = {}
        self.spend_base: dict[tuple[str, str], float] = {}
        self.spend_tariff: dict[str, float] = {}
        self.receipts: dict[str, float] = {}
        self.wages: dict[str, np.ndarray] = {}  # type -> [jobs, slots, due, paid] summed over weeks
        self.people: np.ndarray = np.zeros(PROFESSION_COUNT)
        self.target_cost: np.ndarray = np.zeros(PROFESSION_COUNT)
        self.spent: np.ndarray = np.zeros(PROFESSION_COUNT)
        self.cash_capped_people: np.ndarray = np.zeros(PROFESSION_COUNT)
        self.staple_qty: np.ndarray = np.zeros(PROFESSION_COUNT)
        self.staple_base: np.ndarray = np.zeros(PROFESSION_COUNT)
        self.weeks = 0
        self.problems: list[str] = []


def _add(d: dict, k, v) -> None:
    d[k] = d.get(k, 0.0) + v


class Tracer:
    """Wraps the engine's stage functions for one audited game and adds up what moved."""

    def __init__(self, core, windows):
        self.core = core
        self.st = core.state
        self.acc = Accounts(self.st)
        self.windows = [_Window(self.acc, lo, hi) for lo, hi in windows]
        self.win: _Window | None = None
        self.pending = False
        self.constr_pending = 0.0
        self.prev: np.ndarray | None = None
        self.prev_mb = (0.0, 0.0)
        self.prev_name = "week_start"
        self._saved: dict[str, object] = {}
        self.staple = _staple_ids()
        self.pre4: dict | None = None
        self.pre7: dict | None = None
        self.weekly: list[list] = []
        # first week a stage-7 dividend row pays a pop row with 0 people (classified as the ledger table does)
        self.div0: dict = {"first_week": None, "first_week_amount": 0.0, "weeks_with_any": 0, "total": 0.0}

    # ---- stage boundaries ------------------------------------------------------------------------------------
    def _mark(self, label: str) -> None:
        st = self.st
        now = self.acc.read(st, self.pending, self.constr_pending)
        mb = (float(st.tick_money_minted), float(st.tick_money_burned))
        if self.win is not None and self.prev is not None:
            d = now - self.prev
            w = self.win
            if label not in w.flow:
                w.flow[label] = np.zeros(self.acc.n)
            w.flow[label] += d
            r = float(d.sum()) - ((mb[0] - self.prev_mb[0]) - (mb[1] - self.prev_mb[1]))
            w.resid[label] = w.resid.get(label, 0.0) + r
        self.prev, self.prev_mb = now, mb

    def begin_week(self) -> None:
        wk = int(self.st.current_week) + 1
        self.win = next((w for w in self.windows if w.lo <= wk <= w.hi), None)
        self.pending = False
        self.constr_pending = 0.0
        self.prev = self.acc.read(self.st, False)
        self.prev_mb = (0.0, 0.0)  # step_week sets tick_money_minted/burned to 0 before anything moves
        if self.win is not None and self.win.start is None:
            self.win.start = self.prev.copy()
        self.prev_name = "week_start"
        self.pre4 = self.pre7 = None

    def end_week(self) -> None:
        self._mark(f"after:{self.prev_name}")
        if self.win is not None:
            self.win.end = self.prev.copy()
            self.win.weeks += 1

    def _before(self, name: str) -> None:
        if name == "stage7_accounting_and_dividends":
            self.constr_pending = 0.0  # the construction step (just run) has debited the queue deposits
        self._mark(f"between:{self.prev_name}->{name}" if self.prev_name != "week_start" else f"before:{name}")
        if name == "stage4_clear_markets_and_trade":
            self._pre_market()
        if name == "stage7_accounting_and_dividends":
            self._pre_pnl()

    def _after(self, name: str) -> None:
        if name == "stage4_clear_markets_and_trade":
            self.pending = True  # sales paid in stage 4, booked into the building's cash by the stage-7 PnL
        if name == "stage7_accounting_and_dividends":
            self.pending = False
        self._mark(name)
        if name == "stage3_compute_pop_orders":
            self._after_orders()
        if name == "stage4_clear_markets_and_trade":
            self._after_market()
        if name == "stage7_accounting_and_dividends":
            self._after_pnl()
        if name == "stage7_public_spending":
            self._after_stage7()
        self.prev_name = name

    def __enter__(self):
        import game.core.engine as eng

        for name in STAGES:
            orig = getattr(eng, name)
            self._saved[name] = orig

            def wrap(*a, _o=orig, _n=name, **k):
                if a and a[0] is self.st:
                    self._before(_n)
                    esc = a[5] if _n == "stage4_clear_markets_and_trade" and len(a) > 5 else None
                    e0 = float(np.sum(esc)) if esc is not None and len(esc) else 0.0
                    r = _o(*a, **k)
                    if esc is not None and len(esc):
                        self.constr_pending = float(np.sum(esc)) - e0  # minus what stage 4 spent
                    self._after(_n)
                    return r
                return _o(*a, **k)

            setattr(eng, name, wrap)
        return self

    def __exit__(self, *exc):
        import game.core.engine as eng

        for name, orig in self._saved.items():
            setattr(eng, name, orig)
        return False

    # ---- stage 3: basket targets and who is cut by cash --------------------------------------------------------
    def _after_orders(self) -> None:
        w = self.win
        if w is None:
            return
        st = self.st
        sz = np.asarray(st.pop_size).astype(np.float64)
        alive = sz > 0
        prof = np.asarray(st.pop_profession)
        tc = np.asarray(st.pop_basket_target_cost, dtype=np.float64)
        cash = np.asarray(st.pop_cash, dtype=np.float64)
        w.people += np.bincount(prof[alive], weights=sz[alive], minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]
        w.target_cost += np.bincount(prof[alive], weights=tc[alive], minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]
        cut = alive & (tc > cash) & (tc > 0)
        w.cash_capped_people += np.bincount(prof[cut], weights=sz[cut], minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]

    # ---- stage 4: household purchases and who receives them ---------------------------------------------------
    def _pre_market(self) -> None:
        st = self.st
        n_m = int(st.market_owner_country_id.shape[0])
        n_t = len(self.acc.types)
        contrib = np.zeros((n_m, GENERAL_GOOD_END, n_t))
        ok = (np.asarray(st.bldg_is_bankrupt) == 0) & (np.asarray(st.bldg_level) > 0)
        bm = np.asarray(st.region_market_id)[np.asarray(st.bldg_region_id)]
        tid = self.acc.tid(st)
        for slot in range(4):
            g = np.asarray(st.bldg_out_good_ids[:, slot], dtype=np.int64)
            amt = np.asarray(st.bldg_prev_tick_actual_output[:, slot], dtype=np.float64)
            m = ok & (g >= 0) & (g < GENERAL_GOOD_END) & (amt > 0)
            np.add.at(contrib, (bm[m], g[m], tid[m]), amt[m])
        arrived = np.asarray(st.market_inbound_general_supply, dtype=np.float64)[:, :GENERAL_GOOD_END].copy()
        # strategic goods (staples included) clear per region; sales go to the region's producers by capacity
        n_s = MARKET_GOOD_COUNT - GENERAL_GOOD_END
        cap_s = np.zeros((int(st.region_id.shape[0]), n_s, n_t))
        br = np.asarray(st.bldg_region_id)
        nb = np.asarray(st.bldg_is_bankrupt) == 0
        for slot in range(4):
            g = np.asarray(st.bldg_out_good_ids[:, slot], dtype=np.int64)
            c = (np.asarray(st.bldg_out_qty_per_lvl[:, slot], dtype=np.float64) * np.asarray(st.bldg_level)
                 * np.asarray(st.bldg_employment_ratio, dtype=np.float64)
                 * np.asarray(st.bldg_efficiency, dtype=np.float64))
            m = nb & (g >= GENERAL_GOOD_END) & (g < MARKET_GOOD_COUNT) & (c > 0)
            np.add.at(cap_s, (br[m], g[m] - GENERAL_GOOD_END, tid[m]), c[m])
        self.pre4 = {"contrib": contrib, "arrived": arrived, "cap_s": cap_s}

    def _after_market(self) -> None:
        w = self.win
        st = self.st
        if w is None or self.pre4 is None:
            return
        n_p = int(st.pop_size.shape[0])
        alive = np.asarray(st.pop_size) > 0
        prof = np.asarray(st.pop_profession)
        pr = np.asarray(st.pop_region_id)
        pm = np.asarray(st.region_market_id)[pr]
        alloc = np.asarray(st.pop_alloc_good_qty, dtype=np.float64)
        price = np.zeros_like(alloc)
        price[:, :MARKET_GOOD_COUNT] = np.asarray(st.market_current_price, dtype=np.float64)[pm, :MARKET_GOOD_COUNT]
        n_loc = alloc.shape[1] - LOCAL_GOOD_OFFSET
        price[:, LOCAL_GOOD_OFFSET:] = np.asarray(st.region_local_goods, dtype=np.float64)[pr, :n_loc, 2]
        base = alloc * price
        spent = np.asarray(st.pop_basket_spent, dtype=np.float64)
        tariff = spent - base.sum(axis=1)
        if n_p and float(tariff.min()) < -1e-6 * max(1.0, float(spent.max())):
            w.problems.append(f"week {int(st.current_week) + 1}: household base value above money spent")
        w.spent += np.bincount(prof, weights=spent, minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]
        w.staple_qty += np.bincount(prof, weights=alloc[:, self.staple].sum(1), minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]
        w.staple_base += np.bincount(prof, weights=base[:, self.staple].sum(1), minlength=PROFESSION_COUNT)[:PROFESSION_COUNT]
        by_prof_good = np.zeros((PROFESSION_COUNT, alloc.shape[1]))
        np.add.at(by_prof_good, prof, base)
        for q, g in zip(*np.nonzero(by_prof_good)):
            _add(w.spend_base, (PROF_NAME_BY_ID[int(q)], GOOD_CODE_BY_ID[int(g)]), float(by_prof_good[q, g]))
        for q in range(PROFESSION_COUNT):
            t = float(tariff[prof == q].sum())
            if t:
                _add(w.spend_tariff, PROF_NAME_BY_ID[q], t)
        _add(w.receipts, "treasury:tariff_on_household_purchases", float(tariff.sum()))
        # general goods: the seller split of the market (local supply shares, the rest to the market owner)
        n_m = self.pre4["contrib"].shape[0]
        hh = np.zeros((n_m, alloc.shape[1]))
        np.add.at(hh, pm, base)
        contrib, arrived = self.pre4["contrib"], self.pre4["arrived"]
        types = self.acc.types
        sup = contrib.sum(axis=2) + arrived
        g_hh = hh[:, :GENERAL_GOOD_END]
        has = g_hh > 0
        unexplained = float(g_hh[has & (sup <= 0)].sum())
        if unexplained:
            w.problems.append(f"week {int(st.current_week) + 1}: household purchase {unexplained} with no supply")
        frac = np.where(sup > 0, g_hh / np.where(sup > 0, sup, 1.0), 0.0)
        to_type = np.einsum("mg,mgt->t", frac, contrib)
        for t in np.nonzero(to_type)[0]:
            _add(w.receipts, f"bldg:{types[int(t)]}", float(to_type[t]))
        _add(w.receipts, "treasury:market_owner_for_arrived_goods", float((frac * arrived).sum()))
        n_r = int(st.region_id.shape[0])
        hs = np.zeros((n_r, MARKET_GOOD_COUNT - GENERAL_GOOD_END))
        np.add.at(hs, pr, base[:, GENERAL_GOOD_END:MARKET_GOOD_COUNT])
        cap_s = self.pre4["cap_s"]
        css = cap_s.sum(axis=2)
        sf = np.where(css > 0, hs / np.where(css > 0, css, 1.0), 0.0)
        to_type_s = np.einsum("rg,rgt->t", sf, cap_s)
        for t in np.nonzero(to_type_s)[0]:
            _add(w.receipts, f"bldg:{types[int(t)]}", float(to_type_s[t]))
        _add(w.receipts, "treasury:region_owner_strategic_goods_without_producer", float(hs[css <= 0].sum()))
        # local goods: the region's producers of that good by capacity, else the region owner's treasury
        loc = np.zeros((int(st.region_id.shape[0]), n_loc))
        np.add.at(loc, pr, base[:, LOCAL_GOOD_OFFSET:])
        ok = np.asarray(st.bldg_is_bankrupt) == 0
        br = np.asarray(st.bldg_region_id)
        tid = self.acc.tid(st)
        capm = np.zeros((int(st.region_id.shape[0]), n_loc, len(types)))
        for slot in range(4):
            g = np.asarray(st.bldg_out_good_ids[:, slot], dtype=np.int64)
            c = (np.asarray(st.bldg_out_qty_per_lvl[:, slot], dtype=np.float64) * np.asarray(st.bldg_level)
                 * np.asarray(st.bldg_efficiency, dtype=np.float64))
            m = ok & (g >= LOCAL_GOOD_OFFSET) & (c > 0)
            np.add.at(capm, (br[m], g[m] - LOCAL_GOOD_OFFSET, tid[m]), c[m])
        cs = capm.sum(axis=2)
        lf = np.where(cs > 0, loc / np.where(cs > 0, cs, 1.0), 0.0)
        to_type_l = np.einsum("rl,rlt->t", lf, capm)
        for t in np.nonzero(to_type_l)[0]:
            _add(w.receipts, f"bldg:{types[int(t)]}", float(to_type_l[t]))
        _add(w.receipts, "treasury:local_goods_without_producer", float(loc[cs <= 0].sum()))
        del alive

    # ---- stage 7: wages by building type, then the ledger ----------------------------------------------------
    def _pre_pnl(self) -> None:
        st = self.st
        act = ((np.asarray(st.bldg_level) > 0) & (np.asarray(st.bldg_throttle, dtype=np.float64) > 1e-6)
               & (np.asarray(st.bldg_is_bankrupt) == 0))
        emp = np.asarray(st.bldg_employed_by_prof).sum(axis=1).astype(np.float64)
        self.pre7 = {"act": act, "emp": emp, "rate": np.asarray(st.bldg_wage_rate, dtype=np.float64).copy(),
                     "slots": np.asarray(st.bldg_job_slots).sum(axis=1).astype(np.float64)}

    def _after_pnl(self) -> None:
        w, p = self.win, self.pre7
        if w is None or p is None:
            return
        st = self.st
        tid = self.acc.tid(st)
        n_t = len(self.acc.types)
        a = p["act"]
        rows = np.stack([
            np.bincount(tid[a], weights=p["emp"][a], minlength=n_t)[:n_t],
            np.bincount(tid[a], weights=p["slots"][a], minlength=n_t)[:n_t],
            np.bincount(tid[a], weights=(p["emp"] * p["rate"])[a], minlength=n_t)[:n_t],
            np.bincount(tid, weights=np.asarray(st.bldg_wages_paid, dtype=np.float64), minlength=n_t)[:n_t],
        ])
        for t in range(n_t):
            if rows[:, t].any():
                k = self.acc.types[t]
                w.wages[k] = w.wages.get(k, np.zeros(4)) + rows[:, t]

    def _class(self, et: np.ndarray, ei: np.ndarray) -> list[str]:
        st = self.st
        sz = np.asarray(st.pop_size)
        prof = np.asarray(st.pop_profession)
        tid = self.acc.tid(st)
        out = []
        for e, i in zip(et.tolist(), ei.tolist()):
            if e == il.ENT_POP:
                out.append(("pop0:" if sz[i] <= 0 else "pop:") + PROF_NAME_BY_ID[int(prof[i])])
            elif e == il.ENT_BUILDING:
                out.append("bldg:" + self.acc.types[int(tid[i])])
            elif e == il.ENT_COUNTRY:
                out.append("treasury:" + self.acc.codes[int(i)])
            elif e == il.ENT_INVEST_POOL:
                out.append("investment_pool")
            elif e == il.ENT_CORP:
                out.append("corp_capital")
            else:
                out.append(f"entity{int(e)}")
        return out

    def _after_stage7(self) -> None:
        w = self.win
        led = il.current(self.st)
        if w is None or led is None or not led.kind:
            return
        kind = np.concatenate(led.kind).astype(np.int64)
        amt = np.concatenate(led.amount).astype(np.float64)
        pt, pr = np.concatenate(led.payer_type).astype(np.int64), np.concatenate(led.payer).astype(np.int64)
        et, er = np.concatenate(led.payee_type).astype(np.int64), np.concatenate(led.payee).astype(np.int64)
        # aggregate first by (kind, payer entity, payee entity) so the class lookup runs once per pair
        key = np.stack([kind, pt, pr, et, er], axis=1)
        uk, inv = np.unique(key, axis=0, return_inverse=True)
        s = np.bincount(inv.reshape(-1), weights=amt, minlength=uk.shape[0])
        pc = self._class(uk[:, 1], uk[:, 2])
        ec = self._class(uk[:, 3], uk[:, 4])
        szn = np.asarray(self.st.pop_size)
        d0 = (kind == il.DIVIDEND) & (et == il.ENT_POP)
        d0[d0] = szn[er[d0]] <= 0
        if d0.any():
            amt0 = float(amt[d0].sum())
            if self.div0["first_week"] is None:
                self.div0["first_week"] = int(self.st.current_week) + 1
                self.div0["first_week_amount"] = amt0
            self.div0["weeks_with_any"] += 1
            self.div0["total"] += amt0
        for j in range(uk.shape[0]):
            _add(w.ledger, (KIND_NAME.get(int(uk[j, 0]), f"kind{int(uk[j, 0])}"), pc[j], ec[j]), float(s[j]))
        st = self.st
        sz = np.asarray(st.pop_size).astype(np.float64)
        prof = np.asarray(st.pop_profession)
        cash = np.asarray(st.pop_cash, dtype=np.float64)
        far = (prof == PROF_FARMER) & (sz > 0)
        farm_t = self.acc.types.index("earth_farm") if "earth_farm" in self.acc.types else -1
        fb = self.acc.tid(st) == farm_t
        paid = np.asarray(st.bldg_wages_paid, dtype=np.float64)
        jobs = self.pre7["emp"] if self.pre7 is not None else np.zeros(paid.shape[0])
        pm = np.asarray(st.region_market_id)[np.asarray(st.pop_region_id)]
        grain = GOOD_CODE_BY_ID.index("goods.grain")
        gp = np.asarray(st.market_current_price, dtype=np.float64)[pm, grain]
        alive = sz > 0
        self.weekly.append([
            int(st.current_week) + 1, round(float(cash[far].sum()), 3), round(float(cash.sum()), 3),
            round(float(cash[alive & (prof == PROF_NAME_BY_ID.index("ENGINEER"))].sum()), 3),
            round(float(paid[fb].sum()), 3), round(float(jobs[fb].sum()), 1), round(float(paid.sum()), 3),
            round(float((gp[alive] * sz[alive]).sum() / max(1.0, sz[alive].sum())), 6),
            round(float(np.sum(st.country_treasury)), 3), round(float(np.asarray(st.pop_basket_spent).sum()), 3)])


def top_decile(sz: np.ndarray, cash: np.ndarray, prof: np.ndarray, owner_rows: np.ndarray, uid: np.ndarray,
               frac: float = 0.10) -> dict:
    """The richest ``frac`` of the living people, by cash per person.

    Cohorts are taken from the highest cash per person down. The cohort on the boundary counts only for the part of
    its people that fills the group to exactly ``frac`` of the living people, with the same part of its cash. Rows
    with 0 people are left out of both the group and the denominator (living pop cash); their cash is reported
    beside it. ``r1_whole_cohorts`` keeps the root R1 method (boundary cohort taken whole, denominator = all pop
    cash including rows with 0 people) so earlier reports can be traced; it is not the corrected value.
    """
    sz = np.asarray(sz, dtype=np.float64)
    cash = np.asarray(cash, dtype=np.float64)
    alive = sz > 0
    idx = np.nonzero(alive)[0]
    live_people, live_cash = float(sz[idx].sum()), float(cash[idx].sum())
    zero_cash = float(cash[~alive].sum())
    out = {"people": 0.0, "cash": 0.0, "share_of_live_pop_cash": None, "target_people": frac * live_people,
           "live_pop_people": live_people, "live_pop_cash": live_cash,
           "rows_with_0_people_cash_not_in_denominator": zero_cash, "rows_with_0_people": int((~alive).sum()),
           "whole_cohorts": 0, "cohorts_touched": 0, "boundary": None, "by_profession": {},
           "facility_owner_cohorts_touched": 0, "r1_whole_cohorts": None}
    if idx.size == 0:
        return out
    o = idx[np.argsort(-(cash[idx] / sz[idx]), kind="stable")]
    so = sz[o]
    before = np.cumsum(so) - so
    target = frac * live_people
    w = np.clip((target - before) / so, 0.0, 1.0)  # part of each cohort that is in the group
    touched = w > 0
    people, top_cash = float((so * w).sum()), float((cash[o] * w).sum())
    out.update(people=people, cash=top_cash, share_of_live_pop_cash=top_cash / live_cash if live_cash else None,
               whole_cohorts=int((w >= 1.0).sum()), cohorts_touched=int(touched.sum()),
               facility_owner_cohorts_touched=int(np.isin(o[touched], owner_rows).sum()))
    part = np.nonzero(touched & (w < 1.0))[0]
    if part.size:
        j = int(part[0])
        r = int(o[j])
        out["boundary"] = {"row": r, "uid": int(uid[r]), "profession": PROF_NAME_BY_ID[int(prof[r])],
                           "fraction": float(w[j]), "people_counted": float(so[j] * w[j]),
                           "people_in_cohort": float(so[j]), "cash_counted": float(cash[r] * w[j]),
                           "cash_in_cohort": float(cash[r])}
    pq = np.asarray(prof)[o]
    for q in range(PROFESSION_COUNT):
        m = touched & (pq == q)
        if m.any():
            out["by_profession"][PROF_NAME_BY_ID[q]] = {
                "people": float((so * w)[m].sum()), "cash": float((cash[o] * w)[m].sum()),
                "cohorts_touched": int(m.sum()), "whole_cohorts": int((m & (w >= 1.0)).sum())}
    k = int(np.searchsorted(np.cumsum(so), target)) + 1  # the R1 rule, kept only for tracing
    t1 = o[:k]
    out["r1_whole_cohorts"] = {"people": float(sz[t1].sum()), "cash": float(cash[t1].sum()), "cohorts": k,
                               "pop_cash_total_incl_rows_with_0_people": float(cash.sum()),
                               "share": float(cash[t1].sum() / cash.sum()) if cash.sum() else None}
    return out


def checkpoint(st, acc: Accounts) -> dict:
    """Balances and who holds them, at the end of a week."""
    from game.core.constants import OWNER_POP

    sz = np.asarray(st.pop_size).astype(np.float64)
    cash = np.asarray(st.pop_cash, dtype=np.float64)
    prof = np.asarray(st.pop_profession)
    alive = sz > 0
    own_c = np.asarray(st.region_owner_country_id)[np.asarray(st.pop_region_id)]
    oe = np.asarray(st.bldg_owner_entity_id, dtype=np.int64)
    etype = ((oe >> 56) & 0xFF).astype(np.int64)
    eidx = (oe & 0xFFFFFFFF).astype(np.int64)
    owner_rows = np.unique(eidx[etype == OWNER_POP])
    bal = acc.read(st, False)
    by_prof = {}
    for q in range(PROFESSION_COUNT):
        m = prof == q
        if not m.any():
            continue
        by_prof[PROF_NAME_BY_ID[q]] = {
            "people": int(sz[m & alive].sum()), "cash": float(cash[m & alive].sum()),
            "cohorts": int((m & alive).sum()), "rows_with_0_people": int((m & ~alive).sum()),
            "cash_in_rows_with_0_people": float(cash[m & ~alive].sum()),
            "facility_owner_cohorts": int(np.isin(np.nonzero(m)[0], owner_rows).sum())}
    top = top_decile(sz, cash, prof, owner_rows, np.asarray(st.pop_uid))
    by_country = {}
    codes = acc.codes
    for c in range(len(codes)):
        m = own_c == c
        far = m & (prof == PROF_FARMER)
        by_country[codes[c]] = {"people": int(sz[m & alive].sum()), "pop_cash": float(cash[m].sum()),
                                "farmer_people": int(sz[far & alive].sum()), "farmer_cash": float(cash[far].sum()),
                                "treasury": float(st.country_treasury[c])}
    zero_owner = [int(r) for r in owner_rows.tolist() if sz[r] <= 0]
    return {"week": int(st.current_week), "accounts": dict(zip(acc.names, bal.tolist())),
            "total_system_money": float(st.total_system_money()), "accounts_sum": float(bal.sum()),
            "by_profession": by_prof, "by_country": by_country,
            "top_decile": top,
            "rows_with_0_people": {"rows": int((~alive).sum()), "cash": float(cash[~alive].sum()),
                                   "people_live": float(sz[alive].sum()), "cash_live": float(cash[alive].sum()),
                                   "facility_owner_rows": len(zero_owner),
                                   "facilities_owned": int(np.isin(eidx[etype == OWNER_POP], zero_owner).sum())},
            "facility_owners": {"owner_cohorts": int(owner_rows.shape[0]),
                                "owner_people": int(sz[owner_rows].sum()), "owner_cash": float(cash[owner_rows].sum()),
                                "facilities_by_owner_type": {str(int(t)): int(n) for t, n in
                                                             zip(*np.unique(etype, return_counts=True))}}}


def _win_out(w: _Window, acc: Accounts) -> dict:
    flows = {k: v for k, v in w.flow.items()}
    total = sum(flows.values()) if flows else np.zeros(acc.n)
    sf_err = (np.abs(w.start + total - w.end).max() if w.start is not None and w.end is not None else None)
    stage_acc = {}
    for k, v in flows.items():
        nz = {acc.names[i]: float(v[i]) for i in np.nonzero(np.abs(v) > 1e-9)[0]}
        if nz:
            stage_acc[k] = nz
    wages = {k: dict(zip(("jobs", "slots", "due", "paid"), v.tolist())) for k, v in sorted(w.wages.items())}
    per_prof = {}
    for q in range(PROFESSION_COUNT):
        if w.people[q] <= 0:
            continue
        per_prof[PROF_NAME_BY_ID[q]] = {
            "people_weeks": float(w.people[q]), "basket_target_cost": float(w.target_cost[q]),
            "spent": float(w.spent[q]), "people_weeks_cut_by_cash": float(w.cash_capped_people[q]),
            "staple_qty": float(w.staple_qty[q]), "staple_base_value": float(w.staple_base[q])}
    led = {}
    for (k, a, b), v in sorted(w.ledger.items()):
        led.setdefault(k, {})[f"{a} -> {b}"] = v
    spend = {}
    for (q, g), v in sorted(w.spend_base.items()):
        spend.setdefault(q, {})[g] = v
    return {"weeks": [w.lo, w.hi], "weeks_played": w.weeks,
            "start": dict(zip(acc.names, w.start.tolist())) if w.start is not None else None,
            "end": dict(zip(acc.names, w.end.tolist())) if w.end is not None else None,
            "stock_flow_max_abs_error": float(sf_err) if sf_err is not None else None,
            "stage_residual_minus_minted_burned": {k: float(v) for k, v in w.resid.items()},
            "stage_account_changes": stage_acc, "ledger": led, "household_spending_base": spend,
            "household_spending_tariff": w.spend_tariff, "household_purchase_receipts": w.receipts,
            "wages_by_building_type": wages, "per_profession": per_prof, "problems": w.problems}


def _reversed_scenario(scenario: str, td: Path) -> str:
    d = json.loads(Path(scenario).read_text(encoding="utf-8"))
    d["countries"] = list(reversed(d["countries"]))
    p = td / Path(scenario).name
    p.write_text(json.dumps(d), encoding="utf-8")
    return str(p)


def run(scenario: str, weeks: int, seed: int, all_ai: bool, audit: bool, save_to: str | None = None,
        windows=DEFAULT_WINDOWS, checkpoints=(0, 52, 104, 156, 208, 260, 390, 520, 1040, 2600)) -> dict:
    if not 1 <= int(weeks) <= MAX_WEEKS:
        raise ValueError(f"weeks must be 1..{MAX_WEEKS}")
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    weeks = int(weeks)
    wins = [(lo, min(hi, weeks)) for lo, hi in windows if lo <= weeks]
    cps = sorted({c for c in checkpoints if c <= weeks} | {0, weeks})
    res = {"scenario": Path(scenario).name, "seed": int(seed), "all_ai": bool(all_ai), "audit": bool(audit),
           "weeks": weeks, "hash": [st.compute_state_hash()], "checkpoints": {}, "windows": []}
    tr = Tracer(core, wins) if audit else None
    if audit:
        res["account_names"] = tr.acc.names
        res["checkpoints"]["0"] = checkpoint(st, tr.acc)
    n_c = int(st.country_id.shape[0])
    with (tr if tr is not None else contextlib.nullcontext()):
        for _ in range(weeks):
            if all_ai:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
            if tr is not None:
                tr.begin_week()
            core.step_week()
            if tr is not None:
                tr.end_week()
                if int(st.current_week) in cps:
                    res["checkpoints"][str(int(st.current_week))] = checkpoint(st, tr.acc)
            res["hash"].append(st.compute_state_hash())
    if tr is not None:
        res["windows"] = [_win_out(w, tr.acc) for w in tr.windows]
        res["weekly"] = tr.weekly
        res["dividend_to_rows_with_0_people"] = dict(tr.div0)
        res["weekly_columns"] = ["week", "farmer_cash_end_s7", "pop_cash_end_s7", "engineer_cash_end_s7",
                                 "farm_wages_paid", "farm_jobs_at_pay", "all_wages_paid", "grain_price_popweighted",
                                 "treasury_total_end_s7", "household_spent_s4"]
    if save_to:
        from game.core.persistence import save_simulation

        save_simulation(core, save_to)
    return res


def checks(res: dict) -> list[str]:
    """Identities: per stage sum of changes = minted - burned; per window start + changes = end; checkpoints."""
    bad = []
    for w in res.get("windows", []):
        scale = max(1.0, abs(sum((w["start"] or {}).values())))
        for k, v in w["stage_residual_minus_minted_burned"].items():
            if abs(v) > 1e-9 * scale:
                bad.append(f"weeks {w['weeks']}: {k} moves {v} not explained by minted/burned")
        if w["stock_flow_max_abs_error"] is None or w["stock_flow_max_abs_error"] > 1e-9 * scale:
            bad.append(f"weeks {w['weeks']}: start + changes != end ({w['stock_flow_max_abs_error']})")
        bad += w["problems"]
    for k, c in res.get("checkpoints", {}).items():
        if abs(c["accounts_sum"] - c["total_system_money"]) > 1e-9 * max(1.0, c["total_system_money"]):
            bad.append(f"week {k}: accounts {c['accounts_sum']} != total_system_money {c['total_system_money']}")
    return bad


def main(argv: list[str] | None = None) -> int:
    import hashlib

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", default="data/scenario_1836.json")
    ap.add_argument("--weeks", type=int, default=52)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--compare", action="store_true", help="also play the same game without the tool and compare")
    ap.add_argument("--hash-reference", help="JSON with a 'hash' list (and optional 'final_save_sha256') to compare")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as td:
        on_p = os.path.join(td, "on.sgs")
        res = run(a.scenario, a.weeks, a.seed, not a.no_ai, audit=True, save_to=on_p)
        res["final_save_sha256"] = hashlib.sha256(Path(on_p).read_bytes()).hexdigest()
        if a.compare:
            off_p = os.path.join(td, "off.sgs")
            off = run(a.scenario, a.weeks, a.seed, not a.no_ai, audit=False, save_to=off_p)
            res["compare"] = {"hash_identical": off["hash"] == res["hash"],
                              "save_identical": Path(off_p).read_bytes() == Path(on_p).read_bytes()}
    if a.hash_reference:
        ref = json.loads(Path(a.hash_reference).read_text(encoding="utf-8"))
        rh = ref["hash"]
        res["hash_reference"] = {"weeks_compared": min(len(rh), len(res["hash"])),
                                 "hash_identical": rh == res["hash"],
                                 "save_identical": ref.get("final_save_sha256") == res["final_save_sha256"]
                                 if ref.get("final_save_sha256") else None}
    res["checks_failed"] = checks(res)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    c, h = res.get("compare", {}), res.get("hash_reference", {})
    print(f"weeks={a.weeks} seed={a.seed} ai={not a.no_ai} checks_failed={len(res['checks_failed'])} "
          f"hash_final={res['hash'][-1][:16]} save={res['final_save_sha256'][:16]} compare={c} reference={h}")
    for b in res["checks_failed"][:10]:
        print("  ", b)
    ok = not res["checks_failed"] and all(c.values()) and all(v is not False for v in h.values())
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
