"""B2-FIX-02 section 7: legacy 18 conditions (M1, 2035, 1957 x seeds 42/777/1000 x AI on/off).

Runs one condition on the code tree given by --repo and writes, for weeks 52 / 400 / 1000, the official state
hash, plus a running SHA-256 over every week's AI command list (repr of each command, in order) and the
number of commands. Run it once with --repo at the legacy base (4fe38a3) and once at the fixed tree, then
compare the JSON files (--compare A B).

    python tools/b2_fix02/legacy_compare.py --repo D:/e2s-fix02-legacy --scenario data/scenario_2035.json --seed 42 --ai --json a.json
    python tools/b2_fix02/legacy_compare.py --compare a_dir b_dir
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path


def run(repo: Path, scenario: str, seed: int, ai: bool, checkpoints: list[int]) -> dict:
    sys.path.insert(0, str(repo))
    import game.core  # noqa: F401
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore

    assert Path(game.core.__file__).resolve().is_relative_to(repo), game.core.__file__  # the tree under test
    core = SimulationCore.load_scenario(str(repo / scenario), seed=seed)
    ids = list(range(len(core.state.country_id)))
    h = hashlib.sha256()
    n_cmd = 0
    out = {"scenario": scenario, "seed": seed, "ai": ai, "repo_head": (repo / ".git").exists(), "points": {}}
    for w in range(1, max(checkpoints) + 1):
        if ai:
            cmds = evaluate_all_ai_countries(core.create_snapshot(), ids)
            for c in cmds:
                h.update(repr(c).encode("utf-8"))
            h.update(b"|week|")
            n_cmd += len(cmds)
            core.enqueue_commands(cmds)
        core.step_week()
        if w in checkpoints:
            out["points"][str(w)] = {"state_hash": core.state.compute_state_hash(), "commands": n_cmd,
                                     "command_digest": h.hexdigest()}
    return out


def compare(a: Path, b: Path) -> int:
    bad = 0
    names = sorted(p.name for p in a.glob("*.json"))
    for n in names:
        x = json.loads((a / n).read_text(encoding="utf-8"))
        y = json.loads((b / n).read_text(encoding="utf-8"))
        same = x["points"] == y["points"]
        bad += not same
        last = x["points"][max(x["points"], key=int)]
        print(f"{'SAME' if same else 'DIFF'}  {n:40s} hash {last['state_hash'][:12]}  commands {last['commands']}")
    print(f"{len(names) - bad}/{len(names)} identical")
    return 1 if bad or not names else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path)
    ap.add_argument("--scenario")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--checkpoints", type=int, nargs="+", default=[52, 400, 1000])
    ap.add_argument("--json", type=Path)
    ap.add_argument("--compare", type=Path, nargs=2)
    a = ap.parse_args()
    if a.compare:
        raise SystemExit(compare(*a.compare))
    res = run(a.repo.resolve(), a.scenario, a.seed, a.ai, a.checkpoints)
    a.json.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res["points"][str(max(a.checkpoints))]))
