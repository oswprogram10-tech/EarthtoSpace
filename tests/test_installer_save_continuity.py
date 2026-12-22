"""Installer foundation: a saved-and-reloaded run (atomic writer) ends in the same state as an uninterrupted one."""

from __future__ import annotations

import pytest

from tools import save_continuity_check as scc


@pytest.mark.parametrize("scenario,seed,ai", [("data/scenario_2035.json", 1000, False), ("data/scenario_2035.json", 42, True), ("data/scenario_1957.json", 42, True)])
def test_saved_and_reloaded_run_equals_the_uninterrupted_run(scenario, seed, ai):
    same, a, b = scc.check(scenario, seed, 60, ai, [20, 40])
    assert same and a == b


def test_the_check_can_actually_fail(monkeypatch):
    """A reload that loses state must be reported as DIFFERENT, so a pass means something."""
    real = scc.load_simulation

    def lossy(path):
        core = real(path)
        core.state.country_treasury[0] += 1.0  # a damaged reload
        return core

    monkeypatch.setattr(scc, "load_simulation", lossy)
    assert scc.check("data/scenario_2035.json", 1000, 40, False, [20])[0] is False


def test_bad_cut_points_are_refused():
    for cuts in ([], [0], [60], [30, 20], [20, 20]):
        with pytest.raises(ValueError):
            scc.check("data/scenario_2035.json", 1000, 60, False, cuts)
