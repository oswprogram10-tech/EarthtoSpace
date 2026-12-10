"""M4-1 globe GPU path: offscreen render of the synthetic map; GPU and CPU picking must agree (I03)."""

from __future__ import annotations

import moderngl
import numpy as np
import pytest

from game.geo.fixtures import write_synthetic_geo
from game.geo.schema import dense_id_map, load_geo
from game.renderer.globe.camera import CameraSnapshot, ndc_of_pixel
from game.renderer.globe.gpu import MODE_FLAT, MODE_ID, MODE_NORMAL, GlobeRenderer, decode_id_rgb, province_fill, province_info
from game.renderer.globe.picking import pick
from game.themes.loader import ThemeRegistry
from game.themes.style import DEFAULT_STYLE

W, H = 480, 320


@pytest.fixture(scope="module")
def ctx():
    try:
        c = moderngl.create_standalone_context(require=330)
    except Exception as exc:
        pytest.skip(f"OpenGL 3.3 Core standalone context unavailable on this machine: {exc}")
    yield c
    c.release()


@pytest.fixture(scope="module")
def scene(ctx, tmp_path_factory):
    d = tmp_path_factory.mktemp("geo")
    write_synthetic_geo(d)
    geo, uid_map = load_geo(d)
    dense = dense_id_map(uid_map, geo)
    r = GlobeRenderer(ctx, 48, 96)
    r.set_geo(geo, dense)
    pri = np.arange(geo.n_provinces, dtype=np.int32)
    rng = np.random.default_rng(3)
    rgba = np.concatenate([rng.uniform(0.1, 0.9, (geo.n_provinces, 3)), np.ones((geo.n_provinces, 1))], 1).astype(np.float32)
    owner = (np.arange(geo.n_provinces) // 4).astype(np.int32)
    colors = province_fill(DEFAULT_STYLE, geo, pri, rgba)
    r.set_province_state(colors, province_info(geo, pri, owner))
    fbo = ctx.simple_framebuffer((W, H), components=4)
    yield geo, dense, r, fbo, colors
    fbo.release()
    r.release()


def _draw(ctx, r, fbo, snap, mode, lod=0, style=DEFAULT_STYLE) -> np.ndarray:
    r.render(fbo, (0, 0, W, H), snap, style, lod, mode=mode)
    ctx.finish()
    img = np.frombuffer(fbo.read(components=3), dtype=np.uint8).reshape(H, W, 3)
    return img[::-1]  # GL origin is bottom-left


@pytest.mark.parametrize("snap", [CameraSnapshot(10, 20, 2.2), CameraSnapshot(178, -15, 0.8), CameraSnapshot(-60, 70, 0.25)])
def test_gpu_ids_match_cpu_picking(ctx, scene, snap):
    geo, dense, r, fbo, _ = scene
    ids = decode_id_rgb(_draw(ctx, r, fbo, snap, MODE_ID))
    assert (ids >= 0).sum() > 0.05 * W * H
    checked = agree = 0
    for py in range(4, H - 4, 9):
        for px in range(4, W - 4, 9):
            win = ids[py - 1: py + 2, px - 1: px + 2]
            if (win != win[1, 1]).any():
                continue  # province edge: half-pixel rounding may differ
            checked += 1
            agree += int(pick(snap, *ndc_of_pixel(px, py, W, H), W / H, dense) == ids[py, px])
    assert checked > 300
    assert agree == checked


def test_flat_colour_at_the_centre_is_the_picked_province(ctx, scene):
    geo, dense, r, fbo, colors = scene
    snap = CameraSnapshot(25, 10, 2.2)
    img = _draw(ctx, r, fbo, snap, MODE_FLAT)
    d = pick(snap, *ndc_of_pixel(W // 2, H // 2, W, H), W / H, dense)
    assert d >= 0
    expect = np.round(colors[d, :3] * 255)
    assert np.abs(img[H // 2, W // 2].astype(int) - expect).max() <= 2


def test_normal_mode_draws_borders_and_background(ctx, scene):
    geo, dense, r, fbo, _ = scene
    style = ThemeRegistry().default_style()
    r.set_paper(style.paper_texture)
    img = _draw(ctx, r, fbo, CameraSnapshot(0, 0, 2.2), MODE_NORMAL, lod=2, style=style)
    bg = np.round(np.array(style.background[:3]) * 255)
    assert np.abs(img[2, 2].astype(int) - bg).max() <= 2  # corner is space
    centre = img[H // 4: 3 * H // 4, W // 4: 3 * W // 4].reshape(-1, 3)
    assert len(np.unique(centre, axis=0)) > 50  # filled, shaded, with lines
    # border ink is darker than any fill: some dark pixels must exist inside the globe
    assert (centre.sum(axis=1) < 300).mean() > 0.005
    r.set_paper("")


def test_unchanged_state_is_not_uploaded_again(ctx, scene):
    geo, dense, r, fbo, colors = scene
    key = r._color_key
    info = province_info(geo, np.arange(geo.n_provinces, dtype=np.int32), (np.arange(geo.n_provinces) // 4).astype(np.int32))
    r.set_province_state(colors, info)
    assert r._color_key is key
