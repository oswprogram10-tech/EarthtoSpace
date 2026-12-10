import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import numpy as np, game.core  # noqa
from game.core.engine import SimulationCore
from game.core.semantic_hash import compute_semantic_hash
from game.ai import evaluate_all_ai_countries
name, weeks, tmp = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
raw = json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))
raw["countries"] = list(reversed(raw["countries"]))
if "geography" in raw:
    raw["geography"] = dict(raw["geography"]); raw["geography"]["geo_dir"] = str(ROOT / "assets/maps/earth")
out = tmp / f"crev_{name}"; out.write_text(json.dumps(raw), encoding="utf-8")
a = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=42)
b = SimulationCore.load_scenario(str(out), seed=42)
ca, cb = a.state.country_uid, b.state.country_uid
perm = np.array([int(np.flatnonzero(cb == u)[0]) for u in ca])  # b row holding a's country i
def cmp(w):
    sa, sb = a.state, b.state
    bad = []
    for f in ("country_treasury", "country_investment_pool", "country_tax_level"):
        if not np.array_equal(getattr(sa, f), getattr(sb, f)[perm]): bad.append(f)
    for f in ("pop_size", "pop_cash", "pop_wealth", "pop_sol", "bldg_cash_reserve", "bldg_level", "market_current_price"):
        if getattr(sa, f).tobytes() != getattr(sb, f).tobytes(): bad.append(f)
    if not np.array_equal(ca[sa.region_owner_country_id], cb[sb.region_owner_country_id]): bad.append("region_owner")
    return bad
for w in range(weeks):
    for core in (a, b):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()
    bad = cmp(w)
    if bad or compute_semantic_hash(a.state) != compute_semantic_hash(b.state):
        print(name, "week", w + 1, "exact diff:", bad, "semantic same:", compute_semantic_hash(a.state) == compute_semantic_hash(b.state)); break
else:
    print(name, "identical (exact, by country uid) for", weeks, "weeks")
