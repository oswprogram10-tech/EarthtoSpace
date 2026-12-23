"""How full is the shared table of cargo in flight (1024 rows) when the game's AI leads the other countries?

    .venv\\Scripts\\python tools/m5b_cargo_table_ai.py --seed 777 --weeks 3000 --player 4 --mode none

``none`` is the plain 2035 game without any of the M5-B worlds, ``control`` / ``A`` add the uncrewed base on Umbriel without and
with the paid pre-stock of game/space/supply_trial.py. Prints weeks with a full table, the peak of every 250 weeks, and what the
table held in the first full week (or the last week)."""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_supply_compare as cmp  # noqa: E402  (sets the thread count before numpy loads)

import numpy as np  # noqa: E402

from game.core.constants import ESCROW_IN_TRANSIT  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--weeks", type=int, default=3000)
    ap.add_argument("--player", type=int, default=4, help="index of the country the AI does not lead")
    ap.add_argument("--mode", choices=("none", "control", "A"), default="none")
    a = ap.parse_args()
    base = None
    if a.mode == "none":
        core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=a.seed)
    else:
        policy = str(cmp.policy_file(True, 1.0, Path(tempfile.mkdtemp())))
        core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=a.seed, m5b_frontier=policy,
                                            m5b_supply_trial="A" if a.mode == "A" else "off")
        base = cmp.Player("umbriel", 60, True)
    core.set_player_country(a.player)
    st, seen, held = core.state, [], None
    for week in range(a.weeks):
        core.enqueue_commands(cmp.others(core) + (base.orders(core) if base else []))
        core.step_week()
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        seen.append(live.size)
        if held is None and (live.size >= st.escrow_status.shape[0] or week == a.weeks - 1):
            held = (week, live.size, Counter(st.region_idx_to_code[int(r)] for r in st.escrow_dest_region[live]).most_common(5),
                    int(np.count_nonzero(st.escrow_waiting_window[live])))
    full = sum(n >= st.escrow_status.shape[0] for n in seen)
    print(f"seed {a.seed} player {a.player} {a.mode}: full weeks {full}, peaks {[max(seen[i:i + 250]) for i in range(0, a.weeks, 250)]}")
    print(f"  week {held[0]}: {held[1]} in flight, {held[3]} of them waiting for a launch window, to {held[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
