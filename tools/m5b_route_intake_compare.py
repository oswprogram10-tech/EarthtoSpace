"""ETS-M5B-ROUTE-INTAKE-COMPARE-R1: one traced run of the four-arm comparison (reads the game, changes nothing).

Arms: ``OFF``, ``A``, ``B``, ``AB`` (game.economy.route_intake). The engine's own stage functions run unchanged; they are wrapped only
to copy numbers between the stages, so a traced run ends in the same state hash as an untraced one (``--check-hash``).

    python tools/m5b_route_intake_compare.py --scenario 2035 --arm AB --seed 42 --ai on --weeks 3432 --out ab.npz

Written (numpy, one file per run), flows summed over ``--window`` weeks, levels at its end:
* ``reg[T, R, len(REG)]``          people, living standard, work, household and facility money per region
* ``sup[T, R, 12, len(SUP)]``      per region and stored good (47..58): stock, what plants needed / got, what arrived, went into the store
                                   and was thrown away, what is on its way (cargo that has really left), today's refill order, rule A's
                                   wish, and what plants did not get although the store still held it (they had not set enough money aside)
* ``cty[T, C, len(CTY)]``          treasury, investment pool, GDP
* ``cargo[N, len(CARGO)]``         one line per strategic cargo to a space region, by its permanent id: sender and receiver (region and
                                   country), the week it boarded each leg, weeks waited for a window and for room on a leg, the landing expected when it left, landing,
                                   what went into the store, what did not fit, what was paid. ``landed`` -1: still on its way at the end.
* ``wish[N, len(WISH)]``           rule A's wishes (not cargo): week, region, good, amount, reason, planned landing, first landing after
                                   the pause, source
* ``meta``                         (JSON) scenario, seed, commit, hashes, largest error of every balance, time per week

Balances checked every week: all money, all 66 goods, no negative stock or cash, no store above its limit through cargo, every cargo
id once, arrived = stored + thrown away.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine as E  # noqa: E402
import game.economy.accounting as A  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT, LOCAL_HABITATION, LOCAL_OXYGEN, STOCKPILE_COUNT, STOCKPILE_OFFSET, STRATEGIC_MARKET_START, TIER_LIFE_SUPPORT,
)
from game.economy import inbound, prestock  # noqa: E402
from game.economy.inbound_fast import expected  # noqa: E402
from game.economy.escrow import _phase_penalty_escrow  # noqa: E402
from game.economy.inbound import WINDOW_CLOSED  # noqa: E402

ARMS = {"OFF": "", "A": "A", "B": "B", "AB": "AB"}
SCENARIOS = {"1836": "scenario_1836", "1957": "scenario_1957", "2035": "scenario_2035"}
LEGS = 6

_REG = [("pop", 0), ("sol", 0), ("basket_fulfillment", 0), ("deaths", 1), ("hh_cash", 0), ("jobs", 0), ("employed", 0), ("f_cash", 0),
        ("f_sales", 1), ("f_inputs", 1), ("f_wages", 1), ("f_tax", 1), ("f_dividend", 1), ("f_bankrupt", 0), ("life_support", 0), ("plant_efficiency", 0)]
_SUP = [("stock", 0), ("need", 1), ("got", 1), ("arrived", 1), ("stored", 1), ("overflow", 1), ("on_the_way", 0), ("refill_order", 1),
        ("wish", 1), ("empty_weeks", 1), ("short_weeks", 1), ("sent", 1), ("missing_beside_stock", 1)]
REG, SUP = [n for n, _f in _REG], [n for n, _f in _SUP]
CTY = ["treasury", "investment_pool", "gdp"]
CARGO = ["uid", "good", "qty", "origin", "dest", "seller", "buyer", "sent", "money", "goods_value", "expected", "landed", "stored",
         "overflow", "lost", "wait_window", "wait_room", "legs", *(f"board_{k}" for k in range(LEGS))]
WISH = ["week", "region", "good", "load", "reason", "lands", "until", "source"]
C = {n: i for i, n in enumerate(CARGO)}


class Tracer:
    def __init__(self, core, window: int) -> None:
        self.core, self.window = core, window
        s = core.state
        self.R, self.space = len(s.region_id), s.region_has_atmosphere == 0
        self.reg_rows, self.sup_rows, self.cty_rows, self.cargo, self.wishes = [], [], [], [], []
        self.err = {"money": 0.0, "goods": 0.0, "negative_stock": 0.0, "negative_cash": 0.0, "over_limit": 0.0, "double_uid": 0,
                    "intake": 0.0}
        self.flow = self.sflow = self.gdp = None
        self.w: dict = {}
        self.log = np.zeros((s.escrow_status.shape[0], len(CARGO)))
        self.log[:, 0] = -1
        self.fullest, self.t4 = 0, 0.0

    # ---- cargo
    def _wait(self, st, week: int) -> None:
        """After stage 1: what every cargo on its way is doing."""
        live = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (self.log[:, 0] == st.escrow_cargo_id))
        for i in live[st.escrow_waiting_window[live] == 1]:
            e = int(st.escrow_path_edges[i, st.escrow_current_hop[i]])
            shut = _phase_penalty_escrow(week, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])) >= WINDOW_CLOSED
            self.log[i, C["wait_window" if shut else "wait_room"]] += 1
        run = live[st.escrow_waiting_window[live] == 0]
        hop = st.escrow_current_hop[run].astype(int)
        col = C["board_0"] + hop
        fresh = self.log[run, col] < 0
        self.log[run[fresh], col[fresh]] = week

    def _arrivals(self, st, flags, week: int, store) -> None:
        """The settlement's own order: rows ascending within a region."""
        w = self.w
        w["arrived"], w["stored"] = np.zeros((self.R, STOCKPILE_COUNT)), np.zeros((self.R, STOCKPILE_COUNT))
        level = store.copy()
        for i in np.flatnonzero(flags != 0):
            g, r, q = int(st.escrow_good_id[i]) - STOCKPILE_OFFSET, int(st.escrow_dest_region[i]), float(st.escrow_qty[i])
            known = self.log[i, 0] == st.escrow_cargo_id[i]
            put = 0.0
            if flags[i] == 1 and 0 <= g < STOCKPILE_COUNT:
                cap = float(st.region_stockpile_max[r, g])
                put = min(q, max(0.0, cap - level[r, g])) if cap > 0 else q
                level[r, g] += put
                w["arrived"][r, g] += q
                w["stored"][r, g] += put
            if known:
                line = self.log[i]
                line[C["landed"]], line[C["stored"]] = week, put
                line[C["overflow"]] = q - put if flags[i] == 1 else 0.0
                line[C["lost"]] = float(flags[i] == 2)
                self.cargo.append(line.copy())
                line[0] = -1
        self.err["intake"] = max(self.err["intake"], float(np.abs(level - st.region_stockpile).max()))

    def _departures(self, st, first: int, week: int, price) -> None:
        new = np.flatnonzero((st.escrow_cargo_id >= first) & (st.escrow_status == ESCROW_IN_TRANSIT))
        self.w["sent"] = np.zeros((self.R, STOCKPILE_COUNT))
        for i in new:
            g, o, d = int(st.escrow_good_id[i]), int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i])
            if g < STRATEGIC_MARKET_START:
                continue
            self.w["sent"][o, g - STOCKPILE_OFFSET] += st.escrow_qty[i]
            if not self.space[d]:
                self.log[i, 0] = -1
                continue
            line = self.log[i]
            line[:] = 0.0
            line[C["board_0"]:] = -1
            line[: C["expected"] + 1] = (st.escrow_cargo_id[i], g, st.escrow_qty[i], o, d, int(st.escrow_seller_entity_id[i]) & 0xFFFFFFFF,
                                         int(st.escrow_buyer_entity_id[i]) & 0xFFFFFFFF, week, st.escrow_amount_money[i],
                                         st.escrow_qty[i] * price[st.region_market_id[o], g], -1)
            line[C["landed"]] = -1
            line[C["legs"]], line[C["board_0"]] = st.escrow_path_len[i], week
        if new.size:  # the week the cargo rule would land it, asked once every load of the week has left
            land = expected(st)[0]
            mine = new[self.log[new, 0] == st.escrow_cargo_id[new]]
            self.log[mine, C["expected"]] = land[mine]
        live = st.escrow_status == ESCROW_IN_TRANSIT
        ids = st.escrow_cargo_id[live]
        self.err["double_uid"] += int(ids.size - np.unique(ids).size)
        self.fullest = max(self.fullest, int(live.sum()))

    # ---- the wrappers; each calls the engine's own function once
    def wrap(self):
        w = self.w
        real = {n: getattr(E, n) for n in ("stage1_clear_escrows", "stage4_clear_markets_and_trade")}
        pnl, plan = A._stage7_compute_pnl_parallel, prestock.plan
        w["wish"] = np.zeros((self.R, STOCKPILE_COUNT))

        def s1(st):
            store = st.region_stockpile.copy()
            flags = real["stage1_clear_escrows"](st)
            week = int(st.current_week)
            self._arrivals(st, flags, week, store)
            self._wait(st, week)
            return flags

        def s4(st, *a, **k):
            first = int(st.escrow_next_cargo_id)
            w["order"] = st.region_reorder_req.copy()
            w["wish"] = np.zeros((self.R, STOCKPILE_COUNT))
            t = time.perf_counter()
            out = real["stage4_clear_markets_and_trade"](st, *a, **k)
            self.t4 += time.perf_counter() - t
            self._departures(st, first, int(st.current_week), st.market_current_price)
            gid, sub, got = st.bldg_in_good_ids, st.bldg_submitted_in_qty, st.bldg_alloc_in_qty
            w["need"], w["got"] = np.zeros((self.R, STOCKPILE_COUNT)), np.zeros((self.R, STOCKPILE_COUNT))
            on = (gid >= STOCKPILE_OFFSET) & (gid < STOCKPILE_OFFSET + 10) & (st.bldg_tier <= TIER_LIFE_SUPPORT)[:, None]
            b, c = np.nonzero(on)
            np.add.at(w["need"], (st.bldg_region_id[b], gid[b, c] - STOCKPILE_OFFSET), sub[b, c])
            np.add.at(w["got"], (st.bldg_region_id[b], gid[b, c] - STOCKPILE_OFFSET), got[b, c])
            return out

        def planned(st, ahead):
            p = plan(st, ahead)
            w["wish"][:, :10] = p.load
            r, g = np.nonzero(self.space[:, None] & (p.reason != prestock.NOTHING_USED) & (p.reason != prestock.NO_PAUSE) & (p.reason != prestock.COVERED))
            if r.size:
                self.wishes.append(np.stack([np.full(r.size, int(st.current_week)), r, g + STRATEGIC_MARKET_START, p.load[r, g], p.reason[r, g],
                                             p.lands[r, g], p.until[r, g], p.source[r, g]], axis=1).astype(np.float32))
            return p

        def kernel(*a):
            rev, cost, shut = a[6], a[7], a[15].copy()
            pnl(*a)
            alive = (a[18] > 0) & (a[19] > 1e-6) & (shut == 0)
            w.update(paid=a[12].copy(), tax=a[13].copy(), div=a[14].copy(), sales=np.where(alive, rev, 0.0), cost=np.where(alive, cost, 0.0))

        E.stage1_clear_escrows, E.stage4_clear_markets_and_trade = s1, s4
        A._stage7_compute_pnl_parallel, prestock.plan = kernel, planned

        def restore():
            for n, f in real.items():
                setattr(E, n, f)
            A._stage7_compute_pnl_parallel, prestock.plan = pnl, plan
        return restore

    # ---- one week
    def step(self) -> None:
        core, s, w, R = self.core, self.core.state, self.w, self.R
        m0, g0 = s.total_system_money(), s.snapshot_all_goods()
        core.step_week()
        m1, g1, e = s.total_system_money(), s.snapshot_all_goods(), self.err
        e["money"] = max(e["money"], abs(m1 - m0 - s.tick_money_minted + s.tick_money_burned))
        e["goods"] = max(e["goods"], float((np.abs(g1 - g0 - s.tick_goods_produced + s.tick_goods_consumed + s.tick_goods_lost)
                                            / np.maximum(1.0, np.abs(g0))).max()))
        e["negative_stock"] = min(e["negative_stock"], float(s.region_stockpile.min(initial=0.0)))
        e["negative_cash"] = min(e["negative_cash"], float(s.bldg_cash_reserve.min(initial=0.0)), float(s.pop_cash.min(initial=0.0)),
                                 float(s.country_treasury.min(initial=0.0)))
        lim = s.region_stockpile_max[:, :10]
        e["over_limit"] = max(e["over_limit"], float(np.where(lim > 0, s.region_stockpile[:, :10] - lim, 0.0).max()))
        by = lambda v: np.bincount(s.bldg_region_id, weights=np.asarray(v, dtype=np.float64), minlength=R)  # noqa: E731
        cnt = lambda v: np.bincount(s.pop_region_id, weights=np.asarray(v, dtype=np.float64), minlength=R)  # noqa: E731
        pop = cnt(s.pop_size)
        with np.errstate(invalid="ignore", divide="ignore"):
            sol = np.nan_to_num(cnt(s.pop_sol * s.pop_size) / pop)
            ful = np.nan_to_num(cnt(s.pop_basket_fulfillment * s.pop_size) / pop)
        up = s.bldg_level > 0
        eff = np.ones(R)  # power and heat of the region, as its worst served life-support building got them
        np.minimum.at(eff, s.bldg_region_id[up & (s.bldg_tier <= TIER_LIFE_SUPPORT)], s.bldg_efficiency[up & (s.bldg_tier <= TIER_LIFE_SUPPORT)])
        reg = np.stack([pop, sol, ful, cnt(s.pop_weekly_deaths), cnt(s.pop_cash), by(s.bldg_job_slots.sum(axis=1) * up),
                        by(s.bldg_employed_by_prof.sum(axis=1)), by(s.bldg_cash_reserve), by(w["sales"]), by(w["cost"]), by(w["paid"]),
                        by(w["tax"]), by(w["div"]), by((s.bldg_is_bankrupt != 0) & up),
                        1.0 - np.clip(s.region_local_goods[:, LOCAL_OXYGEN:LOCAL_HABITATION + 2, 3].max(axis=1), 0, 1), eff], axis=1)
        fly = s.escrow_status == ESCROW_IN_TRANSIT
        fly &= s.escrow_good_id >= STOCKPILE_OFFSET
        way = np.zeros((R, STOCKPILE_COUNT))
        np.add.at(way, (s.escrow_dest_region[fly], s.escrow_good_id[fly].astype(int) - STOCKPILE_OFFSET), s.escrow_qty[fly])
        used = w["need"] > 1e-9
        sup = np.stack([s.region_stockpile, w["need"], w["got"], w["arrived"], w["stored"], w["arrived"] - w["stored"], way, w["order"],
                        w["wish"], used & (s.region_stockpile <= 1e-6), used & (w["got"] < w["need"] * (1 - 1e-6)), w["sent"],
                        np.minimum(s.region_stockpile, np.maximum(0.0, w["need"] - w["got"]))], axis=2)
        gdp = np.bincount(np.maximum(0, s.region_owner_country_id), weights=by(np.maximum(0.0, w["sales"] - w["cost"])), minlength=len(s.country_id))
        fr, fs = np.array([f for _n, f in _REG], bool), np.array([f for _n, f in _SUP], bool)
        self.flow = reg if self.flow is None else np.where(fr, self.flow + reg, reg)
        self.sflow = sup if self.sflow is None else np.where(fs, self.sflow + sup, sup)
        if self.gdp is not None:
            gdp[: len(self.gdp)] += self.gdp
        self.gdp = gdp
        if int(s.current_week) % self.window == 0:
            self.reg_rows.append(self.flow.astype(np.float32))
            self.sup_rows.append(self.sflow.astype(np.float32))
            row = np.zeros((max(12, len(s.country_id)), 3))
            row[: len(s.country_id)] = np.stack([s.country_treasury, s.country_investment_pool, self.gdp], axis=1)
            self.cty_rows.append(row)
            self.flow = self.sflow = self.gdp = None

    def data(self) -> dict:
        rest = self.log[self.log[:, 0] >= 0]
        c = np.concatenate([np.array(self.cargo).reshape(-1, len(CARGO)), rest])
        n = max((r.shape[0] for r in self.cty_rows), default=0)
        cty = np.array([np.pad(r, ((0, n - r.shape[0]), (0, 0))) for r in self.cty_rows])
        return {"reg": np.array(self.reg_rows), "sup": np.array(self.sup_rows), "cty": cty, "cargo": c[np.argsort(c[:, 0])].astype(np.float32),
                "wish": np.concatenate(self.wishes) if self.wishes else np.zeros((0, len(WISH)), np.float32)}


def load(scenario: str, arm: str, seed: int):
    return E.SimulationCore.load_scenario(ROOT / "data" / f"{SCENARIOS[scenario]}.json", seed=seed, m5b_route_intake=ARMS[arm])


def play(core, ai: bool) -> None:
    if ai:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))


def run(scenario: str, arm: str, seed: int, ai: bool, weeks: int, window: int, hash_weeks=()) -> tuple[dict, dict]:
    core = load(scenario, arm, seed)
    s, t0 = core.state, time.time()
    tr = Tracer(core, window)
    start = np.bincount(s.pop_region_id, weights=s.pop_size, minlength=len(s.region_id))
    hashes, m0 = {}, s.total_system_money()
    restore = tr.wrap()
    try:
        for _ in range(weeks):
            play(core, ai)
            tr.step()
            if int(s.current_week) in hash_weeks or int(s.current_week) == weeks:
                hashes[str(int(s.current_week))] = core.get_state_hash()
    finally:
        restore()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    meta = {"scenario": scenario, "arm": arm, "seed": seed, "ai": ai, "weeks": weeks, "window": window, "commit": commit,
            "hash": hashes, "errors": tr.err, "money_start": m0, "money_end": s.total_system_money(), "cargo_rows": int(tr.log.shape[0]),
            "most_cargo": tr.fullest, "regions": [str(c) for c in s.region_idx_to_code], "space": [int(x) for x in tr.space],
            "stock_max": s.region_stockpile_max.tolist(), "countries": [str(c) for c in s.country_idx_to_code], "pop_start": start.tolist(),
            "seconds": round(time.time() - t0, 1), "market_seconds": round(tr.t4, 1), "REG": REG, "SUP": SUP, "CTY": CTY, "CARGO": CARGO,
            "WISH": WISH, "REASONS": list(prestock.REASONS)}
    return meta, tr.data()


def untraced(scenario: str, arm: str, seed: int, ai: bool, weeks: int) -> tuple[str, float]:
    core = load(scenario, arm, seed)
    play(core, ai)
    core.step_week()  # compiles
    t0 = time.perf_counter()
    for _ in range(weeks - 1):
        play(core, ai)
        core.step_week()
    return core.get_state_hash(), 1000 * (time.perf_counter() - t0) / max(1, weeks - 1)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenario", choices=SCENARIOS, default="2035")
    p.add_argument("--arm", choices=ARMS, required=True)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--ai", choices=("on", "off"), default="on")
    p.add_argument("--weeks", type=int, default=3432)
    p.add_argument("--window", type=int, default=1)
    p.add_argument("--hash-weeks", default="1300,2000,2600,3432")
    p.add_argument("--check-hash", action="store_true", help="also run without the tracer: the same final hash, and the time per week")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    ai = a.ai == "on"
    meta, data = run(a.scenario, a.arm, a.seed, ai, a.weeks, a.window, {int(x) for x in a.hash_weeks.split(",") if x})
    if a.check_hash:
        h, meta["ms_per_week_untraced"] = untraced(a.scenario, a.arm, a.seed, ai, a.weeks)
        meta["untraced_same"] = h == meta["hash"][str(a.weeks)]
    np.savez_compressed(a.out, meta=json.dumps(meta, ensure_ascii=False), **data)
    print(a.scenario, a.arm, a.seed, a.ai, a.weeks, meta["hash"][str(a.weeks)][:16], json.dumps(meta["errors"]), meta["seconds"],
          meta.get("untraced_same", ""), flush=True)
    return 0 if meta.get("untraced_same", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
