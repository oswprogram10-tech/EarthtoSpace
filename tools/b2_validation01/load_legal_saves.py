"""Load saves written by earlier trees (Codex B2-AUDIT-03 evidence before-*.sav, audit-04 m1-sol-roundtrip.sav)
with a given tree's loader; record acceptance, state hash after load and after one more week."""
import json, sys
from pathlib import Path
repo, out = Path(sys.argv[1]), Path(sys.argv[2])
files = [Path(p) for p in sys.argv[3:]]
sys.path.insert(0, str(repo))
from game.core.persistence import load_simulation, SaveLoadError
res = []
for f in files:
    try:
        core = load_simulation(f)
        h0 = core.state.compute_state_hash()
        core.step_week()
        res.append({"file": f.name, "accepted": True, "hash_load": h0, "hash_next_week": core.state.compute_state_hash(),
                    "sol_min": float(core.state.pop_sol.min()), "sol_max": float(core.state.pop_sol.max())})
    except SaveLoadError as e:
        res.append({"file": f.name, "accepted": False, "message": str(e)[:200]})
out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(sum(r["accepted"] for r in res), "/", len(res), "accepted")
