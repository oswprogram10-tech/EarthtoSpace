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
    .venv\Scripts\python tools/reference_hashes.py [--quick] [--json out.json] [--check]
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

# (scenario, weeks, seed, all_ai, expected hash prefix). Prefixes recorded at 80557259 and re-checked
# unchanged after the A01-A06 fixes; see docs/m4_1_audit_fix_report.md. The four all-AI prefixes were
# re-recorded at M42-006 (commands applied in a country-code order, not the array index; the AI-off
# ones are unchanged); see docs/m4_2_fix_report.md.
CASES: list[tuple[str, int, int, bool, str]] = [
    ("data/scenario_2035.json", 120, 42, True, "0f0e5cdcbeea"),
    ("data/scenario_2035.json", 120, 777, False, "66e219881590"),
    ("data/scenario_1957.json", 120, 1000, True, "a81140609ab7"),
    ("data/m1_scenario.json", 120, 42, False, "6d866c1541f8"),
    ("data/scenario_2035.json", 400, 42, True, "8fab0b4c1813"),
    ("data/scenario_2035.json", 400, 777, False, "867ce8a137d6"),
    ("data/scenario_1957.json", 400, 1000, True, "4fff2069cc31"),
]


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
    ap.add_argument("--check", action="store_true", help="exit 1 if a recorded prefix does not match")
    args = ap.parse_args()
    from run_headless import run_headless

    env = environment()
    print(json.dumps(env, indent=1))
    rows, bad = [], 0
    for scenario, weeks, seed, all_ai, want in CASES:
        if args.quick and weeks > 120:
            continue
        t0 = time.perf_counter()
        res = run_headless(scenario, weeks=weeks, seed=seed, enable_m3=None, all_ai=all_ai)
        h = str(res["state_hash"])
        ok = None if not want else h.startswith(want)
        bad += ok is False
        cmd = f"tools/run_headless.py --scenario {scenario} --weeks {weeks} --seed {seed}" + (" --all-ai" if all_ai else "")
        rows.append({"command": cmd, "hash": h, "expected_prefix": want, "match": ok,
                     "total_money": float(res["total_system_money"]), "seconds": round(time.perf_counter() - t0, 1)})
        flag = "-" if ok is None else ("OK" if ok else "MISMATCH")
        print(f"{flag:8s} {h[:12]}  {cmd}", flush=True)
    if args.json:
        args.json.write_text(json.dumps({"environment": env, "results": rows}, indent=1), encoding="utf-8")
    return 1 if (args.check and bad) else 0


if __name__ == "__main__":
    raise SystemExit(main())
