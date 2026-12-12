"""B2-PERF-02: AI command / state hash invariance of every variant against the baseline (bench.py --warmup 0 runs).

    python -I tools/b2_perf02/invariance.py INV_DIR OUT_DIR
writes AI_COMMAND_INVARIANCE.csv and STATE_HASH_INVARIANCE.csv (one row per case x seed x variant).
"""
import csv
import json
import sys
from pathlib import Path

inv, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
runs = {}
for f in sorted(inv.glob("timing-*-r0.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    runs[(d["case"], d["seed"], d["variant"])] = d
cmd_rows, hash_rows = [], []
for (case, seed, var), d in sorted(runs.items()):
    if var == "base":
        continue
    b = runs[(case, seed, "base")]
    n = len(b["weekly_cmd_sha"])
    fd_c = next((i for i, (x, y) in enumerate(zip(d["weekly_cmd_sha"], b["weekly_cmd_sha"])) if x != y), None)
    fd_h = next((i for i, (x, y) in enumerate(zip(d["weekly_state_hash"], b["weekly_state_hash"])) if x != y), None)
    ncmd = sum(int(s["n_commands"]) for s in d["samples"])
    ncmd_b = sum(int(s["n_commands"]) for s in b["samples"])
    common = {"case": case, "seed": seed, "variant": var, "weeks": n, "variant_commit": d["root_commit"][:10], "base_commit": b["root_commit"][:10],
              "ai": "on" if any(d["weekly_cmd_sha"]) else "off"}
    cmd_rows.append({**common, "weeks_equal": sum(x == y for x, y in zip(d["weekly_cmd_sha"], b["weekly_cmd_sha"])),
                     "first_diff_week": "" if fd_c is None else fd_c + 1, "commands_total": ncmd, "commands_total_base": ncmd_b,
                     "identical": fd_c is None and len(d["weekly_cmd_sha"]) == n and ncmd == ncmd_b})
    hash_rows.append({**common, "weeks_equal": sum(x == y for x, y in zip(d["weekly_state_hash"], b["weekly_state_hash"])),
                      "first_diff_week": "" if fd_h is None else fd_h + 1, "final_hash": d["state_hash"], "final_hash_base": b["state_hash"],
                      "identical": fd_h is None and d["state_hash"] == b["state_hash"]})
for name, rows in (("AI_COMMAND_INVARIANCE.csv", cmd_rows), ("STATE_HASH_INVARIANCE.csv", hash_rows)):
    with open(out / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
print(json.dumps({"rows": len(cmd_rows), "commands_identical": sum(r["identical"] for r in cmd_rows),
                  "hash_identical": sum(r["identical"] for r in hash_rows),
                  "weeks_compared": sum(r["weeks"] for r in cmd_rows),
                  "commands_compared": sum(r["commands_total"] for r in cmd_rows)}))
