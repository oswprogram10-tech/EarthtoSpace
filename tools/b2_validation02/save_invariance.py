"""B2-VALIDATION-02: load every save with two code trees and compare (NORMAL_SAVE_INVARIANCE / INVALID_INPUT_VALIDATION).

  make-saves ROOT OUTDIR            write fresh legal saves with ROOT's code (m1 / 1836 / 1957 / 2035, seed 42,
                                    AI on, weeks 0 and 12)
  load ROOT OUT.json SAVE...        load each save with ROOT's code: accepted?, refusal message, state hash after
                                    load, after one more week, and after save -> load of that week (round trip)
  compare A.json B.json OUT.csv     row per save: verdict / hashes equal?

Each ROOT runs in its own process (python -I, sys.path[0] = ROOT, checked so an editable install elsewhere
cannot stand in).
"""
import csv
import json
import sys
import tempfile
from pathlib import Path


def _use_root(root: Path):
    sys.path.insert(0, str(root))
    import game.core  # noqa: F401
    got = Path(game.core.__file__).resolve().parents[2]
    if got != root.resolve():
        raise SystemExit(f"game imported from {got}, expected {root}")


def make_saves(root: Path, out: Path):
    _use_root(root)
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation
    out.mkdir(parents=True, exist_ok=True)
    for scen in ("m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035"):
        core = SimulationCore.load_scenario(str(root / "data" / f"{scen}.json"), seed=42)
        ids = list(range(int(core.state.country_id.shape[0])))
        for w in range(13):
            if w in (0, 12):
                save_simulation(core, out / f"fresh-{scen}-s42-w{w}.sav")
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
            core.step_week()


def load(root: Path, out: Path, files):
    _use_root(root)
    from game.core.persistence import SaveLoadError, load_simulation, save_simulation
    res = []
    for f in files:
        f = Path(f)
        rec = {"file": f.name, "dir": f.parent.name}
        try:
            core = load_simulation(f)
        except SaveLoadError as e:
            rec.update(accepted=False, error_type=type(e).__name__, message=str(e).splitlines()[0][:300])
            res.append(rec)
            continue
        except Exception as e:  # anything other than the loader's own refusal is recorded as such
            rec.update(accepted=False, error_type=type(e).__name__, message=str(e).splitlines()[0][:300] if str(e) else "")
            res.append(rec)
            continue
        st = core.state
        rec.update(accepted=True, week=int(st.current_week), hash_load=st.compute_state_hash(),
                   sol_min=float(st.pop_sol.min()) if st.pop_sol.size else None,
                   sol_max=float(st.pop_sol.max()) if st.pop_sol.size else None)
        try:
            core.step_week()
            rec["hash_next_week"] = core.state.compute_state_hash()
            with tempfile.TemporaryDirectory() as td:
                p = save_simulation(core, Path(td) / "rt.sav")
                rec["hash_roundtrip"] = load_simulation(p).state.compute_state_hash()
        except Exception as e:
            rec["next_week_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        res.append(rec)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(sum(r["accepted"] for r in res), "/", len(res), "accepted")


def compare(a: Path, b: Path, out: Path):
    A = {(r["dir"], r["file"]): r for r in json.loads(a.read_text(encoding="utf-8"))}
    B = {(r["dir"], r["file"]): r for r in json.loads(b.read_text(encoding="utf-8"))}
    cols = ["dir", "file", "main_accepted", "branch_accepted", "same_verdict", "week", "hash_load_equal", "hash_next_week_equal",
            "hash_roundtrip_equal", "branch_roundtrip_equals_next_week", "main_hash_load", "branch_hash_load", "main_message", "branch_message"]
    rows = []
    for k in sorted(set(A) | set(B)):
        x, y = A.get(k, {}), B.get(k, {})
        both = x.get("accepted") and y.get("accepted")
        rows.append({"dir": k[0], "file": k[1], "main_accepted": x.get("accepted"), "branch_accepted": y.get("accepted"),
                     "same_verdict": x.get("accepted") == y.get("accepted"), "week": y.get("week", x.get("week", "")),
                     "hash_load_equal": (x.get("hash_load") == y.get("hash_load")) if both else "",
                     "hash_next_week_equal": (x.get("hash_next_week") == y.get("hash_next_week")) if both else "",
                     "hash_roundtrip_equal": (x.get("hash_roundtrip") == y.get("hash_roundtrip")) if both else "",
                     "branch_roundtrip_equals_next_week": (y.get("hash_roundtrip") == y.get("hash_next_week")) if y.get("accepted") else "",
                     "main_hash_load": x.get("hash_load", ""), "branch_hash_load": y.get("hash_load", ""),
                     "main_message": x.get("message", ""), "branch_message": y.get("message", "")})
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    n = len(rows)
    print(json.dumps({"saves": n, "same_verdict": sum(r["same_verdict"] for r in rows),
                      "both_accepted": sum(1 for r in rows if r["main_accepted"] and r["branch_accepted"]),
                      "all_hashes_equal_when_both_accepted": all(r["hash_load_equal"] and r["hash_next_week_equal"] and r["hash_roundtrip_equal"]
                                                                 for r in rows if r["main_accepted"] and r["branch_accepted"]),
                      "verdict_changed": [r["file"] for r in rows if not r["same_verdict"]]}, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "make-saves":
        make_saves(Path(sys.argv[2]), Path(sys.argv[3]))
    elif cmd == "load":
        load(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
    else:
        compare(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
