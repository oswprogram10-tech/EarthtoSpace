"""B2-DET-02 save evidence (SAVE_COMPATIBILITY / MIGRATION_VALIDATION).

    python -I tools/b2_det02/save_evidence.py --main-root MAIN --out DIR

1. LEGACY_A0 save bytes: the same game (each scenario, seed 42, AI on, weeks 0 and 30) saved by main's code and by
   this branch's code (separate processes) -> byte-identical files? both readable by the other side?
2. B_cos game: new game -> 30 weeks -> save -> load -> 20 more weeks == 50 weeks without save/load (hash each week).
3. Old reader: main's loader refuses the B_cos (format 7) save with its own error (no partial load).
4. Conversion: A0 save -> B_cos copy via the CLI; source bytes unchanged; untagged hash unchanged; converted save
   loads and continues; repeat conversion of the converted file and of a missing source / existing target refused.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCEN = ["m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035"]

WRITER = r'''
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
root, out, scen, contract = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
sys.path.insert(0, str(root))
import game.core
assert Path(game.core.__file__).resolve().parents[2] == root.resolve(), game.core.__file__
from game.ai import evaluate_all_ai_countries
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
kw = {} if contract == "none" else {"numeric_contract": contract}
core = SimulationCore.load_scenario(str(root / "data" / f"{scen}.json"), seed=42, **kw)
ids = list(range(int(core.state.country_id.shape[0])))
rec = {}
for w in range(31):
    if w in (0, 30):
        p = save_simulation(core, out / f"{scen}-w{w}.sav")
        rec[w] = core.state.compute_state_hash()
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
    core.step_week()
print(json.dumps(rec))
'''

READER = r'''
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
root = Path(sys.argv[1]); files = sys.argv[2:]
sys.path.insert(0, str(root))
import game.core
assert Path(game.core.__file__).resolve().parents[2] == root.resolve(), game.core.__file__
from game.core.persistence import load_simulation, SaveLoadError
res = {}
for f in files:
    try:
        c = load_simulation(f)
        res[Path(f).name] = {"ok": True, "hash": c.state.compute_state_hash(), "contract": int(getattr(c.state, "numeric_contract", 0))}
    except SaveLoadError as e:
        res[Path(f).name] = {"ok": False, "error": type(e).__name__, "message": str(e).splitlines()[0][:200]}
print(json.dumps(res, ensure_ascii=False))
'''


def py(code, *args):
    cp = subprocess.run([sys.executable, "-I", "-B", "-c", code, *map(str, args)], capture_output=True, text=True, encoding="utf-8")
    if cp.returncode:
        raise SystemExit(cp.stderr[-2000:])
    return json.loads(cp.stdout.strip().splitlines()[-1])


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-root", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    out = a.out
    res = {"legacy_a0_bytes": [], "b_cos_continue": {}, "old_reader": {}, "conversion": {}}
    # 1
    for side, root in (("main", a.main_root), ("branch", ROOT)):
        (out / f"a0_{side}").mkdir(parents=True, exist_ok=True)
        for s in SCEN:
            py(WRITER, root, out / f"a0_{side}", s, "none")
    files_main = sorted((out / "a0_main").glob("*.sav"))
    cross_m = py(READER, ROOT, *files_main)
    cross_b = py(READER, a.main_root, *sorted((out / "a0_branch").glob("*.sav")))
    for fm in files_main:
        fb = out / "a0_branch" / fm.name
        res["legacy_a0_bytes"].append({"save": fm.name, "main_sha256": sha(fm), "branch_sha256": sha(fb), "bytes_identical": fm.read_bytes() == fb.read_bytes(),
                                       "branch_reads_main_save": cross_m[fm.name]["ok"], "main_reads_branch_save": cross_b[fm.name]["ok"],
                                       "hash_equal": cross_m[fm.name].get("hash") == cross_b[fm.name].get("hash")})
    # 2 (in this process: branch code)
    sys.path.insert(0, str(ROOT))
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    (out / "bcos").mkdir(parents=True, exist_ok=True)
    for s in ("scenario_2035", "scenario_1957", "m1_scenario"):
        def play(core, n):
            ids = list(range(int(core.state.country_id.shape[0])))
            hs = []
            for _ in range(n):
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
                core.step_week()
                hs.append(core.state.compute_state_hash())
            return hs
        straight = SimulationCore.load_scenario(str(ROOT / "data" / f"{s}.json"), seed=42, numeric_contract="DETERMINISTIC_B_COS")
        h_straight = play(straight, 50)
        c = SimulationCore.load_scenario(str(ROOT / "data" / f"{s}.json"), seed=42, numeric_contract="DETERMINISTIC_B_COS")
        h1 = play(c, 30)
        p = save_simulation(c, out / "bcos" / f"{s}-bcos-w30.sav")
        c2 = load_simulation(p)
        h2 = play(c2, 20)
        res["b_cos_continue"][s] = {"save_sha256": sha(p), "contract_after_load": int(c2.state.numeric_contract),
                                    "weeks_equal_to_straight_run": sum(x == y for x, y in zip(h1 + h2, h_straight)), "weeks": 50,
                                    "final_hash": h_straight[-1]}
    # 3
    res["old_reader"] = py(READER, a.main_root, *sorted((out / "bcos").glob("*.sav")))
    # 4
    conv = out / "conv"
    conv.mkdir(parents=True, exist_ok=True)
    cli = ROOT / "tools" / "b2_det02" / "convert_numeric_contract.py"

    def run_cli(*args):
        cp = subprocess.run([sys.executable, "-I", "-B", str(cli), *map(str, args)], capture_output=True, text=True, encoding="utf-8")
        return cp.returncode, json.loads(cp.stdout) if cp.stdout.strip() else {"stderr": cp.stderr[-500:]}

    for s in ("scenario_2035", "scenario_1957"):
        src = out / "a0_branch" / f"{s}-w30.sav"
        before = sha(src)
        dst = conv / f"{s}-w30-bcos.sav"
        rc, rec = run_cli(src, dst)
        after = sha(src)
        c = load_simulation(dst)
        cont = []
        ids = list(range(int(c.state.country_id.shape[0])))
        for _ in range(10):
            c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(), ids))
            c.step_week()
            cont.append(c.state.compute_state_hash())
        rc2, rec2 = run_cli(dst, conv / f"{s}-again.sav")          # B_cos -> B_cos: unsupported
        rc3, rec3 = run_cli(src, dst)                                 # target exists
        rc4, rec4 = run_cli(conv / "missing.sav", conv / "x.sav")     # no source
        res["conversion"][s] = {"rc": rc, "record": rec, "source_unchanged": before == after, "converted_contract": int(c.state.numeric_contract),
                                "history": c.state.numeric_contract_history, "continued_10_weeks_final_hash": cont[-1],
                                "refusals": {"bcos_to_bcos": [rc2, rec2.get("reason")], "target_exists": [rc3, rec3.get("reason")],
                                             "missing_source": [rc4, rec4.get("reason")]},
                                "no_stray_files": sorted(p.name for p in conv.iterdir() if ".tmp-" in p.name or p.name in (f"{s}-again.sav", "x.sav")) == []}
    (out / "save_evidence.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    summ = {"a0_bytes_identical": all(r["bytes_identical"] for r in res["legacy_a0_bytes"]), "a0_saves": len(res["legacy_a0_bytes"]),
            "a0_cross_readable": all(r["branch_reads_main_save"] and r["main_reads_branch_save"] and r["hash_equal"] for r in res["legacy_a0_bytes"]),
            "bcos_save_load_continue": {k: f'{v["weeks_equal_to_straight_run"]}/{v["weeks"]}' for k, v in res["b_cos_continue"].items()},
            "old_reader_refuses_bcos": all(not v["ok"] for v in res["old_reader"].values()),
            "conversion_ok": all(v["rc"] == 0 and v["source_unchanged"] and v["converted_contract"] == 1 and v["no_stray_files"]
                                 and v["record"]["state_hash_untagged_before"] == v["record"]["state_hash_untagged_after"]
                                 and all(r[0] == 1 for r in v["refusals"].values()) for v in res["conversion"].values())}
    print(json.dumps(summ, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
