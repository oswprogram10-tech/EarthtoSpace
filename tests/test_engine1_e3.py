"""Engine 1.0 foundation (R1, step 3): Saturn ring occlusion and sun-direction shadows; Tongyeong sea motion and
coastline. Pixels from the GL renderer (EGL) are checked against an independent CPU ray geometry; skips (does
not pass) where no EGL context exists."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from game.engine1.camera import OrbitState
from game.engine1.nav import BODY, SITE, View
from game.engine1.session import ExploreSession

W, H = 400, 240


@pytest.fixture(scope="module")
def gl():
    moderngl = pytest.importorskip("moderngl")
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: GL path NOT checked here")
    from game.engine1.render import EngineRenderer

    ses = ExploreSession(week=0)
    r = EngineRenderer(ctx, ses.assets, site_radius_m=lambda s: ses.radii[s])
    r.set_site_sizes(ses.halfs)
    yield ctx, r, ses
    r.release()
    ctx.release()


def _goto(ses, *views):
    ses.nav.stack = ses.nav.stack[:1]
    ses.nav.hop = None
    for v in views:
        assert ses.nav.open(View(*v), 0.0, ses.t_s), v
        ses.nav.finish(ses.t_s)


def _render(gl, ses, fr):
    from game.engine1.render import render_offscreen

    ctx, r, _ = gl
    img = render_offscreen(fr, ses.assets, ses.halfs, ses.radii, ctx=ctx, renderer=r)
    lit, emis = r.read_targets()
    return img, lit


# ---------------------------------------------------------------- CPU mirror of the body/ring geometry
def _rays(fr):
    cam = fr.camera
    r, u, f = cam.basis()
    t = math.tan(math.radians(cam.fov_deg) * 0.5)
    xs = (np.arange(W) + 0.5) / W * 2.0 - 1.0
    ys = 1.0 - (np.arange(H) + 0.5) / H * 2.0
    X, Y = np.meshgrid(xs, ys)
    d = f[None, None, :] + r[None, None, :] * (X * t * W / H)[..., None] + u[None, None, :] * (Y * t)[..., None]
    return d / np.linalg.norm(d, axis=-1, keepdims=True)


def _hit(ro, rd, q):
    o = ro * np.array([1.0, q, 1.0])
    d = rd * np.array([1.0, q, 1.0])
    a = (d * d).sum(-1)
    b = (o * d).sum(-1)
    c = (o * o).sum(-1) - 1.0
    disc = b * b - a * c
    s = np.sqrt(np.maximum(disc, 0.0))
    t0, t1 = (-b - s) / a, (-b + s) / a
    t = np.where(t0 > 0, t0, np.where(t1 > 0, t1, -1.0))
    return np.where(disc >= 0, t, -1.0)


def _density(rg, rr):
    v = (rr - rg.inner) / (rg.outer - rg.inner)
    d = np.clip(0.78 + 0.07 * np.cos(160 * v) + 0.1 * np.cos(61 * v) - 0.27 * (v >= 0.72), 0, 1)
    d = np.where((v > rg.gaps[0][0]) & (v < rg.gaps[0][1]), 0.05, d)
    return np.where((rr < rg.inner) | (rr > rg.outer) | (v < rg.inner_clear_v), 0.0, d)


def _geometry(fr, bd):
    rot = np.asarray(bd.rot, np.float64)
    rd = _rays(fr) @ rot  # body-fixed (rot^T applied row-wise)
    ro = rot.T @ np.asarray(bd.ro, np.float64)
    sun = rot.T @ np.asarray(bd.sun_dir, np.float64)
    sun /= np.linalg.norm(sun)
    q = 1.0 / (1.0 - bd.flattening)
    tP = _hit(np.broadcast_to(ro, rd.shape), rd, q)
    tR = np.where(np.abs(rd[..., 1]) > 1e-7, -ro[1] / np.where(np.abs(rd[..., 1]) > 1e-7, rd[..., 1], 1.0), -1.0)
    pr = ro + rd * tR[..., None]
    dens = np.where(tR > 0, _density(bd.rings, np.hypot(pr[..., 0], pr[..., 2])), 0.0)
    p = ro + rd * np.maximum(tP, 0.0)[..., None]
    n = p * np.array([1.0, q * q, 1.0])
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    ts = -p[..., 1] / sun[1]
    pc = p + sun * ts[..., None]
    sdens = np.where((tP > 0) & (ts > 0), _density(bd.rings, np.hypot(pc[..., 0], pc[..., 2])), 0.0)
    shadow_on_planet = sdens > 0.2
    sh_ring = _hit(pr + sun * 1e-4, np.broadcast_to(sun, pr.shape), q) > 0
    return {"tP": tP, "tR": tR, "dens": dens, "ndl": (n * sun).sum(-1), "ring_shadow_on_planet": shadow_on_planet,
            "ring_shadow_density": sdens,
            "planet_shadow_on_ring": sh_ring & (dens > 0.2), "sun_b": sun}


def _saturn(ses, yaw_off: float, ring_elev: float):
    """Saturn seen from yaw ``yaw_off`` off the sun direction and ``ring_elev`` degrees above its ring plane."""
    _goto(ses, (BODY, "saturn"))
    sc, t = ses.scene, ses.t_s
    sun = sc.position(sc.star, t) - sc.position("saturn", t)
    sy = math.degrees(math.atan2(sun[0], sun[2]))
    st = ses.nav.orbit(ses.nav.current, t)
    best = None
    for pitch in np.arange(-80.0, 80.5, 0.5):
        ses.nav.set_orbit(OrbitState(sy + yaw_off, float(pitch), st.distance, st.fov_deg), t)
        fr = ses.frame(0.0, W, H)
        bd = next(b for b in fr.bodies if b.id == "saturn")
        ro = np.asarray(bd.rot, np.float64).T @ np.asarray(bd.ro, np.float64)
        e = math.degrees(math.asin(ro[1] / np.linalg.norm(ro)))
        if best is None or abs(e - ring_elev) < best[0]:
            best = (abs(e - ring_elev), fr, bd)
    return best[1], best[2]


def _with_rings(fr, bd, rings):
    fr2 = dataclasses.replace(fr, bodies=[dataclasses.replace(b, rings=rings) if b is bd else b for b in fr.bodies])
    return fr2, next(b for b in fr2.bodies if b.id == bd.id)


def test_ring_in_front_covers_the_planet_and_ring_behind_is_hidden(gl):
    _, r, ses = gl
    fr, bd = _saturn(ses, 40.0, 9.0)  # low over the ring plane: the near ring crosses the disc
    g = _geometry(fr, bd)
    # a ring of a colour the planet never has (blue), no shadow on the planet: only occlusion can change pixels
    no_sh, _ = _with_rings(fr, bd, dataclasses.replace(bd.rings, shadow_on_planet=0.0, color=(0.1, 0.2, 1.0)))
    none, _ = _with_rings(fr, bd, None)
    _, lit_ring = _render(gl, ses, no_sh)
    _, lit_none = _render(gl, ses, none)
    diff = np.abs(lit_ring[..., :3] - lit_none[..., :3]).max(-1) / np.maximum(lit_none[..., :3].max(-1), 1e-4)
    planet = g["tP"] > 0
    front = planet & (g["tR"] > 0) & (g["tR"] < g["tP"]) & (g["dens"] > 0.2)
    behind = planet & (g["tR"] > g["tP"]) & (g["dens"] > 0.2)
    assert front.sum() > 300 and behind.sum() > 300
    assert (diff[front] > 0.1).mean() > 0.97  # the ring in front is drawn over the planet (relative change)
    assert (diff[behind] < 0.005).mean() > 0.97  # the ring behind the planet is not drawn at all


@pytest.mark.parametrize("yaw_off,elev", [(40.0, 20.0), (-60.0, 30.0)])
def test_ring_shadow_on_planet_follows_the_sun(gl, yaw_off, elev):
    _, r, ses = gl
    fr, bd = _saturn(ses, yaw_off, elev)
    masks = []
    s0 = np.asarray(bd.sun_dir, np.float64)
    normal = np.asarray(bd.rot, np.float64)[:, 1]  # ring-plane normal, render axes
    e0 = math.degrees(math.asin(float(np.dot(s0, normal))))
    for target in (-10.0, -22.0):  # sun south of the ring plane: its shadow falls on the (visible) north
        a = math.radians(target - e0)  # rotating about s0 x normal moves the sun toward the normal
        axis = np.cross(s0, normal)
        axis /= np.linalg.norm(axis)
        s1 = s0 * math.cos(a) + np.cross(axis, s0) * math.sin(a) + axis * np.dot(axis, s0) * (1 - math.cos(a))
        fr_s, bd_s = _with_rings(fr, bd, bd.rings)
        bd_s.sun_dir = tuple(s1.astype(np.float32))
        fr_0, _ = _with_rings(fr_s, bd_s, dataclasses.replace(bd.rings, shadow_on_planet=0.0))
        g = _geometry(fr_s, bd_s)
        _, lit_s = _render(gl, ses, fr_s)
        _, lit_0 = _render(gl, ses, fr_0)
        # ratio of lit with and without the ring shadow (lit values at 9.5 AU are ~1e-2: compare relatively)
        ratio = lit_s[..., :3].mean(-1) / np.maximum(lit_0[..., :3].mean(-1), 1e-6)
        visible = (g["tP"] > 0) & ~((g["tR"] > 0) & (g["tR"] < g["tP"]) & (g["dens"] > 0.0)) & (g["ndl"] > 0.15)
        want = visible & g["ring_shadow_on_planet"]
        clear = visible & (g["ring_shadow_density"] == 0.0)
        assert want.sum() > 50 and clear.sum() > 500
        assert (ratio[want] < 0.92).mean() > 0.95  # darker where the ring's shadow falls
        assert (np.abs(ratio[clear] - 1.0) < 0.01).mean() > 0.97  # untouched elsewhere
        masks.append(want)
    assert np.logical_xor(masks[0], masks[1]).sum() > 200  # the shadow moved with the sun


def test_planet_shadow_falls_on_the_ring_behind_it(gl):
    _, r, ses = gl
    fr, bd = _saturn(ses, 165.0, 25.0)  # from the night side: the planet's shadow lies across the ring
    g = _geometry(fr, bd)
    _, lit = _render(gl, ses, fr)
    ring_only = (g["tR"] > 0) & (g["tP"] < 0) & (g["dens"] > 0.5)
    sh = ring_only & g["planet_shadow_on_ring"]
    lt = ring_only & ~g["planet_shadow_on_ring"]
    assert sh.sum() > 100 and lt.sum() > 200
    lum = lit[..., :3].mean(-1)
    assert np.median(lum[sh]) < 0.45 * np.median(lum[lt])


# ---------------------------------------------------------------- Tongyeong: moving sea, fixed land, coastline
def _plane_hits(fr):
    """ENU (east, north) where each pixel's ray meets the datum plane (site view: render axes are ENU)."""
    eye = fr.camera.eye64
    d = _rays(fr)
    t = -eye[1] / d[..., 1]
    p = eye + d * t[..., None]
    return p[..., 0], p[..., 2], t > 0


def test_sea_moves_land_stays_and_the_coast_is_the_half_contour(gl):
    _, r, ses = gl
    _goto(ses, (BODY, "earth"), (SITE, "tongyeong"))
    ses.hour = next(h for h in range(0, 49) if (setattr(ses, "hour", float(h)) or 25.0 <= ses.sun_elevation_deg("tongyeong") <= 50.0))
    try:
        assert ses.sun_elevation_deg("tongyeong") > 20.0  # daylight: the moving normals catch the sun
        ses.nav.set_orbit(OrbitState(0.0, 82.0, 52000.0, 45.0), ses.t_s)
        fa = ses.frame(0.0, W, H, anim_s=0.0)
        fb = dataclasses.replace(fa, anim_s=1.7)
        img_a, _ = _render(gl, ses, fa)
        img_b, _ = _render(gl, ses, fb)
        assert fa.site is not None and fa.site.style == "coast"
        moved = np.abs(img_a - img_b).max(-1) > 1e-4
        field = ses.assets.get(fa.site.asset, fa.site.lod).astype(np.float64)
        n = field.shape[0]
        half = ses.halfs["tongyeong"]
        e, nn, ok = _plane_hits(fa)
        inside = ok & (np.abs(e) < half * 0.97) & (np.abs(nn) < half * 0.97)
        col = np.clip((e + half) / (2 * half) * (n - 1), 0, n - 1.001)
        row = np.clip((half - nn) / (2 * half) * (n - 1), 0, n - 1.001)
        c0, r0 = col.astype(int), row.astype(int)
        fc, fr_ = col - c0, row - r0
        f = (field[r0, c0] * (1 - fc) + field[r0, c0 + 1] * fc) * (1 - fr_) + (field[r0 + 1, c0] * (1 - fc) + field[r0 + 1, c0 + 1] * fc) * fr_
        sea = inside & (f < 0.4)
        land = inside & (f > 0.6)
        assert sea.sum() > 2000 and land.sum() > 2000  # both in view
        assert (moved[sea]).mean() > 0.9  # water pixels change between two moments
        assert not moved[land].any()  # land pixels are bit-identical
        # the moving area is the water area: what moves lies on the sea side of the 0.5 contour
        assert (f[inside & moved] < 0.5 + 0.08).mean() > 0.99
    finally:
        ses.hour = 0.0
