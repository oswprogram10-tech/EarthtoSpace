import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import game.core  # noqa
from game.core import layout
from game.core.engine import SimulationCore
from game.ai import evaluate_all_ai_countries
from game.population import movement_ledger as M
name, weeks, pm = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
orig = layout.canonicalize; events = []
def wrapped(st):
    ch = orig(st)
    if ch: events.append(int(st.current_week))
    return ch
layout.canonicalize = wrapped
core = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=42); core.state.pop_model_version = pm
tot = {}
for w in range(weeks):
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
    core.step_week()
    assert M.check(core.state) == [], w
    assert layout.is_canonical(core.state)
    for k, v in M.current(core.state).totals().items(): tot[k] = tot.get(k, 0) + v
print(name, "pm", pm, "canonicalize events", len(events), events[:10], tot)
