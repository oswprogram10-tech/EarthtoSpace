"""B2-PERF-04: P99 / max tail re-examination from paired.py timing files. Measurement only: it names no cause.

    python -I tools/b2_perf04/tail_report.py BENCH_DIR OUT.csv [OUT_WEEKS.csv]

Per case x variant x metric (whole, ai, tick, snapshot):
  - P99 and max of every repetition separately (run-to-run spread of the tail itself)
  - pooled P99 / max, and the pooled P99 / max with each repetition left out in turn (is one run carrying the tail?)
  - weeks above 1.5 x the pooled median, counted per run
  - where the max week sits (rep, week index) and that week's split (snapshot, ai, tick, n_commands, cpu_whole)
Per case: rank correlation (Spearman) of the per-week whole time between variants, same repetition, averaged over
repetitions: high = the same weeks are slow in every variant (workload weeks), low = slow weeks differ by variant.
The second CSV lists the 5 slowest measured weeks of every run with their split.
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

bench, out = Path(sys.argv[1]), Path(sys.argv[2])
out_weeks = Path(sys.argv[3]) if len(sys.argv) > 3 else out.with_name(out.stem + "_SLOWEST_WEEKS.csv")
runs = defaultdict(dict)
for f in sorted((bench / "timing").glob("timing-*.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    if d["rep"] != 99:
        runs[(d["case"], d["variant"])][d["rep"]] = d
rows, weeks = [], []
for (case, var), rr in sorted(runs.items()):
    for m in ("whole", "ai", "tick", "snapshot"):
        per = {k: np.array([s[m] for s in d["samples"]]) for k, d in sorted(rr.items())}
        pooled = np.concatenate(list(per.values()))
        med = float(np.median(pooled))
        loo = {k: np.concatenate([v for j, v in per.items() if j != k]) for k in per}
        rep_max, wk_max = max(((k, int(v.argmax())) for k, v in per.items()), key=lambda t: per[t[0]][t[1]])
        s = rr[rep_max]["samples"][wk_max]
        rows.append({"case": case, "variant": var, "metric_ms": m, "runs": len(per), "weeks_per_run": len(next(iter(per.values()))),
                     "pooled_median": round(med, 3), "pooled_p99": round(float(np.percentile(pooled, 99)), 3), "pooled_max": round(float(pooled.max()), 3),
                     "p99_per_run": " ".join(f"{np.percentile(v, 99):.1f}" for v in per.values()),
                     "max_per_run": " ".join(f"{v.max():.1f}" for v in per.values()),
                     "pooled_p99_leave_one_run_out_min_max": f"{min(np.percentile(v, 99) for v in loo.values()):.1f}..{max(np.percentile(v, 99) for v in loo.values()):.1f}" if len(per) > 1 else "",
                     "weeks_over_1.5x_median_per_run": " ".join(str(int((v > 1.5 * med).sum())) for v in per.values()),
                     "max_week_rep": rep_max, "max_week_index": wk_max,
                     "max_week_split": json.dumps({k: round(s[k], 2) for k in ("snapshot", "ai", "tick", "whole", "cpu_whole", "n_commands") if k in s})})
    for k, d in sorted(rr.items()):
        w = np.array([s["whole"] for s in d["samples"]])
        for i in np.argsort(-w, kind="stable")[:5]:
            s = d["samples"][int(i)]
            weeks.append({"case": case, "variant": var, "rep": k, "week_index": int(i), **{x: round(s[x], 3) for x in ("whole", "snapshot", "ai", "tick", "cpu_whole") if x in s},
                          "n_commands": s.get("n_commands", "")})
corr = []
for case in sorted({c for c, _ in runs}):
    vs = sorted(v for c, v in runs if c == case)
    for i, a in enumerate(vs):
        for b in vs[i + 1:]:
            rho = []
            for k in runs[(case, a)]:
                if k in runs[(case, b)]:
                    x = np.array([s["whole"] for s in runs[(case, a)][k]["samples"]])
                    y = np.array([s["whole"] for s in runs[(case, b)][k]["samples"]])
                    if len(x) == len(y) and len(x) > 2:
                        rx, ry = x.argsort().argsort(), y.argsort().argsort()
                        rho.append(float(np.corrcoef(rx, ry)[0, 1]))
            corr.append({"case": case, "variant_a": a, "variant_b": b, "reps": len(rho), "spearman_whole_mean": round(float(np.mean(rho)), 3) if rho else ""})
for path, rs in ((out, rows), (out_weeks, weeks), (out.with_name(out.stem + "_WEEK_CORRELATION.csv"), corr)):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rs[0]))
        w.writeheader()
        w.writerows(rs)
print(len(rows), len(weeks), len(corr))
