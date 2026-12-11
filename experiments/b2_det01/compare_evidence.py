"""B2-DET-01-EVIDENCE-01: compare evidence directories written by evidence_collect.py.

  pair    two evidence directories (e.g. Windows B_cos vs Linux B_cos, or B_cos vs A0 on one machine):
          weekly full hashes, hash components, all-array hashes, AI commands, ledger; first difference and intervals
  legacy  an earlier game_impact.py run JSON vs a new evidence directory of the same condition:
          16-hex weekly hash, sha1[:12] array digests, AI fingerprint, money, final hash; plus the plain
          (uninstrumented) final hash when --plain is given

    python -I experiments/b2_det01/compare_evidence.py pair --a DIR_A --b DIR_B --out cmp.json
    python -I experiments/b2_det01/compare_evidence.py legacy --old run_X_B_cos.json --new DIR --plain DIR_PLAIN/plain.json --out cmp.json
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from pathlib import Path


def _csv(p: Path) -> list[dict]:
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _intervals(weeks: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for w in weeks:
        if out and w == out[-1][1] + 1:
            out[-1][1] = w
        else:
            out.append([w, w])
    return out


def _by_week(rows):
    return {int(r["week"]): r for r in rows}


def _diff_cols(ra: dict, rb: dict) -> list[str]:
    keys = sorted((set(ra) | set(rb)) - {"week"})
    return [k for k in keys if ra.get(k, "") != rb.get(k, "")]


def _ai(p: Path) -> dict[int, dict]:
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return {int(d["week"]): d for d in (json.loads(x) for x in f if x.strip())}


def cmd_pair(a) -> dict:
    A, B = Path(a.a), Path(a.b)
    wa, wb = _by_week(_csv(A / "weekly.csv")), _by_week(_csv(B / "weekly.csv"))
    weeks = sorted(set(wa) & set(wb))
    diff_w = [w for w in weeks if wa[w]["state_hash"] != wb[w]["state_hash"]]
    ca, cb = _by_week(_csv(A / "component_sha256.csv.gz")), _by_week(_csv(B / "component_sha256.csv.gz"))
    aa, ab = _by_week(_csv(A / "array_sha256.csv.gz")), _by_week(_csv(B / "array_sha256.csv.gz"))
    comp_ever: dict[str, int] = {}
    arr_ever: dict[str, int] = {}
    for w in weeks:
        for k in _diff_cols(ca[w], cb[w]):
            comp_ever[k] = comp_ever.get(k, 0) + 1
        for k in _diff_cols(aa[w], ab[w]):
            arr_ever[k] = arr_ever.get(k, 0) + 1
    first = diff_w[0] if diff_w else None
    ai_a, ai_b = _ai(A / "ai_commands.jsonl.gz"), _ai(B / "ai_commands.jsonl.gz")
    ai_diff = [w for w in sorted(set(ai_a) | set(ai_b)) if ai_a.get(w, {}).get("sha256") != ai_b.get(w, {}).get("sha256")]
    la, lb = _by_week(_csv(A / "ledger.csv.gz")), _by_week(_csv(B / "ledger.csv.gz"))
    led_ever: dict[str, int] = {}
    for w in weeks:
        for k in _diff_cols(la[w], lb[w]):
            led_ever[k] = led_ever.get(k, 0) + 1
    contract = {k: [w for w in weeks if d[w]["contract_ok"] != "True"] for k, d in (("a", wa), ("b", wb))}
    ra, rb = json.loads((A / "run.json").read_text()), json.loads((B / "run.json").read_text())
    return {"a": str(A.name), "b": str(B.name), "weeks_compared": len(weeks), "week_range": [weeks[0], weeks[-1]],
            "initial_equal": wa[weeks[0]]["state_hash"] == wb[weeks[0]]["state_hash"],
            "final_hash_a": ra["final_state_hash"], "final_hash_b": rb["final_state_hash"],
            "final_equal": ra["final_state_hash"] == rb["final_state_hash"],
            "weeks_with_different_state_hash": len(diff_w), "different_hash_intervals": _intervals(diff_w),
            "first_divergence_week": first,
            "components_differing_at_first_divergence": _diff_cols(ca[first], cb[first]) if first is not None else [],
            "arrays_differing_at_first_divergence": _diff_cols(aa[first], ab[first]) if first is not None else [],
            "components_ever_differing_weeks": comp_ever, "arrays_ever_differing_weeks": arr_ever,
            "weeks_with_different_ai_commands": len(ai_diff), "first_ai_difference_week": ai_diff[0] if ai_diff else None,
            "ledger_columns_ever_differing_weeks": led_ever, "contract_failures": contract,
            "smoke_failures_a": ra["smoke_failures"], "smoke_failures_b": rb["smoke_failures"]}


def cmd_legacy(a) -> dict:
    old = json.loads(Path(a.old).read_text(encoding="utf-8"))
    N = Path(a.new)
    run = json.loads((N / "run.json").read_text())
    nw = _by_week(_csv(N / "weekly.csv"))
    nl = _by_week(_csv(N / "legacy_digest_sha1_12.csv.gz"))
    hash_diff, money_diff, ai_diff, dig_diff, dig_missing = [], [], [], [], set()
    for r in old["weekly"]:
        w = int(r["week"])
        n = nw.get(w)
        if n is None:
            hash_diff.append(w)
            continue
        if n["state_hash"][:16] != r["hash"]:
            hash_diff.append(w)
        if repr(float(r["money"])) != n["money_total"]:
            money_diff.append(w)
        if r.get("ai", "") != n["ai_legacy_fp"]:
            ai_diff.append(w)
        if "digests" in r:
            for k, v in r["digests"].items():
                nv = nl[w].get(k)
                if nv is None:
                    dig_missing.add(k)
                elif nv != v:
                    dig_diff.append([w, k])
    out = {"old_file": Path(a.old).name, "new_dir": N.name, "old_weeks": len(old["weekly"]),
           "old_has_array_digests": "digests" in old["weekly"][0],
           "weekly_hash16_mismatch_weeks": hash_diff, "money_mismatch_weeks": money_diff,
           "ai_fingerprint_mismatch_weeks": ai_diff, "array_digest_mismatches": dig_diff[:50],
           "array_digest_mismatch_count": len(dig_diff), "old_digest_arrays_missing_in_new": sorted(dig_missing),
           "old_final_hash": old["result"]["state_hash"], "new_final_hash": run["final_state_hash"],
           "final_equal": old["result"]["state_hash"] == run["final_state_hash"],
           "old_smoke_failures": old["smoke_failures"], "new_smoke_failures": run["smoke_failures"],
           "new_contract_failures": run["contract_failures"],
           "new_pre_step_1_hash_equals_initial": run["pre_step_1_hash_equals_initial"]}
    if a.plain:
        pl = json.loads(Path(a.plain).read_text())
        out["plain_final_hash"] = pl["final_state_hash"]
        out["plain_equals_instrumented"] = pl["final_state_hash"] == run["final_state_hash"]
        out["plain_smoke_failures"] = pl["smoke_failures"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["pair", "legacy"])
    ap.add_argument("--a")
    ap.add_argument("--b")
    ap.add_argument("--old")
    ap.add_argument("--new")
    ap.add_argument("--plain")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    res = cmd_pair(a) if a.mode == "pair" else cmd_legacy(a)
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res)[:800])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
