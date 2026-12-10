"""M4-1 globe GPU path: offscreen render of the synthetic map; GPU and CPU picking must agree (I03, A02)."""

from __future__ import annotations

import moderngl
import numpy as np
import pytest

from game.geo.fixtures import write_synthetic_geo
from game.geo.schema import dense_id_map, load_geo
from game.renderer.globe.camera import CameraSnapshot, ndc_of_pixel
from game.renderer.globe.gpu import MODE_FLAT, MODE_ID, MODE_NORMAL, GlobeRenderer, decode_id_rgb, province_fill, province_info
from game.renderer.globe.picking import cpu_id_frame, pick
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
    r = GlobeRenderer(ctx)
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


def _id_frame(ctx, r, size, snap) -> np.ndarray:
    w, h = size
    fbo = ctx.simple_framebuffer((w, h), components=4)
    try:
        r.render(fbo, (0, 0, w, h), snap, DEFAULT_STYLE, 0, mode=MODE_ID)
        ctx.finish()
        return decode_id_rgb(np.frombuffer(fbo.read(components=3), dtype=np.uint8).reshape(h, w, 3)[::-1])
    finally:
        fbo.release()


def _edge_pixels(ids: np.ndarray) -> np.ndarray:
    """(y, x) of every pixel whose 3x3 neighbourhood holds more than one id (province or globe edge)."""
    pad = np.pad(ids, 1, mode="edge")
    h, w = ids.shape
    diff = np.zeros_like(ids, dtype=bool)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            diff |= pad[1 + dy: 1 + dy + h, 1 + dx: 1 + dx + w] != ids
    return np.argwhere(diff)


# A02: sizes 480x320 and the same view at display scaling 125 % / 150 % (and an odd size)
CASES = [((480, 320), CameraSnapshot(10, 20, 2.2)), ((600, 400), CameraSnapshot(178, -15, 0.8)),
         ((720, 480), CameraSnapshot(-45, 0, 0.25)), ((601, 401), CameraSnapshot(90, 30, 0.12))]


@pytest.mark.parametrize("size,snap", CASES)
def test_gpu_pick_is_the_drawn_province(ctx, scene, size, snap):
    """A02: the canonical pick returns exactly what the frame drew, at province edges and at the rim."""
    geo, dense, r, fbo, _ = scene
    ids = _id_frame(ctx, r, size, snap)
    assert (ids >= 0).sum() > 0.05 * ids.size
    edges = _edge_pixels(ids)
    assert len(edges) > 200
    rng = np.random.default_rng(7)
    pts = np.concatenate([edges[rng.choice(len(edges), 300, replace=False)],
                          np.argwhere(np.ones_like(ids, dtype=bool))[rng.choice(ids.size, 300, replace=False)]])
    bad = [(int(x), int(y)) for y, x in pts if r.pick_pixel(snap, size, int(x), int(y)) != ids[y, x]]
    assert bad == []


@pytest.mark.parametrize("size,snap", CASES)
def test_cpu_pick_agrees_except_float32_texel_edges(ctx, scene, size, snap):
    """A02: the CPU sphere pick matches the GPU frame on every pixel, except where the hit is within
    2e-4 degree of a province edge, or moving the ray by 1e-3 pixel crosses such an edge or the rim
    (float32 reach, picking.FLOAT32_*_TOL). The old mesh renderer missed by whole texels."""
    geo, dense, r, fbo, _ = scene
    ids = _id_frame(ctx, r, size, snap)
    cpu, uncertain = cpu_id_frame(snap, size, dense)
    mismatch = cpu != ids
    assert not (mismatch & ~uncertain).any(), np.argwhere(mismatch & ~uncertain)[:5]
    assert mismatch.mean() < 1e-3
    assert uncertain.mean() < 2e-3  # the allowance itself stays tiny (measured <= 1e-3)
    # the scalar pick used by the widget is the same computation
    for y, x in np.argwhere(~mismatch)[:: max(1, (~mismatch).sum() // 200)]:
        assert pick(snap, *ndc_of_pixel(int(x), int(y), *size), size[0] / size[1], dense) == cpu[y, x]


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


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_codex_a02_repro_on_the_earth_map(ctx, scale):
    """Codex A02: 1100x700 logical, yaw 127.5, pitch 36.5, distance 0.25, pixel (390, 579): the mesh
    renderer drew dense 4609 where CPU picking found 4644. Now the GPU pick is the drawn province, and
    the CPU pick agrees there, at 100 / 125 / 150 % display scaling."""
    from pathlib import Path

    geo, uid_map = load_geo(Path(__file__).resolve().parents[1] / "assets" / "maps" / "earth")
    dense = dense_id_map(uid_map, geo)
    r = GlobeRenderer(ctx)
    try:
        r.set_geo(geo, dense)
        r.set_province_state(np.zeros((geo.n_provinces, 4), np.float32), np.zeros((geo.n_provinces, 4), np.float32))
        size = (round(1100 * scale), round(700 * scale))
        snap = CameraSnapshot(127.5, 36.5, 0.25)
        ids = _id_frame(ctx, r, size, snap)
        x, y = int(390 * scale), int(579 * scale)
        assert r.pick_pixel(snap, size, x, y) == ids[y, x]
        assert pick(snap, *ndc_of_pixel(x, y, *size), size[0] / size[1], dense) == ids[y, x]
        cpu, uncertain = cpu_id_frame(snap, size, dense)
        mismatch = cpu != ids
        assert not (mismatch & ~uncertain).any()
        assert mismatch.mean() < 1e-4  # mesh renderer: 2,354 of 770,000 pixels (3e-3) at scale 1.0
        edges = _edge_pixels(ids)
        rng = np.random.default_rng(11)
        for py, px in edges[rng.choice(len(edges), 200, replace=False)]:
            assert r.pick_pixel(snap, size, int(px), int(py)) == ids[py, px]
    finally:
        r.release()


def test_shader_takes_no_driver_dependent_trig():
    """M42-007: latitude/longitude in the fragment shader use atan2_portable (+ - * / sqrt only), not
    GLSL asin/atan, whose precision the GLSL spec leaves to the driver (Mesa llvmpipe disagreed with the
    CPU pick on 6,522 of 770,000 pixels)."""
    import re

    from game.renderer.globe import gpu

    src = "\n".join(v for k, v in vars(gpu).items() if isinstance(v, str) and "#version" in v)
    assert src and "atan2_portable" in src
    code = re.sub(r"//[^\n]*", "", src)  # comments may name the functions
    assert not re.search(r"\b(asin|acos|atan)\s*\(", code)
