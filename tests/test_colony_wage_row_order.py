"""ETS-COLONY-LONGRUN-RULES-R4: a space plant's wage raise is judged by its own cash, wherever its row is stored.

Pop model 2 puts pop and building rows in UID order at the start of every tick (game.core.layout). R3 copied the opening cash just
before that, so in a state stored in another order each plant was judged by the cash of the building that had held its row.
Rows are moved here (but for the 400-week test) by tools/b2_fix03/indep_model.indep_permute, written apart from the product's own permutation.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core import engine as engine_mod
from game.core.engine import SimulationCore
from game.core.layout import is_canonical, permute_rows, state_differences
from game.core.persistence import load_simulation, save_simulation
from game.economy.accounting import LOW_CASH_BUFFER_SHARE
from tools.b2_fix03.indep_model import form_diff, indep_permute, uid_form

S2035 = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
BENNU_UID, OTHER_UID = 136, 66


@pytest.fixture(scope="module")
def scenario(tmp_path_factory) -> Path:
    """The 2035 scenario with the individual population model (2), the one that sorts its rows."""
    raw = json.loads(S2035.read_text(encoding="utf-8")) | {"pop_model_version": 2}
    path = tmp_path_factory.mktemp("s") / "scenario_2035.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def week19(scenario) -> SimulationCore:
    core = SimulationCore.load_scenario(scenario, seed=1000)
    for _ in range(19):
        core.step_week()
    return core


def _row(st, uid: int) -> int:
    return int(np.flatnonzero(st.bldg_uid == uid)[0])


def _shuffle(st, rng, groups=("pop", "bldg")) -> None:
    for group in groups:
        indep_permute(st, group, rng.permutation(int(getattr(st, f"{group}_uid").shape[0])))


def test_bennu_plant_136_is_judged_by_its_own_cash(week19):
    """The case of the independent review: week 19 to 20, seed 1000, AI off. Two buildings have each other's row."""
    plain, moved = copy.deepcopy(week19), copy.deepcopy(week19)
    st = moved.state
    b, other = _row(st, BENNU_UID), _row(st, OTHER_UID)
    line = LOW_CASH_BUFFER_SHARE * float(st.bldg_max_reserve[b])
    assert st.region_idx_to_code[int(st.bldg_region_id[b])] == "neo_bennu"
    assert float(st.bldg_cash_reserve[b]) == pytest.approx(252204.69137630114, rel=1e-9) and st.bldg_cash_reserve[b] > line
    assert float(st.bldg_cash_reserve[other]) == pytest.approx(144716.95915924, rel=1e-9) and st.bldg_cash_reserve[other] < line
    order = np.arange(st.bldg_uid.shape[0])
    order[[b, other]] = other, b
    indep_permute(st, "bldg", order)
    assert not is_canonical(st) and form_diff(uid_form(plain.state), uid_form(st)) == []  # the same game
    plain.step_week()
    moved.step_week()
    wages = [float(c.state.bldg_wage_rate[_row(c.state, BENNU_UID)]) for c in (plain, moved)]
    assert wages == pytest.approx([1.5827411658691763] * 2, rel=1e-12)  # R3: 1.5517070253619376 in the second
    assert form_diff(uid_form(plain.state), uid_form(moved.state)) == []


@pytest.mark.parametrize("ai", [False, True], ids=["ai_off", "ai_on"])
def test_every_row_order_gives_the_same_game(scenario, ai, monkeypatch):
    """Rows are shuffled before every one of 40 weeks; the cash that reaches stage 7 is each building's own, by UID."""
    plain = SimulationCore.load_scenario(scenario, seed=1000)
    moved, rng, seen = copy.deepcopy(plain), np.random.default_rng(4), []
    orig = engine_mod.stage7_accounting_and_dividends

    def spy(state, week_start_cash):
        seen.append(dict(zip(state.bldg_uid.tolist(), week_start_cash.tolist())))
        orig(state, week_start_cash)

    monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", spy)
    for week in range(40):
        if ai:  # the same orders for both: they name rows of the sorted layout, in which commands are applied
            orders = evaluate_all_ai_countries(plain.create_snapshot(), list(range(len(plain.state.country_id))))
            plain.enqueue_commands(orders)
            moved.enqueue_commands(copy.deepcopy(orders))
        _shuffle(moved.state, rng)
        opening = dict(zip(moved.state.bldg_uid.tolist(), moved.state.bldg_cash_reserve.tolist()))
        plain.step_week()
        moved.step_week()
        assert seen[-2:] == [opening, opening], week
        assert form_diff(uid_form(plain.state), uid_form(moved.state)) == [], week
        assert is_canonical(moved.state)


def test_a_save_in_another_row_order_continues_the_same_game(week19, tmp_path):
    plain, moved = copy.deepcopy(week19), copy.deepcopy(week19)
    rng = np.random.default_rng(5)
    for leg in range(3):
        _shuffle(moved.state, rng)
        moved = load_simulation(save_simulation(moved, tmp_path / f"moved{leg}.sav"))
        resumed = load_simulation(save_simulation(plain, tmp_path / f"plain{leg}.sav"))
        assert resumed.get_state_hash() == plain.get_state_hash()
        for _ in range(5):
            for core in (plain, moved, resumed):
                core.step_week()
        assert form_diff(uid_form(plain.state), uid_form(moved.state)) == []
        assert resumed.get_state_hash() == plain.get_state_hash() == moved.get_state_hash()


@pytest.mark.slow  # 400 weeks twice, three seeds with and without AI
@pytest.mark.parametrize("ai", [False, True], ids=["ai_off", "ai_on"])
@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_400_weeks_in_a_new_row_order_every_week(scenario, seed, ai):
    """The product's own permutation: indep_permute refuses a week in which another table happens to be as long as the pop rows."""
    plain = SimulationCore.load_scenario(scenario, seed=seed)
    moved, rng = copy.deepcopy(plain), np.random.default_rng(seed)
    for week in range(400):
        if ai:
            orders = evaluate_all_ai_countries(plain.create_snapshot(), list(range(len(plain.state.country_id))))
            plain.enqueue_commands(orders)
            moved.enqueue_commands(copy.deepcopy(orders))
        for group in ("pop", "bldg"):
            permute_rows(moved.state, group, rng.permutation(int(getattr(moved.state, f"{group}_uid").shape[0])))
        plain.step_week()
        moved.step_week()
        assert plain.get_state_hash() == moved.get_state_hash(), week
    assert state_differences(plain.state, moved.state) == []
