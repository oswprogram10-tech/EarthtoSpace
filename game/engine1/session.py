"""One explore session: adapter scene + navigator + assets + LOD state. Shared by the Qt page, the tools and the
tests (no Qt import here)."""

from __future__ import annotations

import dataclasses
import math
import os

from .adapters import dated_sky as D
from .adapters import earthtospace as A
from .frame import LodState, RenderFrame, build_frame
from .nav import BODY, SITE, SYSTEM, Navigator, View

HOUR_RANGE = 183 * 24  # preview slider: +-183 days around the game's week (a lunar pole season). TODO(balance)


def _model_source(env=None):
    """body_models.ModelSource, or None (default: the switches are off). Never raises. With the hook's switch off
    (ETS_M5D_BODY_RENDER, see adapters/body_models.py) neither the hook nor the asset registry is imported."""
    if (os.environ if env is None else env).get("ETS_M5D_BODY_RENDER", "") != "1":
        return None
    try:
        from .adapters.body_models import ModelSource

        return ModelSource.from_env(env)
    except Exception:  # noqa: BLE001 - optional art must never stop the explore page
        return None


class ExploreSession:
    """``source``: the dated sky (adapters/dated_sky.load_source()); None or a source without kernels, or an unknown
    ``start_year``, shows the presentation circles. ``week`` is the game's; ``hour`` is preview only."""

    def __init__(self, snapshot=None, week: int = 0, hour: float = 0.0, spec: dict | None = None, source=None,
                 start_year: int = 0, models_env=None):
        self.spec = spec or A.load_spec()
        self.snapshot = snapshot
        self.labels = dict(self.spec["labels_ko"])
        self.labels.update(A.site_labels(snapshot, self.spec))
        self.source = source if source is not None else D.SkySource(None, "날짜별 하늘 자료를 연결하지 않음")
        self.scene = A.build_scene(self.spec, A.site_props(snapshot, self.spec), source=self.source,
                                   start_year=start_year or int(getattr(snapshot, "start_year", 0) or 0))
        for k, b in self.scene.bodies.items():  # moons added by the satellite switch (default off) carry their names
            self.labels.setdefault(k, b.label)
        self.nav = Navigator(self.scene)
        self.assets = A.make_assets(self.scene)
        self.lod = LodState()
        self.week = int(week)
        self.hour = float(hour)
        self.show_spin = False  # pole axis, prime meridian and spin arrow on the body in view
        self.models = _model_source(models_env)  # registered body models: None unless both switches are on

    def refresh(self, snapshot=None, week: int | None = None, start_year: int | None = None) -> None:
        """New game snapshot (labels, site structures), week and start year; keeps the navigation, cameras and asset
        cache."""
        if week is not None:
            self.week = int(week)
        if start_year:
            self.scene.set_start_year(start_year)
        if snapshot is not None:
            self.snapshot = snapshot
            self.labels.update(A.site_labels(snapshot, self.spec))
            props = A.site_props(snapshot, self.spec)
            for k, s in list(self.scene.sites.items()):
                self.scene.sites[k] = dataclasses.replace(s, props=tuple(props.get(k, ())))
        self.leave_hidden()

    def leave_hidden(self) -> bool:
        """When the path goes through a body the scene no longer places at ``t_s`` (a moon whose file or date is gone),
        go back at once to the view before it; nothing is drawn at an invented place. True when it stepped back."""
        t = self.t_s
        for i, v in enumerate(self.nav.stack):
            if v.level == BODY and not self.scene.drawn(v.focus, t):
                self.nav.hop, self.nav._queue = None, []
                del self.nav.stack[i:]
                return True
        return False

    def reset_path(self, views=()) -> None:
        """Start again from the overview (then open ``views`` at once); stored cameras are kept."""
        self.nav.hop, self.nav._queue = None, []
        del self.nav.stack[1:]
        for v in views:
            if self.nav.open(v, 0.0, self.t_s):
                self.nav.finish(self.t_s)

    def sun_elevation_deg(self, site_id: str) -> float:
        sc = self.scene
        o, b = sc.site_frame(site_id, self.t_s)
        d = sc.position(sc.star, self.t_s) - o
        return math.degrees(math.asin(float(b[:, 1] @ d) / float((d @ d) ** 0.5)))

    # ------------------------------------------------------------------ dates (display only)
    @property
    def start_year(self) -> int:
        return self.scene.start_year

    @property
    def dated(self) -> bool:
        return self.scene.dated(self.t_s)

    @property
    def sky_state(self) -> str:
        """DATED, or why the schematic is shown: NO_DATA, NO_START_YEAR, OUT_OF_RANGE."""
        return self.scene.sky_state(self.t_s)

    def clamp_hour(self, hour: float) -> float:
        """The preview hour kept inside the slider range and, for a dated game week, inside 1836..2100."""
        h = min(float(HOUR_RANGE), max(-float(HOUR_RANGE), float(hour)))
        t0 = A.scene_time(self.week, 0.0, self.spec)
        if not self.scene.dated(t0):
            return h
        lo, hi = self.scene.t_range()
        return min((hi - t0) / 3600.0, max((lo - t0) / 3600.0, h))

    def set_hour(self, hour: float) -> float:
        self.hour = self.clamp_hour(hour)
        self.leave_hidden()
        return self.hour

    def date_line(self) -> str:
        """What date the picture shows, and how far the game's 52-week label is from it."""
        why = self.scene.fallback_reason(self.t_s)
        hud = D.hud_date(self.start_year, self.week) if self.start_year > 0 else None
        if why:
            return ("도식: 원 궤도 배치이며 실제 날짜의 하늘이 아님 · " + why
                    + (f" · 게임 {hud.label}" if hud is not None else ""))
        off = round(hud.ahead_days)
        gap = "HUD와 실제 날짜 같음" if off == 0 else f"HUD가 실제 날짜보다 {abs(off)}일 {'앞섬' if off > 0 else '뒤짐'}"
        iso = self.scene.sky(self.t_s).snap.iso_tdb
        text = f"하늘 {iso[:10]} {iso[11:16]} TDB · 게임 {hud.label} · {gap}"
        if self.hour:
            text += f" · 미리보기 {self.hour / 24.0:+.2f}일(표시만)"
        return text + " · 시험 기준"

    def facts(self) -> list[str]:
        """Short facts of the current view, all from the one snapshot of ``t_s`` (empty for the schematic)."""
        t, sc, v = self.t_s, self.scene, self.nav.current
        inst = sc.sky(t)
        if inst is None:
            return []
        if v.level == SYSTEM:
            return [f"날짜 위치 없는 천체 {len(self.unsupported())}개는 그리지 않음(날짜 정보 참고)"]
        body = sc.sites[v.focus].body if v.level == SITE else v.focus
        rate = sc.spin_rate_deg_day(body)
        if body in D.PLUTO_SYSTEM and not sc.drawn(body, t):  # P1 R2: no place now (the view steps back at once)
            return [f"{sc.bodies[body].label}: 그리지 않음 · {sc.moon_reason(body, t) or '위치 없음'}"]
        if body in D.PLUTO_SYSTEM and body in inst.ext:  # Pluto / Charon (their own switch): plu060 + pck00011
            if not D.moon_has_rotation(inst, body):
                return D.pluto_lines(inst, body, sc.source.pluto.sky)
            lon, lat = D.subsolar(inst, body)
            return ([f"자전 {360.0 / abs(rate):,.3f}일 · {D.pole_note(inst, body, rate)}",
                     f"태양 직하점 {abs(lat):.1f}°{'N' if lat >= 0 else 'S'} {abs(lon):.1f}°{'E' if lon >= 0 else 'W'}"
                     " (IAU 근사 자전 · 위상 오차 공개값 없음)"]
                    + D.pluto_lines(inst, body, sc.source.pluto.sky) + self._hidden_moons_line(body))
        if body in inst.ext:  # a moon (satellite switch on): its own sources; no facing side without its rotation
            if not D.moon_has_rotation(inst, body):
                return D.moon_lines(inst, body)
            lon, lat = D.subsolar(inst, body)
            return ([f"자전 {360.0 / abs(rate):,.3f}일 {'역방향' if rate < 0 else '정방향'}",
                     f"태양 직하점 {abs(lat):.1f}°{'N' if lat >= 0 else 'S'} {abs(lon):.1f}°{'E' if lon >= 0 else 'W'}",
                     f"경도 0° 현지 태양시 {D.hhmm(D.local_solar_time_h(0.0, lon, rate))}(기하학적, 광행 시간 보정 없음)"]
                    + D.moon_lines(inst, body))
        lon, lat = D.subsolar(inst, body) if body != sc.star else (0.0, 0.0)
        out = []
        if v.level == SITE:
            s = sc.sites[v.focus]
            o, basis = sc.site_frame(v.focus, t)
            d = basis.T @ (sc.position(sc.star, t) - o)
            out.append(f"현지 태양시 {D.hhmm(D.local_solar_time_h(s.lon_deg, lon, rate))}"
                       + ("(극점 부근: 방위로 보세요)" if abs(s.lat_deg) > 85.0 else ""))
            out.append(f"태양 방위 {math.degrees(math.atan2(d[0], d[2])) % 360.0:.0f}°")
            return out
        if body == sc.star:
            return out
        if rate:
            out.append(f"자전 {360.0 / abs(rate):,.2f}일 {'역방향' if rate < 0 else '정방향'}")
        out.append(f"태양 직하점 {abs(lat):.1f}°{'N' if lat >= 0 else 'S'} {abs(lon):.1f}°{'E' if lon >= 0 else 'W'}")
        if body == "moon":
            p = D.moon_phase(inst)
            out.append(f"지구에서 본 위상 {p['name']} {p['lit_fraction'] * 100:.0f}%")
        if sc.bodies[body].rings is not None:
            out.append(f"고리 면 위 태양 고도 {lat:+.1f}°")
        note = D.center_note(inst, body)
        return out + ([note] if note else []) + self._hidden_moons_line(body)

    def _hidden_moons_line(self, planet: str) -> list[str]:
        """In a planet's view: which of its moons are not drawn now and why (satellite switch on only)."""
        sc, t = self.scene, self.t_s
        why: dict[str, list[str]] = {}
        for k in _extra_bodies(sc):
            if sc.bodies[k].orbit_parent == planet and not sc.drawn(k, t):
                why.setdefault(sc.moon_reason(k, t), []).append(sc.bodies[k].label)
        return [f"위성 {len(v)}개 그리지 않음({', '.join(v)}) · {r}" for r, v in why.items()]

    def drawn_moons(self) -> list[str]:
        """Labels of the moons drawn at ``t_s`` (only with the satellite switch on), then Pluto and Charon when drawn
        (only with the Pluto-system switch on)."""
        sc = self.scene
        return [sc.bodies[k].label for k in _extra_bodies(sc) if sc.drawn(k, self.t_s)]

    def unsupported(self) -> list[str]:
        shown = set(self.drawn_moons())
        return [n for k, v in self.spec.get("no_dated_position", {}).items() if not k.startswith("_") for n in v
                if n not in shown]

    def pluto_switch_on(self) -> bool:
        """The Pluto-system switch is on (its page block and its date-dependent lines are shown)."""
        src = getattr(self.scene, "source", None)
        return src is not None and getattr(src, "pluto", None) is not None and src.pluto.state != D.SAT_OFF

    def sky_report(self) -> str:
        """The full list behind the "날짜 정보" button: source, approximations, what has no dated position."""
        why = self.scene.fallback_reason(self.t_s)
        state = self.scene.sky_state(self.t_s)
        lines = [self.date_line(), "",
                 *D.status_lines(self.scene.source, state, self.start_year, self.labels, self.unsupported(),
                                 self.drawn_moons()), ""]
        lines += [*D.satellite_file_lines(self.scene.source.satellites), *self._moon_report(), ""]
        if self.scene.source.pluto.state != D.SAT_OFF:  # off (default): the page text stays byte for byte as before
            lines += [*D.pluto_file_lines(self.scene.source.pluto), *self._moon_report(pluto=True)]
            if getattr(self.scene, "pluto_system", list)():
                lines += [f"  {x}" for x in D.PLUTO_LIMITS_KO]
            lines.append("")
        if why:
            lines.append("지금은 기존 도식입니다. 행성 배치·자전·햇빛·달 위상은 실제 날짜와 관계없습니다.")
            if state == D.NO_DATA:
                lines.append("실제 날짜로 보려면 검증된 JPL/NAIF 파일 4개가 든 폴더를 EARTHTOSPACE_SKY_KERNEL_DIR로 지정하고 "
                             "게임을 다시 시작하세요. 게임은 이 파일을 포함하거나 내려받지 않습니다.")
            lines.append("")
        else:
            lines += ["위치: JPL DE440(기하학적 위치, 광행 시간 보정 없음) · 자전: NAIF pck00011, 달은 DE440 달 프레임",
                      "시각: 시작 연도 1월 1일 00:00 TDB + 게임 주×604800초 (시험 기준, 확정 규칙 아님)",
                      "지구 자전은 ΔT 예측에 따라 2100년 무렵 0.5° 정도 어긋날 수 있음", ""]
            for k in self.scene.bodies:
                n = D.center_note(self.scene.sky(self.t_s), k)
                if n:
                    lines.append(f"{self.labels.get(k, k)}: {n}")
            lines += ["", "그리지 않는 것: 일식·월식 그림자"]
        lines.append("날짜 위치가 없어 표시하지 않는 천체:")
        shown = set(self.drawn_moons())
        lines += [f"  {k}: {', '.join(n for n in v if n not in shown)}"
                  for k, v in self.spec.get("no_dated_position", {}).items()
                  if not k.startswith("_") and any(n not in shown for n in v)]
        lines += ["", "태양계 개요의 거리와 크기는 보기 좋게 압축한 표시값입니다. 천체 화면은 실제 반지름과 거리를 씁니다.",
                  "이 화면은 표시 전용이며 경제·52주 달력·저장 파일을 바꾸지 않습니다."]
        return "\n".join(lines)

    def _moon_report(self, pluto: bool = False) -> list[str]:
        """One line per moon of the scene (or per Pluto-system body with ``pluto``): drawn with its source, or why not
        (only with its switch on)."""
        sc, t = self.scene, self.t_s
        moons = getattr(sc, "pluto_system" if pluto else "moons", list)()
        inst = sc.sky(t) if moons else None
        out = []
        for k in moons:
            why = sc.moon_reason(k, t)
            if why:
                out.append(f"  {sc.bodies[k].label}: 그리지 않음 · {why}")
            else:
                lines = D.pluto_lines(inst, k, sc.source.pluto.sky) if pluto else D.moon_lines(inst, k)
                out.append(f"  {sc.bodies[k].label}: " + " · ".join(lines))
        return out

    def face_parent(self) -> bool:
        """Turn the camera of a satellite view to look from its parent (the phase as seen from there)."""
        v = self.nav.current
        b = self.scene.bodies.get(v.focus) if v.level == BODY else None
        if self.nav.busy() or b is None or b.kind != "satellite":
            return False
        t = self.t_s
        d = self.scene.position(b.orbit_parent, t) - self.scene.position(b.id, t)
        st = self.nav.orbit(v, t)
        self.nav.set_orbit(dataclasses.replace(st, yaw_deg=math.degrees(math.atan2(d[0], d[2])),
                                               pitch_deg=math.degrees(math.asin(d[1] / float((d @ d) ** 0.5)))), t)
        return True

    def label(self, view) -> str:
        if view.level == SYSTEM:
            return "태양계"
        if view.level == SITE and view.focus not in self.labels:
            return self.scene.sites[view.focus].label
        return self.labels.get(view.focus, view.focus)

    @property
    def t_s(self) -> float:
        return A.scene_time(self.week, self.hour, self.spec)

    @property
    def halfs(self) -> dict:
        return {k: s.half_size_m for k, s in self.scene.sites.items()}

    @property
    def radii(self) -> dict:
        return {k: self.scene.bodies[s.body].radius_m for k, s in self.scene.sites.items()}

    def frame(self, now: float, w: int, h: int, anim_s: float = 0.0) -> RenderFrame:
        t = self.t_s  # one instant for the camera, every body, the light and the paths of this frame
        view, cam = self.nav.active(now, t)
        return build_frame(self.nav, view, cam, t, w, h, self.lod, self.assets, anim_s, self.labels, self.show_spin,
                           models=self.models)

    def open(self, level: str, focus: str, now: float) -> bool:
        return self.nav.open(View(level, focus), now, self.t_s)

    def back(self, now: float) -> bool:
        return self.nav.back(now, self.t_s)

    def breadcrumb(self) -> list[str]:
        return [self.label(v) for v in self.nav.stack]


def _extra_bodies(scene) -> list[str]:
    """The bodies a switch adds to the dated scene (19 moons, then Pluto and Charon), in that order."""
    return [*getattr(scene, "moons", list)(), *getattr(scene, "pluto_system", list)()]


__all__ = ["ExploreSession", "SYSTEM", "BODY", "SITE", "View"]
