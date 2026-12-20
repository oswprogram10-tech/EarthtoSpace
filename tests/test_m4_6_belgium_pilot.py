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
    foreign = bel_in_mixed = 0
    for bu in MIXED_BASES:
        kids = [int(lg.province_uid[d]) for d in layer.children_of_base(int(geo.dense_of([bu])[0])).tolist()
                if int(lg.province_kind[d]) == KIND_CODE["land"]]
        assert None in {state_of.get(u) for u in kids}, f"base {bu} is not mixed"
        foreign += sum(u not in state_of for u in kids)
        bel_in_mixed += sum(u in state_of for u in kids)
    # the unowned mixed bases keep 30 foreign pieces as they are (47 Belgian pieces share them; 39 are in whole bases)
    assert (foreign, bel_in_mixed, len(state_of) - bel_in_mixed) == (30, 47, 39)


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
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ETS_M46_BELGIUM_PILOT", "1")
        yield _played(tmp_path_factory)


def _played(tmp_path_factory):
    from game.core.engine import SimulationCore
    from game.core.experiment_save import context_of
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
    core.set_player_country(bel)
    save_simulation(core, path)
    h3 = core.state.compute_state_hash()
    for _ in range(3):
        _ai_week(core, bel)
    loaded = load_simulation(str(path), experiment=context_of(core))
    assert int(loaded.player_country_id) == bel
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


# ------------------------------------------------------------------ save contract (HOLD fix)
# Every save below is written by these tests into pytest's tmp_path; no shipped save file is used.

def _read(path: Path) -> dict:
    import msgpack
    import zstandard as zstd

    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> Path:
    import msgpack
    import zstandard as zstd

    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _worker(player: int):
    pytest.importorskip("PySide6")
    from game.ui.worker import SimWorker

    w = SimWorker(str(PILOT), player_country_id=player)
    diffs: list = []
    fails: list = []
    w.state_diff_ready.connect(diffs.append)
    w.load_failed.connect(fails.append)
    return w, diffs, fails


@pytest.fixture(scope="module")
def bel_save(tmp_path_factory):
    """A BEL-played pilot game saved at week 3 (the worker's own week path) and the hash 3 weeks later."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ETS_M46_BELGIUM_PILOT", "1")
        from game.core.persistence import save_simulation
        from game.core.engine import SimulationCore

        bel = SimulationCore.load_scenario(str(PILOT)).state.country_code_to_idx["BEL"]
        w, _d, _f = _worker(bel)
        for _ in range(3):
            w._execute_one_week(True, 1, bel)
        path = tmp_path_factory.mktemp("m46save") / "bel_w3.sav"
        w._core.set_player_country(bel)  # what the worker's save path does
        save_simulation(w._core, path)
        h3 = w._core.state.compute_state_hash()
        hashes = []
        for _ in range(3):
            w._execute_one_week(True, 1, bel)
            hashes.append(w._core.state.compute_state_hash())
        yield {"path": path, "bel": bel, "pru": w._core.state.country_code_to_idx["PRU"], "h3": h3, "after": hashes,
               "bytes": path.read_bytes()}


def test_pilot_save_is_its_own_envelope_with_the_contract_fields(bel_save):
    from game.history import belgium_pilot as bp

    env = _read(bel_save["path"])
    assert env["__save_format__"] == bp.EXPERIMENT_SAVE_FORMAT == 4601 and env["__experiment__"] == bp.EXPERIMENT_TAG
    assert env["scenario_id"] == bp.SCENARIO_ID and env["pilot_flag"] == bp.ENV_FLAG and env["base_format"] == 6
    assert env["player"] == {"uid": 13, "code": "BEL"}
    codes = [c["code"] for c in _json(PILOT)["countries"]]
    assert sorted(c for _u, c in env["countries"]) == sorted(codes) and [13, "BEL"] in env["countries"]
    assert env["state"]["__save_format__"] == 6
    # a loader that knows only normal saves refuses the envelope as "newer" (format 4601 > 6)
    from game.core.persistence import SAVE_FORMAT_VERSION

    assert env["__save_format__"] > SAVE_FORMAT_VERSION


def test_pilot_save_opened_in_a_prussia_session_restores_belgium_and_continues_identically(bel_save, monkeypatch):
    """HOLD 1: the player comes from the file's permanent country UID, atomically with the core and the screen."""
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    bel, pru = bel_save["bel"], bel_save["pru"]
    w, diffs, fails = _worker(pru)
    w._execute_one_week(True, 1, pru)  # the Prussia session has moved on before the load
    timeline = w.timeline
    assert w._try_load(str(bel_save["path"]), pru, 1) == bel and fails == []
    assert w.player_country_id == bel and int(w._core.player_country_id) == bel and w.timeline == timeline + 1
    assert diffs[-1].tick.player_country_id == bel and diffs[-1].player.tag == "BEL"
    assert w._core.state.compute_state_hash() == bel_save["h3"]
    got = []
    for _ in range(3):
        d = w._execute_one_week(True, 1, w.player_country_id)
        assert d.player.tag == "BEL"
        got.append(w._core.state.compute_state_hash())
    assert got == bel_save["after"]
    assert bel_save["path"].read_bytes() == bel_save["bytes"]


def test_the_defect_mattered_playing_on_as_prussia_diverges(bel_save, monkeypatch):
    """Evidence for HOLD 1: continuing the same file with Prussia as the player gives another week (AI runs BEL)."""
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation

    w, _d, _f = _worker(bel_save["pru"])
    core = load_simulation(str(bel_save["path"]), experiment=context_of(w._core))
    w._core = core
    for _ in range(3):
        w._execute_one_week(True, 1, bel_save["pru"])
    assert w._core.state.compute_state_hash() != bel_save["after"][-1]


def test_main_window_player_follows_the_loaded_pilot_save(bel_save, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    from game.ui.main_window import MainWindow

    win = MainWindow(str(PILOT), player_country_id=bel_save["pru"], start_worker=False)
    assert win.player_country_id == bel_save["pru"]
    assert win.worker._try_load(str(bel_save["path"]), bel_save["pru"], 1) == bel_save["bel"]
    assert win.player_country_id == bel_save["bel"] and win.current_diff.player.tag == "BEL"
    win.close()


def test_core_loader_and_worker_apply_the_same_contract(bel_save, monkeypatch):
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    from game.history import belgium_pilot as bp

    seen = []
    real = bp.check_loaded
    monkeypatch.setattr(bp, "check_loaded", lambda core, ctx, envelope=False: (
        seen.append((ctx.kind, envelope)), real(core, ctx, envelope=envelope))[1])
    w, _d, _f = _worker(bel_save["pru"])
    assert w._try_load(str(bel_save["path"]), bel_save["pru"], 1) == bel_save["bel"]
    # once in load_simulation (envelope known), once in the worker before the swap (BEL found in the mappings)
    assert seen == [(bp.CONTEXT_KIND, True), (bp.CONTEXT_KIND, False)]


def _assert_refused_unchanged(w, diffs, fails, path: Path, p_cid: int) -> str:
    """The worker refuses the file and nothing changes: core, week, hash, player, timeline, screen, file bytes."""
    core, h, week, tl = w._core, w._core.state.compute_state_hash(), int(w._core.state.current_week), w.timeline
    raw = path.read_bytes()
    n_diffs = len(diffs)
    assert w._try_load(str(path), p_cid, 1) is None
    assert w._core is core and w._core.state.compute_state_hash() == h and int(w._core.state.current_week) == week
    assert w.player_country_id == p_cid and w.timeline == tl and len(diffs) == n_diffs
    assert path.read_bytes() == raw
    assert fails
    return fails[-1]


def test_pilot_save_is_refused_without_the_flag(bel_save, monkeypatch):
    from game.core.experiment_save import NO_CONTEXT
    from game.core.persistence import SaveLoadError, load_simulation
    from game.history import belgium_pilot as bp

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    w, diffs, fails = _worker(bel_save["pru"])  # a pilot game started with the flag ...
    monkeypatch.delenv("ETS_M46_BELGIUM_PILOT")  # ... in a session that no longer has it
    assert _assert_refused_unchanged(w, diffs, fails, bel_save["path"], bel_save["pru"]) == bp.MSG_NEEDS_OPT_IN
    for ctx in (None, NO_CONTEXT):
        with pytest.raises(SaveLoadError, match="ETS_M46_BELGIUM_PILOT"):
            load_simulation(str(bel_save["path"]), experiment=ctx)


@pytest.mark.parametrize("scenario", ["scenario_1836.json", "scenario_1957.json", "scenario_2035.json"])
def test_pilot_save_is_refused_in_off_default_sessions(bel_save, monkeypatch, scenario):
    """A default (non-pilot) session, even with the flag on, keeps its own game, player and screen."""
    pytest.importorskip("PySide6")
    from game.history import belgium_pilot as bp
    from game.ui.worker import SimWorker

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    w = SimWorker(str(ROOT / "data" / scenario), player_country_id=1)
    diffs, fails = [], []
    w.state_diff_ready.connect(diffs.append)
    w.load_failed.connect(fails.append)
    assert _assert_refused_unchanged(w, diffs, fails, bel_save["path"], 1) == bp.MSG_NEEDS_OPT_IN


@pytest.mark.parametrize("kind,scenario_id", [("pol21", "scenario_1836"), ("pol21_civil", "scenario_1836"),
                                              ("m43c_farm", "scenario_1836"), ("m44a_treaty", "scenario_1836"),
                                              ("m45_relief", "scenario_1836"), ("m5a_journal", "scenario_1957")])
def test_pilot_save_is_refused_by_every_other_experiment(bel_save, monkeypatch, kind, scenario_id):
    from game.core.experiment_save import ExperimentContext
    from game.core.persistence import SaveLoadError, load_simulation

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    with pytest.raises(SaveLoadError, match="ETS_M46_BELGIUM_PILOT"):
        load_simulation(str(bel_save["path"]), experiment=ExperimentContext(True, scenario_id, "", kind))


def test_real_other_experiment_sessions_refuse_the_pilot_save(bel_save, monkeypatch):
    from game.core.engine import SimulationCore
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    for flag in ("pol21", "farm_pilot", "relief_pilot"):
        ctx = context_of(SimulationCore.load_scenario(str(DEFAULT), **{flag: True}))
        assert ctx.opt_in
        with pytest.raises(SaveLoadError, match="ETS_M46_BELGIUM_PILOT"):
            load_simulation(str(bel_save["path"]), experiment=ctx)


def test_other_experiment_saves_are_refused_in_a_pilot_session(tmp_path, monkeypatch):
    from game.core.engine import SimulationCore
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation, save_simulation

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    pilot_ctx = context_of(SimulationCore.load_scenario(str(PILOT)))
    for flag in ("pol21", "farm_pilot", "relief_pilot"):
        core = SimulationCore.load_scenario(str(DEFAULT), **{flag: True})
        core.set_player_country(core.state.country_code_to_idx["PRU"])
        p = save_simulation(core, tmp_path / f"{flag}.sav")
        with pytest.raises(SaveLoadError):
            load_simulation(str(p), experiment=pilot_ctx)


def _tampered(bel_save, tmp_path, name: str, change) -> Path:
    env = _read(bel_save["path"])
    change(env)
    return _write(tmp_path / f"{name}.sav", env)


def _set_inner_uid(env, code: str, uid: int) -> None:
    st = env["state"]
    arr = np.frombuffer(st["country_uid"]["data"], dtype=st["country_uid"]["dtype"]).copy()
    arr[st["country_idx_to_code"].index(code)] = uid
    st["country_uid"]["data"] = arr.tobytes()


_BAD = {
    "scenario_other": lambda e: e.__setitem__("scenario_id", "scenario_1836"),
    "flag_missing": lambda e: e.pop("pilot_flag"),
    "flag_other": lambda e: e.__setitem__("pilot_flag", "ETS_POL21_EXPERIMENT"),
    "version_bool": lambda e: e.__setitem__("__experiment_version__", True),
    "base_float": lambda e: e.__setitem__("base_format", 6.0),
    "extra_key": lambda e: e.__setitem__("note", 1),
    "map_other": lambda e: e.__setitem__("geo_map_id", "other"),
    "countries_uid": lambda e: e["countries"].__setitem__(0, [e["countries"][0][0] + 1000, e["countries"][0][1]]),
    "countries_code": lambda e: e["countries"].__setitem__(-1, [e["countries"][-1][0], "XXX"]),
    "countries_missing": lambda e: e["countries"].pop(),
    "countries_extra": lambda e: e["countries"].append([999, "LUX"]),
    "player_missing": lambda e: e.pop("player"),
    "player_uid_unknown": lambda e: e.__setitem__("player", {"uid": 999, "code": "BEL"}),
    "player_code_other": lambda e: e.__setitem__("player", {"uid": 13, "code": "PRU"}),
    "player_uid_bool": lambda e: e.__setitem__("player", {"uid": True, "code": "BEL"}),
    "player_row_index": lambda e: e.__setitem__("player", {"uid": 13, "code": "BEL", "row": 4}),
    "inner_pol21": lambda e: e["state"].__setitem__("pol21", {"scenario_id": "scenario_1836"}),
    "inner_bel_uid": lambda e: _set_inner_uid(e, "BEL", 99),
    "inner_uid_swap": lambda e: (_set_inner_uid(e, "BEL", 12), _set_inner_uid(e, "PRU", 13)),
    "inner_year": lambda e: e["state"].__setitem__("start_year", 1837),
    # reach the canonical-UID check itself: a free UID below the next one, the player record kept consistent
    "inner_bel_uid_free": lambda e: (_set_inner_uid(e, "BEL", 3), e.__setitem__("player", {"uid": 3, "code": "BEL"})),
    "inner_uid_swap_consistent": lambda e: (_set_inner_uid(e, "BEL", 12), _set_inner_uid(e, "PRU", 13),
                                            e.__setitem__("player", {"uid": 12, "code": "BEL"})),
    # second review: country code <-> index mappings that do not match the actual country list
    "map_code_to_idx_swap": lambda e: _swap_map(e, "BEL", "PRU"),
    "map_code_to_idx_missing_bel": lambda e: e["state"]["country_code_to_idx"].pop("BEL"),
    "map_code_to_idx_extra": lambda e: e["state"]["country_code_to_idx"].__setitem__(
        "LUX", e["state"]["country_code_to_idx"]["BEL"]),
    "map_idx_to_code_swap": lambda e: _swap_list(e, "BEL", "PRU"),
    "map_idx_to_code_renamed": lambda e: _rename_list(e, "BEL", "BEX"),
    "map_both_swapped": lambda e: (_swap_map(e, "BEL", "PRU"), _swap_list(e, "BEL", "PRU")),
    # both maps agree with each other but not with the countries' permanent UIDs: the canonical check refuses
    "map_both_swapped_player": lambda e: (_swap_map(e, "BEL", "PRU"), _swap_list(e, "BEL", "PRU"),
                                          e.__setitem__("player", {"uid": 12, "code": "BEL"})),
}
_MAPPING_CASES = ("map_code_to_idx_swap", "map_code_to_idx_missing_bel", "map_code_to_idx_extra",
                  "map_idx_to_code_swap", "map_idx_to_code_renamed")


def _swap_map(env, a: str, b: str) -> None:
    m = env["state"]["country_code_to_idx"]
    m[a], m[b] = m[b], m[a]


def _swap_list(env, a: str, b: str) -> None:
    codes = env["state"]["country_idx_to_code"]
    i, j = codes.index(a), codes.index(b)
    codes[i], codes[j] = codes[j], codes[i]


def _rename_list(env, old: str, new: str) -> None:
    codes = env["state"]["country_idx_to_code"]
    codes[codes.index(old)] = new


@pytest.mark.parametrize("name", sorted(_BAD))
def test_mismatched_pilot_saves_are_refused_by_loader_and_worker_without_changes(bel_save, tmp_path, monkeypatch, name):
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    bad = _tampered(bel_save, tmp_path, name, _BAD[name])
    w, diffs, fails = _worker(bel_save["pru"])
    with pytest.raises(SaveLoadError):
        load_simulation(str(bad), experiment=context_of(w._core))
    _assert_refused_unchanged(w, diffs, fails, bad, bel_save["pru"])


def test_plain_format6_belgium_game_and_repeated_keys_are_refused(bel_save, tmp_path, monkeypatch):
    import msgpack
    import zstandard as zstd
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation
    from game.history import belgium_pilot as bp

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    w, diffs, fails = _worker(bel_save["pru"])
    ctx = context_of(w._core)
    # what the fd5ac3f candidate wrote: the plain format-6 payload of a BEL game (no player record)
    plain = _write(tmp_path / "plain.sav", _read(bel_save["path"])["state"])
    with pytest.raises(SaveLoadError) as ei:
        load_simulation(str(plain), experiment=ctx)
    assert str(ei.value) == bp.MSG_PLAIN_PILOT
    assert _assert_refused_unchanged(w, diffs, fails, plain, bel_save["pru"]) == bp.MSG_PLAIN_PILOT
    with pytest.raises(SaveLoadError):  # and never in an OFF session either
        load_simulation(str(plain))
    # a repeated top-level key (here the player record: the first copy is Prussia) refuses the whole file
    env = _read(bel_save["path"])
    pairs = list(env.items())
    pairs.insert(0, ("player", {"uid": 12, "code": "PRU"}))
    packer = msgpack.Packer(use_bin_type=True)
    raw = packer.pack_map_header(len(pairs)) + b"".join(packer.pack(k) + packer.pack(v) for k, v in pairs)
    rep = tmp_path / "repeat.sav"
    rep.write_bytes(zstd.ZstdCompressor(level=3).compress(raw))
    with pytest.raises(SaveLoadError, match="같은 키"):
        load_simulation(str(rep), experiment=ctx)
    _assert_refused_unchanged(w, diffs, fails, rep, bel_save["pru"])


def test_a_pilot_save_played_as_another_country_restores_that_country(tmp_path, monkeypatch):
    """The file decides: a pilot game played as Prussia reopens as Prussia even in a BEL session."""
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    from game.core.persistence import save_simulation

    w, _d, _f = _worker(0)
    pru, bel = w._core.state.country_code_to_idx["PRU"], w._core.state.country_code_to_idx["BEL"]
    w._execute_one_week(True, 1, pru)
    w._core.set_player_country(pru)
    p = save_simulation(w._core, tmp_path / "pru.sav")
    w2, diffs, _f2 = _worker(bel)
    assert w2._try_load(str(p), bel, 1) == pru and w2.player_country_id == pru and diffs[-1].player.tag == "PRU"


def test_off_saves_stay_normal_format6_and_open_as_before(tmp_path):
    """Default games are written exactly as before (no envelope) and keep the running session's player on load."""
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    for name in ("scenario_1836.json", "scenario_1957.json", "scenario_2035.json"):
        core = SimulationCore.load_scenario(str(ROOT / "data" / name))
        p = save_simulation(core, tmp_path / f"{name}.sav")
        payload = _read(p)
        assert payload["__save_format__"] == 6 and "__experiment__" not in payload and "player" not in payload
        assert int(load_simulation(str(p)).player_country_id) == -1  # unchanged rule: the session keeps its player
        assert save_simulation(load_simulation(str(p)), tmp_path / f"{name}.2.sav").read_bytes() == p.read_bytes()


# ------------------------------------------------------------------ second review: mappings and the region detail

@pytest.mark.parametrize("name", _MAPPING_CASES)
def test_mapping_mismatch_is_refused_by_the_mapping_check_in_core_and_worker(bel_save, tmp_path, monkeypatch, name):
    """The core loader refuses before any lookup by code, with the mapping reason; the worker keeps everything."""
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation
    from game.history import belgium_pilot as bp

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    bad = _tampered(bel_save, tmp_path, name, _BAD[name])
    w, diffs, fails = _worker(bel_save["pru"])
    with pytest.raises(SaveLoadError) as ei:
        load_simulation(str(bad), experiment=context_of(w._core))
    assert str(ei.value).startswith(bp.MSG_MAPPING), str(ei.value)
    assert _assert_refused_unchanged(w, diffs, fails, bad, bel_save["pru"]).startswith(bp.MSG_MAPPING)


def test_check_loaded_applies_the_mapping_check_to_a_core_in_memory(bel_save, monkeypatch):
    """The worker's own call (same function) refuses a pilot core whose mappings were broken after loading."""
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation
    from game.history import belgium_pilot as bp

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    w, _d, _f = _worker(bel_save["pru"])
    ctx = context_of(w._core)
    core = load_simulation(str(bel_save["path"]), experiment=ctx)
    bp.check_loaded(core, ctx)
    m = core.state.country_code_to_idx
    m["BEL"], m["PRU"] = m["PRU"], m["BEL"]
    assert bp.mapping_errors(core.state)
    with pytest.raises(SaveLoadError, match="국가 코드→번호"):
        bp.check_loaded(core, ctx)


def test_plain_save_naming_bel_in_one_mapping_only_is_refused(bel_save, tmp_path, monkeypatch):
    """A plain save whose code list hides BEL but whose code -> index map still has it is not a normal game."""
    from game.core.persistence import SaveLoadError, load_simulation
    from game.history import belgium_pilot as bp

    inner = _read(bel_save["path"])["state"]
    codes = inner["country_idx_to_code"]
    codes[codes.index("BEL")] = "BEX"
    p = _write(tmp_path / "hidden.sav", inner)
    for env in ("1", None):
        if env:
            monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", env)
        else:
            monkeypatch.delenv("ETS_M46_BELGIUM_PILOT", raising=False)
        with pytest.raises(SaveLoadError) as ei:
            load_simulation(str(p))
        assert str(ei.value).startswith(bp.MSG_MAPPING)


def _window(player: int):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    return MainWindow(str(PILOT), player_country_id=player, start_worker=False)


def _detail(win) -> dict:
    i = win.region_inspector
    return {"player": win.player_country_id, "region": i.selected_region_id, "title": i.title_text(),
            "combo": i._region_combo.currentText(), "readonly": i.readonly_state_uid, "map_detail": i.map_detail,
            "note": i.map_note_text(), "tab": i._tabs.currentIndex(), "panel": win._panel_stack.currentIndex(),
            "overview": i._overview_lbl.text(),
            "rows": tuple(t.rowCount() for t in (i._bldg_table, i._pop_table, i._local_table, i._log_table))}


_START_KEYS = ("player", "region", "title", "combo", "readonly", "map_detail", "note", "tab", "panel")


def test_prussia_session_loading_a_belgium_save_shows_the_belgian_start_detail(bel_save, monkeypatch):
    """Second review: Brandenburg (or a read-only state shown before) does not stay in the region detail."""
    from types import SimpleNamespace

    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    direct = _window(bel_save["bel"])  # Belgium started directly
    start = _detail(direct)
    assert start["title"] == "브라반트 [BEL]" and start["readonly"] == -1
    same = _window(bel_save["bel"])  # a Belgium session loading the same save: the reference after the load
    assert same.worker._try_load(str(bel_save["path"]), bel_save["bel"], 1) == bel_save["bel"]
    ref = _detail(same)

    win = _window(bel_save["pru"])
    assert _detail(win)["title"] == "브란덴부르크 [PRU]"
    win.region_inspector._tabs.setCurrentIndex(1)
    win.region_inspector.show_readonly_state(SimpleNamespace(region_uid=1, name="x", pieces=1, area_km2=1.0),
                                             SimpleNamespace(tag="XXX", name="x"))
    assert win.worker._try_load(str(bel_save["path"]), bel_save["pru"], 1) == bel_save["bel"]
    got = _detail(win)
    assert "브란덴부르크" not in got["title"] + got["combo"] + got["overview"]
    assert got == ref
    assert {k: got[k] for k in _START_KEYS} == {k: start[k] for k in _START_KEYS}
    for w in (direct, same, win):
        w.close()


def test_a_pilot_save_played_as_prussia_shows_brandenburg_in_a_belgium_session(tmp_path, monkeypatch):
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    from game.core.persistence import save_simulation

    src = _window(4)
    pru = src.worker._core.state.country_code_to_idx["PRU"]
    assert pru == 4
    src.worker._core.set_player_country(pru)
    p = save_simulation(src.worker._core, tmp_path / "pru.sav")
    win = _window(6)
    assert win.worker._try_load(str(p), 6, 1) == pru
    assert {k: _detail(win)[k] for k in _START_KEYS} == {k: _detail(src)[k] for k in _START_KEYS}
    for w in (src, win):
        w.close()


def test_refused_mapping_save_leaves_the_window_and_file_unchanged(bel_save, tmp_path, monkeypatch):
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    bad = _tampered(bel_save, tmp_path, "map_code_to_idx_swap", _BAD["map_code_to_idx_swap"])
    raw = bad.read_bytes()
    import game.ui.main_window as mw

    shown: list = []  # the real window shows a modal warning; record it instead of blocking the test
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    win = _window(bel_save["pru"])
    before, h = _detail(win), win.worker._core.state.compute_state_hash()
    assert win.worker._try_load(str(bad), bel_save["pru"], 1) is None
    assert len(shown) == 1 and "국가 코드·번호" in shown[0] and "현재 게임은 그대로" in shown[0]
    assert _detail(win) == before and win.worker._core.state.compute_state_hash() == h
    assert win.worker.player_country_id == bel_save["pru"] and bad.read_bytes() == raw
    win.close()


def test_off_loads_never_signal_a_pilot_player(tmp_path):
    """Normal saves keep the existing rule (the session's player) and the window gets no pilot reset."""
    pytest.importorskip("PySide6")
    from game.core.persistence import save_simulation
    from game.ui.worker import SimWorker

    w = SimWorker(str(DEFAULT), player_country_id=4)
    seen: list = []
    w.pilot_player_restored.connect(seen.append)
    p = save_simulation(w._core, tmp_path / "off.sav")
    assert w._try_load(str(p), 4, 1) == 4 and seen == []
