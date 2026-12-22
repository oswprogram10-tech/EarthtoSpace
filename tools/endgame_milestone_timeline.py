"""ETS-ENDGAME-FOUNDATION-R1 evidence tool: who reached each milestone, in which week, with which award.

The game does not store the week of a milestone or which recipients tied (see endgame.raw_metrics.NOT_STORED). This
tool observes it from outside: it plays a stock scenario from week 0 to 2100 W01 exactly like
tools/endgame_2100_reference.py and, after every weekly tick, compares the milestone records with those before the tick.
It only reads the state (the records are copied before the tick), so the run is the same run as the reference run of
the same scenario / seed / AI setting; the final records are written out so that can be checked.

What one event says, all observed:
- ``tick_week``: the week index the tick processed (0-based, internal) and ``date``: the HUD date of that week
  (year, week of year 1..52);
- ``new_achievers``: countries whose ``country_milestones`` gained the id in that tick (country order);
- ``appended``: countries appended to ``global_milestones`` in that tick, in the stored order;
- ``holders_before``: the list length before the tick. Under the game's award rule (game/space/missions.py) every
  country appended in one tick receives the same reward, ``rewards[holders_before]``; this tool records that rule's
  result and the reward value, it does not choose a rank;
- ``no_award``: new achievers that were not appended (the list already held three or more before the tick).
Nothing here normalizes, ranks or judges. Output: one JSON file.

    .venv/bin/python tools/endgame_milestone_timeline.py --scenario data/scenario_1957.json --seed 42 --ai on --out t.json
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from endgame.calendar import boundary, year_and_week  # noqa: E402
from endgame.raw_metrics import MILESTONE_CATALOGUE  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

REWARDS = {m[0]: m[3] for m in MILESTONE_CATALOGUE}


def _step(core: SimulationCore, ai: bool) -> None:
    if ai:
        st = core.state
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(int(st.country_id.shape[0])))))
    core.step_week()


def events_of_tick(st, before_global: dict, before_country: dict, before_prestige: list, tick_week: int) -> list[dict]:
    """Milestone events of one processed tick, from the records before and after it (read-only)."""
    tags = list(st.country_idx_to_code)
    out = []
    for ms_id, _name, _set, _rewards in MILESTONE_CATALOGUE:
        old_list = list(before_global.get(ms_id, ()))
        new_list = list(st.global_milestones.get(ms_id, ()))
        appended = new_list[len(old_list):] if new_list[:len(old_list)] == old_list else None
        new_ach = [t for t in tags if ms_id in st.country_milestones.get(t, ()) and ms_id not in before_country.get(t, ())]
        if not new_ach and not appended:
            continue
        hb = len(old_list)
        award_index = hb if (appended and hb < 3) else None
        out.append({
            "milestone_id": ms_id,
            "tick_week": tick_week,
            "date": list(year_and_week(int(st.start_year), tick_week)),
            "new_achievers": new_ach,
            "appended": appended,
            "holders_before": hb,
            "award_index_by_game_rule": award_index,
            "award_value": REWARDS[ms_id][award_index] if award_index is not None else None,
            "no_award": [t for t in new_ach if not appended or t not in appended],
            "prestige_change_in_tick_all_sources": {
                t: round(float(st.country_prestige[c]) - before_prestige[c], 6)
                for c, t in enumerate(tags) if t in new_ach or (appended and t in appended)
            },
        })
    return out


def run(scenario: str, seed: int, ai: bool) -> dict:
    t0 = time.perf_counter()
    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    w01 = boundary(int(st.start_year), 0).w01_week
    initial = {"global_milestones": copy.deepcopy(st.global_milestones),
               "country_milestones": copy.deepcopy(st.country_milestones)}
    events: list[dict] = []
    while int(core.state.current_week) < w01:
        st = core.state
        tick_week = int(st.current_week)
        g = copy.deepcopy(st.global_milestones)
        c = copy.deepcopy(st.country_milestones)
        p = [float(x) for x in st.country_prestige]
        _step(core, ai)
        events.extend(events_of_tick(core.state, g, c, p, tick_week))
    st = core.state
    return {
        "scenario": scenario, "seed": seed, "ai": ai, "start_year": int(st.start_year), "final_week": int(st.current_week),
        "initial_records": initial,
        "events": events,
        "final_records": {"global_milestones": copy.deepcopy(st.global_milestones),
                          "country_milestones": copy.deepcopy(st.country_milestones)},
        "same_tick_groups_larger_than_one": sum(1 for e in events if e["appended"] and len(e["appended"]) > 1),
        "wall_seconds": round(time.perf_counter() - t0, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--ai", choices=("on", "off"), required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rec = run(a.scenario, a.seed, a.ai == "on")
    Path(a.out).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.scenario} seed {a.seed} AI {a.ai}: events={len(rec['events'])} "
          f"shared_groups={rec['same_tick_groups_larger_than_one']} {rec['wall_seconds']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
