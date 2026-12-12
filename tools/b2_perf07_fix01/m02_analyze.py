"""B2-PERF-07 M02-01 analysis with the criteria fixed in docs/b2_perf07/M02_01_PROTOCOL.md (section 4).
    python -I tools/b2_perf07/m02_analyze.py RUN_DIR OUT_DIR
Reads RUN_DIR/{S1,W,S2a,S3L1}.csv and the per-run files they name. Writes M02_01_ANALYSIS.json and CSV tables."""
# B2-PERF-07 FIX01 copy (DEC-0259): only the variant names differ from tools/b2_perf07/m02_analyze.py. The FIX01 candidate
# "f01" takes the p05 slot in the 5-variant design (S1, S2a) and the p07 slot in the 3-variant design (W, S3L1).
# Rounds, Williams sequences, commands, limits and judgement rules are unchanged (docs/b2_perf07_fix01/M02_FIX01_PROTOCOL.md).

import csv, json, random, statistics as S, sys
from pathlib import Path
import numpy as np

D = Path(sys.argv[1]); O = Path(sys.argv[2]); O.mkdir(parents=True, exist_ok=True)
VARS = ["main", "p04", "p06", "p07", "f01"]
rd = lambda p: list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []
pct = lambda a, q: float(np.percentile(a, q)) if len(a) else ""
r4 = lambda x: round(x, 4) if isinstance(x, float) else x
summary = {"run_dir": D.name}

# ---- S1 (gate) --------------------------------------------------------------------------------------------------
s1 = rd(D / "S1.csv")
s1_tab = []
for v in VARS:
    R = [r for r in s1 if r["variant"] == v]
    if not R:
        continue
    means = [float(r["mean_ms"]) for r in R if r["mean_ms"]]; peaks = [float(r["peak_ms"]) for r in R if r["peak_ms"]]
    fails = [r for r in R if r["verdict"] != "PASS"]
    s1_tab.append({"variant": v, "runs": len(R), "pass": len(R) - len(fails), "fail": len(fails),
                   "fail_mean": sum(1 for r in fails if r["mean_lt_2"] != "True"), "fail_peak": sum(1 for r in fails if r["peak_lt_8"] != "True"),
                   "mean_of_means_ms": r4(S.mean(means)), "median_of_means_ms": r4(S.median(means)), "p95_of_means_ms": r4(pct(means, 95)),
                   "max_run_mean_ms": max(means), "max_peak_ms": max(peaks),
                   "failed_runs": "; ".join(f"r{r['round']} mean {r['mean_ms']} peak {r['peak_ms']} busy {r['system_busy_share']}" for r in fails),
                   "median_system_busy_share": r4(S.median(float(r["system_busy_share"]) for r in R))})
summary["S1"] = s1_tab
# paired per-round ratio of run means to main (descriptive)
s1_pair = []
for v in VARS[1:]:
    rat = []
    for rnd in sorted({r["round"] for r in s1}, key=int):
        a = [float(r["mean_ms"]) for r in s1 if r["round"] == rnd and r["variant"] == "main" and r["mean_ms"]]
        b = [float(r["mean_ms"]) for r in s1 if r["round"] == rnd and r["variant"] == v and r["mean_ms"]]
        if a and b:
            rat.append(b[0] / a[0])
    if rat:
        s1_pair.append({"variant": v, "rounds": len(rat), "median_paired_ratio_vs_main": r4(S.median(rat)),
                        "min": r4(min(rat)), "max": r4(max(rat))})
summary["S1_paired_ratio"] = s1_pair


# ---- W (target metric) -----------------------------------------------------------------------------------------
def boot_ci(x, n=10000, seed=20261212):
    rng = random.Random(seed)
    meds = sorted(S.median(rng.choices(x, k=len(x))) for _ in range(n))
    return meds[int(0.025 * n)], meds[int(0.975 * n) - 1]


w = rd(D / "W.csv")
wd = {}
for r in w:
    if r["rc"] == "0":
        wd[(r["round"], r["variant"])] = json.loads((D / r["json"]).read_text(encoding="utf-8"))
w_tab, ratios = [], {}
for v in ("main", "p06", "f01"):
    L = [d for (rnd, vv), d in wd.items() if vv == v]
    if L:
        w_tab.append({"variant": v, "runs": len(L), "runs_failed": sum(1 for r in w if r["variant"] == v and r["rc"] != "0"),
                      "work_span_median_ms": r4(S.median(d["work_span_ms"] for d in L)),
                      "work_snapshot_median_ms": r4(S.median(d["work_snapshot_ms"] for d in L)),
                      "work_ai_median_ms": r4(S.median(d["work_ai_ms"] for d in L)),
                      "cmd_hashes": len({d["cmd_hash"] for d in L})})
for v in ("p06", "f01"):
    for part in ("work_span_ms", "work_snapshot_ms", "work_ai_ms"):
        x = [wd[(rnd, v)][part] / wd[(rnd, "main")][part] for (rnd, vv) in wd if vv == v and (rnd, "main") in wd]
        if x:
            lo, hi = boot_ci(x)
            ratios[f"{v}/{part}"] = {"rounds": len(x), "median": r4(S.median(x)), "ci95_low": r4(lo), "ci95_high": r4(hi),
                                     "per_round": [r4(y) for y in x]}
x = [wd[(rnd, "f01")]["work_span_ms"] / wd[(rnd, "p06")]["work_span_ms"] for (rnd, vv) in wd if vv == "f01" and (rnd, "p06") in wd]
if x:
    ratios["f01_over_p06/work_span_ms"] = {"rounds": len(x), "median": r4(S.median(x)), "per_round": [r4(y) for y in x]}
summary["W"] = w_tab
summary["W_ratios"] = ratios
all_hash = {d["cmd_hash"] for d in wd.values()}
summary["W_cmd_hash_all_equal"] = len(all_hash) == 1


# ---- probe series (diagnostics, PERF-06 classification unchanged) -------------------------------------------------
def classify(wk, med_wall, med_cpu):
    excess = wk["wall_ms"] - med_wall
    gc_ms = sum(d for _, d in wk["gc_in_span"])
    if excess > 0 and gc_ms >= excess / 2:
        return "GC"
    if wk["cpu_ms"] <= 2 * med_cpu and (wk["wall_ms"] - wk["cpu_ms"]) >= excess / 2:
        return "NOT_RUNNING"
    if wk["cpu_ms"] >= 4 * med_cpu:
        return "CODE_WORK"
    return "UNDETERMINED"


slow_rows = []


def probe_summary(name):
    runs = []
    for r in rd(D / f"{name}.csv"):
        p = D / r["json"]
        runs.append({"meta": r, "data": json.loads(p.read_text(encoding="utf-8")) if r["rc"] == "0" and p.exists() else None})
    tab = []
    for g in VARS:
        L = [x for x in runs if x["meta"]["variant"] == g]
        if not L:
            continue
        ok = [x["data"] for x in L if x["data"]]
        weeks = [wk for d in ok for wk in d["weeks"]]
        wall = [wk["wall_ms"] for wk in weeks]; cpu = [wk["cpu_ms"] for wk in weeks]
        nslow = {"GC": 0, "NOT_RUNNING": 0, "CODE_WORK": 0, "UNDETERMINED": 0}
        for x in L:
            d = x["data"]
            if not d:
                continue
            mw = S.median(wk["wall_ms"] for wk in d["weeks"]); mc = S.median(wk["cpu_ms"] for wk in d["weeks"])
            for wk in d["weeks"]:
                if wk["wall_ms"] >= 8.0 or wk["wall_ms"] >= 5 * mw:
                    c = classify(wk, mw, mc); nslow[c] += 1
                    slow_rows.append({"series": name, "variant": g, "load": x["meta"].get("load", ""), "round": x["meta"]["round"],
                                      "week": wk["week"], "wall_ms": r4(wk["wall_ms"]), "snap_ms": r4(wk["snap_ms"]), "ai_ms": r4(wk["ai_ms"]),
                                      "cpu_ms": r4(wk["cpu_ms"]), "run_median_wall_ms": r4(mw), "run_median_cpu_ms": r4(mc),
                                      "not_running_ms": r4(wk["wall_ms"] - wk["cpu_ms"]), "gc_in_span": json.dumps(wk["gc_in_span"]),
                                      "over_8ms": wk["wall_ms"] >= 8.0, "class": c})
        gcs = [dd for wk in weeks for _, dd in wk["gc_in_span"]]
        tab.append({"series": name, "variant": g, "runs": len(L), "runs_ok": len(ok),
                    "runs_pass_both": sum(d["pass_mean_lt_2"] and d["pass_max_lt_8"] for d in ok),
                    "runs_peak_ge_8": sum(not d["pass_max_lt_8"] for d in ok), "runs_mean_ge_2": sum(not d["pass_mean_lt_2"] for d in ok),
                    "mean_of_run_means_ms": r4(S.mean(d["mean_ms"] for d in ok)) if ok else "",
                    "wall_median_ms": r4(pct(wall, 50)), "wall_p99_ms": r4(pct(wall, 99)), "wall_max_ms": r4(max(wall)) if wall else "",
                    "cpu_median_ms": r4(pct(cpu, 50)), "cpu_p99_ms": r4(pct(cpu, 99)), "cpu_max_ms": r4(max(cpu)) if cpu else "",
                    "snap_median_ms": r4(pct([wk["snap_ms"] for wk in weeks], 50)), "ai_median_ms": r4(pct([wk["ai_ms"] for wk in weeks], 50)),
                    "gc_in_span_count": len(gcs), "gc_in_span_total_ms": r4(sum(gcs)),
                    "median_system_busy_share": r4(S.median(d["system_busy_share_run"] for d in ok)) if ok else "",
                    "slow_GC": nslow["GC"], "slow_NOT_RUNNING": nslow["NOT_RUNNING"], "slow_CODE_WORK": nslow["CODE_WORK"],
                    "slow_UNDETERMINED": nslow["UNDETERMINED"]})
    return tab


summary["S2a"] = probe_summary("S2a")
summary["S3L1"] = probe_summary("S3L1")

# ---- protocol section 4 ------------------------------------------------------------------------------------------
p07 = next((t for t in s1_tab if t["variant"] == "f01"), None)  # candidate
t1 = ratios.get("f01/work_span_ms")
summary["criteria"] = {
    "G1_f01_S1": f'{p07["pass"]}/{p07["runs"]}' if p07 else "NOT_RUN",
    "G1_PASS": bool(p07 and p07["pass"] == 24 and p07["runs"] == 24),
    "T1_median_paired_ratio_f01_main": t1["median"] if t1 else None,
    "T1_MET": bool(t1 and t1["median"] <= 1.10),
    "W_cmd_hash_all_equal": summary["W_cmd_hash_all_equal"],
    "S2a_code_work": {t["variant"]: t["slow_CODE_WORK"] for t in summary["S2a"]},
    "S1_failures": [{k: r[k] for k in ("round", "variant", "mean_ms", "peak_ms", "system_busy_share", "log")} for r in s1 if r["verdict"] != "PASS"],
}
(O / "M02_01_ANALYSIS.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
for name, rows in (("M02_01_S1_SUMMARY.csv", s1_tab), ("M02_01_W_SUMMARY.csv", w_tab),
                   ("M02_01_PROBE_SUMMARY.csv", summary["S2a"] + summary["S3L1"]), ("M02_01_SLOW_WEEKS.csv", slow_rows)):
    if rows:
        with open(O / name, "w", newline="", encoding="utf-8") as f:
            wr = csv.DictWriter(f, fieldnames=list(rows[0])); wr.writeheader(); wr.writerows(rows)
print(json.dumps({"S1": s1_tab, "S1_paired": s1_pair, "W": w_tab, "W_ratios": {k: {kk: vv for kk, vv in v.items() if kk != "per_round"} for k, v in ratios.items()},
                  "criteria": summary["criteria"]}, indent=1))
