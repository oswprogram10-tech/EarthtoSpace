"""ETS-M5C-CORP-OWNER-IDENTITY-R1: nothing changed for existing games, and moved corporation rows change no payee.

1. ``--json FILE``: every scenario, seed and AI setting: the official and the semantic hash of every week and the save
   file's sha256. Run it here and with ``--root`` on a main checkout, then ``--compare`` the two files.
2. ``--swap``: 2035 with test owners (two corporations own space facilities; test input, not play data). The same world
   is played with its corporation rows swapped, with a save and reload half way. Each corporation (by permanent id)
   must hold the same capital every week and the world must be bit for bit the same after swapping back.

    .venv\\Scripts\\python tools/m5c_corp_identity_check.py --json here.json
    .venv\\Scripts\\python tools/m5c_corp_identity_check.py --root ..\\ets_main --json main.json
    .venv\\Scripts\\python tools/m5c_corp_identity_check.py --compare here.json main.json
    .venv\\Scripts\\python tools/m5c_corp_identity_check.py --swap --weeks 400 --seeds 42 777 1000

Saves go to a temporary folder. Exit code 0 = passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
ap.add_argument("--scenario", nargs="+", default=["scenario_1836", "scenario_1957", "scenario_2035", "m1_scenario"])
ap.add_argument("--weeks", type=int, default=60)
ap.add_argument("--seeds", type=int, nargs="+", default=[42])
ap.add_argument("--json")
ap.add_argument("--compare", nargs=2)
ap.add_argument("--swap", action="store_true")
a = ap.parse_args()
ROOT = Path(a.root).resolve()
sys.path.insert(0, str(ROOT))

if a.compare:
    x, y = (json.loads(Path(p).read_text(encoding="utf-8")) for p in a.compare)
    for k in sorted(set(x) | set(y)):
        print("SAME" if x.get(k) == y.get(k) else "DIFF", k)
    raise SystemExit(0 if x and x == y else 1)

import numpy as np  # noqa: E402

from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.semantic_hash import compute_semantic_hash  # noqa: E402


def load(name: str, seed: int):
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=seed)


def week(core, ai: bool) -> None:
    if ai:
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(1, int(core.state.country_id.shape[0]))))
        if cmds:
            core.enqueue_commands(cmds)
    core.step_week()


def parity() -> int:
    out = {}
    for name in a.scenario:
        for seed in a.seeds:
            for ai in (True, False):
                core, hashes = load(name, seed), []
                for _ in range(a.weeks):
                    week(core, ai)
                    hashes.append([core.state.compute_state_hash()[:16], compute_semantic_hash(core.state)[:16]])
                with tempfile.TemporaryDirectory() as tmp:
                    sha = hashlib.sha256(Path(save_simulation(core, Path(tmp) / "s.sgs")).read_bytes()).hexdigest()
                key = f"{name} seed {seed} {a.weeks}w AI {'on' if ai else 'off'}"
                out[key] = {"official_and_semantic": hashes, "save_sha256": sha}
                print(key, *hashes[-1], sha[:16], flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=0), encoding="utf-8")
    return 0


def swap() -> int:
    from game.core.constants import OWNER_CORP, encode_owner_entity_id
    from game.core.layout import permute_corporations, state_differences

    ok = True
    for seed in a.seeds:
        for ai in (True, False):
            one = load("scenario_2035", seed)
            st = one.state
            space = np.flatnonzero(st.region_layer[st.bldg_region_id] != 0)
            st.bldg_owner_entity_id[space[0::3]] = encode_owner_entity_id(OWNER_CORP, 0)
            st.bldg_owner_entity_id[space[1::3]] = encode_owner_entity_id(OWNER_CORP, 1)
            start = dict(zip(st.corp_id.tolist(), st.corp_capital.tolist()))
            with tempfile.TemporaryDirectory() as tmp:
                two, same = load_simulation(save_simulation(one, Path(tmp) / "a.sgs")), True
                permute_corporations(two.state, [1, 0])
                for w in range(a.weeks):
                    week(one, ai)
                    week(two, ai)
                    c1, c2 = (dict(zip(s.state.corp_id.tolist(), s.state.corp_capital.tolist())) for s in (one, two))
                    same = same and c1 == c2
                    if w == a.weeks // 2:
                        two = load_simulation(save_simulation(two, Path(tmp) / "b.sgs"))
            semantic = compute_semantic_hash(one.state) == compute_semantic_hash(two.state)
            permute_corporations(two.state, [1, 0])
            diff = state_differences(one.state, two.state)
            paid = {k: round(c1[k] - v, 2) for k, v in start.items()}
            good = same and semantic and not diff and all(v > 0 for v in paid.values())
            ok = ok and good
            print(f"{'OK  ' if good else 'FAIL'} seed {seed} {a.weeks}w AI {'on ' if ai else 'off'} received {paid} {diff[:3] or ''}",
                  flush=True)
    return 0 if ok else 1


raise SystemExit(swap() if a.swap else parity())
