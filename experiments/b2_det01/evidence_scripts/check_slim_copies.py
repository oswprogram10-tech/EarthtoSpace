"""B2-DET-01-EVIDENCE-01: check that each run JSON in the review ZIP equals its original minus the per-week 'digests'.

    python -I check_slim_copies.py <folder with slim run_*.json> <folder with original run_*.json> <out.json>
"""
import json
import sys
from pathlib import Path

slim_dir, orig_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
rows = []
for f in sorted(slim_dir.glob("run_*.json")):
    o = orig_dir / f.name
    s = json.loads(f.read_text(encoding="utf-8"))
    d = json.loads(o.read_text(encoding="utf-8"))
    had = "digests" in d["weekly"][0]
    for w in d["weekly"]:
        w.pop("digests", None)
    rows.append({"file": f.name, "original_bytes": o.stat().st_size, "original_had_digests": had, "equal_without_digests": s == d})
res = {"files": len(rows), "equal": sum(r["equal_without_digests"] for r in rows), "rows": rows}
out.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(res["files"], "files,", res["equal"], "equal")
