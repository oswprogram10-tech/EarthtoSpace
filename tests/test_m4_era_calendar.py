"""ETS-M4-ERA-PROGRESSION-R1: the world era follows the design's year table when switched on, and never moves when it is off."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from game.core import eras
from game.core.commands import SelectTechCommand
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.space.tech import TECH_SPECS, tech_research_block_reason

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {"scenario_1836.json": 1, "scenario_1957.json": 4, "scenario_2035.json": 5}


@pytest.fixture(autouse=True)
def _off(monkeypatch):
    monkeypatch.delenv(eras.ENV_FLAG, raising=False)


def _core(name: str, year: int | None = None, on: bool = True) -> SimulationCore:
    """A game whose calendar stands on the last week before ``year``."""
    core = SimulationCore.load_scenario(ROOT / "data" / name, seed=42)
    core.era_calendar = on
    if year is not None:
        core.state.current_week = (year - int(core.state.start_year)) * eras.WEEKS_PER_YEAR - 1
    return core


def test_the_years_are_the_designs_table():
    text = (ROOT / "docs/design/master_design_v4.1.md").read_text(encoding="utf-8")
    starts = [(int(a), int(b)) for a, b in re.findall(r"^\| Era (\d) \| (\d{4})–", text, re.M)]
    assert starts == list(enumerate(eras.ERA_START_YEARS, 1))


@pytest.mark.parametrize("name,era", SCENARIOS.items())
def test_every_scenario_already_starts_in_the_era_of_its_year(name, era):
    st = _core(name).state
    assert int(st.era) == era == eras.era_of_year(int(st.start_year))


def test_off_is_the_default_and_changes_nothing(monkeypatch):
    assert SimulationCore.load_scenario(ROOT / "data/scenario_1836.json").era_calendar is False
    core = _core("scenario_1836.json", 1870, on=False)
    core.step_week()
    assert int(core.state.era) == 1 and not [e for e in core.last_week_events if e.get("type") == "ERA"]
    monkeypatch.setenv(eras.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(ROOT / "data/scenario_1836.json").era_calendar is True


@pytest.mark.parametrize("name,year,era", [("scenario_1836.json", 1870, 2), ("scenario_1836.json", 1950, 4),
                                           ("scenario_1957.json", 2000, 5), ("scenario_2035.json", 2050, 6)])
def test_the_era_turns_in_the_first_week_of_its_year(name, year, era):
    core = _core(name, year)
    core.state.current_week -= 1
    before = int(core.state.era)
    core.step_week()  # the last week of the year before is on show: nothing yet
    assert int(core.state.era) == before if era - before == 1 else int(core.state.era) == era - 1
    core.step_week()
    assert int(core.state.era) == era
    assert [e["era"] for e in core.last_week_events if e.get("type") == "ERA"] == [era]
    diff = build_state_diff(core, player_country_id=0)
    assert diff.tick.date_str.startswith(f"{year}년 W01")
    assert any(a.message == f"Era {era} 시대가 시작되었습니다" for a in diff.alerts)


def test_the_era_opens_research_and_gives_no_tech():
    core = _core("scenario_1836.json", 1950)
    st = core.state
    owned = st.country_tech_owned.copy()
    core.step_week()
    assert np.array_equal(st.country_tech_owned, owned)  # §5.5: a date alone unlocks nothing
    open_ = {t.idx for t in TECH_SPECS if tech_research_block_reason(st, 0, t.idx) is None}
    assert open_ == {t.idx for t in TECH_SPECS if t.era == 4 and not t.prerequisites}
    assert all(tech_research_block_reason(st, 0, t.idx) == "TECH_ERA_LOCKED" for t in TECH_SPECS if t.era == 5)
    core.enqueue_commands([SelectTechCommand(country_id=0, tech_id=TECH_SPECS[0].tech_id)])
    core.step_week()
    assert not core.last_command_rejections and int(st.country_active_tech_id[0]) == 0


def test_the_era_never_goes_back():
    core = _core("scenario_1836.json")
    core.state.era = 3
    core.step_week()
    assert int(core.state.era) == 3


def test_a_save_across_the_change_goes_on_the_same(tmp_path):
    core = _core("scenario_1836.json", 1870)
    path = save_simulation(core, tmp_path / "era.sav")
    core.step_week()
    after = save_simulation(core, tmp_path / "after.sav")
    for file, weeks in ((path, 4), (after, 3)):
        again = load_simulation(file)
        again.era_calendar = True  # a setting of the session, like the environment switch
        for _ in range(weeks):
            again.step_week()
        assert int(again.state.era) == 2
        last = again.state.compute_state_hash()
    for _ in range(3):
        core.step_week()
    assert core.state.compute_state_hash() == last
