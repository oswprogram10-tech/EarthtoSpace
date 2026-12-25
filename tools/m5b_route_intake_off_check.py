"""ETS-M5B-ROUTE-INTAKE-COMPARE-R1: is this checkout, with the experiment OFF, the same game as another checkout?

    python tools/m5b_route_intake_off_check.py --root C:/path/to/main83 > main.txt
    python tools/m5b_route_intake_off_check.py --root .                 > here.txt      then compare the two files

Every line: scenario, seed, AI, weeks, one hash over the state hash of every week, the last state hash, sha256 of the save file.
Works on a checkout that does not know the experiment (main 7f7f2ba), so it can be used on any system, Windows included."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tempfile
from pathlib import Path

CASES = ("scenario_2035,42,on,600", "scenario_2035,777,on,600", "scenario_2035,1000,off,1000", "scenario_1957,42,on,260",
         "scenario_1957,1000,off,260", "scenario_1836,42,on,150", "m1_scenario,42,off,200")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("cases", nargs="*", default=CASES)
    a = p.parse_args()
    root = a.root.resolve()
    sys.path.insert(0, str(root))
    os.environ.pop("ETS_M5B_ROUTE_INTAKE", None)
    import game.core.engine as engine
    from game.ai import evaluate_all_ai_countries
    from game.core.persistence import save_simulation

    if not Path(engine.__file__).resolve().is_relative_to(root):
        raise SystemExit(f"the game was imported from {engine.__file__}, not from {root}")
    for case in a.cases or CASES:
        scenario, seed, ai, weeks = case.split(",")
        core = engine.SimulationCore.load_scenario(root / "data" / f"{scenario}.json", seed=int(seed))
        core.set_player_country(0)
        every = hashlib.sha256()
        for _ in range(int(weeks)):
            if ai == "on":
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
            core.step_week()
            every.update(core.get_state_hash().encode())
        with tempfile.TemporaryDirectory() as d:
            data = Path(save_simulation(core, Path(d) / "x.sgs")).read_bytes()
        print(case, every.hexdigest()[:16], core.get_state_hash()[:16], hashlib.sha256(data).hexdigest()[:16], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
