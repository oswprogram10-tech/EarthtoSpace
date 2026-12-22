"""ETS-ENDGAME-FOUNDATION-R1 reference run: play a stock scenario from week 0 through the 2100 boundary and on.

For one scenario / seed / AI setting it:
1. plays from week 0 until 2100 W01 (1836: 13728, 1957: 7436, 2035: 3380 weeks) on the official start, unchanged;
2. reads the raw settlement values there (endgame.raw_metrics, read-only) and checks the read changes nothing
   (state hash and save bytes before = after);
3. saves, reopens the save in a new core and checks the hash and the raw values are the same;
4. keeps playing both the original and the reopened game to 2100 W52, to the end of 2100 (after the W52 tick) and
   further weeks beyond (sandbox), and checks they stay identical (state hash and raw values at every checkpoint);
5. records the GDP of every week of 2100 (read-only) to show how much one week's value moves.
Nothing is judged: no score, no winner, no SOL check. Output: one JSON record per run.

    .venv/bin/python tools/endgame_2100_reference.py --scenario data/scenario_2035.json --seed 42 --ai on --out run.json
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from endgame.calendar import WEEKS_PER_YEAR, boundary, year_and_week  # noqa: E402
from endgame.raw_metrics import collect_raw_metrics, gdp_by_country  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402


def _step(core: SimulationCore, ai: bool) -> None:
    if ai:
        st = core.state
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(int(st.country_id.shape[0])))))
    core.step_week()


def _raw_json(core: SimulationCore) -> dict:
    return json.loads(json.dumps(dataclasses.asdict(collect_raw_metrics(core.state)), default=str))


def _summary(raw: dict) -> dict:
    """Compact per-country view of a raw record."""
    out = {"week": raw["current_week"], "countries": {}}
    for c in raw["countries"]:
        out["countries"][c["tag"]] = {
            "prestige": c["prestige"], "gdp_weekly_value_added": c["gdp_weekly_value_added"],
            "earth_pop": c["earth_pop"], "non_earth_pop": c["non_earth_pop"], "milestones": len(c["milestones"]),
        }
    return out


def run(scenario: str, seed: int, ai: bool, extra_weeks: int = WEEKS_PER_YEAR) -> dict:
    t0 = time.perf_counter()
    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    b = boundary(int(st.start_year), 0)
    w01, w52 = b.w01_week, b.w52_week
    start = _summary(_raw_json(core))
    yearly: list[dict] = []
    while int(st.current_week) < w01:
        _step(core, ai)
        if int(st.current_week) % (10 * WEEKS_PER_YEAR) == 0:
            yearly.append(_summary(_raw_json(core)))
    assert int(st.current_week) == w01

    with tempfile.TemporaryDirectory() as tmp:
        h_before = core.get_state_hash()
        p1 = save_simulation(core, Path(tmp) / "before.sgs")
        raw_w01 = _raw_json(core)
        h_after = core.get_state_hash()
        p2 = save_simulation(core, Path(tmp) / "after.sgs")
        read_is_pure = h_before == h_after and p1.read_bytes() == p2.read_bytes()
        reopened = load_simulation(p2)
        reopen_equal = reopened.get_state_hash() == h_after and _raw_json(reopened) == raw_w01

    checks: list[dict] = []
    gdp_2100: dict[str, list[float]] = {t: [] for t in st.country_idx_to_code}  # every week of 2100, read-only
    raw_end_2100 = None
    for target in (w52, w52 + 1, w52 + 1 + extra_weeks):
        while int(st.current_week) < target:
            _step(core, ai)
            _step(reopened, ai)
            if w01 < int(st.current_week) <= w52 + 1:  # after the tick of each week of 2100 (W01..W52)
                for tag, g in zip(st.country_idx_to_code, gdp_by_country(st)):
                    gdp_2100.setdefault(tag, []).append(g)  # a country created during 2100 gets a shorter list
        raw_now = _raw_json(core)
        if target == w52 + 1:
            raw_end_2100 = raw_now
        checks.append({"week": target, "year_week": list(year_and_week(int(st.start_year), target)),
                       "hash_equal": core.get_state_hash() == reopened.get_state_hash(),
                       "raw_equal": raw_now == _raw_json(reopened), "summary": _summary(raw_now)})

    return {
        "scenario": scenario, "seed": seed, "ai": ai, "start_year": int(st.start_year),
        "w01_week": w01, "w52_week": w52, "final_week": int(st.current_week),
        "read_is_pure": read_is_pure, "reopen_equal": reopen_equal, "continued_after_reopen": checks,
        "state_hash_w01": h_after, "state_hash_final": core.get_state_hash(),
        "start": start, "every_10_years": yearly, "raw_2100_w01": raw_w01, "raw_end_of_2100": raw_end_2100,
        "gdp_each_week_of_2100": gdp_2100,
        "wall_seconds": round(time.perf_counter() - t0, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--ai", choices=("on", "off"), default="off")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = run(a.scenario, a.seed, a.ai == "on")
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    cont = [c["hash_equal"] and c["raw_equal"] for c in res["continued_after_reopen"]]
    ok = res["read_is_pure"] and res["reopen_equal"] and all(cont)
    print(f"{a.scenario} seed {a.seed} AI {a.ai}: W01={res['w01_week']} final={res['final_week']} "
          f"pure={res['read_is_pure']} reopen={res['reopen_equal']} continued={cont} {res['wall_seconds']}s", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
