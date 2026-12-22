"""The game's one way of naming a week on screen: the top bar's "2035년 W01".

A week is the simulation's internal counter (0 = the first week of the start year, counted on without years); the
game year has 52 weeks. Screens that show a week use this so the same week never reads differently in two places.
Presentation only: nothing here is stored, hashed or used by the simulation.
"""

from __future__ import annotations

WEEKS_PER_YEAR = 52


def week_date(week: int, start_year: int) -> str:
    """Internal week -> "YYYY년 Wnn" (week 0 of a 2035 start = "2035년 W01", week 52 = "2036년 W01")."""
    week, start_year = int(week), int(start_year)
    return f"{start_year + week // WEEKS_PER_YEAR}년 W{week % WEEKS_PER_YEAR + 1:02d}"
