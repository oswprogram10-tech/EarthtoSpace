"""Trade routes and closed launch windows: one route per (exporter, importer, good), one cargo per route and week,
nothing leaves in a closed window, and a route opened in a closed window waits for the window (it is not cancelled).
These pin what the game already does; the rules themselves are unchanged (docs/m5b_route_window_r1_report.md)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import game.core.engine as engine
from game.ai.controller import evaluate_all_ai_countries
from game.core.commands import OpenTradeRouteCommand
from game.core.constants import ESCROW_IN_TRANSIT, GOOD_ID_BY_CODE, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.economy.escrow import stage1_clear_escrows
from game.economy.market import compute_phase_penalty, stage4_clear_markets_and_trade
from tests.test_m36_regressions import _build_3hop_chain_state

ROOT = Path(__file__).resolve().parents[1]
ICE = GOOD_ID_BY_CODE["goods.water_ice"]
MARS_WEEKS, MARS_OFFSET = 112, 12  # the Earth-Mars window of both space starts


def _closed(week: int) -> bool:
    return compute_phase_penalty(week, MARS_OFFSET, MARS_WEEKS) >= 0.35


def _keys(st) -> list[tuple[int, int, int]]:
    return [
        (int(st.route_exporter_market[i]), int(st.route_importer_market[i]), int(st.route_good_id[i]))
        for i in np.flatnonzero(st.route_active == 1)
    ]


def _open(core: SimulationCore, *countries: int, src: int, dst: int, good: int, emergency: bool = False) -> list[str]:
    core.enqueue_commands([
        OpenTradeRouteCommand(country_id=c, source_market=src, target_market=dst, good_id=good,
                              is_import=c == dst, is_emergency=emergency)
        for c in countries
    ])
    core.apply_pending_commands()
    return [reason for _, reason in core.last_command_rejections]


def test_the_real_scenarios_still_have_the_112_week_mars_window():
    for name in ("1957", "2035"):
        st = SimulationCore.load_scenario(str(ROOT / f"data/scenario_{name}.json"), seed=42).state
        assert (MARS_WEEKS, MARS_OFFSET) in set(zip(st.edge_synodic_weeks.tolist(), st.edge_window_offset.tolist()))


def test_the_same_route_cannot_be_opened_twice_in_a_closed_window_nor_after_loading(tmp_path: Path):
    """Exporter and importer ask in one week, again in later closed weeks, and again after save and load."""
    core = SimulationCore.load_scenario(str(ROOT / "data/scenario_1957.json"), seed=42)
    steel, week = GOOD_ID_BY_CODE["goods.steel"], 40
    assert _closed(week)
    core.state.current_week = week
    owners = [int(c) for c in core.state.market_owner_country_id[:2]]
    assert _open(core, *owners, src=1, dst=0, good=steel) == ["DUPLICATE_TRADE_ROUTE"]
    assert _keys(core.state).count((1, 0, steel)) == 1
    slot = int(np.flatnonzero((core.state.route_active == 1) & (core.state.route_good_id == steel))[0])
    volume = float(core.state.route_volume[slot])

    assert _open(core, *owners, src=1, dst=0, good=steel, emergency=True) == ["DUPLICATE_TRADE_ROUTE"] * 2
    core = load_simulation(save_simulation(core, tmp_path / "waiting.sav"))
    assert _open(core, *owners, src=1, dst=0, good=steel) == ["DUPLICATE_TRADE_ROUTE"] * 2
    assert _keys(core.state).count((1, 0, steel)) == 1
    assert float(core.state.route_volume[slot]) == volume, "a refused request must not touch the waiting route"


def test_a_route_opened_in_a_closed_window_waits_and_sails_when_it_opens():
    core = _build_3hop_chain_state()
    st = core.state
    st.edge_synodic_weeks[0], st.edge_window_offset[0] = MARS_WEEKS, MARS_OFFSET
    first_open = next(w for w in range(40, 40 + MARS_WEEKS) if not _closed(w))
    assert first_open > 41
    treasury = st.country_treasury.copy()
    for week in range(40, first_open):
        st.current_week = week
        stage1_clear_escrows(st)
        stage4_clear_markets_and_trade(st)
        assert _keys(st).count((0, 3, ICE)) == 1, "a waiting route is neither cancelled nor issued again"
        assert not np.any(st.escrow_status == ESCROW_IN_TRANSIT)
        np.testing.assert_array_equal(st.country_treasury, treasury)

    stock = float(st.region_stockpile[0, ICE - STOCKPILE_OFFSET])
    st.current_week = first_open
    stage1_clear_escrows(st)
    stage4_clear_markets_and_trade(st)
    sent = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id == ICE))
    assert sent.size == 1, "the window opens: exactly one cargo for the one route"
    i = int(sent[0])
    assert 0.0 < float(st.escrow_qty[i]) <= float(st.edge_capacity_max.min())
    assert stock - float(st.region_stockpile[0, ICE - STOCKPILE_OFFSET]) == pytest.approx(float(st.escrow_qty[i]))
    assert float(st.escrow_eta_week[i]) == first_open + int(st.edge_transit_weeks[0])
    assert float(treasury.sum() - st.country_treasury.sum()) == pytest.approx(float(st.escrow_amount_money[i]))


@pytest.mark.parametrize("ai", [True, False])
def test_2035_routes_and_cargo_stay_single_across_windows_and_a_resume(ai: bool, tmp_path: Path, monkeypatch):
    core = SimulationCore.load_scenario(str(ROOT / "data/scenario_2035.json"), seed=777)
    ids, stage4, watching, left = list(range(6)), engine.stage4_clear_markets_and_trade, [True], [0]

    def watched(st, *a, **k):
        first = int(st.escrow_next_cargo_id)
        assert len(_keys(st)) == len(set(_keys(st))), "duplicate route after the commands"
        result = stage4(st, *a, **k)
        if watching[0]:
            keys = _keys(st)
            assert len(keys) == len(set(keys)), "duplicate route after the weekly trade step"
            assert not any((b, a_, g) in set(keys) for a_, b, g in keys), "the same good both ways"
            pairs = []
            for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= first)):
                e = int(st.escrow_path_edges[i, 0])
                assert compute_phase_penalty(
                    int(st.current_week), int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])
                ) < 0.35, "a cargo left in a closed window"
                if st.escrow_buyer_entity_id[i] != st.escrow_seller_entity_id[i]:
                    pairs.append((int(st.region_market_id[st.escrow_origin_region[i]]),
                                  int(st.region_market_id[st.escrow_dest_region[i]]), int(st.escrow_good_id[i])))
                left[0] += 1
            assert len(pairs) == len(set(pairs)), "one route sent two cargoes in one week"
        return result

    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", watched)
    money = core.state.total_system_money()
    for week in range(1, 121):
        if week == 60:
            digest = core.get_state_hash()
            watching[0] = False  # loading plays a trial week of its own
            core = load_simulation(save_simulation(core, tmp_path / "mid.sav"))
            watching[0] = True
            assert core.get_state_hash() == digest
            assert np.any(core.state.escrow_status == ESCROW_IN_TRANSIT)
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
        core.step_week()
        st = core.state
        moving = st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT].tolist()
        assert len(moving) == len(set(moving)), "one cargo number on two cargoes"
        money += float(st.tick_money_minted) - float(st.tick_money_burned)
        assert st.total_system_money() == pytest.approx(money, abs=1e-3)
    assert left[0] > 100
