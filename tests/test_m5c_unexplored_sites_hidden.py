"""ETS-M5C-POLICY-UI-TRUTH-R1: another country's unexplored space site keeps its secrets on every normal screen. One rule,
the one the settlement page already uses (polity_foundation.site_shown): Earth, explored and own sites are open."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

from game.ai.controller import evaluate_all_ai_countries
from game.core import constants as K
from game.core.engine import SimulationCore
from game.core.state_diff import BarTelemetry, build_state_diff

ROOT = Path(__file__).resolve().parents[1]
CASES = [("scenario_2035", 0, {"neo_bennu"}), ("scenario_2035", 4, set()),
         ("scenario_1957", 0, {"earth_leo_hub", "asteroid_ceres"}),
         ("scenario_1957", 1, {"luna_shackleton", "mars_arcadia", "asteroid_ceres"}), ("scenario_1836", 0, set())]
EMPTY = BarTelemetry(0.0, 0.0, 0.0, 0.0, 0.0)


def _core(name: str, weeks: int = 0) -> SimulationCore:
    core = SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)
    for _ in range(weeks):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()
    return core


def _open_every_site(core) -> None:
    core.state.region_explored[:] = 1


@pytest.mark.parametrize("name, player, secret", CASES)
def test_only_foreign_unexplored_sites_are_emptied(name, player, secret):
    core = _core(name)
    diff = build_state_diff(core, player_country_id=player)
    assert {r.code for r in diff.regions if r.hidden} == secret
    _open_every_site(core)
    full = {r.region_id: r for r in build_state_diff(core, player_country_id=player).regions}
    for r in diff.regions:
        if not r.hidden:  # own, explored and Earth: the same as with every site open
            # an own unexplored site differs from the opened view only by the explored flag and its start-state "(미탐사)" name label
            from game.core.display_names import display_name

            assert dataclasses.replace(r, explored=True, name=display_name(r.name, True)) == full[r.region_id]
            continue
        assert (r.owner_country_id, r.owner_tag, r.market_id) == (-1, "", -1)
        assert (r.total_pop, r.weekly_deaths, r.turmoil, r.market_access) == (0, 0, 0.0, 0.0)
        assert r.buildings == r.pops == r.local_goods == ()
        assert {r.power, r.oxygen, r.water, r.thermal, r.habitation, r.shielding} == {EMPTY}
        # the place itself, by its scenario name: the start-state "(미탐사)" label is shown while it is unexplored and drops once it is
        # explored (game.core.display_names), so the hidden view is compared with the scenario's own name, not with the opened one
        assert (r.name, r.gravity_g) == (core.state.region_display_names[r.region_id], full[r.region_id].gravity_g)


@pytest.mark.parametrize("name, player, secret", [c for c in CASES if c[2]])
def test_warnings_stocks_cargo_and_map_leave_the_site_out(name, player, secret):
    core = _core(name, 12)
    st = core.state
    secret = {c for c in secret if not st.region_explored[st.region_code_to_idx[c]]}
    if not secret:
        pytest.skip("every site was explored in the meantime")
    rows = [st.region_code_to_idx[c] for c in secret]
    st.region_local_goods[rows, :, 3] = 0.9  # a crisis nobody outside may hear about
    e = int(np.flatnonzero(st.escrow_status == 0)[0])
    earth = [r for r in range(st.region_id.shape[0]) if st.region_layer[r] == K.LAYER_EARTH]
    foreign = next(r for r in earth if st.region_owner_country_id[r] != player)
    st.escrow_status[e], st.escrow_origin_region[e], st.escrow_dest_region[e] = K.ESCROW_IN_TRANSIT, foreign, rows[0]
    st.escrow_good_id[e], st.escrow_qty[e], st.escrow_cargo_id[e] = K.STOCKPILE_OFFSET, 7.0, 900001
    names = {st.region_display_names[r] for r in rows}

    diff = build_state_diff(core, player_country_id=player)
    assert not {w.region_id for w in (*diff.outliner.life_support_warnings, *diff.alerts)} & set(rows)
    assert not {s.region_name for s in diff.markets.stockpiles} & names
    assert 900001 not in {c.cargo_id for c in diff.markets.in_transit}
    assert (diff.render_frame.region_owner_id[rows] == -1).all() and not (diff.render_frame.node_flags[rows] & 3).any()
    assert (diff.render_frame.node_lens_scalars[rows] == diff.render_frame.node_lens_scalars[rows[0]]).all()

    owner = build_state_diff(core, player_country_id=int(st.region_owner_country_id[rows[0]]))
    own = owner.regions[rows[0]]
    assert not own.hidden and own.oxygen.deficit_ratio == pytest.approx(0.9) and own.owner_country_id >= 0
    assert own.total_pop == 0 or rows[0] in {w.region_id for w in owner.alerts}


def test_the_players_own_cargo_to_such_a_site_stays_listed():
    core = _core("scenario_2035", 2)
    st = core.state
    bennu = st.region_code_to_idx["neo_bennu"]
    home = next(r for r in range(st.region_id.shape[0]) if st.region_owner_country_id[r] == 0)
    e = int(np.flatnonzero(st.escrow_status == 0)[0])
    st.escrow_status[e], st.escrow_origin_region[e], st.escrow_dest_region[e] = K.ESCROW_IN_TRANSIT, home, bennu
    st.escrow_good_id[e], st.escrow_qty[e], st.escrow_cargo_id[e] = K.STOCKPILE_OFFSET, 7.0, 0
    assert 0 in {c.cargo_id for c in build_state_diff(core, player_country_id=0).markets.in_transit}


def test_exploring_the_site_opens_it():
    core = _core("scenario_2035")
    r = core.state.region_code_to_idx["neo_bennu"]
    core.state.region_explored[r] = 1
    site = build_state_diff(core, player_country_id=0).regions[r]
    assert not site.hidden and site.owner_tag == "BRZ" and site.total_pop > 0 and site.buildings


def test_the_region_window_and_its_list_say_unexplored():
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance() or QApplication([])
    core = _core("scenario_2035", 1)
    site, own = core.state.region_code_to_idx["neo_bennu"], core.state.region_code_to_idx["luna_shackleton"]
    panel = RegionInspectorPanel()
    panel.update_state(build_state_diff(core, player_country_id=0))
    panel.set_selected_region(site)
    listed = [panel._region_combo.itemText(i) for i in range(panel._region_combo.count())]
    text = panel._overview_lbl.text()
    assert [t for t in listed if "[미탐사]" in t] == [f"[미탐사] {core.state.region_display_names[site]}"]
    assert "BRZ" not in text + panel.title_text() and "인구:" not in text and "알 수 없음" in text
    assert panel._space_strip.isHidden()
    assert panel._bldg_table.rowCount() == panel._pop_table.rowCount() == panel._local_table.rowCount() == 0
    panel.set_selected_region(own)  # and an open base right after it
    assert "소속:" in panel._overview_lbl.text() and "인구:" in panel._overview_lbl.text()
    assert not panel._space_strip.isHidden() and panel._bldg_table.rowCount() > 0
    panel.deleteLater()
    app.processEvents()
