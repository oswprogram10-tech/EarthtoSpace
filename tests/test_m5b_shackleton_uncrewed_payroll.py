"""ETS-M5-B: an uncrewed Shackleton facility gets no workers and no payroll that do not exist.

Fresh synthetic 2035 save (tools/m5b_shackleton_uncrewed_repro.py): Shackleton emptied of residents, its ISRU plant
an unbuilt site, the modules it needs not in stock. Saved and opened with the normal save path, then ordered by the
player. Before the fix the plant completed in week 9 with 50 counted workers and paid 60 in wages (to the treasury,
as nobody lives there) although the region had no people. The crewed comparison (residents kept) must be unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import game.core.engine as engine_mod  # noqa: E402
import m5b_shackleton_uncrewed_repro as repro  # noqa: E402
from game.core.buildings import get_construction_spec  # noqa: E402
from game.core.commands import BuildModuleCommand  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402

WC_GRANT = 0.15 * float(get_construction_spec(repro.FACILITY).cash_cost)  # working-capital contract at completion


def _record_stage7_staff(monkeypatch) -> list[tuple[int, int, int]]:
    """(week, site level, site workers) as stage 7 (payroll) sees them each tick."""
    seen: list[tuple[int, int, int]] = []
    orig = engine_mod.stage7_accounting_and_dividends

    def wrapped(st, *args):
        r = int(st.region_code_to_idx[repro.SITE])
        for b in np.flatnonzero(st.bldg_region_id == r):
            if st.bldg_idx_to_key[int(b)] == repro.FACILITY:
                seen.append((int(st.current_week), int(st.bldg_level[b]), int(st.bldg_employed_by_prof[b].sum())))
        orig(st, *args)

    monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", wrapped)
    return seen


def _completion_week(rows: list[dict]) -> int:
    return next(r["week"] for r in rows if r["level"] == 1)


def test_uncrewed_facility_no_phantom_workers_or_wages(monkeypatch, tmp_path):
    seen = _record_stage7_staff(monkeypatch)
    rows = repro.run(14, crewed_landing=True, save_dir=tmp_path)

    done = _completion_week(rows)
    first_cargo = next(r["week"] for r in rows if r["cargo_settled_here"] > 0 and r["modules_here"] > 0)
    # construction -> modules actually arrive by cargo -> completion (the order of the reported case)
    assert all(r["queue"] and r["queue"][0][2].startswith("MISSING_") for r in rows if r["week"] < first_cargo)
    assert first_cargo < done

    assert all(r["pop"] == 0 for r in rows)  # nobody ever lives there in this run
    # payroll sees no workers in any week, the completion week included
    assert [s for s in seen if s[2] != 0] == []
    assert any(s[0] == done - 1 and s[1] == 1 for s in seen)  # stage 7 of the completion tick ran on the built plant
    assert all(r["employed"] == 0 and r["wages_paid"] == 0.0 for r in rows)
    # the jobs themselves exist (openings), and the working-capital grant stays whole in the plant
    after = [r for r in rows if r["week"] >= done]
    assert all(r["slots"] == 50 for r in after)
    assert after[0]["cash"] == pytest.approx(WC_GRANT)


def test_crewed_landing_success_is_not_residents(tmp_path):
    rows = repro.run(14, crewed_landing=True, save_dir=tmp_path)
    landed = [r["week"] for r in rows if ("mission.lunar_crewed_landing", True) in r["missions"]]
    assert landed, "the crewed landing should succeed in this run"
    assert all(r["pop"] == 0 for r in rows if r["week"] >= landed[0])  # a landing moves nobody in (unsupported)


def test_crewed_facility_staffing_and_wages_unchanged(monkeypatch, tmp_path):
    """Residents kept: a new plant still opens fully staffed and pays them (unchanged normal path)."""
    seen = _record_stage7_staff(monkeypatch)
    rows = repro.run(14, crewed_landing=False, save_dir=tmp_path, uncrewed=False)
    done = _completion_week(rows)
    assert all(r["pop"] > 0 for r in rows)
    at_payroll = [s for s in seen if s[0] == done - 1]
    assert at_payroll == [(done - 1, 1, 50)]
    row = next(r for r in rows if r["week"] == done)
    assert row["wages_paid"] == pytest.approx(50 * 1.2)
    assert row["cash"] == pytest.approx(WC_GRANT - 50 * 1.2)


def test_uncrewed_save_midway_continues_identically(tmp_path):
    """Saved while the plant waits for cargo and again after completion: reloads continue on the same hash."""
    path = save_simulation(repro.build_synthetic(1000), tmp_path / "start.sav")
    a = load_simulation(path)
    r = int(a.state.region_code_to_idx[repro.SITE])
    owner = int(a.state.region_owner_country_id[r])
    a.set_player_country(owner)
    a.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=r, module_type_id=repro.FACILITY)])
    b = repro.site_building(a)
    for stop in (4, 10):
        while int(a.state.current_week) < stop:
            a.step_week()
        mid = load_simulation(save_simulation(a, tmp_path / f"w{stop}.sav"))
        assert mid.get_state_hash() == a.get_state_hash()
        for _ in range(4):
            a.step_week()
            mid.step_week()
        assert mid.get_state_hash() == a.get_state_hash()
        assert int(mid.state.bldg_employed_by_prof[b].sum()) == 0 and float(mid.state.bldg_wages_paid[b]) == 0.0
    assert int(a.state.bldg_level[b]) == 1
