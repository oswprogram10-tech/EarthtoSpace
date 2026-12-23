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
