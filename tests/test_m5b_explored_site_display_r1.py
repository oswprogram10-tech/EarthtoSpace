"""ETS-M5B-EXPLORED-SITE-DISPLAY-R1: five screens still showed the scenario's "(미탐사)" label after the real exploration.

The Bennu start (BRZ) names its base "근지구 소행성 베누 (미탐사)". After the exploration the title, the overview and the map
dropped the label (game.core.display_names.region_display_name), but five places read the raw name list:
the region detail logistics table, the market panel's orbital logistics and launch windows, the in-transit cargo
destination and the owner's colony independence table (state_diff edges, windows, in-transit cargo, colonies).
They now use the same display-only helper. The exploration flag, ids, owners, the scenario's name list, the save, the AI
and the economy are untouched, and another country's unexplored site stays hidden as before.

The flow is the one played on Windows: the start (unexplored) -> the real exploration mission -> cargo on the way ->
save -> reopen.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

import game.core.engine  # noqa: F401  (import order: engine before game.space, see HANDOFF)
from game.core.display_names import UNEXPLORED_TAG
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.space import missions as M
from game.space import settlement as S

SCEN = "data/scenario_2035.json"
NAME = "근지구 소행성 베누"


def _start() -> SimulationCore:
    core = SimulationCore.load_scenario(SCEN, seed=42, m5b_settlement=S.BENNU.variant)
    core.set_player_country(int(core.state.country_code_to_idx["BRZ"]))
    return core


def _explore_by_mission(core) -> None:
    """The existing mission code of mission.neo_survey_probe sets the saved flag (no shortcut)."""
    st = core.state
    spec = M.MISSION_SPECS["mission.neo_survey_probe"]
    st.active_missions.append({
        "country_id": int(core.player_country_id), "country_tag": "BRZ", "mission_id": spec.mission_id,
        "mission_name": spec.name, "safety_mode": "normal",
        "launch_site_id": int(st.region_code_to_idx["earth_brz_alcantara"]), "target_region_id": _bennu(st),
        "reliability": 1.0, "remaining_weeks": 1, "total_weeks": 1, "prestige_reward": float(spec.prestige_reward),
        "started_week": 0})
    for _ in range(3):
        core.step_week()
        if st.region_explored[_bennu(st)]:
            return
    raise AssertionError("the exploration mission did not finish")


def _bennu(st) -> int:
    return int(st.region_code_to_idx["neo_bennu"])


def _places(d, b: int) -> dict[str, list[str]]:
    """Every name the five places show for the base."""
    m = d.markets
    return {
        "edges": [n for e in m.edges if b in (e.from_region, e.to_region) for n in (e.from_name, e.to_name)],
        "windows": [w.route_name for w in m.windows if NAME in w.route_name],
        "cargo": [n for c in m.in_transit for n in (c.origin_name, c.dest_name) if NAME in n],
        "colonies": [c.region_name for c in d.politics.colonies if c.region_id == b],
    }


def _raw(st, r: int) -> str:
    return str(st.region_display_names[r])


def test_unexplored_start_keeps_its_label_and_the_foreign_hiding():
    core = _start()
    st = core.state
    b, brz, usa = _bennu(st), int(core.player_country_id), int(st.country_code_to_idx["USA"])
    assert _raw(st, b) == NAME + UNEXPLORED_TAG and st.region_explored[b] == 0
    core.step_week()
    core.step_week()  # two weeks, as the explored run below
    own, foreign = build_state_diff(core, brz), build_state_diff(core, usa)
    p = _places(own, b)
    assert p["edges"] and p["windows"] and p["colonies"] == [NAME + UNEXPLORED_TAG]
    assert all(UNEXPLORED_TAG in n for n in p["windows"] + p["colonies"]) and NAME + UNEXPLORED_TAG in p["edges"]
    # another country: the site itself stays hidden, its supplies are not listed, it is no colony of its
    assert foreign.regions[b].hidden is True and not own.regions[b].hidden
    # its cargo is listed only where the existing rule lists it (an end the player governs: the LEO hub), with the label
    leo = _raw(st, int(st.region_code_to_idx["earth_leo_hub"]))
    seen = [(c.origin_name, c.dest_name) for c in foreign.markets.in_transit if NAME in c.origin_name + c.dest_name]
    assert all(leo in pair and NAME + UNEXPLORED_TAG in pair for pair in seen)
    owned = {(int(st.escrow_origin_region[e]), int(st.escrow_dest_region[e])) for e in range(st.escrow_cargo_id.shape[0])
             if b in (int(st.escrow_origin_region[e]), int(st.escrow_dest_region[e]))
             and int(st.region_owner_country_id[int(st.escrow_origin_region[e])]) != usa
             and int(st.region_owner_country_id[int(st.escrow_dest_region[e])]) != usa}
    assert owned and not any(_raw(st, o) in pair and _raw(st, d) in pair for o, d in owned for pair in seen)
    assert not any(c.region_id == b for c in foreign.politics.colonies)
    # the route names it does see are the scenario's names, exactly as before this change
    for d in (own, foreign):
        for e in d.markets.edges:
            assert (e.from_name, e.to_name) == (_raw(st, e.from_region), _raw(st, e.to_region))


def test_after_the_real_exploration_all_five_places_drop_the_label_for_owner_and_foreigner():
    core = _start()
    st = core.state
    b, brz, usa = _bennu(st), int(core.player_country_id), int(st.country_code_to_idx["USA"])
    names0, owner0, codes0 = list(st.region_display_names), st.region_owner_country_id.copy(), list(st.region_idx_to_code)
    _explore_by_mission(core)
    core.step_week()  # the first supplies to the explored base are on their way
    h = core.get_state_hash()
    own, foreign = build_state_diff(core, brz), build_state_diff(core, usa)
    assert core.get_state_hash() == h  # the screen summary reads only
    p = _places(own, b)
    assert p["edges"] and p["windows"] and p["cargo"] and p["colonies"] == [NAME]
    assert all(UNEXPLORED_TAG not in n for v in p.values() for n in v)
    assert NAME in p["edges"] and all(n.endswith(NAME) for n in p["windows"])
    assert all(n == NAME for c in own.markets.in_transit for n in (c.dest_name,) if NAME in n)
    # the cargo status sentence names places as the route tables do (game.economy.cargo_eta)
    assert not any(NAME + UNEXPLORED_TAG in c.status + c.status_short for c in own.markets.in_transit)
    q = _places(foreign, b)  # explored: shown to everyone, by the existing rule, with the same name
    assert foreign.regions[b].hidden is False and q["edges"] and q["windows"]
    assert all(UNEXPLORED_TAG not in n for v in q.values() for n in v) and q["colonies"] == []
    # the same name as the title, overview and map already show
    assert own.regions[b].name == NAME and own.render_frame.node_names[b] == NAME
    # nothing else: the engine's names, ids and owners; every other region keeps its scenario name
    assert st.region_display_names == names0 and np.array_equal(st.region_owner_country_id, owner0)
    assert list(st.region_idx_to_code) == codes0 and int(st.region_owner_country_id[b]) == brz
    for e in own.markets.edges:
        for r, n in ((e.from_region, e.from_name), (e.to_region, e.to_name)):
            if r != b:
                assert n == _raw(st, r)


def test_the_names_survive_save_and_reopen(tmp_path):
    core = _start()
    st = core.state
    b, brz = _bennu(st), int(core.player_country_id)
    _explore_by_mission(core)
    core.step_week()
    before = _places(build_state_diff(core, brz), b)
    h = core.get_state_hash()
    again = load_simulation(save_simulation(core, tmp_path / "bennu.sav"), experiment=context_of(core))
    s2 = again.state
    assert again.get_state_hash() == h and s2.region_explored[b] == 1
    assert _raw(s2, b) == NAME + UNEXPLORED_TAG  # the saved name list keeps the scenario's original
    after = _places(build_state_diff(again, brz), b)
    assert after == before and all(UNEXPLORED_TAG not in n for v in after.values() for n in v)
    # an unexplored game saved and reopened still shows the label
    raw = load_simulation(save_simulation(_start(), tmp_path / "raw.sav"), experiment=context_of(core))
    assert all(UNEXPLORED_TAG in n for n in _places(build_state_diff(raw, brz), _bennu(raw.state))["colonies"])


def test_the_screens_show_it(tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.panels.market_logistics_panel import MarketLogisticsPanel
    from game.ui.panels.politics_panel import PoliticsPanel
    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _start()
    st = core.state
    b, brz = _bennu(st), int(core.player_country_id)

    def texts(d):
        ri, ml, po = RegionInspectorPanel(), MarketLogisticsPanel(), PoliticsPanel()
        ri.update_state(d)
        ri.set_selected_region(b)
        ml.update_state(d)
        po.update_state(d)

        def col(t, c):
            return [t.item(i, c).text() for i in range(t.rowCount()) if t.item(i, c) is not None]
        return {"region logistics": col(ri._log_table, 0), "orbital logistics": col(ml._edge_table, 0),
                "launch windows": col(ml._win_table, 0), "cargo destination": col(ml._cargo_table, 2),
                "colonies": col(po._colony_table, 0)}

    t0 = texts(build_state_diff(core, brz))
    assert all(any(NAME + UNEXPLORED_TAG in x for x in t0[k]) for k in ("region logistics", "orbital logistics",
                                                                        "launch windows", "colonies"))
    _explore_by_mission(core)
    core.step_week()
    t1 = texts(build_state_diff(core, brz))
    for k, v in t1.items():
        assert any(NAME in x for x in v), k
        assert not any(UNEXPLORED_TAG in x for x in v if NAME in x), (k, v)
    again = load_simulation(save_simulation(core, tmp_path / "s.sav"), experiment=context_of(core))
    assert texts(build_state_diff(again, brz)) == t1
