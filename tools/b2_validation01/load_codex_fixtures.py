"""Load Codex B2-AUDIT-04 boundary saves with a given tree's loader (independent damaged inputs)."""
import json, sys
from pathlib import Path
repo, fx, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(repo))
from game.core.persistence import load_simulation, SaveLoadError
import game.core.persistence as P
assert Path(P.__file__).resolve().is_relative_to(repo.resolve())
res = []
for f in sorted(fx.glob("boundary-*.sav")):
    try:
        core = load_simulation(f)
        res.append({"file": f.name, "accepted": True, "sol_min": float(core.state.pop_sol.min())})
    except SaveLoadError as e:
        res.append({"file": f.name, "accepted": False, "type": type(e).__name__, "message": str(e)})
out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
for r in res: print(r)
