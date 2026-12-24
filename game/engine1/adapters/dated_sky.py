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
* Satellites (S32 runtime R1, default OFF): with ``EARTHTOSPACE_SKY_SATELLITES=1`` and the official NAIF satellite
  kernels in ``EARTHTOSPACE_SKY_SATELLITE_DIR``, the 18 moons of Mars..Uranus and Triton are added to a dated scene
  through ``game.sky.ext_provider.ExtendedSky`` (only those 19 bodies: no other external file is ever opened). A moon
  is drawn at an instant only when that instant has its real position; otherwise it is not drawn, not clickable,
  and the page lists it with the reason (missing, rejected, outside the file, no official data). There is no
  presentation circle for these moons: they never appear at an invented place. Positions: moon wrt its system
  barycentre from the satellite file + the barycentre from DE440 (the same anchor as the planets); the Uranus and
  Neptune files were made with DE442, which every label says.
* Pluto system (M5-D 1.0 dated bodies P1, default OFF, its own switch): with ``EARTHTOSPACE_SKY_PLUTO=1`` and the
  official NAIF ``plu060.bsp`` in ``EARTHTOSPACE_SKY_PLUTO_DIR``, Pluto (999) and Charon (901) are added through a
  second ExtendedSky that serves only those two bodies (the 19-moon path above is not touched). The file holds both
  bodies relative to the Pluto system barycentre (9); 9 itself comes from DE440, so 9, 999 and 901 are three
  different points: Pluto's own centre is drawn at 9 + (999 wrt 9), Charon at 9 + (901 wrt 9), and Charon's offset
  from Pluto is (901 wrt 9) - (999 wrt 9). Each body is drawn at an instant only with its own valid position (Charon
  also needs Pluto drawn, as it is reached through Pluto); otherwise it is not drawn and the page says why. Their
  orbit period for the path line is separate orbit information (``PLUTO_ORBIT_INFO``), never derived from the spin
  rate (that shortcut is only for the 19 synchronous moons); rotation is pck00011's approximate IAU model.
"""

from __future__ import annotations

import math
from collections import OrderedDict
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from game.sky.contract import CENTER_BARYCENTER, engine_body_to_world, engine_world_m
from game.sky.load_control import LoadCancelled, LoadControl, file_id  # noqa: F401 - the first two for sky_load
from game.sky.orientation import sub_point_lon_lat
from game.sky.provider import BODIES, ENV_KERNEL_DIR, REQUIRED_FILES
from game.sky.status import KernelStatus, file_lines, open_sky, reason
from game.sky.timescale import (RANGE_END_ET, RANGE_START_ET, SECONDS_PER_WEEK, WEEKS_PER_GAME_YEAR, calendar_from_jd,
                                et_from_tdb_calendar, instant_from_et, jd_from_calendar, last_week_on_or_before)

from ..scene import BodySpec, Orbit, Scene

GUIDE_N = 192  # samples per orbital period of a dated path. TODO(balance): presentation
HASH_WORKERS = min(3, max(1, (os.cpu_count() or 2) - 1))  # satellite files hashed at once. TODO(balance)
_SNAPSHOTS = 8  # instants kept (a hop, its two cameras and the page text ask for the same few)


# ------------------------------------------------------------------------------------------------ satellites (S32)
SATELLITES = ("phobos", "deimos", "io", "europa", "ganymede", "callisto", "mimas", "enceladus", "tethys", "dione",
              "rhea", "titan", "iapetus", "miranda", "ariel", "umbriel", "titania", "oberon", "triton")
SATELLITE_FILES = ("mar099.bsp", "jup365.bsp", "sat441.bsp", "ura184_part-3.bsp", "nep098_part-1.bsp")
ENV_SATELLITES = "EARTHTOSPACE_SKY_SATELLITES"  # "1" / "on": use the satellites; "0" / "off": do not
ENV_SATELLITE_DIR = "EARTHTOSPACE_SKY_SATELLITE_DIR"  # folder with the official satellite kernels (never downloaded)
SATELLITES_DEFAULT_ON = False  # S32 runtime R1: off unless switched on; a release candidate decides
MOON_COLOR = (0.62, 0.6, 0.57)  # flat grey of a moon without a surface asset. TODO(balance): presentation
# OFF: switched off; NO_BASE: no verified DE440 set; NO_DIR: no folder named; OPEN: files looked at (each moon then has
# its own answer per instant); FAILED: the adapter refused to start (catalogue/manifest), no moon is drawn
SAT_OFF, SAT_NO_BASE, SAT_NO_DIR, SAT_OPEN, SAT_FAILED = "OFF", "NO_BASE", "NO_DIR", "OPEN", "FAILED"
SAT_STATE_KO = {SAT_OFF: "꺼짐(기본값) · 위성 19개는 그리지 않음",
                SAT_NO_BASE: "켜짐 · 기본 천체력(DE440 등 4개 파일)이 없어 위성도 그리지 않음",
                SAT_NO_DIR: "켜짐 · 위성 커널 폴더가 지정되지 않아 위성 19개는 그리지 않음",
                SAT_OPEN: "켜짐 · 공식 위성 커널을 검사함(위성마다 아래 상태)",
                SAT_FAILED: "켜짐 · 위성 자료 목록을 확인하지 못해 위성 19개는 그리지 않음"}
FILE_KO = {"ok": "정상(크기·MD5·머리 쌍·형식 확인)", "missing": "없음", "rejected": "검사 실패(손상되었거나 다른 파일)",
           "hold": "보류", "unused": "사용 안 함"}
REASON_KO = {"no_official_data": "그 날짜의 공식 자료가 없음", "file_missing": "위성 커널 파일 없음",
             "file_rejected": "위성 커널 파일 검사 실패(손상되었거나 다른 파일)", "file_on_hold": "보류된 파일",
             "outside_file": "파일에 그 날짜가 없음", "no_rotation_model": "자전 모델 없음",
             "paper_values_not_approved": "논문 값만 있어 승인되지 않음",
             "rotation_not_decided": "자전 출처가 정해지지 않음", "meridian_unknown": "그 날짜의 본초자오선을 알 수 없음",
             "unexpected": "자료를 읽는 중 예기치 않은 오류"}
PLU_REASON_KO = {**REASON_KO, "file_missing": "plu060 파일 없음",
                 "file_rejected": "plu060 파일 검사 실패(손상되었거나 다른 파일)",
                 "file_on_hold": "plu060의 부분 파일만 있음(해시가 확정되지 않아 보류)"}
PARENT_MISSING_KO = "부모 명왕성의 위치가 없어 그리지 않음(카론은 명왕성을 거쳐 표시)"
EVIDENCE_KO = {"observed": "관측", "fitted_unsplit": "관측에 맞춘 궤도 구간", "predicted": "예측(궤도 해 작성 이후)",
               "approximate": "근사 모델", "none": "없음"}


@dataclass(frozen=True)
class SatelliteSource:
    sky: object | None = None  # game.sky.ext_provider.ExtendedSky over SATELLITES only, open; None otherwise
    state: str = SAT_OFF
    detail: str = ""  # why FAILED (no folder path in it)

    def reason(self) -> str:
        return SAT_STATE_KO[self.state] + (f": {self.detail}" if self.detail else "")


def satellites_switch() -> bool:
    v = os.environ.get(ENV_SATELLITES)
    if v is None or not v.strip():
        return SATELLITES_DEFAULT_ON
    return v.strip().lower() in ("1", "on", "true", "yes")


def open_satellites(provider, on: bool | None = None, folder=None, control=None) -> SatelliteSource:
    """Never raises (but LoadCancelled when ``control`` is cancelled), never downloads, never opens a file of another
    body than the 19 moons."""
    if not (satellites_switch() if on is None else on):
        return SatelliteSource()
    if provider is None:
        return SatelliteSource(state=SAT_NO_BASE)
    folder = folder or os.environ.get(ENV_SATELLITE_DIR) or ""
    if not str(folder).strip():
        return SatelliteSource(state=SAT_NO_DIR)
    try:
        from game.sky.ext_provider import ExtendedSky

        return SatelliteSource(ExtendedSky(folder, provider, control=control, hash_workers=HASH_WORKERS,
                                           bodies=SATELLITES), SAT_OPEN)
    except Exception as exc:  # noqa: BLE001 - an optional display must never stop the game
        return SatelliteSource(state=SAT_FAILED, detail=type(exc).__name__)


# ------------------------------------------------------------------------------------------------ Pluto system (P1)
PLUTO_SYSTEM = ("pluto", "charon")
PLUTO_FILES = ("plu060.bsp", "plu060_901_999.bsp")  # the official file; its local subset (manifest: on hold)
ENV_PLUTO = "EARTHTOSPACE_SKY_PLUTO"  # "1" / "on": add Pluto and Charon; "0" / "off": do not
ENV_PLUTO_DIR = "EARTHTOSPACE_SKY_PLUTO_DIR"  # folder with the official plu060.bsp (never downloaded)
PLUTO_DEFAULT_ON = False  # P1: off unless switched on; a release candidate decides
PLUTO_COLOR = (0.74, 0.66, 0.58)  # flat colour without a surface asset. TODO(balance): presentation
CHARON_COLOR = (0.6, 0.6, 0.6)  # TODO(balance): presentation
# Orbit information for the PATH LINE ONLY (how long a window of samples is drawn); never a position, never the spin.
# Positions always come from plu060.bsp + DE440. Checked against the real file by tools/sky_pluto_system_check.py.
PLUTO_ORBIT_INFO = {
    "pluto": {"around": "sun", "period_d": 90560.0,
              "source": "NASA NSSDCA Pluto Fact Sheet: sidereal orbit period 90,560 days (path window only)"},
    "charon": {"around": "pluto", "period_d": 6.3872,
               "source": "Charon's orbital period about Pluto, 6.3872 days (JPL SSD satellite mean elements; path "
                         "window only)"},
}
PLU_STATE_KO = {SAT_OFF: "꺼짐(기본값) · 명왕성·카론은 그리지 않음",
                SAT_NO_BASE: "켜짐 · 기본 천체력(DE440 등 4개 파일)이 없어 명왕성·카론도 그리지 않음",
                SAT_NO_DIR: "켜짐 · plu060 폴더가 지정되지 않아 명왕성·카론은 그리지 않음",
                SAT_OPEN: "켜짐 · 공식 NAIF plu060을 검사함(천체마다 아래 상태)",
                SAT_FAILED: "켜짐 · 명왕성계 자료 목록을 확인하지 못해 명왕성·카론은 그리지 않음"}


@dataclass(frozen=True)
class PlutoSource:
    sky: object | None = None  # game.sky.ext_provider.ExtendedSky over PLUTO_SYSTEM only, open; None otherwise
    state: str = SAT_OFF
    detail: str = ""  # why FAILED (no folder path in it)

    def reason(self) -> str:
        return PLU_STATE_KO[self.state] + (f": {self.detail}" if self.detail else "")


def pluto_switch() -> bool:
    v = os.environ.get(ENV_PLUTO)
    if v is None or not v.strip():
        return PLUTO_DEFAULT_ON
    return v.strip().lower() in ("1", "on", "true", "yes")


def open_pluto(provider, on: bool | None = None, folder=None, control=None) -> PlutoSource:
    """Never raises (but LoadCancelled when ``control`` is cancelled), never downloads, never opens a file of another
    body than Pluto and Charon."""
    if not (pluto_switch() if on is None else on):
        return PlutoSource()
    if provider is None:
        return PlutoSource(state=SAT_NO_BASE)
    folder = folder or os.environ.get(ENV_PLUTO_DIR) or ""
    if not str(folder).strip():
        return PlutoSource(state=SAT_NO_DIR)
    try:
        from game.sky.ext_provider import ExtendedSky

        return PlutoSource(ExtendedSky(folder, provider, control=control, bodies=PLUTO_SYSTEM), SAT_OPEN)
    except Exception as exc:  # noqa: BLE001 - an optional display must never stop the game
        return PlutoSource(state=SAT_FAILED, detail=type(exc).__name__)


# ------------------------------------------------------------------------------------------------ source
@dataclass(frozen=True)
class SkySource:
    provider: object | None
    reason: str = ""  # Korean, shown on the page when provider is None
    status: KernelStatus | None = None  # what was found per file
    satellites: SatelliteSource = field(default_factory=SatelliteSource)
    files: tuple = ()  # (path, file_id before the check) of every file looked for; never shown
    pluto: PlutoSource = field(default_factory=PlutoSource)  # P1: Pluto and Charon (default off)


def _looked_for(kernel_dir, satellites: bool | None, satellite_dir, pluto: bool | None = False, pluto_dir=None) -> tuple:
    base = kernel_dir if kernel_dir is not None else os.environ.get(ENV_KERNEL_DIR)
    sat = (satellite_dir or os.environ.get(ENV_SATELLITE_DIR) or "") if (
        satellites_switch() if satellites is None else satellites) else ""
    plu = (pluto_dir or os.environ.get(ENV_PLUTO_DIR) or "") if (pluto_switch() if pluto is None else pluto) else ""
    paths = [Path(base) / n for n in REQUIRED_FILES] if base else []
    if base and str(sat).strip():
        paths += [Path(sat) / n for n in SATELLITE_FILES]
    if base and str(plu).strip():
        paths += [Path(plu) / n for n in PLUTO_FILES]
    return tuple((p, file_id(p)) for p in paths)


_CHANGED_KO = "확인하는 동안 파일이 바뀜 · 다시 열면 처음부터 확인"


def load_source(kernel_dir=None, satellites: bool | None = None, satellite_dir=None, control=None,
                pluto: bool | None = None, pluto_dir=None) -> SkySource:
    """The verified provider, or why there is none, with the state of each file. Never raises, never downloads.
    ``satellites``: None follows EARTHTOSPACE_SKY_SATELLITES (default off); ``pluto``: None follows
    EARTHTOSPACE_SKY_PLUTO (default off). ``control``: a game.sky LoadControl for progress and timings; once it is
    cancelled this raises LoadCancelled and leaves nothing open. A file that was accepted and then changed before the
    end is not used, and the source says so."""
    files = _looked_for(kernel_dir, satellites, satellite_dir, pluto, pluto_dir)
    if control is not None:
        control.plan(sum(i[2] for _p, i in files if i is not None))
    provider, status = open_sky(kernel_dir, control)
    sat = open_satellites(provider, satellites, satellite_dir, control)
    try:
        plu = open_pluto(provider, pluto, pluto_dir, control)
    except BaseException:
        release_source(SkySource(None, satellites=sat))  # a cancelled load leaves nothing open
        raise
    changed = {p.name for p, ident in files if file_id(p) != ident}
    if provider is not None and changed & set(REQUIRED_FILES):
        release_source(SkySource(None, satellites=sat, pluto=plu))
        provider, sat, plu = None, SatelliteSource(state=SAT_NO_BASE), (PlutoSource(state=SAT_NO_BASE)
                                                                         if plu.state != SAT_OFF else plu)
        status = KernelStatus("CHANGED", tuple(replace(f, state="CHANGED") if f.name in changed else f
                                               for f in status.files))
    else:
        if sat.sky is not None and any(sat.sky.files[n].status == "ok" for n in changed & set(sat.sky.files)):
            sat.sky.close()
            sat = SatelliteSource(state=SAT_FAILED, detail=_CHANGED_KO)
        if plu.sky is not None and any(plu.sky.files[n].status == "ok" for n in changed & set(plu.sky.files)):
            plu.sky.close()
            plu = PlutoSource(state=SAT_FAILED, detail=_CHANGED_KO)
    return SkySource(provider, "" if provider is not None else reason(status), status, sat, files, plu)


def kernels_named() -> bool:
    """A kernel folder is set, so ``load_source()`` may read gigabytes. Without one it reads no file at all."""
    return bool(os.environ.get(ENV_KERNEL_DIR))


def source_unchanged(source: SkySource) -> bool:
    """False when a file was added, removed, replaced or written since it was checked: check all of them again. (True
    proves nothing about bytes; it only keeps the source this program verified itself and still has open.)"""
    return all(file_id(p) == ident for p, ident in source.files)


def release_source(source: SkySource | None) -> None:
    """Close the satellite and Pluto-system kernels (Windows can then move or replace them). Safe to call twice."""
    for part in ("satellites", "pluto"):
        sky = getattr(getattr(source, part, None), "sky", None)
        if sky is not None:
            sky.close()


def satellite_bodies(source: SkySource, parents) -> dict[str, BodySpec]:
    """The moons to add to a scene: none unless the satellite kernels were looked at. Radii from the catalogue
    (pck00011 for these 19); ``Orbit`` carries no radius (0: there is no presentation circle for them) and a period
    of one turn of the published spin model, only used to sample a path (all 19 rotate synchronously)."""
    sky = source.satellites.sky
    if sky is None or source.provider is None:
        return {}
    from game.sky.ext_provider import size_of

    out = {}
    for k in SATELLITES:
        b = sky.bodies[k]
        if b["parent_id"] not in parents:
            continue
        a, _b, c = size_of(b)[0]
        period_d = 360.0 / abs(float(b["rotation"]["prime_meridian"][1]))
        out[k] = BodySpec(id=k, label=b["name_ko"], kind="satellite", radius_m=a * 1000.0, orbit_parent=b["parent_id"],
                          orbit=Orbit(0.0, period_d * 86400.0), flattening=(a - c) / a, surface="flat",
                          color=MOON_COLOR)
    return out


def pluto_bodies(source: SkySource, parents) -> dict[str, BodySpec]:
    """Pluto (around the Sun) and Charon (around Pluto) to add to a scene: none unless plu060 was looked at. Radius:
    the PHYSICAL radius from the catalogue (pck00011: 1188.3 km and 606.0 km); the overview's display size is the
    renderer's compressed mapping, never written back here. ``Orbit`` carries no radius (0: no presentation circle)
    and the separate orbit period of ``PLUTO_ORBIT_INFO`` (path window only); the spin rate is never used for it."""
    sky = getattr(source.pluto, "sky", None)
    if sky is None or source.provider is None:
        return {}
    from game.sky.ext_provider import size_of

    out = {}
    for k in PLUTO_SYSTEM:
        b, info = sky.bodies[k], PLUTO_ORBIT_INFO[k]
        if b["parent_id"] != info["around"] or (b["parent_id"] not in parents and b["parent_id"] not in out):
            continue
        a, _b, c = size_of(b)[0]
        out[k] = BodySpec(id=k, label=b["name_ko"], kind="planet" if k == "pluto" else "satellite",
                          radius_m=a * 1000.0, orbit_parent=b["parent_id"], orbit=Orbit(0.0, info["period_d"] * 86400.0),
                          flattening=(a - c) / a, surface="flat", color=PLUTO_COLOR if k == "pluto" else CHARON_COLOR)
    return out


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
    pos: dict  # body -> float64 metres, engine axes, origin = solar-system barycentre (a moon only with its position)
    rot: dict  # body -> 3x3 body-fixed -> world, engine axes (a moon only with its rotation)
    ext: dict = field(default_factory=dict)  # moon -> ExtBodyState of the same instant (None: could not be read)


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
        self._add_moons(got)
        self._add_pluto(got)
        self._cache[t_s] = got
        while len(self._cache) > _SNAPSHOTS:
            self._cache.popitem(last=False)
        return got

    # -- moons (S32): only from their files, never a presentation circle
    def moons(self) -> list[str]:
        return [k for k in SATELLITES if k in self.bodies]

    def _add_moons(self, got: _Instant) -> None:
        sky = self.source.satellites.sky
        for k in self.moons():
            try:
                st = sky.body_state(k, got.snap.et_tdb_s)
            except Exception:  # noqa: BLE001 - an optional display must never stop the game
                got.ext[k] = None
                continue
            got.ext[k] = st
            if st.position_km is not None:
                got.pos[k] = engine_world_m(st.position_km)
                if st.icrf_to_body is not None:
                    got.rot[k] = engine_body_to_world(st.icrf_to_body)

    # -- Pluto system (P1): only from plu060 + DE440, never a presentation circle
    def pluto_system(self) -> list[str]:
        return [k for k in PLUTO_SYSTEM if k in self.bodies]

    def _add_pluto(self, got: _Instant) -> None:
        sky = getattr(self.source.pluto, "sky", None)
        for k in self.pluto_system():
            try:
                st = sky.body_state(k, got.snap.et_tdb_s)
            except Exception:  # noqa: BLE001 - an optional display must never stop the game
                got.ext[k] = None
                continue
            got.ext[k] = st
            if st.position_km is None:
                continue
            if k == "charon" and "pluto" not in got.pos:  # reached through Pluto: not drawn without it
                continue
            got.pos[k] = engine_world_m(st.position_km)
            if st.icrf_to_body is not None:
                got.rot[k] = engine_body_to_world(st.icrf_to_body)

    def moon_reason(self, body: str, t_s: float) -> str:
        """Korean reason why a moon (or Pluto / Charon) is not drawn at ``t_s``; empty when it is."""
        s = self.sky(t_s)
        if s is None:
            return self.fallback_reason(t_s)
        if body in s.pos:
            return ""
        st = s.ext.get(body)
        if st is None:
            return REASON_KO["unexpected"]
        if body in PLUTO_SYSTEM:
            if st.position_km is not None:  # only Charon: it is drawn through Pluto
                return PARENT_MISSING_KO
            return PLU_REASON_KO.get(st.position_reason, st.position_reason)
        return REASON_KO.get(st.position_reason, st.position_reason)

    # -- Scene interface
    def dated(self, t_s: float) -> bool:
        return self.sky(t_s) is not None

    def drawn(self, body: str, t_s: float) -> bool:
        if body not in SATELLITES and body not in PLUTO_SYSTEM:
            return True
        s = self.sky(t_s)
        return s is not None and body in s.pos

    def rotation_known(self, body: str, t_s: float) -> bool:
        if body not in SATELLITES and body not in PLUTO_SYSTEM:
            return True
        s = self.sky(t_s)
        return s is not None and body in s.rot

    def position(self, body: str, t_s: float) -> np.ndarray:
        s = self.sky(t_s)
        if s is None:
            return super().position(body, t_s)
        if body not in s.pos:  # a moon / Pluto / Charon without its position: not drawn; kept at its parent
            return self.position(self.bodies[body].orbit_parent, t_s)
        return s.pos[body].copy()

    def body_rotation(self, body: str, t_s: float) -> np.ndarray:
        s = self.sky(t_s)
        if s is None:
            return super().body_rotation(body, t_s)
        return s.rot[body].copy() if body in s.rot else np.eye(3)  # a moon without rotation: no facing side shown

    def spin_rate_deg_day(self, body: str) -> float:
        p = self.source.provider
        if body in SATELLITES and p is not None:  # the published spin model's rate (pck00011 W1)
            return float(self.source.satellites.sky.bodies[body]["rotation"]["prime_meridian"][1])
        if body in PLUTO_SYSTEM and p is not None:  # rotation information only (pck00011 W1); never the orbit period
            return float(self.source.pluto.sky.bodies[body]["rotation"]["prime_meridian"][1])
        return super().spin_rate_deg_day(body) if p is None else float(p.models[body].spin_rate_deg_per_day())

    def guide_orbit(self, body: str, t_s: float) -> np.ndarray:
        """The body's path relative to its parent over one period around this instant, from the same ephemeris, each
        point at its own date; it passes exactly through the body. The window slides to stay in 1836..2100."""
        s = self.sky(t_s)
        if s is None:
            return super().guide_orbit(body, t_s)
        if body in SATELLITES:
            return self._moon_path(body, s)
        if body in PLUTO_SYSTEM:
            return self._moon_path(body, s, self.source.pluto.sky)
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


    def _moon_path(self, body: str, s: _Instant, sky=None) -> np.ndarray:
        """As ``guide_orbit`` from the satellite file (or plu060 for Pluto and Charon: Pluto's centre from the Sun,
        Charon from Pluto's centre); empty (no line) when a sample has no position: a gap is never bridged."""
        if body not in s.pos:
            return np.zeros((0, 3))
        sky = self.source.satellites.sky if sky is None else sky
        parent, et = self.bodies[body].orbit_parent, s.snap.et_tdb_s
        dt = self.bodies[body].orbit.period_s / GUIDE_N
        k0 = math.floor(et / dt) - GUIDE_N // 2
        k0 = max(math.ceil(RANGE_START_ET / dt), min(k0, math.ceil(RANGE_END_ET / dt) - 1 - GUIDE_N))
        ks = range(k0, k0 + GUIDE_N + 1)
        have = self._paths.get(body, {})
        need = [k for k in ks if k not in have]
        if need:
            got = {}
            for k in need:
                try:
                    off = sky.body_state(body, k * dt).offset_from_parent_km
                except Exception:  # noqa: BLE001
                    off = None
                got[k] = None if off is None else engine_world_m(off)
            have = {**{k: have[k] for k in ks if k in have}, **got}
            self._paths[body] = have
        if any(have[k] is None for k in ks):
            return np.zeros((0, 3))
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


def status_lines(source: SkySource, state: str, start_year: int, labels: dict, undated: list[str],
                 moons: list[str] = ()) -> list[str]:
    """State, files, periods and bodies for the page and tools/sky_kernel_status.py. ``moons``: labels of the moons
    drawn now (satellite switch on)."""
    out = [f"실제 날짜 하늘: {STATE_KO[state]}"]
    if source.status is not None:
        out += file_lines(source.status)
    out += ["", "게임이 지원하는 날짜: 1836-01-01 ~ 2100-12-31 (TDB). 밖의 날짜는 추정하지 않고 모식 궤도로 바꿉니다."]
    if 1836 <= start_year <= 2100:
        last = last_week_on_or_before(start_year, 2100, 12, 31.0)
        out.append(f"이 게임({start_year}년 시작): 0주 ~ {last}주(HUD {hud_date(start_year, last).label}, "
                   f"실제 {hud_date(start_year, last).sky_date})까지 가능 · 시험 기준")
    have = [labels.get(k, k) for k in BODIES] + list(moons)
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
    """(longitude east, geodetic latitude) where the sun is overhead, degrees. A moon needs its rotation and position
    (``moon_has_rotation``); the sun direction is geometric (no light time), as for the planets."""
    if body in inst.ext:
        st = inst.ext[body]
        return sub_point_lon_lat(st.icrf_to_body, inst.snap.bodies["sun"].position_km - st.position_km)
    b = inst.snap.bodies[body]
    return sub_point_lon_lat(b.icrf_to_body, b.sun_direction)


def moon_has_rotation(inst: _Instant, body: str) -> bool:
    st = inst.ext.get(body)
    return st is not None and st.position_km is not None and st.icrf_to_body is not None


def moon_lines(inst: _Instant, body: str) -> list[str]:
    """Where a drawn moon's position and rotation come from, in short Korean lines (one instant)."""
    st = inst.ext[body]
    out = [f"위치 출처: {st.relative_source} + {st.anchor_source} · {EVIDENCE_KO[st.position_evidence]}"]
    if st.ephemerides_mixed:
        out.append(f"상대 궤도는 {st.relative_ephemeris} 기준으로 만든 해, 기준점은 DE440(섞어 씀 · 행성 대비 위치는 같음)")
    if st.icrf_to_body is not None:
        out.append(f"자전 출처: {st.rotation_source} · {EVIDENCE_KO[st.rotation_evidence]}")
    else:
        out.append(f"자전: 표시 안 함 · {REASON_KO.get(st.rotation_reason, st.rotation_reason)}")
    return out


PLUTO_LIMITS_KO = (
    "명왕성계: 9 = 계 질량중심(DE440), 999 = 명왕성 본체, 901 = 카론 본체. 본체 위치 = 9 + (본체 wrt 9, plu060)",
    "카론-명왕성 상대 위치 = (901 wrt 9) - (999 wrt 9) · 기하학적 위치, 광행 시간 보정 없음, ICRF, TDB",
    "자전: pck00011 IAU 근사 모델(극 방향·자전 위상 모두 근사, 자전 위상 오차 공개값 없음), 절대 위상 주장 안 함",
    "plu060 자체의 극·자전 상수(133.0073°, -6.2449°, 56.36253°/일)는 pck00011(132.993°, -6.163°, 56.3625225°/일)과 "
    "조금 다름: 게임은 pck00011을 씀",
    "반지름은 물리값(1188.3 km, 606.0 km), 개요 화면의 크기는 압축한 표시값 · 빛은 태양만(명왕성·카론 서로의 그림자 없음)",
    "궤도선 길이에만 쓰는 공전 주기(명왕성 90,560일, 카론 6.3872일)는 별도 정보이며 위치·자전에 쓰지 않음",
)


BACKWARD_KO = "과거 방향 역산(궤도 해의 관측 구간 {start} 이전 · 관측으로 확인되지 않은 시기)"


def position_evidence_ko(word: str, spans, day: str) -> str:
    """The evidence word in Korean. P1 R2: the catalogue calls both ends outside the fitted span "predicted"; a date
    BEFORE the first fitted/observed span is a backward integration, not a forecast "after the orbit solution"."""
    if word == "predicted" and spans:
        start = min((s["from"] for s in spans if s["evidence"] in ("observed", "fitted_unsplit")), default=None)
        if start is not None and day < start:
            return BACKWARD_KO.format(start=start)
    return EVIDENCE_KO[word]


def pluto_lines(inst: _Instant, body: str, sky=None) -> list[str]:
    """Where Pluto's or Charon's position and rotation come from, with the three points 9 / 999 / 901 kept apart.
    ``sky``: the plu060 ExtendedSky (its catalogue spans tell a backward date from a forecast)."""
    st = inst.ext[body]
    spans = sky.bodies[body]["orbit"]["spans"] if sky is not None and body in getattr(sky, "bodies", {}) else None
    word = position_evidence_ko(st.position_evidence, spans, st.day_tdb)
    out = [f"위치 출처: {st.relative_source} + {st.anchor_source} · {word}"]
    if st.offset_from_center_km is not None:  # P1 R2: no position = no distance line (never a crash)
        out.append(f"계 질량중심(9)에서 {float(np.linalg.norm(st.offset_from_center_km)):,.1f} km")
    if body == "charon" and st.offset_from_parent_km is not None:
        out.append(f"명왕성 본체(999)에서 {float(np.linalg.norm(st.offset_from_parent_km)):,.1f} km")
    if st.icrf_to_body is not None:
        out.append(f"자전 출처: {st.rotation_source} · {EVIDENCE_KO[st.rotation_evidence]} · 자전 위상 오차 공개값 없음")
    else:
        out.append(f"자전: 표시 안 함 · {PLU_REASON_KO.get(st.rotation_reason, st.rotation_reason)}")
    return out


ECLIPTIC_POLE_ICRF = np.array([0.0, -0.3977771559319137, 0.9174820620691818])  # J2000 obliquity 23.4392911°


def pole_note(inst: _Instant, body: str, rate_deg_day: float) -> str:
    """How the spin of the drawn rotation (about its IAU pole) sits against the ecliptic north pole."""
    pole = inst.ext[body].icrf_to_body[2] * (1.0 if rate_deg_day >= 0 else -1.0)  # the right-hand spin axis
    ang = math.degrees(math.acos(max(-1.0, min(1.0, float(pole @ ECLIPTIC_POLE_ICRF)))))
    return f"자전축(오른손 방향)이 황도 북극에서 {ang:.1f}° · 황도 기준 {'역행' if ang > 90.0 else '순행'}"


def pluto_file_lines(plu: PlutoSource) -> list[str]:
    """State of the switch and of plu060 once the switch is on. Off (the default) adds nothing, so the page of the
    10 / 29 bodies stays byte for byte as before (the installer acceptance hashes that text)."""
    if plu.state == SAT_OFF:
        return []
    out = [f"명왕성·카론 실제 위치(시험): {plu.reason()}"]
    if plu.sky is not None:
        for name in PLUTO_FILES:
            f = plu.sky.files.get(name)
            if f is not None or name == PLUTO_FILES[0]:
                out.append(f"  {name} — {FILE_KO.get(f.status, f.status) if f is not None else '확인하지 않음'}")
    return out


def satellite_file_lines(sat: SatelliteSource) -> list[str]:
    """State of the switch and of the five satellite kernels, for the page and tools/sky_kernel_status.py."""
    out = [f"위성 19개 실제 위치(시험): {sat.reason()}"]
    if sat.sky is not None:
        for name in SATELLITE_FILES:
            f = sat.sky.files.get(name)
            out.append(f"  {name} — {FILE_KO.get(f.status, f.status) if f is not None else '확인하지 않음'}")
    elif sat.state == SAT_OFF:
        out.append(f"  켜려면 {ENV_SATELLITES}=1, 공식 위성 커널 5개가 든 폴더를 {ENV_SATELLITE_DIR}로 지정(내려받지 않음)")
    return out


def local_solar_time_h(lon_deg: float, sub_lon_deg: float, spin_rate_deg_day: float) -> float:
    """Local true solar time in 24ths of the body's solar day (12 = sun on the meridian). It always runs forward: on a
    retrograde body (Venus) the sun moves west to east, so the sign of the longitude difference flips."""
    s = -1.0 if spin_rate_deg_day < 0 else 1.0
    return (12.0 + s * ((lon_deg - sub_lon_deg + 180.0) % 360.0 - 180.0) / 15.0) % 24.0


def hhmm(hours: float) -> str:
    m = int(hours * 60.0) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def center_note(inst: _Instant, body: str) -> str:
    if body not in inst.snap.bodies:  # a moon: its labels are moon_lines
        return ""
    b = inst.snap.bodies[body]
    if b.center_kind != CENTER_BARYCENTER:
        return ""
    lim = b.center_offset_bound_km
    return f"위치는 계 질량중심 근사(행성 중심과 표본 최대 {lim:g} km 차이)" if lim >= 1.0 else "위치는 계 질량중심 근사(차이 약 1 m 이하)"
