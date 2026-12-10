"""M4-1 geography contract: synthetic map round trip and validation rules (docs/m4_1_plan.md)."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from game.geo.fixtures import make_synthetic_geo, write_synthetic_geo
from game.geo.schema import (
    GeoDataError,
    decode_rgb_uid,
    encode_uid_rgb,
    latlon_of_pixel,
    load_geo,
    parse_geo,
    pixel_of_latlon,
    validate_id_map,
)


def test_synthetic_map_round_trip(tmp_path):
    geo = write_synthetic_geo(tmp_path)
    loaded, uid_map = load_geo(tmp_path)
    assert loaded.n_provinces == geo.n_provinces == 36
    assert validate_id_map(loaded, uid_map) == []
    dense = loaded.dense_of(uid_map.reshape(-1))
    assert dense.min() >= 0
    # every land province belongs to a state, sea/lake ones do not
    assert np.all((loaded.province_kind == 0) == (loaded.province_state_idx >= 0))


def test_uid_rgb_and_pixel_helpers_are_inverse():
    u = np.array([1, 0x7FFFFF, 0x800000, 0xFFFFFF], dtype=np.int32)
    assert np.array_equal(decode_rgb_uid(encode_uid_rgb(u)), u)
    xs, ys = np.meshgrid(np.arange(0, 4096, 97), np.arange(0, 2048, 61))
    lat, lon = latlon_of_pixel(xs, ys, 4096, 2048)
    x2, y2 = pixel_of_latlon(lat, lon, 4096, 2048)
    assert np.array_equal(x2, xs) and np.array_equal(y2, ys)
    assert pixel_of_latlon(np.array([0.0]), np.array([180.0]), 4096, 2048)[0][0] == 0  # +180 wraps to -180


@pytest.mark.parametrize(
    "breakage",
    ["unsorted", "bad_kind_range", "asymmetric_neighbor", "orphan_state_member", "canal_on_land"],
)
def test_parse_rejects_contract_breaks(breakage):
    raw, _ = make_synthetic_geo()
    raw = copy.deepcopy(raw)
    provs = raw["provinces"]
    if breakage == "unsorted":
        provs[0], provs[1] = provs[1], provs[0]
    elif breakage == "bad_kind_range":
        provs[0]["kind"] = "sea"
        provs[0]["state_code"] = ""
    elif breakage == "asymmetric_neighbor":
        provs[0]["neighbors"] = provs[0]["neighbors"][1:]
    elif breakage == "orphan_state_member":
        raw["states"][0]["province_uids"].append(provs[-1]["uid"])
    elif breakage == "canal_on_land":
        raw["canals"][0]["sea_a"] = 1
    with pytest.raises(GeoDataError):
        parse_geo(raw)


def test_id_map_with_unknown_or_zero_pixels_is_reported(tmp_path):
    geo = write_synthetic_geo(tmp_path)
    _, uid_map = load_geo(tmp_path)
    bad = uid_map.copy()
    bad[0, 0] = 0
    bad[1, 1] = 0x7FFF00
    problems = validate_id_map(geo, bad)
    assert any("uid 0" in p for p in problems) and any("not in the table" in p for p in problems)


def _broken(edit) -> dict:
    geo, _ = make_synthetic_geo()
    geo = copy.deepcopy(geo)
    edit(geo)
    return geo


@pytest.mark.parametrize(
    "name,edit",
    [
        # A06: a state lists one of its provinces twice
        ("duplicate member", lambda g: g["states"][0]["province_uids"].append(g["states"][0]["province_uids"][0])),
        # A06: a province points to a state that does not list it (missing member)
        ("missing member", lambda g: g["states"][0]["province_uids"].pop()),
        # a state lists a province that belongs to another state
        ("foreign member", lambda g: g["states"][0]["province_uids"].append(g["states"][1]["province_uids"][0])),
        ("nan area", lambda g: g["provinces"][0].update(area_km2=float("nan"))),
        ("zero area", lambda g: g["provinces"][0].update(area_km2=0.0)),
        ("bad latitude", lambda g: g["provinces"][0].update(lat=95.0)),
        ("bad longitude", lambda g: g["provinces"][0].update(lon=float("inf"))),
    ],
)
def test_state_membership_and_positions_must_agree(name, edit):
    with pytest.raises(GeoDataError):
        parse_geo(_broken(edit))
