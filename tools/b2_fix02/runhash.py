"""print state hashes of a few runs: usage runhash.py REPO"""
import sys
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT))
import game.core  # noqa
from game.core.engine import SimulationCore
from game.ai import evaluate_all_ai_countries
for name, seed, ai, weeks, pm in (("scenario_1836.json", 42, True, 150, None), ("scenario_2035.json", 42, True, 200, 2),
                                  ("scenario_2035.json", 777, False, 200, 2), ("scenario_1957.json", 1000, True, 150, 2)):
    core = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=seed)
    if pm: core.state.pop_model_version = pm
    for w in range(weeks):
        if ai: core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()
    print(name, seed, ai, weeks, pm, core.state.compute_state_hash()[:16], int(core.state.pop_id.shape[0]), flush=True)
