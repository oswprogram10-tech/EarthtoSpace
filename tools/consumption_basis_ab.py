"""ETS-M4-CONSUMPTION-PRICE-BASIS-R1: what the residents ordered, received and paid, and how fulfilment reads it.

Runs one game with the opt-in rule (game.population.basket_basis) off or on and prints, at the asked weeks, the residents'
ledger computed here from the raw arrays, independently of the game's own fulfilment:

    T  full basket at the order prices (pop_basket_target_cost)     O  ordered after the cut to the residents' cash
    V  goods received at the order prices                           S  money paid (this week's prices, tariff included)

``S/T`` is the fulfilment without the rule, ``V/T`` with it; ``1 - O/T`` is lost to missing cash, ``(O - V)/T`` to missing
goods. It only reads the state. Example:

    python tools/consumption_basis_ab.py --scenario 1836 --rule off --weeks 187 --show 1,3,187 --out off.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game.core.engine as engine  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import GOOD_ID_BY_CODE, MARKET_GOOD_COUNT  # noqa: E402
from game.economy.price_lag import order_prices  # noqa: E402


class Ledger:
    """Read-only taps around stage 3, 4 and 8 of the running week."""

    def __init__(self) -> None:
        self.s3, self.s4, self.s8 = (engine.stage3_compute_pop_orders, engine.stage4_clear_markets_and_trade,
                                     engine.stage8_pops_lifecycle)
        self.week: dict[str, np.ndarray] = {}

    def __enter__(self) -> "Ledger":
        engine.stage3_compute_pop_orders = self.orders
        engine.stage4_clear_markets_and_trade = self.market
        engine.stage8_pops_lifecycle = self.lifecycle
        return self

    def __exit__(self, *_exc) -> None:
        engine.stage3_compute_pop_orders, engine.stage4_clear_markets_and_trade = self.s3, self.s4
        engine.stage8_pops_lifecycle = self.s8

    def orders(self, st) -> None:
        self.price, self.cash = order_prices(st).copy(), st.pop_cash.copy()
        self.s3(st)

    def market(self, st, *a, **k):
        out = self.s4(st, *a, **k)
        self.paid = self.cash - st.pop_cash  # what really left the residents' accounts
        return out

    def lifecycle(self, st, *a, **k) -> None:
        r = st.pop_region_id
        price = np.concatenate([self.price[st.region_market_id[r], :MARKET_GOOD_COUNT], st.region_local_goods[r, :, 2]], axis=1)
        price = np.where(price <= 0.0, 1.0, price)
        n = np.where(st.pop_size > 0, st.pop_size, 0).astype(np.float64)
        n_pops = n.shape[0]
        target = st.pop_basket_target_cost.copy()
        w = {"n": n, "region": r.copy(), "T": target, "O": (st.pop_order_good_qty * price).sum(1),
             "V": (st.pop_alloc_good_qty * price).sum(1), "S": st.pop_basket_spent.copy(), "cash": self.cash,
             "ordered": st.pop_order_good_qty.sum(1), "received": st.pop_alloc_good_qty.sum(1)}
        t = np.where(target > 0.0, target, 1.0)
        w["paid_basis"] = np.where(target > 0.0, np.minimum(1.0, w["S"] / t), 1.0)
        w["goods_basis"] = np.where(target > 0.0, np.minimum(1.0, w["V"] / t), 1.0)
        w["short"] = np.where(self.cash < target * (1.0 - 1e-9), n, 0.0)
        w["pay_gap"] = float(np.abs(self.paid - w["S"])[n > 0].max())
        self.s8(st, *a, **k)
        w["used"] = st.pop_basket_fulfillment[:n_pops].copy()
        for name in ("sol", "wealth", "radical_ratio", "loyalist_ratio"):
            w[name] = getattr(st, "pop_" + name)[:n_pops].astype(np.float64)
        self.week = w


def _group(w: dict, mask: np.ndarray) -> dict | None:
    n = w["n"] * mask
    people = float(n.sum())
    if people <= 0.0:
        return None
    m = mask & (w["n"] > 0)
    t = float(w["T"][m].sum())
    out = {"pop": int(people), "ordered": float(w["ordered"][m].sum()), "received": float(w["received"][m].sum()),
           "target": t, "paid": float(w["S"][m].sum()), "received_value": float(w["V"][m].sum()),
           "lost_to_cash": 1.0 - float(w["O"][m].sum()) / t if t else 0.0,
           "lost_to_supply": float((w["O"] - w["V"])[m].sum()) / t if t else 0.0,
           "short_people": int(w["short"][m].sum()), "cash": float(w["cash"][m].sum())}
    for k in ("paid_basis", "goods_basis", "used", "sol", "wealth", "radical_ratio", "loyalist_ratio"):
        out[k] = float((w[k] * n).sum() / people)
    return out


def run(scenario: str, rule: bool, weeks: int, show: list[int], ai: str, seed: int, lag: bool = False) -> dict:
    core = engine.SimulationCore.load_scenario(ROOT / "data" / f"scenario_{scenario}.json", seed=seed, basket_basis=rule,
                                                price_lag=lag)
    st = core.state
    ids = list(range(int(st.country_id.shape[0]))) if ai == "all" else []
    code = {int(i): str(c) for c, i in st.region_code_to_idx.items()}
    tag = {i: str(st.country_idx_to_code[i]) for i in range(int(st.country_id.shape[0]))}
    food = [int(GOOD_ID_BY_CODE[g]) for g in ("goods.packaged_food", "goods.grain")]
    start = {r: int(st.pop_size[st.pop_region_id == r].sum()) for r in code}
    low = {r: 1.0 for r in code}
    money0, drift, pay_gap, used_gap = st.total_system_money(), 0.0, 0.0, 0.0
    tot = {"people_weeks": 0.0, "false_shortage": 0.0, "hidden_shortage": 0.0, "used_below_0.7": 0.0, "goods_below_0.7": 0.0}
    out: dict = {"scenario": scenario, "rule": rule, "lag": lag, "ai": ai, "seed": seed, "weeks": {}, "first_cash_short": None}
    t0 = time.perf_counter()
    with Ledger() as led:
        for week in range(1, weeks + 1):
            if ids:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
            before = [float(core.state.market_current_price[0, g]) for g in food]
            core.step_week()
            st, w = core.state, led.week
            n = w["n"]
            money0 += float(st.tick_money_minted) - float(st.tick_money_burned)
            drift = max(drift, abs(st.total_system_money() - money0))
            pay_gap = max(pay_gap, w["pay_gap"])
            used_gap = max(used_gap, float(np.abs(w["used"] - w["goods_basis" if rule else "paid_basis"])[n > 0].max()))
            short = float(w["short"].sum())
            if short and out["first_cash_short"] is None:
                out["first_cash_short"] = {"week": week, "people": int(short)}
            diff = w["goods_basis"] - w["paid_basis"]
            tot["people_weeks"] += float(n.sum())
            tot["false_shortage"] += float(n[diff > 0.05].sum())  # the payment basis reads at least 5%p too low
            tot["hidden_shortage"] += float(n[diff < -0.05].sum())  # ... at least 5%p too high
            tot["used_below_0.7"] += float(n[w["used"] < 0.7].sum())
            tot["goods_below_0.7"] += float(n[w["goods_basis"] < 0.7].sum())
            size = np.bincount(st.pop_region_id, weights=np.maximum(st.pop_size, 0), minlength=st.region_id.shape[0])
            for r, s in start.items():
                if s:
                    low[r] = min(low[r], float(size[r]) / s)
            if week in show:
                owner = st.region_owner_country_id[w["region"]]
                out["weeks"][week] = {
                    "all": _group(w, n > 0), "food_grain_before": before,
                    "food_grain_now": [float(st.market_current_price[0, g]) for g in food],
                    "treasury": {tag.get(c, str(c)): float(v) for c, v in enumerate(st.country_treasury)},
                    "countries": {tag.get(int(c), str(c)): _group(w, owner == c) for c in np.unique(owner)},
                    "regions": {code[r]: dict(_group(w, w["region"] == r) or {"pop": 0}, start_pop=start[r],
                                              turmoil=float(st.region_turmoil[r])) for r in code}}
    out.update(lowest_pop_ratio={code[r]: v for r, v in low.items() if start[r]}, max_money_drift=drift,
               money=st.total_system_money(), max_pay_gap=pay_gap, max_used_gap=used_gap, sums=tot,
               hash=core.get_state_hash(), seconds=round(time.perf_counter() - t0, 1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=("1836", "1957", "2035"), required=True)
    ap.add_argument("--rule", choices=("off", "on"), required=True)
    ap.add_argument("--lag", choices=("off", "on"), default="off", help="orders at last week's prices (game.economy.price_lag)")
    ap.add_argument("--ai", choices=("all", "none"), default="all")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--weeks", type=int, default=187)
    ap.add_argument("--show", default="1,3,187,520,2601")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    res = run(a.scenario, a.rule == "on", a.weeks, [int(x) for x in a.show.split(",")], a.ai, a.seed, a.lag == "on")
    if a.out:
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for week, d in res["weeks"].items():
        g = d["all"]
        print(f"W{week}: ordered {g['ordered']:.1f} received {g['received']:.2f} ({g['received'] / g['ordered']:.2%}) | "
              f"S/T {g['paid_basis']:.2%} V/T {g['goods_basis']:.2%} used {g['used']:.2%} | cash loss {g['lost_to_cash']:.2%} "
              f"supply loss {g['lost_to_supply']:.2%} | short {g['short_people']:,}/{g['pop']:,} | SoL {g['sol']:.3f}")
    print("first cash-short week:", res["first_cash_short"], "| max money drift", res["max_money_drift"],
          "| max |paid - cash out|", res["max_pay_gap"], "| max |used - own calc|", res["max_used_gap"])
    print("lowest region population / start:", min(res["lowest_pop_ratio"].items(), key=lambda kv: kv[1]),
          "| hash", res["hash"][:16], "| seconds", res["seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
