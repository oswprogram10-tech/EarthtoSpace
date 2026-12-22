"""Earth colour generation (engine 1.0): the table lookup must give the bytes of the per-cell formula.

``old_*`` below are the main b263500 bodies, kept verbatim as the reference."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from game.engine1.adapters import earthtospace as ets

LEVELS = {0: 4, 1: 2, 2: 1}  # level -> water flags per cell side


def old_water(path) -> np.ndarray:
    a = np.asarray(Image.open(path).convert("RGB"), dtype=np.int32)
    uid = (a[..., 0] << 16) | (a[..., 1] << 8) | a[..., 2]
    return (uid >= 0x800000).astype(np.float32)


def old_albedo(water: np.ndarray, level: int) -> np.ndarray:
    step = LEVELS[level]
    w = water.reshape(2048 // step, step, 4096 // step, step).mean(axis=(1, 3))
    hgt, wid = w.shape
    lat = np.linspace(90, -90, hgt)[:, None] * np.ones((1, wid))
    ice = np.clip((np.abs(lat) - 62.0) / 10.0, 0, 1) * (lat < 0) + np.clip((np.abs(lat) - 72.0) / 8.0, 0, 1) * (lat > 0)
    arid = np.exp(-((np.abs(lat) - 24.0) / 9.0) ** 2)
    land = np.stack([0.30 + 0.28 * arid, 0.34 + 0.12 * arid, 0.18 + 0.08 * arid], -1)
    land = land * (1 - ice[..., None]) + 0.88 * ice[..., None]
    sea = np.stack([0.03 + 0 * lat, 0.08 + 0 * lat, 0.20 + 0 * lat], -1)
    sea = sea * (1 - ice[..., None] * 0.7) + 0.8 * ice[..., None] * 0.7
    rgb = land * (1 - w[..., None]) + sea * w[..., None]
    out = np.empty((hgt, wid, 4), np.uint8)
    out[..., :3] = np.clip(rgb * 255, 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(w * 255, 0, 255).astype(np.uint8)
    return out


def same(new: np.ndarray, ref: np.ndarray) -> None:
    assert (new.dtype, new.shape) == (ref.dtype, ref.shape)
    assert new.flags.c_contiguous and new.flags.writeable
    assert new.tobytes() == ref.tobytes()


@pytest.fixture(scope="module")
def real_water():
    return old_water(ets.EARTH_IDS)


def test_real_mask_is_the_same_8388608_cells(real_water, monkeypatch):
    monkeypatch.setattr(ets, "_EARTH_WATER", None)
    new = ets.earth_water()
    assert new.size == 8388608 and 0 < new.sum() < new.size
    same(new, real_water)


@pytest.mark.parametrize("level", LEVELS)
def test_real_map_colours_are_the_same_bytes(level, real_water, monkeypatch):
    monkeypatch.setattr(ets, "_EARTH_WATER", None)
    same(ets.earth_albedo(level), old_albedo(real_water, level))


@pytest.mark.parametrize("level", LEVELS)
def test_every_water_share_at_every_latitude_row(level, monkeypatch):
    """The real map does not hold every (row, share) pair, so build a mask that does."""
    step = LEVELS[level]
    hgt, wid, cells = 2048 // step, 4096 // step, step * step
    k = (np.arange(wid)[None, :] + np.arange(hgt)[:, None]) % (cells + 1)
    assert all(np.unique(k[r]).size == cells + 1 for r in (0, hgt // 2, hgt - 1))
    # cell (r, c) gets k water flags, filled in a scattered order so no row or column of the cell is special
    order = np.random.default_rng(7).permutation(cells).reshape(step, step)
    water = (np.tile(order, (hgt, wid)) < np.repeat(np.repeat(k, step, 0), step, 1)).astype(np.float32)
    monkeypatch.setattr(ets, "_EARTH_WATER", water)
    before = water.copy()
    new = ets.earth_albedo(level)
    same(new, old_albedo(water, level))
    assert np.unique(new[..., 3]).size == cells + 1  # every share really is in the picture
    assert np.array_equal(water, before)


@pytest.mark.parametrize("mode", ("RGB", "RGBA", "P"))
def test_mask_reads_the_red_byte_like_the_full_id(mode, tmp_path, monkeypatch):
    """All 256 red bytes with the extreme low bytes: 0x7FFFFF is land, 0x800000 sea, 0xC00000 lake."""
    r = np.repeat(np.arange(256, dtype=np.uint8), 4).reshape(32, 32)
    gb = np.tile(np.array([[0, 0], [0, 255], [255, 0], [255, 255]], np.uint8), (256, 1)).reshape(32, 32, 2)
    im = Image.fromarray(np.dstack([r, gb]), "RGB")
    im = im.quantize(256) if mode == "P" else im.convert(mode)
    path = tmp_path / "ids.png"
    im.save(path)
    assert Image.open(path).mode == mode
    monkeypatch.setattr(ets, "EARTH_IDS", path)
    monkeypatch.setattr(ets, "_EARTH_WATER", None)
    new = ets.earth_water()
    same(new, old_water(path))
    if mode != "P":
        assert np.array_equal(new, (r >= 0x80).astype(np.float32))
    assert ets.UID_SEA_MIN & 0xFFFF == 0


def test_formula_runs_once_per_row_and_share_not_per_cell(monkeypatch, real_water):
    monkeypatch.setattr(ets, "_EARTH_WATER", real_water)
    sizes, real = [], ets._earth_rgba
    monkeypatch.setattr(ets, "_earth_rgba", lambda lat, w: sizes.append(w.shape) or real(lat, w))
    for level in LEVELS:
        ets.earth_albedo(level)
    assert sizes == [(512, 17), (1024, 5), (2048, 2)]


def test_levels_are_fresh_arrays_and_coast_site_is_unchanged(real_water, monkeypatch):
    monkeypatch.setattr(ets, "_EARTH_WATER", None)
    a, b = ets.earth_albedo(0), ets.earth_albedo(0)
    assert not np.shares_memory(a, b)
    a[:] = 0
    same(ets.earth_albedo(0), b)
    site = ets.build_scene().sites["tongyeong"]
    for level in LEVELS:
        _, lat, lon = ets.site_latlon(site, 6.371e6, ets.SITE_N[level])
        ref = np.clip(1.0 - ets.sample_equirect(real_water, lat, lon), 0.0, 1.0).astype(np.float32)
        same(ets.earth_site_landfrac(site, level), ref)
    with pytest.raises(KeyError):
        ets.earth_albedo(3)
