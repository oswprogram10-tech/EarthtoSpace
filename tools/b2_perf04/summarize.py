"""B2-PERF-04: paired benchmark tables from paired.py output (B2-PERF-03 summarizer + PERF-03 / PERF-04 variants,
paired ratio to perf03 and to perf04-off).

    python -I tools/b2_perf04/summarize.py BENCH_DIR OUT_DIR

PAIRED_BENCHMARK_RESULTS.csv  one row per case x variant x metric (snapshot, ai, tick, whole): mean of run means,
                              pooled median / P95 / P99 / max over every measured week, run-to-run min / max of
                              the run means, paired ratio to base and to perf02 (same repetition, median of ratios)
MEMORY_PROFILE.csv            case x variant: max RSS (mean / max over runs), cache entries and deep bytes at the
                              last week, hits / misses / bypasses and bypass reasons, snapshots created
bench_invariance.json         every timing run's weekly commands and state hashes against base of the same case
"""
import csv
import json
import statistics as S
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

bench, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
runs = defaultdict(dict)
for f in sorted((bench / "timing").glob("timing-*.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    if d["rep"] == 99:
        continue
    runs[(d["case"], d["variant"])][d["rep"]] = d
cases = sorted({c for c, _ in runs})
variants = [v for v in ("base", "perf02", "perf03", "perf04", "perf04untrusted", "perf04off") if any((c, v) in runs for c in cases)]
rows, mem, inv = [], [], {}
for c in cases:
    for v in variants:
        rr = runs.get((c, v))
        if not rr:
            continue
        for m in ("snapshot", "ai", "tick", "whole"):
            pooled = np.array([s[m] for d in rr.values() for s in d["samples"]])
            means = [d["stats"][m]["mean"] for d in rr.values()]
            row = {"case": c, "variant": v, "metric_ms": m, "runs": len(rr), "weeks_per_run": rr[0]["measured_weeks"],
                   "mean": round(S.mean(means), 3), "median": round(float(np.median(pooled)), 3),
                   "p95": round(float(np.percentile(pooled, 95)), 3), "p99": round(float(np.percentile(pooled, 99)), 3),
                   "max": round(float(pooled.max()), 3), "run_mean_min": round(min(means), 3), "run_mean_max": round(max(means), 3)}
            for ref in ("base", "perf02", "perf03", "perf04off"):
                rb = runs.get((c, ref), {})
                ratios = [rr[k]["stats"][m]["mean"] / rb[k]["stats"][m]["mean"] for k in rr if k in rb and rb[k]["stats"][m]["mean"] > 0]
                row[f"paired_ratio_vs_{ref}_median"] = round(S.median(ratios), 4) if ratios else ""
            rows.append(row)
        cs = [d.get("cache_stats") or {} for d in rr.values()]
        br = defaultdict(int)
        for d in rr.values():
            for k, n in (d.get("cache_bypass_reasons") or {}).items():
                br[k] += n
        mem.append({"case": c, "variant": v, "runs": len(rr), "rss_mb_max_mean": round(S.mean(d["rss_mb_max"] for d in rr.values()), 1),
                    "rss_mb_max_max": round(max(d["rss_mb_max"] for d in rr.values()), 1),
                    "cache_entries_last_week": rr[0].get("cache_entries_last", ""), "cache_bytes_last_week_deep": rr[0].get("cache_bytes_last_deep", ""),
                    "hits_per_run": round(S.mean(sum(x["hits"] for x in s.values()) for s in cs), 1) if any(cs) else "",
                    "misses_per_run": round(S.mean(sum(x["misses"] for x in s.values()) for s in cs), 1) if any(cs) else "",
                    "bypass_per_run": round(S.mean(sum(x["bypass"] for x in s.values()) for s in cs), 1) if any(cs) else "",
                    "bypass_reasons_total": json.dumps(dict(br)), "snapshots_created_per_run": rr[0].get("snapshots_created_measured", ""),
                    "commit": rr[0]["root_commit"][:10]})
        b = runs.get((c, "base"), {})
        for k, d in rr.items():
            ref = b.get(k) or next(iter(b.values()), None)
            inv[f"{c}/{v}/r{k}"] = bool(ref) and d["weekly_cmd_sha"] == ref["weekly_cmd_sha"] and d["weekly_state_hash"] == ref["weekly_state_hash"]
for name, rs in (("PAIRED_BENCHMARK_RESULTS.csv", rows), ("MEMORY_PROFILE.csv", mem)):
    with open(out / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rs[0]))
        w.writeheader()
        w.writerows(rs)
(out / "bench_invariance.json").write_text(json.dumps({"runs": len(inv), "identical_to_base": sum(inv.values()), "detail": inv}, indent=1), encoding="utf-8")
print(json.dumps({"runs": len(inv), "identical_to_base": sum(inv.values())}))
for r in rows:
    if r["metric_ms"] in ("ai", "whole", "snapshot"):
        print(f'{r["case"]:13s} {r["variant"]:16s} {r["metric_ms"]:8s} mean {r["mean"]:8.3f} med {r["median"]:8.3f} p95 {r["p95"]:8.3f} p99 {r["p99"]:8.3f} max {r["max"]:8.3f} vs_base {r["paired_ratio_vs_base_median"]} vs_p02 {r["paired_ratio_vs_perf02_median"]} vs_p03 {r["paired_ratio_vs_perf03_median"]}')
