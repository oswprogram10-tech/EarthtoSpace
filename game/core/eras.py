"""ETS-M4-ERA-PROGRESSION-R1: the world era follows the design's year table (OFF unless ``ETS_M4_ERA_CALENDAR=1``).

The scenario file gives the era a game starts in and nothing ever moved it: an 1836 game stayed in Era 1 for good. The
years below are the ranges of design v4.4 chapter 2 and §5.1 (letter-identical in ``docs/design/master_design_v4.1.md``);
a year shared by two ranges ("1836–1870", "1870–1914") belongs to the later one. No tech is given to anybody: a tech of
the reached era only becomes researchable, with its cost and prerequisites as they are (§5.5: no unlock by date alone).

Whether the calendar is the rule at all is still the user's decision (docs/m4_era_progression_calendar_r1_report.md).
The era is already a saved and hashed field, so the save format does not change and the rule needs no state of its own.
"""

from __future__ import annotations

import os

ENV_FLAG = "ETS_M4_ERA_CALENDAR"
ERA_START_YEARS: tuple[int, ...] = (1836, 1870, 1914, 1950, 2000, 2050)  # Era 1..6
WEEKS_PER_YEAR = 52  # the game calendar shown to the player (state_diff._format_week_date)


def enabled_by_environment() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def era_of_year(year: int) -> int:
    return max(1, sum(1 for y in ERA_START_YEARS if int(year) >= y))


def advance_era(state) -> list[dict]:
    """Move ``state.era`` up to the era of the current game date (never down); returns the event, if any."""
    old = int(state.era)
    new = era_of_year(int(state.start_year) + int(state.current_week) // WEEKS_PER_YEAR)
    if new <= old:
        return []
    state.era = new
    return [{"type": "ERA", "era": new, "from_era": old, "week": int(state.current_week)}]
