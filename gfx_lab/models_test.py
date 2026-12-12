"""Tests for generated geometry and offline conversion. No network or game state."""

import numpy as np
import pytest

from . import models as lab


@pytest.mark.parametrize("name", lab.AXES)
@pytest.mark.parametrize("lod", (0, 1, 2))
def test_earth_convention_and_winding(name, lod):
    vertices, faces = lab.ellipsoid(lod, lab.AXES[name], name)
    lab.validate((vertices, faces))
    assert len(faces) == (65024, 12320, 1520)[lod]
    grid = vertices.reshape(-1, lab.SEGMENTS[lod] + 1, 8)
    np.testing.assert_allclose(grid[:, 0, :6], grid[:, -1, :6], atol=1e-6)
    assert np.max(np.ptp(vertices[faces, 6], axis=1)) < 0.03
    assert (grid[0, :, 1] > 0).all() and (grid[-1, :, 1] < 0).all()
    a, b, c = vertices[faces, :3].transpose(1, 0, 2)
    assert ((np.cross(b - a, c - a) * a).sum(1) > 0).all()
    assert ((vertices[:, :3] * vertices[:, 3:6]).sum(1) > 0).all()
    assert np.isclose(np.linalg.norm(vertices[:, :3], axis=1).max(), 1.0)


def test_spherical_projection_and_ellipsoid_axes():
    p = lab.geographic(np.array([0.5, 0.75, 0.5]), np.array([0.5, 0.5, 0]))
    np.testing.assert_allclose(p, [[0, 0, 1], [1, 0, 0], [0, 1, 0]], atol=1e-10)
    v, _ = lab.ellipsoid(2, (1, 0.9, 1))
    np.testing.assert_allclose(np.ptp(v[:, :3], axis=0), [2, 1.8, 2], atol=1e-6)


def test_ring_and_station():
    ring = lab.ring()
    lab.validate(ring)
    radius = np.linalg.norm(ring[0][:, :3], axis=1)
    assert np.isclose(radius.min(), 1.18) and np.isclose(radius.max(), 2.25)
    pytest.importorskip("trimesh")
    lab.validate(lab.station())


def test_dem_lod_and_wrap():
    dem = np.full((512, 1024), 3270)
    levels = [lab.dem_tile(dem, i, lon=179.9, lat=0) for i in range(3)]
    for i, (vertices, faces) in enumerate(levels):
        lab.validate((vertices, faces))
        assert len(faces) == (32768, 8192, 2048)[i]
        assert np.ptp(vertices[faces, 6], axis=1).max() < 0.01
        np.testing.assert_allclose(
            np.linalg.norm(vertices[:, :3], axis=1), 1 + 3270 / 6_371_000.0, atol=2e-7
        )
        full = levels[0][0].reshape(129, 129, 8)
        np.testing.assert_allclose(
            full[:: 2**i, :: 2**i, :3].reshape(-1, 3), vertices[:, :3]
        )
    with pytest.raises(ValueError):
        lab.dem_tile(dem, 0, lat=90)


@pytest.mark.parametrize("ext", ("obj", "glb", "gltf", "stl"))
def test_convert_interchange(tmp_path, ext):
    trimesh = pytest.importorskip("trimesh")
    pytest.importorskip("meshoptimizer")
    from .models_convert import load_source, silhouettes, simplify

    path = tmp_path / f"fixture.{ext}"
    trimesh.creation.icosphere(subdivisions=4).export(path)
    ref, _ = load_source(path)
    result = simplify(ref, 1520)
    assert len(result[1]) < len(ref[1])
    assert set(map(tuple, result[0])).issubset(set(map(tuple, ref[0])))
    a, b = silhouettes(ref), silhouettes(result)
    assert (a & b).sum() / (a | b).sum() > 0.97
