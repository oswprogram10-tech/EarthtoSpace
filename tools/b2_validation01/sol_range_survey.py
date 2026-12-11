"""B2-VALIDATION-01: survey of the values pop_sol actually takes (state contract), per scenario, AI on / off.

Records, at load and every week, the minimum / maximum pop_sol, whether any value is non-finite or <= 0, and
the same over pops of size 0, plus the scenario JSON 'sol' values. Read-only on the game.

    python -I tools/b2_validation01/sol_range_survey.py --weeks 400 --out OUT.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.core.engine import SimulationCore  # noqa: E402

SCEN = ["m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035"]


def json_sols(path: Path) -> list[float]:
    out: list[float] = []

    def walk(x):
        if isinstance(x, dict):
            if "sol" in x and isinstance(x["sol"], (int, float)) and not isinstance(x["sol"], bool):
                out.append(float(x["sol"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(json.loads(path.read_text(encoding="utf-8")))
    return out


def stats(st) -> dict:
    s = np.asarray(st.pop_sol, dtype=np.float64)
    z = np.asarray(st.pop_size) == 0
    return {"n": int(s.size), "min": float(s.min()) if s.size else None, "max": float(s.max()) if s.size else None,
            "nonfinite": int((~np.isfinite(s)).sum()), "le_zero": int((s <= 0).sum()),
            "zero_size_pops": int(z.sum()), "min_over_zero_size": float(s[z].min()) if z.any() else None,
            "dtype": str(st.pop_sol.dtype), "uid_len_equal": int(st.pop_uid.shape[0]) == int(s.size)}


def run(name: str, ai: bool, weeks: int, seed: int) -> dict:
    core = SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=seed)
    st = core.state
    first = stats(st)
    agg = dict(first)
    for _ in range(weeks):
        if ai:
            from game.ai.controller import evaluate_all_ai_countries
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        core.step_week()
        w = stats(st)
        agg["min"] = min(agg["min"], w["min"])
        agg["max"] = max(agg["max"], w["max"])
        agg["nonfinite"] += w["nonfinite"]
        agg["le_zero"] += w["le_zero"]
        agg["zero_size_pops"] = max(agg["zero_size_pops"], w["zero_size_pops"])
        if w["min_over_zero_size"] is not None:
            agg["min_over_zero_size"] = min(x for x in (agg["min_over_zero_size"], w["min_over_zero_size"]) if x is not None)
        agg["uid_len_equal"] = agg["uid_len_equal"] and w["uid_len_equal"]
    return {"scenario": name, "ai": ai, "seed": seed, "weeks": weeks, "at_load": first, "over_run": agg,
            "pop_model_version": int(st.pop_model_version)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    res = {"json_sol_values": {}, "runs": []}
    for n in SCEN:
        v = json_sols(ROOT / "data" / f"{n}.json")
        res["json_sol_values"][n] = {"count": len(v), "min": min(v) if v else None, "max": max(v) if v else None}
    for n in SCEN:
        for ai in (False, True):
            r = run(n, ai, a.weeks, a.seed)
            res["runs"].append(r)
            o = r["over_run"]
            print(f"{n} ai={ai} model={r['pop_model_version']}: load min {r['at_load']['min']} | run min {o['min']:.4f} max {o['max']:.4f} "
                  f"nonfinite {o['nonfinite']} <=0 {o['le_zero']} zero-size pops {o['zero_size_pops']} (min sol {o['min_over_zero_size']}) len-equal {o['uid_len_equal']}")
    print("scenario json sol:", res["json_sol_values"])
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
