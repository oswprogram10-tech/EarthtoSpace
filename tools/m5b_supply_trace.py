"""ETS-SOLID31-GIANT4-CROSS60: why did a cargo for a new base not leave this week? Read-only diagnosis.

Plays the same game as tools/m5b_solid_worlds_flow.py and only looks: the state is copied before and after the market
stage, nothing is written into it. ``--check`` plays the same weeks once more without looking and compares the final hash.

Every week in which the base still misses a good (its store asks for it) gets exactly one answer, in the order in which the
game itself decides:

  shipped       a cargo left for the base
  no_stock      every store of the owner or its market is at or below its keep-back share (20% on Earth, 50% in space)
  below_load    a store has something to spare, but less than the smallest load a base accepts (a quarter of its store)
  base_stock    only a space store has it, and that store keeps it for its own next resupply
  taken         a region served earlier in the same week took it
  window        the first leg's launch window is closed
  capacity      the first leg is full this week
  cash          the owner's treasury cannot pay for one unit
  other         none of these (0 is expected)

The second table is the book of the good in the owner's stores while the base waits: what arrived from where, what left for
where, and what was produced less consumed there. The third asks every foreign market weekly why it did not sell more.

    .venv\\Scripts\\python tools/m5b_supply_trace.py neptune_orbit --owner BRZ --seed 777 --weeks 9000
    .venv\\Scripts\\python tools/m5b_supply_trace.py umbriel --design --weeks 9000
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_solid_worlds_flow as flow  # noqa: E402  (sets the thread count before numpy loads)

import numpy as np  # noqa: E402

import game.core.engine as engine  # noqa: E402
from game.core.commands import FrontierCommand  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, GOOD_ID_BY_CODE, LAW_SLOT_TRADE, STOCKPILE_OFFSET,
)
from game.economy.logistics import build_market_path_tables, build_region_path_tables, build_region_supply_lead_weeks  # noqa: E402
from game.economy.market import (  # noqa: E402
    _strategic_export_reserve_table, _trade_law_tariffs, compute_effective_surcharge, compute_latitude_multiplier,
    compute_phase_penalty,
)
from game.space import frontier as F, settlement as S  # noqa: E402

CAUSES = ("shipped", "no_stock", "below_load", "base_stock", "taken", "window", "capacity", "cash", "other")
WINDOW_CLOSED = 0.35  # the market's own limit
PROPELLANT = GOOD_ID_BY_CODE["goods.propellants"]


def policy_file(design: bool, factor: float, tmp: Path) -> Path:
    """The fixture; ``design`` leaves the four worlds the design calls unmanned unmanned and Apophis' gravity unanswered."""
    p = json.loads(flow.FIXTURE.read_text(encoding="utf-8"))
    p["values"]["leg_model"]["weeks_factor"] = factor
    if design:
        p["values"]["crewed"], p["values"]["gravity_g"] = {}, {}
    out = tmp / "policy.json"
    out.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
    return out


class Trace:
    def __init__(self, body: str, good: str) -> None:
        self.body, self.g = body, GOOD_ID_BY_CODE[good]
        self.why = {GOOD_CODE_BY_ID[sp + STOCKPILE_OFFSET]: Counter() for sp in flow.SHIPPED}
        self.first = {k: {} for k in self.why}
        self.loads, self.landed, self.book, self.abroad = [], [], defaultdict(float), defaultdict(Counter)
        self.spare_max, self.wait_weeks, self.cash_low = 0.0, 0, float("inf")
        self.spare_hist, self.price = Counter(), []
        self.log: dict[int, str] = {}  # week -> why, for the traced good
        self.home_orders, self.home_use = Counter(), Counter()

    # ---------------------------------------------------------------- the week as the market stage sees it
    def before_hold(self, st) -> None:
        self.r = flow._site(st, self.body)
        self.asked = st.region_reorder_req[self.r].copy()

    def before_market(self, st) -> None:
        self.r = flow._site(st, self.body)
        self.req_all, self.stock = st.region_reorder_req.copy(), st.region_stockpile.copy()
        self.next_id = int(st.escrow_cargo_id.max())
        self.keep = _strategic_export_reserve_table(
            st.region_id.shape[0], st.bldg_id.shape[0], st.region_has_atmosphere, st.region_stockpile_max,
            build_region_supply_lead_weeks(st), st.bldg_region_id, st.bldg_level, st.bldg_employment_ratio, st.bldg_efficiency,
            st.bldg_is_bankrupt, st.bldg_in_good_ids, st.bldg_submitted_in_qty, st.bldg_out_good_ids, st.bldg_out_qty_per_lvl)

    def _phase(self, st, e: int) -> float:
        return float(compute_phase_penalty(int(st.current_week), int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])))

    def _unit_cost(self, st, edges: list[int], market: int, gid: int) -> tuple[float, float]:
        price, prop, extra = float(st.market_current_price[market, gid]), float(st.market_current_price[market, PROPELLANT]), 0.0
        for e in edges:
            a = int(st.edge_from_region[e])
            lat = compute_latitude_multiplier(float(st.region_latitude[a])) if st.region_has_atmosphere[a] == 1 else 1.0
            extra += compute_effective_surcharge(float(st.edge_delta_v[e]), prop, 0.05, 1.0, self._phase(st, e)) * lat
        return price, extra

    def after_market(self, st) -> None:
        r, week, me = self.r, int(st.current_week), int(st.region_owner_country_id[self.r]) if self.r >= 0 else -1
        new = np.flatnonzero((st.escrow_cargo_id > self.next_id) & (st.escrow_status == ESCROW_IN_TRANSIT)).tolist()
        if r < 0:
            return
        near = [o for o in range(int(st.region_id.shape[0])) if o != r
                and (st.region_market_id[o] == st.region_market_id[r] or st.region_owner_country_id[o] == me)]
        hops, lens = build_region_path_tables(st)
        flat = np.where(st.region_has_atmosphere != 0, 0.20, 0.50)[:, None] * st.region_stockpile_max
        sent = defaultdict(float)
        for i in new:
            if int(st.escrow_dest_region[i]) == r:
                g = int(st.escrow_good_id[i])
                sent[g] += float(st.escrow_qty[i])
                self.loads.append((week, GOOD_CODE_BY_ID[g], round(float(st.escrow_qty[i]), 1), round(float(st.escrow_amount_money[i]), 1),
                                   st.region_idx_to_code[int(st.escrow_origin_region[i])]))
        for sp in flow.SHIPPED:
            g, asked = sp + STOCKPILE_OFFSET, float(self.asked[sp])
            if asked <= 0.0:
                continue
            load = min(F.REORDER_MIN_BATCH_FRAC * float(st.region_stockpile_max[r, sp]), asked)
            loose = {o: float(self.stock[o, sp] - flat[o, sp]) for o in near}  # what the smallest-load rule looks at
            real = {o: float(self.stock[o, sp] - self.keep[o, sp]) for o in near}  # what the market stage lets go
            why = "other"
            if sent[g] > 0.0:
                why = "shipped"
            elif max(loose.values()) <= 1e-6:
                why = "no_stock"
            elif max(loose.values()) < load:
                why = "below_load"
            elif max(real.values()) <= 1e-6:
                why = "base_stock"
            else:
                have = [o for o in near if real[o] > 1e-6 and int(lens[o, r]) > 0]
                left = [o for o in have if float(st.region_stockpile[o, sp] - self.keep[o, sp]) > 1e-6]
                open_ = [o for o in left if self._phase(st, int(hops[o, r, 0])) < WINDOW_CLOSED]
                room = [o for o in open_ if float(st.edge_capacity_max[hops[o, r, 0]] - st.edge_capacity_used[hops[o, r, 0]]) > 1e-3]
                if not have:
                    why = "other"
                elif not left:
                    why = "taken"
                elif not open_:
                    why = "window"
                elif not room:
                    why = "capacity"
                else:
                    o = room[0]
                    p, x = self._unit_cost(st, [int(e) for e in hops[o, r, : int(lens[o, r])]], int(st.region_market_id[o]), g)
                    why = "cash" if float(st.country_treasury[me]) < p + x else "other"
            name = GOOD_CODE_BY_ID[g]
            self.why[name][why] += 1
            self.first[name].setdefault(why, week)
            if g == self.g:
                self.wait_weeks += 1
                self.log[week] = why
                # an Earth port orders ice only while a space base of its owner burns some (existing rule of stage 3)
                burn = st.region_has_atmosphere[st.bldg_region_id] == 0
                burn &= (st.region_owner_country_id[st.bldg_region_id] == me) & (st.bldg_region_id != r)
                self.home_use["burned by the owner's other space bases" if float(np.where(st.bldg_in_good_ids[burn] == g, st.bldg_submitted_in_qty[burn], 0.0).sum()) > 0.0 else "burned by none"] += 1
                for o in near:
                    if float(self.req_all[o, sp]) > 0.0:
                        self.home_orders[st.region_idx_to_code[o]] += 1
                best = max(loose.values())
                self.spare_max = max(self.spare_max, best)
                self.spare_hist["0" if best <= 1e-6 else "<25%" if best < 0.25 * load else "<50%" if best < 0.5 * load
                                else "<75%" if best < 0.75 * load else "<100%" if best < load else ">=100%"] += 1
                o = max(near, key=lambda o: (loose[o], -o))
                p, x = self._unit_cost(st, [int(e) for e in hops[o, r, : int(lens[o, r])]], int(st.region_market_id[o]), g)
                self.cash_low = min(self.cash_low, float(st.country_treasury[me]) / (load * (p + x)))
                self.price.append((p, x))
                self._foreign(st, r)
        if self.asked[self.g - STOCKPILE_OFFSET] > 0.0:
            sp, inside = self.g - STOCKPILE_OFFSET, set(near)
            for i in new:
                if int(st.escrow_good_id[i]) == self.g and int(st.escrow_origin_region[i]) in inside:
                    d = int(st.escrow_dest_region[i])
                    self.book[f"{st.region_idx_to_code[int(st.escrow_origin_region[i])]} -> {st.region_idx_to_code[d]}"] -= float(st.escrow_qty[i])
            out_ = {o: sum(float(st.escrow_qty[i]) for i in new if int(st.escrow_good_id[i]) == self.g and int(st.escrow_origin_region[i]) == o) for o in near}
            for o in near:
                used = float(self.stock[o, sp] - st.region_stockpile[o, sp]) - out_[o]
                self.book[f"{st.region_idx_to_code[o]}: local use"] -= used

    def _foreign(self, st, r: int) -> None:
        """Would each foreign market have sold the good to this one this week? (the trade route's own test)"""
        mine, sp = int(st.region_market_id[r]), self.g - STOCKPILE_OFFSET
        _o, _d, mhops, mlen = build_market_path_tables(st)
        for m in range(int(st.market_id.shape[0])):
            if m == mine:
                continue
            row = self.abroad[st.country_idx_to_code[int(st.market_owner_country_id[m])]]
            at = np.flatnonzero(st.region_market_id == m)
            spare = float(np.maximum(0.0, st.region_stockpile[at, sp] - self.keep[at, sp]).sum())
            ok_x, duty_x, _ = _trade_law_tariffs(int(st.country_laws[int(st.market_owner_country_id[m]), LAW_SLOT_TRADE]))
            ok_i, _, duty_i = _trade_law_tariffs(int(st.country_laws[int(st.market_owner_country_id[mine]), LAW_SLOT_TRADE]))
            p, x = self._unit_cost(st, [int(e) for e in mhops[m, mine, : int(mlen[m, mine])]], m, self.g)
            here = float(st.market_current_price[mine, self.g])
            margin = here - (p + x + p * duty_x + here * duty_i)
            row["no law" if not (ok_x and ok_i) else "no spare stock" if spare < 1.0 else "no profit" if margin <= 0.05 * float(st.market_base_price[m, self.g])
                else "profitable"] += 1

    # ---------------------------------------------------------------- the whole week
    def end_of_week(self, st, cargo0: dict) -> None:
        """``cargo0``: cargo of the good in flight before the week, by id -> (origin, dest, qty)."""
        if self.r < 0:
            return
        now = {int(c) for c, s in zip(st.escrow_cargo_id, st.escrow_status) if s == ESCROW_IN_TRANSIT}
        for cid, (g, o, d, q) in cargo0.items():
            if cid in now:
                continue
            if d == self.r:
                self.landed.append((int(st.current_week) - 1, GOOD_CODE_BY_ID[g], round(q, 1)))
            elif g == self.g and self.asked[self.g - STOCKPILE_OFFSET] > 0.0 and st.region_market_id[d] == st.region_market_id[self.r]:
                self.book[f"{st.region_idx_to_code[o]} => {st.region_idx_to_code[d]}"] += q


def gaps(res: dict, good: str) -> list[dict]:
    """Every stretch of weeks in which the facility that burns the good asked for it and got nothing, and the load that ended
    it: for how many weeks since the load before it the base had asked in vain, and how long the load then flew."""
    t, out = res["trace"], []
    sent = sorted({w for w, g, *_ in t.loads if g == good})
    for (_state, fed), w0, w1, _fs, _stock in res["runs"]:
        if fed != "unfed":
            continue
        if out and out[-1]["to"] == w0 - 1:
            out[-1]["to"] = w1
        else:
            out.append({"from": w0, "to": w1})
    for x in out:
        x["weeks"] = x["to"] - x["from"] + 1
        lands = [w for w, g, _q in t.landed if g == good and w >= x["to"]]
        if not lands or lands[0] > x["to"] + 1:
            x["ended_by"] = None
            continue
        arrive = lands[0]
        left = max(w for w in sent if w <= arrive - res["leg"])
        before = [w for w in sent if w < left]
        asked = [w for w in t.log if (before[-1] if before else 0) < w < left]
        x.update(ended_by=arrive, load_left=left, flew=arrive - left, waited=len(asked), why=dict(Counter(t.log[w] for w in asked)))
    return out


def facilities(st, r: int, gid: int) -> list[dict]:
    out = []
    for b in S._site_buildings(st, r):
        mine = st.bldg_in_good_ids[b] == gid
        asked = float(st.bldg_submitted_in_qty[b][mine].sum())
        out.append({"key": st.bldg_idx_to_key[b], "level": int(st.bldg_level[b]), "eff": float(st.bldg_efficiency[b]), "asked": asked,
                    "got": float(st.bldg_alloc_in_qty[b][mine].sum()), "cash": float(st.bldg_cash_reserve[b]), "bankrupt": int(st.bldg_is_bankrupt[b])})
    return out


def play(body: str, owner: str, seed: int, weeks: int, design: bool, factor: float, look: bool, good: str, stay: int = 60) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"m5b_trace_{body}_"))
    core = engine.SimulationCore.load_scenario(flow.SCENARIO, seed=seed, m5b_frontier=str(policy_file(design, factor, tmp)))
    st = core.state
    core.set_player_country(int(st.country_code_to_idx[owner]))
    trace, marks, runs, jobs = Trace(body, good), {}, [], 0.0
    hold0, market0 = F.hold_small_loads, engine.stage4_clear_markets_and_trade

    def hold(state):
        trace.before_hold(state)
        hold0(state)

    def market(state, *a, **kw):
        if state.m5b_frontier and flow._site(state, body) >= 0:
            trace.before_market(state)
            market0(state, *a, **kw)
            trace.after_market(state)
        else:
            trace.r = -1
            market0(state, *a, **kw)

    if look:
        F.hold_small_loads, engine.stage4_clear_markets_and_trade = hold, market
    try:
        while int(st.current_week) < weeks and not flow.finished(st, body):
            todo = flow.orders(core, body, stay)
            if design and flow._site(st, body) >= 0:
                todo = [c for c in todo if not (isinstance(c, FrontierCommand) and c.action == "dispatch")]  # crewed: unanswered
            core.enqueue_commands(todo)
            fly = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT).tolist() if look else []
            cargo0 = {int(st.escrow_cargo_id[i]): (int(st.escrow_good_id[i]), int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]),
                                                   float(st.escrow_qty[i])) for i in fly}
            core.step_week()
            if core.last_command_rejections:
                marks.setdefault("refused", (int(st.current_week) - 1, core.last_command_rejections[0][1]))
            if not look:
                continue
            trace.end_of_week(st, cargo0)
            r, week = flow._site(st, body), int(st.current_week) - 1
            if r < 0:
                continue
            marks.setdefault("founded", week)
            fs = facilities(st, r, trace.g)
            if float(st.region_stockpile[r].sum()) > 0.0 and "first_stock" not in marks:
                marks["first_stock"] = week
            if all(f["level"] > 0 for f in fs):
                marks.setdefault("built", week)
            people = S.residents(st, r)
            if people == 0:
                jobs += float(sum(int(st.bldg_employed_by_prof[b].sum()) for b in S._site_buildings(st, r)))
            if "built" in marks:
                state = "bankrupt" if any(f["bankrupt"] for f in fs) else "run" if all(f["eff"] > 0.0 for f in fs) else "stop"
                asked, got = sum(f["asked"] for f in fs), sum(f["got"] for f in fs)
                fed = "idle" if asked <= 0.0 else "fed" if got > 0.0 else "unfed"
                if not runs or runs[-1][0] != (state, fed):
                    runs.append([(state, fed), week, week, {f["key"].split(".")[1]: (round(f["eff"], 2), round(f["asked"], 1), round(f["got"], 1), round(f["cash"])) for f in fs},
                                 [round(float(x)) for x in st.region_stockpile[r]]])
                runs[-1][2] = week
    finally:
        F.hold_small_loads, engine.stage4_clear_markets_and_trade = hold0, market0
    return {"trace": trace, "marks": marks, "runs": runs, "hash": core.get_state_hash(), "core": core, "jobs": jobs, "leg": F.leg_of(st, body)["transit_weeks"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("body")
    ap.add_argument("--owner", default="")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--weeks", type=int, default=6000)
    ap.add_argument("--good", default="goods.water_ice")
    ap.add_argument("--design", action="store_true", help="unmanned worlds stay unmanned, Apophis' gravity stays unanswered")
    ap.add_argument("--weeks-factor", type=float, default=1.0)
    ap.add_argument("--check", action="store_true", help="play once more without looking and compare the hash")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    owner = a.owner or flow.owner_for(a.body)
    args = (a.body, owner, a.seed, a.weeks, a.design, a.weeks_factor)
    res = play(*args, True, a.good)
    t, st = res["trace"], res["core"].state
    print(f"{a.body} {owner} seed {a.seed} factor {a.weeks_factor} design {a.design} until W{int(st.current_week)}  {res['marks']}")
    print("weeks the base asked for a good, by the reason nothing left:")
    for name, c in t.why.items():
        print(f"  {name:<26}", {k: c[k] for k in CAUSES if c[k]}, "first", {k: t.first[name][k] for k in CAUSES if k in t.first[name]})
    if t.wait_weeks:
        p = np.asarray(t.price)
        print(f"{a.good}: best spare stock in one store at most {t.spare_max:.1f}; share of the smallest load {dict(t.spare_hist)}")
        print(f"  treasury could always pay for at least {t.cash_low:.0f} smallest loads; unit price {p[:, 0].min():.1f}..{p[:, 0].max():.1f} (median {np.median(p[:, 0]):.1f}), transport {p[:, 1].min():.1f}..{p[:, 1].max():.1f}")
        print("  book of the owner's stores while waiting (=> arrived, -> left):", {k: round(v, 1) for k, v in sorted(t.book.items(), key=lambda kv: -abs(kv[1])) if abs(v) >= 0.05})
        print("  foreign markets, weeks:", {k: dict(v) for k, v in t.abroad.items()})
        print("  weeks in which the owner's own stores ordered it:", dict(t.home_orders), "| the good was", dict(t.home_use))
    print("loads sent:", [x for x in t.loads if x[1] == a.good][:40])
    print("landed:", [x for x in t.landed if x[1] == a.good][:40])
    print("gaps in the supply of the facility that burns it:")
    for x in gaps(res, a.good):
        print("  ", x)
    print(f"one trip {res['leg']} weeks")
    print(f"jobs at the base in weeks without residents: {res['jobs']:.0f}")
    for (state, fed), w0, w1, fs, stock in res["runs"][:40]:
        print(f"  W{w0}-W{w1} ({w1 - w0 + 1}) {state} {fed} {fs} stock {stock}")
    print("hash", res["hash"])
    if a.check:
        same = play(*args, False, a.good)["hash"] == res["hash"]
        print("looking changed nothing:", same)
        return 0 if same else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
