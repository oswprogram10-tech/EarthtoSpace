"""ETS-M5B-B05-C08-R1: the tax / social security comparison trial (game.economy.fiscal_trial). OFF by default."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import tax_welfare_compare as T  # noqa: E402
from game.core.constants import PROF_BUREAUCRAT, PROF_ENGINEER, PROF_FARMER  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import NO_CONTEXT, context_of  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.economy import accounting as acc  # noqa: E402
from game.economy import fiscal_trial as F  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402

S1836, S1957, S2035 = (ROOT / "data" / f"scenario_{y}.json" for y in (1836, 1957, 2035))


def game(rule=None, scenario=S1836, seed=42, **more):
    core = SimulationCore.load_scenario(scenario, seed=seed, fiscal_trial=None if rule is None else {"all": rule, **more})
    core.set_player_country(0)
    return core


def weeks(core, n):
    for _ in range(n):
        before = core.state.total_system_money()
        core.step_week()
        st = core.state
        assert abs(st.total_system_money() - before - st.tick_money_minted + st.tick_money_burned) < 1e-3
        assert st.pop_cash.min() >= 0.0 and st.country_treasury.min() >= -1e-6
        assert all(x >= 0.0 for x in st.m5b_fiscal.get("fund", {}).values())
        if IL.current(st) is not None:
            assert IL.check(st) == []
    return core.state


# ------------------------------------------------------------------------------------------------ OFF
@pytest.mark.parametrize("path", [S1836, S1957, S2035])
def test_off_is_the_game_as_it_was(path, monkeypatch):
    for name in ("before_income", "collect", "pay", "hash_update", "encode", "fund_money"):
        monkeypatch.setattr(F, name, lambda *a, **k: pytest.fail("the trial ran in a game without it"))
    core = game(scenario=path)
    core.step_week()
    assert core.state.m5b_fiscal == {} and core.get_state_hash() and core.state.total_system_money() > 0


@pytest.mark.parametrize("rule", [{}, {"c08": F.NONE}, {"b05": F.LAND}])
def test_a_rule_without_a_tax_or_a_scheme_changes_no_balance(rule):
    a, b = weeks(game(), 6), weeks(game(rule), 6)
    b.m5b_fiscal = {}
    assert a.compute_state_hash() == b.compute_state_hash()


def test_the_land_tax_has_no_cadastre_so_it_is_on_hold_not_guessed():
    st = weeks(game({"b05": F.LAND}), 2)
    assert all(st._fiscal_week.hold) and not st._fiscal_week.tax_due.any()
    with pytest.raises(F.FiscalTrialError):
        game({"b05": F.LAND, "land_rate": 1.0})
    first = game()
    uid = int(first.state.pop_uid[0])
    st = weeks(game({"b05": F.LAND, "land_rate": 0.5, "cadastre": {uid: 40.0}}), 1)  # a synthetic cadastre of one owner
    assert st._fiscal_week.tax.sum() == pytest.approx(20.0) and st._fiscal_week.tax[st._fiscal_week.uid == uid].sum() == pytest.approx(20.0)


# ------------------------------------------------------------------------------------------------ taxes
def test_income_tax_is_on_this_weeks_income_and_not_on_cash_held():
    rich = game({"b05": F.PROPORTIONAL})
    rich.state.pop_cash[:] *= 5.0
    a, b = weeks(rich, 1)._fiscal_week, weeks(game({"b05": F.PROPORTIONAL}), 1)._fiscal_week
    same = a.wage == b.wage
    assert same.sum() > 1000
    only_wage = same & (a.dividend == 0) & (b.dividend == 0) & (a.public == 0) & (b.public == 0)
    assert np.array_equal(a.tax_due[only_wage], b.tax_due[only_wage]) and np.allclose(a.tax_due[only_wage], 0.15 * a.wage[only_wage])


def test_profit_is_taxed_once():
    st = weeks(game({"b05": F.PROPORTIONAL}), 1)
    w = st._fiscal_week
    p = np.nonzero((w.dividend > 0) & (w.wage == 0) & (w.public == 0))[0]
    assert p.size and (w.credit[p] > 0).all()
    before_tax = w.dividend[p] + w.credit[p]
    assert np.allclose(w.credit[p] / before_tax, 0.10)  # tax level 2: the facilities paid 10 %
    assert np.allclose((w.credit[p] + w.tax_due[p]) / before_tax, 0.15)  # both together are the personal rate, not 25 %


def test_progressive_rates_are_marginal():
    core = game({"b05": F.PROGRESSIVE})
    s = core.state
    s.pop_basket_target_cost[:] = s.pop_size  # one unit of money per head everywhere
    w = F.Week(s)
    size = s.pop_size.astype(float)
    m = (s.region_owner_country_id[s.pop_region_id] == 0) & (s.pop_size > 0)
    rule = s.m5b_fiscal["rules"][str(int(s.country_uid[0]))]
    for head, tax in ((0.9, 0.0), (1.0, 0.0), (2.0, 0.15), (3.0, 0.30), (5.0, 0.80)):
        w.wage = head * size
        assert np.allclose(F._tax_due(s, rule, w, m, 0)[m], tax * size[m])


def test_the_poll_tax_takes_no_more_than_the_cash_and_reports_the_rest():
    core = game({"b05": F.POLL, "poll_per_head": 1000.0})
    st = weeks(core, 1)
    w = st._fiscal_week
    assert w.unpaid["tax_no_cash"].sum() == pytest.approx((w.tax_due - w.tax).sum()) and w.unpaid["tax_no_cash"].min() > 0


def test_tax_reaches_the_treasury_to_the_last_unit():
    st = weeks(game({"b05": F.PROPORTIONAL}), 1)
    a = st._income_ledger.frame_arrays()
    m = a["kind"] == IL.PERSONAL_TAX
    assert a["amount"][m].sum() == pytest.approx(st._fiscal_week.tax.sum()) and st._fiscal_week.tax.sum() > 1e6


@pytest.mark.parametrize("rate,ok", [(0.04, False), (0.05, True), (0.25, True), (0.26, False)])
def test_only_approved_rates_run(rate, ok):  # GBR: laissez-faire, 5 to 25 %
    rule = {"b05": F.PROPORTIONAL, "rate": rate}
    if ok:
        SimulationCore.load_scenario(S1836, seed=42, fiscal_trial={"GBR": rule})
    else:
        with pytest.raises(F.FiscalTrialError):
            SimulationCore.load_scenario(S1836, seed=42, fiscal_trial={"GBR": rule})


def test_a_universal_floor_needs_at_least_15_percent():
    with pytest.raises(F.FiscalTrialError):
        SimulationCore.load_scenario(S1836, seed=42, fiscal_trial={"GBR": {"b05": F.PROPORTIONAL, "rate": 0.10, "c08": F.UNIVERSAL}})


# ------------------------------------------------------------------------------------------------ benefits
def poor(core, treasury=5e7):
    """Everyone but the engineers has nothing; the treasuries have plenty."""
    st = core.state
    st.pop_cash[st.pop_profession != PROF_ENGINEER] = 0.0
    st.country_treasury[:] += treasury
    return core


@pytest.mark.parametrize("scheme", F.TREASURY_SCHEMES)
def test_a_scheme_spends_the_automatic_transfers_money_in_its_place(scheme):
    core = poor(game({"c08": scheme}))
    seen = {}
    real = F.pay

    def pay(state):
        seen["left"] = acc.PUBLIC_SPEND_RATE * (state.country_treasury - acc.PUBLIC_RESERVE_WEEKS * F._upkeep(state))
        return real(state)

    F.pay = pay
    try:
        st = weeks(core, 1)
    finally:
        F.pay = real
    w = st._fiscal_week
    own = st.region_owner_country_id[st.pop_region_id]
    paid = np.bincount(own, weights=w.benefit, minlength=6)
    assert (paid > 0).all() and (paid <= seen["left"] * (1 + 1e-9)).all()
    assert w.unpaid["benefit_no_money"].sum() == pytest.approx((w.benefit_due - w.benefit).sum(), rel=1e-6)
    assert not (st._income_ledger.frame_arrays()["kind"] == IL.PUBLIC_TRANSFER).any()  # nobody is paid twice


def test_the_reserve_is_the_automatic_transfers_own_reserve():
    """Same treasury, same need: the envelope of a scheme is what the automatic transfer pays when need is no limit."""
    a, b = poor(game(), 1e7), poor(game({"c08": F.UBI, "ubi": 10.0}), 1e7)
    a, b = weeks(a, 1), weeks(b, 1)
    led = a._income_ledger.frame_arrays()
    m = led["kind"] == IL.PUBLIC_TRANSFER
    auto = np.bincount(led["payer"][m], weights=led["amount"][m], minlength=6)
    scheme = np.bincount(b.region_owner_country_id[b.pop_region_id], weights=b._fiscal_week.benefit, minlength=6)
    assert (scheme > 0).all() and np.allclose(auto, scheme, rtol=1e-9)


def test_who_is_paid():
    st = weeks(poor(game({"c08": F.UBI})), 1)
    own, w = st.region_owner_country_id[st.pop_region_id], st._fiscal_week
    head = w.benefit / np.maximum(w.size, 1)
    for c in range(6):
        h = head[(own == c) & (w.size > 0)]
        assert np.allclose(h, h[0])  # the same for everyone
    st = weeks(poor(game({"c08": F.RELIEF})), 1)
    w = st._fiscal_week
    rich = st._income_ledger.frame_start["pop"] > acc.PUBLIC_CASH_TARGET_WEEKS * st.pop_basket_target_cost
    assert rich.any() and not w.benefit[rich].any() and w.benefit[(st.pop_profession == PROF_FARMER) & (st.pop_size > 0)].sum() > 0
    st = weeks(poor(game({"c08": F.UNIVERSAL})), 1)
    w = st._fiscal_week
    unit = np.array([st.pop_basket_target_cost[(own == c) & (w.size > 0)].sum() / w.size[own == c].sum() for c in range(6)])
    above = (w.wage + w.public + w.dividend > unit[own] * w.size) & (w.size > 0)
    assert above.any() and not w.benefit[above].any()


def test_insurance_pays_only_contributors_from_the_fund():
    core = game({"c08": F.INSURANCE, "min_weeks": 2})
    st = weeks(core, 3)
    fund = dict(st.m5b_fiscal["fund"])
    ins = st.m5b_fiscal["insured"]
    assert sum(fund.values()) > 0 and set(ins["weeks"]) <= {1, 2, 3} and ins["uid"] == sorted(ins["uid"])
    contributors = set(ins["uid"])
    st.bldg_wage_rate[:] *= 0.5  # wages fall
    treasury_schemes = st._fiscal_week.benefit.sum()
    st = weeks(core, 1)
    w = st._fiscal_week
    got = set(w.uid[w.benefit > 0].tolist())
    assert w.benefit.sum() > treasury_schemes and got and got <= contributors
    led = st._income_ledger.frame_arrays()
    m = led["kind"] == IL.SOCIAL_BENEFIT
    assert set(led["payer_type"][m].tolist()) == {IL.ENT_INSURANCE}
    assert F.fund_money(st) == pytest.approx(sum(fund.values()) + w.premium.sum() - w.benefit.sum(), abs=1e-3)


def test_an_empty_fund_pays_nothing_and_says_so():
    core = game({"c08": F.INSURANCE, "min_weeks": 1, "premium_rate": 0.0001})
    weeks(core, 2)
    core.state.bldg_wage_rate[:] *= 0.3
    w = weeks(core, 1)._fiscal_week
    assert w.unpaid["benefit_no_money"].sum() > 0 and F.fund_money(core.state) == pytest.approx(0.0, abs=1e-6)


def test_no_official_no_collection_and_a_synthetic_limit():
    core = game({"b05": F.PROPORTIONAL, "c08": F.UBI})
    core.state.pop_size[core.state.pop_profession == PROF_BUREAUCRAT] = 0
    w = weeks(core, 1)._fiscal_week
    assert not w.tax.any() and not w.benefit.any() and w.unpaid["tax_no_officials"].sum() == pytest.approx(w.tax_due.sum())
    w = weeks(game({"b05": F.PROPORTIONAL, "people_per_official": 50}), 1)._fiscal_week
    assert 0 < w.tax.sum() < 0.5 * w.tax_due.sum()


def test_empty_cohorts_neither_pay_nor_receive():
    core = game({"b05": F.POLL, "c08": F.UBI})
    st = core.state
    gone = np.nonzero(st.pop_profession == PROF_FARMER)[0][:5]
    st.pop_size[gone] = 0
    uid = st.pop_uid[gone].tolist()
    w = weeks(core, 1)._fiscal_week
    m = np.isin(w.uid, uid)
    assert m.sum() == 5 and not w.tax_due[m].any() and not w.benefit_due[m].any()


# ------------------------------------------------------------------------------------------------ fixture, save
def test_the_laws_stay_and_the_fixture_is_checked():
    core = game({"b05": F.PROGRESSIVE, "c08": F.UNIVERSAL})
    assert np.array_equal(core.state.country_laws, game().state.country_laws)
    for bad in ({"b05": "law.b05_wealth"}, {"tax": 1}, {"bands": [[1.0, 0.1]]}, {"rate": float("nan"), "b05": F.PROPORTIONAL}, {"b01_assumed": 3, "b05": F.PROPORTIONAL}):
        with pytest.raises(F.FiscalTrialError):
            game(bad)
    with pytest.raises(F.FiscalTrialError):
        game({"c08": F.UBI}, scenario=S1957)
    with pytest.raises(F.FiscalTrialError):
        game({"b05": F.PROPORTIONAL}, scenario=S2035)  # 2035 has no economic system on record: the assumption must be named
    with pytest.raises(F.FiscalTrialError):
        SimulationCore.load_scenario(S1836, fiscal_trial={"all": {}}, relief_pilot=True)


@pytest.mark.parametrize("rule", [{"b05": F.PROGRESSIVE, "c08": F.INSURANCE, "min_weeks": 3}, {"b05": F.PROPORTIONAL, "c08": F.UNIVERSAL}])
def test_save_and_resume(tmp_path, rule):
    whole = game(rule)
    weeks(whole, 6)
    path = save_simulation(whole, tmp_path / "a.sav")
    again = load_simulation(path, context_of(whole))
    assert again.get_state_hash() == whole.get_state_hash() and again.player_country_id == 0
    assert save_simulation(again, tmp_path / "b.sav").read_bytes() == path.read_bytes()
    weeks(whole, 6), weeks(again, 6)
    assert again.get_state_hash() == whole.get_state_hash()
    # only the same fixture opens it
    for ctx in (None, NO_CONTEXT, context_of(game({"c08": F.UBI}))):
        with pytest.raises(SaveLoadError):
            load_simulation(path, ctx)


def test_a_block_in_a_normal_save_or_a_changed_rule_is_refused(tmp_path):
    core = game({"b05": F.PROPORTIONAL})
    ctx = context_of(core)
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(save_simulation(core, tmp_path / "a.sav").read_bytes()), raw=False)

    def write(payload):
        p = tmp_path / "x.sav"
        p.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(payload, use_bin_type=True)))
        return p

    with pytest.raises(SaveLoadError):
        load_simulation(write(env["state"]), ctx)
    next(iter(env["state"]["m5b_fiscal"]["rules"].values()))["rate"] = 0.2
    with pytest.raises(SaveLoadError):
        load_simulation(write(env), ctx)


def test_the_same_seed_gives_the_same_game_and_countries_do_not_depend_on_their_order(tmp_path):
    rule = {"b05": F.PROGRESSIVE, "c08": F.UNIVERSAL}
    a, b = weeks(game(rule), 8), weeks(game(rule), 8)
    assert a.compute_state_hash() == b.compute_state_hash()
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    raw["countries"].reverse()
    raw["geography"]["geo_dir"] = str(ROOT / "assets" / "maps" / "earth")
    (tmp_path / "scenario_1836.json").write_text(json.dumps(raw), encoding="utf-8")
    c = weeks(game(rule, scenario=tmp_path / "scenario_1836.json"), 8)
    for x, y in zip(a.country_idx_to_code.values() if isinstance(a.country_idx_to_code, dict) else a.country_idx_to_code, a.country_treasury):
        assert c.country_treasury[c.country_code_to_idx[x]] == pytest.approx(y, rel=1e-6)


def test_2035_uses_what_stage_7_paid_because_it_has_no_ledger():
    rule = {"b05": F.PROPORTIONAL, "c08": F.UNIVERSAL, "b01_assumed": 1, "officials": "not_checked"}
    core = game(rule, scenario=S2035)
    st = weeks(core, 3)
    w = st._fiscal_week
    assert w.wage.sum() == pytest.approx(st.bldg_wages_paid.sum(), rel=1e-6) and w.tax.sum() > 0


def test_the_comparison_tool(tmp_path, capsys):
    a = T.run("prog+floor", "1836", 42, True, 14)
    b = T.run("prog+floor", "1836", 42, True, 14, resume_at=6)
    assert a["problems"] == b["problems"] == [] and a["laws_unchanged"] and a["worst_money_error"] < 1e-3
    assert a["rows"][-1]["hash"] == b["rows"][-1]["hash"] and a["rows"][-1]["sum"] == b["rows"][-1]["sum"]
    (tmp_path / "a.json").write_text(json.dumps(a))
    T.table(tmp_path, 14)
    assert "prog+floor" in capsys.readouterr().out
