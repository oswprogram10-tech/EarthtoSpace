"""B2-PERF-07: PERFORMANCE_COMPARISON.csv and the protocol's L1 / R1 checks from a paired.py run.
    python -I perf07_bench_table.py BENCH_RUN_DIR OUT.csv"""
import csv, glob, json, statistics as S, sys
from pathlib import Path
run, out = Path(sys.argv[1]), Path(sys.argv[2])
D = {}
for f in glob.glob(str(run / "timing" / "timing-*.json")):
    d = json.load(open(f))
    D[(d["case"], d["variant"], d["rep"])] = d
cases = sorted({k[0] for k in D}); variants = sorted({k[1] for k in D}); reps = sorted({k[2] for k in D})
rows, checks = [], {}
for c in cases:
    base = [D[(c, "base", r)] for r in reps if (c, "base", r) in D]
    for v in variants:
        L = [D[(c, v, r)] for r in reps if (c, v, r) in D]
        if not L:
            continue
        row = {"case": c, "variant": v, "reps": len(L), "measured_weeks": L[0]["measured_weeks"], "size": json.dumps(L[0]["size"])}
        for k in ("ai", "snapshot", "tick", "whole"):
            row[f"{k}_mean_ms_median_of_reps"] = round(S.median(x["stats"][k]["mean"] for x in L), 4)
        row["ai_p99_ms_median_of_reps"] = round(S.median(x["stats"]["ai"]["p99"] for x in L), 4)
        row["whole_p99_ms_median_of_reps"] = round(S.median(x["stats"]["whole"]["p99"] for x in L), 4)
        row["rss_mb_max"] = round(max(x["rss_mb_max"] for x in L), 1)
        for ref in ("base", "perf06"):
            for k in ("ai", "whole"):
                rr = [D[(c, v, r)]["stats"][k]["mean"] / D[(c, ref, r)]["stats"][k]["mean"] for r in reps
                      if (c, v, r) in D and (c, ref, r) in D and D[(c, ref, r)]["stats"][k]["mean"] > 0]
                row[f"paired_{k}_ratio_vs_{ref}_median"] = round(S.median(rr), 4) if rr and v != ref else ""
        b0 = base[0] if base else None
        row["weekly_cmd_sha_equal_base_all_reps"] = all(x["weekly_cmd_sha"] == b0["weekly_cmd_sha"] for x in L) if b0 else ""
        row["weekly_state_hash_equal_base_all_reps"] = all(x["weekly_state_hash"] == b0["weekly_state_hash"] for x in L) if b0 else ""
        cs = L[-1].get("cache_stats", {})
        row["cache_tolist_last_rep"] = json.dumps(cs.get("tolist", {}))
        row["bypass_reasons_last_rep"] = json.dumps(L[-1].get("cache_bypass_reasons", {}))
        row["root_commit"] = L[0].get("root_commit", "")[:12]
        rows.append(row)
with open(out, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
p7 = {r["case"]: r for r in rows if r["variant"] == "perf07"}
L1 = p7.get("m4-600-40", {})
checks["L1_600_40_ai_ratio_vs_perf06"] = L1.get("paired_ai_ratio_vs_perf06_median")
checks["L1_600_40_whole_ratio_vs_perf06"] = L1.get("paired_whole_ratio_vs_perf06_median")
checks["L1_MAINTAINED"] = bool(L1) and L1["paired_ai_ratio_vs_perf06_median"] <= 1.03 and L1["paired_whole_ratio_vs_perf06_median"] <= 1.03
checks["L1_600_40_ai_ratio_vs_main"] = L1.get("paired_ai_ratio_vs_base_median")
checks["L1_600_40_whole_ratio_vs_main"] = L1.get("paired_whole_ratio_vs_base_median")
checks["R1_whole_ratio_vs_perf06"] = {c: r["paired_whole_ratio_vs_perf06_median"] for c, r in p7.items()}
checks["R1_regressions_gt_1_05"] = [c for c, r in p7.items() if c != "m4-600-40" and r["paired_whole_ratio_vs_perf06_median"] > 1.05]
checks["hashes_all_equal_base"] = all(r["weekly_cmd_sha_equal_base_all_reps"] and r["weekly_state_hash_equal_base_all_reps"] for r in rows if r["variant"] != "base")
checks["runs"] = len(D)
Path(str(out).replace(".csv", "_CHECKS.json")).write_text(json.dumps(checks, indent=1), encoding="utf-8")
print(json.dumps(checks, indent=1))
for r in rows:
    print(r["case"], r["variant"], r["ai_mean_ms_median_of_reps"], r["whole_mean_ms_median_of_reps"], r["paired_ai_ratio_vs_base_median"], r["paired_whole_ratio_vs_base_median"], r["paired_ai_ratio_vs_perf06_median"], r["paired_whole_ratio_vs_perf06_median"])
