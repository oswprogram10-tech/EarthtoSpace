"""ETS-M45-CIVIL-CLOSEOUT: supply and transport ledger of the 1836 relief pilot (measurement only).

Runs the real 1836 game with the relief pilot ON and the AI driving every other country (as the game worker does),
once without an order and once per order condition, and books per week and Prussian region:

* the people's grain demand and receipt (relief feeding included),
* ordinary grain cargo dispatched from / delivered to the region (existing auto-reorders, trade),
* relief cargo dispatched from the region (with the source's stock, keep and reorder point at the moment of the draw)
  and delivered to the stricken region,
* every edge a relief cargo took transport capacity on, and whether that edge was saturated that week or ordinary
  cargo was left waiting at a hub for capacity there.

It then separates the late differences against the no-order game into

A. protected-supply encroachment (direct, caused by the relief purchase itself):
   A1 relief drawn from a source below its keep (the source's own essential supply / reserve),
   A2 relief drawn while the source or any Prussian region was below the existing reorder point (national short),
   A3 relief transport on an edge that was saturated or left ordinary cargo waiting that week,
   A4 weeks the stricken region's people received less than without the order while relief cargo or stock was
      counted in its position (relief replacing the ordinary refill and falling short),
   A5 relief grain lost, lost over the store's limit, or returned unused;
B. the relief grain itself: what the stricken people ate in addition, against the net extra unmet grain of the other
   regions afterwards (no amplification when the net extra is not larger than the grain fed);
C. indirect variance: region-weeks worse than without the order (fill ratio more than 0.1 %p lower) at regions the
   relief never drew from, or long after the draw was replenished — explained by the ordinary weekly reorder flows
   (ordinary grain delivered to the region in the preceding weeks against the no-order game);
D. the noise floor of C: the same game with one grain moved between two Prussian regions at week 0 (no relief, no
   consumption change) — the late differences any tiny change of the ordinary reorder order produces.

Nothing in the game is changed: the tool only reads the state after each week (and records the source stock just
before each relief draw through a read-only wrapper of the pilot's shipping step).

Usage (repository root):
    python tools/m45_supply_ledger.py --weeks 104 --jobs 4 --out <file.json>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

PRU_CODE = "PRU"
TOL = 1e-3  # 0.1 percentage point, the pilot's own protection tolerance
ORD_WINDOW = 8  # weeks of ordinary deliveries compared when a worse region-week is explained

CONDITIONS: list[tuple | None] = [
    None,
    (3000.0, 1000.0, 0), (3000.0, 1000.0, 1), (3000.0, 1000.0, 2),
    (300.0, 300.0, 0), (300.0, 1000.0, 0),
    (10000.0, 300.0, 0), (10000.0, 300.0, 1), (10000.0, 300.0, 2),
    (10000.0, 1000.0, 0), (10000.0, 1000.0, 1), (10000.0, 1000.0, 2),
    (10000.0, 2000.0, 0), (10000.0, 2000.0, 1), (10000.0, 2000.0, 2),
    (3000.0, 1000.0, 8), (3000.0, 1000.0, 16), (50000.0, 2000.0, 16),
]
NUDGE = "nudge"  # placebo: one grain moved between two Prussian regions at week 0


def _is_placebo(cond) -> bool:
    return isinstance(cond, str)


def _key(cond) -> str:
    if cond is None:
        return "none"
    if _is_placebo(cond):
        return cond
    return f"{int(cond[0])}/{int(cond[1])}/{int(cond[2])}"


def _no_protect(R) -> None:
    """Mutation check of this ledger only (never the game): buy everything the sources can spare, as before
    ETS-M45-CIVIL-SUPPLY-PROTECT, so the ledger must find the encroachment the protection prevents."""
    def allow_all(state, o, c, dst, week, remaining, possible):
        plan, _whys = R._plan(state, o, c, dst, remaining)
        return plan, possible, {"possible": possible, "surplus": possible, "allowed": possible,
                                "horizon": R.PROTECT_HORIZON_WEEKS, "projections": 0}
    R.protect_allowance = allow_all


def play(cond, weeks: int, ai: bool = True, seed: int | None = None, mutate: str = "") -> dict:
    from game.ai import evaluate_all_ai_countries
    from game.core.commands import PlaceReliefOrderCommand
    from game.core.constants import ESCROW_IN_TRANSIT
    from game.core.engine import SimulationCore
    from game.economy import relief_pilot as R

    core = SimulationCore.load_scenario("data/scenario_1836.json", seed=seed, relief_pilot=True)
    st = core.state
    pru = list(st.country_idx_to_code).index(PRU_CODE)
    core.set_player_country(pru)
    g, sp = R._good(), R._sp()
    posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
    regs = sorted((r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == pru),
                  key=lambda r: int(st.region_uid[r]))
    names = {r: R._region_name(st, r) for r in regs}
    others = [c for c in range(int(st.country_id.shape[0])) if c != pru]
    draws: list[dict] = []
    orig_ship = R._ship

    def ship_spy(state, o, c, dst, week, plan, limit):  # read-only: the source stock just before each relief draw
        if R._projecting(state):
            return orig_ship(state, o, c, dst, week, plan, limit)
        before = {int(p[0]): float(state.region_stockpile[int(p[0]), sp]) for p in plan}
        n0 = len(o["cargo"])
        in_tr: dict[int, float] = {}
        m = (state.escrow_status == ESCROW_IN_TRANSIT) & (state.escrow_good_id == g)
        for d, q in zip(state.escrow_dest_region[m].tolist(), state.escrow_qty[m].tolist()):
            in_tr[int(d)] = in_tr.get(int(d), 0.0) + float(q)
        short_any = [int(r) for r in regs if r != dst and float(state.region_stockpile_max[r, sp]) > 0.0
                     and float(state.region_stockpile[r, sp]) + in_tr.get(int(r), 0.0)
                     < 0.25 * float(state.region_stockpile_max[r, sp])]
        out = orig_ship(state, o, c, dst, week, plan, limit)
        for cg in o["cargo"][n0:]:
            src = R.region_row(state, int(cg["origin_uid"]))
            cap = float(state.region_stockpile_max[src, sp])
            draws.append({"week": int(week), "src": int(src), "qty": float(cg["qty"]),
                          "stock_before": before.get(src, float("nan")),
                          "stock_after": float(state.region_stockpile[src, sp]),
                          "keep": float(R._keep(state, src)), "reorder_point": 0.25 * cap,
                          "short_regions": short_any, "path": [int(e) for e in
                                                               state.escrow_path_edges[int(cg["slot"])].tolist() if e >= 0]})
        return out

    R._ship = ship_spy
    orig_allow = R.protect_allowance
    if mutate == "no_protect":
        _no_protect(R)
    try:
        if cond == NUDGE:  # placebo: one grain from the first Prussian source with grain to Posen, nothing else
            src = next(r for r in regs if r != posen and float(st.region_stockpile[r, sp]) > 10.0)
            st.region_stockpile[src, sp] -= 1.0
            st.region_stockpile[posen, sp] += 1.0
        elif _is_placebo(cond):
            # placebo at week 0, no relief order: "move:QTY:SRC:DST" moves grain between two regions' stockpiles
            # (nobody eats more), "destroy:QTY:SRC" removes it (nobody is fed); region codes of the scenario
            parts = cond.split(":")
            codes = list(st.region_idx_to_code)
            q, src = float(parts[1]), codes.index(parts[2])
            st.region_stockpile[src, sp] -= q
            if parts[0] == "move":
                st.region_stockpile[codes.index(parts[3]), sp] += q
            else:
                st.tick_goods_lost[g] += q
        tracked: dict[int, dict] = {}  # cargo id -> grain cargo in transit
        weeks_out = []
        t0 = time.perf_counter()
        for w in range(weeks):
            if cond is not None and not _is_placebo(cond) and w == int(cond[2]):
                core.enqueue_commands([PlaceReliefOrderCommand(pru, posen, float(cond[0]), float(cond[1]))])
            if ai:
                cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
                if cmds:
                    core.enqueue_commands(cmds)
            next_before = int(st.escrow_next_cargo_id)
            edge_before = {int(cid): (int(st.escrow_edge_id[s]), int(st.escrow_waiting_window[s]))
                           for s, cid in enumerate(st.escrow_cargo_id.tolist())
                           if int(st.escrow_status[s]) == ESCROW_IN_TRANSIT and int(st.escrow_good_id[s]) == g}
            served0 = sum(float(o["served"]) for o in st.m45_relief["orders"])
            core.step_week()
            relief_ids = {int(cg["cargo_id"]) for o in st.m45_relief["orders"] for cg in o["cargo"]} | \
                {int(c) for o in st.m45_relief["orders"] for c in o["done_cargo"]}
            live = {}
            for s, cid in enumerate(st.escrow_cargo_id.tolist()):
                if int(st.escrow_status[s]) == ESCROW_IN_TRANSIT and int(st.escrow_good_id[s]) == g:
                    live[int(cid)] = s
            row = {"week": w, "reg": {}}
            ord_in = {r: 0.0 for r in regs}
            ord_out = {r: 0.0 for r in regs}
            rel_out = {r: 0.0 for r in regs}
            rel_in = 0.0
            for cid, info in list(tracked.items()):  # cargo gone from transit: delivered (or lost)
                if cid not in live:
                    if info["relief"]:
                        if info["dst"] == posen:
                            rel_in += info["qty"]
                    elif info["dst"] in ord_in:
                        ord_in[info["dst"]] += info["qty"]
                    del tracked[cid]
            relief_edges: dict[int, float] = {}
            for cid, s in live.items():
                if cid not in tracked:
                    tracked[cid] = {"src": int(st.escrow_origin_region[s]), "dst": int(st.escrow_dest_region[s]),
                                    "qty": float(st.escrow_qty[s]), "relief": cid in relief_ids}
                    if cid >= next_before:
                        if tracked[cid]["relief"]:
                            if tracked[cid]["src"] in rel_out:
                                rel_out[tracked[cid]["src"]] += tracked[cid]["qty"]
                        elif tracked[cid]["src"] in ord_out:
                            ord_out[tracked[cid]["src"]] += tracked[cid]["qty"]
                if tracked[cid]["relief"]:
                    e, wait = int(st.escrow_edge_id[s]), int(st.escrow_waiting_window[s])
                    if wait == 0 and (cid >= next_before or edge_before.get(cid, (-2, 0))[0] != e
                                      or edge_before.get(cid, (-2, 0))[1] == 1):
                        relief_edges[e] = relief_edges.get(e, 0.0) + float(st.escrow_qty[s])
            waiting_ord_edges = {int(st.escrow_edge_id[s]) for cid, s in live.items()
                                 if not tracked[cid]["relief"] and int(st.escrow_waiting_window[s]) == 1}
            row["relief_edges"] = [
                {"edge": e, "qty": q, "used": float(st.edge_capacity_used[e]), "max": float(st.edge_capacity_max[e]),
                 "saturated": bool(float(st.edge_capacity_used[e]) >= float(st.edge_capacity_max[e]) - 1e-6),
                 "ordinary_waiting": e in waiting_ord_edges} for e, q in sorted(relief_edges.items())]
            in_tr = {r: 0.0 for r in regs}
            rel_tr = 0.0
            for cid, s in live.items():
                d = int(st.escrow_dest_region[s])
                if tracked[cid]["relief"]:
                    rel_tr += float(st.escrow_qty[s])
                elif d in in_tr:
                    in_tr[d] += float(st.escrow_qty[s])
            for r in regs:
                p = np.nonzero((st.pop_region_id == r) & (st.pop_size > 0))[0]
                row["reg"][int(r)] = {
                    "need": float(st.pop_order_good_qty[p, g].sum()), "got": float(st.pop_alloc_good_qty[p, g].sum()),
                    "stock": float(st.region_stockpile[r, sp]), "cap": float(st.region_stockpile_max[r, sp]),
                    "ord_in": ord_in[r], "ord_out": ord_out[r], "ord_transit": in_tr[r], "rel_out": rel_out[r]}
            row["relief_in"] = rel_in
            row["relief_transit"] = rel_tr
            row["relief_stock"] = float(sum(float(o["stock"]) for o in st.m45_relief["orders"]))
            row["served"] = sum(float(o["served"]) for o in st.m45_relief["orders"]) - served0
            row["hash"] = st.compute_state_hash() if hasattr(st, "compute_state_hash") else None
            weeks_out.append(row)
        orders = [{k: o[k] for k in ("qty", "capacity", "dispatched", "delivered", "lost", "overflow", "served",
                                     "returned", "released", "spent", "settled", "refunded", "close_reason", "status")}
                  | {"cargo_ids": list(o["done_cargo"]), "open_cargo": len(o["cargo"])}
                  for o in st.m45_relief["orders"]]
        return {"key": _key(cond), "weeks": weeks_out, "draws": draws, "orders": orders, "posen": int(posen),
                "regs": [int(r) for r in regs], "names": {int(r): names[r] for r in regs},
                "errors": R.errors(st), "seconds": time.perf_counter() - t0}
    finally:
        R._ship = orig_ship
        R.protect_allowance = orig_allow


def _fill(c: dict) -> float:
    return c["got"] / c["need"] if c["need"] > 1e-6 else 1.0


def analyse(base: dict, run: dict, late_from: int = 52) -> dict:
    posen = base["posen"]
    regs = base["regs"]
    names = base["names"]
    W = min(len(base["weeks"]), len(run["weeks"]))
    first_draw = {}
    for d in run["draws"]:
        first_draw.setdefault(d["src"], d["week"])
    # A. protected-supply encroachment
    a1 = [d for d in run["draws"] if d["stock_after"] < d["keep"] - 1e-6]
    a2 = [d for d in run["draws"] if d["stock_before"] < d["reorder_point"] or d["short_regions"]]
    a3 = [(row["week"], e) for row in run["weeks"] for e in row["relief_edges"]
          if e["saturated"] or e["ordinary_waiting"]]
    a4 = []
    for w in range(W):
        b, r = base["weeks"][w], run["weeks"][w]
        counted = r["relief_transit"] > 1e-6 or r["relief_stock"] > 1e-6 or r["served"] > 1e-6
        if counted and _fill(b["reg"][posen]) - _fill(r["reg"][posen]) > TOL:
            a4.append({"week": w, "fall": _fill(b["reg"][posen]) - _fill(r["reg"][posen])})
    o = run["orders"][0] if run["orders"] else None
    a5 = {"lost": o["lost"], "overflow": o["overflow"], "returned": o["returned"]} if o else {}
    # B. relief grain itself and the net extra unmet afterwards
    fed = o["served"] if o else 0.0
    extra = {}
    for rr in regs:
        bu = sum(base["weeks"][w]["reg"][rr]["need"] - base["weeks"][w]["reg"][rr]["got"] for w in range(W))
        ru = sum(run["weeks"][w]["reg"][rr]["need"] - run["weeks"][w]["reg"][rr]["got"] for w in range(W))
        extra[rr] = ru - bu
    late_net_other = 0.0
    for rr in regs:
        if rr == posen:
            continue
        for w in range(late_from, W):
            b, r = base["weeks"][w]["reg"][rr], run["weeks"][w]["reg"][rr]
            late_net_other += (r["need"] - r["got"]) - (b["need"] - b["got"])
    # C. worse region-weeks, classified with the supply ledger
    worse, better = [], 0
    for w in range(W):
        for rr in regs:
            b, r = base["weeks"][w]["reg"][rr], run["weeks"][w]["reg"][rr]
            f = _fill(b) - _fill(r)
            if f < -TOL:
                better += 1
            if f <= TOL:
                continue
            lo = max(0, w - ORD_WINDOW + 1)
            ord_b = sum(base["weeks"][k]["reg"][rr]["ord_in"] for k in range(lo, w + 1))
            ord_r = sum(run["weeks"][k]["reg"][rr]["ord_in"] for k in range(lo, w + 1))
            out_b = sum(base["weeks"][k]["reg"][rr]["ord_out"] for k in range(lo, w + 1))
            out_r = sum(run["weeks"][k]["reg"][rr]["ord_out"] for k in range(lo, w + 1))
            drew = sum(d["qty"] for d in run["draws"] if d["src"] == rr and d["week"] <= w)
            # did the source's own position recover after the draw (stock back at / above the no-order game)?
            recovered = True
            if drew > 0.0:
                recovered = any(run["weeks"][k]["reg"][rr]["stock"] + run["weeks"][k]["reg"][rr]["ord_transit"]
                                >= base["weeks"][k]["reg"][rr]["stock"] + base["weeks"][k]["reg"][rr]["ord_transit"]
                                for k in range(first_draw[rr] + 1, w + 1))
            if rr == posen:
                cls = "STRICKEN"
            elif drew > 0.0 and not recovered:
                cls = "SOURCE_DRAW_UNRECOVERED"
            elif ord_r + 1e-6 < ord_b or out_r > out_b + 1e-6:
                cls = "ORDINARY_REORDER_SHIFT"
            else:
                cls = "OTHER"
            worse.append({"week": w, "region": names[rr], "fall": f, "class": cls,
                          "ord_in_base": ord_b, "ord_in_run": ord_r, "ord_out_base": out_b, "ord_out_run": out_r,
                          "drew": drew})
    by_cls: dict[str, int] = {}
    for x in worse:
        by_cls[x["class"]] = by_cls.get(x["class"], 0) + 1
    early = [x for x in worse if x["week"] < late_from]
    hash_first_diff = next((w for w in range(W) if base["weeks"][w]["hash"] != run["weeks"][w]["hash"]), -1)
    return {
        "key": run["key"], "order": o, "draws": len(run["draws"]), "drawn": sum(d["qty"] for d in run["draws"]),
        "A1_below_keep": len(a1), "A2_while_short": len(a2), "A3_saturated_edge": len(a3), "A4_stricken_short": a4,
        "A5_waste": a5, "B_fed": fed, "B_late_net_other_extra_unmet": late_net_other,
        "B_period_extra_unmet_by_region": {names[rr]: extra[rr] for rr in regs},
        "C_worse_cells": len(worse), "C_worse_early": len(early), "C_better_cells": better,
        "C_max_fall": max((x["fall"] for x in worse), default=0.0), "C_by_class": by_cls,
        "C_first_worse_week": min((x["week"] for x in worse), default=-1),
        "first_hash_diff_week": hash_first_diff, "errors": run["errors"], "seconds": run["seconds"],
        "C_worse": worse,
    }


def _run_one(args):
    cond, weeks, ai, seed, mutate = args
    return play(cond, weeks, ai, seed, mutate if cond is not None else "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=104)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--seed", type=int, default=None, help="scenario RNG seed (default: the scenario's own)")
    ap.add_argument("--only", default="", help="comma-separated condition keys (none is always run)")
    ap.add_argument("--placebo", default="", help="comma-separated placebo specs (move:Q:SRC:DST, destroy:Q:SRC)")
    ap.add_argument("--mutate", default="", choices=["", "no_protect"],
                    help="ledger self-check: switch the supply protection off in the order runs (not the game)")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    conds = list(CONDITIONS) + [NUDGE]
    if a.only:
        keep = set(a.only.split(","))
        conds = [c for c in conds if c is None or _key(c) in keep]
    conds += [p for p in a.placebo.split(",") if p]
    work = [(c, a.weeks, not a.no_ai, a.seed, a.mutate) for c in conds]
    if a.jobs > 1:
        import multiprocessing as mp

        with mp.get_context("spawn").Pool(a.jobs) as pool:
            runs = pool.map(_run_one, work, chunksize=1)
    else:
        runs = [_run_one(x) for x in work]
    base = next(r for r in runs if r["key"] == "none")
    res = [analyse(base, r) for r in runs if r["key"] != "none"]
    hdr = ("cond", "drawn", "fed", "A1", "A2", "A3", "A4", "A5 lost/ovf/ret", "worse(early)", "better", "maxfall",
           "late net other", "classes")
    print(" | ".join(hdr))
    for x in res:
        o = x["A5_waste"]
        print(" | ".join(str(v) for v in (
            x["key"], f"{x['drawn']:.0f}", f"{x['B_fed']:.0f}", x["A1_below_keep"], x["A2_while_short"],
            x["A3_saturated_edge"], len(x["A4_stricken_short"]),
            f"{o.get('lost', 0):.0f}/{o.get('overflow', 0):.1f}/{o.get('returned', 0):.0f}",
            f"{x['C_worse_cells']}({x['C_worse_early']})", x["C_better_cells"], f"{x['C_max_fall'] * 100:.2f}%p",
            f"{x['B_late_net_other_extra_unmet']:+.1f}", json.dumps(x["C_by_class"], ensure_ascii=False))))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"weeks": a.weeks, "ai": not a.no_ai, "seed": a.seed, "mutate": a.mutate, "results": res,
                       "base_errors": base["errors"]}, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
