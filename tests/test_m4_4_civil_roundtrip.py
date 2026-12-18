"""ETS-M44-ROUNDTRIP-FIX: Windows independent review P2 on the integration fix candidate cec06c9.

A normal 1836 political run advanced to week 3 or 52, the civil transition switched on there by its own function
(``civil_transition.enable``) and saved at once, before any step: a version-2 block with no agreement and
``processed_week = -1``. cec06c9 rewrote any such block on load (processed week -> saved week - 1), so the loaded
state hash differed from the saved one and a save of the loaded game was not the same file (the next week agreed
again). The block is now changed on load only when it holds what the ebf4da7 conversion left behind: an ACTIVE
agreement whose expiry week is before the saved week. Anything else, -1 included, is kept exactly as saved.

The runs use the real 1836 scenario with no ideology profile (nothing is measured or filled in).
"""

from __future__ import annotations

import copy

import pytest

import game.core  # noqa: F401
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.politics import civil_transition as CT
from tests import test_m4_4_civil_expiry as X
from tests import test_m4_4_civil_transition as H


@pytest.fixture(scope="module")
def runs():
    """One plain political run (civil off) to week 52; civil switched on at weeks 0, 3 and 52 on copies."""
    core = H._core(None, civil=False)
    out = {}
    for week in (0, 3, 52):
        while int(core.state.current_week) < week:
            H._week(core, ai=False)
        out[week] = copy.deepcopy(core)
    return out


@pytest.mark.parametrize("week", [0, 3, 52])
def test_switched_on_and_saved_before_a_step_loads_and_saves_back_identically(runs, week, tmp_path):
    core = copy.deepcopy(runs[week])
    CT.enable(core.state)
    blk = copy.deepcopy(core.state.pol21["civil"])
    assert blk["processed_week"] == -1 and blk["agreements"] == [] and int(core.state.current_week) == week
    h0 = core.state.compute_state_hash()
    ctx = context_of(core)
    path = save_simulation(core, tmp_path / "a.sav")
    raw = path.read_bytes()
    loaded = load_simulation(path, experiment=ctx)
    assert loaded.state.pol21["civil"] == blk  # processed week -1 kept: the moment of the save, as it was
    assert loaded.state.compute_state_hash() == h0
    assert CT.errors(loaded.state) == []
    again = save_simulation(loaded, tmp_path / "b.sav")
    assert X._env(again) == X._env(path)  # the round trip writes the same save
    assert path.read_bytes() == raw
    # and the next week is the same week in both
    H._week(core, ai=False)
    H._week(loaded, ai=False)
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    assert loaded.state.pol21["civil"]["processed_week"] == week


def _empty(pw: int = -1) -> dict:
    return {"version": CT.BLOCK_VERSION, "next_movement_id": 1, "next_amendment_id": 1, "next_agreement_id": 1,
            "movements": [], "amendments": [], "agreements": [], "ledger": [], "cooldown": [], "processed_week": pw}


@pytest.mark.parametrize("week", [0, 1, 3, 52, 999_999])
def test_block_without_an_agreement_to_restore_is_read_as_saved(week):
    """The saved week and the processed week alone never change a block."""
    for blk in (_empty(), _empty(week - 1) if week >= 1 else _empty()):
        assert CT.decode(copy.deepcopy(blk), week) == blk
    # ACTIVE agreements that end in the saved week or later: nothing ended in the saved history, kept as saved
    blk = _empty()
    blk["agreements"] = [{"id": 1, "movement_id": 1, "until": week, "status": CT.AGREEMENT_ACTIVE},
                         {"id": 2, "movement_id": 1, "until": week + 5, "status": CT.AGREEMENT_ACTIVE}]
    assert CT.decode(copy.deepcopy(blk), week) == blk
