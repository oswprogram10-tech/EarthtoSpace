"""ETS-M4 1836 livelihood account audit R1 (developer diagnostic, read-only).

The audit must not change the game at all:
- the state hash is the same every week with and without it;
- the save bytes are the same;
- the income ledger's cache stays untouched.

What it shows must come from the game's own data and ledger:
- the week-0 capacity is counted independently from the scenario file, with all-profession wages kept apart from
  farmer wages;
- every week reconciles with the ledger and with bldg_wages_paid;
- country, profession and farm/other partitions add up;
- per-country rows do not depend on the order of the scenario's country list.

It never decides who is inactive or unemployed, and never adds a worker/dependent split, a participation rate or own
consumption. The game itself never imports it.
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

import livelihood_account_audit as la  # noqa: E402

from game.core.engine import SimulationCore  # noqa: E402
from game.population import income_ledger as il  # noqa: E402

SCEN = str(ROOT / "data" / "scenario_1836.json")
WEEKS = 2


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    td = tmp_path_factory.mktemp("la")
    off = la.run(SCEN, WEEKS, 42, True, audit=False, save_to=str(td / "off.sgs"))
    on = la.run(SCEN, WEEKS, 42, True, audit=True, save_to=str(td / "on.sgs"))
    return {"off": off, "on": on, "off_bytes": (td / "off.sgs").read_bytes(), "on_bytes": (td / "on.sgs").read_bytes()}


def test_audit_changes_neither_hash_nor_save(runs):
    assert len(runs["on"]["hash"]) == WEEKS + 1
    assert runs["on"]["hash"] == runs["off"]["hash"]
    assert runs["on_bytes"] == runs["off_bytes"]


def test_measure_leaves_the_ledger_object_untouched():
    core = SimulationCore.load_scenario(SCEN, seed=42)
    core.step_week()
    led = il.current(core.state)
    before = (dict(led._cache), copy.deepcopy(led.frame_start), [a.copy() for a in led.amount])
    h = core.state.compute_state_hash()
    rep = la.measure(core.state)
    assert rep["checks"] == []
    assert dict(led._cache).keys() == before[0].keys()
    assert all(np.array_equal(a, b) for a, b in zip(led.amount, before[2]))
    assert core.state.compute_state_hash() == h


def test_week0_capacity_is_counted_from_the_scenario_file(runs):
    raw = json.loads(Path(SCEN).read_text(encoding="utf-8"))
    farmer_slots = wage_all = wage_farmer = farm_levels = 0.0
    farmer_people = 0
    for r in raw["regions"]:
        for b in r.get("buildings", []):
            lvl = int(b.get("level", 0))
            jobs = b.get("jobs", {})
            rate = float(b.get("wage_rate", 0.0))
            farmer_slots += int(jobs.get("FARMER", 0)) * lvl
            wage_all += sum(int(v) for v in jobs.values()) * lvl * rate
            wage_farmer += int(jobs.get("FARMER", 0)) * lvl * rate
            if int(jobs.get("FARMER", 0)) > 0:
                farm_levels += lvl
        farmer_people += sum(int(p["size"]) for p in r.get("pops", []) if p.get("profession") == "FARMER")
    w0 = runs["on"]["reports"]["0"]
    cap = w0["capacity"]
    assert cap["job_slots_farmer"] == farmer_slots
    assert cap["farm_levels_with_farmer_jobs"] == farm_levels
    assert cap["wage_capacity_all_per_week"] == pytest.approx(wage_all, abs=1e-6)
    assert cap["wage_capacity_farmer_per_week"] == pytest.approx(wage_farmer, abs=1e-6)
    assert cap["wage_capacity_all_per_week"] > cap["wage_capacity_farmer_per_week"]  # total wage != farmer wage
    assert w0["farm_vs_other"]["FARMER"]["people"] == farmer_people
    assert w0["ledger_present"] is False and w0["need_computed"] is False
    assert w0["global"]["need_before_cash_cap"] is None
    assert w0["concentration"]["global"]["people_share_cash_below_need_before_cap"] is None


def test_every_audited_week_reconciles(runs):
    for wk, rep in runs["on"]["reports"].items():
        assert rep["checks"] == [], (wk, rep["checks"])
    w1 = runs["on"]["reports"]["1"]
    fo = w1["farm_vs_other"]
    wages_to_pops = fo["FARMER"]["ledger_income"]["wage"] + fo["OTHER"]["ledger_income"]["wage"]
    assert wages_to_pops == pytest.approx(w1["global"]["ledger_income"]["wage"], rel=1e-12)
    assert w1["ledger_present"] is True and w1["ledger_week"] == 0 and w1["week"] == 1


def test_people_outside_jobs_are_never_split_or_called_unemployed(runs):
    rep = runs["on"]["reports"][str(WEEKS)]
    farmer = rep["by_profession"]["FARMER"]
    assert farmer["outside_status"] == la.STATUS_OUTSIDE_JOBS
    assert farmer["people_outside_filled_jobs"] == farmer["people"] - farmer["jobs_filled"]
    for name in ("ARISTOCRAT", "CAPITALIST", "BUREAUCRAT"):
        assert rep["by_profession"][name]["job_slots"] == 0
        assert rep["by_profession"][name]["outside_status"] == la.STATUS_NO_JOB_SLOTS
    keys: set[str] = set()

    def walk(o, names_are_game_codes=False):
        if isinstance(o, dict):
            for k, v in o.items():
                if not names_are_game_codes:  # by_profession keys are the game's own profession codes
                    keys.add(str(k).lower())
                walk(v, k == "by_profession")

    walk(rep)
    for banned in ("unemployed", "inactive", "worker", "dependent", "participation", "subsist", "own_consumption",
                   "age"):
        assert not any(banned == k or k.startswith(banned + "_") or k.endswith("_" + banned) for k in keys), banned


def test_same_seed_gives_the_same_report_bytes(runs):
    again = la.run(SCEN, WEEKS, 42, True, audit=True)
    assert json.dumps(again["reports"], sort_keys=True) == json.dumps(runs["on"]["reports"], sort_keys=True)


def test_country_rows_do_not_depend_on_country_list_order(runs):
    rev = la.run(SCEN, WEEKS, 42, True, audit=True, reverse_countries=True)
    a, b = runs["on"]["reports"][str(WEEKS)]["by_country"], rev["reports"][str(WEEKS)]["by_country"]
    assert sorted(a) == sorted(b)
    for code in a:
        for grp in ("all", "FARMER", "OTHER"):
            for key in ("people", "jobs_filled", "cash", "need_before_cash_cap", "basket_spent", "ledger_received_total"):
                assert a[code][grp][key] == pytest.approx(b[code][grp][key], rel=1e-9, abs=1e-6), (code, grp, key)


def test_weeks_are_capped_at_52():
    with pytest.raises(ValueError):
        la.run(SCEN, la.MAX_WEEKS + 1, 42, False, audit=True)


def test_the_game_never_imports_the_audit():
    hits = [str(p.relative_to(ROOT)) for d in ("game", "build") for p in (ROOT / d).rglob("*.py")
            if "livelihood_account_audit" in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits == []
