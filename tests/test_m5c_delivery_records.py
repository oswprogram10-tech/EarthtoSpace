"""ETS-M5C-D04-SETTLEMENT-A R2: a saved record the rules cannot have written is refused; every record they write, however old
or held, is opened and saved again as it is. Values are test input."""

from __future__ import annotations

import copy

import numpy as np
import pytest

import game.core.engine  # noqa: F401  (engine before game.space)
from game.core.commands import DeliveryContractCommand, ReleaseRegionCommand
from game.core.constants import LAW_SLOT_LIFE_SUPPORT, OWNER_CORP, STOCKPILE_OFFSET, encode_owner_entity_id
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import delivery_settlement as D
from tests.test_m5c_delivery_settlement import EUR, H2O, O2, _core, _empty_tanks, _env, _refusals, _rows, _sign, _signed, _week, _write


def _resumed(core, tmp_path):
    p = save_simulation(core, tmp_path / "ok.sgs")
    again = load_simulation(p, experiment=context_of(core))
    assert again.get_state_hash() == core.get_state_hash()
    assert again.state.m5c_delivery == core.state.m5c_delivery
    return again


def _both_go_on(core, tmp_path, weeks: int = 2):
    again = _resumed(core, tmp_path)
    for _ in range(weeks):
        _week(core), _week(again)
        assert again.get_state_hash() == core.get_state_hash() and D.errors(core.state) == []
    return again


def _refused(core, tmp_path, change) -> None:
    env = _env(save_simulation(core, tmp_path / "on.sgs"))
    change(env["state"]["m5c_delivery"])
    p = _write(tmp_path / "bad.sgs", env)
    raw = p.read_bytes()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=context_of(core))
    assert p.read_bytes() == raw


@pytest.fixture(scope="module")
def paid():
    """Oxygen paid for four weeks (contract 1), water too (contract 2)."""
    core = _signed(budget=1e5)
    _week(core, _sign(core, H2O))
    _week(core), _week(core)
    assert D.errors(core.state) == [] and core.state.m5c_delivery["contracts"][0]["paid"] > 0
    return core


def _c(d, **kw):
    d["contracts"][0].update(kw)


def _l(d, **kw):
    d["contracts"][0]["last"].update(kw)


def _wipe(d):
    _c(d, **{k: 0.0 for k in D._TOTALS})


def _last_paid_moved(d):
    x = d["contracts"][0]["last"]
    x["unpaid"], x["paid"], x["code"] = x["paid"], 0.0, D.H_TREASURY


@pytest.mark.parametrize("change", [
    pytest.param(lambda d: _l(d, paid=0.0), id="last payment gone"),
    pytest.param(lambda d: _l(d, paid=d["contracts"][0]["last"]["paid"] + 1.0), id="last payment more"),
    pytest.param(lambda d: _l(d, accepted=0.0), id="last accepted gone"),
    pytest.param(lambda d: _l(d, delivered=d["contracts"][0]["last"]["delivered"] + 100, held=100.0), id="delivered more"),
    pytest.param(lambda d: _l(d, code=D.H_LAW), id="a held week that paid"),
    pytest.param(lambda d: _l(d, code=D.R_VALUES), id="a refusal as a result"),
    pytest.param(lambda d: _l(d, code=D.H_PREPAID), id="another result"),
    pytest.param(lambda d: _c(d, accepted=0.0), id="accepted total 0 with payments"),
    pytest.param(lambda d: _c(d, accepted=d["contracts"][0]["accepted"] / 2), id="accepted total halved"),
    pytest.param(_wipe, id="totals 0 after a paid week"),
    pytest.param(lambda d: _c(d, payer_uid=9_999), id="no such payer"),
    pytest.param(lambda d: _c(d, payer_uid=0), id="payer 0"),
    pytest.param(lambda d: _c(d, plant_uid=10**9), id="a plant never built"),
    pytest.param(lambda d: _c(d, region_uid=1), id="no such base"),
    pytest.param(lambda d: d["contracts"].pop(0), id="a contract gone"),
    pytest.param(lambda d: d.update(next_id=10**12), id="numbers jump"),
    pytest.param(lambda d: d["tanks"].clear(), id="no tank record"),
    pytest.param(lambda d: d["tanks"].popitem(), id="a base's tank record gone"),
    pytest.param(lambda d: d["tanks"][next(iter(d["tanks"]))].popitem(), id="a good's tank record gone"),
])
def test_a_record_the_rules_never_write_is_refused(paid, tmp_path, change):
    _refused(paid, tmp_path, change)


@pytest.mark.parametrize("lot", [[-1, 104, None, 2.5], [0, 0, None, 2.5], [-1, 0, None, 2.5], [0, 0, None, -1.0],
                                 [0, 10**9, None, 2.5], [0, 104, None, -2.0], [99, 104, None, 2.5]])
def test_a_half_known_origin_is_refused(paid, tmp_path, lot):
    r = str(int(paid.state.region_uid[_rows(paid)[0]]))

    def change(d):
        lots = d["tanks"][r][str(O2)]
        lots[0] = [lot[0], lot[1], lots[0][2], lot[3]]

    core = copy.deepcopy(paid)
    core.state.region_stockpile[_rows(core)[0], O2 - STOCKPILE_OFFSET] += 50.0
    _week(core)
    assert D._lots(core.state, _rows(core)[0], O2)
    _refused(core, tmp_path, change)


def test_one_paid_week_must_equal_the_totals(tmp_path):
    core = _signed()

    def change(d):
        c = d["contracts"][0]
        for k in ("accepted", "claim", "prepaid", "paid"):
            c[k] *= 2

    _refused(core, tmp_path, change)


def test_a_contract_that_never_settled_has_no_totals(tmp_path):
    core = _core()
    cmd = _sign(core)
    for x in (cmd, DeliveryContractCommand(EUR, "end", cmd.region_uid, contract_id=1)):  # both before the same week
        assert D.apply_command(core.state, EUR, x)[0] == D.OK
    _week(core)
    assert core.state.m5c_delivery["contracts"][0]["last"] == {}
    _both_go_on(core, tmp_path)
    _refused(core, tmp_path, lambda d: _c(d, unpaid=5.0, claim=5.0, accepted=5.0 / 11.0))


# ------------------------------------------------------------------------------------------------ what stays allowed
def test_stock_of_unknown_origin_is_opened_held_and_never_paid(tmp_path):
    core = _core()
    _resumed(core, tmp_path)  # before the first week
    _week(core, _sign(core))
    again = _both_go_on(core, tmp_path, 3)
    c = again.state.m5c_delivery["contracts"][0]
    assert c["paid"] == 0.0 and c["last"]["code"] == D.H_NO_UNITS and c["last"]["held"] > 0.0
    r = _rows(again)[0]
    again.state.region_stockpile[r, O2 - STOCKPILE_OFFSET] += 100.0  # an inflow nobody can explain
    D.before_production(again.state)
    assert D._lots(again.state, r, O2)[-1] == [D.UNKNOWN_WEEK, D.UNKNOWN_UID, pytest.approx(100.0), D.UNKNOWN_CREDIT]
    _resumed(again, tmp_path)


def test_every_held_or_limited_week_is_opened_again(tmp_path):
    seen = set()

    def look(core):
        assert D.errors(core.state) == []
        seen.update(c["last"]["code"] for c in core.state.m5c_delivery["contracts"] if c["last"])
        _both_go_on(core, tmp_path, 1)
        assert D.errors(core.state) == []

    for kw in (dict(budget=20_000.0), dict(qty_limit=2_500.0), dict(unit_price=1.0), dict(unit_price=1e-9), dict()):
        core = _signed(**kw)
        for _ in range(3):
            look(core)
    core = _core()  # (the tank's own first stock)
    _week(core, _sign(core))
    look(core)
    core = _signed()
    core.state.country_treasury[EUR] = 0.0
    look(core), look(core)
    core = _signed()
    core.state.country_laws[EUR, LAW_SLOT_LIFE_SUPPORT] = 0
    look(core), look(core)
    for change in (lambda s, r, b: s.bldg_level.__setitem__(b, 0), lambda s, r, b: s.bldg_is_bankrupt.__setitem__(b, 1),
                   lambda s, r, b: s.bldg_owner_entity_id.__setitem__(b, encode_owner_entity_id(OWNER_CORP, 0)),
                   lambda s, r, b: s.region_owner_country_id.__setitem__(r, 0)):
        core = _signed()
        change(core.state, *_rows(core))
        look(core), look(core)
    assert seen == set(D._WEEK_CODES)


def test_two_contracts_on_one_good_share_what_was_delivered(tmp_path):
    core = _core()
    st, (r, b) = core.state, _rows(core)
    other, first = _rows(core, "earth_geo_station")[1], _sign(core)
    st.bldg_region_id[other] = r  # test input: a second plant at the base
    _empty_tanks(core)
    _week(core, first, DeliveryContractCommand(EUR, "sign", first.region_uid, int(st.bldg_uid[other]), O2, unit_price=9.0,
                                               qty_limit=1e6, budget=1e6, weeks=20))
    assert _refusals(core) == []
    for _ in range(4):
        _both_go_on(core, tmp_path, 1)
    a, b = core.state.m5c_delivery["contracts"]
    assert b["last"]["delivered"] == pytest.approx(a["last"]["delivered"] - a["last"]["accepted"])


def test_history_stays_when_the_base_becomes_a_new_country(tmp_path):
    """The payer that lost the base keeps its contract and what it paid, held; the new country signs its own."""
    core = _signed(budget=1e5, weeks=200)
    _week(core)
    r, _b = _rows(core)
    before = copy.deepcopy(core.state.m5c_delivery["contracts"][0])
    _week(core, ReleaseRegionCommand(EUR, (r,), "INDEPENDENT"))
    st, new = core.state, int(core.state.region_owner_country_id[r])
    assert _refusals(core) == [] and new >= 6  # a new country's row
    assert before["paid"] > 0.0
    again = _both_go_on(core, tmp_path, 6)
    old = again.state.m5c_delivery["contracts"][0]
    assert old["paid"] >= before["paid"] and old["last"]["code"] == D.H_AUTHORITY and old["last"]["paid"] == 0.0
    st.country_laws[new, LAW_SLOT_LIFE_SUPPORT] = st.country_laws[EUR, LAW_SLOT_LIFE_SUPPORT]
    _week(core, _sign(core, cid=new))
    assert _refusals(core) == []  # (the plant went over with the base)
    assert [c["payer_uid"] for c in core.state.m5c_delivery["contracts"]] == [int(st.country_uid[c]) for c in (EUR, new)]
    _both_go_on(core, tmp_path, 6)
    # the old payer ends its held contract later: the record stays and opens
    _week(core, DeliveryContractCommand(EUR, "end", int(st.region_uid[r]), contract_id=1))
    assert _refusals(core) == []
    _both_go_on(core, tmp_path, 3)
