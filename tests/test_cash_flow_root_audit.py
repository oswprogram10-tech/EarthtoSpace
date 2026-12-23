"""1836 cash-flow root audit: a read-only developer tool (tools/cash_flow_root_audit.py)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import cash_flow_root_audit as cf  # noqa: E402

SCEN = str(ROOT / "data" / "scenario_1836.json")
WEEKS = 3


@pytest.fixture(scope="module")
def on():
    return cf.run(SCEN, WEEKS, 42, True, audit=True, windows=((1, WEEKS),), checkpoints=(0, WEEKS))


def test_the_tool_changes_nothing(on, tmp_path):
    import game.core.engine as eng

    before = {n: getattr(eng, n) for n in cf.STAGES}
    a, b = tmp_path / "a.sgs", tmp_path / "b.sgs"
    off = cf.run(SCEN, WEEKS, 42, True, audit=False, save_to=str(a))
    on2 = cf.run(SCEN, WEEKS, 42, True, audit=True, save_to=str(b), windows=((1, WEEKS),))
    assert off["hash"] == on2["hash"] == on["hash"]
    assert a.read_bytes() == b.read_bytes()
    assert {n: getattr(eng, n) for n in cf.STAGES} == before  # wrappers removed


def test_every_stage_and_window_balances(on):
    assert cf.checks(on) == []
    w = on["windows"][0]
    assert w["weeks_played"] == WEEKS
    # every money account the engine counts is in the matrix
    c = on["checkpoints"][str(WEEKS)]
    assert c["accounts_sum"] == pytest.approx(c["total_system_money"], rel=1e-12)


def test_account_names_are_unique_and_building_types_add_up(on):
    """Many building definitions share one type key; each type must be one account holding all of them."""
    from game.core.engine import SimulationCore

    names = on["account_names"]
    assert len(names) == len(set(names))
    core = SimulationCore.load_scenario(SCEN, seed=42)
    st = core.state
    acc = cf.Accounts(st)
    v = dict(zip(acc.names, acc.read(st, False).tolist()))
    for t in acc.types:
        key = "building." + t
        rows = np.array([st.bldg_idx_to_key[int(d)] == key for d in st.bldg_def_id])
        want = float((st.bldg_cash_reserve[rows] + st.bldg_reserved_cash[rows]).sum())
        assert v["bldg:" + t] == pytest.approx(want, rel=1e-12, abs=1e-9)


def test_household_purchases_go_exactly_to_the_sellers(on):
    w = on["windows"][0]
    spent = sum(v["spent"] for v in w["per_profession"].values())
    received = sum(w["household_purchase_receipts"].values())
    assert received == pytest.approx(spent, rel=1e-9)
    base = sum(sum(d.values()) for d in w["household_spending_base"].values())
    assert base + sum(w["household_spending_tariff"].values()) == pytest.approx(spent, rel=1e-9)


def test_stage7_pop_changes_equal_the_ledger(on):
    w = on["windows"][0]
    s7 = w["stage_account_changes"]["stage7_accounting_and_dividends"]
    for prof in ("FARMER", "ENGINEER", "ARISTOCRAT", "CAPITALIST"):
        led = sum(v for kind in ("wage", "dividend") for k, v in w["ledger"].get(kind, {}).items()
                  if k.endswith(f"-> pop:{prof}"))
        assert s7.get(f"pop:{prof}", 0.0) == pytest.approx(led, rel=1e-9, abs=1e-6)


def test_wages_by_type_equal_paid_wages(on):
    w = on["windows"][0]
    paid = sum(v["paid"] for v in w["wages_by_building_type"].values())
    led = sum(w["ledger"]["wage"].values()) + sum(w["ledger"].get("wage_unplaced", {}).values())
    assert paid == pytest.approx(led, rel=1e-9)


def test_dividend_to_a_cohort_with_zero_people_is_shown():
    """A test-local copy of the game: one facility-owning cohort is set to 0 people before week 1. The tool must
    book the dividend it still receives under pop0 and its cash under the rows with 0 people."""
    from game.core.engine import SimulationCore
    from game.population import income_ledger as il

    probe = SimulationCore.load_scenario(SCEN, seed=42)
    probe.step_week()
    led = il.current(probe.state)
    kind, et = np.concatenate(led.kind), np.concatenate(led.payee_type)
    uid, amt = np.concatenate(led.payee_uid), np.concatenate(led.amount)
    m = (kind == il.DIVIDEND) & (et == il.ENT_POP)
    top_uid = int(uid[m][np.argmax(amt[m])])  # the cohort with the largest dividend in week 1
    core = SimulationCore.load_scenario(SCEN, seed=42)
    st = core.state
    r = int(np.nonzero(st.pop_uid == top_uid)[0][0])
    st.pop_size[r] = 0
    tr = cf.Tracer(core, [(1, 2)])
    with tr:
        for _ in range(2):
            tr.begin_week()
            core.step_week()
            tr.end_week()
    out = cf._win_out(tr.windows[0], tr.acc)
    div = {k: v for k, v in out["ledger"].get("dividend", {}).items() if "-> pop0:" in k}
    assert div and sum(div.values()) > 0
    assert out["end"]["pop_rows_with_0_people"] > 0
    # root R2: the first week is the week itself, not the start of the window it falls in
    assert tr.div0["first_week"] == 1 and tr.div0["weeks_with_any"] == 2
    assert tr.div0["total"] == pytest.approx(sum(div.values()), rel=1e-12)


def test_no_dividend_to_rows_with_0_people_in_a_normal_short_game(on):
    assert on["dividend_to_rows_with_0_people"] == {"first_week": None, "first_week_amount": 0.0,
                                                   "weeks_with_any": 0, "total": 0.0}


# ---- root R2 (Windows review P2): the richest 10 % of the living people --------------------------------------------
_P = {n: cf.PROF_NAME_BY_ID.index(n) for n in ("ENGINEER", "ARISTOCRAT", "FARMER")}


def _toy():
    """Living people 1,000 (target 100). By cash per person: row 0 (10 people, 100 each), row 1 (50, 50 each),
    row 2 (80, 20 each: only 40 of them fit), row 4 (860, 1 each). Row 3 has 0 people and much cash."""
    sz = np.array([10, 50, 80, 0, 860], dtype=np.int64)
    cash = np.array([1000.0, 2500.0, 1600.0, 9999.0, 860.0])
    prof = np.array([_P["ENGINEER"], _P["ARISTOCRAT"], _P["ENGINEER"], _P["ARISTOCRAT"], _P["FARMER"]])
    uid = np.array([11, 12, 13, 14, 15])
    return sz, cash, prof, uid


def test_top_decile_counts_the_boundary_cohort_in_part():
    sz, cash, prof, uid = _toy()
    t = cf.top_decile(sz, cash, prof, np.array([1, 3]), uid)
    assert t["people"] == pytest.approx(100.0) and t["target_people"] == pytest.approx(100.0)
    assert t["cash"] == pytest.approx(1000 + 2500 + 0.5 * 1600)
    assert t["live_pop_cash"] == pytest.approx(5960.0) and t["live_pop_people"] == pytest.approx(1000.0)
    assert t["share_of_live_pop_cash"] == pytest.approx(4300 / 5960)
    assert t["boundary"] == {"row": 2, "uid": 13, "profession": "ENGINEER", "fraction": 0.5,
                             "people_counted": 40.0, "people_in_cohort": 80.0, "cash_counted": 800.0,
                             "cash_in_cohort": 1600.0}
    assert t["by_profession"] == {
        "ENGINEER": {"people": 50.0, "cash": 1800.0, "cohorts_touched": 2, "whole_cohorts": 1},
        "ARISTOCRAT": {"people": 50.0, "cash": 2500.0, "cohorts_touched": 1, "whole_cohorts": 1}}
    assert (t["whole_cohorts"], t["cohorts_touched"], t["facility_owner_cohorts_touched"]) == (2, 3, 1)
    # the row with 0 people is in neither the group nor the denominator, and is shown apart
    assert t["rows_with_0_people"] == 1 and t["rows_with_0_people_cash_not_in_denominator"] == 9999.0
    # the root R1 rule (boundary cohort whole, all pop cash as denominator) is kept only to trace old numbers
    assert t["r1_whole_cohorts"] == {"people": 140.0, "cash": 5100.0, "cohorts": 3,
                                     "pop_cash_total_incl_rows_with_0_people": 15959.0, "share": 5100 / 15959}


def test_top_decile_without_a_partial_cohort_and_with_equal_cash_per_person():
    sz, cash, prof, uid = _toy()
    sz2, cash2 = sz.copy(), cash.copy()
    sz2[2], cash2[2] = 40, 800.0  # 10 + 50 + 40 = 100 exactly: no cohort is cut
    sz2[4], cash2[4] = 900, 900.0
    t = cf.top_decile(sz2, cash2, prof, np.array([], dtype=np.int64), uid)
    assert t["boundary"] is None and t["whole_cohorts"] == t["cohorts_touched"] == 3
    assert t["people"] == pytest.approx(100.0) and t["cash"] == pytest.approx(4300.0)
    # everyone holds the same cash per person: the group holds exactly 10 % of the living cash, whatever the sizes
    eq = np.array([7, 130, 2, 0, 861], dtype=np.int64)
    t = cf.top_decile(eq, eq * 3.25, prof, np.array([], dtype=np.int64), uid)
    assert t["share_of_live_pop_cash"] == pytest.approx(0.10, rel=1e-12)
    assert t["people"] == pytest.approx(100.0, rel=1e-12)


def test_top_decile_in_a_real_checkpoint(on):
    for c in on["checkpoints"].values():
        t, z = c["top_decile"], c["rows_with_0_people"]
        assert t["people"] == pytest.approx(0.10 * t["live_pop_people"], rel=1e-12)
        assert t["live_pop_cash"] == pytest.approx(z["cash_live"], rel=1e-12)
        assert t["live_pop_cash"] + z["cash"] == pytest.approx(sum(
            v for k, v in c["accounts"].items() if k.startswith("pop:") or k == "pop_rows_with_0_people"), rel=1e-12)
        assert sum(v["people"] for v in t["by_profession"].values()) == pytest.approx(t["people"], rel=1e-12)
        assert sum(v["cash"] for v in t["by_profession"].values()) == pytest.approx(t["cash"], rel=1e-12)
        assert 0.0 < t["share_of_live_pop_cash"] <= 1.0


def test_limits_and_isolation():
    with pytest.raises(ValueError):
        cf.run(SCEN, cf.MAX_WEEKS + 1, 42, False, audit=False)
    code = ("import sys, game.core.engine, game.economy.market, game.population.income_ledger;"
            "sys.exit(1 if 'cash_flow_root_audit' in sys.modules else 0)")
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0
    for p in list((ROOT / "game").rglob("*.py")) + list((ROOT / "build").rglob("*.py")):
        assert "cash_flow_root_audit" not in p.read_text(encoding="utf-8", errors="ignore"), p


def test_cli_writes_a_report(tmp_path):
    out = tmp_path / "cf.json"
    assert cf.main(["--weeks", "2", "--no-ai", "--compare", "--out", str(out)]) == 0
    r = json.loads(out.read_text(encoding="utf-8"))
    assert r["compare"] == {"hash_identical": True, "save_identical": True} and r["checks_failed"] == []
