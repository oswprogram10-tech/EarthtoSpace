"""One frame's draw list in render coordinates (camera-relative float32), built from the navigator's space and
camera. Everything that needs float64 (positions, (eye - centre) / radius, site offsets) is done here on the
CPU; the GPU only sees small numbers."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .camera import Camera, perspective
from .lighting import exposure_for, irradiance
from .lod import LEGACY, LodSelector, projected_radius_px
from .nav import BODY, SITE, SYSTEM, BodySpace, Navigator, SiteSpace, SystemSpace, View

BODY_LOD_PX = (160.0, 700.0)  # projected radius thresholds: level 1 above 160 px, 2 above 700. TODO(balance)
SITE_LOD_PX = (500.0, 1400.0)  # projected patch half-size thresholds for the terrain mesh. TODO(balance)
SITE_DETAIL_ALT = 4.0  # site detail drawn below this many half-sizes of camera distance (BODY space). TODO(balance)


@dataclass
class BodyDraw:
    id: str
    style: str
    radius: float  # render units
    ro: tuple  # (eye - centre) / radius, float64 -> float32, render axes
    rot: np.ndarray  # 3x3 body-fixed -> render axes
    sun_dir: tuple  # render axes
    sun_intensity: float
    flattening: float
    color: tuple
    asset: str | None
    lod: int
    rings: object | None
    distance: float  # eye to centre, render units
    radius_px: float
    radius_m: float = 1.0  # physical radius (height textures are in metres)


@dataclass
class Marker:
    view: View
    label: str
    x: float  # pixels
    y: float
    on_screen: bool
    color: tuple = (0.55, 0.85, 1.0)
    radius_px: float = 9.0


@dataclass
class SiteDraw:
    id: str
    style: str
    asset: str | None
    rot: np.ndarray  # site ENU -> render axes
    offset: tuple  # site origin - eye, render units (float32)
    sun_enu: tuple  # sun direction in site ENU
    sun_render: tuple
    sun_intensity: float
    lod: int
    props: tuple
    body: str = ""  # host body: its sphere is cut away under the patch so the two never overlap


@dataclass
class RenderFrame:
    view: View  # the space drawn in
    level: str
    camera: Camera
    width: int
    height: int
    view_rot: np.ndarray
    proj: np.ndarray
    near: float
    far: float
    bodies: list[BodyDraw] = field(default_factory=list)
    markers: list[Marker] = field(default_factory=list)
    orbit_lines: list[np.ndarray] = field(default_factory=list)  # (N, 3) float32 render coords
    site: SiteDraw | None = None
    exposure: float = 1.0
    emissive_gain: float = 1.0
    ambient: float = 0.02
    sky: str = "space"  # "space" | "air"
    anim_s: float = 0.0
    legacy: str | None = None  # focused body with no drawable asset: show the existing renderer instead

    def pick(self, x: float, y: float) -> View | None:
        best, best_d = None, None
        for m in self.markers:
            d = math.hypot(m.x - x, m.y - y)
            if d <= max(14.0, m.radius_px + 6.0) and (best_d is None or d < best_d):
                best, best_d = m.view, d
        return best


@dataclass
class LodState:
    bodies: dict = field(default_factory=dict)  # body id -> LodSelector
    site: LodSelector = field(default_factory=lambda: LodSelector(SITE_LOD_PX))
    site_detail: LodSelector = field(default_factory=lambda: LodSelector((1.0 / SITE_DETAIL_ALT,), hysteresis=0.2))

    def body(self, bid: str) -> LodSelector:
        if bid not in self.bodies:
            self.bodies[bid] = LodSelector(BODY_LOD_PX)
        return self.bodies[bid]


def _space_rot(space) -> np.ndarray:
    """3x3 world axes -> space axes."""
    if isinstance(space, SiteSpace):
        return space.basis.T
    return np.eye(3)


def _to_ndc_px(cam: Camera, p, w: int, h: int) -> tuple[float, float, bool] | None:
    pr = cam.project(p, w / h)
    if pr is None:
        return None
    x, y, _ = pr
    return (x * 0.5 + 0.5) * w, (0.5 - y * 0.5) * h, abs(x) <= 1.0 and abs(y) <= 1.0


def _edge_clamp(cam: Camera, p, w: int, h: int) -> tuple[float, float]:
    """Screen-edge position pointing toward a point off screen or behind the camera."""
    r, u, f = cam.basis()
    v = np.asarray(p, np.float64) - cam.eye64
    x, y = float(np.dot(v, r)), float(np.dot(v, u))
    if abs(x) + abs(y) < 1e-12:
        x = 1.0
    k = min((w * 0.5 - 28) / max(abs(x), 1e-12), (h * 0.5 - 28) / max(abs(y), 1e-12))
    return w * 0.5 + x * k, h * 0.5 - y * k


def build_frame(nav: Navigator, view: View, cam: Camera, t_s: float, w: int, h: int, lod: LodState, assets,
                anim_s: float = 0.0, labels: dict | None = None) -> RenderFrame:
    sc = nav.scene
    labels = labels or {}
    space = nav.space(view, t_s)
    srot = _space_rot(space)
    eye = cam.eye64
    star_w = sc.position(sc.star, t_s)
    focus_body = nav.body_of(view) if view.level != SYSTEM else sc.star

    # near/far from the nearest surface (log depth in the shaders keeps the whole range)
    near, far = 1e-3, 1e3
    fr = RenderFrame(view, view.level, cam, w, h, cam.view_rotation(), np.eye(4, dtype=np.float32), near, far,
                     anim_s=anim_s)

    def body_center(bid: str) -> tuple[np.ndarray, float]:
        if isinstance(space, SystemSpace):
            return space.body_point(bid), space.body_radius(bid)
        return space.point(sc.position(bid, t_s)), sc.bodies[bid].radius_m

    min_gap = None
    focus_si = irradiance(star_w, sc.position(focus_body, t_s)) / 1361.0 if focus_body != sc.star else 1.0
    for bid, b in sc.bodies.items():
        c, r = body_center(bid)
        if isinstance(space, SystemSpace) and b.kind == "satellite" and view.level == SYSTEM:
            continue  # the overview shows the star and planets; satellites are reached from their planet
        d = float(np.linalg.norm(eye - c))
        gap = d - r * (1.0 + (b.rings.outer if b.rings is not None else 0.0) * 0.0)
        min_gap = gap if min_gap is None else min(min_gap, gap)
        rpx = projected_radius_px(r, d, cam.fov_deg, h)
        sel = lod.body(bid)
        wanted = sel.update(rpx)
        level = wanted
        if b.asset is not None:
            level = assets.levels(b.asset).resolve(wanted)
            if level == LEGACY and bid == focus_body and view.level == BODY:
                fr.legacy = bid
        elif b.surface not in ("star", "banded", "flat"):
            level = LEGACY
        sun_w = star_w - sc.position(bid, t_s)
        sdir = sun_w / max(np.linalg.norm(sun_w), 1.0) if b.kind != "star" else np.array([0.0, 1.0, 0.0])
        si = irradiance(star_w, sc.position(bid, t_s)) / 1361.0 if b.kind != "star" else 1.0
        fr.bodies.append(BodyDraw(
            bid, b.surface, float(r), tuple(((eye - c) / r).astype(np.float32)), (srot @ sc.body_rotation(bid, t_s)).astype(np.float32),
            tuple((srot @ sdir).astype(np.float32)), float(si), b.flattening, b.color, b.asset, level, b.rings, d, rpx, b.radius_m))
    fr.bodies.sort(key=lambda bd: -bd.distance)

    # depth range
    gap = max(min_gap if min_gap is not None else 1.0, 1e-6)
    fr.near = max(gap * 0.05, (0.05 if view.level == SITE else 1e-6))
    fr.far = max(fr.near * 10.0, max((bd.distance + bd.radius * 3.0) for bd in fr.bodies) * 2.0)

    # site detail (terrain / coast): on a SITE view, or in BODY space near a site during a hop
    site_id = view.focus if view.level == SITE else None
    if view.level == BODY:
        for hop_view in ((nav.hop.src, nav.hop.dst) if nav.hop is not None else ()):
            if hop_view.level == SITE:
                s = sc.sites[hop_view.focus]
                sp = SiteSpace(sc, s.id, t_s)
                alt = float(np.linalg.norm(eye - space.point(sp.origin))) / s.half_size_m
                if lod.site_detail.update(1.0 / max(alt, 1e-9)) >= 1:
                    site_id = s.id
    if site_id is not None:
        s = sc.sites[site_id]
        sp = SiteSpace(sc, site_id, t_s)
        rot = (srot @ sp.basis).astype(np.float32)
        off = (space.point(sp.origin) - eye) if not isinstance(space, SiteSpace) else (-eye)
        dist = float(np.linalg.norm(off))
        patch_px = projected_radius_px(s.half_size_m, max(dist, s.half_size_m * 1.01), cam.fov_deg, h)
        lv = lod.site.update(patch_px)
        if s.asset is not None:
            lv = assets.levels(s.asset).resolve(lv)
        sun_w = star_w - sp.origin
        sun_w /= np.linalg.norm(sun_w)
        if lv != LEGACY:
            fr.site = SiteDraw(site_id, s.style, s.asset, rot, tuple(off.astype(np.float32)),
                               tuple((sp.basis.T @ sun_w).astype(np.float32)), tuple((srot @ sun_w).astype(np.float32)),
                               irradiance(star_w, sp.origin) / 1361.0, lv, s.props, s.body)
        elif view.level == SITE:
            fr.legacy = site_id
        fr.near = max(0.05, min(fr.near, max(1e-3, (dist - s.half_size_m * 0.5)) * 0.02))
        fr.sky = "air" if s.style == "coast" else "space"

    fr.proj = perspective(cam.fov_deg, w / h, fr.near, fr.far)
    fr.exposure = exposure_for(focus_si)
    # fill light scales with the local sunlight, so auto-exposure never lifts night sides to day level
    fr.ambient = (0.03 if view.level == SITE else 0.012) * focus_si  # TODO(balance): presentation

    # orbit guides (overview only): display-space circles
    if view.level == SYSTEM and isinstance(space, SystemSpace):
        for bid in sc.children(sc.star):
            o = sc.bodies[bid].orbit
            pts = []
            for k in range(129):
                ph = 2 * math.pi * k / 128
                v = np.array([o.a_m * math.cos(ph), 0.0, -o.a_m * math.sin(ph)])
                pts.append(space.mapping.point(v) - eye)
            fr.orbit_lines.append(np.asarray(pts, np.float32))

    # markers: what can be opened from the current (logical) view
    if not nav.busy():
        cur = nav.current
        for tv in nav.targets(cur):
            if tv.level == BODY:
                c, r = body_center(tv.focus)
                lbl = labels.get(tv.focus, sc.bodies[tv.focus].label)
                pr = _to_ndc_px(cam, c, w, h)
                if pr is not None and pr[2]:
                    rpx = projected_radius_px(r, float(np.linalg.norm(eye - c)), cam.fov_deg, h)
                    fr.markers.append(Marker(tv, lbl, pr[0], pr[1], True, radius_px=max(9.0, min(rpx, 60.0))))
                else:
                    x, y = _edge_clamp(cam, c, w, h)
                    fr.markers.append(Marker(tv, lbl + " ▸", x, y, False))
            else:
                s = sc.sites[tv.focus]
                sp = SiteSpace(sc, s.id, t_s)
                p = space.point(sp.origin)
                bc, _ = body_center(s.body)
                normal = (p - bc) / max(np.linalg.norm(p - bc), 1e-9)
                facing = float(np.dot(normal, eye - p)) > 0.0
                pr = _to_ndc_px(cam, p, w, h)
                if facing and pr is not None and pr[2]:
                    fr.markers.append(Marker(tv, labels.get(s.id, s.label), pr[0], pr[1], True, (1.0, 0.78, 0.35)))
                else:
                    x, y = _edge_clamp(cam, p, w, h)
                    fr.markers.append(Marker(tv, labels.get(s.id, s.label) + " (뒤쪽)", x, y, False, (1.0, 0.78, 0.35)))
    return fr
