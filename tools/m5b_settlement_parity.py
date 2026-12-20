"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: OFF parity fingerprint (run in two checkouts, compare the JSON).

For 1836, 1957 and 2035 (settlement test OFF, the default): the state hash after load and after every week, and the
SHA-256 of the save file bytes at the end. Run in this branch and in a checkout of the base commit; equal output = the
branch changes nothing while the test is off.

    .venv\\Scripts\\python tools/m5b_settlement_parity.py --weeks 26 [--json OUT.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402

SCENARIOS = ("data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json")


def fingerprint(weeks: int, seed: int) -> dict:
    out: dict = {}
    tmp = Path(tempfile.mkdtemp(prefix="m5b_parity_"))
    for scen in SCENARIOS:
        core = SimulationCore.load_scenario(scen, seed=seed)
        core.set_player_country(0)
        hashes = [core.get_state_hash()]
        for _ in range(weeks):
            core.step_week()
            hashes.append(core.get_state_hash())
        p = save_simulation(core, tmp / (Path(scen).stem + ".sav"))
        raw = p.read_bytes()
        again = load_simulation(p).get_state_hash()
        out[Path(scen).stem] = {"hashes": hashes, "final": hashes[-1], "save_sha256": hashlib.sha256(raw).hexdigest(),
                                "reload_equal": again == hashes[-1]}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=26)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    out = fingerprint(a.weeks, a.seed)
    if a.json:
        a.json.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for k, v in out.items():
        print(k, v["final"][:16], v["save_sha256"][:16], "reload_equal", v["reload_equal"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
