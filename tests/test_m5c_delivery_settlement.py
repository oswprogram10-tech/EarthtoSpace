"""ETS-M5C-D04-SETTLEMENT-A: payment for oxygen and water really received, by contract only, once. OFF by default.

Prices, limits, budgets and weeks below are test input, not approved values."""

from __future__ import annotations

import copy
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (engine before game.space)
from game.ai.controller import evaluate_all_ai_countries
from game.core.commands import DeliveryContractCommand
from game.core.constants import LAW_SLOT_LIFE_SUPPORT, OWNER_CORP, OWNER_COUNTRY, STOCKPILE_OFFSET, encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, validate_loaded_state
from game.core.state_diff import build_state_diff
from game.economy import delivery_settlement as D
from game.economy import life_support_account as LS
from game.politics.registry import end_region_law, set_region_law

ROOT = Path(__file__).resolve().parents[1]
O2, H2O = D.GOODS
EUR, BASE = 2, "mars_arcadia"  # EUR starts under the public guarantee law
PRICE = 11.0
PREPAID = 2.5  # the running contract pays 25% of the local price (10) per unit of capacity


def _core(on: bool | None = True, scenario: str = "scenario_2035", seed: int = 42, player: int = EUR, **kw):
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, m5c_delivery=on, **kw)
    core.set_player_country(player)
    return core


def _rows(core, code: str = BASE) -> tuple[int, int]:
    st = core.state
    r = st.region_code_to_idx[code]
    return r, next(int(b) for b in np.flatnonzero(st.bldg_region_id == r) if O2 in st.bldg_out_good_ids[b])


def _sign(core, good: int = O2, cid: int = EUR, code: str = BASE, **kw) -> DeliveryContractCommand:
    r, b = _rows(core, code)
    v = dict(unit_price=PRICE, qty_limit=1e6, budget=1e6, weeks=100) | kw
    return DeliveryContractCommand(cid, "sign", int(core.state.region_uid[r]), int(core.state.bldg_uid[b]), good, **v)


def _empty_tanks(core, code: str = BASE, keep: float = 0.0) -> None:
    """Test input: no stock of unknown origin, so this week's production is what the residents get."""
    r, _ = _rows(core, code)
    core.state.region_stockpile[r, [g - STOCKPILE_OFFSET for g in D.GOODS]] = keep


def _week(core, *cmds, ai: bool = False) -> None:
    cmds = list(cmds)
    if ai:
        cmds += evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(len(core.state.country_id))
                                                                  if c != core.player_country_id])
    core.enqueue_commands(cmds)
    core.step_week()


def _refusals(core) -> list[str]:
    return [why for _c, why in core.last_command_rejections]


def _contract(core, i: int = 0) -> dict:
    return core.state.m5c_delivery["contracts"][i]


def _signed(**kw):
    core = _core()
    _empty_tanks(core)
    _week(core, _sign(core, **kw))
    assert _refusals(core) == []
    return core


def _economy_hash(core) -> str:
    st = copy.copy(core.state)
    st.m5c_delivery = {}
    return st.compute_state_hash()


# ------------------------------------------------------------------------------------------------ off, on
def test_off_is_the_default_and_leaves_no_trace(monkeypatch, tmp_path):
    monkeypatch.delenv(D.ENV_FLAG, raising=False)
    core = _core(None)
    assert core.state.m5c_delivery == {} and context_of(core) == NO_CONTEXT
    raw = zstd.ZstdDecompressor().decompress(save_simulation(core, tmp_path / "off.sgs").read_bytes())
    env = msgpack.unpackb(raw, raw=False)
    assert "m5c_delivery" not in env and env["__save_format__"] == 6
    _week(core, _sign(core))
    assert _refusals(core) == [D.R_OFF] and core.state.m5c_delivery == {}
    diff = build_state_diff(core, player_country_id=EUR)
    assert diff.delivery is None


def test_the_flag_is_read_at_the_start_and_an_explicit_choice_wins(monkeypatch):
    monkeypatch.setenv(D.ENV_FLAG, "1")
    core = _core(None)
    assert D.is_on(core.state) and not D.is_on(_core(False).state)
    monkeypatch.delenv(D.ENV_FLAG)
    assert D.is_on(core.state) and validate_loaded_state(core.state) == []


def test_not_in_other_scenarios_nor_with_another_test_setting(monkeypatch):
    with pytest.raises(D.DeliveryError):
        _core(True, "m1_scenario", player=0)
    with pytest.raises(D.DeliveryError):
        _core(True, m5b_power=True)
    monkeypatch.setenv(D.ENV_FLAG, "1")
    assert _core(None, "m1_scenario", player=0).state.m5c_delivery == {}
    assert _core(None, m5b_power=True).state.m5c_delivery == {}


@pytest.mark.parametrize("ai", [False, True])
@pytest.mark.parametrize("scenario", ["scenario_1836", "scenario_1957", "scenario_2035"])
def test_without_a_contract_the_economy_is_the_same_to_the_bit(scenario, ai):
    off, on = _core(False, scenario, player=0), _core(True, scenario, player=0)
    for _ in range(6):
        _week(off, ai=ai), _week(on, ai=ai)
        assert off.get_state_hash() == _economy_hash(on)
    assert D.errors(on.state) == [] and on.state.m5c_delivery["contracts"] == []


# ------------------------------------------------------------------------------------------------ what is paid
def test_pays_accepted_units_less_the_running_payment_once_and_moves_no_other_money():
    core = _core()
    _empty_tanks(core)
    st, (r, b) = core.state, _rows(core)
    seen = {}
    settle = D.settle

    def watch(s):
        seen["before"] = (float(s.country_treasury[EUR]), float(s.bldg_revenue[b]), s.country_treasury.copy())
        out = settle(s)
        seen["after"] = (float(s.country_treasury[EUR]), float(s.bldg_revenue[b]), s.country_treasury.copy())
        again = settle(s)  # the same week a second time pays nothing
        assert again == [] and float(s.country_treasury[EUR]) == seen["after"][0]
        return out

    money = st.total_system_money()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(D, "settle", watch)
        _week(core, _sign(core))
    x = _contract(core)["last"]
    people = float(st.region_local_goods[r, 0, 1])
    assert x["accepted"] == x["delivered"] == people == 1950.0 and x["held"] == 0.0 and x["code"] == D.OK
    assert x["prepaid"] == pytest.approx(people * PREPAID) and x["paid"] == pytest.approx(people * (PRICE - PREPAID))
    assert seen["before"][0] - seen["after"][0] == pytest.approx(x["paid"]) == pytest.approx(
        seen["after"][1] - seen["before"][1])
    assert np.flatnonzero(seen["before"][2] != seen["after"][2]).tolist() == [EUR]
    assert st.total_system_money() == pytest.approx(money, abs=1e-6)


def test_stock_in_the_tank_before_the_contract_is_never_paid():
    core = _core()
    r, _ = _rows(core)
    for _ in range(3):
        _week(core)  # three weeks of units made before any contract
    before = float(core.state.region_stockpile[r, O2 - STOCKPILE_OFFSET])
    delivered = 0.0
    _week(core, _sign(core))
    for w in range(30):
        delivered += _contract(core)["last"]["delivered"]
        assert _contract(core)["accepted"] == pytest.approx(max(0.0, delivered - before), abs=1e-3)
        _week(core)
    assert _contract(core)["accepted"] > 0.0


def test_units_of_unknown_origin_are_held():
    core = _signed()
    r, _ = _rows(core)
    paid = _contract(core)["paid"]
    _empty_tanks(core)
    D.before_production(core.state)  # the record follows the emptied tank
    core.state.region_stockpile[r, O2 - STOCKPILE_OFFSET] = 1000.0  # test input: appeared from nowhere on record
    _week(core)
    x = _contract(core)["last"]
    assert x["held"] == pytest.approx(1000.0) and x["accepted"] == pytest.approx(x["delivered"] - 1000.0)
    assert _contract(core)["paid"] - paid == pytest.approx(x["accepted"] * (PRICE - PREPAID))


def test_partial_supply_pays_only_what_arrived_and_the_shortage_stays():
    core = _signed()
    st, (r, b) = core.state, _rows(core)
    _empty_tanks(core)
    st.bldg_out_qty_per_lvl[b, :2] = 400.0  # test input: a plant too small for the base
    _week(core)
    x = _contract(core)["last"]
    assert 0.0 < x["delivered"] < st.region_local_goods[r, 0, 1] and st.region_local_goods[r, 0, 3] > 0.5
    assert x["accepted"] == pytest.approx(x["delivered"]) and x["paid"] == pytest.approx(x["accepted"] * (PRICE - PREPAID))
    _empty_tanks(core)
    st.bldg_out_qty_per_lvl[b, :2] = 0.0
    paid = _contract(core)["paid"]
    _week(core)
    assert _contract(core)["last"]["accepted"] == 0.0 and _contract(core)["paid"] == paid
    assert st.region_local_goods[r, 0, 3] == 1.0


def test_idle_capacity_is_availability_and_is_not_taken_off_the_delivery():
    """Half the ice: the running contract still pays the whole capacity; only its part on units made is taken off."""
    core = _core()
    _empty_tanks(core)
    r, b = _rows(core)
    produce = game.core.engine.stage5_finalize_production

    def half(st):
        st.bldg_alloc_in_qty[b] *= 0.5
        produce(st)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(game.core.engine, "stage5_finalize_production", half)
        _week(core, _sign(core))
    x = _contract(core)["last"]
    assert core.state.bldg_min_input_ratio[b] == pytest.approx(0.5) and x["accepted"] == 1950.0
    assert x["prepaid"] == pytest.approx(1950.0 * PREPAID)


def test_a_price_below_the_running_payment_adds_nothing():
    core = _signed(unit_price=2.0)
    x = _contract(core)["last"]
    assert x["accepted"] == 1950.0 and x["paid"] == x["unpaid"] == 0.0 and x["code"] == D.H_PREPAID


@pytest.mark.parametrize("what", ["budget", "quantity", "treasury"])
def test_limits_cap_the_payment_and_unpaid_is_no_debt(what):
    core = _signed(**{"budget": dict(budget=20_000.0), "quantity": dict(qty_limit=2_500.0), "treasury": {}}[what])
    st = core.state
    if what == "treasury":
        st.country_treasury[EUR] = 0.0
    paid0 = _contract(core)["paid"]
    _week(core)
    c, x = _contract(core), _contract(core)["last"]
    if what == "budget":
        assert c["paid"] == pytest.approx(20_000.0) and x["unpaid"] > 0.0 and x["code"] == D.H_BUDGET
    elif what == "quantity":
        assert c["accepted"] == 2_500.0 and x["held"] == pytest.approx(x["delivered"] - x["accepted"])
        assert c["paid"] == pytest.approx(2_500.0 * (PRICE - PREPAID))
    else:
        assert x["reserved"] == x["paid"] == 0.0 and x["unpaid"] == pytest.approx(x["claim"]) and x["code"] == D.H_TREASURY
        assert st.country_treasury[EUR] >= 0.0 and c["paid"] == paid0
        st.country_treasury[EUR] = 1e6
        _week(core)  # money again: this week's units only, the unpaid week is not collected later
        assert c["last"]["paid"] == pytest.approx(c["last"]["claim"]) and c["unpaid"] == pytest.approx(x["unpaid"])
    _week(core), _week(core)
    assert c["paid"] <= c["budget"] and c["accepted"] <= c["qty_limit"] and D.errors(st) == []


def test_two_contracts_and_the_week_s_other_purchases_share_one_real_treasury():
    core = _core()
    _empty_tanks(core)
    st = core.state
    _week(core, _sign(core), _sign(core, H2O))
    assert [c["good"] for c in st.m5c_delivery["contracts"]] == [O2, H2O]
    _empty_tanks(core)
    st.country_treasury[EUR] = 25_000.0
    market = game.core.engine.stage4_clear_markets_and_trade
    left = {}

    def buy(s, *a, **k):
        out = market(s, *a, **k)
        s.bldg_cash_reserve[0] += s.country_treasury[EUR] - min(s.country_treasury[EUR], 9_000.0)  # test: other purchases
        s.country_treasury[EUR] = left["cash"] = min(float(s.country_treasury[EUR]), 9_000.0)
        return out

    with pytest.MonkeyPatch.context() as m:
        m.setattr(game.core.engine, "stage4_clear_markets_and_trade", buy)
        _week(core)
    a, b = (c["last"] for c in st.m5c_delivery["contracts"])
    assert a["reserved"] + b["reserved"] <= 25_000.0 + 1e-6
    assert a["paid"] + b["paid"] == pytest.approx(left["cash"]) and a["unpaid"] + b["unpaid"] > 0.0


def test_two_plants_are_paid_for_their_own_units_only():
    core = _core()
    _empty_tanks(core)
    st, (r, b) = core.state, _rows(core)
    other = next(int(k) for k in np.flatnonzero(st.bldg_region_id == r) if k != b and st.bldg_level[k] > 0)
    _week(core, _sign(core))
    lots = D._lots(st, r, O2)
    n = sum(x[2] for x in lots)
    lots[:] = [[0, int(st.bldg_uid[other]), n / 2, 0.0], [0, int(st.bldg_uid[b]), n / 2, PREPAID]]
    st.region_stockpile[r, O2 - STOCKPILE_OFFSET] = n
    need = float(st.pop_size[st.pop_region_id == r].sum())
    _week(core)
    x = _contract(core)["last"]
    assert x["delivered"] == need and x["accepted"] == pytest.approx(max(0.0, need - n / 2))
    assert D.errors(st) == []


# ------------------------------------------------------------------------------------------------ law, authority, supplier, term
def test_no_law_no_signature_and_a_region_law_counts_before_the_national_one():
    core = _core(player=0)  # USA starts under the market law
    _empty_tanks(core, "luna_shackleton")
    st = core.state
    order = _sign(core, cid=0, code="luna_shackleton")
    _week(core, order)
    assert _refusals(core) == [D.H_LAW]
    r, _ = _rows(core, "luna_shackleton")
    set_region_law(st, r, LAW_SLOT_LIFE_SUPPORT, 1, "regional_autonomy", "statute")
    _empty_tanks(core, "luna_shackleton")
    _week(core, order)
    c = _contract(core)
    assert _refusals(core) == [] and c["last"]["paid"] > 0.0
    end_region_law(st, r, LAW_SLOT_LIFE_SUPPORT)
    paid = c["paid"]
    _week(core)
    assert c["last"]["code"] == D.H_LAW and c["last"]["paid"] == 0.0 and c["paid"] == paid
    assert c["last"]["held"] == c["last"]["delivered"] > 0.0  # the residents still received everything


@pytest.mark.parametrize("value", [0, 2])
def test_other_laws_hold_the_payment(value):
    core = _signed()
    core.state.country_laws[EUR, LAW_SLOT_LIFE_SUPPORT] = value
    paid = _contract(core)["paid"]
    _week(core)
    assert _contract(core)["last"]["code"] == D.H_LAW and _contract(core)["paid"] == paid


def test_a_base_that_changes_hands_is_held_for_both_countries():
    core = _signed()
    st, (r, b) = core.state, _rows(core)
    st.region_owner_country_id[r] = 1  # China: public guarantee law too
    before = _contract(core)["paid"]
    _week(core, _sign(core))
    assert _refusals(core) == [D.R_REGION]
    assert _contract(core)["last"]["code"] == D.H_AUTHORITY and _contract(core)["paid"] == before
    _week(core, _sign(core, cid=1))
    assert _refusals(core) == [D.R_OWNER]  # the plant still belongs to the old owner: no agreement on record
    st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_COUNTRY, 1)
    _week(core, _sign(core, cid=1))
    assert _refusals(core) == [] and [c["last"]["paid"] > 0.0 for c in st.m5c_delivery["contracts"]] == [False, False]


@pytest.mark.parametrize("case", ["sold", "bankrupt", "demolished"])
def test_a_missing_or_changed_supplier_is_held(case):
    core = _signed()
    st, (_r, b) = core.state, _rows(core)
    if case == "sold":
        st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_CORP, 0)
    elif case == "bankrupt":
        st.bldg_is_bankrupt[b] = 1
    else:
        st.bldg_level[b] = 0
    paid, money = _contract(core)["paid"], st.total_system_money()
    _week(core)
    assert _contract(core)["last"]["code"] == D.H_SUPPLIER and _contract(core)["paid"] == paid
    assert st.total_system_money() == pytest.approx(money, abs=1e-6)


def test_a_paused_plant_is_paid_for_units_delivered_from_the_tank_and_no_money_is_lost():
    core = _signed()
    st, (r, b) = core.state, _rows(core)
    st.bldg_throttle[b] = 0.0
    money, cash = st.total_system_money(), float(st.bldg_cash_reserve[b])
    _week(core)
    x = _contract(core)["last"]
    assert x["paid"] > 0.0 and st.bldg_cash_reserve[b] == pytest.approx(cash + x["paid"])
    assert st.total_system_money() == pytest.approx(money, abs=1e-6)
    a = LS.account(st, r)
    assert a.treasury_paid == 0.0 and a.delivery_rule


def test_expiry_and_ending_stop_the_payment():
    core = _signed(weeks=2)
    _week(core)
    c = _contract(core)
    paid = c["paid"]
    _week(core), _week(core)
    assert c["paid"] == paid and c["settled_week"] == 1 and D.errors(core.state) == []
    _week(core, _sign(core))  # a new contract after the old one: old stock is not carried over
    assert _refusals(core) == [] and _contract(core, 1)["last"]["accepted"] == 0.0
    _week(core, DeliveryContractCommand(EUR, "end", contract_id=2))
    assert _refusals(core) == [] and D.errors(core.state) == []
    _week(core, DeliveryContractCommand(EUR, "end", contract_id=2), DeliveryContractCommand(1, "end", contract_id=2))
    assert _refusals(core) == [D.R_CONTRACT] * 2


@pytest.mark.parametrize("bad", [dict(unit_price=0.0), dict(unit_price=float("nan")), dict(qty_limit=-1.0),
                                 dict(budget=float("inf")), dict(weeks=0), dict(weeks=1.5), dict(unit_price=True)])
def test_bad_values_are_refused(bad):
    core = _core()
    _week(core, _sign(core, **bad))
    assert _refusals(core) == [D.R_VALUES] and core.state.m5c_delivery["contracts"] == []


def test_one_open_contract_per_plant_and_good():
    core = _core()
    _week(core, _sign(core), _sign(core, unit_price=12.0), _sign(core, H2O))
    assert _refusals(core) == [D.R_DUPLICATE] and len(core.state.m5c_delivery["contracts"]) == 2


# ------------------------------------------------------------------------------------------------ save, resume
def test_save_and_resume_settle_each_week_once(tmp_path):
    core = _signed(budget=60_000.0)
    _week(core, _sign(core, H2O), ai=True)
    p = save_simulation(core, tmp_path / "a.sgs")
    again = load_simulation(p, experiment=context_of(core))
    assert again.state.m5c_delivery == core.state.m5c_delivery and again.player_country_id == EUR
    assert again.get_state_hash() == core.get_state_hash()
    assert save_simulation(again, tmp_path / "b.sgs").read_bytes() == p.read_bytes()
    for _ in range(5):
        _week(core, ai=True), _week(again, ai=True)
        assert again.get_state_hash() == core.get_state_hash()
    assert _contract(again)["paid"] == _contract(core)["paid"] == pytest.approx(60_000.0)


def _env(p: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)


def _write(p: Path, env: dict) -> Path:
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return p


def test_only_a_game_with_the_setting_opens_its_save(tmp_path):
    core = _signed()
    p = save_simulation(core, tmp_path / "on.sgs")
    raw = p.read_bytes()
    for ctx in (None, NO_CONTEXT, context_of(_core(False)), context_of(_core(False, m5b_power=True)),
                context_of(_core(True, "scenario_1957", player=0))):
        with pytest.raises(SaveLoadError):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == raw
    env = _env(p)
    with pytest.raises(SaveLoadError, match="다른 저장에"):  # the block smuggled into a normal save
        load_simulation(_write(tmp_path / "plain.sgs", env["state"]), experiment=context_of(core))


@pytest.mark.parametrize("field,value", [("settled_week", -1), ("paid", 0.0), ("budget", 1.0), ("start", 99),
                                         ("good", 60), ("unit_price", 0.0), ("reserved", 5.0), ("id", 7)])
def test_a_changed_contract_record_is_refused(tmp_path, field, value):
    core = _signed()
    env = _env(save_simulation(core, tmp_path / "on.sgs"))
    env["state"]["m5c_delivery"]["contracts"][0][field] = value
    with pytest.raises(SaveLoadError):
        load_simulation(_write(tmp_path / "bad.sgs", env), experiment=context_of(core))


def test_a_changed_tank_record_is_refused(tmp_path):
    core = _signed()
    env = _env(save_simulation(core, tmp_path / "on.sgs"))
    tank = env["state"]["m5c_delivery"]["tanks"][str(int(core.state.region_uid[_rows(core)[0]]))][str(O2)]
    tank[-1][2] += 500.0
    with pytest.raises(SaveLoadError, match="실제 재고와"):
        load_simulation(_write(tmp_path / "bad.sgs", env), experiment=context_of(core))


# ------------------------------------------------------------------------------------------------ what the screen says
def test_the_screen_shows_the_contract_and_keeps_the_running_payment_apart():
    core = _signed()
    r, _ = _rows(core)
    diff = build_state_diff(core, player_country_id=EUR)
    text = D.panel_text(diff.delivery[r])
    assert "지급 16,575" in text and "빚이 아님" in text and "정산함" in text
    assert diff.life_support[r].treasury_paid == pytest.approx(30_000.0)
    assert set(diff.delivery) == {core.state.region_code_to_idx[c] for c in (BASE, "earth_geo_station")}
    other = D.panel_text(diff.delivery[core.state.region_code_to_idx["earth_geo_station"]])
    assert "공급 계약 없음" in other and "출처를 모르는 재고" in other
