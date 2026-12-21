"""Game week -> TDB / TT / UT1-like instants, without network or SPICE.

Time scales (all documented in docs/m5d_dated_sky_r1_report.md):

* The game counts whole weeks from ``start_year`` and has no civil calendar start date; its HUD label is
  ``start_year + week // 52``, ``W = week % 52 + 1`` (52 weeks = one game year). This module never changes the
  UI calendar, saves or the week progression rules, and never writes game state.
* TEST REFERENCE (not a confirmed game policy, ETS-M5D-CODEX-REFERENCE-SUMMARY): the sky instant of game week
  ``w`` is ``1 January of start_year, 00:00 TDB + 604800 s * w + 3600 s * preview_hours``. There is no
  re-anchoring on 1 January (that would make an 8-9 day jump once a year). Example: start 2035, HUD "2100 W01"
  (week 3380) -> 2099-10-12 00:00 TDB.
* TT <-> TDB: the SPICE leapseconds-kernel model TDB - TT = K sin E, E = M + EB sin M, M = M0 + M1 * (TT s
  past J2000), with K, EB, M0, M1 from naif0012.tls (``DELTET``). Error vs. full TDB < ~30 microseconds.
* UT1-like time for Earth rotation: UT ~= TT - Delta T, Delta T from the Espenak & Meeus polynomials (NASA
  eclipse site, "Polynomial Expressions for Delta T"). Values after ~2025 are extrapolations.

Instants are carried as TDB seconds past J2000 (``et``), the argument of JPL ephemerides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SECONDS_PER_DAY = 86400.0
JD_J2000 = 2451545.0

# naif0012.tls DELTET values (checked by tests/test_sky_kernels.py against the kernel file when present).
DELTET_K = 1.657e-3
DELTET_EB = 1.671e-2
DELTET_M0 = 6.239996
DELTET_M1 = 1.99096871e-7

WEEKS_PER_GAME_YEAR = 52
SECONDS_PER_WEEK = 604800.0
SECONDS_PER_PREVIEW_HOUR = 3600.0
REFERENCE_POLICY = "start_year Jan 1 00:00 TDB + 604800 s x week + 3600 s x preview hours (test reference)"

# Supported window of the dated sky (TDB calendar dates): from the earliest scenario start to the end of 2100.
RANGE_START = (1836, 1, 1)
RANGE_END = (2101, 1, 1)  # exclusive


class CalendarError(ValueError):
    """Not a valid Gregorian calendar date."""


class TimeRangeError(ValueError):
    """Instant outside the dated-sky window [1836-01-01, 2101-01-01) TDB."""


def is_leap_year(year: int) -> bool:
    """Gregorian rule."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if is_leap_year(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def validate_calendar(year, month, day) -> None:
    """Reject anything that is not a real Gregorian date (no silent roll-over: 2100-02-29 is an error)."""
    if isinstance(year, bool) or isinstance(month, bool) or not isinstance(year, int) or not isinstance(month, int):
        raise CalendarError(f"year and month must be integers, got {year!r}, {month!r}")
    if not 1583 <= year <= 9999:
        raise CalendarError(f"year {year} is outside the Gregorian range handled here (1583..9999)")
    if not 1 <= month <= 12:
        raise CalendarError(f"month {month} is not 1..12")
    if isinstance(day, bool) or not isinstance(day, (int, float)) or not math.isfinite(day):
        raise CalendarError(f"day {day!r} is not a finite number")
    if not 1.0 <= day < days_in_month(year, month) + 1.0:
        raise CalendarError(f"{year:04d}-{month:02d}-{day} is not a valid date "
                            f"({year:04d}-{month:02d} has {days_in_month(year, month)} days)")


def jd_from_calendar(year: int, month: int, day: float) -> float:
    """Julian Date of a proleptic-Gregorian calendar date (day may carry a fraction, 0h = .0).

    Invalid dates (month 13, 2100-02-29, day 0, NaN ...) raise ``CalendarError`` instead of rolling over."""
    validate_calendar(year, month, day)
    if month <= 2:
        year -= 1
        month += 12
    a = year // 100
    b = 2 - a + a // 4
    return math.floor(365.25 * (year + 4716)) + math.floor(30.6001 * (month + 1)) + day + b - 1524.5


def calendar_from_jd(jd: float) -> tuple[int, int, float]:
    """Inverse of jd_from_calendar (Meeus, Astronomical Algorithms ch. 7), Gregorian dates only."""
    z = math.floor(jd + 0.5)
    f = jd + 0.5 - z
    alpha = math.floor((z - 1867216.25) / 36524.25)
    a = z + 1 + alpha - alpha // 4
    b = a + 1524
    c = math.floor((b - 122.1) / 365.25)
    d = math.floor(365.25 * c)
    e = math.floor((b - d) / 30.6001)
    day = b - d - math.floor(30.6001 * e) + f
    month = e - 1 if e < 14 else e - 13
    year = c - 4716 if month > 2 else c - 4715
    return int(year), int(month), day


def tt_seconds_from_jd(jd_tt: float) -> float:
    return (jd_tt - JD_J2000) * SECONDS_PER_DAY


def tdb_minus_tt(tt_seconds: float) -> float:
    m = DELTET_M0 + DELTET_M1 * tt_seconds
    e = m + DELTET_EB * math.sin(m)
    return DELTET_K * math.sin(e)


def et_from_tt(tt_seconds: float) -> float:
    """TDB seconds past J2000 from TT seconds past J2000 (one fixed-point step is exact to < 1 ns here)."""
    return tt_seconds + tdb_minus_tt(tt_seconds)


def tt_from_et(et: float) -> float:
    tt = et
    for _ in range(3):
        tt = et - tdb_minus_tt(tt)
    return tt


def delta_t_seconds(decimal_year: float) -> float:
    """TT - UT (s), Espenak & Meeus 2006 polynomials, valid 1800-2150 for this module's purpose.

    ``decimal_year`` follows the source's convention y = year + (month - 0.5) / 12.
    """
    y = decimal_year
    if y < 1800.0 or y >= 2150.0:
        raise TimeRangeError(f"Delta T polynomial used here only for 1800-2150, got {y}")
    if y < 1860.0:
        t = y - 1800.0
        return (13.72 - 0.332447 * t + 0.0068612 * t**2 + 0.0041116 * t**3 - 0.00037436 * t**4
                + 0.0000121272 * t**5 - 0.0000001699 * t**6 + 0.000000000875 * t**7)
    if y < 1900.0:
        t = y - 1860.0
        return 7.62 + 0.5737 * t - 0.251754 * t**2 + 0.01680668 * t**3 - 0.0004473624 * t**4 + t**5 / 233174.0
    if y < 1920.0:
        t = y - 1900.0
        return -2.79 + 1.494119 * t - 0.0598939 * t**2 + 0.0061966 * t**3 - 0.000197 * t**4
    if y < 1941.0:
        t = y - 1920.0
        return 21.20 + 0.84493 * t - 0.076100 * t**2 + 0.0020936 * t**3
    if y < 1961.0:
        t = y - 1950.0
        return 29.07 + 0.407 * t - t**2 / 233.0 + t**3 / 2547.0
    if y < 1986.0:
        t = y - 1975.0
        return 45.45 + 1.067 * t - t**2 / 260.0 - t**3 / 718.0
    if y < 2005.0:
        t = y - 2000.0
        return (63.86 + 0.3345 * t - 0.060374 * t**2 + 0.0017275 * t**3 + 0.000651814 * t**4
                + 0.00002373599 * t**5)
    if y < 2050.0:
        t = y - 2000.0
        return 62.92 + 0.32217 * t + 0.005589 * t**2
    u = (y - 1820.0) / 100.0
    return -20.0 + 32.0 * u * u - 0.5628 * (2150.0 - y)


def decimal_year_from_jd(jd: float) -> float:
    y, m, d = calendar_from_jd(jd)
    days_in_month = jd_from_calendar(y + (m == 12), 1 if m == 12 else m + 1, 1.0) - jd_from_calendar(y, m, 1.0)
    return y + (m - 1 + (d - 1.0) / days_in_month) / 12.0


def et_from_tdb_calendar(year: int, month: int, day: float) -> float:
    return (jd_from_calendar(year, month, day) - JD_J2000) * SECONDS_PER_DAY


RANGE_START_ET = et_from_tdb_calendar(*RANGE_START)
RANGE_END_ET = et_from_tdb_calendar(*RANGE_END)


def _iso(cal: tuple[int, int, float], scale: str) -> str:
    y, m, d = cal
    di = int(math.floor(d))
    secs = round((d - di) * SECONDS_PER_DAY, 3)
    hh = int(secs // 3600)
    mm = int((secs - hh * 3600) // 60)
    ss = secs - hh * 3600 - mm * 60
    return f"{y:04d}-{m:02d}-{di:02d}T{hh:02d}:{mm:02d}:{ss:06.3f} {scale}"


@dataclass(frozen=True)
class SkyInstant:
    """One sky instant. ``et`` = TDB s past J2000 (authoritative); TT and Delta T are derived from it."""

    et: float
    jd_tt: float
    delta_t_s: float
    source: str  # how the instant was made, e.g. "game week 0 from 1836 (test reference)"

    @property
    def jd_tdb(self) -> float:
        return JD_J2000 + self.et / SECONDS_PER_DAY

    @property
    def calendar_tdb(self) -> tuple[int, int, float]:
        return calendar_from_jd(self.jd_tdb)

    @property
    def calendar_tt(self) -> tuple[int, int, float]:
        return calendar_from_jd(self.jd_tt)

    @property
    def ut_like_jd(self) -> float:
        return self.jd_tt - self.delta_t_s / SECONDS_PER_DAY

    def iso_tdb(self) -> str:
        return _iso(self.calendar_tdb, "TDB")

    def iso_tt(self) -> str:
        return _iso(self.calendar_tt, "TT")


def instant_from_et(et: float, source: str = "explicit TDB seconds", check_range: bool = True) -> SkyInstant:
    if check_range and not (RANGE_START_ET <= et < RANGE_END_ET):
        raise TimeRangeError(f"ET {et} s is outside [1836-01-01, 2101-01-01) TDB")
    tt = tt_from_et(et)
    jd_tt = JD_J2000 + tt / SECONDS_PER_DAY
    return SkyInstant(et=et, jd_tt=jd_tt, delta_t_s=delta_t_seconds(decimal_year_from_jd(jd_tt)), source=source)


def instant_from_tdb_calendar(year: int, month: int, day: float, source: str = "",
                              check_range: bool = True) -> SkyInstant:
    return instant_from_et(et_from_tdb_calendar(year, month, day), source or "explicit TDB calendar date", check_range)


def instant_from_tt_calendar(year: int, month: int, day: float, source: str = "",
                             check_range: bool = True) -> SkyInstant:
    et = et_from_tt(tt_seconds_from_jd(jd_from_calendar(year, month, day)))
    return instant_from_et(et, source or "explicit TT calendar date", check_range)


def instant_from_game_week(start_year: int, week: int, preview_hours: float = 0.0) -> SkyInstant:
    """Sky instant of an integer game week under the test reference (see module docstring).

    ``preview_hours`` in [0, 168) is display-only interpolation inside the week; the authoritative instant is
    always preview_hours = 0."""
    if week < 0:
        raise TimeRangeError(f"negative game week {week}")
    if not (0.0 <= preview_hours < 168.0):
        raise ValueError("preview_hours must be in [0, 168)")
    et = et_from_tdb_calendar(start_year, 1, 1.0) + SECONDS_PER_WEEK * week + SECONDS_PER_PREVIEW_HOUR * preview_hours
    tag = f"game week {week} from {start_year} (test reference: Jan 1 00:00 TDB + 604800 s/week)"
    if preview_hours:
        tag += f", preview +{preview_hours:g} h (display only)"
    return instant_from_et(et, source=tag)


def week_of_hud_label(start_year: int, year: int, w: int) -> int:
    """Game week index whose HUD label is ``year Www`` (pure game arithmetic, 52 weeks per game year)."""
    if not 1 <= w <= WEEKS_PER_GAME_YEAR:
        raise ValueError(w)
    return (year - start_year) * WEEKS_PER_GAME_YEAR + (w - 1)


def last_week_on_or_before(start_year: int, year: int, month: int, day: float) -> int:
    """Largest game week whose reference instant is on or before ``year-month-day 00:00 TDB``."""
    span = et_from_tdb_calendar(year, month, day) - et_from_tdb_calendar(start_year, 1, 1.0)
    return int(span // SECONDS_PER_WEEK)
