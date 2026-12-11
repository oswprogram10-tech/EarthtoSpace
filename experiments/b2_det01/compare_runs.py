"""B2-DET-01: compare game_impact.py run outputs of a variant against A0 (first divergence, arrays, money, AI).

    python -I experiments/b2_det01/compare_runs.py --a0 A0.json --variant V.json [...] --out OUT.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def compare(a0: dict, v: dict) -> dict:
    wa, wv = a0["weekly"], v["weekly"]
    n = min(len(wa), len(wv))
    first = next((i for i in range(n) if wa[i]["hash"] != wv[i]["hash"]), None)
    out = {"variant": v["variant"], "scenario": v["scenario"], "seed": v["seed"], "all_ai": v["all_ai"], "weeks": n,
           "final_hash_A0": a0["result"]["state_hash"][:16], "final_hash_variant": v["result"]["state_hash"][:16],
           "smoke_failures_A0": a0["smoke_failures"], "smoke_failures_variant": v["smoke_failures"],
           "first_divergence_week": None if first is None else wa[first]["week"], "weeks_with_different_hash": sum(wa[i]["hash"] != wv[i]["hash"] for i in range(n))}
    if first is not None:
        da, dv = wa[first]["digests"], wv[first]["digests"]
        out["arrays_differing_at_first_divergence"] = sorted(k for k in da if da.get(k) != dv.get(k))
        later = set()
        for i in range(first, n):
            later |= {k for k in wa[i]["digests"] if wa[i]["digests"][k] != wv[i]["digests"].get(k)}
        out["arrays_ever_differing"] = sorted(later)
        ai_first = next((i for i in range(n) if wa[i]["ai"] != wv[i]["ai"]), None)
        out["first_ai_command_difference_week"] = None if ai_first is None else wa[ai_first]["week"]
        out["weeks_with_different_ai_commands"] = sum(wa[i]["ai"] != wv[i]["ai"] for i in range(n))
    m0 = a0["result"]["total_system_money_start"]
    out["money_start"] = m0
    out["money_end_A0"] = a0["result"]["total_system_money"]
    out["money_end_variant"] = v["result"]["total_system_money"]
    out["max_rel_money_gap_vs_A0"] = max(abs(wa[i]["money"] - wv[i]["money"]) / max(1.0, abs(wa[i]["money"])) for i in range(n))
    # closed accounting inside the variant itself: without AI the money total must stay at its start value
    if not v["all_ai"]:
        out["variant_max_rel_money_drift_from_start_no_ai"] = max(abs(w["money"] - m0) / max(1.0, abs(m0)) for w in wv)
    out["space_pop_end_A0"] = a0["result"].get("space_pop_end")
    out["space_pop_end_variant"] = v["result"].get("space_pop_end")
    out["colonies_A0"] = a0["result"].get("space_colonies")
    out["colonies_variant"] = v["result"].get("space_colonies")
    ta = sorted(w["tick_ms"] for w in wa)
    tv = sorted(w["tick_ms"] for w in wv)
    out["tick_ms_median_A0_variant"] = [ta[len(ta) // 2], tv[len(tv) // 2]]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a0", type=Path, required=True)
    ap.add_argument("--variant", type=Path, nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a0 = json.loads(a.a0.read_text(encoding="utf-8"))
    res = [compare(a0, json.loads(p.read_text(encoding="utf-8"))) for p in a.variant]
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    for r in res:
        print({k: r[k] for k in ("variant", "scenario", "seed", "all_ai", "final_hash_A0", "final_hash_variant", "first_divergence_week",
                                 "weeks_with_different_hash", "smoke_failures_variant")}, r.get("arrays_differing_at_first_divergence"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
