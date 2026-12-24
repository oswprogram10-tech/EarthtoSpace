"""The 2035 table of cargo in flight has 4,096 rows (docs/cargo_table_full_r1_report.md, option C); older saves keep their 1,024."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT, OWNER_COUNTRY, encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.economy.escrow import dispatch_escrow_cargo

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
OLD_ROWS = 1024


def _dispatch_many(core, count: int) -> int:
    """Free cargo of one propellant each over the first edge, landing far in the future."""
    st, done = core.state, 0
    a, b = int(st.edge_from_region[0]), int(st.edge_to_region[0])
    who = encode_owner_entity_id(OWNER_COUNTRY, 0)
    for _ in range(count):
        done += dispatch_escrow_cargo(st, 0, a, b, who, who, 0.0, 50, 1.0, st.current_week + 500) >= 0
    return done


def test_more_than_the_old_table_fits_and_survives_a_save(tmp_path):
    core = SimulationCore.load_scenario(SCENARIO, seed=777)
    assert core.state.escrow_status.shape[0] == 4096
    for _ in range(5):
        core.step_week()
    assert _dispatch_many(core, 1500) == 1500
    again = load_simulation(save_simulation(core, tmp_path / "many.sav"))
    assert int((again.state.escrow_status == ESCROW_IN_TRANSIT).sum()) > OLD_ROWS
    assert again.get_state_hash() == core.get_state_hash()
    for _ in range(5):
        core.step_week()
        again.step_week()
    assert again.get_state_hash() == core.get_state_hash()


def test_a_save_with_the_old_table_opens_and_plays_on_with_1024_rows(tmp_path):
    core = SimulationCore.load_scenario(SCENARIO, seed=777)
    st = core.state
    for name in [f for f in st.__dataclass_fields__ if f.startswith("escrow_")]:
        a = getattr(st, name)
        if isinstance(a, np.ndarray) and a.shape[:1] == (4096,):
            setattr(st, name, a[:OLD_ROWS].copy())
    again = load_simulation(save_simulation(core, tmp_path / "old.sav"))
    for _ in range(20):
        core.step_week()
        again.step_week()
    assert again.state.escrow_status.shape[0] == OLD_ROWS
    assert again.get_state_hash() == core.get_state_hash()
    assert _dispatch_many(again, OLD_ROWS + 1) < OLD_ROWS + 1  # a full table still refuses, it does not overwrite cargo
    assert int((again.state.escrow_status == ESCROW_IN_TRANSIT).sum()) == OLD_ROWS
    assert not (again.state.escrow_status == ESCROW_DELIVERED).any()
