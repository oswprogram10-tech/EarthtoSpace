"""Integration checks using the same GLSL attachments as the Qt viewer."""

import os
import sys

import moderngl as gl
import numpy as np
import pytest

from game.renderer.globe.camera import latlon_at_ndc
from game.renderer.globe.picking import dense_at_latlon

from .orbits import BODIES, OVERVIEW
from .scene import ASSETS, Scene, View, level


@pytest.fixture(scope="module")
def scene():
    if not (ASSETS / "earth/height.png").exists():
        pytest.skip("extract graphics lab assets first")
    ctx = gl.create_standalone_context(
        require=330,
        **(
            {"backend": "egl"}
            if sys.platform == "linux" and not os.environ.get("DISPLAY")
            else {}
        ),
    )
    s = Scene(ctx)
    yield s
    assert ctx.error == "GL_NO_ERROR"
    s.release()
    ctx.release()


@pytest.mark.parametrize(
    "lat,lon",
    [
        (37.566, 126.978),
        (27.98, 86.9),
        (-33.87, 151.21),
        (-89.9, -179.82),
        (89.9, 179.82),
        (1.1, -179.98),
        (-1.1, 179.98),
    ],
)
def test_picking(scene, lat, lon):
    v = View(pitch=lat, yaw=lon, distance=0.12)
    expected = dense_at_latlon(lat, lon, scene.dense)
    scene.render(v, (481, 321))
    idx, y, x, m = scene.sample(240, 160)
    assert idx == expected == dense_at_latlon(y, x, scene.dense)
    assert abs(lat - y) <= 0.05 and abs(lon - x) <= 0.05
    assert -11000 < m < 9000
    if lat == 37.566:
        assert scene.geo.province_uid[idx] == 2126


def test_theme_lens_invariant(scene):
    v = View()
    seen = set()
    ids = set()
    scene.settle(v, (256, 174))
    for theme in "ABCD":
        v.pin = theme
        for lens in range(8):
            v.lens = lens
            target = scene.render(v, (256, 174))
            ids.add(target.read(attachment=1, components=4))
            seen.add(target.read())
    assert len(ids) == 1 and len(seen) == 32


def test_transition(scene):
    v = View(distance=0.1)
    scene.render(v, (456, 256))
    v.marks["earth"] = scene.sample(228, 128)
    for d in np.geomspace(0.04, OVERVIEW, 32):
        v.zoom(d)
        scene.render(v, (456, 256))
        assert scene.sample(228, 128) is not None
    for name in BODIES:
        v.focus(name)
        v.zoom(2.1)
        scene.render(v, (456, 256))
        assert scene.sample(228, 128) is not None
    v.focus("earth")
    v.zoom(0.1)
    scene.render(v, (456, 256))
    assert v.marks["earth"][0] == scene.sample(228, 128)[0]
    assert not scene.issues


def test_camera():
    v = View()
    before = latlon_at_ndc(v.snap(), 0.11, 0.17, 1.7)
    v.zoom(0.25, (0.11, 0.17), 1.7)
    assert np.allclose(before, latlon_at_ndc(v.snap(), 0.11, 0.17, 1.7), atol=0.0002)
    for r in range(158, 190):
        assert level(r, 1, 1) == 1 and level(r, 0, 1) == 0


def test_missing_mesh_and_map(scene, tmp_path):
    other = Scene(scene.ctx)
    other.stream.decoder.root = tmp_path
    try:
        other.settle(View(body="moon"), (321, 241))
        assert other.mesh("sphere", 0)[1] == 1520
        assert other.albedo("moon", 100) == other.neutral
        assert len(other.issues) == 2
    finally:
        other.release()


def test_poles():
    from .celestial import FRAMES, PROFILES, POLES, rotation

    assert set(BODIES) == set(PROFILES)
    assert len(POLES) == 42 and len(FRAMES) == 34
    assert POLES["venus"]["pm_rate_deg_per_day"] < 0
    assert POLES["uranus"]["pm_rate_deg_per_day"] < 0
    for r in FRAMES.values():
        np.testing.assert_allclose(r.T @ r, np.eye(3), atol=1e-12)
        assert abs(np.linalg.det(r) - 1) < 1e-12
    for name in ("ryugu", "earth", "bennu", "haumea"):
        np.testing.assert_array_equal(rotation(name, True), np.eye(3))


@pytest.mark.parametrize(
    "name",
    [
        "mercury",
        "moon",
        "mars",
        "uranus",
        "venus",
        "jupiter",
        "neptune",
        "sun",
        "pluto",
        "ceres",
    ],
)
def test_j2000_centre(scene, name):
    from .celestial import rotation
    from game.renderer.globe.camera import unit_of_latlon

    v = View(body=name, j2000=True, quality=2)
    scene.settle(v, (483, 323))
    uid, y, x, h = scene.sample(241, 161)
    actual = rotation(name, True) @ unit_of_latlon(y, x)
    expected = unit_of_latlon(v.pitch, v.yaw)
    assert uid == -1 and h is None
    assert np.linalg.norm(actual - expected) < 0.003
