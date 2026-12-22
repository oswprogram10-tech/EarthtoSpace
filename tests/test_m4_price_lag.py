"""ETS-M4-STAGE3-PRICE-LAG-R1: stage 3 prices the buildings' and the residents' orders at last week's prices. OFF (the
default) keeps the older table and computes, saves and hashes nothing; ON changes no formula, payment or settlement."""

from __future__ import annotations

import os
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine as engine
from game.ai.controller import evaluate_all_ai_countries
from game.core.constants import MARKET_GOOD_COUNT
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, validate_loaded_state
from game.economy import price_lag as L
from game.population import basket_basis as B

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ("scenario_1836", "scenario_1957", "scenario_2035")


def _core(lag: bool | None = True, scenario: str = "scenario_1957", basket: bool | None = False, seed: int = 42, **kw):
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, basket_basis=basket, price_lag=lag, **kw)
    core.set_player_country(0)
    return core


def _week(core) -> None:
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(core.state.country_id.shape[0]))))
    core.step_week()


def _basket_value(st, table) -> np.ndarray:
    """The residents' orders at a price table, in plain NumPy."""
    r = st.pop_region_id
    price = np.concatenate([table[st.region_market_id[r], :MARKET_GOOD_COUNT], st.region_local_goods[r, :, 2]], axis=1)
    return (st.pop_order_good_qty * np.where(price > 0.0, price, 1.0)).sum(axis=1)


def _reserve(st, cash, table) -> np.ndarray:
    """P0 Spec 1 §3.2 stage 3 with the existing 1.5x buffer: what each running plant sets aside at a price table."""
    out = np.zeros(st.bldg_id.shape[0])
    for b in range(out.shape[0]):
        if st.bldg_level[b] <= 0 or st.bldg_is_bankrupt[b] or st.bldg_throttle[b] <= 1e-6:
            continue
        scale = float(st.bldg_level[b]) * float(st.bldg_employment_ratio[b])
        if int(st.bldg_tier[b]) > 2:
            scale *= float(st.bldg_efficiency[b])
        cost = 0.0
        for k in range(4):
            g = int(st.bldg_in_good_ids[b, k])
            if 0 <= g < MARKET_GOOD_COUNT:
                cost += st.bldg_in_qty_per_lvl[b, k] * scale * table[st.region_market_id[st.bldg_region_id[b]], g]
        out[b] = min(max(0.0, cash[b] - st.bldg_expected_wages[b]), 1.5 * cost)
    return out


# ------------------------------------------------------------------------------------------------ the rule
@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("lag", [False, True])
def test_which_week_the_orders_are_priced_at(monkeypatch, scenario, lag):
    """The price history says it: without the rule every order fits the prices of two weeks ago, with it last week's."""
    core = _core(lag, scenario)
    history = [core.state.market_current_price.copy()] * 2
    s3b, s3p, seen = engine.stage3_aggregate_orders, engine.stage3_compute_pop_orders, []

    def buildings(st):
        cash = st.bldg_cash_reserve.copy()
        s3b(st)
        seen.append([np.allclose(st.bldg_reserved_cash, _reserve(st, cash, history[-back]), rtol=1e-9, atol=1e-6) for back in (1, 2)])

    def residents(st):
        s3p(st)
        k = (st.pop_size > 0) & (st.pop_basket_target_cost > 0.0) & (st.pop_cash >= st.pop_basket_target_cost)
        seen[-1] += [np.allclose(_basket_value(st, history[-back])[k], st.pop_basket_target_cost[k], rtol=1e-9) for back in (1, 2)]

    monkeypatch.setattr(engine, "stage3_aggregate_orders", buildings)
    monkeypatch.setattr(engine, "stage3_compute_pop_orders", residents)
    for _ in range(8):
        _week(core)
        history.append(core.state.market_current_price.copy())
    # week 1: both tables hold the starting prices; from week 2 on only one of them fits
    assert seen[0] == [True] * 4
    want = [True, False, True, False] if lag else [False, True, False, True]
    assert seen[1:] == [want] * 7


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_first_week_is_the_same_and_money_stays_closed(scenario):
    off, on = _core(False, scenario), _core(True, scenario)
    off.step_week()
    on.step_week()
    for name in ("pop_cash", "country_treasury", "bldg_cash_reserve", "market_current_price", "pop_order_good_qty", "region_stockpile"):
        assert np.array_equal(getattr(off.state, name), getattr(on.state, name)), name
    money = on.state.total_system_money()
    for _ in range(30):
        _week(on)
        money += float(on.state.tick_money_minted) - float(on.state.tick_money_burned)
        assert on.state.total_system_money() == pytest.approx(money, abs=1e-4)
    assert not np.array_equal(off.state.market_current_price, on.state.market_current_price)


def test_with_the_basket_basis_fulfilment_uses_the_same_order_prices(monkeypatch):
    core = _core(True, "scenario_1836", basket=True)
    for _ in range(3):
        _week(core)
    last, s8, got = core.state.market_current_price.copy(), engine.stage8_pops_lifecycle, {}

    def life(st, value=None):
        got["value"] = value.copy()
        order, st.pop_order_good_qty = st.pop_order_good_qty, st.pop_alloc_good_qty
        got["mine"] = _basket_value(st, last)
        st.pop_order_good_qty = order
        s8(st, value)

    monkeypatch.setattr(engine, "stage8_pops_lifecycle", life)
    core.step_week()
    live = got["value"] > 0.0
    assert live.any() and np.allclose(got["value"][live], got["mine"][live], rtol=1e-12)


# ------------------------------------------------------------------------------------------------ switching on
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_off_is_the_default_and_leaves_no_trace(monkeypatch, tmp_path, scenario):
    monkeypatch.delenv(L.ENV_FLAG, raising=False)
    monkeypatch.delenv(B.ENV_FLAG, raising=False)
    core = _core(None, scenario, basket=None)
    assert core.state.m4_price_lag == {} and context_of(core) == NO_CONTEXT
    assert L.order_prices(core.state) is core.state.market_prev_price
    env = _env(save_simulation(core, tmp_path / "off.sav"))
    assert "m4_price_lag" not in env and env["__save_format__"] == 6
    hashes = {_core(lag, scenario, basket=b).get_state_hash() for lag in (False, True) for b in (False, True)}
    assert len(hashes) == 4 and core.get_state_hash() in hashes  # four different games


@pytest.mark.parametrize("value,on", [("1", True), ("0", False), ("true", False), ("", False)])
def test_the_flag_is_read_once_at_the_start(monkeypatch, value, on):
    monkeypatch.setenv(L.ENV_FLAG, value)
    core = _core(None)
    assert L.is_on(core.state) is on and not L.is_on(_core(False).state) and not B.is_on(core.state)
    monkeypatch.delenv(L.ENV_FLAG)
    assert L.is_on(core.state) is on and validate_loaded_state(core.state) == []


@pytest.mark.parametrize("value", ["false", "true", "0", "1", "", 0, 1, 1.0, [], np.bool_(True), np.bool_(False)])
def test_only_true_false_or_nothing_is_taken_as_the_setting(monkeypatch, value):
    """A text "false" or a 0 is refused, never read as ON; the flag does not decide for a wrong value either."""
    for flag in ("0", "1"):
        monkeypatch.setenv(L.ENV_FLAG, flag)
        with pytest.raises(L.PriceLagError, match="True·False·None"):
            SimulationCore.load_scenario(ROOT / "data" / "scenario_1957.json", price_lag=value)


def test_not_in_m1_and_with_no_other_test_than_the_basket_basis(monkeypatch):
    m1 = ROOT / "data" / "m1_scenario.json"
    with pytest.raises(L.PriceLagError, match="1836·1957·2035"):
        SimulationCore.load_scenario(m1, price_lag=True)
    for scenario, other in (("scenario_2035", {"m5b_power": True}), ("scenario_2035", {"m5b_settlement": True}),
                            ("scenario_2035", {"m5b_power": True, "m5b_settlement": True, "m5b_combined": True}),
                            ("scenario_1957", {"civil_journal": True}), ("scenario_1836", {"pol21": True}),
                            ("scenario_1836", {"relief_pilot": True}), ("scenario_1836", {"resource_discovery": True})):
        with pytest.raises(L.PriceLagError, match="다른 시험 설정"):
            _core(True, scenario, **other)
    monkeypatch.setenv(L.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(m1).state.m4_price_lag == {}
    st = _core(None, "scenario_2035", m5b_power=True).state
    assert st.m5b_power and not L.is_on(st)


# ------------------------------------------------------------------------------------------------ saves
def _env(p: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("basket", [False, True])
def test_a_saved_game_goes_on_the_same(monkeypatch, tmp_path, scenario, basket):
    for flag in (L.ENV_FLAG, B.ENV_FLAG):
        monkeypatch.delenv(flag, raising=False)
    core = _core(True, scenario, basket=basket)
    core.set_player_country(1)
    for _ in range(3):
        _week(core)
    p = save_simulation(core, tmp_path / "on.sav")
    env = _env(p)
    assert env["__save_format__"] == 4702 and env["with_basket_basis"] is basket and ("m4_basket_basis" in env["state"]) is basket
    again = load_simulation(p, experiment=context_of(core))
    assert again.state.m4_price_lag == core.state.m4_price_lag and again.state.m4_basket_basis == core.state.m4_basket_basis
    assert again.player_country_id == 1 and save_simulation(again, tmp_path / "again.sav").read_bytes() == p.read_bytes()
    for _ in range(6):
        _week(core)
        _week(again)
        assert again.get_state_hash() == core.get_state_hash()


def test_only_a_running_game_of_the_same_rules_opens_its_save(monkeypatch, tmp_path):
    games = {(lag, b): _core(lag, basket=b) for lag in (False, True) for b in (False, True)}
    saves = {k: save_simulation(c, tmp_path / f"{k[0]}{k[1]}.sav") for k, c in games.items()}
    monkeypatch.setenv(L.ENV_FLAG, "1")  # the flags alone open nothing: the running game decides
    monkeypatch.setenv(B.ENV_FLAG, "1")
    for (lag, b), p in saves.items():
        before = p.read_bytes()
        contexts = {k: context_of(c) for k, c in games.items()} | {
            "none": NO_CONTEXT, "1836": context_of(_core(lag, "scenario_1836", basket=b) if lag or b else games[(True, True)]),
            "power": context_of(_core(False, "scenario_2035", m5b_power=True))}
        for k, ctx in contexts.items():
            if k == (lag, b) or not (lag or b):  # its own rules, or an ordinary save (opens anywhere, stays OFF)
                assert load_simulation(p, experiment=ctx).get_state_hash() == games[(lag, b)].get_state_hash()
            else:
                with pytest.raises(SaveLoadError, match="시험 전용 저장"):
                    load_simulation(p, experiment=ctx)
        assert p.read_bytes() == before


def test_the_other_2035_test_saves_and_this_one_never_open_each_other(monkeypatch, tmp_path):
    """5201-5204 (settlement, power, both) next to this save: each opens in its own game only, and this rule's block hidden in one
    of theirs is refused and left alone."""
    monkeypatch.delenv(B.ENV_FLAG, raising=False)
    monkeypatch.delenv(L.ENV_FLAG, raising=False)
    kinds = {"settlement": {"m5b_settlement": True}, "power": {"m5b_power": True},
             "both": {"m5b_settlement": True, "m5b_power": True, "m5b_combined": True}}
    games = {k: _core(False, "scenario_2035", **kw) for k, kw in kinds.items()} | {"mine": _core(True, "scenario_2035")}
    saves = {k: save_simulation(c, tmp_path / f"{k}.sav") for k, c in games.items()}
    formats = {k: _env(p)["__save_format__"] for k, p in saves.items()}
    assert formats["both"] == 5204 and formats["mine"] == 4702 and len(set(formats.values())) == 4
    for k, p in saves.items():
        before = p.read_bytes()
        for other, c in games.items():
            if other == k:
                assert load_simulation(p, experiment=context_of(c)).get_state_hash() == c.get_state_hash()
            else:
                with pytest.raises(SaveLoadError):
                    load_simulation(p, experiment=context_of(c))
        assert p.read_bytes() == before
    block = _env(saves["mine"])["state"]["m4_price_lag"]
    for k in kinds:
        env = _env(saves[k])
        env["state"]["m4_price_lag"] = block
        p = tmp_path / f"{k}_mixed.sav"
        p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
        before = p.read_bytes()
        with pytest.raises(SaveLoadError):
            load_simulation(p, experiment=context_of(games[k]))
        assert p.read_bytes() == before


@pytest.mark.parametrize("damage", ["block_version", "block_extra", "block_missing", "block_scenario", "scenario", "map", "player",
                                    "other_block", "version_true", "format_6", "format_basket", "both_false", "both_text",
                                    "basket_missing", "basket_empty", "plain", "plain_empty", "in_basket_save", "repeated_key"])
def test_a_damaged_save_is_refused_and_left_alone(tmp_path, damage):
    core = _core(True, basket=True)
    env = _env(save_simulation(core, tmp_path / "on.sav"))
    inner, ctx = env["state"], context_of(core)
    if damage == "block_version":
        inner["m4_price_lag"]["version"] = 2
    elif damage == "block_extra":
        inner["m4_price_lag"]["x"] = 1
    elif damage == "block_missing":
        del inner["m4_price_lag"]
    elif damage == "block_scenario":
        inner["m4_price_lag"]["scenario_id"] = "scenario_1836"
    elif damage == "scenario":
        env["scenario_id"] = "scenario_1836"
    elif damage == "map":
        env["geo_map_id"] = "other"
    elif damage == "player":
        env["player"]["code"] = "XXX"
    elif damage == "other_block":
        inner["m5a_journal"] = {"version": 1}
    elif damage == "version_true":
        env["__experiment_version__"] = True
    elif damage == "format_6":
        env["__save_format__"] = 6
    elif damage == "format_basket":
        env["__save_format__"] = 4701
    elif damage == "both_false":
        env["with_basket_basis"] = False
        ctx = context_of(_core(True))
    elif damage == "both_text":
        env["with_basket_basis"] = "yes"
    elif damage == "basket_missing":
        del inner["m4_basket_basis"]
    elif damage == "basket_empty":
        inner["m4_basket_basis"] = {}
    elif damage == "plain":
        del inner["m4_basket_basis"]
    elif damage == "plain_empty":
        del inner["m4_basket_basis"]
        inner["m4_price_lag"] = {}
    elif damage == "in_basket_save":  # the block hidden inside the basket basis envelope
        only = _core(False, basket=True)
        env, ctx = _env(save_simulation(only, tmp_path / "basket.sav")), context_of(only)
        env["state"]["m4_price_lag"] = inner["m4_price_lag"]
    raw = msgpack.packb(inner if damage.startswith("plain") else env, use_bin_type=True)
    if damage == "repeated_key":
        assert raw[0] == 0x80 | len(env)
        raw = bytes([raw[0] + 1]) + raw[1:] + msgpack.packb("__save_format__") + msgpack.packb(6)
    p = tmp_path / "bad.sav"
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(raw))
    before = p.read_bytes()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before


def test_the_window_worker_restores_the_player_and_refuses_from_a_normal_game(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    app = QApplication.instance() or QApplication([])
    core = _core()
    core.set_player_country(1)
    p = str(save_simulation(core, tmp_path / "on.sav"))
    path = str(ROOT / "data" / "scenario_1957.json")
    for flag in (L.ENV_FLAG, B.ENV_FLAG):
        monkeypatch.delenv(flag, raising=False)
    normal, said = SimWorker(path, 0), []
    normal.load_failed.connect(said.append)
    running = normal._core
    assert normal._try_load(p, 0, 1) is None and normal._core is running and "주문 가격 시점 시험" in said[0]
    monkeypatch.setenv(L.ENV_FLAG, "1")
    on = SimWorker(path, 0)
    assert on._try_load(p, 0, 1) == 1 and on._core.get_state_hash() == core.get_state_hash()
    assert app is not None


# ------------------------------------------------------------------------------------------------ the treasury ledger
def test_the_treasury_ledger_changes_nothing_and_adds_up():
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import treasury_ledger as T
    finally:
        sys.path.remove(str(ROOT / "tools"))
    taps = (engine.stage1_clear_escrows, engine.stage4_clear_markets_and_trade, SimulationCore.apply_pending_commands)
    res = T.run("2035", True, True, 30, [30])
    assert taps == (engine.stage1_clear_escrows, engine.stage4_clear_markets_and_trade, SimulationCore.apply_pending_commands)
    assert res["same_hash_as_plain_run"] is True and res["max_ledger_gap"] < 1e-4
    eur = res["weeks"][30]["EUR"]
    assert eur["money"]["space_upkeep"] < 0.0 < eur["money"]["taxes_state_firms"]
    assert sum(eur["qty"]["bought"].values()) > 0.0
