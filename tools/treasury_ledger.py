"""Where a country's treasury money goes, week by week (read-only; for the EUR/BRZ 2035 question, any start works).

Stage 4 moves treasury money in twelve places inside one compiled function. This tool runs a copy of game/economy/market.py
with a recording line beside each of them (the copy is made from the current source at every start and refused if a place is
not found), and taps every other stage from outside. Two self-checks are printed: the state hash equals an ordinary run,
and the recorded items add up to the change of every treasury.

    python tools/treasury_ledger.py --scenario 2035 --basket on --lag off --weeks 900 --show 520,900 --country EUR
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game.core.engine as engine  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_DELIVERED, ESCROW_IN_TRANSIT, ESCROW_LOST, GOOD_ID_BY_CODE, OWNER_COUNTRY, STOCKPILE_OFFSET, STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
)

KINDS = ("buyer_import_duty", "import_resale", "store_sale", "local_infra", "space_upkeep", "grid_contract",
         "reorder_goods", "reorder_transport", "trade_goods", "trade_transport", "trade_export_duty", "export_duty_income")
WITH_GOOD = tuple(k for k in KINDS if k not in ("space_upkeep", "grid_contract"))
N_GOODS = 66
# (line of the source, how often it occurs, recording lines); {k} = index in KINDS
_K = {k: i for i, k in enumerate(KINDS)}
_SITES = (
    ("country_treasury[m_owner] += total_tariff_paid", ("m_owner", "buyer_import_duty", "g", "total_tariff_paid")),
    ("country_treasury[m_owner] += rem_import_rev", ("m_owner", "import_resale", "g", "rem_import_rev")),
    ("country_treasury[m_owner] += tariff_paid_r", ("m_owner", "buyer_import_duty", "g", "tariff_paid_r")),
    ("country_treasury[r_owner] += money_paid_r", ("r_owner", "store_sale", "g", "money_paid_r")),
    ("country_treasury[r_owner] += paid_sum", ("r_owner", "local_infra", "gid", "paid_sum")),
    ("country_treasury[dest_owner] -= total_money", ("dest_owner", "reorder_goods", "gid", "-ship_qty * unit_price"),
     ("dest_owner", "reorder_transport", "gid", "-ship_qty * surcharge")),
    ("country_treasury[imp_c] -= total_debit", ("imp_c", "trade_goods", "gid", "-qty * p_exp"),
     ("imp_c", "trade_transport", "gid", "-qty * t_cost_unit"), ("imp_c", "trade_export_duty", "gid", "-exp_tariff_total")),
    ("country_treasury[exp_c] += exp_tariff_total", ("exp_c", "export_duty_income", "gid", "exp_tariff_total")),
)


def _instrumented_market():
    src = (ROOT / "game/economy/market.py").read_text(encoding="utf-8")
    lines, out, seen, contracts = src.split("\n"), [], {}, 0
    for ln in lines:
        out.append(ln)
        code, pad = ln.strip(), ln[: len(ln) - len(ln.lstrip())]
        for site, *recs in _SITES:
            if code == site:
                seen[site] = seen.get(site, 0) + 1
                out += [f"{pad}led[{c}, {_K[k]}, {g}] += {v}" for c, k, g, v in recs]
        if code == "country_treasury[r_owner] -= contract":
            kind = ("space_upkeep", "grid_contract")[contracts]
            contracts += 1
            out.append(f"{pad}led[r_owner, {_K[kind]}, 0] += -contract")
    want = {s[0]: 1 for s in _SITES}
    total = sum(ln.strip().startswith("country_treasury[") and ("+=" in ln or "-=" in ln) for ln in lines)
    if seen != want or contracts != 2 or total != len(_SITES) + 2:
        raise SystemExit(f"market.py changed: treasury places found {seen}, {contracts}, {total}; update this tool")
    new = "\n".join(out)
    for a, b in (("    cu_waived_export: np.ndarray,\n) -> np.int64:", "    cu_waived_export: np.ndarray,\n    led: np.ndarray,\n) -> np.int64:"),
                 ("        customs.waived_export,\n", "        customs.waived_export,\n        LED,\n")):
        if new.count(a) != 1:
            raise SystemExit(f"market.py changed: {a!r} not found once; update this tool")
        new = new.replace(a, b)
    new += "\n\nLED = np.zeros((1, 1, 1), dtype=np.float64)\n"
    d = Path(tempfile.gettempdir()) / "ets_treasury_ledger" / hashlib.sha256(new.encode()).hexdigest()[:16]
    d.mkdir(parents=True, exist_ok=True)
    p = d / "market_with_ledger.py"
    if not p.exists():
        p.write_text(new, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("market_with_ledger", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["market_with_ledger"] = mod
    spec.loader.exec_module(mod)
    return mod


def _owner(eid: np.ndarray) -> np.ndarray:
    """Country index of an entity id, -1 for another kind of owner."""
    return np.where((eid >> 56) & 0xFF == OWNER_COUNTRY, eid & 0xFFFFFFFF, -1).astype(np.int64)


class TreasuryLedger:
    """money[item][country], by good where the item has goods; qty[item][country, good]; all cumulative."""

    def __init__(self, n_c: int) -> None:
        self.mod, self.n = _instrumented_market(), n_c
        self.mod.LED = np.zeros((n_c, len(KINDS), N_GOODS))
        self.other: dict[str, np.ndarray] = {}
        self.qty = {k: np.zeros((n_c, N_GOODS)) for k in
                    ("bought", "received_store", "received_market", "overflow", "sold_abroad", "lost")}
        self.sales = {k: np.zeros((n_c, N_GOODS)) for k in ("export_income", "own_cargo_back", "refund")}
        self.saved: list = []

    # -------------------------------------------------------------------------------------- taps
    def __enter__(self) -> "TreasuryLedger":
        self._set(engine, "stage1_clear_escrows", self._arrivals(engine.stage1_clear_escrows))
        self._set(engine, "stage4_clear_markets_and_trade", self._market)
        for name, item in (("stage7_accounting_and_dividends", "taxes_state_firms"), ("stage7_recirculate_savings", "levies"),
                           ("stage7_public_spending", "transfers"), ("advance_missions_week", "missions"),
                           ("advance_leases_week", "leases"), ("advance_research_week", "research")):
            self._set(engine, name, self._delta(getattr(engine, name), item, lambda a: a[0]))
        for name, item in (("apply_pending_commands", "commands_build_fund"), ("_advance_construction_queue", "construction_refunds")):
            self._set(engine.SimulationCore, name, self._delta(getattr(engine.SimulationCore, name), item, lambda a: a[0].state))
        return self

    def __exit__(self, *_exc) -> None:
        for obj, name, f in reversed(self.saved):
            setattr(obj, name, f)

    def _set(self, obj, name, f) -> None:
        self.saved.append((obj, name, getattr(obj, name)))
        setattr(obj, name, f)

    def _delta(self, f, item, state_of):
        def g(*a, **k):
            before = state_of(a).country_treasury.copy()
            out = f(*a, **k)
            d = np.zeros(self.n)
            d[: before.shape[0]] = state_of(a).country_treasury[: before.shape[0]] - before
            self.other[item] = self.other.get(item, 0.0) + d
            return out
        return g

    def _arrivals(self, f):
        def g(st, *a, **k):
            status, stock = st.escrow_status.copy(), st.region_stockpile.copy()
            out = f(st, *a, **k)
            on = status == ESCROW_IN_TRANSIT
            good, buyer, seller = st.escrow_good_id.astype(np.int64), _owner(st.escrow_buyer_entity_id), _owner(st.escrow_seller_entity_id)
            strat = (good >= STRATEGIC_MARKET_START) & (good < STRATEGIC_MARKET_END)
            for mask, who, money, qty in (
                (on & (st.escrow_status == ESCROW_DELIVERED) & (seller >= 0) & (buyer != seller), seller, "export_income", "sold_abroad"),
                (on & (st.escrow_status == ESCROW_DELIVERED) & (seller >= 0) & (buyer == seller), seller, "own_cargo_back", None),
                (on & (st.escrow_status == ESCROW_LOST) & (buyer >= 0), buyer, "refund", "lost")):
                np.add.at(self.sales[money], (who[mask], good[mask]), st.escrow_amount_money[mask])
                if qty:
                    np.add.at(self.qty[qty], (who[mask], good[mask]), st.escrow_qty[mask])
            here = on & (st.escrow_status == ESCROW_DELIVERED) & (buyer >= 0)
            np.add.at(self.qty["received_market"], (buyer[here & ~strat], good[here & ~strat]), st.escrow_qty[here & ~strat])
            s = here & strat
            np.add.at(self.qty["received_store"], (buyer[s], good[s]), st.escrow_qty[s])
            came = np.zeros_like(stock)
            np.add.at(came, (st.escrow_dest_region[s], good[s] - STOCKPILE_OFFSET), st.escrow_qty[s])
            over = np.maximum(0.0, came - (st.region_stockpile - stock))  # paid for, but the store was full
            rr, sp = np.nonzero(over > 1e-9)
            np.add.at(self.qty["overflow"], (st.region_owner_country_id[rr], sp + STOCKPILE_OFFSET), over[rr, sp])
            return out
        return g

    def _market(self, st, *a, **k):
        old = int(st.escrow_next_cargo_id)
        out = self.mod.stage4_clear_markets_and_trade(st, *a, **k)
        new = (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= old)
        np.add.at(self.qty["bought"], (_owner(st.escrow_buyer_entity_id)[new], st.escrow_good_id[new].astype(np.int64)), st.escrow_qty[new])
        return out

    # -------------------------------------------------------------------------------------- reading
    def money(self) -> dict[str, np.ndarray]:
        """item -> [country, good] (goods 0 for items without one)."""
        d = {k: self.mod.LED[:, i, :].copy() for i, k in enumerate(KINDS)}
        d.update({k: v.copy() for k, v in self.sales.items()})
        for k, v in self.other.items():
            d[k] = np.zeros((self.n, N_GOODS))
            d[k][:, 0] = v
        return d


def run(scenario: str, basket: bool, lag: bool, weeks: int, show: list[int], ai: str = "all", seed: int = 42,
        nudge: float = 0.0, check_hash: bool = True) -> dict:
    def fresh():
        c = engine.SimulationCore.load_scenario(ROOT / "data" / f"scenario_{scenario}.json", seed=seed, basket_basis=basket, price_lag=lag)
        c.state.pop_sol[:] += np.float32(nudge)
        return c

    core = fresh()
    st = core.state
    n0 = int(st.country_id.shape[0])
    ids = list(range(n0)) if ai == "all" else []
    code = [str(st.country_idx_to_code[i]) for i in range(n0)]
    name = {int(v): k.split(".", 1)[1] for k, v in GOOD_ID_BY_CODE.items()}
    t0, gap, out, clock = st.country_treasury.copy(), 0.0, {}, time.perf_counter()
    with TreasuryLedger(n0 + 12) as led:
        for w in range(1, weeks + 1):
            if ids:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
            core.step_week()
            st = core.state
            if w in show or w % 100 == 0:
                m = led.money()
                total = sum(v.sum(axis=1) for v in m.values())[:n0]
                gap = max(gap, float(np.abs(st.country_treasury[:n0] - t0 - total).max()))
            if w in show:
                out[w] = {code[c]: {
                    "treasury": float(st.country_treasury[c]), "money": {k: float(v[c].sum()) for k, v in m.items()},
                    "money_by_good": {k: {name[g]: float(v[c, g]) for g in np.nonzero(np.abs(v[c]) > 1.0)[0]}
                                      for k, v in m.items() if k in WITH_GOOD or k in led.sales},
                    "qty": {k: {name[g]: float(v[c, g]) for g in np.nonzero(np.abs(v[c]) > 1e-6)[0]} for k, v in led.qty.items()},
                } for c in range(n0)}
    res = {"scenario": scenario, "basket": basket, "lag": lag, "ai": ai, "seed": seed, "nudge": nudge, "weeks": out,
           "max_ledger_gap": gap, "hash": core.get_state_hash(), "seconds": round(time.perf_counter() - clock, 1)}
    if check_hash:
        plain = fresh()
        for _ in range(min(weeks, 120)):
            if ids:
                plain.enqueue_commands(evaluate_all_ai_countries(plain.create_snapshot(), ids))
            plain.step_week()
        again = fresh()
        with TreasuryLedger(n0 + 12):
            for _ in range(min(weeks, 120)):
                if ids:
                    again.enqueue_commands(evaluate_all_ai_countries(again.create_snapshot(), ids))
                again.step_week()
        res["same_hash_as_plain_run"] = plain.get_state_hash() == again.get_state_hash()
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=("1836", "1957", "2035"), default="2035")
    ap.add_argument("--basket", choices=("off", "on"), default="off")
    ap.add_argument("--lag", choices=("off", "on"), default="off")
    ap.add_argument("--ai", choices=("all", "none"), default="all")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--nudge", type=float, default=0.0, help="added to every starting living standard (chaos check)")
    ap.add_argument("--weeks", type=int, default=520)
    ap.add_argument("--show", default="520")
    ap.add_argument("--country", default="EUR")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--skip-check", action="store_true", help="leave out the second and third run of the hash check")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    res = run(a.scenario, a.basket == "on", a.lag == "on", a.weeks, [int(x) for x in a.show.split(",")], a.ai, a.seed, a.nudge,
              not a.skip_check)
    if a.out:
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for w, d in res["weeks"].items():
        c = d[a.country]
        print(f"W{w} {a.country} treasury {c['treasury'] / 1e6:.2f}M")
        for k, v in sorted(c["money"].items(), key=lambda kv: kv[1]):
            if abs(v) > 1e4:
                top = sorted(c["money_by_good"].get(k, {}).items(), key=lambda kv: -abs(kv[1]))[:4]
                print(f"  {k:22s} {v / 1e6:9.2f}M  " + ", ".join(f"{g} {x / 1e6:.2f}" for g, x in top if abs(x) > 1e4))
        over = {g: round(q) for g, q in c["qty"]["overflow"].items()}
        print("  bought and lost to a full store (units):", over or "none")
    print("ledger closes to", res["max_ledger_gap"], "| same hash as an ordinary run:", res.get("same_hash_as_plain_run", "not checked"),
          "| hash", res["hash"][:16], "| seconds", res["seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
