"""Summarise tools/b2_fix02/perf_before_after.sh output: before vs after, rounds 1-2, per case (markdown)."""
import json
import sys
from pathlib import Path

d = Path(sys.argv[1])


def runs(path):
    x = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(x, dict):
        x = x.get("runs") or x.get("results") or [x]
    return x


cases = sorted({p.stem.split("_", 1)[1].rsplit("_r", 1)[0] for p in d.glob("before_*_r1.json")})
print("| 경우 | 규모 | 틱 평균 / P95 ms (전 → 후) | AI+스냅숏 평균 ms (전 → 후) | 주 전체 평균 / P95 ms (전 → 후) | 상태 해시 전=후 |")
print("|---|---|---|---|---|---|")
for c in cases:
    rows = {}
    for side in ("before", "after"):
        for r in (1, 2):
            p = d / f"{side}_{c}_r{r}.json"
            if p.exists():
                for i, run in enumerate(runs(p)):
                    rows.setdefault(i, {}).setdefault(side, []).append(run)
    for i, s in sorted(rows.items()):
        b, a = s.get("before", []), s.get("after", [])
        if not b or not a:
            continue
        def m(xs, k, f):
            return sum(x[k][f] for x in xs) / len(xs)
        size = f"R{b[0]['regions']} B{b[0]['buildings']} P{b[0]['pops']} C{b[0]['countries']} pm{b[0]['pop_model_version']}"
        same = all(x["state_hash"] == b[0]["state_hash"] for x in b + a)
        print(f"| {c} | {size} | {m(b,'tick_ms','mean'):.2f} / {m(b,'tick_ms','p95'):.2f} → {m(a,'tick_ms','mean'):.2f} / {m(a,'tick_ms','p95'):.2f} "
              f"| {m(b,'ai_ms','mean'):.1f} → {m(a,'ai_ms','mean'):.1f} "
              f"| {m(b,'week_total_ms','mean'):.2f} / {m(b,'week_total_ms','p95'):.2f} → {m(a,'week_total_ms','mean'):.2f} / {m(a,'week_total_ms','p95'):.2f} "
              f"| {'예' if same else '아니오'} |")
