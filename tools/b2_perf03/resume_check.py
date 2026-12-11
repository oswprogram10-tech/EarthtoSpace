"""B2-PERF-03: save -> load -> continue gives the same weekly hashes and AI commands as an uninterrupted run, for
one code tree and cache setting. Compare the printed JSON of several trees (main, PERF-02, PERF-03 on / off).

    python -I tools/b2_perf03/resume_check.py --root TREE [--cache off] --out OUT.json

2035 seed 42 and 1836 seed 42 with every country on AI: 12 weeks, save at week 6, load in a new core, 6 more weeks.
"""
import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--cache", choices=("on", "off"), default="on")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    sys.path.insert(0, str(a.root))
    import game.core
    if Path(game.core.__file__).resolve().parents[2] != a.root.resolve():
        raise SystemExit("wrong tree imported")
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    try:
        from game.ai import snapshot_cache as SC
        SC.set_enabled(a.cache == "on")
    except ImportError:
        SC = None

    def step(core):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id))))
        core.enqueue_commands(cmds)
        core.step_week()
        return hashlib.sha256(repr(cmds).encode()).hexdigest()[:16], core.state.compute_state_hash()

    res = {"root_commit": __import__("subprocess").run(["git", "rev-parse", "HEAD"], cwd=a.root, capture_output=True,
                                                        text=True).stdout.strip(), "cache": a.cache, "cases": {}}
    for scen in ("scenario_2035", "scenario_1836"):
        path = str(a.root / "data" / f"{scen}.json")
        straight = SimulationCore.load_scenario(path, seed=42)
        s_rows = [step(straight) for _ in range(12)]
        part = SimulationCore.load_scenario(path, seed=42)
        r_rows = [step(part) for _ in range(6)]
        with tempfile.TemporaryDirectory() as d:
            loaded = load_simulation(save_simulation(part, Path(d) / "mid.sav"))
        r_rows += [step(loaded) for _ in range(6)]
        res["cases"][scen] = {"weekly": s_rows, "resumed_equals_straight": s_rows == r_rows,
                              "final_hash": s_rows[-1][1]}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: {"resumed_equals_straight": v["resumed_equals_straight"], "final": v["final_hash"][:12]}
                      for k, v in res["cases"].items()}))


if __name__ == "__main__":
    main()
