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

OK = the official prefix; CANDIDATE = a reviewed-pending prefix recorded with its cause in CANDIDATES;
MISMATCH = neither.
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
#   BENNU-R1: the people left over by the proportional hiring share go to the building with the largest open share
#            of its jobs, not the first in index order (docs/bennu_long_staffing_r1_report.md). Recorded on Linux and
#            only where the code before it still gave the recorded value there: case 0 (was a0cffb8e300e), 3 (was the
#            official value) and 5 (was 50439d53a1f5). Cases 1 and 4 change too, but Linux did not reproduce their
#            values before the change either: they still show the pre-BENNU-R1 prefix and need a Windows run.
CANDIDATES: dict[int, tuple[str, str]] = {
    0: ("f62df0d5d670", "M42-006 + M42-012 + BENNU-R1"),
    1: ("953a3286fa8b", "M42-012"),
    2: ("69da1b5f41da", "M42-006 + M42-012"),
    3: ("52f76cfdfe15", "BENNU-R1"),
    4: ("2a175310145f", "M42-006 + M42-012"),
    5: ("526795b02be0", "M42-012 + BENNU-R1"),
    6: ("5d3ea3d7a333", "M42-006 + M42-012"),
}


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
        cand = CANDIDATES.get(case)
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
