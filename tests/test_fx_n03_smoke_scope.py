"""FX-N03: the 1957 milestone gate applies only to AI-on runs; the ledger gates apply to both."""

from __future__ import annotations

import copy

import pytest

from tools.run_headless import _check_smoke_assertions, run_headless


@pytest.fixture(scope="module")
def off_run():
    return run_headless("data/scenario_1957.json", weeks=60, seed=42, all_ai=False)


def test_ai_off_1957_needs_no_milestones(off_run):
    assert not [k for k in off_run["global_milestones"] if "first_" in k]  # nobody launches without AI
    assert _check_smoke_assertions(off_run) == []


def test_ai_off_still_checks_money_and_routes(off_run):
    bad = copy.deepcopy(off_run)
    bad["total_system_money"] = float(bad["total_system_money_start"]) - 1000.0
    assert any("Money not conserved" in f for f in _check_smoke_assertions(bad))
    bad = copy.deepcopy(off_run)
    bad["active_route_count"] = 0
    assert any("active routes" in f for f in _check_smoke_assertions(bad))


def test_ai_on_still_needs_milestones(off_run):
    on = copy.deepcopy(off_run)
    on["all_ai"] = True
    on["final_bldg_sum"] = on["initial_bldg_sum"] + 1
    assert any("first_* milestones" in f for f in _check_smoke_assertions(on))
