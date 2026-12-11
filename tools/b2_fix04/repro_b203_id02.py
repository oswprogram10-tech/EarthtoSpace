"""B2-FIX-04 B203-ID02: Codex's M1 verification-tool counterexample, re-run on the tree this script sits in.

Synthetic M1 scenario (Codex scripts/external_id_consumer_exception.py): pop ids 900+i, the first two pops share
external id 42, their initial SoL is 5 and 10, every building is owned by the country SOL (so no
{"pop_id": ...} owner needs a unique id). It reports, from this run:

- the drift an external-id-keyed dict computes at week 0 (nothing has happened yet; the true drift is 0);
- what build/m1_app.run_m1_headless_verification reports (drift, PASS/FAIL);
- an independent per-UID drift after 100 weeks, computed here with NumPy (sorted by pop_uid), not with the tool's
  code.

    python tools/b2_fix04/repro_b203_id02.py [--json OUT]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from build.m1_app import run_m1_headless_verification  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402


def make_fixture(path: Path) -> Path:
    raw = json.loads((ROOT / "data" / "m1_scenario.json").read_text(encoding="utf-8"))
    pops = [p for reg in raw["regions"] for p in reg.get("pops", [])]
    for i, p in enumerate(pops):
        p["id"] = 900 + i
    pops[0]["id"] = pops[1]["id"] = 42
    pops[0]["sol"], pops[1]["sol"] = 5.0, 10.0
    for reg in raw["regions"]:
        for b in reg.get("buildings", []):
            b["owner"] = {"type": "COUNTRY", "country": "SOL"}
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


def independent_uid_drift(uid0, sol0, uid1, sol1) -> tuple[float, int, list[int], list[int]]:
    """max |sol1 - sol0| / sol0 over UIDs present at both times; also (compared, new, retired)."""
    uid0, sol0, uid1, sol1 = (np.asarray(x) for x in (uid0, sol0, uid1, sol1))
    o0, o1 = np.argsort(uid0, kind="stable"), np.argsort(uid1, kind="stable")
    u0, s0, u1, s1 = uid0[o0], sol0[o0].astype(np.float64), uid1[o1], sol1[o1].astype(np.float64)
    both, i0, i1 = np.intersect1d(u0, u1, assume_unique=True, return_indices=True)
    drift = np.abs(s1[i1] - s0[i0]) / s0[i0]
    return (float(drift.max()) if drift.size else 0.0, int(both.size),
            np.setdiff1d(u1, u0).tolist(), np.setdiff1d(u0, u1).tolist())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as d:
        f = make_fixture(Path(d) / "m1-duplicate-id-sol.json")
        core = SimulationCore.load_scenario(f, seed=42)
        st = core.state
        uid0, sol0 = st.pop_uid.copy(), st.pop_sol.copy()
        by_id = {int(i): float(s) for i, s in zip(st.pop_id, st.pop_sol)}  # what an id-keyed dict keeps
        week0_id_keyed = max(abs(float(s) - by_id[int(i)]) / by_id[int(i)] for i, s in zip(st.pop_id, st.pop_sol))
        res = run_m1_headless_verification(f)
        for _ in range(100):
            core.step_week()
        ind, compared, new, retired = independent_uid_drift(uid0, sol0, st.pop_uid, st.pop_sol)
    out = {
        "tree": str(ROOT),
        "pop_ids": st.pop_id.tolist(),
        "initial_sol_by_uid": {int(u): float(s) for u, s in zip(uid0, sol0)},
        "week0_id_keyed_drift": week0_id_keyed,
        "week0_true_drift": 0.0,
        "tool_max_sol_drift": res.max_sol_drift,
        "tool_passed": res.passed,
        "tool_summary": res.summary,
        "independent_uid_drift_week100": ind,
        "independent_compared_uids": compared,
        "independent_new_uids": new,
        "independent_retired_uids": retired,
        "tool_equals_independent": abs(res.max_sol_drift - ind) < 1e-12,
        "independent_fails_15pct": ind > 0.15,
    }
    text = json.dumps(out, indent=1, ensure_ascii=False)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
