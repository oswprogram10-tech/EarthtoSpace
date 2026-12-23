"""Solid worlds and giant orbits in one game, on one set of shared rules (ETS-SOLID31-GIANT-TECH-INTEGRATION).

Played with the tests' fixture policy, which nobody approved, and shorter trips: it shows that the two families work
together, not that a number or a permission is right. The product policy still answers nothing, for either family."""

from __future__ import annotations

import json

import numpy as np
import pytest

import game.core.engine as engine_mod
from game.core import constants as K
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
from game.space import frontier as F, giant_orbital as G, settlement as S
from tools import m5b_solid_worlds_flow as flow

PAIR = ("phobos", "jupiter_orbit")
SOLID = [b for b, w in F.worlds().items() if w.adapter.kind == "solid"]


def test_35_worlds_two_families_and_no_shared_name_or_number():
    assert [a.kind for a in F.adapters()] == ["solid", G.KIND] and all(a.founds for a in F.adapters())
    assert len(SOLID) == 31 and list(F.worlds()) == [*SOLID, *G.BODIES]
    uids = [F.site_uid(b) for b in F.worlds()]
    st = SimulationCore.load_scenario(flow.SCENARIO, seed=1000).state
    assert len({*uids, *st.region_uid.tolist()}) == 35 + st.region_uid.shape[0]


def test_the_product_policy_stays_empty_and_refuses_all_35():
    p = json.loads(F.POLICY_FILE.read_text(encoding="utf-8"))
    assert p["approved"] is False and set(p["values"]) == set(F.VALUE_KEYS) == set(p["questions_ko"])
    assert all(v in (None, {}) for v in p["values"].values())
    answers = flow.refusals()
    assert list(answers) == list(F.worlds())
    assert all(code.startswith("M5B_HOLD:") for by in answers.values() for code in by.values())


def test_a_family_cannot_be_ground_and_orbit_at_once_or_found_with_neither():
    a = F.adapters()[0]
    for solid, orbit in ((True, True), (False, False)):
        assert not F.WorldAdapter(a.kind, a.catalog, solid, a.plots, orbit).founds


def test_both_families_run_their_whole_loop_in_one_game_and_through_the_players_save(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from game.ui.worker import SimWorker

    # the switch the application reads; for this test only, the policy file it finds is the unapproved fixture
    monkeypatch.setattr(F, "POLICY_FILE", flow.compressed(8 / 37, tmp_path))
    monkeypatch.setenv(F.ENV_FLAG, "1")
    me = int(SimulationCore.load_scenario(flow.SCENARIO, seed=1000).state.country_code_to_idx["CHI"])
    work = SimWorker(str(flow.SCENARIO), me)
    core = work._core
    core.set_player_country(me)

    empty_weeks = dict.fromkeys(PAIR, 0)
    real = engine_mod.stage7_accounting_and_dividends

    def payroll(st):
        real(st)
        for b in F.site_bodies(st):
            r = F.site_region(st, b)
            bs = S._site_buildings(st, r)
            assert int(st.bldg_employed_by_prof[bs].sum()) <= S.residents(st, r)
            if S.residents(st, r) == 0 and st.bldg_level[bs].any():
                empty_weeks[b] += 1
                assert not st.bldg_employed_by_prof[bs].any() and not st.bldg_wages_paid[bs].any()

    monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", payroll)

    def play(c, watches, until):
        while not until(c.state):
            c.enqueue_commands([o for b in PAIR if not flow.finished(c.state, b) for o in flow.orders(c, b, 60)])
            for w in watches:
                w.before(c.state)
            c.step_week()
            for w in watches:
                w.after(c, True)
            assert c.state.current_week < 3000

    def cargo(st):  # both founded, something on the way to each, nobody lives there yet
        if set(F.site_bodies(st)) != set(PAIR):
            return False
        to = st.escrow_dest_region[st.escrow_status == K.ESCROW_IN_TRANSIT]
        return all((to == F.site_region(st, b)).any() for b in PAIR)

    def lived_in(st):
        return any(S.residents(st, F.site_region(st, b)) > 0 for b in F.site_bodies(st))

    def end(st):
        return all(flow.finished(st, b) for b in PAIR)

    watches = [flow.Watch(core, b) for b in PAIR]
    saved = []
    for name, until in (("cargo", cargo), ("people", lived_in)):
        play(core, watches, until)
        saved.append((save_simulation(core, tmp_path / f"{name}.sav"), core.get_state_hash()))
    play(core, watches, end)
    assert [w.errs for w in watches] == [[], []] and G.orbit_errors(core.state) == [] and F.errors(core.state) == []
    assert all(w.delivered() and w.least_full >= 23 for w in watches) and min(empty_weeks.values()) > 10
    want = core.get_state_hash()
    st = core.state
    kinds = {b: int(st.region_node_type[F.site_region(st, b)]) for b in PAIR}
    assert kinds == {"phobos": K.NODE_TYPE_SURFACE_OUTPOST, "jupiter_orbit": K.NODE_TYPE_ORBITAL_STATION}

    for path, h in saved:  # the player's "불러오기": beside the running game, swapped in only when every check passed
        assert work._try_load(str(path), me, 1) == me
        assert work._core.get_state_hash() == h
        play(work._core, [], end)
        assert work._core.get_state_hash() == want

    # a normal game refuses the file and keeps running untouched
    monkeypatch.delenv(F.ENV_FLAG)
    plain = SimWorker(str(flow.SCENARIO), me)
    h0, running = plain._core.get_state_hash(), plain._core
    assert plain._try_load(str(saved[0][0]), me, 1) is None
    assert plain._core is running and running.get_state_hash() == h0 and running.state.m5b_frontier == {}


@pytest.mark.parametrize("name", ["scenario_1836.json", "scenario_1957.json", "scenario_2035.json", "m1_scenario.json"])
def test_no_ordinary_game_carries_either_family(name):
    st = SimulationCore.load_scenario(flow.SCENARIO.parent / name, seed=1000).state
    assert st.m5b_frontier == {} and not any(c.startswith(F.CODE_PREFIX) for c in st.region_idx_to_code)
    assert not np.isin([F.site_uid(b) for b in F.worlds()], st.region_uid).any()
