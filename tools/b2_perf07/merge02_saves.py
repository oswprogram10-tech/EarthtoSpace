"""B2-MERGE-02: save format 6 compatibility between main before (9255a54) and after the PERF-04 merge.

    python -I merge02_saves.py --tree NAME=ROOT --out DIR --weeks 30         (one tree per process)
    python -I merge02_saves.py --compare DIR

Per scenario (m1, 1836, 1957, 2035; seed 42; AI on for all countries) save at week 0 and week N with this tree.
--compare: bytes of the same save from both trees, and each tree loads the other tree's saves (state hash equal to
the saving tree's hash, then one more week equal). Run in two processes because both trees are package 'game'.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--tree")
ap.add_argument("--out", type=Path)
ap.add_argument("--weeks", type=int, default=30)
ap.add_argument("--load-from", type=Path)
ap.add_argument("--compare", type=Path)
a = ap.parse_args()
SCEN = {"m1_scenario": "data/m1_scenario.json", "scenario_1836": "data/scenario_1836.json",
        "scenario_1957": "data/scenario_1957.json", "scenario_2035": "data/scenario_2035.json"}
if a.compare:
    d = a.compare
    names = sorted(p.name for p in d.iterdir() if p.is_dir() and not p.name.startswith("_"))
    A, B = names
    res = {"trees": names, "saves": {}}
    for f in sorted((d / A).glob("*.sav")):
        g = d / B / f.name
        res["saves"][f.name] = {"bytes_identical": f.read_bytes() == g.read_bytes(),
                                "sha256": {A: hashlib.sha256(f.read_bytes()).hexdigest(), B: hashlib.sha256(g.read_bytes()).hexdigest()}}
    for x in names:
        res[f"{x}_loads_other"] = json.loads((d / f"_load_{x}.json").read_text(encoding="utf-8"))
    ok = all(v["bytes_identical"] for v in res["saves"].values()) and all(
        r["hash_equal"] and r["next_week_equal"] for x in names for r in res[f"{x}_loads_other"].values())
    res["verdict"] = "PASS" if ok else "FAIL"
    (d / "SAVE_FORMAT6_COMPAT.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(res["verdict"], len(res["saves"]))
    sys.exit(0 if ok else 1)
name, root = a.tree.split("=", 1)
root = Path(root)
sys.path.insert(0, str(root))
import game.core  # noqa: E402

assert Path(game.core.__file__).resolve().parents[2] == root.resolve()
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402

if a.load_from:  # load the other tree's saves with this tree
    out = {}
    meta = json.loads((a.load_from / "_meta.json").read_text(encoding="utf-8"))
    for f in sorted(a.load_from.glob("*.sav")):
        c = load_simulation(f)
        h = c.state.compute_state_hash()
        c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(), list(range(len(c.state.country_id)))))
        c.step_week()
        out[f.name] = {"hash_equal": h == meta[f.name]["hash"], "next_week_equal": c.state.compute_state_hash() == meta[f.name]["next_hash"]}
    (a.out / f"_load_{name}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(name, "loaded", len(out), all(v["hash_equal"] and v["next_week_equal"] for v in out.values()))
    sys.exit(0)
d = a.out / name
d.mkdir(parents=True, exist_ok=False)
meta = {}
for key, path in SCEN.items():
    c = SimulationCore.load_scenario(str(root / path), seed=42)
    for w in range(a.weeks + 1):
        if w in (0, a.weeks):
            f = save_simulation(c, d / f"{key}-w{w}.sav")
            probe = load_simulation(f)
            probe.enqueue_commands(evaluate_all_ai_countries(probe.create_snapshot(), list(range(len(probe.state.country_id)))))
            probe.step_week()
            meta[f.name] = {"hash": c.state.compute_state_hash(), "next_hash": probe.state.compute_state_hash()}
        if w < a.weeks:
            c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(), list(range(len(c.state.country_id)))))
            c.step_week()
(d / "_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
print(name, "saved", len(meta))
