"""B2-FIX-04 B203-HASH01: explain the first Windows/Linux difference from the two raw captures and the Windows
trig probe (tools/b2_fix04/trig_probe.py). Pure arithmetic on captured values; it runs no simulation.

For the edge whose phase differs it reports:
1. the exact cosine of the (bit-identical) angle, computed twice independently (pi from a 64-digit literal and
   from Machin's formula at 110 digits), the correctly rounded double and where the exact value lies between
   its two neighbours;
2. which doubles c (correctly rounded +-8 ULP) give each platform's captured phase through 0.5*(1.0 - c), so the
   cosine the Linux product used is bounded by its own captured phase (the Linux capture has no direct reading of
   the compiled cos: its "numba_cos" field is 1-2*phase, a back-derivation);
3. that each differing route_transport_cost is reproduced bit for bit, per platform, from that platform's phase
   and the captured operands (delta_v float32->float64, propellant price, latitude multiplier);
4. for each differing escrow_amount_money: that the slot was dispatched this week (cargo id changes in stage 4),
   which route reproduces qty * (export price + transport cost) bit for bit on each platform, and for new
   cargo on a differing route whose money did NOT differ, why (both products round to the same double).

    python -I tools/b2_fix04/explain_divergence.py --win W --lin L --probe PROBE.json --edge 16 --out OUT.json
"""

from __future__ import annotations

import argparse
import json
import struct
from decimal import Decimal, getcontext
from pathlib import Path

import numpy as np

WIN_DIR = Path(".")
PI_LIT = Decimal("3.14159265358979323846264338327950288419716939937510582097494459")


def _bits(x: float) -> int:
    return struct.unpack("<q", struct.pack("<d", x))[0]


def _from_bits(i: int) -> float:
    return struct.unpack("<d", struct.pack("<q", i))[0]


def _machin_pi(prec: int) -> Decimal:
    getcontext().prec = prec + 10

    def arctan_inv(n: int) -> Decimal:
        x = Decimal(1) / n
        x2, term, total, k = x * x, x, x, 1
        while True:
            term = -term * x2
            k += 2
            t = term / k
            if abs(t) < Decimal(10) ** (-(prec + 5)):
                return total
            total += t
    return 16 * arctan_inv(5) - 4 * arctan_inv(239)


def _cos(x: float, pi: Decimal, prec: int) -> Decimal:
    getcontext().prec = prec
    d = Decimal(x)
    tp = 2 * pi
    d -= tp * (d / tp).to_integral_value(rounding="ROUND_FLOOR")
    term, total, k = Decimal(1), Decimal(1), 0
    while True:
        k += 2
        term = -term * d * d / (k * (k - 1))
        total += term
        if abs(term) < Decimal(10) ** (-(prec - 5)):
            return total


def exact_report(angle: float) -> dict:
    a = _cos(angle, PI_LIT, 80)
    b = _cos(angle, _machin_pi(110), 110)
    getcontext().prec = 110
    cr = float(b)
    lo, hi = (cr, _from_bits(_bits(cr) + (1 if cr > 0 else -1))) if Decimal(cr) <= b else (_from_bits(_bits(cr) - (1 if cr > 0 else -1)), cr)
    dlo, dhi = Decimal(lo), Decimal(hi)
    frac = (b - dlo) / (dhi - dlo)
    return {"cos_exact_literal_pi": str(a)[:42], "cos_exact_machin_pi": str(b)[:42],
            "agree_to_40_digits": str(a)[:42] == str(b)[:42], "correctly_rounded_hex": cr.hex(),
            "neighbours_hex": [lo.hex(), hi.hex()], "exact_position_between_neighbours": float(frac)}


def cos_candidates(cr: float, phase_hex: str, span: int = 8) -> list[dict]:
    out = []
    for k in range(-span, span + 1):
        c = _from_bits(_bits(cr) + k)
        if (0.5 * (1.0 - c)).hex() == phase_hex:
            out.append({"cos_hex": c.hex(), "ulp_from_correctly_rounded": k})
    return out


def _routes(path: Path) -> list[dict]:
    rows = json.loads((path / "route-operands.json").read_text(encoding="utf-8"))
    out = []
    for r in rows:
        parts = [{"edge": p["edge"], "delta_v": p["delta_v"], "prop": p.get("propellant_price", p.get("prop_price")),
                  "latm": p["latitude_multiplier"], "phase_hex": p["phase_hex"], "cost": p["cost"]}
                 for p in r.get("parts", r.get("edges", []))]
        out.append({"row": r["row"], "route_id": r.get("route_id", r.get("id")), "cost_hex": r["cost_hex"], "parts": parts})
    return out


def surcharge(delta_v: float, prop: float, phase: float) -> float:
    # compute_effective_surcharge(delta_v, prop, 0.05, 1.0, phase), same operation order
    return delta_v * prop * 0.05 * (1.0 + 1.0 * phase)


def route_cost(parts: list[dict]) -> float:
    t = 0.0
    for p in parts:
        t += surcharge(float(p["delta_v"]), float(p["prop"]), float.fromhex(p["phase_hex"])) * float(p["latm"])
    return t


def _strategic(w3, w4, l4, i: int, edge: int, phase_w_hex: str, phase_l_hex: str) -> dict:
    """Rebuild a strategic-reorder cargo's money: qty * (price[origin market, good] + sum over its path of
    compute_effective_surcharge(delta_v, price[origin market, 50], 0.05, 1.0, phase) * latitude multiplier).
    The differing edge takes each platform's captured phase; the other edges' phases and latitude multipliers are
    recomputed here (Windows math), which is only a consistency check for them."""
    import math
    week = int(json.loads((WIN_DIR / "stages.json").read_text(encoding="utf-8"))["visible_week"]) - 1  # current_week in the tick
    n = int(w4["escrow_path_len"][i])
    path = [int(e) for e in w4["escrow_path_edges"][i][:n]]
    orig = int(w4["escrow_origin_region"][i])
    m = int(w4["region_market_id"][orig])
    g = int(w4["escrow_good_id"][i])
    qty = float(w4["escrow_qty"][i])
    out = {"path_edges": path, "origin_region": orig, "origin_market": m, "current_week": week, "tries": []}
    for price_name, pa in (("stage3 prices (before clearing)", w3), ("stage4 prices (after clearing)", w4)):
        price = pa["market_current_price"]
        unit, prop = float(price[m, g]), float(price[m, 50])
        res = {"prices": price_name, "unit_price_hex": unit.hex(), "propellant_price_hex": prop.hex()}
        for plat, ph_hex, cap in (("windows", phase_w_hex, w4), ("linux", phase_l_hex, l4)):
            sur = 0.0
            for e in path:
                off, syn = int(w4["edge_window_offset"][e]), int(w4["edge_synodic_weeks"][e])
                if e == edge:
                    ph = float.fromhex(ph_hex)
                elif syn <= 1:
                    ph = 0.0
                else:
                    ph = 0.5 * (1.0 - math.cos(2.0 * math.pi * float(week - off) / float(syn)))
                rf = int(w4["edge_from_region"][e])
                if int(w4["region_has_atmosphere"][rf]) == 1:
                    sn = math.sin(abs(float(w4["region_latitude"][rf])))
                    lm = 1.0 + 0.4 * sn * sn
                else:
                    lm = 1.0
                sur += surcharge(float(w4["edge_delta_v"][e]), prop, ph) * lm
            money = qty * (unit + sur)
            res[plat] = {"surcharge_hex": sur.hex(), "money_hex": money.hex(),
                         "reproduces_captured": money.hex() == float(cap["escrow_amount_money"][i]).hex()}
        # The unit price at the moment of dispatch is not captured (prices move inside stage 4). Search the doubles
        # near the implied price for one unit price that reproduces BOTH platforms' captured money with only the
        # differing edge's phase changed: a consistency check, not a bit-exact reconstruction.
        sw, sl = float.fromhex(res["windows"]["surcharge_hex"]), float.fromhex(res["linux"]["surcharge_hex"])
        mw, ml = float(w4["escrow_amount_money"][i]), float(l4["escrow_amount_money"][i])
        u0 = mw / qty - sw
        common = [k for k in range(-4000, 4001)
                  if (qty * (_from_bits(_bits(u0) + k) + sw)).hex() == mw.hex()
                  and (qty * (_from_bits(_bits(u0) + k) + sl)).hex() == ml.hex()]
        res["surcharge_ulp_linux_minus_windows"] = _bits(sl) - _bits(sw)
        res["unit_prices_reproducing_both_platforms"] = [_from_bits(_bits(u0) + k).hex() for k in common]
        out["tries"].append(res)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--win", type=Path, required=True)
    ap.add_argument("--lin", type=Path, required=True)
    ap.add_argument("--probe", type=Path, required=True)
    ap.add_argument("--edge", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    global WIN_DIR
    WIN_DIR = args.win
    probe = json.loads(args.probe.read_text(encoding="utf-8"))
    pe = next(e for e in probe["edges"] if e["edge"] == args.edge)
    angle = float.fromhex(pe["angle_python_hex"])
    ex = exact_report(angle)
    cr = float.fromhex(ex["correctly_rounded_hex"])
    rw, rl = _routes(args.win), _routes(args.lin)
    pw = next(p for r in rw for p in r["parts"] if p["edge"] == args.edge)
    pl = next(p for r in rl for p in r["parts"] if p["edge"] == args.edge)
    win_cos = pe["cos"]["numba njit np.cos"]["hex"]
    res = {"edge": args.edge, "angle_hex": angle.hex(), "exact": ex,
           "windows": {"phase_hex": pw["phase_hex"], "compiled_cos_hex_from_probe": win_cos,
                       "cos_values_consistent_with_phase": cos_candidates(cr, pw["phase_hex"])},
           "linux": {"phase_hex": pl["phase_hex"],
                     "cos_values_consistent_with_phase": cos_candidates(cr, pl["phase_hex"])},
           "routes": [], "escrow": []}
    # 3. route costs
    lmap = {r["route_id"]: r for r in rl}
    diff_routes = {}
    for r in rw:
        l = lmap.get(r["route_id"])
        if l is None or r["cost_hex"] == l["cost_hex"]:
            continue
        cw, cl = route_cost(r["parts"]), route_cost(l["parts"])
        diff_routes[r["row"]] = (r, l)
        res["routes"].append({"route_id": r["route_id"], "row": r["row"],
                              "windows_cost_hex": r["cost_hex"], "windows_recomputed_hex": cw.hex(),
                              "windows_reproduced": cw.hex() == r["cost_hex"],
                              "linux_cost_hex": l["cost_hex"], "linux_recomputed_hex": cl.hex(),
                              "linux_reproduced": cl.hex() == l["cost_hex"],
                              "operands_equal_except_phase": all(
                                  (a["delta_v"], a["prop"], a["latm"], a["edge"]) == (b["delta_v"], b["prop"], b["latm"], b["edge"])
                                  for a, b in zip(r["parts"], l["parts"]))})
    # 4. escrow
    with np.load(args.win / "stage3_compute_pop_orders.npz") as w3, np.load(args.win / "stage4_clear_markets_and_trade.npz") as w4, \
            np.load(args.lin / "stage3_compute_pop_orders.npz") as l3, np.load(args.lin / "stage4_clear_markets_and_trade.npz") as l4:
        # slots dispatched this week: a new cargo id in stage 4, in transit (ESCROW_IN_TRANSIT = 0)
        new = np.flatnonzero((w4["escrow_cargo_id"] != w3["escrow_cargo_id"]) & (w4["escrow_status"] == 0))
        price_w, price_l = w4["market_current_price"], l4["market_current_price"]
        exp_m, good = w4["route_exporter_market"], w4["route_good_id"]
        tcw, tcl = w4["route_transport_cost"], l4["route_transport_cost"]
        for i in new.tolist():
            qty = float(w4["escrow_qty"][i])
            mw, ml = float(w4["escrow_amount_money"][i]), float(l4["escrow_amount_money"][i])
            g = int(w4["escrow_good_id"][i])
            cand = [int(t) for t in np.flatnonzero(good == g)]
            hit_w = [t for t in cand if (qty * (float(price_w[exp_m[t], g]) + float(tcw[t]))).hex() == mw.hex()]
            hit_l = [t for t in cand if (qty * (float(price_l[exp_m[t], g]) + float(tcl[t]))).hex() == ml.hex()]
            on_diff_route = sorted(set(hit_w) & set(diff_routes))
            if mw.hex() == ml.hex() and not on_diff_route:
                continue
            res["escrow"].append({
                "slot": i, "cargo_id": int(w4["escrow_cargo_id"][i]), "cargo_id_linux": int(l4["escrow_cargo_id"][i]),
                "new_this_week": True, "good": g, "qty": qty, "qty_hex": qty.hex(),
                "windows_money_hex": mw.hex(), "linux_money_hex": ml.hex(), "money_differs": mw.hex() != ml.hex(),
                "route_rows_reproducing_windows": hit_w, "route_rows_reproducing_linux": hit_l,
                "export_price_hex": [float(price_w[exp_m[t], g]).hex() for t in hit_w],
                "export_price_equal": all(float(price_w[exp_m[t], g]) == float(price_l[exp_m[t], g]) for t in hit_w),
                "transport_cost_hex_windows_linux": [[float(tcw[t]).hex(), float(tcl[t]).hex()] for t in hit_w],
                "qty_equal": qty == float(l4["escrow_qty"][i]),
            })
            if not hit_w:  # strategic reorder (market.py stage-4 reorder): unit price + path surcharge, not a route row
                res["escrow"][-1]["strategic_reorder_path"] = _strategic(w3, w4, l4, i, args.edge, pw["phase_hex"], pl["phase_hex"])
    args.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("edge", "angle_hex", "exact", "windows", "linux")}, indent=1))
    print("routes reproduced (win, linux):", [(r["route_id"], r["windows_reproduced"], r["linux_reproduced"], r["operands_equal_except_phase"]) for r in res["routes"]])
    for e in res["escrow"]:
        if "strategic_reorder_path" in e:
            sp = e["strategic_reorder_path"]
            print("   strategic path", sp["path_edges"], [(t["prices"], t["surcharge_ulp_linux_minus_windows"], len(t["unit_prices_reproducing_both_platforms"])) for t in sp["tries"]])
        print("escrow", {k: e[k] for k in ("slot", "cargo_id", "money_differs", "windows_money_hex", "linux_money_hex",
                                         "route_rows_reproducing_windows", "route_rows_reproducing_linux", "export_price_equal", "qty_equal")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
