"""B2-DET-02: DETERMINISTIC_B_COS candidate hashes, kept apart from tools/reference_hashes.py (official / CANDIDATE
values are NOT changed). For each reference case: the A0 hash (must equal the existing official/CANDIDATE value)
and the B_cos hash (tagged = with the contract tag, untagged = SimState arrays only). Also the week-1000 hashes of
the 24-condition matrix and the FULL6 runs, from the run_matrix.py outputs.

    python -I tools/b2_det02/candidate_hashes.py --matrix DIR --out CANDIDATE_HASHES.json
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import numba  # noqa: E402
import numpy as np  # noqa: E402

from reference_hashes import CANDIDATES, CASES  # noqa: E402
from run_headless import run_headless  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--matrix", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    from game.core.engine import SimulationCore  # noqa: F401
    ref = []
    for case, (scenario, weeks, seed, all_ai, want) in enumerate(CASES):
        r0 = run_headless(scenario, weeks=weeks, seed=seed, enable_m3=None, all_ai=all_ai)
        r1 = run_headless(scenario, weeks=weeks, seed=seed, enable_m3=None, all_ai=all_ai, numeric_contract="DETERMINISTIC_B_COS")
        cand = CANDIDATES.get(case)
        h0 = str(r0["state_hash"])
        ref.append({"command": f"tools/run_headless.py --scenario {scenario} --weeks {weeks} --seed {seed}" + (" --all-ai" if all_ai else ""),
                    "b_cos_option": "--numeric-contract DETERMINISTIC_B_COS",
                    "official_prefix": want, "existing_candidate_prefix": cand[0] if cand else None,
                    "a0_hash": h0, "a0_matches_official_or_existing_candidate": h0.startswith(want) or bool(cand and h0.startswith(cand[0])),
                    "b_cos_hash_tagged": str(r1["state_hash"]),
                    "b_cos_total_money": float(r1["total_system_money"]), "a0_total_money": float(r0["total_system_money"])})
        print(ref[-1]["command"], h0[:12], str(r1["state_hash"])[:12], flush=True)
    mat = {}
    for group in ("bcos24", "full_bcos"):
        for d in sorted((a.matrix / group).iterdir()):
            if not (d / "weekly.csv").exists():
                continue
            with open(d / "weekly.csv", newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            last = rows[-1]
            mat[f"{group}/{d.name}"] = {"weeks": int(last["week"]), "state_hash_tagged": last["state_hash"],
                                        "state_hash_untagged": last["state_hash_untagged"]}
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = {"status": "CANDIDATE ONLY - not official, not a default, not used by tools/reference_hashes.py --check",
           "numeric_contract": "DETERMINISTIC_B_COS", "code_commit": commit,
           "environment": {"python": sys.version.split()[0], "numpy": np.__version__, "numba": numba.__version__,
                           "platform": platform.platform(), "machine": platform.machine()},
           "note": "B_cos values are expected to be platform independent (det_cos, no libm); Linux confirmation is NOT_TESTED here (Codex request).",
           "reference_cases": ref, "matrix_week_final": mat}
    a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({"reference_cases": len(ref), "a0_all_match": all(r["a0_matches_official_or_existing_candidate"] for r in ref),
                      "matrix_entries": len(mat)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
