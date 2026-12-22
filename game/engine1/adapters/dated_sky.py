"""Dated sky adapter: feeds game/sky (JPL DE440 + NAIF kernels) into the Engine 1.0 scene. Display only.

The only place in the game that imports ``game.sky``. Rules:
* One instant, one snapshot: ``DatedScene.sky(t_s)`` builds one ``SkySnapshot`` and every position, rotation, sun
  direction, phase, path and text of that ``t_s`` is read from it. ``t_s`` = seconds after 1 January of the start
  year, 00:00 TDB (roadmap TEST reference, not a confirmed game rule): 604800 x game week + preview seconds.
* Preview time (the page's slider / play button) moves the picture only. The economy, the 52-week HUD calendar and
  saves never see any of this; nothing here is written anywhere.
* Kernels are never shipped or downloaded. Without them, without a start year or outside 1836..2100 the scene
  answers with the labelled presentation circles of assets/engine1/earthtospace_scene.json (all bodies at once,
  never a mixture), and ``status()`` says why.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass, field, replace

import numpy as np

from game.sky.contract import CENTER_BARYCENTER, engine_body_to_world, engine_world_m
from game.sky.orientation import sub_point_lon_lat
from game.sky.provider import BODIES
from game.sky.status import KernelStatus, file_lines, open_sky, reason
from game.sky.timescale import (RANGE_END_ET, RANGE_START_ET, SECONDS_PER_WEEK, WEEKS_PER_GAME_YEAR, calendar_from_jd,
                                et_from_tdb_calendar, instant_from_et, jd_from_calendar, last_week_on_or_before)

from ..scene import BodySpec, Scene

GUIDE_N = 192  # samples per orbital period of a dated path. TODO(balance): presentation
_SNAPSHOTS = 8  # instants kept (a hop, its two cameras and the page text ask for the same few)


# ------------------------------------------------------------------------------------------------ source
@dataclass(frozen=True)
class SkySource:
    provider: object | None
    reason: str = ""  # Korean, shown on the page when provider is None
    status: KernelStatus | None = None  # what was found per file


def load_source(kernel_dir=None) -> SkySource:
    """The verified provider, or why there is none, with the state of each file. Never raises, never downloads."""
    provider, status = open_sky(kernel_dir)
    return SkySource(provider, "" if provider is not None else reason(status), status)


# Which sky a moment shows. Only DATED uses the files; every other state draws the presentation circles.
DATED, NO_DATA, NO_START_YEAR, OUT_OF_RANGE = "DATED", "NO_DATA", "NO_START_YEAR", "OUT_OF_RANGE"


# ------------------------------------------------------------------------------------------------ calendar vs HUD
@dataclass(frozen=True)
class HudDate:
    label: str  # the game's own label (52 weeks = one year)
    sky_date: str  # real date of the same week under the test reference
    ahead_days: float  # HUD label read as a real date, minus the real date (> 0: the HUD runs ahead)


def hud_date(start_year: int, week: int) -> HudDate:
    y, w = start_year + week // WEEKS_PER_GAME_YEAR, week % WEEKS_PER_GAME_YEAR + 1
    real = jd_from_calendar(start_year, 1, 1.0) + 7.0 * week
    c = calendar_from_jd(real)
    return HudDate(f"{y}년 W{w:02d}", f"{c[0]:04d}-{c[1]:02d}-{int(c[2]):02d}", jd_from_calendar(y, 1, 1.0) + 7.0 * (w - 1) - real)


# ------------------------------------------------------------------------------------------------ scene
@dataclass(frozen=True)
class _Instant:
    snap: object  # game.sky SkySnapshot
    pos: dict  # body -> float64 metres, engine axes, origin = solar-system barycentre
    rot: dict  # body -> 3x3 body-fixed -> world, engine axes


@dataclass
class DatedScene(Scene):
    source: SkySource = field(default_factory=lambda: SkySource(None))
    start_year: int = 0  # 0 = unknown
    _cache: OrderedDict = field(default_factory=OrderedDict, repr=False)
    _paths: dict = field(default_factory=dict, repr=False)

    def set_start_year(self, year: int) -> None:
        if int(year) != self.start_year:
            self.start_year = int(year)
            self._cache.clear()

    # -- time
    @property
    def epoch_et(self) -> float:
        return et_from_tdb_calendar(self.start_year, 1, 1.0)

    def t_range(self) -> tuple[float, float] | None:
        """Scene times [lo, hi] with a dated sky, or None when there is none at all."""
        if self.source.provider is None or self.start_year <= 0:
            return None
        return RANGE_START_ET - self.epoch_et, RANGE_END_ET - self.epoch_et - 1.0

    def sky_state(self, t_s: float) -> str:
        """Files, start year and date are separate questions: missing files are never reported as a wrong date."""
        if self.source.provider is None:
            return NO_DATA
        if self.start_year <= 0:
            return NO_START_YEAR
        lo, hi = self.t_range()
        return DATED if lo <= t_s <= hi else OUT_OF_RANGE

    def fallback_reason(self, t_s: float) -> str:
        """Why ``t_s`` shows the presentation circles; empty when it is dated."""
        return {DATED: "", NO_DATA: self.source.reason or "천체력 자료 없음",
                NO_START_YEAR: "게임 시작 연도를 알 수 없음",
                OUT_OF_RANGE: "지원 날짜(1836-01-01 ~ 2100-12-31) 밖"}[self.sky_state(t_s)]

    def sky(self, t_s: float) -> _Instant | None:
        t_s = float(t_s)
        if t_s in self._cache:
            self._cache.move_to_end(t_s)
            return self._cache[t_s]
        if self.fallback_reason(t_s):
            return None
        snap = self.source.provider.snapshot(instant_from_et(
            self.epoch_et + t_s, source=f"start {self.start_year} + {t_s / SECONDS_PER_WEEK:.6f} weeks (test reference)"))
        got = _Instant(snap, {k: engine_world_m(b.position_km) for k, b in snap.bodies.items()},
                       {k: engine_body_to_world(b.icrf_to_body) for k, b in snap.bodies.items()})
        self._cache[t_s] = got
        while len(self._cache) > _SNAPSHOTS:
            self._cache.popitem(last=False)
        return got

    # -- Scene interface
    def dated(self, t_s: float) -> bool:
        return self.sky(t_s) is not None

    def position(self, body: str, t_s: float) -> np.ndarray:
        s = self.sky(t_s)
        return super().position(body, t_s) if s is None else s.pos[body].copy()

    def body_rotation(self, body: str, t_s: float) -> np.ndarray:
        s = self.sky(t_s)
        return super().body_rotation(body, t_s) if s is None else s.rot[body].copy()

    def spin_rate_deg_day(self, body: str) -> float:
        p = self.source.provider
        return super().spin_rate_deg_day(body) if p is None else float(p.models[body].spin_rate_deg_per_day())

    def guide_orbit(self, body: str, t_s: float) -> np.ndarray:
        """The body's path relative to its parent over one period around this instant, from the same ephemeris, each
        point at its own date; it passes exactly through the body. The window slides to stay in 1836..2100."""
        s = self.sky(t_s)
        if s is None:
            return super().guide_orbit(body, t_s)
        parent, et = self.bodies[body].orbit_parent, s.snap.et_tdb_s
        dt = self.bodies[body].orbit.period_s / GUIDE_N
        k0 = math.floor(et / dt) - GUIDE_N // 2
        k0 = max(math.ceil(RANGE_START_ET / dt), min(k0, math.ceil(RANGE_END_ET / dt) - 1 - GUIDE_N))
        ks = range(k0, k0 + GUIDE_N + 1)
        have = self._paths.get(body, {})
        need = [k for k in ks if k not in have]
        if need:
            km = self.source.provider.trajectory(body, parent, [k * dt for k in need])
            have = {**{k: have[k] for k in ks if k in have}, **{k: engine_world_m(p) for k, p in zip(need, km)}}
            self._paths[body] = have
        here = s.pos[body] - s.pos[parent]
        out = [have[k] for k in ks if k * dt < et] + [here] + [have[k] for k in ks if k * dt > et]
        return np.asarray(out, np.float64)


def physical_body(spec: BodySpec, provider) -> BodySpec:
    """The body with NAIF pck00011 radii (equatorial radius, flattening) in place of the scene file's typed values."""
    a, _b, c = provider.models[spec.id].radii_km
    return replace(spec, radius_m=float(a) * 1000.0, flattening=float((a - c) / a))


# ------------------------------------------------------------------------------------------------ status text
STATE_KO = {DATED: "사용 중 (자료와 날짜 모두 정상)",
            NO_DATA: "사용 안 함 · 자료 문제 → 모식 궤도(원 궤도) 표시",
            NO_START_YEAR: "사용 안 함 · 게임 시작 연도를 모름 → 모식 궤도(원 궤도) 표시",
            OUT_OF_RANGE: "사용 안 함 · 자료는 정상이나 날짜가 지원 기간 밖 → 모식 궤도(원 궤도) 표시"}


def status_lines(source: SkySource, state: str, start_year: int, labels: dict, undated: list[str]) -> list[str]:
    """State, files, periods and bodies for the page and tools/sky_kernel_status.py."""
    out = [f"실제 날짜 하늘: {STATE_KO[state]}"]
    if source.status is not None:
        out += file_lines(source.status)
    out += ["", "게임이 지원하는 날짜: 1836-01-01 ~ 2100-12-31 (TDB). 밖의 날짜는 추정하지 않고 모식 궤도로 바꿉니다."]
    if 1836 <= start_year <= 2100:
        last = last_week_on_or_before(start_year, 2100, 12, 31.0)
        out.append(f"이 게임({start_year}년 시작): 0주 ~ {last}주(HUD {hud_date(start_year, last).label}, "
                   f"실제 {hud_date(start_year, last).sky_date})까지 가능 · 시험 기준")
    have = [labels.get(k, k) for k in BODIES]
    return out + [f"실제 위치 지원 {len(have)}개: {', '.join(have)}",
                  f"실제 위치 미구현 {len(undated)}개: 자료가 있어도 그리지 않음(아래 이름 목록)"]


# ------------------------------------------------------------------------------------------------ facts for the page
PHASES_KO = ("삭(그믐)", "초승달", "상현달", "차오르는 달", "보름달", "기우는 달", "하현달", "그믐달")


def moon_phase(inst: _Instant, moon: str = "moon", earth: str = "earth") -> dict:
    """Geocentric phase from the snapshot: elongation, lit fraction, waxing, name, sub-Earth point (libration)."""
    b = inst.snap.bodies
    em = b[moon].position_km - b[earth].position_km
    es = b["sun"].position_km - b[earth].position_km
    ms = b["sun"].position_km - b[moon].position_km
    ang = lambda u, v: math.degrees(math.acos(max(-1.0, min(1.0, float(u @ v) / float(np.linalg.norm(u) * np.linalg.norm(v))))))  # noqa: E731
    m, s = engine_world_m(em), engine_world_m(es)  # engine axes: ecliptic longitude = atan2(X, Z)
    d = math.degrees(math.atan2(m[0], m[2]) - math.atan2(s[0], s[2])) % 360.0
    lon, lat = sub_point_lon_lat(b[moon].icrf_to_body, -em)
    return {"elongation_deg": ang(em, es), "lit_fraction": (1.0 + math.cos(math.radians(ang(ms, -em)))) / 2.0,
            "longitude_from_sun_deg": d, "waxing": d < 180.0, "name": PHASES_KO[int((d + 22.5) // 45.0) % 8],
            "sub_earth_lon_lat_deg": (lon, lat)}


def subsolar(inst: _Instant, body: str) -> tuple[float, float]:
    """(longitude east, geodetic latitude) where the sun is overhead, degrees."""
    b = inst.snap.bodies[body]
    return sub_point_lon_lat(b.icrf_to_body, b.sun_direction)


def local_solar_time_h(lon_deg: float, sub_lon_deg: float, spin_rate_deg_day: float) -> float:
    """Local true solar time in 24ths of the body's solar day (12 = sun on the meridian). It always runs forward: on a
    retrograde body (Venus) the sun moves west to east, so the sign of the longitude difference flips."""
    s = -1.0 if spin_rate_deg_day < 0 else 1.0
    return (12.0 + s * ((lon_deg - sub_lon_deg + 180.0) % 360.0 - 180.0) / 15.0) % 24.0


def hhmm(hours: float) -> str:
    m = int(hours * 60.0) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def center_note(inst: _Instant, body: str) -> str:
    b = inst.snap.bodies[body]
    if b.center_kind != CENTER_BARYCENTER:
        return ""
    lim = b.center_offset_bound_km
    return f"위치는 계 질량중심 근사(행성 중심과 표본 최대 {lim:g} km 차이)" if lim >= 1.0 else "위치는 계 질량중심 근사(차이 약 1 m 이하)"
