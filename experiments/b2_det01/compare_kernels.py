"""B2-DET-01 EXPERIMENT: accuracy, bit reproducibility and cost of the candidate kernels (detmath.py).

Subcommands (each writes into --out DIR):
  inputs   build the input sets (counterexamples, real scenario angles, boundaries, special values, seeded random)
  values   evaluate every kernel and the high-precision reference; ULP tables       -> values.npz, accuracy.json
  phase    real scenario phases: platform / B / D table / E CORDIC / correctly rounded formula vs exact rational
  bits     child run: SHA-256 of the kernels' output bytes under the current env (CPU name / features / threads)
  perf     timing of 1e6-element loops (warm, repeated)                              -> perf.json
  asm      LLVM IR and assembly of det_cos_nb; search for libm calls and FMA        -> det_cos.ll / .asm, asm.json

The reference is Decimal: exact binary64 input, reduction with a 115-digit pi, Taylor series at 45 significant
digits; when the exact value lies within 1e-6 ulp of a rounding midpoint it is recomputed at 90 digits. This is a
comparison over the listed inputs, not a proof for all binary64 inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sys
import time
from decimal import Decimal, getcontext, localcontext
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import detmath as D  # noqa: E402

COUNTER = [float.fromhex("0x1.c9f971ff84fccp+2"), float.fromhex("0x1.00b68725dcf13p+3")]
# Linux glibc 2.41 results for the two counterexamples, from Codex B2-AUDIT-04 HASH_ROOT_CAUSE.md (not run here)
LINUX_GLIBC = {COUNTER[0]: float.fromhex("0x1.491b7523c1625p-1"), COUNTER[1]: -float.fromhex("0x1.570d80b7c3354p-3")}


# ----------------------------------------------------------------------------------------------- reference
def _dcos_dsin(x: float, prec: int) -> tuple[Decimal, Decimal]:
    with localcontext() as ctx:
        ctx.prec = prec + 10
        d = Decimal(x)  # exact binary64 value
        hp = D.PI_120 / 2
        n = (d / hp).to_integral_value(rounding="ROUND_HALF_EVEN")
        r = d - n * hp
        r2 = r * r
        c, s = Decimal(1), r
        tc, ts, k = Decimal(1), r, 0
        eps = Decimal(10) ** (-(prec + 5))
        while True:
            k += 2
            tc = -tc * r2 / (k * (k - 1))
            ts = -ts * r2 / (k * (k + 1))
            c += tc
            s += ts
            if abs(tc) < eps and abs(ts) < eps:
                break
        q = int(n) % 4
        cos_v, sin_v = [(c, s), (-s, c), (-c, -s), (s, -c)][q]
        return +cos_v, +sin_v


def _round_with_margin(v: Decimal) -> tuple[float, float]:
    """Correctly rounded double and the distance of v from the nearest rounding midpoint, in ulps."""
    f = float(v)  # Decimal -> float is correctly rounded
    if f == 0.0 or not math.isfinite(f):
        return f, 1.0
    up, dn = math.nextafter(f, math.inf), math.nextafter(f, -math.inf)
    ulp = Decimal(up) - Decimal(f) if v >= Decimal(f) else Decimal(f) - Decimal(dn)
    frac = abs((v - Decimal(f)) / ulp)
    return f, float(abs(Decimal("0.5") - frac))


def reference(xs: np.ndarray, fn: str) -> tuple[np.ndarray, int]:
    out = np.empty_like(xs)
    rechecked = 0
    for i, x in enumerate(xs.tolist()):
        if not math.isfinite(x):
            out[i] = math.nan
            continue
        c, s = _dcos_dsin(x, 45)
        f, margin = _round_with_margin(c if fn == "cos" else s)
        if margin < 1e-6:
            rechecked += 1
            c, s = _dcos_dsin(x, 90)
            f, _ = _round_with_margin(c if fn == "cos" else s)
        out[i] = f
    return out, rechecked


def ulp_diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Signed distance in representable doubles (a - b); NaN pairs count 0, NaN vs number = huge."""
    ia = a.view(np.int64).astype(object)
    ib = b.view(np.int64).astype(object)
    out = np.zeros(a.shape[0], dtype=np.int64)
    for i in range(a.shape[0]):
        if math.isnan(a[i]) or math.isnan(b[i]):
            out[i] = 0 if (math.isnan(a[i]) and math.isnan(b[i])) else 1 << 62
            continue
        x, y = int(ia[i]), int(ib[i])
        x = x if x >= 0 else -(x & 0x7FFFFFFFFFFFFFFF)
        y = y if y >= 0 else -(y & 0x7FFFFFFFFFFFFFFF)
        out[i] = x - y
    return out


# ----------------------------------------------------------------------------------------------- inputs
def build_inputs(seed: int, n_random: int) -> dict[str, np.ndarray]:
    sets: dict[str, list[float]] = {}
    sets["counterexamples"] = list(COUNTER)
    adj = []
    for a in COUNTER:
        v = a
        for _ in range(8):
            v = math.nextafter(v, -math.inf)
        for _ in range(17):
            adj.append(v)
            v = math.nextafter(v, math.inf)
    sets["counterexample_neighbours"] = adj
    # real scenario angles 2*pi*float(w - off)/float(syn), w = 0..5200 (100 years), as the product computes them
    real = []
    for off, syn in sorted(_scenario_edges()):
        for w in range(0, 5201):
            real.append(2.0 * math.pi * float(w - off) / float(syn))
    sets["scenario_phase_angles"] = sorted(set(real))
    # range-reduction boundaries: k*pi/4 for |k| <= 4096 and the 4 neighbours on each side; large k up to the limit
    bnd = []
    ks = list(range(-64, 65)) + [int(k) for k in np.unique(np.round(np.geomspace(65, 4.19e6, 300)))]
    for k in ks:
        c = k * (math.pi / 4)
        if abs(c) >= D.MEDIUM_LIMIT:
            continue
        v = c
        for _ in range(4):
            v = math.nextafter(v, -math.inf)
        for _ in range(9):
            bnd.append(v)
            v = math.nextafter(v, math.inf)
    sets["reduction_boundaries"] = bnd
    sets["near_zero"] = [0.0, -0.0, 5e-324, -5e-324, 2.2250738585072014e-308, 1e-300, 1e-200, 1e-100, 1e-20, 1.4901161193847656e-08,
                         7.450580596923828e-09, 1e-8, 1e-5, 2 ** -26, 2 ** -27, 1e-3, 0.1, 0.5]
    sets["near_zero"] += [-v for v in sets["near_zero"][4:]]
    sets["domain_edge"] = [math.nextafter(D.MEDIUM_LIMIT, 0.0), 1.0e6, 1.6e6, -1.6e6, 2.0 ** 20, 123456.789]
    sets["special"] = [math.nan, math.inf, -math.inf, D.MEDIUM_LIMIT, 1e7, 1e300]
    rng = np.random.default_rng(seed)
    sets["random_pm_2pi"] = (rng.uniform(-2 * math.pi, 2 * math.pi, n_random)).tolist()
    sets["random_pm_1e4"] = (rng.uniform(-1e4, 1e4, n_random)).tolist()
    sets["random_log_magnitude"] = (np.sign(rng.uniform(-1, 1, n_random)) * 10.0 ** rng.uniform(-12, math.log10(1.6e6), n_random)).tolist()
    return {k: np.array(v, dtype=np.float64) for k, v in sets.items()}


def _scenario_edges() -> set[tuple[int, int]]:
    root = HERE.parents[1]
    sys.path.insert(0, str(root))
    import game.core  # noqa: F401
    from game.core.engine import SimulationCore
    out = set()
    for s in ("m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035"):
        st = SimulationCore.load_scenario(str(root / "data" / f"{s}.json"), seed=42).state
        for off, syn in zip(st.edge_window_offset.tolist(), st.edge_synodic_weeks.tolist()):
            if syn > 1:
                out.add((int(off), int(syn)))
    return out


def _scenario_latitudes() -> np.ndarray:
    root = HERE.parents[1]
    sys.path.insert(0, str(root))
    import game.core  # noqa: F401
    from game.core.engine import SimulationCore
    vals = set()
    for s in ("m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035"):
        st = SimulationCore.load_scenario(str(root / "data" / f"{s}.json"), seed=42).state
        for v in st.region_latitude.tolist():  # float32 widened exactly to float64, as float(region_latitude[r])
            vals.add(abs(float(v)))
    return np.array(sorted(vals), dtype=np.float64)


# ----------------------------------------------------------------------------------------------- kernels
def kernels_cos(xs: np.ndarray) -> dict[str, np.ndarray]:
    def py(f):
        out = np.empty_like(xs)
        for i, x in enumerate(xs.tolist()):
            try:
                out[i] = f(x)
            except ValueError:
                out[i] = math.nan
        return out
    return {
        "B_det_cos_numba": D.det_cos_array_nb(xs),
        "B_det_cos_python": py(D.det_cos_py),
        "A_platform_numba_np_cos": D.platform_cos_array_nb(xs),
        "A_platform_python_math_cos": py(math.cos),
        "A_platform_numpy_ufunc_cos": np.cos(xs),
    }


def kernels_sin(xs: np.ndarray) -> dict[str, np.ndarray]:
    out_py = np.array([D.det_sin_py(x) for x in xs.tolist()])
    return {
        "B_det_sin_numba": D.det_sin_array_nb(xs),
        "B_det_sin_python": out_py,
        "A_platform_python_math_sin": np.array([math.sin(x) for x in xs.tolist()]),
        "A_platform_numpy_ufunc_sin": np.sin(xs),
    }


def summarize(name_vals: dict[str, np.ndarray], ref: np.ndarray, finite_mask: np.ndarray) -> dict:
    res = {}
    for k, v in name_vals.items():
        u = ulp_diff(v[finite_mask], ref[finite_mask])
        au = np.abs(u)
        res[k] = {"n": int(au.size), "exact": int((au == 0).sum()), "ulp1": int((au == 1).sum()), "ulp_gt1": int((au > 1).sum()),
                  "max_abs_ulp": int(au.max()) if au.size else 0,
                  "plus1": int((u == 1).sum()), "minus1": int((u == -1).sum())}
    return res


def cmd_values(out: Path, seed: int, n_random: int) -> None:
    sets = build_inputs(seed, n_random)
    lat = _scenario_latitudes()
    acc = {"cos": {}, "sin_latitude": {}, "special_values": {}, "counterexamples": [], "reference": {}}
    allx, alltag = [], []
    for tag, xs in sets.items():
        allx.append(xs)
        alltag += [tag] * xs.size
    xs = np.concatenate(allx)
    tags = np.array(alltag)
    t0 = time.perf_counter()
    in_domain = np.isfinite(xs) & (np.abs(xs) < D.MEDIUM_LIMIT)
    ref = np.full_like(xs, math.nan)
    ref[in_domain], rechecked = reference(xs[in_domain], "cos")
    acc["reference"] = {"inputs": int(xs.size), "in_domain": int(in_domain.sum()), "rechecked_at_90_digits": rechecked,
                        "seconds": round(time.perf_counter() - t0, 1), "method": "Decimal Taylor, 45 digits (90 near midpoints), 115-digit pi"}
    ks = kernels_cos(xs)
    for tag in sets:
        m = (tags == tag) & in_domain
        if m.any():
            acc["cos"][tag] = summarize(ks, ref, m)
    acc["cos"]["ALL_IN_DOMAIN"] = summarize(ks, ref, in_domain)
    acc["cos"]["python_vs_numba_det_bit_equal"] = bool(np.array_equal(ks["B_det_cos_numba"].view(np.int64), ks["B_det_cos_python"].view(np.int64)))
    acc["cos"]["det_vs_platform_numba_differ"] = int((ks["B_det_cos_numba"][in_domain].view(np.int64) != ks["A_platform_numba_np_cos"][in_domain].view(np.int64)).sum())
    for i in np.flatnonzero(~in_domain).tolist():
        acc["special_values"][repr(float(xs[i]))] = {k: repr(float(v[i])) for k, v in ks.items()}
    for a in COUNTER:
        i = int(np.flatnonzero(xs == a)[0])
        acc["counterexamples"].append({"angle": a.hex(), "reference": float(ref[i]).hex(), "linux_glibc_2_41_codex": LINUX_GLIBC[a].hex(),
                                       **{k: float(v[i]).hex() for k, v in ks.items()}})
    # latitude sine (float32 latitude widened to double)
    lref, _ = reference(lat, "sin")
    ls = kernels_sin(lat)
    acc["sin_latitude"] = {"n_distinct_latitudes": int(lat.size), **summarize(ls, lref, np.ones(lat.size, bool)),
                           "python_vs_numba_det_bit_equal": bool(np.array_equal(ls["B_det_sin_numba"], ls["B_det_sin_python"]))}
    # disagreements kept for the report
    dis = []
    for i in np.flatnonzero(in_domain).tolist():
        b, p, r = ks["B_det_cos_numba"][i], ks["A_platform_numba_np_cos"][i], ref[i]
        if b != r or p != r:
            dis.append({"set": str(tags[i]), "x": float(xs[i]).hex(), "ref": float(r).hex(), "B": float(b).hex(), "A_win": float(p).hex()})
    acc["disagreements_first_200"] = dis[:200]
    acc["disagreements_total"] = len(dis)
    np.savez_compressed(out / "values.npz", x=xs, tag=tags, ref=ref, **ks)
    (out / "accuracy.json").write_text(json.dumps(acc, indent=1), encoding="utf-8")
    print(json.dumps(acc["cos"]["ALL_IN_DOMAIN"], indent=1))
    print("sin", json.dumps(acc["sin_latitude"], indent=1))


def cmd_phase(out: Path) -> None:
    edges = sorted(_scenario_edges())
    rows = []
    syns, starts, flat = D.build_phase_table([s for _, s in edges])
    tot = {"pairs": 0}
    keys = ["A_platform", "B_det", "D_table", "E_cordic", "CR_formula"]
    agree = {f"{a}=={b}": 0 for i, a in enumerate(keys) for b in keys[i + 1:]}
    window_flip_vs_exact = {k: 0 for k in keys}
    max_err = {k: 0.0 for k in keys}
    exact_cache = {}
    for off, syn in edges:
        for w in range(0, 5201):
            ang = 2.0 * math.pi * float(w - off) / float(syn)
            c_cr, _ = reference(np.array([ang]), "cos")
            v = {
                "A_platform": D.platform_phase_nb(w, off, syn),
                "B_det": D.det_phase_nb(w, off, syn),
                "D_table": D.table_phase_nb(w, off, syn, syns, starts, flat),
                "E_cordic": D.cordic_phase_nb(w, off, syn, D.CORDIC_ATAN, D.CORDIC_K),
                "CR_formula": 0.5 * (1.0 - float(c_cr[0])),
            }
            k = (w - off) % syn
            if (k, syn) not in exact_cache:
                exact_cache[(k, syn)] = D.exact_phase_decimal(k, syn)
            ex = exact_cache[(k, syn)]
            exf = float(ex)
            tot["pairs"] += 1
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    agree[f"{a}=={b}"] += int(v[a] == v[b])
                if (v[a] >= 0.35) != (ex >= Decimal("0.35")):
                    window_flip_vs_exact[a] += 1
                max_err[a] = max(max_err[a], abs(float(Decimal(v[a]) - ex)))
            if v["A_platform"] != v["B_det"] or v["A_platform"] != v["CR_formula"]:
                rows.append({"week": w, "offset": off, "synodic": syn, "angle": ang.hex(), **{kk: vv.hex() for kk, vv in v.items()}, "exact": exf.hex()})
    near = []
    for (k, syn), ex in exact_cache.items():
        if abs(ex - Decimal("0.35")) < Decimal("1e-6"):
            near.append({"k": k, "synodic": syn, "exact_phase": str(ex)})
    res = {"edges_offset_synodic": edges, "weeks": "0..5200", **tot, "bit_agreement": agree, "window_decision_flips_vs_exact": window_flip_vs_exact,
           "max_abs_error_vs_exact_rational_phase": max_err, "exact_phases_within_1e-6_of_0.35": near,
           "rows_where_platform_differs_from_B_or_CR": len(rows), "rows": rows}
    (out / "phase.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("pairs", "bit_agreement", "window_decision_flips_vs_exact", "max_abs_error_vs_exact_rational_phase", "rows_where_platform_differs_from_B_or_CR")}, indent=1))


def cmd_bits(out: Path, label: str) -> None:
    v = np.load(out / "values.npz")
    xs = v["x"]
    det = D.det_cos_array_nb(xs)
    plat = D.platform_cos_array_nb(xs)
    par = D.det_cos_parallel_nb(xs)
    fm = D.det_cos_fastmath_array_nb(xs)
    import numba
    res = {"label": label, "env": {k: os.environ.get(k, "") for k in ("NUMBA_CPU_NAME", "NUMBA_CPU_FEATURES", "NUMBA_NUM_THREADS", "NUMBA_OPT")},
           "numba_threads": numba.get_num_threads(), "llvm_host_cpu": __import__("llvmlite.binding", fromlist=["x"]).get_host_cpu_name(),
           "sha256_B_det_cos": hashlib.sha256(det.tobytes()).hexdigest(),
           "sha256_B_det_cos_prange": hashlib.sha256(par.tobytes()).hexdigest(),
           "sha256_A_platform_cos": hashlib.sha256(plat.tobytes()).hexdigest(),
           "sha256_B_det_cos_fastmath_TRUE_negative_control": hashlib.sha256(fm.tobytes()).hexdigest(),
           "fastmath_true_differs_from_B_count": int((fm.view(np.int64) != det.view(np.int64)).sum())}
    (out / f"bits_{label}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res))


def cmd_perf(out: Path) -> None:
    rng = np.random.default_rng(7)
    res = {}
    for name, xs in (("angles_0_2pi", rng.uniform(0, 2 * math.pi, 1_000_000)), ("angles_scenario_range", rng.uniform(-50, 8200, 1_000_000))):
        r = {}
        for k, f in (("A_platform_cos", D.platform_cos_array_nb), ("B_det_cos", D.det_cos_array_nb)):
            f(xs[:10])
            ts = []
            for _ in range(7):
                t = time.perf_counter()
                f(xs)
                ts.append(time.perf_counter() - t)
            r[k] = {"median_ns_per_call": round(sorted(ts)[3] / xs.size * 1e9, 2), "min_ns": round(min(ts) / xs.size * 1e9, 2)}
        res[name] = r
    syns, starts, flat = D.build_phase_table([4, 60, 67, 72, 112])
    weeks = rng.integers(0, 5200, 1_000_000).astype(np.int64)
    syn_arr = rng.choice(np.array([4, 60, 67, 72, 112], dtype=np.int64), 1_000_000)
    r = {}
    for k, f in (("A_platform_phase", lambda: D.phase_loop_platform_nb(weeks, syn_arr)), ("B_det_phase", lambda: D.phase_loop_det_nb(weeks, syn_arr)),
                 ("D_table_phase", lambda: D.phase_loop_table_nb(weeks, syn_arr, syns, starts, flat)),
                 ("E_cordic_phase", lambda: D.phase_loop_cordic_nb(weeks, syn_arr, D.CORDIC_ATAN, D.CORDIC_K))):
        f()
        ts = []
        for _ in range(7):
            t = time.perf_counter()
            f()
            ts.append(time.perf_counter() - t)
        r[k] = {"median_ns_per_call": round(sorted(ts)[3] / weeks.size * 1e9, 2)}
    res["phase_1e6_calls"] = r
    res["table_bytes_real_synodics"] = int(flat.nbytes + syns.nbytes + starts.nbytes)
    res["note"] = "single thread, warm (compiled before timing), median of 7; includes loop and array store; quiet machine not guaranteed"
    (out / "perf.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


def cmd_asm(out: Path) -> None:
    D.det_cos_nb(1.0)
    D.det_cos_fastmath_nb(1.0)
    D.platform_cos_array_nb(np.ones(2))
    res = {}
    for label, f in (("B_det_cos", D.det_cos_nb), ("B_det_cos_fastmath_TRUE", D.det_cos_fastmath_nb), ("A_platform_cos_loop", D.platform_cos_array_nb)):
        sig = f.signatures[0]
        ll = f.inspect_llvm(sig)
        asm = f.inspect_asm(sig)
        (out / f"{label}.ll").write_text(ll, encoding="utf-8")
        (out / f"{label}.asm").write_text(asm, encoding="utf-8")
        low = asm.lower()
        res[label] = {"llvm_cos_intrinsic": "llvm.cos" in ll, "llvm_contract_or_fast_flags": (" fast " in ll) or (" contract " in ll),
                      "asm_fma_instructions": sum(low.count(m) for m in ("vfmadd", "vfmsub", "vfnmadd", "vfnmsub")),
                      "asm_calls": sorted({ln.split("call")[1].strip().split()[0] for ln in asm.splitlines() if "\tcall" in ln or " call" in ln.lower()} - {""})[:20]}
    res["host_cpu"] = __import__("llvmlite.binding", fromlist=["x"]).get_host_cpu_name()
    (out / "asm.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["values", "phase", "bits", "perf", "asm", "env"])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--n-random", type=int, default=20000)
    ap.add_argument("--label", default="native")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "values":
        cmd_values(a.out, a.seed, a.n_random)
    elif a.cmd == "phase":
        cmd_phase(a.out)
    elif a.cmd == "bits":
        cmd_bits(a.out, a.label)
    elif a.cmd == "perf":
        cmd_perf(a.out)
    elif a.cmd == "asm":
        cmd_asm(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
