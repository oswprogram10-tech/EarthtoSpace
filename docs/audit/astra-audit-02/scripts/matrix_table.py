"""Render the BE-03 neutrality matrix summaries as a markdown table."""
import json, sys
from pathlib import Path
rows = []
for p in sorted(Path(sys.argv[1]).glob("*.summary.json")):
    s = json.loads(p.read_text())
    sev = s["severity"]
    rows.append((s["tag"], s["all_match"], s["final_population"], s["events"], sev.get("CRITICAL", 0), sev.get("WARNING", 0),
                 sev.get("INFO", 0), sev.get("UNKNOWN", 0), s["identity"]["checked"], len(s["identity"]["violations"]) + s["identity"].get("more_violations", 0),
                 s["identity"]["unknown_migration"], s["timing"]["tick_ms"]["mean"], s["timing"]["ai_ms"]["mean"], s["timing"]["observer_ms"]["mean"],
                 ";".join(f"w{c['week']}:{c['entity']}:{c['metric']}={c['value']}" for c in s["critical"])))
def key(r):
    sc, w, ai, seed = r[0].split("-"); return (int(seed), int(w), sc, ai)
rows.sort(key=key)
print("| 조건 | 해시·체크포인트 일치 | 최종 인구 | 사건 | CRIT | WARN | INFO | 'UNKNOWN' 심각도 | 인구 항등식 검사 | 위반 | 이주 미상 | tick ms | AI ms | 관측 ms | CRITICAL 내역 |")
print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
for r in rows:
    print(f"| {r[0]} | {'PASS' if r[1] else '**FAIL**'} | {r[2]:,} | {r[3]} | {r[4]} | {r[5]} | {r[6]} | {r[7]} | {r[8]:,} | {r[9]} | {r[10]} | {r[11]:.2f} | {r[12]:.2f} | {r[13]:.2f} | {r[14] or '-'} |")
print(f"\n합계: {len(rows)}개 조합, 전부 일치={all(r[1] for r in rows)}, 항등식 위반 합={sum(r[9] for r in rows)}")
