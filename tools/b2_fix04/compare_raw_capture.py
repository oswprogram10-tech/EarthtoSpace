"""B2-FIX-04 B203-HASH01: compare two raw stage captures (scripts/capture_first_divergence.py output) array by
array: dtype, shape and the exact bytes of every SimState array at every stage, and the per-route operands.

For every differing array it lists the differing indices with both values, their float.hex(), the difference
and, for float64 / float32, the distance in units in the last place (ULP: difference of the IEEE-754 bit
patterns read as ordered integers). Read-only: NPZ files are loaded with allow_pickle=False.

    python -I tools/b2_fix04/compare_raw_capture.py --a WIN_DIR --b LINUX_DIR --label 2035-off-777-103 --out OUT.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

STAGE_ORDER = ["before_tick", "stage1_clear_escrows", "stage2_tiered_infrastructure", "stage3_aggregate_orders",
               "stage3_compute_pop_orders", "stage4_clear_markets_and_trade", "stage5_finalize_production",
               "stage6_life_support_judgment", "stage7_accounting_and_dividends", "stage7_public_payroll",
               "stage7_recirculate_savings", "stage7_public_spending", "stage8_pops_lifecycle", "after_tick"]
_ORD = {np.dtype("<f8"): np.int64, np.dtype("<f4"): np.int32}


def ulp_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """|ordered(a) - ordered(b)| for IEEE floats (0 for equal values, 1 for neighbours)."""
    it = _ORD[a.dtype.newbyteorder("<")]
    ia = a.astype(a.dtype.newbyteorder("<")).view(it).astype(np.int64)
    ib = b.astype(b.dtype.newbyteorder("<")).view(it).astype(np.int64)
    lo = np.iinfo(it).min
    ia = np.where(ia < 0, lo - ia, ia)  # negative floats: map so the integer order follows the float order
    ib = np.where(ib < 0, lo - ib, ib)
    return np.abs(ia - ib)


def _val(x):
    if isinstance(x, (np.floating, float)):
        return {"value": repr(float(x)), "hex": float(x).hex(), "dtype": str(np.asarray(x).dtype)}
    return {"value": repr(x.item() if hasattr(x, "item") else x)}


def diff_array(a: np.ndarray, b: np.ndarray, limit: int = 60) -> dict | None:
    if a.dtype != b.dtype or a.shape != b.shape:
        return {"dtype": [a.dtype.str, b.dtype.str], "shape": [list(a.shape), list(b.shape)], "kind": "layout"}
    if a.tobytes() == b.tobytes():
        return None
    if a.dtype.kind in "fc":
        neq = ~((a == b) | (np.isnan(a) & np.isnan(b))) | (np.signbit(a) != np.signbit(b))
    else:
        neq = a != b
    idx = np.argwhere(neq)
    out = {"dtype": a.dtype.str, "shape": list(a.shape), "n_diff": int(idx.shape[0]), "entries": []}
    if a.dtype.kind == "f" and a.dtype.newbyteorder("<") in _ORD:
        u = ulp_distance(a[neq], b[neq])
        out["max_ulp"] = int(u.max()) if u.size else 0
        out["max_abs_diff"] = float(np.max(np.abs(a[neq].astype(np.float64) - b[neq].astype(np.float64)))) if u.size else 0.0
    for k, ix in enumerate(idx[:limit]):
        t = tuple(int(i) for i in ix)
        e = {"index": list(t), "a": _val(a[t]), "b": _val(b[t])}
        if a.dtype.kind == "f" and a.dtype.newbyteorder("<") in _ORD:
            e["ulp"] = int(ulp_distance(np.asarray([a[t]]), np.asarray([b[t]]))[0])
            e["diff"] = float(np.float64(a[t]) - np.float64(b[t]))
        out["entries"].append(e)
    return out


def compare_stages(da: Path, db: Path) -> dict:
    stages = [s for s in STAGE_ORDER if (da / f"{s}.npz").exists() or (db / f"{s}.npz").exists()]
    res = {"stages": [], "first_stage_with_difference": None}
    for s in stages:
        pa, pb = da / f"{s}.npz", db / f"{s}.npz"
        if not (pa.exists() and pb.exists()):
            res["stages"].append({"stage": s, "missing": [str(p.name) for p in (pa, pb) if not p.exists()]})
            continue
        with np.load(pa, allow_pickle=False) as A, np.load(pb, allow_pickle=False) as B:
            keys = sorted(set(A.files) | set(B.files))
            only = {"a_only": sorted(set(A.files) - set(B.files)), "b_only": sorted(set(B.files) - set(A.files))}
            diffs = {}
            for k in keys:
                if k in A.files and k in B.files:
                    d = diff_array(A[k], B[k])
                    if d:
                        diffs[k] = d
        res["stages"].append({"stage": s, "arrays": len(keys), **only, "differing": diffs})
        if diffs and res["first_stage_with_difference"] is None:
            res["first_stage_with_difference"] = s
    return res


def _norm_routes(rows: list[dict]) -> list[dict]:
    """Both route-operands layouts: the portable script's (route_id, parts, numpy_cos, propellant_price) and the
    earlier Linux stage capture's (id, edges, cos, numba_cos, prop_price)."""
    out = []
    for r in rows:
        parts = []
        for p in r.get("parts", r.get("edges", [])):
            q = dict(p)
            q.setdefault("numpy_cos", p.get("cos"))
            q.setdefault("propellant_price", p.get("prop_price"))
            if "angle_hex" not in q and isinstance(q.get("angle"), float):
                q["angle_hex"] = float(q["angle"]).hex()
            if "cost_hex" not in q and isinstance(q.get("cost"), float):
                q["cost_hex"] = float(q["cost"]).hex()
            parts.append(q)
        out.append({"row": r["row"], "route_id": r.get("route_id", r.get("id")), "cost": r["cost"],
                    "cost_hex": r["cost_hex"], "parts": parts})
    return out


def compare_routes(da: Path, db: Path) -> dict:
    ra = _norm_routes(json.loads((da / "route-operands.json").read_text(encoding="utf-8")))
    rb = _norm_routes(json.loads((db / "route-operands.json").read_text(encoding="utf-8")))
    ma, mb = {r["route_id"]: r for r in ra}, {r["route_id"]: r for r in rb}
    rows = []
    for rid in sorted(set(ma) | set(mb)):
        x, y = ma.get(rid), mb.get(rid)
        if x is None or y is None:
            rows.append({"route_id": rid, "present": [x is not None, y is not None]})
            continue
        parts = []
        for p, q in zip(x["parts"], y["parts"]):
            keys = ("angle_hex", "phase_hex", "numpy_cos", "latitude", "latitude_multiplier", "delta_v",
                    "propellant_price", "cost_hex")
            dk = [k for k in keys if p.get(k) != q.get(k)]
            if dk:
                extra = ("angle", "phase", "cost", "numba_cos")
                parts.append({"edge": p["edge"], "differs": dk, "a": {k: p.get(k) for k in keys + extra},
                              "b": {k: q.get(k) for k in keys + extra},
                              "numpy_cos_hex": [float(p["numpy_cos"]).hex(), float(q["numpy_cos"]).hex()]})
        if x["cost_hex"] != y["cost_hex"] or parts or len(x["parts"]) != len(y["parts"]):
            ca, cb = float.fromhex(x["cost_hex"]), float.fromhex(y["cost_hex"])
            rows.append({"route_id": rid, "row": [x["row"], y["row"]], "cost": [x["cost"], y["cost"]],
                         "cost_hex": [x["cost_hex"], y["cost_hex"]], "cost_diff": ca - cb,
                         "cost_ulp": int(ulp_distance(np.asarray([ca]), np.asarray([cb]))[0]), "parts": parts})
    return {"routes_a": len(ra), "routes_b": len(rb), "differing_routes": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", type=Path, required=True, help="capture A (Windows)")
    ap.add_argument("--b", type=Path, required=True, help="capture B (Linux)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    res = {"label": args.label, "a": str(args.a), "b": str(args.b), **compare_stages(args.a, args.b),
           "routes": compare_routes(args.a, args.b)}
    args.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"{args.label}: first stage with a difference: {res['first_stage_with_difference']}")
    for s in res["stages"]:
        if s.get("differing"):
            print(f"  {s['stage']}: " + ", ".join(f"{k} ({v.get('n_diff', 'layout')} diff, max ulp {v.get('max_ulp')})"
                                               for k, v in s["differing"].items()))
    print(f"  routes with a different cost / operand: {[r['route_id'] for r in res['routes']['differing_routes']]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
