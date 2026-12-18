"""ETS-M44-CUSTOMS-FIX P1: the customs union on real 1836 routes, not only on synthetic states.

1. The review's observation, checked route by route: in the default AI run every international departure is a
   strategic good (grain, packaged food: regional stocks, technically excluded from the union), and no general
   good ever has an exporter with a surplus and an importer with an unmet need on the same connected pair.
2. A real path with player commands only (no data, policy or scope change): FRA, the player, in a union with PRU
   expands steel-hungry buildings; FRA runs short of iron and steel and general-good routes form. PRU->FRA is an
   internal leg (no export duty, the waived duty booked once, every cargo's free part recorded and exempt on
   arrival); GBR/BRZ/DEI/USA->FRA arrivals pay the common external tariff (CET, synthetic 12.5 %). Without the
   union no PRU->FRA general route forms in the same run.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

import game.core  # noqa: F401  (import order)
from game.ai.controller import evaluate_all_ai_countries
from game.core.commands import BuildModuleCommand, CustomsUnionActionCommand, ProposeCustomsUnionCommand
from game.core.constants import GENERAL_GOOD_END, LAW_SLOT_TRADE, STRATEGIC_MARKET_START
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.diplomacy import customs_union as CU
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F
from game.economy.market import _trade_law_tariffs

S1836 = "data/scenario_1836.json"
KINDS = ("building.construction_sector", "building.earth_farm", "building.earth_mine")  # steel materials only


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def _core(seed: int, player: str) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, treaty_pilot=True)
    core.set_player_country(list(core.state.country_idx_to_code).index(player))
    return core


def _step(core, cmds=()) -> list[tuple]:
    """One week with the AI on for every other country; returns this week's international departures
    (week, exporter, importer, good, qty, cargo id, slot)."""
    st = core.state
    codes = list(st.country_idx_to_code)
    core.enqueue_commands(list(cmds))
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(),
                                                    [c for c in range(len(codes)) if c != core.player_country_id]))
    nxt0 = int(st.escrow_next_cargo_id)
    m0 = st.total_system_money()
    core.step_week()
    assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned,
                                                    rel=1e-9, abs=1e-3)
    assert T.errors(st) == []
    out = []
    for s in range(st.escrow_status.shape[0]):
        cid = int(st.escrow_cargo_id[s])
        if cid >= nxt0 and cid > 0:
            co = int(st.region_owner_country_id[int(st.escrow_origin_region[s])])
            cd = int(st.region_owner_country_id[int(st.escrow_dest_region[s])])
            if co != cd:
                out.append((int(st.current_week) - 1, codes[co], codes[cd], int(st.escrow_good_id[s]),
                            float(st.escrow_qty[s]), cid, s))
    return out


@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_default_1836_international_departures_are_all_strategic_and_no_general_route_can_form(seed):
    """Player PRU, union PRU+FRA+USA in force, AI on, 80 weeks (the review's setting): every international
    departure is a strategic good, and on every connected cross-border pair no general good ever had an exporter
    surplus and an importer need in the same week (the route bootstrap's own preconditions)."""
    core = _core(seed, "PRU")
    st = core.state
    ix = list(st.country_idx_to_code).index
    pru, fra, usa = ix("PRU"), ix("FRA"), ix("USA")
    owner = st.market_owner_country_id
    n_m = int(st.market_id.shape[0])
    deps, both = [], 0
    for w in range(80):
        cmds = []
        if w == 0:
            cmds = [ProposeCustomsUnionCommand(pru, (fra, usa), CU.CET_DEFAULT, (), (), 2, 260)]
        elif w == 1:
            cmds = [CustomsUnionActionCommand(c, 1, "cu_sign") for c in (fra, usa)]
        elif w == 2:
            cmds = [CustomsUnionActionCommand(c, 1, "cu_ratify") for c in (pru, fra, usa)]
        deps += _step(core, cmds)
        sup, dem = st.market_sell_orders, st.market_buy_orders
        for a in range(n_m):
            for b in range(n_m):
                if owner[a] == owner[b]:
                    continue
                for g in range(GENERAL_GOOD_END):
                    if sup[a, g] - min(sup[a, g], dem[a, g]) >= 1.0 and dem[b, g] - sup[b, g] > 0.0:
                        both += 1
    assert CU.block(st)["unions"][0]["status"] == CU.IN_FORCE
    assert len(deps) == 163 and all(d[3] >= STRATEGIC_MARKET_START for d in deps)
    assert both == 0
    u = CU.block(st)["unions"][0]
    assert u["cet_total"] == 0.0 and u["waived_total"] == 0.0 and u["union_qty_total"] == 0.0


def _fra_run(seed: int, weeks: int, union: bool, save_at: int = -1, tmp_path=None):
    core = _core(seed, "FRA")
    st = core.state
    codes = list(st.country_idx_to_code)
    ix = codes.index
    fra, pru = ix("FRA"), ix("PRU")
    regions = [int(r) for r in np.nonzero(st.region_owner_country_id == fra)[0]]
    weekly = []
    for w in range(weeks):
        cmds = []
        if union and w == 0:
            cmds.append(ProposeCustomsUnionCommand(fra, (pru,), CU.CET_DEFAULT, (), (), 2, 260))
        if union and w == 2:
            cmds.append(CustomsUnionActionCommand(fra, 1, "cu_ratify"))  # PRU (AI) signs and ratifies itself
        if w >= 3:
            cmds += [BuildModuleCommand(fra, r, k) for r in regions for k in KINDS]
        if w == save_at:
            p = save_simulation(core, tmp_path / "mid.sav")
            resumed = load_simulation(p, experiment=context_of(core))
            assert resumed.state.compute_state_hash() == st.compute_state_hash()
            core, st = resumed, resumed.state
        deps = _step(core, cmds)
        gen = [d for d in deps if d[3] < STRATEGIC_MARKET_START]
        internal = [d for d in gen if d[1] == "PRU" and d[2] == "FRA"]
        b = CU.block(st)
        _ok, pru_exp_rate, _ = _trade_law_tariffs(int(st.country_laws[pru, LAW_SLOT_TRADE]))  # the law this week
        expected_waived = sum(q * float(st.market_current_price[int(st.region_market_id[int(st.escrow_origin_region[s])]), g])
                              * pru_exp_rate for _w, _a, _b, g, q, _cid, s in internal)
        weekly.append({"gen": gen, "internal": internal, "expected_waived": expected_waived,
                       "block": copy.deepcopy(b) if b else None})
    return core, weekly


@pytest.mark.parametrize("seed", [42, 1000])
def test_real_general_routes_settle_through_the_union(seed):
    core, weekly = _fra_run(seed, 40, union=True)
    st = core.state
    internal = [d for wk in weekly for d in wk["internal"]]
    external_into_fra = [d for wk in weekly for d in wk["gen"] if d[2] == "FRA" and d[1] != "PRU"]
    assert internal and external_into_fra  # both kinds of real general-good legs exist
    assert not [d for wk in weekly for d in wk["gen"] if d[2] == "PRU"]  # PRU imports no general good here
    sent = 0.0
    for wk in weekly:
        b = wk["block"]
        if b is None:
            continue
        cargo = {x[0]: x for x in b["cargo"]}
        for _w, _a, _b, _g, q, cid, _s in wk["internal"]:
            # every internal-leg cargo carries its composition; PRU's pool holds no external arrival -> all free
            assert cargo[cid][1:] == [1, pytest.approx(q), 0.0]
            sent += q
        impl = [r for r in b["ledger"] if r["event"] == "IMPLEMENTED" and r["week"] == int(b[CU.MEASURED]["week"])]
        if impl:
            # the export duty PRU did not collect on this week's internal legs, booked once (never as bilateral)
            assert impl[0]["data"]["waived"] == pytest.approx(wk["expected_waived"], rel=1e-9, abs=1e-9)
            rows = b[CU.MEASURED]["rows"]
            assert impl[0]["data"]["cet"] == pytest.approx(sum(r[2] for r in rows), abs=1e-9)
    b = CU.block(st)
    u = b["unions"][0]
    in_transit_free = sum(x[2] for x in b["cargo"])
    assert u["union_qty_total"] + in_transit_free == pytest.approx(sent)  # free arrivals = internal cargo
    assert u["cet_total"] > 0.0  # GBR/BRZ/DEI/USA iron and steel bought in FRA paid the CET
    assert u["waived_total"] > 0.0


def test_without_the_union_no_internal_leg_forms_in_the_same_run():
    _core_, weekly = _fra_run(1000, 40, union=False)
    gen = [d for wk in weekly for d in wk["gen"]]
    assert gen and not [d for d in gen if d[1] == "PRU" and d[2] == "FRA"]


def test_real_path_save_resume_with_internal_cargo_in_transit(tmp_path):
    a, wa = _fra_run(1000, 40, union=True)
    b, wb = _fra_run(1000, 40, union=True, save_at=30, tmp_path=tmp_path)
    assert wa[29]["block"]["cargo"]  # cargo with a recorded composition was in transit at the save
    assert b.state.compute_state_hash() == a.state.compute_state_hash()
    assert CU.block(b.state) == CU.block(a.state)
