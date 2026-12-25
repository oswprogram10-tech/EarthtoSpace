"""ETS-M5B-BENNU-CASH-STAFFING-COMPARE-R1: one traced run of the four-arm comparison (read-only on the game).

Arms: ``base`` (OFF), ``staffing``, ``cash``, ``both`` (game.economy.staffing_cash). The engine's own stage functions run
unchanged; they are wrapped only to copy numbers between the stages, so a traced run ends in the same state hash as an
untraced one (``--check-hash``, tests/test_m5b_staffing_cash.py).

    python tools/m5b_staffing_cash_compare.py --scenario 2035 --arm both --seed 42 --ai on --weeks 3432 --out both.npz

Written (numpy, one file per run):
* ``reg[T, R, len(REG)]``  per region and window: people, living standard, household money in and out, facility money in and
  out, stock, ordered / delivered cargo. Flows are summed over the window, levels are the window's end.
* ``fac[N, len(FAC)]``     (space regions only) per facility and window: need, order and receipt of its inputs, why it was short,
  cash, wages, dividend, what the cash rule kept back.
* ``cty[T, C, len(CTY)]``  treasury, investment pool, corporations' capital.
* ``meta``                 (JSON) scenario, seed, commit, hashes, the largest error of every balance.

Balances checked every week: all money (start + minted - burned = end), all 66 goods, every facility's books (cash before +
sales - wages - tax - dividend = cash after) and the household cash of every region (named flows = change).

Why a facility was short, different things that look the same on the screen:
* ``units_no_cash``   either never ordered (``need`` - ``ordered``) because the cash left after the coming wages did not pay for it
  (stage 3): a lack of PURCHASING POWER; or ordered and in the store, but the money set aside at last week's price ran out at
  this week's price (stage 4), which also happens to a facility with plenty of cash. The summary tool reports the two apart;
* ``units_no_stock``  ordered, paid for, not there: a real lack of GOODS.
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
    ESCROW_IN_TRANSIT,
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_THERMAL,
    MARKET_GOOD_COUNT,
    STOCKPILE_OFFSET,
    TIER_LIFE_SUPPORT,
)

ARMS = {"base": None, "staffing": "staffing", "cash": "cash", "both": "both"}
SCENARIOS = {"1836": "scenario_1836", "1957": "scenario_1957", "2035": "scenario_2035"}
SP = {k: GOOD_ID_BY_CODE[c] - STOCKPILE_OFFSET for k, c in (("ice", "goods.water_ice"), ("o2", "local.oxygen"), ("h2o", "local.water"))}

# (name, flow?) - a flow is summed over the window, a level is taken at its end
_REG = [("pop", 0), ("births", 1), ("deaths", 1), ("sol", 0), ("basket_fulfillment", 0), ("life_support_min", 0),
        ("hh_cash", 0), ("hh_spent", 1), ("hh_wages", 1), ("hh_dividends", 1), ("hh_public_pay", 1), ("hh_levy", 1),
        ("hh_transfer", 1), ("hh_moved", 1),
        ("f_cash", 0), ("f_sales", 1), ("f_inputs", 1), ("f_wages_due", 1), ("f_wages_paid", 1), ("f_tax", 1), ("f_dividend", 1),
        ("f_hold_weeks", 1), ("f_hold_dividend", 1), ("f_hold_raise", 1), ("f_low_cash", 0), ("f_bankrupt", 0),
        ("jobs", 0), ("employed", 0), ("units_no_cash", 1), ("units_no_stock", 1),
        ("ice", 0), ("o2", 0), ("h2o", 0), ("ice_reorder", 1), ("ice_arrived", 1), ("strategic_arrived", 1), ("ice_in_transit", 0)]
REG = [n for n, _f in _REG]
_FAC = [("week", 0), ("region", 0), ("uid", 0), ("def", 0), ("tier", 0), ("level", 0), ("employed", 0), ("jobs", 0),
        ("efficiency", 0), ("input_ratio", 0), ("runs", 0), ("wage_rate", 0), ("wages_due", 1), ("wages_paid", 1), ("sales", 1),
        ("inputs", 1), ("tax", 1), ("dividend", 1), ("hold_weeks", 1), ("hold_dividend", 1), ("hold_raise", 1), ("cash", 0),
        ("max_reserve", 0), ("cash_at_order", 0), ("need", 1), ("ordered", 1), ("received", 1), ("units_no_cash", 1),
        ("units_no_stock", 1), ("store_before", 0), ("price", 0), ("bankrupt", 0)]
FAC = [n for n, _f in _FAC]
CTY = ["treasury", "investment_pool", "bankrupt_facilities", "gdp"]


class Tracer:
    """Copies numbers between the engine's stages of one game."""

    def __init__(self, core, window: int, facilities: bool) -> None:
        self.core, self.window, self.facilities = core, window, facilities
        self.reg_rows, self.fac_rows, self.cty_rows = [], [], []
        self.err = {"money": 0.0, "goods": 0.0, "facility_books": 0.0, "household": 0.0, "negative_stock": 0.0, "negative_cash": 0.0}
        self.w: dict = {}
        self.flow = None
        self.fflow: dict[int, np.ndarray] = {}
        self.gdp = None

    # ---- helpers
    def _hh(self) -> np.ndarray:
        s = self.core.state
        return np.bincount(s.pop_region_id, weights=s.pop_cash, minlength=len(s.region_id))

    def _by_reg(self, v) -> np.ndarray:
        s = self.core.state
        return np.bincount(s.bldg_region_id, weights=np.asarray(v, dtype=np.float64), minlength=len(s.region_id))

    # ---- the wrappers; each calls the engine's own function once
    def wrap(self):
        s, w, by = self.core.state, self.w, self._by_reg
        real = {n: getattr(E, n) for n in ("stage1_clear_escrows", "stage3_aggregate_orders", "stage4_clear_markets_and_trade",
                                           "stage5_finalize_production", "stage7_accounting_and_dividends",
                                           "stage7_public_payroll", "stage7_recirculate_savings", "stage7_public_spending",
                                           "stage8_pops_lifecycle")}
        pnl = A._stage7_compute_pnl_parallel

        def s1(st):
            w["hh0"] = self._hh()
            before = st.region_stockpile.copy()
            out = real["stage1_clear_escrows"](st)
            w["arrived"] = st.region_stockpile - before
            w["hh1"] = self._hh()
            return out

        def s3(st):
            w["cash_at_order"] = st.bldg_cash_reserve.copy()
            real["stage3_aggregate_orders"](st)
            lvl_emp = st.bldg_level * st.bldg_employment_ratio.astype(np.float64)
            scale = np.where(st.bldg_tier <= TIER_LIFE_SUPPORT, lvl_emp, lvl_emp * st.bldg_efficiency)
            on = (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0) & (st.bldg_throttle > 1e-6)
            use = (st.bldg_in_good_ids >= 0) & (st.bldg_in_good_ids < MARKET_GOOD_COUNT)
            w["need"] = np.where(use & on[:, None], st.bldg_in_qty_per_lvl * scale[:, None], 0.0)

        def s4(st, *a, **k):
            w["store"], w["hh2"] = st.region_stockpile.copy(), self._hh()
            out = real["stage4_clear_markets_and_trade"](st, *a, **k)
            w["hh_spent"] = w["hh2"] - self._hh()
            self._shortage(st)
            return out

        def s5(st):
            real["stage5_finalize_production"](st)
            w["ran"] = (st.bldg_min_input_ratio * st.bldg_efficiency * st.bldg_employment_ratio).astype(np.float64)
            w["input_ratio"], w["eff"] = st.bldg_min_input_ratio.copy(), st.bldg_efficiency.copy()

        def kernel(*a):
            cash, rate, rev, cost, mx = a[4], a[8], a[6], a[7], a[5]
            c0, r0 = cash.copy(), rate.copy()
            due = np.where((a[18] > 0) & (a[19] > 1e-6) & (a[15] == 0), a[11].sum(axis=1) * r0, 0.0)
            shut, emp = a[15].copy(), a[9].copy()
            pnl(*a)
            paid, tax, div = a[12], a[13], a[14]
            alive = (a[18] > 0) & (a[19] > 1e-6) & (shut == 0)
            sales = np.where(alive, rev, 0.0)
            res = np.abs(c0 + sales - paid - tax - div - cash)
            self.err["facility_books"] = max(self.err["facility_books"], float(res.max(initial=0.0)))
            # what the cash rule kept back: the same test the kernel makes, on the cash after wages and tax
            c1, net = c0 + sales - paid - tax, sales - cost - paid - tax
            hold = (a[-1] != 0) & alive & (net > 0) & ~((due > 1e-9) & (paid < due * 0.99)) & (mx > 0) & (c1 < 0.25 * mx)
            kept = np.minimum(0.5 * net, mx - c1)
            w.update(due=due, paid=paid.copy(), tax=tax.copy(), div=div.copy(), sales=sales, cost=np.where(alive, cost, 0.0), hold=hold,
                     hold_div=np.where(hold, np.minimum(net - kept, np.maximum(0.0, c1 - kept)), 0.0),
                     hold_raise=np.where(hold & (emp < 1.0), 0.02 * r0 * a[11].sum(axis=1), 0.0))

        def s7(st):
            w["hh3"] = self._hh()
            real["stage7_accounting_and_dividends"](st)
            w["hh4"] = self._hh()
            workers = np.bincount(st.pop_region_id, weights=(st.pop_size > 0) & (st.pop_profession != 0), minlength=len(st.region_id))
            w["hh_wages"] = np.where(workers > 0, by(w["paid"]), 0.0)

        def step(name, key):
            def f(st):
                h = self._hh()
                out = real[name](st)
                w[key] = self._hh() - h
                return out
            return f

        for n, f in (("stage1_clear_escrows", s1), ("stage3_aggregate_orders", s3), ("stage4_clear_markets_and_trade", s4),
                     ("stage5_finalize_production", s5), ("stage7_accounting_and_dividends", s7),
                     ("stage7_public_payroll", step("stage7_public_payroll", "hh_pay")),
                     ("stage7_recirculate_savings", step("stage7_recirculate_savings", "hh_levy")),
                     ("stage7_public_spending", step("stage7_public_spending", "hh_transfer"))):
            setattr(E, n, f)
        A._stage7_compute_pnl_parallel = kernel

        def restore():
            for n, f in real.items():
                setattr(E, n, f)
            A._stage7_compute_pnl_parallel = pnl
        assert s is self.core.state
        return restore

    def _shortage(self, st) -> None:
        """Split every facility's missing units into "no money for it" and "no goods there" (see the module text)."""
        w, need, sub, got = self.w, self.w["need"], st.bldg_submitted_in_qty, st.bldg_alloc_in_qty
        miss = np.maximum(0.0, sub - got)
        # a facility whose set-aside money is used up stopped at its money; one with money left stopped at the goods
        broke = st.bldg_reserved_cash <= 1e-6 * np.maximum(1.0, w["cash_at_order"])
        stock = np.where(broke[:, None], 0.0, miss)
        gid = st.bldg_in_good_ids
        strat = (gid >= STOCKPILE_OFFSET) & (gid < MARKET_GOOD_COUNT)
        # strategic goods are served from the region's own store: life support, power and heat first, by their orders
        support = strat & (st.bldg_tier <= TIER_LIFE_SUPPORT)[:, None]
        rows, cols = np.nonzero(support & (sub > 0.0))
        if rows.size:
            key = st.bldg_region_id[rows] * GOOD_COUNT + gid[rows, cols]
            asked = np.bincount(key, weights=sub[rows, cols], minlength=len(st.region_id) * GOOD_COUNT)[key]
            store = w["store"][st.bldg_region_id[rows], gid[rows, cols] - STOCKPILE_OFFSET]
            stock[rows, cols] = np.minimum(miss[rows, cols], sub[rows, cols] * np.maximum(0.0, 1.0 - store / asked))
        w["no_stock"] = stock
        w["no_cash"] = np.maximum(0.0, need - sub) + (miss - stock)
        w["ordered"], w["received"] = sub.copy(), got.copy()

    # ---- one week
    def step(self) -> None:
        core, s, w = self.core, self.core.state, self.w
        R = len(s.region_id)
        m0, g0 = s.total_system_money(), s.snapshot_all_goods()
        core.step_week()
        m1, g1 = s.total_system_money(), s.snapshot_all_goods()
        e = self.err
        e["money"] = max(e["money"], abs(m1 - m0 - s.tick_money_minted + s.tick_money_burned))
        e["goods"] = max(e["goods"], float((np.abs(g1 - g0 - s.tick_goods_produced + s.tick_goods_consumed + s.tick_goods_lost)
                                            / np.maximum(1.0, np.abs(g0))).max()))
        e["negative_stock"] = min(e["negative_stock"], float(s.region_stockpile.min(initial=0.0)))
        e["negative_cash"] = min(e["negative_cash"], float(s.bldg_cash_reserve.min(initial=0.0)), float(s.pop_cash.min(initial=0.0)),
                                 float(s.country_treasury.min(initial=0.0)))
        by, cnt = self._by_reg, lambda v: np.bincount(s.pop_region_id, weights=np.asarray(v, dtype=np.float64), minlength=R)
        pop = cnt(s.pop_size)
        cash = self._hh()
        div = w["hh4"] - w["hh3"] - w["hh_wages"]
        pay = w.pop("hh_pay", np.zeros(R))
        named = -w["hh_spent"] + w["hh_wages"] + div + pay + w["hh_levy"] + w["hh_transfer"]
        moved = cash - w["hh0"] - named  # stage 8 only: births, deaths and moves carry cash between groups, regions included
        e["household"] = max(e["household"], abs(float(moved.sum())) / max(1.0, float(cash.sum())))
        transit = s.escrow_status == ESCROW_IN_TRANSIT
        ice_way = transit & (s.escrow_good_id == SP["ice"] + STOCKPILE_OFFSET)
        with np.errstate(invalid="ignore", divide="ignore"):
            sol = np.nan_to_num(cnt(s.pop_sol * s.pop_size) / pop)
            ful = np.nan_to_num(cnt(s.pop_basket_fulfillment * s.pop_size) / pop)
        lg = s.region_local_goods[:, LOCAL_OXYGEN:LOCAL_HABITATION + 2, 3]
        assert LOCAL_THERMAL < LOCAL_HABITATION
        jobs, emp = s.bldg_job_slots.sum(axis=1), s.bldg_employed_by_prof.sum(axis=1)
        low = (s.bldg_level > 0) & (s.bldg_is_bankrupt == 0) & (s.bldg_cash_reserve < 0.25 * s.bldg_max_reserve)
        row = np.stack([
            pop, cnt(s.pop_weekly_births), cnt(s.pop_weekly_deaths), sol, ful, 1.0 - np.clip(lg.max(axis=1), 0, 1), cash, w["hh_spent"],
            w["hh_wages"], div, pay, -w["hh_levy"], w["hh_transfer"], moved,
            by(s.bldg_cash_reserve), by(w["sales"]), by(w["cost"]), by(w["due"]), by(w["paid"]), by(w["tax"]), by(w["div"]),
            by(w["hold"]), by(w["hold_div"]), by(w["hold_raise"]), by(low), by((s.bldg_is_bankrupt != 0) & (s.bldg_level > 0)),
            by(jobs * (s.bldg_level > 0)), by(emp), by(w["no_cash"].sum(axis=1)), by(w["no_stock"].sum(axis=1)),
            s.region_stockpile[:, SP["ice"]], s.region_stockpile[:, SP["o2"]], s.region_stockpile[:, SP["h2o"]],
            s.region_reorder_req[:, SP["ice"]], w["arrived"][:, SP["ice"]], w["arrived"][:, :10].sum(axis=1),
            np.bincount(s.escrow_dest_region[ice_way], weights=s.escrow_qty[ice_way], minlength=R)], axis=1)
        flow = np.array([f for _n, f in _REG], dtype=bool)
        self.flow = np.where(flow, (0.0 if self.flow is None else self.flow) + row, row)
        gdp = np.bincount(np.maximum(0, s.region_owner_country_id), weights=by(np.maximum(0.0, w["sales"] - w["cost"])),
                          minlength=len(s.country_id))
        self.gdp = gdp if self.gdp is None else self.gdp + gdp
        week = int(s.current_week)
        if self.facilities:
            self._facility_week(week)
        if week % self.window == 0:
            self.reg_rows.append(self.flow.astype(np.float32))
            bk = np.bincount(np.maximum(0, s.region_owner_country_id), weights=row[:, REG.index("f_bankrupt")], minlength=len(s.country_id))
            self.cty_rows.append(np.stack([s.country_treasury, s.country_investment_pool, bk, self.gdp], axis=1).astype(np.float64))
            self.flow = self.gdp = None

    def _facility_week(self, week: int) -> None:
        s, w = self.core.state, self.w
        idx = np.nonzero((s.region_has_atmosphere[s.bldg_region_id] == 0) & (s.bldg_level > 0))[0]
        gid = s.bldg_in_good_ids[idx]
        # the store and the price shown are those of the input the facility needs most (one input for all but habitation)
        main = np.argmax(w["need"][idx], axis=1)
        g = gid[np.arange(len(idx)), main]
        r = s.bldg_region_id[idx]
        strat = (g >= STOCKPILE_OFFSET) & (g < MARKET_GOOD_COUNT)
        store = np.where(strat, w["store"][r, np.clip(g - STOCKPILE_OFFSET, 0, w["store"].shape[1] - 1)], np.nan)
        price = np.where(g >= 0, s.market_current_price[s.region_market_id[r], np.clip(g, 0, MARKET_GOOD_COUNT - 1)], np.nan)
        cols = np.stack([np.full(len(idx), week), r, s.bldg_uid[idx], s.bldg_def_id[idx], s.bldg_tier[idx], s.bldg_level[idx],
                         s.bldg_employed_by_prof[idx].sum(axis=1), s.bldg_job_slots[idx].sum(axis=1), w["eff"][idx], w["input_ratio"][idx],
                         w["ran"][idx], s.bldg_wage_rate[idx], w["due"][idx], w["paid"][idx], w["sales"][idx], w["cost"][idx],
                         w["tax"][idx], w["div"][idx], w["hold"][idx], w["hold_div"][idx], w["hold_raise"][idx],
                         s.bldg_cash_reserve[idx], s.bldg_max_reserve[idx], w["cash_at_order"][idx], w["need"][idx].sum(axis=1),
                         w["ordered"][idx].sum(axis=1), w["received"][idx].sum(axis=1), w["no_cash"][idx].sum(axis=1),
                         w["no_stock"][idx].sum(axis=1), store, price, s.bldg_is_bankrupt[idx]], axis=1)
        flows = [i for i, (_n, f) in enumerate(_FAC) if f]
        out = week % self.window == 0
        for line in cols:
            u = int(line[2])
            if u in self.fflow:
                line[flows] += self.fflow[u][flows]
            self.fflow[u] = line
        if out:
            self.fac_rows.append(np.array(list(self.fflow.values()), dtype=np.float32).reshape(-1, len(FAC)))
            self.fflow = {}


def load(scenario: str, arm: str, seed: int):
    return E.SimulationCore.load_scenario(ROOT / "data" / f"{SCENARIOS[scenario]}.json", seed=seed, m5b_staffing_cash=ARMS[arm] or "")


def play(core, ai: bool) -> None:
    if ai:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))


def run(scenario: str, arm: str, seed: int, ai: bool, weeks: int, window: int, facilities: bool, hash_weeks=()) -> tuple[dict, dict]:
    core = load(scenario, arm, seed)
    s, t0 = core.state, time.time()
    tr = Tracer(core, window, facilities)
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
            "hash": hashes, "errors": tr.err, "money_start": m0, "money_end": s.total_system_money(),
            "regions": [str(c) for c in s.region_idx_to_code], "space": [int(x == 0) for x in s.region_has_atmosphere],
            "countries": [str(c) for c in s.country_idx_to_code], "pop_start": start.tolist(), "seconds": round(time.time() - t0, 1),
            "REG": REG, "FAC": FAC, "CTY": CTY,
            "facility_names": {str(int(d)): k[1] for k, i in s.bldg_code_to_idx.items() for d in [s.bldg_def_id[i]]}}
    data = {"reg": np.array(tr.reg_rows, dtype=np.float32), "cty": np.array(tr.cty_rows),
            "fac": np.concatenate(tr.fac_rows) if tr.fac_rows else np.zeros((0, len(FAC)), dtype=np.float32)}
    return meta, data


def untraced_hash(scenario: str, arm: str, seed: int, ai: bool, weeks: int) -> str:
    core = load(scenario, arm, seed)
    for _ in range(weeks):
        play(core, ai)
        core.step_week()
    return core.get_state_hash()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenario", choices=SCENARIOS, default="2035")
    p.add_argument("--arm", choices=ARMS, required=True)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--ai", choices=("on", "off"), default="on")
    p.add_argument("--weeks", type=int, default=3432)
    p.add_argument("--window", type=int, default=1, help="weeks per written row (flows are summed)")
    p.add_argument("--no-facilities", action="store_true")
    p.add_argument("--hash-weeks", default="1300,2000,2600,3432")
    p.add_argument("--check-hash", action="store_true", help="also run without the tracer and compare the final hash")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    meta, data = run(a.scenario, a.arm, a.seed, a.ai == "on", a.weeks, a.window, not a.no_facilities,
                     {int(x) for x in a.hash_weeks.split(",") if x})
    if a.check_hash:
        meta["untraced_same"] = untraced_hash(a.scenario, a.arm, a.seed, a.ai == "on", a.weeks) == meta["hash"][str(a.weeks)]
    np.savez_compressed(a.out, meta=json.dumps(meta, ensure_ascii=False), **data)
    print(a.scenario, a.arm, a.seed, a.ai, a.weeks, meta["hash"][str(a.weeks)][:16], json.dumps(meta["errors"]), meta["seconds"],
          meta.get("untraced_same", ""), flush=True)
    return 0 if meta.get("untraced_same", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
