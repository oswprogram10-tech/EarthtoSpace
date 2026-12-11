"""B2-DET-01-EVIDENCE-01: run every comparison of the supplement and write a summary.

    python -I compare_all.py <rerun folder> <earlier runs folder> <out folder>

rerun folder:   run_<cond>_<variant>/ and plain_<cond>_B_cos/ from evidence_collect.py
earlier folder: run_<cond>_<variant>.json from game_impact.py (with 'digests')
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CE = HERE.parent / "compare_evidence.py"
ND = HERE / "npz_diff.py"
CONDS = ["s2035_42_on_400", "s2035_42_off_400", "s2035_777_off_400", "s1957_1000_on_400", "s1957_777_off_400",
         "s2035_1000_on_1000"]


def py(*args) -> None:
    subprocess.run([sys.executable, "-I", *map(str, args)], check=True, stdout=subprocess.DEVNULL)


def main() -> int:
    R, O, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    OUT.mkdir(parents=True, exist_ok=True)
    summary = []
    for c in CONDS:
        row = {"condition": c}
        for v in ("B_cos", "A0"):
            d = R / f"run_{c}_{v}"
            if not d.exists():
                continue
            out = OUT / f"legacy_{c}_{v}.json"
            args = ["legacy", "--old", O / f"run_{c}_{v}.json", "--new", d, "--out", out]
            if v == "B_cos":
                args += ["--plain", R / f"plain_{c}_B_cos" / "plain.json"]
            py(CE, *args)
            L = json.loads(out.read_text())
            row[f"{v}_earlier_vs_rerun"] = {
                "weeks": L["old_weeks"], "hash16_mismatch_weeks": len(L["weekly_hash16_mismatch_weeks"]),
                "array_digest_mismatches": L["array_digest_mismatch_count"],
                "ai_fingerprint_mismatch_weeks": len(L["ai_fingerprint_mismatch_weeks"]),
                "money_mismatch_weeks": len(L["money_mismatch_weeks"]), "final_equal": L["final_equal"],
                "contract_failures": len(L["new_contract_failures"]),
                "pre_step_1_equals_initial": L["new_pre_step_1_hash_equals_initial"],
                "plain_equals_instrumented": L.get("plain_equals_instrumented")}
            run = json.loads((d / "run.json").read_text())
            row[f"{v}_initial_hash"] = run["initial_state_hash"]
            row[f"{v}_final_hash"] = run["final_state_hash"]
            row[f"{v}_smoke_failures"] = run["smoke_failures"]
        a0 = R / f"run_{c}_A0"
        if a0.exists():
            out = OUT / f"pair_{c}_B_cos_vs_A0.json"
            py(CE, "pair", "--a", R / f"run_{c}_B_cos", "--b", a0, "--out", out)
            P = json.loads(out.read_text())
            row["B_cos_vs_A0"] = {k: P[k] for k in ("weeks_with_different_state_hash", "different_hash_intervals",
                                                     "first_divergence_week", "components_differing_at_first_divergence",
                                                     "arrays_differing_at_first_divergence", "components_ever_differing_weeks",
                                                     "arrays_ever_differing_weeks", "weeks_with_different_ai_commands",
                                                     "ledger_columns_ever_differing_weeks", "final_equal")}
            for iv in P["different_hash_intervals"]:
                for w in iv:
                    nb, na = R / f"run_{c}_B_cos" / "npz" / f"week_{w:04d}.npz", a0 / "npz" / f"week_{w:04d}.npz"
                    if nb.exists() and na.exists():
                        py(ND, nb, na, OUT / f"npzdiff_{c}_week{w:04d}_B_cos_vs_A0.json")
        else:
            row["B_cos_vs_A0"] = "A0 not re-run (earlier runs: no difference in any week)"
        summary.append(row)
    (OUT / "SUMMARY.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary)[:1500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
