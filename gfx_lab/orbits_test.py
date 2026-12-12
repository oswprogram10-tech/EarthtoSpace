"""Numerical navigation checks. No GL context or mutable game state required."""

import math

import numpy as np
import pytest

from gfx_lab.orbits import BODIES, OVERVIEW, Disk, layout, pick


@pytest.mark.parametrize(
    "size", [(1920, 1080), (1280, 720), (800, 450), (640, 360), (360, 640)]
)
def test_overview_and_marker_picks(size):
    width, height = size
    for name in BODIES:
        disks, orbits = layout(name, OVERVIEW, *size)
        assert disks[-1].name == name
        assert {d.name for d in disks} == set(BODIES)
        assert {o.name for o in orbits} == set(BODIES) - {"sun"}
        centers = {d.name: (d.x, d.y) for d in disks}
        for d in disks:
            assert 0 < d.x < width and 0 < d.y < height and d.r >= 4.0
            assert pick(disks, d.x, d.y) == d.name
        for o in orbits:
            np.testing.assert_array_equal(o.points[0], o.points[-1])
            np.testing.assert_allclose(
                o.points[round(BODIES[o.name].phase / 2.5)],
                centers[o.name],
                rtol=0,
                atol=1e-9,
            )


def test_surface_to_overview_reversible():
    for name in BODIES:
        distances = np.geomspace(0.04, OVERVIEW, 144)
        before = []
        for z in distances:
            disks, orbits = layout(name, z, 1280, 720)
            assert (disks[-1].x, disks[-1].y) == (640, 360)
            assert all(np.isfinite(o.points).all() and 0 < o.alpha <= 1 for o in orbits)
            assert all(pick(disks, d.x, d.y) == d.name for d in disks)
            before.append(disks)
        assert np.all(np.diff([d[-1].r for d in before]) <= 0)
        for z in distances[::-1]:
            assert layout(name, z, 1280, 720)[0] == before.pop()


def test_lunar_approach():
    disks, orbits = layout("earth", 45, 1280, 720)
    assert [d.name for d in disks] == ["moon", "earth"]
    assert [o.name for o in orbits] == ["moon"]
    assert disks[-1].r == pytest.approx(
        360 / math.tan(math.pi / 8) / math.sqrt(45 * 47)
    )
    assert 0 < disks[0].x < 1280 and 0 < disks[0].y < 720
    assert BODIES["moon"].orbit_km == 384_400
    assert BODIES["earth"].radius_km == 6371
    assert {n for n, b in BODIES.items() if b.gas} == {
        "jupiter",
        "saturn",
        "uranus",
        "neptune",
    }


def test_picking_and_invalid_geometry():
    ds = [Disk("moon", 50, 50, 5), Disk("earth", 64, 50, 7)]
    assert pick(ds, 54, 50) == "moon"
    assert pick(ds, 45, 50) == "moon"
    assert pick(ds, 56.5, 50) == "earth"
    assert pick(ds, 0, 0) is None
    for d in (math.nan, 0, -1, math.inf):
        with pytest.raises(ValueError):
            layout("earth", d, 640, 360)
    with pytest.raises(ValueError):
        layout("earth", 2, 640, 0)
