"""R1 Earth appearance must not own the surface or determine jurisdiction."""
import hashlib
import struct
from types import SimpleNamespace

import numpy as np
import pytest

from game.renderer.globe.earth_relief import Relief, checked, compile_pack, shade, window_key


def test_signed_land_and_halos():
    z = np.full((227, 227), -400, "<i2")
    header = struct.pack("<4sHHHH", b"ETD1", 4, 5, 0, 225)
    dark = shade(header + z.tobytes(), 4, 5, 0)
    assert dark.shape == (225, 225) and 0 < dark.min() < 128
    z[:, 0] -= 500
    edge = shade(header + z.tobytes(), 4, 5, 0)
    assert (edge[:, 0] > dark[:, 0]).all()
    np.testing.assert_array_equal(edge[:, 1:], dark[:, 1:])
    with pytest.raises(ValueError):
        shade(header + z.tobytes(), 4, 5, 1)


def test_default_missing_and_damaged(monkeypatch, tmp_path):
    monkeypatch.delenv("ETS_EARTH_RELIEF_R1", raising=False)
    assert not Relief(None).textures
    monkeypatch.setenv("ETS_EARTH_RELIEF_R1", str(tmp_path))
    assert not Relief(None).textures
    path = tmp_path / "r1.json"
    path.write_bytes(b"{")
    assert not Relief(None).textures
    with pytest.raises(ValueError):
        checked(path, 1, hashlib.sha256(b"}").hexdigest())
    with pytest.raises(OSError):
        compile_pack(tmp_path, tmp_path / "broken")


def test_patch_wrap_poles_and_row_fade(monkeypatch):
    monkeypatch.delenv("ETS_EARTH_RELIEF_R1", raising=False)
    relief = Relief(None)
    relief.rows[2] = {3}
    relief.read = lambda name, size: bytes([100 + int(name.split("-")[2][:-3])]) * size
    a = relief.patch(2, 23, 3)
    b = relief.patch(2, 0, 3)
    np.testing.assert_array_equal(a[:, 450:], b[:, :-450])
    assert tuple(a[675, 899]) == (123, 255)
    assert tuple(a[675, 900]) == (100, 255)
    assert a[450, :, 1].max() == a[899, :, 1].max() == 0
    assert np.all(np.diff(a[450:480, 0, 1].astype(int)) >= 0)
    for lon in (180, -180, 540):
        for lat, row in ((90, 0), (-90, 11)):
            assert window_key(SimpleNamespace(yaw_deg=lon, pitch_deg=lat)) == (0, row)


def test_renderer_does_not_reclassify_or_tint_water(tmp_path, monkeypatch):
    import moderngl

    from game.geo.fixtures import write_synthetic_geo
    from game.geo.schema import dense_id_map, load_geo
    from game.renderer.globe.camera import CameraSnapshot
    from game.renderer.globe.gpu import GlobeRenderer, MODE_ID, MODE_NORMAL, decode_id_rgb, province_info
    from game.themes.style import DEFAULT_STYLE

    try:
        ctx = moderngl.create_standalone_context(require=330)
    except Exception as exc:
        pytest.skip(str(exc))
    monkeypatch.delenv("ETS_EARTH_RELIEF_R1", raising=False)
    write_synthetic_geo(tmp_path)
    geo, grid = load_geo(tmp_path)
    rend = GlobeRenderer(ctx)
    rend.set_geo(geo, dense_id_map(grid, geo))
    count = geo.n_provinces
    info = province_info(geo, np.arange(count), np.zeros(count, "i4"))
    rend.set_province_state(np.full((count, 4), .55, "f4"), info)
    fbo = ctx.simple_framebuffer((320, 240))
    snap = CameraSnapshot(10, 30, 2.6, 35)

    def draw(mode):
        rend.render(fbo, (0, 0, 320, 240), snap, DEFAULT_STYLE, 0, mode=mode)
        return np.frombuffer(fbo.read(components=3), "u1").reshape(240, 320, 3)

    try:
        original = draw(MODE_NORMAL)
        ids = decode_id_rgb(draw(MODE_ID))
        land = (ids >= 0) & (geo.province_kind[ids] == 0)
        assert land.any() and ((ids >= 0) & ~land).any()
        rend.relief.upload(4, (5400, 2700), bytes([75]) * (5400*2700))
        new = draw(MODE_NORMAL)
        assert (original[land] != new[land]).any()
        np.testing.assert_array_equal(original[~land], new[~land])
        np.testing.assert_array_equal(ids, decode_id_rgb(draw(MODE_ID)))
        # An existing display-only coast mask overrides even a low-lying land texel.
        rend.set_coast_masks((np.ones(grid.shape, "u1"), np.zeros((1, 16), "i4")))
        masked = draw(MODE_NORMAL)
        rend.relief.release()
        np.testing.assert_array_equal(masked, draw(MODE_NORMAL))
    finally:
        fbo.release()
        rend.release()
        ctx.release()


def test_stale_and_corrupt_patch_never_bind(monkeypatch):
    from concurrent.futures import Future
    from unittest.mock import Mock

    monkeypatch.delenv("ETS_EARTH_RELIEF_R1", raising=False)
    relief = Relief(None)
    relief.rows = {2: set(), 1: {3}}
    relief.textures[4] = Mock()
    relief.pool = Mock()
    future = Future()
    future.set_result(np.empty((1, 1, 2), "u1"))
    relief.pending = 1, (2, 3), future
    shader = {key: Mock() for key in ("u_r1_center", "u_r1_origin", "u_r1")}
    snap = SimpleNamespace(yaw_deg=127, pitch_deg=37, distance=.12)
    fault = Future()
    fault.set_exception(ValueError("corrupt tile"))
    relief.pool.submit.return_value = fault
    relief.bind(shader, snap)
    assert shader["u_r1"].value == 4 and not relief.loaded and not relief.failed
    assert relief.pending[1] == window_key(snap)
    relief.bind(shader, snap)
    assert shader["u_r1"].value == 4 and relief.failed == {1}
    assert not relief.loaded and relief.pending is None
    relief.release()
