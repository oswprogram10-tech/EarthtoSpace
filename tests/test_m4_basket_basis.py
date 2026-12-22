"""ETS-M4-CONSUMPTION-PRICE-BASIS-R1: fulfilment reads the goods received at the prices they were ordered at. OFF (the
default) computes, saves and hashes nothing; ON changes neither orders, prices nor payments of the week, and never makes a
real lack of money or goods look better."""

from __future__ import annotations

import os
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine as engine
from game.ai.controller import evaluate_all_ai_countries
from game.core.constants import GOOD_ID_BY_CODE, MARKET_GOOD_COUNT
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, validate_loaded_state
from game.population import basket_basis as B

ROOT = Path(__file__).resolve().parents[1]
CLOTHES = int(GOOD_ID_BY_CODE["goods.clothes"])
SCENARIOS = ("scenario_1836", "scenario_1957", "scenario_2035")
MONEY = ("pop_cash", "country_treasury", "bldg_cash_reserve", "bldg_revenue", "bldg_input_cost", "country_investment_pool")
MARKET = ("pop_order_good_qty", "pop_alloc_good_qty", "pop_basket_spent", "pop_basket_target_cost", "market_current_price",
          "market_buy_orders", "market_sell_orders", "region_stockpile")


def _core(rule: bool | None = True, scenario: str = "scenario_1957", seed: int = 42, **kw) -> SimulationCore:
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, basket_basis=rule, **kw)
    core.set_player_country(0)
    return core


def _week(core) -> None:
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(core.state.country_id.shape[0]))))
    core.step_week()


def _by_hand(st, order_price) -> np.ndarray:
    """Received goods at the order prices / the full basket, in plain Python-level NumPy."""
    r = st.pop_region_id
    price = np.concatenate([order_price[st.region_market_id[r], :MARKET_GOOD_COUNT], st.region_local_goods[r, :, 2]], axis=1)
    value = (st.pop_alloc_good_qty * np.where(price > 0.0, price, 1.0)).sum(axis=1)
    t = st.pop_basket_target_cost
    return np.where(t > 0.0, np.minimum(1.0, value / np.where(t > 0.0, t, 1.0)), 1.0)


def _tapped_week(core, monkeypatch, before_market=None) -> dict:
    """One week without AI; the fulfilment of the week and both ways to compute it."""
    out: dict = {}
    s4, s8 = engine.stage4_clear_markets_and_trade, engine.stage8_pops_lifecycle

    def market(st, *a, **k):
        out["order_price"] = st.market_prev_price.copy()
        if before_market is not None:
            before_market(st)
        return s4(st, *a, **k)

    def life(st, *a, **k):
        n = st.pop_id.shape[0]
        out["goods"] = _by_hand(st, out["order_price"])
        t = st.pop_basket_target_cost
        out["paid"] = np.where(t > 0.0, np.minimum(1.0, st.pop_basket_spent / np.where(t > 0.0, t, 1.0)), 1.0)
        out["ordered"], out["received"] = st.pop_order_good_qty.copy(), st.pop_alloc_good_qty.copy()
        out["live"] = st.pop_size[:n] > 0
        out["people"] = np.where(out["live"], st.pop_size[:n], 0).astype(np.float64)
        s8(st, *a, **k)
        out["used"] = st.pop_basket_fulfillment[:n].copy()

    with monkeypatch.context() as m:
        m.setattr(engine, "stage4_clear_markets_and_trade", market)
        m.setattr(engine, "stage8_pops_lifecycle", life)
        core.step_week()
    return out


# ------------------------------------------------------------------------------------------------ the rule
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_first_week_price_fall_is_not_unmet_need(monkeypatch, scenario):
    off, on = _tapped_week(_core(False, scenario), monkeypatch), _tapped_week(_core(True, scenario), monkeypatch)
    for w in (off, on):
        assert w["received"].sum() / w["ordered"].sum() > 0.97  # almost everything ordered arrived
    live = off["live"]
    assert np.array_equal(off["used"][live], off["paid"][live]) and off["used"][live].max() < 0.7  # yet read as 60%
    assert np.allclose(on["used"][live], on["goods"][live], rtol=0, atol=1e-12)
    assert np.average(on["used"], weights=on["people"]) > 0.95  # 2035: the space bases really lack about a fifth


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_week_itself_orders_pays_and_delivers_the_same(scenario):
    """The rule reads the finished market; what it changes begins with the living standard of stage 8."""
    off, on = _core(False, scenario), _core(True, scenario)
    off.step_week()
    on.step_week()
    for name in MONEY + MARKET:
        assert np.array_equal(getattr(off.state, name), getattr(on.state, name)), name
    assert off.state.total_system_money() == on.state.total_system_money()
    assert np.array_equal(off.state.tick_goods_consumed, on.state.tick_goods_consumed)
    assert not np.array_equal(off.state.pop_sol, on.state.pop_sol)


def test_missing_money_still_lowers_fulfilment_by_what_it_cut(monkeypatch):
    core = _core()
    for _ in range(30):
        _week(core)
    st = core.state
    rich = _tapped_week(core, monkeypatch)
    p = int(np.argmax(np.where(st.region_has_atmosphere[st.pop_region_id] == 1, st.pop_size, 0)))
    assert rich["used"][p] > 0.95
    st.pop_cash[p] = 0.35 * float(st.pop_basket_target_cost[p])  # about a third of last week's basket
    poor = _tapped_week(core, monkeypatch)
    assert poor["used"][p] == pytest.approx(0.35, abs=0.02)
    assert poor["used"][p] == pytest.approx(poor["goods"][p], abs=1e-12)


def test_missing_goods_are_not_hidden_by_the_price_rise_they_cause(monkeypatch):
    """Only half of the ordered clothes exist: their price jumps and the payment for the half looks like a full basket."""
    def lose_clothes(st):
        market = st.region_market_id[st.bldg_region_id]
        for m in range(st.market_id.shape[0]):
            want = float(st.pop_order_good_qty[st.region_market_id[st.pop_region_id] == m, CLOTHES].sum())
            made = (st.bldg_out_good_ids == CLOTHES) & (market == m)[:, None]
            have = float(st.bldg_prev_tick_actual_output[made].sum())
            if have > 0.0:
                st.bldg_prev_tick_actual_output[made] *= min(1.0, 0.5 * want / have)

    mean, clothes = {}, {}
    for rule in (False, True):
        core = _core(rule)
        for _ in range(30):
            _week(core)
        w = _tapped_week(core, monkeypatch, before_market=lose_clothes)
        clothes[rule] = w["received"][:, CLOTHES].sum() / w["ordered"][:, CLOTHES].sum()
        mean[rule] = {k: float(np.average(w[k], weights=w["people"])) for k in ("used", "goods", "paid")}
    assert all(0.4 < c < 0.7 for c in clothes.values()), clothes
    assert mean[False]["used"] == mean[False]["paid"] > mean[False]["goods"] + 0.03, mean  # partly hidden without the rule
    assert mean[True]["used"] == pytest.approx(mean[True]["goods"], abs=1e-12) and mean[True]["used"] < 0.96, mean


def test_the_import_duty_in_the_price_is_not_extra_consumption():
    """Twice the money for the same goods is the same fulfilment; twice the goods is not."""
    core = _core()
    core.step_week()
    st = core.state
    price = st.market_prev_price.copy()
    a = B.received_value(st, price)
    st.pop_basket_spent *= 2.0
    assert np.array_equal(B.received_value(st, price), a)
    st.pop_alloc_good_qty *= 2.0
    assert np.allclose(B.received_value(st, price), 2.0 * a, rtol=1e-12)


# ------------------------------------------------------------------------------------------------ switching on
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_off_is_the_default_and_leaves_no_trace(monkeypatch, tmp_path, scenario):
    monkeypatch.delenv(B.ENV_FLAG, raising=False)
    core = _core(None, scenario)
    assert core.state.m4_basket_basis == {} and context_of(core) == NO_CONTEXT
    env = _env(save_simulation(core, tmp_path / "off.sav"))
    assert "m4_basket_basis" not in env and env["__save_format__"] == 6
    assert _core(True, scenario).get_state_hash() != core.get_state_hash()  # ON is a different game


@pytest.mark.parametrize("value,on", [("1", True), ("0", False), ("true", False), ("", False)])
def test_the_flag_is_read_once_at_the_start(monkeypatch, value, on):
    monkeypatch.setenv(B.ENV_FLAG, value)
    core = _core(None)
    assert B.is_on(core.state) is on and not B.is_on(_core(False).state)
    monkeypatch.delenv(B.ENV_FLAG)
    assert B.is_on(core.state) is on and validate_loaded_state(core.state) == []


@pytest.mark.parametrize("value", ["false", "true", "0", "1", "", 0, 1, 1.0, [], np.bool_(True), np.bool_(False)])
def test_only_true_false_or_nothing_is_taken_as_the_setting(monkeypatch, value):
    """A text "false" or a 0 is refused, never read as ON; the flag does not decide for a wrong value either."""
    for flag in ("0", "1"):
        monkeypatch.setenv(B.ENV_FLAG, flag)
        with pytest.raises(B.BasketBasisError, match="True·False·None"):
            SimulationCore.load_scenario(ROOT / "data" / "scenario_1957.json", basket_basis=value)


def test_not_in_m1_and_never_with_another_test(monkeypatch):
    m1 = ROOT / "data" / "m1_scenario.json"
    with pytest.raises(B.BasketBasisError, match="1836·1957·2035"):
        SimulationCore.load_scenario(m1, basket_basis=True)
    for scenario, other in (("scenario_2035", {"m5b_power": True}), ("scenario_2035", {"m5b_settlement": True}),
                            ("scenario_2035", {"m5b_power": True, "m5b_settlement": True, "m5b_combined": True}),
                            ("scenario_1957", {"civil_journal": True}), ("scenario_1836", {"pol21": True}),
                            ("scenario_1836", {"relief_pilot": True}), ("scenario_1836", {"resource_discovery": True})):
        with pytest.raises(B.BasketBasisError, match="다른 시험 설정"):
            _core(True, scenario, **other)
    monkeypatch.setenv(B.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(m1).state.m4_basket_basis == {}
    st = _core(None, "scenario_2035", m5b_power=True).state
    assert st.m5b_power and not B.is_on(st)


# ------------------------------------------------------------------------------------------------ saves
def _env(p: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_a_saved_game_goes_on_the_same_with_and_without_the_flag(monkeypatch, tmp_path, scenario):
    monkeypatch.delenv(B.ENV_FLAG, raising=False)
    core = _core(True, scenario)
    core.set_player_country(1)
    for _ in range(3):
        _week(core)
    p = save_simulation(core, tmp_path / "on.sav")
    first = load_simulation(p, experiment=context_of(core))
    monkeypatch.setenv(B.ENV_FLAG, "1")
    second = load_simulation(p, experiment=context_of(core))
    assert first.state.m4_basket_basis == core.state.m4_basket_basis and first.player_country_id == 1
    assert save_simulation(first, tmp_path / "again.sav").read_bytes() == p.read_bytes()
    for _ in range(6):
        for c in (core, first, second):
            _week(c)
        assert first.get_state_hash() == second.get_state_hash() == core.get_state_hash()


def test_only_a_running_game_of_the_rule_and_scenario_opens_its_save(monkeypatch, tmp_path):
    on = _core()
    p = save_simulation(on, tmp_path / "on.sav")
    before = p.read_bytes()
    monkeypatch.setenv(B.ENV_FLAG, "1")  # the flag alone opens nothing: the running game decides
    others = (NO_CONTEXT, None, context_of(_core(False)), context_of(_core(True, "scenario_1836")),
              context_of(_core(False, "scenario_2035", m5b_power=True)),
              context_of(_core(False, "scenario_2035", m5b_power=True, m5b_settlement=True, m5b_combined=True)))
    for ctx in others:
        with pytest.raises(SaveLoadError, match="시험 전용 저장"):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before
    off = _core(False)
    q = save_simulation(off, tmp_path / "off.sav")
    assert load_simulation(q, experiment=context_of(on)).get_state_hash() == off.get_state_hash()  # stays OFF


def test_the_other_2035_test_saves_and_this_one_never_open_each_other(monkeypatch, tmp_path):
    """5201-5204 (settlement, power, both) next to this save: each opens in its own game only, and this rule's block hidden in one
    of theirs is refused and left alone."""
    monkeypatch.delenv(B.ENV_FLAG, raising=False)
    kinds = {"settlement": {"m5b_settlement": True}, "power": {"m5b_power": True},
             "both": {"m5b_settlement": True, "m5b_power": True, "m5b_combined": True}}
    games = {k: _core(False, "scenario_2035", **kw) for k, kw in kinds.items()} | {"mine": _core(True, "scenario_2035")}
    saves = {k: save_simulation(c, tmp_path / f"{k}.sav") for k, c in games.items()}
    formats = {k: _env(p)["__save_format__"] for k, p in saves.items()}
    assert formats["both"] == 5204 and formats["mine"] == 4701 and len(set(formats.values())) == 4
    for k, p in saves.items():
        before = p.read_bytes()
        for other, c in games.items():
            if other == k:
                assert load_simulation(p, experiment=context_of(c)).get_state_hash() == c.get_state_hash()
            else:
                with pytest.raises(SaveLoadError):
                    load_simulation(p, experiment=context_of(c))
        assert p.read_bytes() == before
    block = _env(saves["mine"])["state"]["m4_basket_basis"]
    for k in kinds:
        env = _env(saves[k])
        env["state"]["m4_basket_basis"] = block
        p = tmp_path / f"{k}_mixed.sav"
        p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
        before = p.read_bytes()
        with pytest.raises(SaveLoadError):
            load_simulation(p, experiment=context_of(games[k]))
        assert p.read_bytes() == before


@pytest.mark.parametrize("damage", ["block_version", "block_extra", "block_missing", "block_scenario", "scenario", "map",
                                    "player", "other_block", "version_true", "format_6", "plain", "plain_empty", "repeated_key"])
def test_a_damaged_save_is_refused_and_left_alone(tmp_path, damage):
    core = _core()
    env = _env(save_simulation(core, tmp_path / "on.sav"))
    inner = env["state"]
    if damage == "block_version":
        inner["m4_basket_basis"]["version"] = 2
    elif damage == "block_extra":
        inner["m4_basket_basis"]["x"] = 1
    elif damage == "block_missing":
        del inner["m4_basket_basis"]
    elif damage == "block_scenario":
        inner["m4_basket_basis"]["scenario_id"] = "scenario_1836"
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
    elif damage == "plain_empty":
        inner["m4_basket_basis"] = {}
    raw = msgpack.packb(inner if damage.startswith("plain") else env, use_bin_type=True)
    if damage == "repeated_key":
        assert raw[0] == 0x80 | len(env)
        raw = bytes([raw[0] + 1]) + raw[1:] + msgpack.packb("__save_format__") + msgpack.packb(6)
    p = tmp_path / "bad.sav"
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(raw))
    before, state = p.read_bytes(), core.get_state_hash()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=context_of(core))
    assert p.read_bytes() == before and core.get_state_hash() == state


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
    monkeypatch.delenv(B.ENV_FLAG, raising=False)
    normal, said = SimWorker(path, 0), []
    normal.load_failed.connect(said.append)
    running = normal._core
    assert normal._try_load(p, 0, 1) is None and normal._core is running and "충족률 기준 시험" in said[0]
    monkeypatch.setenv(B.ENV_FLAG, "1")
    on = SimWorker(path, 0)
    assert on._try_load(p, 0, 1) == 1 and on._core.get_state_hash() == core.get_state_hash()
    assert app is not None


# ------------------------------------------------------------------------------------------------ the comparison tool
def test_the_ledger_tool_tells_missing_goods_missing_money_and_prices_apart():
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import consumption_basis_ab as ab
    finally:
        sys.path.remove(str(ROOT / "tools"))
    taps = (engine.stage3_compute_pop_orders, engine.stage4_clear_markets_and_trade, engine.stage8_pops_lifecycle)
    off, on = (ab.run("1836", rule, 1, [1], "none", 42) for rule in (False, True))
    assert taps == (engine.stage3_compute_pop_orders, engine.stage4_clear_markets_and_trade, engine.stage8_pops_lifecycle)
    a, b = off["weeks"][1]["all"], on["weeks"][1]["all"]
    assert a["ordered"] == pytest.approx(515673.6, abs=0.05) and a["received"] == pytest.approx(515240.51, abs=0.05)
    assert a["short_people"] == 0 and a["lost_to_cash"] == pytest.approx(0.0, abs=1e-9) and a["lost_to_supply"] < 0.001
    assert a["used"] == a["paid_basis"] == pytest.approx(0.6036, abs=1e-4)
    assert b["used"] == pytest.approx(b["goods_basis"], abs=1e-12) and b["used"] == pytest.approx(0.9993, abs=1e-4)
    assert [off["weeks"][1][k] for k in ("treasury", "food_grain_now")] == [on["weeks"][1][k] for k in ("treasury", "food_grain_now")]
    for r in (off, on):
        assert r["max_money_drift"] < 1e-4 and r["max_pay_gap"] < 1e-6 and r["max_used_gap"] < 1e-12
