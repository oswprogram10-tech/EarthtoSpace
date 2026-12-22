"""ETS-M5C-REGIONAL-COLONY-LAW-R1: the switch OFF equals main, and what the switch ON changes.

1. ``--json`` : 1836, 1957 and 2035, AI on and off, per seed: the state hash of every week and the save file's sha256.
   Run it here with the switch OFF and with ``--root`` on a main checkout, then compare the two files with --compare.
2. ``--crisis``: 2035 with every space base of the player's country put into an independence crisis once (test input, not
   play data); the player answers one of them with 자치권 확대. Prints autonomy A and will W per base before / after and
   after the given weeks, with scope NATIONAL (switch OFF) and REGION (switch ON).

    .venv\\Scripts\\python tools/m5c_regional_law_check.py --json here.json
    .venv\\Scripts\\python tools/m5c_regional_law_check.py --root ..\\ets_main --json main.json
    .venv\\Scripts\\python tools/m5c_regional_law_check.py --compare here.json main.json
    .venv\\Scripts\\python tools/m5c_regional_law_check.py --crisis --weeks 60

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
ap.add_argument("--scenario", nargs="+", default=["1836", "1957", "2035"])
ap.add_argument("--weeks", type=int, default=60)
ap.add_argument("--seeds", type=int, nargs="+", default=[42])
ap.add_argument("--ai", choices=["on", "off", "both"], default="both")
ap.add_argument("--json")
ap.add_argument("--compare", nargs=2)
ap.add_argument("--crisis", action="store_true")
a = ap.parse_args()
ROOT = Path(a.root).resolve()
sys.path.insert(0, str(ROOT))

if a.compare:
    x, y = (json.loads(Path(p).read_text(encoding="utf-8"))["runs"] for p in a.compare)
    for k in sorted(set(x) | set(y)):
        print("SAME" if x.get(k) == y.get(k) else "DIFF", k)
    raise SystemExit(0 if x == y else 1)

import numpy as np  # noqa: E402

from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402


def week(core, ai: bool, extra=()) -> None:
    cmds = list(extra)
    if ai:
        cmds += evaluate_all_ai_countries(core.create_snapshot(), list(range(1, int(core.state.country_id.shape[0]))))
    if cmds:
        core.enqueue_commands(cmds)
    core.step_week()


def parity() -> int:
    runs = {}
    for s in a.scenario:
        for seed in a.seeds:
            for ai in {"on": (True,), "off": (False,), "both": (True, False)}[a.ai]:
                core = SimulationCore.load_scenario(ROOT / "data" / f"scenario_{s}.json", seed=seed)
                hashes = []
                for _ in range(a.weeks):
                    week(core, ai)
                    hashes.append(core.state.compute_state_hash()[:16])
                with tempfile.TemporaryDirectory() as tmp:
                    sha = hashlib.sha256(Path(save_simulation(core, Path(tmp) / "s.sgs")).read_bytes()).hexdigest()
                key = f"{s} seed {seed} {a.weeks}w AI {'on' if ai else 'off'}"
                runs[key] = {"hashes": hashes, "save_sha256": sha, "crises": len(core.state.independence_crises)}
                print(key, hashes[-1], sha[:16], flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps({"root": ROOT.name, "runs": runs}, indent=0), encoding="utf-8")
    return 0


def crisis() -> int:
    from game.core.commands import ResolveIndependenceCommand
    from game.politics.independence import compute_region_independence_metrics as metrics

    ok, out = True, {}
    for scope in ("NATIONAL", "REGION"):
        core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=a.seeds[0])
        st = core.state
        bases = [r for r in range(int(st.region_id.shape[0])) if int(st.region_layer[r]) != 0]
        name = lambda r: st.region_idx_to_code[r]  # noqa: E731
        week(core, True)
        for r in bases:
            if int(st.region_owner_country_id[r]) == 0:
                st.region_crisis_weeks[r] = 26
                st.independence_crises.append({
                    "region_id": r, "region_name": name(r), "country_id": 0, "country_tag": "USA", "will_w": 70.0,
                    "capability_k": 70.0, "opened_week": int(st.current_week), "stage": 1})
        people = {name(r): int(st.pop_size[st.pop_region_id == r].sum()) for r in bases}
        aw = lambda: {name(r): (metrics(st, r).autonomy_a, metrics(st, r).will_w) for r in bases}  # noqa: E731
        before, laws = aw(), st.country_laws[:, 4].tolist()
        target = st.region_code_to_idx["luna_shackleton"]
        week(core, True, [ResolveIndependenceCommand(country_id=0, region_id=target, choice="GRANT_AUTONOMY", scope=scope)])
        after = aw()
        for _ in range(a.weeks - 1):
            week(core, True)
        end = {name(r): int(st.pop_size[st.pop_region_id == r].sum()) for r in bases}
        changed = [k for k in before if before[k][0] != after[k][0]]
        want = ["luna_shackleton"] if scope == "REGION" else [
            name(r) for r in bases if int(st.region_owner_country_id[r]) == 0]
        good = sorted(changed) == sorted(want) and all(end[k] >= 0.8 * n for k, n in people.items())
        if scope == "REGION":
            good = good and st.country_laws[: len(laws), 4].tolist() == laws
        ok = ok and good
        out[scope] = {"before": before, "after": after, "people_start": people, "people_end": end,
                      "regional_law_rows": int(np.asarray(st.lawovr_region_uid).shape[0]), "ok": good}
        print(f"{'OK  ' if good else 'FAIL'} {scope}: 자치도가 바뀐 거점 {changed}")
        for k in before:
            print(f"      {k:22s} A {before[k][0]:.0f} -> {after[k][0]:.0f}  W {before[k][1]:.0f} -> {after[k][1]:.0f}  "
                  f"사람 {people[k]} -> {end[k]}")
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if ok else 1


raise SystemExit(crisis() if a.crisis else parity())
