"""B2-FIX-02 (N01): does a run depend on the row layout?

Runs a scenario twice from the same start: once as loaded, once with its pop and / or building rows
permuted (references rewritten, game.core.layout.permute_rows). Every week both runs get their own AI
commands, step one week, and are compared:

* commands: the same list, building rows written as building UIDs;
* state: the permuted run, re-aligned to the first run's row layout by UID, must equal it bit for bit
  (every array and every non-array field), not only by semantic hash.

  python tools/verify_layout.py --scenario data/scenario_1836.json --weeks 400 --seed 42 --all-ai --permute pop,bldg
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core  # noqa: E402,F401  (import order: core before ai)
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.layout import align_to, permute_rows, state_differences  # noqa: E402
from game.core.semantic_hash import compute_semantic_hash  # noqa: E402


def _cmd_key(state, cmd) -> tuple:
    d = dataclasses.asdict(cmd)
    if "facility_id" in d and 0 <= int(d["facility_id"]) < state.bldg_uid.shape[0]:
        d["facility_id"] = ("bldg_uid", int(state.bldg_uid[int(d["facility_id"])]))
    return (type(cmd).__name__, tuple(sorted((k, repr(v)) for k, v in d.items())))


def run(scenario: str, weeks: int, seed: int, ai: bool, groups: list[str], perm_seed: int, at_week: int,
        pop_model: int | None = None, quiet: bool = False, entry: str = "core", tmp_dir: str | None = None) -> dict:
    """entry: how the permuted world enters the game. "core": a new SimulationCore over the permuted state
    (what loading does); "save": written to a format-6 save file and loaded back through the validator;
    "raw": the permuted state is stepped as it is (the AI then reads a non-canonical snapshot once)."""
    a = SimulationCore.load_scenario(scenario, seed=seed)
    if pop_model is not None:
        a.state.pop_model_version = pop_model
    for _ in range(at_week):  # both runs share the first at_week weeks
        if ai:
            a.enqueue_commands(evaluate_all_ai_countries(a.create_snapshot(), list(range(len(a.state.country_id)))))
        a.step_week()
    b = copy.deepcopy(a)
    rng = np.random.default_rng(perm_seed)
    for g in groups:
        n = int(getattr(b.state, f"{g}_id").shape[0])
        permute_rows(b.state, g, rng.permutation(n))
    if entry == "core":
        b = SimulationCore(b.state)
    elif entry == "save":
        import tempfile

        from game.core.persistence import load_simulation, save_simulation

        d = Path(tmp_dir or tempfile.mkdtemp())
        f = d / "permuted.e2s"
        save_simulation(b, f)
        b = load_simulation(f)
    res = {"scenario": Path(scenario).name, "seed": seed, "ai": ai, "permute": groups, "perm_seed": perm_seed,
           "at_week": at_week, "pop_model": int(a.state.pop_model_version), "weeks": weeks, "first_divergence": None,
           "commands": 0, "entry": entry}
    t0 = time.perf_counter()
    for w in range(at_week, at_week + weeks):
        if ai:
            ca = evaluate_all_ai_countries(a.create_snapshot(), list(range(len(a.state.country_id))))
            cb = evaluate_all_ai_countries(b.create_snapshot(), list(range(len(b.state.country_id))))
            ka = [_cmd_key(a.state, c) for c in ca]
            kb = [_cmd_key(b.state, c) for c in cb]
            res["commands"] += len(ka)
            if ka != kb:
                only_a = [k for k in ka if k not in kb][:3]
                only_b = [k for k in kb if k not in ka][:3]
                res["first_divergence"] = {"week": w + 1, "what": "commands", "only_a": repr(only_a),
                                           "only_b": repr(only_b), "same_set": sorted(ka) == sorted(kb)}
                break
            a.enqueue_commands(ca)
            b.enqueue_commands(cb)
        a.step_week()
        b.step_week()
        bb = copy.deepcopy(b.state)
        try:
            align_to(bb, a.state)
            diff = state_differences(a.state, bb)
        except ValueError as exc:
            diff = [f"layout: {exc}"]
        if diff:
            res["first_divergence"] = {"week": w + 1, "what": "state", "fields": diff}
            break
        if not quiet and (w + 1) % 50 == 0:
            print(f"  week {w + 1}: identical", flush=True)
    res["seconds"] = round(time.perf_counter() - t0, 1)
    res["semantic_a"] = compute_semantic_hash(a.state)[:16]
    res["semantic_b"] = compute_semantic_hash(b.state)[:16]
    res["identical"] = res["first_divergence"] is None
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--permute", default="pop,bldg")
    ap.add_argument("--perm-seed", type=int, default=7)
    ap.add_argument("--at-week", type=int, default=0, help="permute after this many shared weeks")
    ap.add_argument("--pop-model", type=int, default=None)
    ap.add_argument("--entry", choices=("core", "save", "raw"), default="core")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    res = run(args.scenario, args.weeks, args.seed, args.all_ai, [g for g in args.permute.split(",") if g],
              args.perm_seed, args.at_week, args.pop_model, entry=args.entry)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if res["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
