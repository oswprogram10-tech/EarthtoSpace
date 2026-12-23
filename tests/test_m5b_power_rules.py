"""ETS-M5B-POWER-RULES-R1: the 2035 electricity fixes as an opt-in rule set. OFF (the default) computes, saves and hashes
nothing; ON is recorded in the game, survives saving, and works with the regional colony law. The rules themselves:
tests/test_space_power_input_cash.py and tests/test_power_shortage_shown.py."""

from __future__ import annotations

import copy
import os
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (engine before game.space)
from game.ai.controller import evaluate_all_ai_countries
from game.core.commands import ResolveIndependenceCommand
from game.core.constants import (GOOD_ID_BY_CODE, LAW_SLOT_COLONY, LOCAL_ELECTRICITY, LOCAL_GOOD_OFFSET, OWNER_CORP,
                                 STOCKPILE_OFFSET, TIER_POWER, encode_owner_entity_id)
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.layout import permute_corporations, state_differences
from game.core.owners import owner_ref
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, validate_loaded_state
from game.core.semantic_hash import compute_semantic_hash
from game.economy import power_rules as P
from game.politics.independence import compute_region_independence_metrics as metrics
from game.politics.registry import effective_law, set_region_law
from game.space import arcadia_flow as af
from game.space import settlement as S

ROOT = Path(__file__).resolve().parents[1]
S2035 = ROOT / "data" / "scenario_2035.json"
FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"])
EUR = 2


# Seed 1000, all AI: ticks already done when the reviews' two weeks ("W198/W199" in the tests below and in test_plant_cause_*)
# begin. The fuel price jumps fourfold in the first of them with the power rules on and in the second with them off. It was
# 197 for both until settlers came by the profession a base lacks (COLONY-R1), which moved every later cargo.
REVIEW_START = {True: 230, False: 229}


def _core(rules: bool | None = True, seed: int = 42, **kw) -> SimulationCore:
    core = SimulationCore.load_scenario(S2035, seed=seed, m5b_power=rules, **kw)
    core.set_player_country(0)
    return core


def _week(core, cmds=(), ai: bool = True) -> None:
    if ai:
        cmds = list(cmds) + evaluate_all_ai_countries(core.create_snapshot(), list(range(core.state.country_id.shape[0])))
    if cmds:
        core.enqueue_commands(list(cmds))
    core.step_week()


def _reactor(st, r: int) -> int:
    return next(int(b) for b in np.flatnonzero((st.bldg_region_id == r) & (st.bldg_tier == TIER_POWER))
                if FUEL in st.bldg_in_good_ids[b])


def _starve(core, code: str, share: float) -> None:
    """Leave the base this share of the fuel its reactor orders."""
    st = core.state
    r = st.region_code_to_idx[code]
    st.region_stockpile[r, FUEL - STOCKPILE_OFFSET] = share * float(st.bldg_submitted_in_qty[_reactor(st, r)].sum())


def _people(st, r) -> int:
    return int(st.pop_size[st.pop_region_id == r].sum())


# ------------------------------------------------------------------------------------------------ switching on
def test_off_is_the_default_and_leaves_no_trace(monkeypatch, tmp_path):
    monkeypatch.delenv(P.ENV_FLAG, raising=False)
    core = _core(None)
    assert core.state.m5b_power == {} and context_of(core) == NO_CONTEXT
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(save_simulation(core, tmp_path / "off.sav").read_bytes()),
                          raw=False)
    assert "m5b_power" not in env and env["__save_format__"] == 6
    before = core.get_state_hash()
    core.state.m5b_power = {"version": 1, "scenario_id": "scenario_2035"}
    assert core.get_state_hash() != before  # ON is a different game


@pytest.mark.parametrize("value,on", [("1", True), ("0", False), ("true", False), ("", False)])
def test_the_flag_is_read_once_when_a_2035_game_starts(monkeypatch, value, on):
    monkeypatch.setenv(P.ENV_FLAG, value)
    core = _core(None)
    assert P.is_on(core.state) is on
    assert not P.is_on(_core(False).state)  # an explicit choice wins
    monkeypatch.delenv(P.ENV_FLAG)
    assert P.is_on(core.state) is on and validate_loaded_state(core.state) == []


@pytest.mark.parametrize("scenario", ["scenario_1957.json", "m1_scenario.json", "scenario_1836.json"])
def test_other_scenarios_never_get_the_rules(monkeypatch, scenario):
    monkeypatch.setenv(P.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(ROOT / "data" / scenario).state.m5b_power == {}
    with pytest.raises(P.PowerRulesError, match="2035 시나리오에서만"):
        SimulationCore.load_scenario(ROOT / "data" / scenario, m5b_power=True)


def test_never_together_with_the_settlement_test(monkeypatch):
    with pytest.raises(P.PowerRulesError, match="다른 시험 설정"):
        _core(True, m5b_settlement=True)
    monkeypatch.setenv(P.ENV_FLAG, "1")
    st = _core(None, m5b_settlement=True).state
    assert S.is_on(st) and not P.is_on(st)


# ------------------------------------------------------------------------------------------------ saves
def test_a_saved_shortage_goes_on_the_same_with_and_without_the_flag(monkeypatch, tmp_path):
    """Save in the middle of a real shortage; the rule comes from the save, never from the environment."""
    monkeypatch.delenv(P.ENV_FLAG, raising=False)
    core = _core(seed=1000)
    for w in range(12):
        _week(core)
        if w in (9, 10):
            _starve(core, "mars_arcadia", 0.35)
    st = core.state
    r = st.region_code_to_idx["mars_arcadia"]
    assert st.region_local_goods[r, LOCAL_ELECTRICITY, 3] > 0.2 and validate_loaded_state(st) == []
    money, people = st.total_system_money(), _people(st, r)
    p = save_simulation(core, tmp_path / "on.sav")
    first = load_simulation(p, experiment=context_of(core))
    monkeypatch.setenv(P.ENV_FLAG, "1")
    second = load_simulation(p, experiment=context_of(core))
    assert first.state.m5b_power == st.m5b_power and first.player_country_id == 0
    assert first.state.total_system_money() == money and _people(first.state, r) == people
    assert first.get_state_hash() == second.get_state_hash() == core.get_state_hash()
    assert save_simulation(first, tmp_path / "again.sav").read_bytes() == p.read_bytes()
    for _ in range(12):
        for c in (core, first, second):
            _week(c)
        assert first.get_state_hash() == second.get_state_hash() == core.get_state_hash()


def test_only_a_game_with_the_rules_opens_their_save(monkeypatch, tmp_path):
    on = _core()
    _week(on)
    p = save_simulation(on, tmp_path / "on.sav")
    before = p.read_bytes()
    monkeypatch.setenv(P.ENV_FLAG, "1")  # the flag alone opens nothing: the running game decides
    for ctx in (None, NO_CONTEXT, context_of(_core(False)), context_of(_core(False, m5b_settlement=True))):
        with pytest.raises(SaveLoadError, match="전력 규칙 시험"):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before
    off = _core(False)
    _week(off)
    normal = load_simulation(save_simulation(off, tmp_path / "off.sav"), experiment=context_of(on))
    assert normal.state.m5b_power == {} and normal.get_state_hash() == off.get_state_hash()
    settle = _core(False, m5b_settlement=True)
    with pytest.raises(SaveLoadError, match="정착 시험"):
        load_simulation(save_simulation(settle, tmp_path / "s.sav"), experiment=context_of(on))


def _env(p: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)


def _write(raw: bytes, p: Path) -> Path:
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(raw))
    return p


@pytest.mark.parametrize("damage", ["block_version", "block_extra", "block_missing", "scenario", "version_true", "map",
                                    "player", "other_block", "plain", "repeated_key"])
def test_a_damaged_save_is_refused_and_left_alone(tmp_path, damage):
    core = _core()
    env = _env(save_simulation(core, tmp_path / "on.sav"))
    inner = env["state"]
    if damage == "block_version":
        inner["m5b_power"]["version"] = 2
    elif damage == "block_extra":
        inner["m5b_power"]["x"] = 1
    elif damage == "block_missing":
        del inner["m5b_power"]
    elif damage == "scenario":
        env["scenario_id"] = "scenario_1957"
    elif damage == "version_true":
        env["__experiment_version__"] = True
    elif damage == "map":
        env["geo_map_id"] = "other"
    elif damage == "player":
        env["player"]["code"] = "XXX"
    elif damage == "other_block":
        inner["m5b_settlement"] = {"version": 1}
    raw = msgpack.packb(inner if damage == "plain" else env, use_bin_type=True)
    if damage == "repeated_key":  # one more top-level pair: the marker again, as a normal format number
        assert raw[0] == 0x80 | len(env)
        raw = bytes([raw[0] + 1]) + raw[1:] + msgpack.packb("__save_format__") + msgpack.packb(6)
    p = _write(raw, tmp_path / "bad.sav")
    before, state = p.read_bytes(), core.get_state_hash()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=context_of(core))
    assert p.read_bytes() == before and core.get_state_hash() == state


def test_the_window_worker_restores_the_player_and_refuses_from_a_normal_game(tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    app = QApplication.instance() or QApplication([])
    core = _core()
    core.set_player_country(EUR)
    _week(core)
    p = str(save_simulation(core, tmp_path / "on.sav"))
    normal = SimWorker(str(S2035), 0)
    said: list[str] = []
    normal.load_failed.connect(said.append)
    running = normal._core
    assert normal._try_load(p, 0, 1) is None and normal._core is running and "전력 규칙 시험" in said[0]
    on = SimWorker(str(S2035), 0)
    P.enable(on._core.state)
    assert on._try_load(p, 0, 1) == EUR and on._core.get_state_hash() == core.get_state_hash()
    assert app is not None


def _refused(raw: dict, p: Path, ctx) -> str:
    _write(msgpack.packb(raw, use_bin_type=True), p)
    before = p.read_bytes()
    with pytest.raises(SaveLoadError) as e:
        load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before
    return str(e.value)


def test_a_refusal_says_which_kind_of_file_it_is(tmp_path):
    """Test save in a normal game / another version of the test / a file the game never writes: three different words."""
    on, off = _core(), _core(False)
    good, plain = _env(save_simulation(on, tmp_path / "on.sav")), _env(save_simulation(off, tmp_path / "off.sav"))
    p, on_ctx, off_ctx = tmp_path / "x.sav", context_of(on), context_of(off)
    assert _refused(good, p, off_ctx).startswith(P.KIND_TEST)
    older = [dict(good, __experiment_version__=2), dict(good, base_format=5)]
    older.append(dict(good, state=dict(good["state"], m5b_power=dict(good["state"]["m5b_power"], version=0))))
    bad = [dict(plain, m5b_power=v) for v in (0, {}, None, "", good["state"]["m5b_power"])]
    bad += [dict(plain, __experiment__=P.EXPERIMENT_TAG), dict(good, __save_format__=6), dict(good, __experiment_version__="1")]
    for ctx in (off_ctx, on_ctx):  # the answer does not depend on the running game
        assert all(_refused(x, p, ctx) == P.MSG_OTHER_VERSION for x in older)
        assert all(_refused(x, p, ctx).startswith(P.KIND_BAD) for x in bad)


def test_a_normal_save_and_its_other_unknown_keys_open_as_before(tmp_path):
    core = _core(False)
    env = _env(save_simulation(core, tmp_path / "off.sav"))
    for extra in ({}, {"some_other_key": 1}, {"m5b_powers": {}, "x": None}):
        p = _write(msgpack.packb(dict(env, **extra), use_bin_type=True), tmp_path / "n.sav")
        assert load_simulation(p, experiment=NO_CONTEXT).get_state_hash() == core.get_state_hash()


def test_the_region_panel_says_the_rules_are_on_and_nothing_when_off():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.core.state_diff import build_state_diff
    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance() or QApplication([])
    panel = RegionInspectorPanel()
    cores = {on: _core(on) for on in (False, True)}
    hashes = {on: c.get_state_hash() for on, c in cores.items()}
    texts = {}
    for on in (False, True, False):  # ON goes away again when a normal game is opened
        diff = build_state_diff(cores[on], player_country_id=0)
        assert diff.power_rules == (P.STATUS_KO if on else "")
        panel.update_state(diff)
        for r in diff.regions:
            panel.set_selected_region(r.region_id)
            assert (P.STATUS_KO in panel._overview_lbl.text()) is on
        texts.setdefault(on, panel._overview_lbl.text())
        assert texts[on] == panel._overview_lbl.text()
    assert texts[True].replace(f"<b>{P.STATUS_KO}</b><br>", "") == texts[False]
    assert {on: c.get_state_hash() for on, c in cores.items()} == hashes and app is not None


# ------------------------------------------------------------------------------------------------ with the regional law
def test_rules_and_the_regional_colony_law_work_together(tmp_path):
    """A base short of power gets its own colony law: autonomy moves there only, the shortage counts there only, and the
    save keeps both."""
    core = _core()
    st = core.state
    luna, leo = st.region_code_to_idx["luna_shackleton"], st.region_code_to_idx["earth_leo_hub"]
    for w in range(8):
        _week(core, ai=False)
        if w >= 5:
            _starve(core, "luna_shackleton", 0.2)
    row = st.region_local_goods[luna, LOCAL_ELECTRICITY]
    home = float(st.pop_order_good_qty[st.pop_region_id == luna, LOCAL_GOOD_OFFSET + LOCAL_ELECTRICITY].sum())
    assert row[3] > 0.05 and row[1] > home + 1.0
    old_row = copy.deepcopy(st)
    old_row.region_local_goods[luna, LOCAL_ELECTRICITY, 1] = home
    assert metrics(st, luna).self_sufficiency_s <= metrics(old_row, luna).self_sufficiency_s
    st.region_crisis_weeks[luna] = 26  # test input: the crisis itself takes 26 weeks to open
    st.independence_crises.append({"region_id": luna, "region_name": "luna_shackleton", "country_id": 0,
                                   "country_tag": "USA", "will_w": 80.0, "capability_k": 70.0,
                                   "opened_week": int(st.current_week), "stage": 1})
    laws, a_leo = st.country_laws.copy(), metrics(st, leo).autonomy_a
    _week(core, [ResolveIndependenceCommand(country_id=0, region_id=luna, choice="GRANT_AUTONOMY", scope="REGION")], ai=False)
    assert np.array_equal(st.country_laws, laws)
    assert effective_law(st, luna, LAW_SLOT_COLONY) == 2 and metrics(st, luna).autonomy_a == 70.0
    assert metrics(st, leo).autonomy_a == a_leo == 35.0
    again = load_simulation(save_simulation(core, tmp_path / "both.sav"), experiment=context_of(core))
    assert again.state.m5b_power and effective_law(again.state, luna, LAW_SLOT_COLONY) == 2
    for _ in range(8):
        _week(core)
        _week(again)
    assert again.get_state_hash() == core.get_state_hash() and _people(st, luna) > 0


@pytest.mark.parametrize("rules", [False, True])
def test_rules_regional_law_and_corporation_owners_together(rules, tmp_path):
    """Corporations (test owners, PR #34) run the reactors of two bases, one base has its own colony law and one is short
    of fuel. Swapping the corporation rows and saving half way changes nobody's money, and nothing else either."""
    one = _core(rules)
    st = one.state
    luna, mars = st.region_code_to_idx["luna_shackleton"], st.region_code_to_idx["mars_arcadia"]
    st.bldg_owner_entity_id[_reactor(st, luna)] = encode_owner_entity_id(OWNER_CORP, 0)
    st.bldg_owner_entity_id[_reactor(st, mars)] = encode_owner_entity_id(OWNER_CORP, 1)
    for _ in range(4):
        _week(one, ai=False)
    set_region_law(st, luna, LAW_SLOT_COLONY, 2, "regional_autonomy", "charter")
    ctx = context_of(one)
    two = load_simulation(save_simulation(one, tmp_path / "a.sav"), experiment=ctx)
    permute_corporations(two.state, [1, 0])
    ref = {r: owner_ref(st, st.bldg_owner_entity_id[_reactor(st, r)]) for r in (luna, mars)}
    start = dict(zip(st.corp_id.tolist(), st.corp_capital.tolist()))
    for w in range(12):
        for c in (one, two):
            if w in (5, 6):
                _starve(c, "mars_arcadia", 0.35)
            _week(c)
        if w == 7:  # the shortage shows only with the rules
            assert bool(st.region_local_goods[mars, LOCAL_ELECTRICITY, 3] > 0.05) is rules
            two = load_simulation(save_simulation(two, tmp_path / "b.sav"), experiment=ctx)
        money = [dict(zip(c.state.corp_id.tolist(), c.state.corp_capital.tolist())) for c in (one, two)]
        assert money[0] == money[1]
        assert compute_semantic_hash(st) == compute_semantic_hash(two.state)
    assert all(money[0][k] > v for k, v in start.items())
    assert {r: owner_ref(two.state, two.state.bldg_owner_entity_id[_reactor(two.state, r)]) for r in (luna, mars)} == ref
    assert effective_law(two.state, luna, LAW_SLOT_COLONY) == 2 and P.is_on(two.state) is rules
    permute_corporations(two.state, [1, 0])
    assert state_differences(st, two.state) == [] and two.get_state_hash() == one.get_state_hash()


# ------------------------------------------------------------------------------------------------ with the Arcadia tab
@pytest.fixture
def tab(monkeypatch):
    monkeypatch.setenv(af.ENV_FLAG, "1")


def test_the_supply_tab_and_the_region_row_agree_on_the_facilities_need(tab):
    core = _core()
    for _ in range(4):
        core.step_week()
    st = core.state
    r = af.base_region(st)
    supply, demand, short = af.flow_view(core).row.systems[0]
    home = st.pop_order_good_qty[st.pop_region_id == r, LOCAL_GOOD_OFFSET + LOCAL_ELECTRICITY].sum()
    assert demand == pytest.approx(165.0) and supply > demand and short == 0.0
    assert home > 0 and st.region_local_goods[r, LOCAL_ELECTRICITY, 1] == pytest.approx(demand + home)


def test_a_price_jump_alone_does_not_starve_arcadia(tab):
    core = _core(seed=1000)
    st = core.state
    r = af.base_region(st)
    m, jump = int(st.region_market_id[r]), False
    start = 301  # another fourfold jump (228.9 -> 920.6), with a full store
    for w in range(start + 3):
        old = float(st.market_current_price[m, FUEL])
        _week(core)
        if w in (start, start + 1) and float(st.market_current_price[m, FUEL]) > 3 * old:
            v = af.flow_view(core)
            assert next(g for g in v.goods if g.good_id == FUEL).stock > 800
            assert v.facilities[0].input_ratio == pytest.approx(1.0)
            jump = True
        if w in (start + 1, start + 2):
            assert af.flow_view(core).row.systems[0][2] == 0.0 and st.region_local_goods[r, LOCAL_ELECTRICITY, 3] == 0.0
    assert jump


def test_a_real_fuel_shortage_is_named_and_the_power_gap_follows(tab):
    core = _core(seed=1000)
    for _ in range(10):
        core.step_week()
    st = core.state
    r = af.base_region(st)
    b = _reactor(st, r)
    m = int(st.region_market_id[r])
    need, price = float(st.bldg_submitted_in_qty[b].sum()), float(st.market_current_price[m, FUEL])
    assert af.flow_view(core).facilities[0].input_ratio == 1.0
    _starve(core, "mars_arcadia", 0.35)
    core.step_week()
    v = af.flow_view(core)
    reactor = v.facilities[0]
    assert reactor.input_ratio == pytest.approx(0.35, abs=1e-3) and v.row.systems[0][2] == 0.0
    assert next(g for g in v.goods if g.good_id == FUEL).stock == pytest.approx(0.0, abs=1e-6)
    assert float(st.market_current_price[m, FUEL]) == pytest.approx(price, rel=0.01) and reactor.cash > 100 * need * price
    assert f"주의({reactor.name}): 지난주 필요한 재료의 35%만 받음" in af.panel_html(v)
    core.step_week()
    supply, demand, short = af.flow_view(core).row.systems[0]
    assert (supply, demand) == (pytest.approx(126.0, abs=0.01), pytest.approx(165.0))
    assert short == pytest.approx(0.236, abs=0.001)
    shown = st.region_local_goods[r, LOCAL_ELECTRICITY]  # what the region screen, the AI and independence read
    assert shown[0] == pytest.approx(supply) and shown[1] > demand and short <= shown[3] < short + 0.02
