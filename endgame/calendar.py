"""The 2100 boundary on the game's fixed calendar (``game.core.state_diff._format_week_date``).

Week ``w`` of a game that starts in ``start_year`` is year ``start_year + w // 52``, week ``w % 52 + 1`` (W01..W52).
So the first week of 2100 (2100 W01) is ``(2100 - start_year) * 52``: 1836 -> 13728, 1957 -> 7436, 2035 -> 3380.
2100 W52 is that week + 51. Which of the two is the settlement week is undecided (see the report); both are given.
"""

from __future__ import annotations

from dataclasses import dataclass

WEEKS_PER_YEAR = 52
SETTLEMENT_YEAR = 2100  # §8.5.7 "2100년 종합 점수"


def year_and_week(start_year: int, week: int) -> tuple[int, int]:
    """(calendar year, week of year 1..52) of absolute game week ``week``."""
    if week < 0:
        raise ValueError("week must be >= 0")
    return int(start_year) + int(week) // WEEKS_PER_YEAR, int(week) % WEEKS_PER_YEAR + 1


def first_week_of_year(start_year: int, year: int) -> int:
    """Absolute game week of ``year`` W01. Refuses a year before the start."""
    if int(year) < int(start_year):
        raise ValueError(f"year {year} is before the start year {start_year}")
    return (int(year) - int(start_year)) * WEEKS_PER_YEAR


@dataclass(frozen=True, slots=True)
class Boundary:
    start_year: int
    current_week: int
    current_year: int
    current_week_of_year: int
    w01_week: int  # 2100 W01 (absolute game week)
    w52_week: int  # 2100 W52 (absolute game week)
    weeks_until_w01: int  # negative once 2100 W01 has passed
    reached_2100: bool  # current week is 2100 W01 or later


def boundary(start_year: int, current_week: int) -> Boundary:
    w01 = first_week_of_year(start_year, SETTLEMENT_YEAR)
    y, wk = year_and_week(start_year, current_week)
    return Boundary(int(start_year), int(current_week), y, wk, w01, w01 + WEEKS_PER_YEAR - 1, w01 - int(current_week),
                    int(current_week) >= w01)
