"""Engine 1.0 foundation (R1): GL rendering through EGL (software llvmpipe in CI/containers).

Checks the two light channels never mix, every view of the first flow draws, the site footprint replaces the
host sphere, and the legacy hand-back. Skips (does not pass) where no EGL context can be created."""

from __future__ import annotations

import math

import numpy as np
import pytest

from game.engine1.camera import OrbitState
from game.engine1.nav import BODY, SITE, View
from game.engine1.session import ExploreSession

W, H = 320, 180


@pytest.fixture(scope="module")
def gl():
    moderngl = pytest.importorskip("moderngl")
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: engine GL path NOT checked here")
    from game.engine1.render import EngineRenderer

    ses = ExploreSession(week=0)
    r = EngineRenderer(ctx, ses.assets, site_radius_m=lambda s: ses.radii[s])
    r.set_site_sizes(ses.halfs)
    yield ctx, r, ses
    r.release()
    ctx.release()


def _draw(gl, ses, frame=None):
    from game.engine1.render import render_offscreen

    ctx, r, _ = gl
    fr = frame or ses.frame(0.0, W, H, 1.0)
    img = render_offscreen(fr, ses.assets, ses.halfs, ses.radii, ctx=ctx, renderer=r)
    lit, emis = r.read_targets()
    return fr, img, lit, emis


def _goto(ses, *views):
    ses.nav.stack = ses.nav.stack[:1]
    ses.nav.orbits.clear()
    for v in views:
        assert ses.open(v[0], v[1], 0.0), v
        ses.nav.finish(ses.t_s)


def test_every_flow_view_draws(gl):
    _, r, ses = gl
    seen = {}
    for path in ((), ((BODY, "earth"),), ((BODY, "earth"), (BODY, "moon")),
                 ((BODY, "earth"), (BODY, "moon"), (SITE, "shackleton")),
                 ((BODY, "saturn"),), ((BODY, "earth"), (SITE, "tongyeong"))):
        _goto(ses, *path)
        fr, img, lit, emis = _draw(gl, ses)
        assert np.isfinite(img).all()
        seen[path[-1][1] if path else "system"] = float(img.mean())
        assert fr.legacy is None
    assert all(v > 0.003 for v in seen.values()), seen


def test_star_and_markers_only_emissive_planets_only_lit(gl):
    _, r, ses = gl
    _goto(ses)
    fr, img, lit, emis = _draw(gl, ses)
    star = max(fr.bodies, key=lambda b: b.radius_px if b.style == "star" else -1)
    p = fr.camera.project(np.asarray(fr.camera.target64), W / H)  # the overview looks at the star
    x, y = int((p[0] * 0.5 + 0.5) * W), int((0.5 - p[1] * 0.5) * H)
    assert star.style == "star"
    assert emis[y, x, :3].max() > 0.3 and lit[y, x, :3].max() == 0.0
    for m in fr.markers:  # marker rings are drawn into emission only
        if m.on_screen:
            ys, xs = slice(max(0, int(m.y) - 9), int(m.y) + 10), slice(max(0, int(m.x) - 9), int(m.x) + 10)
            assert emis[ys, xs, :3].max() > 0.2


def test_exposure_and_sun_move_lit_only(gl):
    _, r, ses = gl
    _goto(ses, (BODY, "earth"))
    fr, img, lit, emis = _draw(gl, ses)
    fr2 = ses.frame(0.0, W, H, 1.0)
    fr2.exposure *= 2.5
    _, img2, lit2, emis2 = _draw(gl, ses, fr2)
    assert np.array_equal(emis, emis2) and np.array_equal(lit, lit2)  # channels stored before the composite
    on_marker = emis[..., :3].max(-1) > 0.05
    planet = (lit[..., 3] > 0.5) & ~on_marker
    assert planet.sum() > 1000
    assert np.abs(img2[planet] - img[planet]).mean() > 0.02  # exposure brightens sunlit pixels
    # flip the sun: the lit channel changes, emission does not
    fr3 = ses.frame(0.0, W, H, 1.0)
    for b in fr3.bodies:
        b.sun_dir = tuple(-np.asarray(b.sun_dir))
    _, _, lit3, emis3 = _draw(gl, ses, fr3)
    assert np.array_equal(emis3, emis)
    assert np.abs(lit3[planet, :3] - lit[planet, :3]).mean() > 0.02


def test_night_side_is_dark_at_saturn(gl):
    _, r, ses = gl
    _goto(ses, (BODY, "saturn"))
    sc, t = ses.scene, ses.t_s
    sun = sc.position(sc.star, t) - sc.position("saturn", t)
    sy = math.degrees(math.atan2(sun[0], sun[2]))
    st = ses.nav.orbit(ses.nav.current, t)
    means = []
    for off in (0.0, 180.0):
        ses.nav.set_orbit(OrbitState(sy + off, 0.0, st.distance, st.fov_deg), t)
        _, img, lit, _ = _draw(gl, ses)
        means.append(float(img[H // 2 - 10:H // 2 + 10, W // 2 - 10:W // 2 + 10].mean()))
    assert means[0] > 4.0 * means[1], means  # auto-exposure never lifts the night side to day level


def test_site_patch_replaces_the_host_sphere(gl):
    _, r, ses = gl
    _goto(ses, (BODY, "earth"), (BODY, "moon"), (SITE, "shackleton"))
    fr, img, lit, emis = _draw(gl, ses)
    assert fr.site is not None and fr.site.body == "moon"
    st = r.sites[(fr.site.id, fr.site.lod)]
    assert 0.0 <= st["shadow_lit_fraction"] <= 1.0
    # looking straight down at the site centre: the terrain is drawn there, and the host sphere is cut away
    # under the patch (otherwise its datum surface would sit in front of the ~2.4 km deep crater floor)
    ses.nav.set_orbit(OrbitState(0.0, 89.0, 9000.0, 45.0), ses.t_s)
    fr, img, lit, emis = _draw(gl, ses)
    assert fr.site is not None and lit[H // 2, W // 2, 3] > 0.5
    orig = r._draw_site
    r._draw_site = lambda *a, **k: None  # body pass only
    try:
        _, _, lit_body, _ = _draw(gl, ses)
    finally:
        r._draw_site = orig
    assert lit_body[H // 2, W // 2, 3] == 0.0  # hole where the patch goes
    ses.nav.set_orbit(OrbitState(0.0, 20.0, 60000.0, 45.0), ses.t_s)
    _, _, lit_far, _ = _draw(gl, ses)
    assert (lit_far[..., 3] > 0.5).mean() > 0.3  # the surroundings still come from the sphere / terrain


def test_body_scissor_changes_no_pixel(gl, monkeypatch):
    """Each body is a full-screen ray-cast pass limited to the screen rectangle of its bounding sphere (star glow
    and rings included). Drawing without the limit must give the same image, bit for bit, in every flow view and
    with the sun's glow in frame; and the limit must actually cut the covered area."""
    import game.engine1.render as R

    ctx, r, ses = gl
    real = R.screen_rect
    cases = []
    for path in ((), ((BODY, "earth"),), ((BODY, "earth"), (BODY, "moon")),
                 ((BODY, "earth"), (BODY, "moon"), (SITE, "shackleton")),
                 ((BODY, "saturn"),), ((BODY, "earth"), (SITE, "tongyeong"))):
        _goto(ses, *path)
        cases.append(ses.frame(0.0, W, H, 1.0))
    # a close look at the sun with its glow at the frame edge
    _goto(ses)
    st = ses.nav.orbit(ses.nav.current, ses.t_s)
    ses.nav.set_orbit(OrbitState(st.yaw_deg, st.pitch_deg, ses.scene.bodies["sun"].radius_m * 6.0, 40.0), ses.t_s)
    cases.append(ses.frame(0.0, W, H, 1.0))
    sun_in = cases[-1]
    assert any(b.id == "sun" for b in sun_in.bodies)
    covered = []
    for fr in cases:
        monkeypatch.setattr(R, "screen_rect", real)
        _, img_s, lit_s, emis_s = _draw(gl, ses, fr)
        covered.append(r.body_px)
        monkeypatch.setattr(R, "screen_rect", lambda ro, rb, basis, tanv, w, h: (0, 0, w, h))
        _, img_f, lit_f, emis_f = _draw(gl, ses, fr)
        full_px = r.body_px
        assert np.array_equal(lit_s, lit_f) and np.array_equal(emis_s, emis_f) and np.array_equal(img_s, img_f)
        assert full_px == len(fr.bodies) * W * H
    monkeypatch.setattr(R, "screen_rect", real)
    # the body views cover far less than one full screen per body
    assert all(c < 0.5 * len(fr.bodies) * W * H for c, fr in zip(covered[1:6], cases[1:6])), covered
    ses.nav.stack = ses.nav.stack[:1]


def test_screen_rect_bounds():
    from game.engine1.render import screen_rect

    basis = (np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), np.array([0, 0, 1.0]))
    t = math.tan(math.radians(20.0))
    tanv = (t * 16 / 9, t)
    assert screen_rect(np.array([0, 0, 10.0]), 1.0, basis, tanv, 1600, 900) is None  # behind the eye
    assert screen_rect(np.array([0, 0, -0.5]), 1.0, basis, tanv, 1600, 900) == (0, 0, 1600, 900)  # eye inside
    assert screen_rect(np.array([-1e4, 0, -10.0]), 1.0, basis, tanv, 1600, 900) is None  # far off to the side
    x, y, w, h = screen_rect(np.array([0, 0, -10.0]), 1.0, basis, tanv, 1600, 900)  # ahead, centred
    half = math.tan(math.asin(0.1)) / t * 450  # exact tangent half-height in pixels
    assert abs(h / 2 - half) <= 2 and abs(y + h / 2 - 450) <= 1 and abs(x + w / 2 - 800) <= 1
