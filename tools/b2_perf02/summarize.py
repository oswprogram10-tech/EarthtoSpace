"""B2-PERF-02: summarise paired benchmark runs (paired.py) into the review tables.

    python -I tools/b2_perf02/summarize.py BENCH_DIR OUT_DIR

PAIRED_BENCHMARK_SUMMARY.csv  case x variant: per-metric mean of the per-run means, pooled P50/P95/P99/max over
                              every measured week of every run, run-to-run spread, paired AI and whole-week ratio
                              against base (same repetition), RSS, cache hit/miss, cache size, JIT priming time
OPTIMIZATION_TRACE.csv        candidate -> what changed, AI ms base -> variant per case, paired ratio, invariance
CALL_COUNTS.csv               cProfile call counts / week of the functions each candidate targets (ranking only)
bench_invariance.json         AI command and state hash identity of every timing run against base (same case)
"""
from __future__ import annotations

import csv
import json
import statistics as S
import sys
from pathlib import Path

import numpy as np

bench, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
ORDER = ["base", "p01", "p01b", "p03", "p03b", "p02", "combo", "combo2"]
CASES = ["1836", "codex-500-1", "m4-600-40", "codex-1000-1"]
METRICS = ["tick", "snapshot", "ai", "whole", "cpu_whole"]
LABEL = {"tick": "engine", "snapshot": "snapshot", "ai": "ai", "whole": "total", "cpu_whole": "total_cpu"}

runs: dict[tuple[str, str], list[dict]] = {}
for f in sorted((bench / "timing").glob("timing-*.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    runs.setdefault((d["case"], d["variant"]), []).append(d)
VARIANTS = [v for v in ORDER if any(k[1] == v for k in runs)]
prime = {}
for f in sorted((bench / "prime").glob("timing-*.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    prime[d["variant"]] = d

rows, inv = [], {}
for case in CASES:
    base_runs = {r["rep"]: r for r in runs.get((case, "base"), [])}
    for var in VARIANTS:
        rs = sorted(runs.get((case, var), []), key=lambda r: r["rep"])
        if not rs:
            continue
        row = {"case": case, "variant": var, "runs": len(rs), "measured_weeks_per_run": rs[0]["measured_weeks"],
               "commit": rs[0]["root_commit"][:10], "size": json.dumps(rs[0]["size"])}
        for m in METRICS:
            per_run = [r["stats"][m]["mean"] for r in rs]
            pooled = np.concatenate([[s[m] for s in r["samples"]] for r in rs])
            k = LABEL[m]
            row[f"{k}_mean_ms"] = S.mean(per_run)
            row[f"{k}_run_min_ms"], row[f"{k}_run_max_ms"] = min(per_run), max(per_run)
            row[f"{k}_p50_ms"] = float(np.percentile(pooled, 50))
            row[f"{k}_p95_ms"] = float(np.percentile(pooled, 95))
            row[f"{k}_p99_ms"] = float(np.percentile(pooled, 99))
            row[f"{k}_max_ms"] = float(pooled.max())
        # paired ratios (same repetition = adjacent in time)
        for m in ("ai", "whole", "tick"):
            ratios = [r["stats"][m]["mean"] / base_runs[r["rep"]]["stats"][m]["mean"] for r in rs
                      if r["rep"] in base_runs and base_runs[r["rep"]]["stats"][m]["mean"] > 0]
            k = LABEL[m]
            row[f"{k}_paired_ratio_mean"] = S.mean(ratios) if ratios else ""
            row[f"{k}_paired_ratio_min"] = min(ratios) if ratios else ""
            row[f"{k}_paired_ratio_max"] = max(ratios) if ratios else ""
        row["rss_mb_max"] = max(r["rss_mb_max"] for r in rs)
        cs = rs[0].get("cache_stats") or {}
        row["cache_stats_run0"] = json.dumps(cs)
        row["cache_entries_last_week"] = rs[0].get("cache_entries_last", "")
        row["cache_bytes_last_week_deep"] = rs[0].get("cache_bytes_last_deep", "")
        row["first_week_ms_warm_cache"] = S.mean(r["first_week_ms"] for r in rs)
        row["load_import_s"] = S.mean(r["load_import_s"] for r in rs)
        row["jit_priming_first_week_ms"] = prime.get(var, {}).get("first_week_ms", "")
        row["n_commands_per_week"] = rs[0]["stats"]["n_commands"]["mean"]
        rows.append(row)
        if var != "base" and base_runs:
            b0 = next(iter(base_runs.values()))
            inv[f"{case}/{var}"] = {
                "runs": len(rs),
                "ai_commands_identical_all_runs": all(r["weekly_cmd_sha"] == b0["weekly_cmd_sha"] for r in rs),
                "state_hash_identical_all_runs": all(r["weekly_state_hash"] == b0["weekly_state_hash"] for r in rs),
            }
    # base repeatability across its own runs
    if base_runs:
        bl = list(base_runs.values())
        inv[f"{case}/base_repeat"] = {"runs": len(bl), "identical": all(r["weekly_state_hash"] == bl[0]["weekly_state_hash"]
                                                                        and r["weekly_cmd_sha"] == bl[0]["weekly_cmd_sha"] for r in bl)}

with open(out / "PAIRED_BENCHMARK_SUMMARY.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
(out / "bench_invariance.json").write_text(json.dumps(inv, indent=1), encoding="utf-8")

DESC = {
    "p01": ("P01", "snapshot arrays converted with tolist() once per snapshot (shared immutable tuples)", "b44714f"),
    "p03": ("P03", "tie-break hash prefix per country; construction deposit cached per (building, market)", "5dfc388"),
    "p02": ("P02", "market graph built once per snapshot; reachable markets cached per start market", "8deb406"),
    "combo": ("P01+P03+P02", "all three (first version)", "8deb406"),
    "p01b": ("P01+P01b", "P01 with C-level freeze (tuple / map)", "480b1b0"),
    "p03b": ("P03+P03b", "tie-break hash prefix only (deposit cache dropped)", "5359e7e"),
    "combo2": ("P01+P01b+P03+P03b+P02", "recommended set (branch code at 5359e7e)", "5359e7e"),
}
by = {(r["case"], r["variant"]): r for r in rows}
trace = []
for var, (cid, what, commit) in DESC.items():
    if var not in VARIANTS:
        continue
    t = {"candidate": cid, "variant_dir": var, "change": what, "branch_commit": commit}
    for case in CASES:
        b, v = by.get((case, "base")), by.get((case, var))
        if not b or not v:
            continue
        t[f"{case}_ai_ms_base"] = round(b["ai_mean_ms"], 3)
        t[f"{case}_ai_ms"] = round(v["ai_mean_ms"], 3)
        t[f"{case}_ai_paired_ratio"] = round(v["ai_paired_ratio_mean"], 4) if v["ai_paired_ratio_mean"] != "" else ""
        t[f"{case}_total_paired_ratio"] = round(v["total_paired_ratio_mean"], 4) if v["total_paired_ratio_mean"] != "" else ""
        t[f"{case}_engine_paired_ratio"] = round(v["engine_paired_ratio_mean"], 4) if v["engine_paired_ratio_mean"] != "" else ""
    t["ai_commands_identical"] = all(inv.get(f"{c}/{var}", {}).get("ai_commands_identical_all_runs", False) for c in CASES)
    t["state_hash_identical"] = all(inv.get(f"{c}/{var}", {}).get("state_hash_identical_all_runs", False) for c in CASES)
    trace.append(t)
with open(out / "OPTIMIZATION_TRACE.csv", "w", newline="", encoding="utf-8") as fh:
    keys = []
    for t in trace:
        keys += [k for k in t if k not in keys]
    w = csv.DictWriter(fh, fieldnames=keys)
    w.writeheader()
    w.writerows(trace)

# call counts from cProfile
TARGETS = ["tolist", "_reachable_markets", "_market_adjacency", "_bfs_markets", "_reachable_markets_uncached", "hash_uint64",
           "hash_uint64_with_prefix", "_mix64", "estimate_construction_deposit", "_cached_deposit", "cached", "_snap_list",
           "evaluate_all_ai_countries", "evaluate_country_ai"]
cc = []
for f in sorted((bench / "cprofile").glob("cprofile-*.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    for r in d.get("ai_profile", []):
        if r["function"] in TARGETS:
            cc.append({"case": d["case"], "variant": d["variant"], "function": r["function"], "file": r["file"], "line": r["line"],
                       "ncalls_per_week": round(r["ncalls_per_week"], 1), "tottime_ms_per_week": round(r["tottime_ms_per_week"], 3),
                       "cumtime_ms_per_week": round(r["cumtime_ms_per_week"], 3), "profiled_ai_ms_mean": round(d["profiled_ai_ms_mean"], 3)})
if cc:
    with open(out / "CALL_COUNTS.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(cc[0]))
        w.writeheader()
        w.writerows(sorted(cc, key=lambda r: (r["case"], r["function"], VARIANTS.index(r["variant"]))))
print(json.dumps({"rows": len(rows), "invariance": {k: v for k, v in inv.items()}}, indent=1)[:3000])
for r in rows:
    print(f'{r["case"]:13s} {r["variant"]:6s} ai {r["ai_mean_ms"]:8.3f} (x{r["ai_paired_ratio_mean"] if r["ai_paired_ratio_mean"] == "" else round(r["ai_paired_ratio_mean"], 3)})'
          f' engine {r["engine_mean_ms"]:7.3f} p95 {r["engine_p95_ms"]:7.3f} total {r["total_mean_ms"]:8.3f} p99 {r["total_p99_ms"]:8.3f} rss {r["rss_mb_max"]:.0f}')
