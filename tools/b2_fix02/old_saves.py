"""B2-FIX-02 section 7: saves written by older code trees, loaded by this tree.

No player save files exist on this machine, so "old saves" are made here by the older trees themselves
(legacy base 4fe38a3 and pre-fix 67f5d27): each writes a save at week 30 of a run and records the state hash
after 1 and 5 more weeks. This tree then loads each save and either
  - continues it: hashes after 1 and 5 weeks are compared with the older tree's (pop model 1 must be equal:
    the legacy model is unchanged), or
  - refuses it with a load error (reported, with the message).

    python tools/b2_fix02/old_saves.py make --repo D:/e2s-fix02-legacy --out DIR
    python tools/b2_fix02/old_saves.py load --dirs DIR1 DIR2
"""
import argparse
import json
import sys
import traceback
from pathlib import Path

CASES = [("m1_scenario", 42, False), ("scenario_2035", 42, True), ("scenario_1957", 1000, True),
         ("scenario_1836", 42, True), ("scenario_1836", 777, False)]


def _step(core, ai, n, evaluate):
    ids = list(range(len(core.state.country_id)))
    hs = []
    for _ in range(n):
        if ai:
            core.enqueue_commands(evaluate(core.create_snapshot(), ids))
        core.step_week()
        hs.append(core.state.compute_state_hash())
    return hs


def make(repo: Path, out: Path) -> None:
    sys.path.insert(0, str(repo))
    import game.core  # noqa: F401
    assert Path(game.core.__file__).resolve().is_relative_to(repo)
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation

    out.mkdir(parents=True, exist_ok=True)
    meta = {}
    for sc, seed, ai in CASES:
        if not (repo / "data" / f"{sc}.json").exists():
            continue
        core = SimulationCore.load_scenario(str(repo / "data" / f"{sc}.json"), seed=seed)
        _step(core, ai, 30, evaluate_all_ai_countries)
        name = f"{sc}_{seed}_{'ai' if ai else 'noai'}.sgs"
        save_simulation(core, out / name)
        hs = _step(core, ai, 5, evaluate_all_ai_countries)
        meta[name] = {"ai": ai, "pop_model": int(getattr(core.state, "pop_model_version", 1)),
                      "after1": hs[0], "after5": hs[4]}
    (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def load(dirs: list[Path]) -> int:
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    import game.core  # noqa: F401
    from game.ai import evaluate_all_ai_countries
    from game.core.persistence import load_simulation

    bad = 0
    for d in dirs:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        for name, m in meta.items():
            try:
                core = load_simulation(d / name)
            except Exception as exc:  # noqa: BLE001 - reported
                print(f"REFUSED  {d.name}/{name}: {type(exc).__name__}: {str(exc)[:160]}")
                continue
            try:
                hs = _step(core, m["ai"], 5, evaluate_all_ai_countries)
            except Exception:  # noqa: BLE001
                print(f"CRASH    {d.name}/{name}\n{traceback.format_exc()[-600:]}")
                bad += 1
                continue
            same = hs[0] == m["after1"] and hs[4] == m["after5"]
            tag = "SAME" if same else ("DIFF" if m["pop_model"] == 1 else "CHANGED(v2)")
            bad += tag == "DIFF"
            print(f"{tag:8s} {d.name}/{name}: pop model {m['pop_model']}, +1 {hs[0][:12]} vs {m['after1'][:12]}, "
                  f"+5 {hs[4][:12]} vs {m['after5'][:12]}")
    return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("make", "load"))
    ap.add_argument("--repo", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--dirs", type=Path, nargs="+")
    a = ap.parse_args()
    if a.mode == "make":
        make(a.repo.resolve(), a.out)
    else:
        raise SystemExit(load(a.dirs))
