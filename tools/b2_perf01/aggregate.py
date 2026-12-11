"""B2-PERF-01-PROFILE: turn profile_run.py outputs into STAGE_PROFILE.csv, FUNCTION_PROFILE.csv, AI_PROFILE.csv,
ALLOC_PROFILE.csv and a summary JSON. Optional Codex B2-AUDIT-03 performance-summary.csv ('source' build, Linux)
is joined as a reference column.

    python -I tools/b2_perf01/aggregate.py --runs DIR --out DIR [--audit03 performance-summary.csv]
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

STAGE_ORDER = ["whole", "snapshot", "ai", "tick", "commands_capacity", "s1_escrow", "s2_infrastructure", "s3_orders", "s4_market_trade",
               "s5_production_capacity", "s6_life_support_construction", "s7_accounting", "s8_pops", "research_space_politics", "cpu_whole"]


def pct(a, q):
    return float(np.percentile(a, q))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--audit03", type=Path)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    ref = {}
    if a.audit03 and a.audit03.exists():
        for r in csv.DictReader(a.audit03.open(encoding="utf-8")):
            if r["build"] == "source":
                ref[(r["case"], r["metric"])] = (float(r["mean"]), float(r["p95"]))
    timing = defaultdict(list)
    for f in sorted(a.runs.glob("timing-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        timing[d["case"]].append(d)
    rows = []
    summary = {}
    for case, reps in sorted(timing.items()):
        keys = [k for k in STAGE_ORDER if k in reps[0]["samples"][0]] + [k for k in reps[0]["samples"][0] if k not in STAGE_ORDER and k != "n_commands"]
        for k in keys:
            pooled = np.array([s[k] for d in reps for s in d["samples"]], dtype=np.float64)
            rep_means = [float(np.mean([s[k] for s in d["samples"]])) for d in reps]
            rr = ref.get((case, k))
            rows.append({"case": case, "metric": k, "reps": len(reps), "n": int(pooled.size), "mean_ms": pooled.mean(), "median_ms": float(np.median(pooled)),
                         "p95_ms": pct(pooled, 95), "p99_ms": pct(pooled, 99), "max_ms": float(pooled.max()), "rep_means_ms": json.dumps([round(x, 3) for x in rep_means]),
                         "rep_spread_pct": (max(rep_means) - min(rep_means)) / max(1e-9, float(np.mean(rep_means))) * 100.0,
                         "audit03_linux_source_mean_ms": rr[0] if rr else "", "audit03_linux_source_p95_ms": rr[1] if rr else ""})
        summary[case] = {"size": reps[0]["size"], "threads": reps[0]["threads"], "threading_layer": reps[0]["threading_layer"],
                         "first_week_ms": [round(d["first_week_ms"], 1) for d in reps], "rss_mb_max": max(d["rss_mb_max"] for d in reps),
                         "state_hash": sorted({d["state_hash"] for d in reps}), "measured_weeks_per_rep": reps[0]["measured_weeks"]}
    with (a.out / "STAGE_PROFILE.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    frows, arows = [], []
    for f in sorted(a.runs.glob("cprofile-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        case = d["case"]
        tmean = next((r["mean_ms"] for r in rows if r["case"] == case and r["metric"] == "tick"), None)
        amean = next((r["mean_ms"] for r in rows if r["case"] == case and r["metric"] == "ai"), None)
        summary.setdefault(case, {})["profiler_overhead"] = {
            "tick_ms_timing_mode": tmean, "tick_ms_under_cprofile": d["profiled_tick_ms_mean"],
            "ai_ms_timing_mode": amean, "ai_ms_under_cprofile": d["profiled_ai_ms_mean"]}
        for r in d["engine_profile"][:80]:
            frows.append({"case": case, **r})
        for r in d["ai_profile"][:80]:
            arows.append({"case": case, **r})
    for name, rr in (("FUNCTION_PROFILE.csv", frows), ("AI_PROFILE.csv", arows)):
        if not rr:
            continue
        with (a.out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rr[0]))
            w.writeheader()
            for r in rr:
                w.writerow({k: (round(v, 5) if isinstance(v, float) else v) for k, v in r.items()})
    al = []
    for f in sorted(a.runs.glob("alloc-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        summary.setdefault(d["case"], {})["tracemalloc_peak_mb_per_week"] = d["peak_traced_mb_per_week"]
        for r in d["retained_growth_top"][:25]:
            w = r["where"].replace("\\", "/")
            if "site-packages/" in w:
                w = "site-packages/" + w.split("site-packages/")[-1]
            al.append({"case": d["case"], **r, "where": w})
    if al:
        with (a.out / "ALLOC_PROFILE.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(al[0]))
            w.writeheader()
            w.writerows(al)
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    for case in summary:
        t = next((r for r in rows if r["case"] == case and r["metric"] == "tick"), None)
        if t:
            print(case, "tick mean", round(t["mean_ms"], 2), "p95", round(t["p95_ms"], 2), "p99", round(t["p99_ms"], 2), "audit03", t["audit03_linux_source_mean_ms"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
