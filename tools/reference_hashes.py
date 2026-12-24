r"""A07: reproducible reference state hashes.

Every case is one ``tools/run_headless.py`` run (the same function the CLI calls), so each line of the
output is also a plain command anyone can paste:

    .venv\Scripts\python tools/run_headless.py --scenario <file> --weeks <n> --seed <s> [--all-ai]

"AI on" means --all-ai: every country, the player included, is driven by evaluate_all_ai_countries.
"AI off" means no AI commands at all. M3 flags are the scenario's own (no --m3/--no-m3).

The hashes are the SHA-256 of SimState (compute_state_hash). They are exact only for the same code and
the same numeric environment: the JSON output records the commit, Python, NumPy, Numba and CPU so a
mismatch on another machine can be told apart from a code change.

Usage:
    .venv\Scripts\python tools/reference_hashes.py [--quick] [--json out.json] [--check [--official]]

OK = the official prefix; CANDIDATE = a reviewed-pending prefix recorded with its cause in CANDIDATES or, for the
unmerged colony rules, in COLONY_R3_CANDIDATES (the printed cause says which); MISMATCH = none of them.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

# (scenario, weeks, seed, all_ai, OFFICIAL expected hash prefix). Prefixes recorded at 80557259 and
# re-checked unchanged after the A01-A06 fixes (docs/m4_1_audit_fix_report.md); these are the values the
# Codex audits used. They are not changed by a fix: a fix that changes a hash records a CANDIDATE below
# with its cause, and the official value is replaced only after an independent review accepts it.
CASES: list[tuple[str, int, int, bool, str]] = [
    ("data/scenario_2035.json", 120, 42, True, "51225684d445"),
    ("data/scenario_2035.json", 120, 777, False, "66e219881590"),
    ("data/scenario_1957.json", 120, 1000, True, "9c5aae958877"),
    ("data/m1_scenario.json", 120, 42, False, "6d866c1541f8"),
    ("data/scenario_2035.json", 400, 42, True, "7bb739bb1697"),
    ("data/scenario_2035.json", 400, 777, False, "867ce8a137d6"),
    ("data/scenario_1957.json", 400, 1000, True, "c7d3acebdaa7"),
]

# Candidate prefixes awaiting review: case index in CASES -> (prefix, causes). The causes and the
# economic differences they make are in docs/m4_2_final_report.md.
#   M42-006: commands of one week are applied in a country-code order, not the array index (AI-on only).
#   M42-012: 1957/2035 POP building owners resolved by pop_id; the old row numbers paid dividends to
#            the wrong pops (another country's, or none when past the end of the pop list).
# Cases 1, 4 and 6 are Windows values: on Linux the same code gives 70b928fbc8ef, b56922822535 and b337d0047014, because the
# two C libraries round the cosine of some launch-window angles differently (docs/colony_longrun_rules_r3_report.md).
CANDIDATES: dict[int, tuple[str, str]] = {
    0: ("a0cffb8e300e", "M42-006 + M42-012"),
    1: ("953a3286fa8b", "M42-012"),
    2: ("69da1b5f41da", "M42-006 + M42-012"),
    4: ("2a175310145f", "M42-006 + M42-012"),
    5: ("50439d53a1f5", "M42-012"),
    6: ("5d3ea3d7a333", "M42-006 + M42-012"),
}

# A separate table, NOT accepted as a reference: what the unmerged rules of ETS-COLONY-LONGRUN-RULES-R3 give on top of the causes
# above, by operating system. 2035 only: settlers by the profession a base lacks, no wage raise in a space plant that opens
# the week short of cash, imported alloys/steel in the independence rule. The R2 code gives the same four values.
COLONY_R3 = "COLONY-LONGRUN-RULES-R3"
COLONY_R3_CANDIDATES: dict[int, dict[str, str]] = {
    0: {"Linux": "d4a840d0d0eb", "Windows": "d4a840d0d0eb"},
    1: {"Linux": "b0f383b998d9", "Windows": "b51f01d73136"},
    4: {"Linux": "cc39be1302a5", "Windows": "cc39be1302a5"},
    5: {"Linux": "eb86debb14c3", "Windows": "eb86debb14c3"},
}


def recorded_candidates(case: int) -> list[tuple[str, str]]:
    """(prefix, cause) of every candidate recorded for this case on this operating system."""
    out = [CANDIDATES[case]] if case in CANDIDATES else []
    r3 = COLONY_R3_CANDIDATES.get(case, {}).get(platform.system())
    return out + ([(r3, f"{COLONY_R3}, {platform.system()}")] if r3 else [])


def environment() -> dict:
    import numba
    import numpy

    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                                    capture_output=True, text=True, check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        sha, dirty = "unknown", True
    return {"commit": sha, "dirty": dirty, "python": platform.python_version(), "numpy": numpy.__version__,
            "numba": numba.__version__, "platform": platform.platform(), "machine": platform.machine(),
            "cpu": platform.processor(), "numba_cpu": os.environ.get("NUMBA_CPU_NAME", "")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--quick", action="store_true", help="only the 120-week cases")
    ap.add_argument("--json", type=Path, help="write the results here")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if a hash matches neither its official prefix nor a recorded candidate")
    ap.add_argument("--official", action="store_true", help="with --check: exit 1 on any official mismatch")
    args = ap.parse_args()
    from run_headless import run_headless

    env = environment()
    print(json.dumps(env, indent=1))
    rows, bad = [], 0
    for case, (scenario, weeks, seed, all_ai, want) in enumerate(CASES):
        if args.quick and weeks > 120:
            continue
        t0 = time.perf_counter()
        res = run_headless(scenario, weeks=weeks, seed=seed, enable_m3=None, all_ai=all_ai)
        h = str(res["state_hash"])
        ok = None if not want else h.startswith(want)
        recorded = recorded_candidates(case)
        cand = next((c for c in recorded if h.startswith(c[0])), recorded[0] if recorded else None)
        cand_ok = bool(cand) and h.startswith(cand[0])
        bad += ok is False and (args.official or not cand_ok)
        cmd = f"tools/run_headless.py --scenario {scenario} --weeks {weeks} --seed {seed}" + (" --all-ai" if all_ai else "")
        rows.append({"command": cmd, "hash": h, "expected_prefix": want, "match": ok,
                     "candidate_prefix": cand[0] if cand else None, "candidate_cause": cand[1] if cand else None,
                     "candidate_match": cand_ok,
                     "total_money": float(res["total_system_money"]), "seconds": round(time.perf_counter() - t0, 1)})
        flag = "-" if ok is None else ("OK" if ok else ("CANDIDATE" if cand_ok else "MISMATCH"))
        note = f"  (official {want}; candidate: {cand[1]})" if flag == "CANDIDATE" else ""
        print(f"{flag:9s} {h[:12]}  {cmd}{note}", flush=True)
    if args.json:
        args.json.write_text(json.dumps({"environment": env, "results": rows}, indent=1), encoding="utf-8")
    return 1 if (args.check and bad) else 0


if __name__ == "__main__":
    raise SystemExit(main())
