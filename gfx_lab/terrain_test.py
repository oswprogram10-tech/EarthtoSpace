"""Earth raster QA. Set GFX_TERRAIN_DIR to the generated earth/ directory."""

import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from game.geo.schema import (
    KIND_CODE,
    dense_id_map,
    latlon_of_pixel,
    load_geo,
    pixel_of_latlon,
)
from game.renderer.globe.camera import CameraSnapshot
from game.renderer.globe.picking import pick
from gfx_lab.terrain import LAYERS, ROOT, SIZE, H, W, gradient, hillshade

GEO = ROOT / "assets/maps/earth"
DEFAULT_ROOT = (
    ROOT / "gfx_assets"
    if (ROOT / "gfx_assets/earth").is_dir()
    else ROOT.parent / "assets"
)
ASSETS = Path(
    os.environ.get(
        "GFX_TERRAIN_DIR", Path(os.environ.get("GFX_ASSETS", DEFAULT_ROOT)) / "earth"
    )
)


def read(name):
    with Image.open(ASSETS / (name + ".png")) as im:
        assert im.size == SIZE
        return np.asarray(im)


@pytest.fixture(scope="module")
def maps():
    geo, uids = load_geo(GEO)
    return geo, uids, dense_id_map(uids, geo)


def test_gradient_contract():
    z = np.zeros((H, 5), "f4")
    east, north = gradient(z)
    assert (hillshade(east, north) == 128).all()
    z[:, -1] = 100
    east, north = gradient(z)
    assert (east[:, 0] < 0).all() and (north == 0).all()
    z[:] = np.arange(H)[:, None]
    east, north = gradient(z)
    assert (north < 0).all() and (east == 0).all()


def test_centres_roundtrip_and_poles():
    x, y = np.arange(W), np.arange(H)[:, None]
    lon, lat = latlon_of_pixel(x, 0, W, H)[1], latlon_of_pixel(0, y, W, H)[0]
    x2, y2 = pixel_of_latlon(lat, lon, W, H)
    np.testing.assert_array_equal(x2, x)
    np.testing.assert_array_equal(y2, y)
    assert pixel_of_latlon(90, 180, W, H) == (0, 0)
    assert pixel_of_latlon(-90, -180, W, H) == (0, H - 1)


def test_all_layer_formats():
    for name in LAYERS:
        layer = read(name)
        word = name in {"slope", "height", "land_height", "bathymetry"}
        assert layer.dtype == ("uint16" if word else "uint8")
        assert np.ptp(layer) > 0
        if word:
            assert layer.ndim == 2
    assert read("surface").shape == (H, W, 3)


def test_id_alignment(maps):
    geo, _, dense = maps
    kinds = geo.province_kind[dense]
    for file, kind in (("land", "land"), ("sea", "sea"), ("lakes", "lake")):
        assert np.array_equal(read(file), (kinds == KIND_CODE[kind]) * 255)
    assert np.array_equal(
        read("relief"),
        np.dstack([read(name) for name in ("hillshade", "land", "rivers", "clouds")]),
    )
    for key in ("coast", "rivers"):
        with Image.open(GEO / geo.raw["masks"][key]["file"]) as im:
            assert np.array_equal(read(key), np.asarray(im))


def test_meter_decode_and_seam():
    codes = read("height")
    z = codes.astype("i4") - 32768
    assert -10791 <= z.min() < -9000 and 6000 < z.max() <= 8440
    assert np.array_equal(read("land_height"), np.where(read("land"), codes, 0))
    assert np.array_equal(read("bathymetry"), np.where(read("sea"), codes, 0))
    # The two columns are neighbours, not repeated samples. Compare the
    # seam's step to local relief, not to a zero-height jump.
    local = np.abs(np.diff(np.hstack((z[:, -6:], z[:, :6])), axis=1)).mean(axis=0)
    assert local[5] < 2 * np.median(local)
    assert np.array_equal(hillshade(*gradient(z)), read("hillshade"))
    assert read("slope").max() <= 9000


def test_anchors_and_sphere_picks(maps):
    geo, uids, dense = maps
    z = read("height").astype("i4") - 32768
    for lat, lon, uid, lo, hi in [
        (90, 0, 8388610, -5000, -3000),
        (-90, 0, 148, 2200, 3400),
        (0, 179.99, 8388651, -6000, -4000),
        (0, -179.99, 8388651, -6000, -4000),
        (37.566, 126.978, 2126, 0, 300),
        (27.99, 86.925, 2997, 5500, 8000),
        (11.35, 142.2, 8388644, -10791, -8000),
        (47.7, -87, 12582948, -500, 300),
        (-24, -68, 607, 3000, 6000),
        (-3, -62, 472, -50, 500),
    ]:
        x, y = pixel_of_latlon(lat, lon, W, H)
        assert uids[y, x] == uid and lo <= z[y, x] <= hi
        # Cast through the chosen texel centre to avoid a float tie at latitude zero.
        phi, lam = latlon_of_pixel(x, y, W, H)
        if abs(phi) < 85:
            index = pick(CameraSnapshot(lam, phi, 0.6), 0.0, 0.0, 16 / 9, dense)
            assert index >= 0 and geo.province_uid[index] == uid
