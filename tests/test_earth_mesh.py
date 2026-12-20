"""R2 mesh contracts with and without a device."""
import struct

import numpy as np
import pytest

from game.renderer.globe.camera import CameraSnapshot, OrbitCamera, basis, eye_position, project_latlon
from game.renderer.globe.earth_mesh import SIDE, indices
from game.renderer.globe.earth_relief import shade


def test_r2_zoom_and_oblique_target():
    cam = OrbitCamera(128.43, 34.84, .12)
    standard = cam.snapshot()
    assert not standard.site
    cam.mesh_enabled = True
    s = cam.snapshot()
    assert s.site == pytest.approx(1.)
    x, y, vis = project_latlon(s, np.array([34.84]), np.array([128.43]), 1.3)
    assert vis[0] and abs(x[0]) + abs(y[0]) < 1e-10
    assert np.linalg.norm(eye_position(s)) > 1.003
    cam.distance = .22
    assert cam.snapshot() == CameraSnapshot(128.43, 34.84, .22)
    cam.distance -= .00001
    assert cam.snapshot().site < 1e-6


def test_closed_grid_and_halo_exclusion():
    grid = indices().reshape(-1, 3)
    assert grid.max() == SIDE*SIDE - 1
    assert len(grid) == 2*(SIDE-1)**2
    edges = np.sort(np.stack((grid, np.roll(grid, -1, axis=1)), axis=-1), axis=-1)
    keys = edges[..., 0].astype("i8")*SIDE*SIDE + edges[..., 1]
    _, n = np.unique(keys, return_counts=True)
    assert n.max() == 2 and np.count_nonzero(n == 1) == 4*(SIDE-1)
    field = np.full((227, 227), -400, "<i2")
    field[1:-1, 1:-1] = 6140
    raw = struct.pack("<4sHHHH", b"ETD1", 4, 3, 8, 225)+field.tobytes()
    assert np.all(shade(raw, 4, 3, 8, metres=True) == 6140)


@pytest.mark.parametrize("lat", [-90, -85, 0, 85, 90])
def test_polar_and_wrap_basis(lat):
    a, b = (CameraSnapshot(lon, lat, .12, site=1) for lon in (-180, 180))
    np.testing.assert_allclose(basis(a), basis(b), atol=1e-12)
    np.testing.assert_allclose(eye_position(a), eye_position(b), atol=1e-12)
    np.testing.assert_allclose(np.array(basis(a)) @ np.array(basis(a)).T, np.eye(3), atol=1e-12)


def test_depth_pass_preserves_display_water_and_reuses_visible_ids(tmp_path, monkeypatch):
    import moderngl

    from game.geo.fixtures import write_synthetic_geo
    from game.geo.schema import dense_id_map, load_geo
    from game.renderer.globe.gpu import MODE_ID, GlobeRenderer, decode_id_rgb, province_info
    from game.themes.style import DEFAULT_STYLE
    from game.renderer.globe.earth_relief import Relief

    monkeypatch.delenv("ETS_EARTH_MESH_R2", raising=False)
    monkeypatch.delenv("ETS_EARTH_RELIEF_R1", raising=False)
    try:
        ctx = moderngl.create_standalone_context(require=330)
    except Exception as exc:
        pytest.skip(str(exc))
    write_synthetic_geo(tmp_path)
    geo, grid = load_geo(tmp_path)
    renderer = GlobeRenderer(ctx)
    assert not renderer.mesh.active
    renderer.set_geo(geo, dense_id_map(grid, geo))
    n = geo.n_provinces
    renderer.set_province_state(np.full((n, 4), .5, "f4"), province_info(geo, np.arange(n), np.zeros(n, "i4")))
    buffer = ctx.simple_framebuffer((256, 160))
    snap = CameraSnapshot(180, 0, .12, site=1)

    def draw(cam=snap):
        renderer.render(buffer, (0, 0, 256, 160), cam, DEFAULT_STYLE, 2, MODE_ID)
        return decode_id_rgb(np.frombuffer(buffer.read(components=3), "u1").reshape(160, 256, 3)[::-1])

    init = Relief.__init__

    def fixed(self, gl, metres=False):
        init(self, gl, metres)
        self.rows = {1: set(), 2: set()}
        self.upload(4, (32, 16), np.full((16, 32), 5300, "f2"))

    monkeypatch.setattr(Relief, "__init__", fixed)
    from game.renderer.globe.earth_mesh import EarthMesh

    try:
        original = draw()
        renderer.mesh.release()
        renderer.mesh = EarthMesh(ctx)
        assert renderer.mesh.active
        ids = draw()
        xyz = np.frombuffer(renderer.mesh.surface.read(), "f4").reshape(-1, 4)
        assert np.linalg.norm(xyz[:, :3], axis=1).max() > 1.001
        for x, y in [(0, 0), (127, 80), (128, 80), (255, 159)]:
            assert renderer.pick_pixel(snap, buffer.size, x, y) == ids[y, x]
        np.testing.assert_array_equal(ids, draw(CameraSnapshot(-180, 0, .12, site=1)))
        for latitude in (-90, 90):
            draw(CameraSnapshot(0, latitude, .12, site=1))
            assert not np.frombuffer(renderer.mesh.surface.read(), "f4").any()
        renderer.set_coast_masks((np.ones(grid.shape, "u1"), np.zeros((1, 16), "i4")))
        np.testing.assert_array_equal(draw(), original)
        assert not np.frombuffer(renderer.mesh.surface.read(), "f4").any()
        draw(CameraSnapshot(180, 0, .22))
        assert renderer.mesh.frame is None
    finally:
        renderer.release()
        buffer.release()
        ctx.release()
