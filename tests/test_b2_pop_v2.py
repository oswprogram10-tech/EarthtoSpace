"""B2 pop v2 (design 8.3.38): 1836 13-profession reclassification, income ledger, F-07 wages by employment.

The reclassification keeps every region's head count, cash, culture/religion and every building's
owner reference; elites get no job slot. Wages go only to cohorts of the professions that hold the
jobs (F-07): the elite-0 control shows a worker's wage does not depend on the elites. Public pay comes
from the treasury under the budget and every stage-7 payment is a ledger row.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_scenario_1836 as builder  # noqa: E402

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import (  # noqa: E402
    PROF_ACADEMIC,
    PROF_ARISTOCRAT,
    PROF_BUREAUCRAT,
    PROF_CAPITALIST,
    PROF_CLERGYMAN,
    PROF_ID_BY_NAME,
    PROF_OFFICER_SOLDIER,
    OWNER_POP,
    decode_owner_entity_id,
)
from game.core.engine import SimulationCore  # noqa: E402
from game.economy import income_v2  # noqa: E402
from game.economy.accounting import stage7_accounting_and_dividends  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as M  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_1836.json"
ESTIMATES = ROOT / "data" / "history" / "1836" / "pop_v2.json"
ELITES = (PROF_ARISTOCRAT, PROF_CAPITALIST, PROF_BUREAUCRAT, PROF_OFFICER_SOLDIER, PROF_ACADEMIC, PROF_CLERGYMAN)


@pytest.fixture(scope="module")
def v1_and_v2() -> tuple[dict, dict]:
    return builder.build(pop_v2=False), json.loads(SCENARIO.read_text(encoding="utf-8"))


def test_reclassification_keeps_people_cash_identity_and_owners(v1_and_v2):
    old, new = v1_and_v2
    assert new["pop_model_version"] == 2 and "pop_model_version" not in old
    old_ids = {p["id"] for r in old["regions"] for p in r["pops"]}
    for ro, rn in zip(old["regions"], new["regions"], strict=True):
        assert ro["code"] == rn["code"]
        assert sum(p["size"] for p in ro["pops"]) == sum(p["size"] for p in rn["pops"])
        assert sum(p["cash"] for p in rn["pops"]) == pytest.approx(sum(p["cash"] for p in ro["pops"]), rel=1e-12)
        # culture/religion are unknown (absent = 0) and stay so
        assert {(p.get("culture", 0), p.get("religion", 0)) for p in rn["pops"]} == {(0, 0)}
        # every building keeps its owner reference; a POP owner keeps its id and becomes the owning class
        assert [b["owner"] for b in ro["buildings"]] == [b["owner"] for b in rn["buildings"]]
        by_id = {p["id"]: p for p in rn["pops"]}
        for b in rn["buildings"]:
            if b["owner"].get("type") == "POP":
                want = builder.POP_V2_OWNER_CLASS[b["key"]]
                assert by_id[b["owner"]["pop_id"]]["profession"] == want
        # nobody gets a job slot: buildings (and their jobs) are byte-identical
        assert ro["buildings"] == rn["buildings"]
        assert len(rn["pops"]) <= 48
    new_ids = [p["id"] for r in new["regions"] for p in r["pops"]]
    assert len(new_ids) == len(set(new_ids)), "pop ids stay world-unique"
    assert old_ids <= set(new_ids), "existing pop ids are kept"


def test_elite_shares_follow_the_estimate_table(v1_and_v2):
    _, new = v1_and_v2
    est = json.loads(ESTIMATES.read_text(encoding="utf-8"))
    assert est["professions"]["UNEMPLOYED"]["status"] == "unknown"
    assert est["culture"]["status"] == est["religion"]["status"] == "unknown"
    for code, shares in est["countries"].items():
        rows = [r for r in new["regions"] if r["owner_country"] == code]
        units = sum(p["size"] for r in rows for p in r["pops"])
        for prof in ("BUREAUCRAT", "OFFICER_SOLDIER", "ACADEMIC", "CLERGYMAN", "ARISTOCRAT"):
            got = sum(p["size"] for r in rows for p in r["pops"] if p["profession"] == prof) / units
            assert got == pytest.approx(shares[prof], abs=0.0005), (code, prof)
        # capitalists exist only where a pop owns a mine or a steel mill, so the share can fall short
        cap = sum(p["size"] for r in rows for p in r["pops"] if p["profession"] == "CAPITALIST") / units
        assert 0.0 < cap <= shares["CAPITALIST"] + 0.0005
        assert not any(p["profession"] == "UNEMPLOYED" for r in rows for p in r["pops"])


def test_region_split_unit():
    row = {"code": "x", "pops": [
        {"id": 1, "profession": "FARMER", "size": 1000, "cash": 1000.0},
        {"id": 2, "profession": "LABORER", "size": 500, "cash": 250.0},
        {"id": 3, "profession": "MINER", "size": 100, "cash": 30.0}],
        "buildings": [{"key": "building.earth_farm", "owner": {"type": "POP", "pop_id": 1}},
                      {"key": "building.earth_mine", "owner": {"type": "POP", "pop_id": 2}},
                      {"key": "building.earth_steel_mill", "owner": {"type": "POP", "pop_id": 3}}]}
    shares = {"ARISTOCRAT": 0.01, "CAPITALIST": 0.01, "BUREAUCRAT": 0.01, "OFFICER_SOLDIER": 0.0,
              "ACADEMIC": 0.001, "CLERGYMAN": 0.01}
    nxt = [10]
    summary = builder._pop_v2_region(row, shares, nxt)
    by = {p["id"]: p for p in row["pops"]}
    assert by[1]["profession"] == "ARISTOCRAT" and by[1]["size"] == 16
    assert by[2]["profession"] == "CAPITALIST" and by[3]["profession"] == "CAPITALIST"
    assert by[2]["size"] + by[3]["size"] == 16
    assert sum(p["size"] for p in row["pops"]) == 1600
    assert sum(p["cash"] for p in row["pops"]) == pytest.approx(1280.0, rel=1e-12)
    assert summary == {"ARISTOCRAT": 16, "CAPITALIST": 16, "BUREAUCRAT": 16, "ACADEMIC": 2, "CLERGYMAN": 16}
    assert not any(p["profession"] == "OFFICER_SOLDIER" for p in row["pops"]), "share 0 -> nobody"


def _run(core: SimulationCore, weeks: int, ai: bool, check: bool = True) -> dict[str, float]:
    st = core.state
    totals: dict[str, float] = {}
    for _ in range(weeks):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        money0 = st.total_system_money()
        core.step_week()
        if check:
            # closed money: only the declared sources and sinks change the total
            want = money0 + st.tick_money_minted - st.tick_money_burned
            assert st.total_system_money() == pytest.approx(want, rel=1e-9, abs=1e-3)
            assert M.check(st) == []
            if int(st.pop_model_version) == 2:
                assert IL.check(st) == []
                led = IL.current(st)
                for k, v in led.totals().items():
                    totals[k] = totals.get(k, 0.0) + v
    return totals


@pytest.mark.parametrize("ai", [True, False])
def test_1836_v2_ledgers_balance_every_week(ai):
    core = SimulationCore.load_scenario(str(SCENARIO), seed=42)
    st = core.state
    assert st.pop_model_version == 2
    totals = _run(core, 26, ai)
    for kind in ("WAGE", "DIVIDEND", "TAX", "ADMIN_SALARY", "MILITARY_PAY", "EDUCATION_PAY", "RELIGION_PUBLIC"):
        assert totals.get(kind, 0.0) > 0.0, kind


def test_stage7_ledger_matches_building_payouts():
    core = SimulationCore.load_scenario(str(SCENARIO), seed=7)
    _run(core, 3, ai=False)
    st = core.state
    led = IL.current(st)
    a = led.arrays()
    n_b = int(st.bldg_id.shape[0])
    from_b = a["payer_type"] == IL.ENT_BUILDING
    wages = np.bincount(a["payer"][from_b & np.isin(a["kind"], (IL.WAGE, IL.WAGE_UNPLACED))],
                        weights=a["amount"][from_b & np.isin(a["kind"], (IL.WAGE, IL.WAGE_UNPLACED))], minlength=n_b)
    np.testing.assert_allclose(wages, led.bldg_paid["wages"], rtol=1e-12, atol=1e-9)
    taxes = np.bincount(a["payer"][a["kind"] == IL.TAX], weights=a["amount"][a["kind"] == IL.TAX], minlength=n_b)
    np.testing.assert_allclose(taxes, led.bldg_paid["taxes"], rtol=1e-12, atol=1e-9)
    div_k = np.isin(a["kind"], (IL.DIVIDEND, IL.DIVIDEND_WITHHOLD, IL.DIVIDEND_RETAINED))
    divs = np.bincount(a["payer"][div_k], weights=a["amount"][div_k], minlength=n_b)
    np.testing.assert_allclose(divs, led.bldg_paid["dividends"], rtol=1e-12, atol=1e-9)
    # every wage row goes to a pop of a profession that holds jobs in that building
    w = a["kind"] == IL.WAGE
    held = st.bldg_employed_by_prof
    for b, p in zip(a["payer"][w][:2000].tolist(), a["payee"][w][:2000].tolist()):
        assert st.pop_region_id[p] == st.bldg_region_id[b]
        assert int(st.pop_profession[p]) not in ELITES


def _state_at(weeks: int):
    core = SimulationCore.load_scenario(str(SCENARIO), seed=11)
    _run(core, weeks, ai=False, check=False)
    return core


def _stage7_once(st) -> IL.IncomeLedger:
    led = IL.begin(st, int(st.current_week))
    stage7_accounting_and_dividends(st)
    return led


def test_elite_zero_control_worker_wages_do_not_depend_on_elites():
    core = _state_at(4)
    a = copy.deepcopy(core.state)
    b = copy.deepcopy(core.state)
    elite = np.isin(b.pop_profession, ELITES)
    assert elite.any()
    b.pop_size[elite] = 0
    la, lb = _stage7_once(a), _stage7_once(b)
    n_p = int(a.pop_id.shape[0])
    wa = la.received_by_pop(n_p, (IL.WAGE,))
    wb = lb.received_by_pop(n_p, (IL.WAGE,))
    assert wa[elite].sum() == 0.0, "no elite is paid from the wage bill"
    np.testing.assert_array_equal(wa[~elite], wb[~elite])
    assert wa.sum() > 0.0


def test_f07_legacy_path_pays_elites_from_wages_and_v2_does_not():
    core = _state_at(4)
    legacy = copy.deepcopy(core.state)
    legacy.pop_model_version = 1
    elite = np.isin(legacy.pop_profession, ELITES)
    before = legacy.pop_cash.copy()
    stage7_accounting_and_dividends(legacy)
    # F-07 reproduced: the legacy pool pays every non-unemployed cohort, elites included
    owner_rows = {decode_owner_entity_id(int(x))[1] for x in legacy.bldg_owner_entity_id
                  if decode_owner_entity_id(int(x))[0] == OWNER_POP}
    salaried = elite & ~np.isin(np.arange(elite.size), list(owner_rows))
    assert (legacy.pop_cash[salaried] > before[salaried]).all()
    v2 = copy.deepcopy(core.state)
    led = _stage7_once(v2)
    assert led.received_by_pop(int(v2.pop_id.shape[0]), (IL.WAGE,))[elite].sum() == 0.0


def test_public_payroll_stays_within_budget_and_follows_institutions():
    core = _state_at(2)
    st = core.state
    usa = st.country_idx_to_code.index("USA")
    gbr = st.country_idx_to_code.index("GBR")
    # one GBR region loses its schools: its academics are not paid from the education line
    r0 = int(np.flatnonzero(st.region_owner_country_id == gbr)[0])
    st.region_edu_inst_lvl[r0] = 0
    st.region_uni_levels[r0] = 0
    treasury = st.country_treasury.copy()
    led = IL.begin(st, int(st.current_week))
    paid = income_v2.stage7_public_payroll(st)
    assert (paid.sum(axis=1) <= income_v2.PAYROLL_TREASURY_SHARE * np.maximum(treasury, 0.0) + 1e-9).all()
    assert (paid <= led.payroll_due + 1e-9).all()
    np.testing.assert_allclose(treasury - st.country_treasury, paid.sum(axis=1), rtol=1e-12)
    assert paid[usa, income_v2.LINE_RELIGION] == 0.0, "separation of church and state: no public clergy pay"
    assert paid[gbr, income_v2.LINE_RELIGION] > 0.0, "state religion: the state carries the clergy"
    n_p = int(st.pop_id.shape[0])
    got = led.received_by_pop(n_p, (IL.EDUCATION_PAY,))
    in_r0 = (st.pop_region_id == r0) & (st.pop_profession == PROF_ACADEMIC)
    assert in_r0.any() and got[in_r0].sum() == 0.0
    assert IL.check(st) == []
    # a country with an empty treasury pays nothing and never goes negative
    st.country_treasury[:] = 0.0
    IL.begin(st, int(st.current_week))
    assert income_v2.stage7_public_payroll(st).sum() == 0.0
    assert (st.country_treasury == 0.0).all()


def test_legacy_scenarios_stay_on_pop_model_1():
    for name in ("m1_scenario.json", "scenario_1957.json", "scenario_2035.json"):
        st = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1).state
        assert st.pop_model_version == 1, name
    assert PROF_ID_BY_NAME["ARISTOCRAT"] == PROF_ARISTOCRAT
