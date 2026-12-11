"""B2-DET-02: compare the verification matrix outputs (run_matrix.py) and write the regression tables.

    python -I tools/b2_det02/compare.py --matrix DIR --ev01 DIR --out DIR

Comparisons (each weekly row, every week 0..N):
  A  a0reg_det02 vs a0reg_main      LEGACY_A0 on this branch vs the product (main) code: state hash, AI commands,
                                    goods / money / population totals, RNG, ledger rows, population by region
  B  full_a0 vs EVIDENCE-01 A0      this branch's A0 vs the earlier A0 evidence run (hash + every component)
  C  full_bcos vs EVIDENCE-01 B_cos this branch's product B_cos (untagged hash) vs the experiment branch's B_cos
                                    (state hash + every component except the contract tag)
  D  repeat_bcos vs full_bcos       same B_cos condition run twice (repeatability)
  E  bcos24 vs a0reg_det02          where B_cos leaves A0 (first differing week), and B_cos sanity: money is the
                                    ledger total every week, no non-finite totals, per-region population vs A0
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path


def weekly(p: Path) -> list[dict]:
    with open(p / "weekly.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def gz_rows(p: Path, name: str) -> list[list[str]]:
    f = p / name
    if not f.exists():
        return []
    with gzip.open(f, "rt", encoding="utf-8", newline="") as fh:
        return list(csv.reader(fh))


def gz_sha(p: Path, name: str) -> str:
    f = p / name
    if not f.exists():
        return ""
    with gzip.open(f, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def first_diff(a: list, b: list, key) -> int | None:
    for i, (x, y) in enumerate(zip(a, b)):
        if key(x) != key(y):
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


def cmp_weekly(a: list[dict], b: list[dict], cols: list[str], hash_a: str = "state_hash", hash_b: str = "state_hash") -> dict:
    out = {"weeks_a": len(a), "weeks_b": len(b), "hash_first_diff_week": first_diff(a, b, lambda r: None) if False else None}
    fd = first_diff(a, b, lambda r: r.get(hash_a))
    fd_b = None
    for i, (x, y) in enumerate(zip(a, b)):
        if x[hash_a] != y[hash_b]:
            fd_b = i
            break
    out["hash_first_diff_week"] = fd_b if (fd_b is not None or len(a) != len(b)) else None
    for c in cols:
        d = None
        for i, (x, y) in enumerate(zip(a, b)):
            if x.get(c) != y.get(c):
                d = i
                break
        out[f"{c}_first_diff_week"] = d
    out["identical"] = len(a) == len(b) and out["hash_first_diff_week"] is None and all(out[f"{c}_first_diff_week"] is None for c in cols)
    return out


def cmp_components(pa: Path, pb: Path, skip=("numeric_contract.tag", "numeric_contract")) -> dict:
    A, B = gz_rows(pa, "component_sha256.csv.gz"), gz_rows(pb, "component_sha256.csv.gz")
    if not A or not B:
        return {"components_compared": 0, "note": "component file missing"}
    ha, hb = A[0], B[0]
    common = [c for c in ha if c in hb and c not in skip and c != "week"]
    ia, ib = {c: ha.index(c) for c in common}, {c: hb.index(c) for c in common}
    diffs = {}
    for ra, rb in zip(A[1:], B[1:]):
        for c in common:
            if ra[ia[c]] != rb[ib[c]] and c not in diffs:
                diffs[c] = int(ra[0])
    return {"components_compared": len(common), "rows": min(len(A), len(B)) - 1, "components_differing": len(diffs),
            "first_component_diff": (min(diffs.items(), key=lambda kv: kv[1]) if diffs else None),
            "only_in_a": [c for c in ha if c not in hb and c not in skip], "only_in_b": [c for c in hb if c not in ha and c not in skip]}


def cmp_arrays(pa: Path, pb: Path) -> dict:
    A, B = gz_rows(pa, "array_sha256.csv.gz"), gz_rows(pb, "array_sha256.csv.gz")
    if not A or not B:
        return {"arrays_compared": 0}
    ha, hb = A[0], B[0]
    common = [c for c in ha if c in hb and c != "week" and not c.startswith("numeric_contract")]
    ia, ib = {c: ha.index(c) for c in common}, {c: hb.index(c) for c in common}
    nd = sum(1 for ra, rb in zip(A[1:], B[1:]) for c in common if ra[ia[c]] != rb[ib[c]])
    return {"arrays_compared": len(common), "array_cells_differing": nd}


def ai_sha(p: Path) -> str:
    return gz_sha(p, "ai_commands.jsonl.gz")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--matrix", type=Path, required=True)
    ap.add_argument("--ev01", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    m, ev, out = a.matrix, a.ev01, a.out
    out.mkdir(parents=True, exist_ok=True)
    cols = ["ai_n", "ai_sha256", "goods_sha256", "money_total", "pop_total", "rng_state", "escrow_next_cargo_id", "era", "meta_blob_sha256"]
    rows = []
    summary = {}

    def conds(group):
        if not (m / group).is_dir():
            return []
        return sorted(d.name for d in (m / group).iterdir() if d.is_dir() and (d / "run.json").exists())

    # A
    ok_a = 0
    for c in conds("a0reg_main"):
        pa, pb = m / "a0reg_main" / c, m / "a0reg_det02" / c
        if not (pb / "run.json").exists():
            continue
        r = cmp_weekly(weekly(pa), weekly(pb), cols)
        r.update(ledger_equal=gz_sha(pa, "ledger.csv.gz") == gz_sha(pb, "ledger.csv.gz"),
                 pop_by_region_equal=gz_sha(pa, "pop_by_region.csv.gz") == gz_sha(pb, "pop_by_region.csv.gz"),
                 ai_commands_equal=ai_sha(pa) == ai_sha(pb),
                 code_a=json.loads((pa / "run.json").read_text())["code_commit"][:7], code_b=json.loads((pb / "run.json").read_text())["code_commit"][:7])
        r["identical"] = r["identical"] and r["ledger_equal"] and r["pop_by_region_equal"] and r["ai_commands_equal"]
        ok_a += r["identical"]
        rows.append({"comparison": "A a0_det02_vs_a0_main", "condition": c, **r})
    summary["A_a0_det02_vs_main"] = f"{ok_a}/{len(conds('a0reg_main'))} identical"

    # B and C
    for tag, group, evp, hb in (("B a0_det02_vs_ev01_A0", "full_a0", "run_{c}_A0", "state_hash"),
                                ("C bcos_product_vs_ev01_bcos", "full_bcos", "run_{c}_B_cos", "state_hash")):
        ok = n = 0
        for c in conds(group):
            pe = ev / evp.format(c=c)
            if not pe.exists():
                rows.append({"comparison": tag, "condition": c, "note": "no EVIDENCE-01 run for this condition (new full run)"})
                continue
            n += 1
            wa, wb = weekly(m / group / c), weekly(pe)
            ha = "state_hash_untagged" if group == "full_bcos" else "state_hash"
            r = cmp_weekly(wa, wb, cols, hash_a=ha, hash_b=hb)
            r.update(cmp_components(m / group / c, pe))
            r.update(cmp_arrays(m / group / c, pe))
            r["ledger_equal"] = gz_sha(m / group / c, "ledger.csv.gz") == gz_sha(pe, "ledger.csv.gz")
            r["ai_commands_equal"] = ai_sha(m / group / c) == ai_sha(pe)
            r["identical"] = (r["identical"] and r.get("components_differing", 1) == 0 and r.get("array_cells_differing", 0) == 0
                              and r["ledger_equal"] and r["ai_commands_equal"])
            ok += r["identical"]
            rows.append({"comparison": tag, "condition": c, **r})
        summary[tag] = f"{ok}/{n} identical"

    # D
    ok = 0
    for c in conds("repeat_bcos"):
        pa, pb = m / "repeat_bcos" / c, m / "full_bcos" / c
        r = cmp_weekly(weekly(pa), weekly(pb), cols)
        r.update(cmp_components(pa, pb, skip=()))
        r["ledger_equal"] = gz_sha(pa, "ledger.csv.gz") == gz_sha(pb, "ledger.csv.gz")
        r["ai_commands_equal"] = ai_sha(pa) == ai_sha(pb)
        r["identical"] = r["identical"] and r.get("components_differing", 1) == 0 and r["ledger_equal"] and r["ai_commands_equal"]
        ok += r["identical"]
        rows.append({"comparison": "D bcos_repeat", "condition": c, **r})
    summary["D_bcos_repeat"] = f"{ok}/{len(conds('repeat_bcos'))} identical"

    # E
    div = []
    for c in conds("bcos24"):
        pb, pa = m / "bcos24" / c, m / "a0reg_det02" / c
        wb, wa = weekly(pb), weekly(pa)
        fd = None
        for i, (x, y) in enumerate(zip(wb, wa)):
            if x["state_hash_untagged"] != y["state_hash"]:
                fd = i
                break
        tag_ok = all(x["state_hash"] != x["state_hash_untagged"] and x["numeric_contract"] == "1" for x in wb)
        fin = all(math.isfinite(float(x["money_total"])) and math.isfinite(float(x["pop_total"])) for x in wb)
        L = gz_rows(pb, "ledger.csv.gz")
        h = L[0]
        it, parts = h.index("money.total_system_money"), [i for i, k in enumerate(h) if k.startswith("money.") and k != "money.total_system_money"]
        ledger_ok = all(abs(sum(float(r[i]) for i in parts) - float(r[it])) <= 1e-6 * max(1.0, abs(float(r[it]))) for r in L[1:])
        money_matches_weekly = all(abs(float(r[it]) - float(w["money_total"])) <= 1e-6 * max(1.0, abs(float(w["money_total"]))) for r, w in zip(L[1:], wb))
        PB, PA = gz_rows(pb, "pop_by_region.csv.gz"), gz_rows(pa, "pop_by_region.csv.gz")
        start, end_b, end_a = [float(v) for v in PB[1][1:]], [float(v) for v in PB[-1][1:]], [float(v) for v in PA[-1][1:]]
        # region "failed" = fell below half its start (CLAUDE.md: survival is not >= 1 person)
        fail_b = [i for i, (s, e) in enumerate(zip(start, end_b)) if s > 0 and e < 0.5 * s]
        fail_a = [i for i, (s, e) in enumerate(zip(start, end_a)) if s > 0 and e < 0.5 * s]
        rel = [abs(eb - ea) / ea for eb, ea in zip(end_b, end_a) if ea > 0]
        run = json.loads((pb / "run.json").read_text())
        rec = {"comparison": "E bcos_vs_a0_same_branch", "condition": c, "weeks_a": len(wb), "first_divergence_week": fd,
               "contract_tag_every_week": tag_ok, "totals_finite": fin, "ledger_parts_sum_to_total": ledger_ok,
               "ledger_total_equals_weekly_money": money_matches_weekly, "smoke_failures": len(run.get("smoke_failures", [])),
               "contract_failures": len(run.get("contract_failures", [])),
               "regions_below_half_start_bcos": len(fail_b), "regions_below_half_start_a0": len(fail_a),
               "regions_failed_only_in_bcos": len(set(fail_b) - set(fail_a)),
               "final_region_pop_max_rel_diff_vs_a0": max(rel) if rel else 0.0,
               "final_pop_total_bcos": float(wb[-1]["pop_total"]), "final_pop_total_a0": float(wa[-1]["pop_total"])}
        rec["identical"] = fd is None
        rows.append(rec)
        div.append(rec)
    summary["E_bcos24"] = {"conditions": len(div), "never_diverged": [r["condition"] for r in div if r["first_divergence_week"] is None],
                           "all_tagged": all(r["contract_tag_every_week"] for r in div), "all_finite": all(r["totals_finite"] for r in div),
                           "all_ledgers_close": all(r["ledger_parts_sum_to_total"] and r["ledger_total_equals_weekly_money"] for r in div),
                           "smoke_or_contract_failures": sum(r["smoke_failures"] + r["contract_failures"] for r in div),
                           "regions_failed_only_in_bcos": sum(r["regions_failed_only_in_bcos"] for r in div)}

    if not rows:
        print("nothing to compare")
        return 1
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(out / "REGRESSION_MATRIX.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, tuple, dict)) else v) for k, v in r.items()})
    (out / "compare_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
