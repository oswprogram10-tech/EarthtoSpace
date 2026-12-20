"""ETS-M4-6: 1836 Belgium playable pilot (opt-in). The default six-country 1836 scenario stays byte for byte.

Flow covered headless: pilot scenario -> BEL as the player -> people, jobs, production and the market with the AI
running the other six -> weeks of play -> save, load, continue = the uninterrupted run. Map identity: the eight
read-only binding states (86 pieces) keep their codes and permanent uids; the simulation owns only base provinces
that are wholly Belgian (no other owner's piece is covered). Saves go to pytest's tmp_path only.
"""

from __future__ import annotations

import json
import os
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "data" / "scenario_1836.json"
PILOT = ROOT / "data" / "scenario_1836_belgium_pilot.json"
DATA = ROOT / "data" / "history" / "1836" / "belgium_pilot.json"
BINDING = ROOT / "assets" / "maps" / "history" / "bindings" / "EUR" / "state_binding_1836.json"
WHOLE_BASES = {"hist1836.EUR.BEL_ANTWERP": [286], "hist1836.EUR.BEL_BRABANT": [280, 281, 288],
               "hist1836.EUR.BEL_EAST_FLANDERS": [284], "hist1836.EUR.BEL_LIMBURG": [279],
               "hist1836.EUR.BEL_HAINAUT": [], "hist1836.EUR.BEL_LIEGE": [], "hist1836.EUR.BEL_NAMUR": [],
               "hist1836.EUR.BEL_WEST_FLANDERS": []}
MIXED_BASES = {278, 282, 283, 285, 287, 2304, 2962}


def _json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def default():
    return _json(DEFAULT)


@pytest.fixture(scope="module")
def pilot():
    return _json(PILOT)


@pytest.fixture(scope="module")
def binding_bel():
    return [s for s in _json(BINDING)["states"] if s["entity_key"] == "BELGIUM"]


# ------------------------------------------------------------------ files and identities

def test_files_on_disk_are_the_current_builds():
    import tools.build_scenario_1836 as b

    assert DEFAULT.read_text(encoding="utf-8") == json.dumps(b.build(), ensure_ascii=False, indent=1) + "\n"
    assert PILOT.read_text(encoding="utf-8") == json.dumps(b.build(belgium_pilot=True), ensure_ascii=False, indent=1) + "\n"


def test_default_scenario_has_no_pilot(default):
    assert [c["code"] for c in default["countries"]] == ["BRZ", "DEI", "FRA", "GBR", "PRU", "USA"]
    assert "m46_belgium_pilot" not in default
    assert not any("BEL_" in r["code"] for r in default["regions"])


def test_binding_is_eight_readonly_states_of_86_pieces(binding_bel):
    from game.history import belgium_pilot as bp

    assert {s["code"]: s["region_uid"] for s in binding_bel} == bp.STATE_UIDS
    assert sum(len(s["piece_uids"]) for s in binding_bel) == 86
    assert {s["link"] for s in binding_bel} == {"readonly"}
    for s in binding_bel:  # the permanent uid is the loader's own rule for the code
        assert s["region_uid"] == (zlib.crc32(s["code"].encode("utf-8")) & 0x7FFFFFFF)


def test_pilot_keeps_every_default_id(default, pilot):
    assert pilot["countries"][:6] == default["countries"]
    assert pilot["markets"][:6] == default["markets"]
    assert pilot["regions"][: len(default["regions"])] == default["regions"]
    assert pilot["edges"][: len(default["edges"])] == default["edges"]
    assert pilot["map_markers"][: len(default["map_markers"])] == default["map_markers"]
    for code, provs in default["geography"]["region_provinces"].items():
        assert pilot["geography"]["region_provinces"][code] == provs
    assert pilot["scenario_id"] == "scenario_1836_belgium_pilot" and default["scenario_id"] == "scenario_1836"
    bel = pilot["countries"][6]
    assert bel["code"] == "BEL" and bel["id"] == 6 and pilot["markets"][6]["code"] == "market_bel"


def test_footprint_is_the_exact_piece_membership_and_covers_no_other_owner(pilot, binding_bel):
    blk = pilot["m46_belgium_pilot"]["states"]
    assert {c: sorted(s["piece_uids"]) for c, s in blk.items()} == {s["code"]: sorted(s["piece_uids"]) for s in binding_bel}
    assert {c: s["sim_base_uids"] for c, s in blk.items()} == WHOLE_BASES
    rp = pilot["geography"]["region_provinces"]
    owned = {u for us in rp.values() for u in us}
    assert not (owned & MIXED_BASES), "a base province shared with another owner was claimed"
    assert {c: rp.get(c, []) for c in WHOLE_BASES} == WHOLE_BASES
    bel_markers = [m for m in pilot["map_markers"] if m.get("owner") == "BEL"]
    assert [(m["kind"], m["region"]) for m in bel_markers] == [("capital", "hist1836.EUR.BEL_BRABANT")]
    assert bel_markers[0]["province_uid"] in WHOLE_BASES["hist1836.EUR.BEL_BRABANT"]


def test_whole_bases_hold_only_belgian_pieces(binding_bel):
    """Against the shipped 1836 layer: every land piece of a claimed base is in that same Belgian state."""
    from game.geo.schema import KIND_CODE, load_geo
    from game.geo.world1836 import load_world_layer

    geo, uid_map = load_geo(ROOT / "assets" / "maps" / "earth")
    layer = load_world_layer(geo, uid_map, ROOT / "assets" / "maps" / "history" / "world_1836")
    state_of = {u: s["code"] for s in binding_bel for u in s["piece_uids"]}
    lg = layer.geo
    for code, bases in WHOLE_BASES.items():
        for bu in bases:
            kids = [int(lg.province_uid[d]) for d in layer.children_of_base(int(geo.dense_of([bu])[0])).tolist()
                    if int(lg.province_kind[d]) == KIND_CODE["land"]]
            assert kids and {state_of.get(u) for u in kids} == {code}
    for bu in MIXED_BASES:
        kids = [int(lg.province_uid[d]) for d in layer.children_of_base(int(geo.dense_of([bu])[0])).tolist()
                if int(lg.province_kind[d]) == KIND_CODE["land"]]
        assert None in {state_of.get(u) for u in kids}, f"base {bu} is not mixed"


def test_population_is_the_sourced_1836_table_and_checked_against_both_series(pilot):
    data = _json(DATA)
    ppu = 10
    rows = {r["code"]: r for r in pilot["regions"]}
    for s in data["states"]:
        pop = s["population"]
        assert pop["status"] == "sourced" and pop["date"] == "1836-01-01" and pop["source"]
        units = sum(p["size"] for p in rows[s["code"]]["pops"])
        # the builder rounds each of the six profession cohorts (the same rule as the six countries)
        assert abs(units - max(100, round(pop["value"] / ppu))) <= 6
        cmp_ = pop["comparison"]
        if s["group"] == "LIMBURG":  # post-partition 1846 only: no simple comparison
            assert cmp_["P1_1831"] is None and cmp_["within_P1_endpoints"] is None and pop["assumptions"]
        else:
            assert cmp_["P1_1831"] <= pop["value"] <= cmp_["P1_1846"] and cmp_["within_P1_endpoints"] is True
    assert sum(s["population"]["value"] for s in data["states"]) == 4208814 - 320478  # 1836 total less Luxembourg
    # the two official 1846 series differ by 1,877 people; neither is used for 1836
    assert 4337196 - 4335319 == 1877
    assert any("1,877" in u for u in data["population_records"]["unknowns"])


def test_no_unknown_value_is_used():
    import tools.build_scenario_1836 as b

    data = _json(DATA)
    assert all(v["status"] == "unknown" for v in data["pop_v2_shares"].values())
    with pytest.raises(SystemExit):
        b._pilot_value({"status": "unknown"}, "x")
    assert set(data["laws"]) == {"A01", "A03", "A04", "A08", "A09", "A10", "A11", "B06"}
    assert all(v["status"] == "sourced" and v["basis"] for v in data["laws"].values())


# ------------------------------------------------------------------ the loaded game

def test_loaded_identities():
    from game.core.engine import SimulationCore
    from game.history import belgium_pilot as bp

    d = SimulationCore.load_scenario(str(DEFAULT)).state
    st = SimulationCore.load_scenario(str(PILOT)).state
    bel = st.country_code_to_idx["BEL"]
    assert int(st.country_uid[bel]) == 13
    for code, i in d.country_code_to_idx.items():
        assert int(st.country_uid[st.country_code_to_idx[code]]) == int(d.country_uid[i])
    uid_of = dict(zip(st.region_idx_to_code, st.region_uid.tolist()))
    for code, i in d.region_code_to_idx.items():
        assert uid_of[code] == int(d.region_uid[i])
    assert {c: uid_of[c] for c in bp.STATE_CODES} == bp.STATE_UIDS
    assert set(d.pop_uid.tolist()) <= set(st.pop_uid.tolist())
    assert set(d.bldg_uid.tolist()) <= set(st.bldg_uid.tolist())
    for code in bp.STATE_CODES:  # every pilot state is owned by BEL and has people, a farm and a market
        r = st.region_code_to_idx[code]
        assert int(st.region_owner_country_id[r]) == bel
        assert int(st.pop_size[st.pop_region_id == r].sum()) > 0
        assert np.any(st.bldg_region_id == r)
    # the province rows the simulation owns are exactly the whole bases
    for code, bases in WHOLE_BASES.items():
        r = st.region_code_to_idx[code]
        assert sorted(st.province_uid[st.province_region_id == r].tolist()) == bases


def _ai_week(core, player: int) -> None:
    from game.ai import evaluate_all_ai_countries
    from game.population import income_ledger as IL
    from game.population import movement_ledger as ML

    n_c = int(core.state.country_id.shape[0])
    ai = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != player])
    if ai:
        core.enqueue_commands(ai)
    m0 = core.state.total_system_money()
    core.step_week()
    st = core.state
    assert abs(st.total_system_money() - m0) <= 1e-6 * max(1.0, m0)
    assert IL.check(st) == []
    assert ML.check(st) == []


@pytest.fixture(scope="module")
def played(tmp_path_factory):
    """BEL as the player, the AI for the other six. 6 weeks, save at week 3, load, 3 more weeks."""
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    core = SimulationCore.load_scenario(str(PILOT))
    st = core.state
    bel = st.country_code_to_idx["BEL"]
    mkt = int(np.nonzero(st.market_owner_country_id == bel)[0][0])
    regs = [st.region_code_to_idx[c] for c in WHOLE_BASES]
    start = {"pops": int(st.pop_size[np.isin(st.pop_region_id, regs)].sum())}
    routes = set()
    for _ in range(3):
        _ai_week(core, bel)
        for i in np.flatnonzero((st.route_active == 1) & ((st.route_exporter_market == mkt) | (st.route_importer_market == mkt))):
            routes.add((int(st.route_exporter_market[i]), int(st.route_importer_market[i]), int(st.route_good_id[i])))
    path = tmp_path_factory.mktemp("m46") / "bel_w3.sav"
    save_simulation(core, path)
    h3 = core.state.compute_state_hash()
    for _ in range(3):
        _ai_week(core, bel)
    loaded = load_simulation(str(path))
    after_load = loaded.state.compute_state_hash()
    for _ in range(3):
        _ai_week(loaded, bel)
    return {"core": core, "loaded": loaded, "bel": bel, "mkt": mkt, "regs": regs, "start": start, "routes": routes,
            "h3": h3, "after_load": after_load}


def test_people_jobs_production_and_market(played):
    st, bel, mkt, regs = played["core"].state, played["bel"], played["mkt"], played["regs"]
    pops = np.isin(st.pop_region_id, regs)
    blds = np.isin(st.bldg_region_id, regs)
    assert int(st.pop_size[pops].sum()) >= 0.98 * played["start"]["pops"]
    assert int(st.bldg_employed_by_prof[blds].sum()) > 0
    assert float(st.bldg_employment_ratio[blds].mean()) > 0.5
    assert float(st.market_sell_orders[mkt].sum()) > 0.0 and float(st.market_buy_orders[mkt].sum()) > 0.0
    for r in regs:  # every state, not the sum: none lost its people
        assert int(st.pop_size[st.pop_region_id == r].sum()) > 0
    # the existing market links BEL to another country: an AI importer opens a route from the BEL market
    assert any(e == mkt and i != mkt for e, i, _g in played["routes"]), played["routes"]


def test_ai_runs_the_others_and_not_the_player(played):
    from game.ai import evaluate_all_ai_countries

    core, bel = played["core"], played["bel"]
    n_c = int(core.state.country_id.shape[0])
    cmds = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != bel])
    assert all(int(getattr(c, "country_id", -1)) != bel for c in cmds)


def test_save_load_continues_identically(played):
    assert played["after_load"] == played["h3"]
    assert played["loaded"].state.compute_state_hash() == played["core"].state.compute_state_hash()


def test_same_seed_same_hash():
    from game.core.engine import SimulationCore

    a = SimulationCore.load_scenario(str(PILOT))
    b = SimulationCore.load_scenario(str(PILOT))
    bel = a.state.country_code_to_idx["BEL"]
    for _ in range(2):
        _ai_week(a, bel)
        _ai_week(b, bel)
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


@pytest.mark.parametrize("flag", ["pol21", "farm_pilot", "treaty_pilot", "relief_pilot", "civil_journal"])
def test_other_experiments_refuse_the_pilot(flag):
    """The pilot has its own scenario id: an explicit request for an 1836/1957 experiment is refused."""
    from game.core.engine import SimulationCore

    with pytest.raises(Exception):
        SimulationCore.load_scenario(str(PILOT), **{flag: True})


def test_politics_experiment_env_is_ignored_for_the_pilot(monkeypatch):
    from game.core.engine import SimulationCore

    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    assert not SimulationCore.load_scenario(str(PILOT)).state.pol21


# ------------------------------------------------------------------ opt-in surfaces

def test_start_dialog_offers_the_pilot_only_when_opted_in(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.country_select import CountrySelectDialog

    monkeypatch.delenv("ETS_M46_BELGIUM_PILOT", raising=False)
    d = CountrySelectDialog(scenario_path=ROOT / "data" / "scenario_2035.json")
    names = [Path(d._scen_combo.itemData(i)).name for i in range(d._scen_combo.count())]
    assert "scenario_1836_belgium_pilot.json" not in names and "scenario_1836.json" in names
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    d = CountrySelectDialog(scenario_path=ROOT / "data" / "scenario_2035.json")
    i = [Path(d._scen_combo.itemData(k)).name for k in range(d._scen_combo.count())].index("scenario_1836_belgium_pilot.json")
    d._scen_combo.setCurrentIndex(i)
    tags = [d._list.item(k).text().split("]")[0].lstrip("[") for k in range(d._list.count())]
    assert tags[-1] == "BEL" and len(tags) == 7
    d._list.setCurrentRow(6)
    d._accept_selected()
    assert d.selected_country_id == 6 and d.selected_scenario_path.name == "scenario_1836_belgium_pilot.json"


def test_pilot_save_opens_only_in_an_opted_in_session(monkeypatch):
    from game.history import belgium_pilot as bp

    monkeypatch.delenv("ETS_M46_BELGIUM_PILOT", raising=False)
    assert bp.load_refusal({"BEL": 6, "PRU": 4}) == bp.REFUSE_LOAD_KO
    assert bp.load_refusal({"PRU": 4}) == ""
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    assert bp.load_refusal({"BEL": 6}) == ""


def test_bindings_link_only_matching_pilot_rows():
    from game.geo.state_bindings import BoundState, YearBindings
    from game.history import belgium_pilot as bp

    rows = (BoundState(397321009, "hist1836.EUR.BEL_ANTWERP", "안트베르펜", "BELGIUM", "state", "readonly", "", "EUR", 7, 1.0),
            BoundState(1288709171, "hist1836.EUR.NLD_DRENTHE", "드렌터", "NETHERLANDS", "state", "readonly", "", "EUR", 9, 1.0))
    yb = YearBindings(1836, rows, np.zeros(1, dtype=np.int32), {})
    assert bp.promote_bindings(yb, {"hist1836.PRU_POSEN": 110298831}) is yb  # default game: nothing changes
    out = bp.promote_bindings(yb, {"hist1836.EUR.BEL_ANTWERP": 397321009})
    assert [s.link for s in out.states] == ["game", "readonly"] and [s.link for s in yb.states] == ["readonly", "readonly"]
    assert bp.promote_bindings(yb, {"hist1836.EUR.BEL_ANTWERP": 5}).states[0].link == "readonly"  # uid must match


def test_real_bindings_load_and_link_in_a_pilot_game():
    """The window's path (MainWindow._year_bindings) on the shipped files: without the pilot rule a pilot game's
    bindings would be refused (uid clash); with it they load, the eight rows open the play regions, every other
    row is as before, and a default game's bindings are unchanged."""
    from game.core.engine import SimulationCore
    from game.geo.schema import load_geo
    from game.geo.state_bindings import try_load_year_bindings
    from game.geo.world1836 import load_world_layer
    from game.geo.world_display import layer_for_year, try_load_world_display
    from game.history import belgium_pilot as bp

    geo, uid_map = load_geo(ROOT / "assets" / "maps" / "earth")
    layer = load_world_layer(geo, uid_map, ROOT / "assets" / "maps" / "history" / "world_1836")
    display, why = try_load_world_display(layer, 1836)
    assert display is not None, why
    ylayer = layer_for_year(layer, display, geo)

    def codes_of(path):
        st = SimulationCore.load_scenario(str(path)).state
        return {str(c): int(u) for c, u in zip(st.region_idx_to_code, st.region_uid.tolist())}

    dcodes, pcodes = codes_of(DEFAULT), codes_of(PILOT)
    base, why = try_load_year_bindings(ylayer, display, 1836, game_codes=dcodes, reserved_uids=set(dcodes.values()))
    assert base is not None, why
    assert bp.promote_bindings(base, dcodes) is base
    clash, why = try_load_year_bindings(ylayer, display, 1836, game_codes=pcodes, reserved_uids=set(pcodes.values()))
    assert clash is None and "collides" in why
    b, why = try_load_year_bindings(ylayer, display, 1836, game_codes=pcodes,
                                    reserved_uids=set(pcodes.values()) - bp.promoted_uids(pcodes))
    assert b is not None, why
    pb = bp.promote_bindings(b, pcodes)
    linked = {s.code for s in pb.states if s.link == "game"} - {s.code for s in base.states if s.link == "game"}
    assert linked == set(bp.STATE_CODES)
    assert [(s.code, s.region_uid, s.pieces) for s in pb.states] == [(s.code, s.region_uid, s.pieces) for s in base.states]
    assert np.array_equal(pb.state_of_dense, base.state_of_dense)
