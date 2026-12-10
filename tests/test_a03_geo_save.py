"""A03: geography in save files and in the state hash.

Format 2+ saves must carry every geography field; a map-less scenario (no provinces) is normal, while a
missing or damaged geography is refused with the running game untouched. The immutable map tables are
covered by a fingerprint that is checked on load and enters the state hash."""

from __future__ import annotations

from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core.constants import NODE_TYPE_SEA_NODE
from game.core.engine import SimulationCore
from game.core.persistence import SAVE_FORMAT_VERSION, SaveLoadError, load_simulation, save_simulation
from game.geo import regions

from test_m4_1_geography import _scenario  # noqa: E402  (tests/ is on sys.path under pytest)

ROOT = Path(__file__).resolve().parents[1]


def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> Path:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _arr(payload: dict, name: str) -> np.ndarray:
    raw = payload[name]
    return np.frombuffer(raw["data"], dtype=np.dtype(raw["dtype"])).reshape(tuple(raw["shape"])).copy()


def _put(payload: dict, name: str, arr: np.ndarray) -> None:
    payload[name] = {"__ndarray__": True, "dtype": str(arr.dtype), "shape": list(arr.shape), "data": arr.tobytes()}


@pytest.fixture()
def geo_save(tmp_path):
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    core.step_week()
    regions.split_region(core.state, 1, core.state.province_uid[core.state.province_region_id == 1][:1].tolist())
    path = save_simulation(core, tmp_path / "geo.sav")
    return core, path


def test_fingerprint_is_set_checked_and_hashed(geo_save):
    core, path = geo_save
    st = core.state
    assert st.geo_static_hash == regions.static_geo_hash(st) and len(st.geo_static_hash) == 64
    for name in regions.STATIC_GEO_FIELDS:
        with pytest.raises(ValueError):
            getattr(st, name)[0] = getattr(st, name)[0]  # immutable map tables are read-only
    h = st.compute_state_hash()
    st.geo_static_hash = "0" * 64
    assert st.compute_state_hash() != h  # the map identity is part of the state hash
    payload = _payload(path)
    assert payload["__save_format__"] == SAVE_FORMAT_VERSION == 6  # 6: B2 pop model + UIDs
    loaded = load_simulation(path)
    assert loaded.state.geo_static_hash == payload["geo_static_hash"]
    assert loaded.state.compute_state_hash() == h


def _corrupt_cases():
    def area_changed(p):
        a = _arr(p, "province_area_km2"); a[0] *= 1.5; _put(p, "province_area_km2", a)

    def area_nan(p):
        a = _arr(p, "province_area_km2"); a[0] = np.nan; _put(p, "province_area_km2", a)

    def latlon_out(p):
        a = _arr(p, "province_latlon"); a[0, 0] = 123.0; _put(p, "province_latlon", a)

    def kind_bad(p):
        a = _arr(p, "province_kind"); a[0] = 5; _put(p, "province_kind", a)

    def land_without_state(p):
        a = _arr(p, "province_state_idx"); a[0] = -1; _put(p, "province_state_idx", a)

    def sea_in_land_region(p):
        a = _arr(p, "province_region_id"); k = _arr(p, "province_kind")
        a[int(np.flatnonzero(k == 1)[0])] = 0; _put(p, "province_region_id", a)

    def region_out_of_range(p):
        a = _arr(p, "province_region_id"); a[0] = 999; _put(p, "province_region_id", a)

    def uid_duplicate(p):
        a = _arr(p, "region_uid"); a[1] = a[0]; _put(p, "region_uid", a)

    def uid_order(p):
        a = _arr(p, "province_uid"); a[[0, 1]] = a[[1, 0]]; _put(p, "province_uid", a)

    def next_uid_negative(p):
        p["next_region_uid"] = -5

    def map_id_missing(p):
        p["geo_map_id"] = ""

    def fingerprint_missing(p):
        del p["geo_static_hash"]

    def fingerprint_wrong(p):
        p["geo_static_hash"] = "f" * 64

    def province_field_missing(p):
        del p["province_kind"]

    def state_codes_dup(p):
        p["state_codes"] = [p["state_codes"][0]] * len(p["state_codes"])

    def short_array(p):
        a = _arr(p, "province_area_km2"); _put(p, "province_area_km2", a[:-1])

    return [area_changed, area_nan, latlon_out, kind_bad, land_without_state, sea_in_land_region,
            region_out_of_range, uid_duplicate, uid_order, next_uid_negative, map_id_missing, fingerprint_missing,
            fingerprint_wrong, province_field_missing, state_codes_dup, short_array]


@pytest.mark.parametrize("corrupt", _corrupt_cases(), ids=lambda f: f.__name__)
def test_damaged_geography_is_refused_and_the_running_game_is_kept(geo_save, tmp_path, corrupt):
    core, path = geo_save
    h0 = core.state.compute_state_hash()
    payload = _payload(path)
    corrupt(payload)
    bad = _write(tmp_path / "bad.sav", payload)
    with pytest.raises(SaveLoadError):
        load_simulation(bad)
    assert core.state.compute_state_hash() == h0
    core.step_week()  # the running game goes on
    assert np.isfinite(core.state.country_treasury).all()


def test_format_2_save_gets_its_fingerprint_on_load(geo_save, tmp_path):
    core, path = geo_save
    payload = _payload(path)
    del payload["geo_static_hash"]
    payload["__save_format__"] = 2
    loaded = load_simulation(_write(tmp_path / "v2.sav", payload))
    assert loaded.state.geo_static_hash == core.state.geo_static_hash
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    # ...but a format-2 save whose map tables were damaged is still refused (structural checks)
    a = _arr(payload, "province_kind"); a[0] = 7; _put(payload, "province_kind", a)
    with pytest.raises(SaveLoadError):
        load_simulation(_write(tmp_path / "v2bad.sav", payload))


def test_map_less_scenario_is_normal_but_stray_map_data_is_not(tmp_path):
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    core.step_week()
    path = save_simulation(core, tmp_path / "plain.sav")
    loaded = load_simulation(path)
    assert loaded.state.province_uid.shape[0] == 0 and loaded.state.geo_static_hash == ""
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    for key, val in (("geo_map_id", "earth_ne_10m_v1"), ("state_codes", ["X"]), ("geo_static_hash", "a" * 64)):
        payload = _payload(path)
        payload[key] = val
        with pytest.raises(SaveLoadError):
            load_simulation(_write(tmp_path / f"stray_{key}.sav", payload))
    # format 1 (before M4-1) without geography: fine; with geography: damaged
    payload = _payload(path)
    for k in regions.STATIC_GEO_FIELDS + ("province_region_id", "region_uid", "next_region_uid", "geo_map_id",
                                          "state_codes", "geo_static_hash"):
        payload.pop(k, None)
    payload["__save_format__"] = 1
    assert load_simulation(_write(tmp_path / "v1.sav", payload)).state.compute_state_hash() == core.state.compute_state_hash()
    payload["geo_map_id"] = "earth_ne_10m_v1"
    with pytest.raises(SaveLoadError):
        load_simulation(_write(tmp_path / "v1geo.sav", payload))


def test_land_province_in_a_sea_node_is_reported(geo_save):
    core, path = geo_save
    st = core.state
    errs = regions.geography_errors(st)
    assert errs == []
    sea_r = int(np.flatnonzero(st.region_node_type == NODE_TYPE_SEA_NODE)[0])
    land_p = int(np.flatnonzero(st.province_kind == 0)[0])
    saved = int(st.province_region_id[land_p])
    st.province_region_id[land_p] = sea_r
    assert any("육지/바다" in e for e in regions.geography_errors(st))
    st.province_region_id[land_p] = saved


def test_scenario_with_a_broken_geography_block_is_an_error_not_a_map_less_game(tmp_path):
    import json

    good = _scenario(tmp_path)
    sc = json.loads(good.read_text(encoding="utf-8"))
    cases = {
        "not_an_object": dict(sc, geography="assets/maps/earth"),
        "missing_folder": dict(sc, geography=dict(sc["geography"], geo_dir="no_such_map")),
        "wrong_map_id": dict(sc, geography=dict(sc["geography"], map_id="other_map")),
    }
    for name, data in cases.items():
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(regions.GeographyError):
            SimulationCore.load_scenario(p, seed=42)
    # damaged map table
    (tmp_path / "geo" / "earth_geo.json").write_bytes(b"\xff\xfe not json")
    with pytest.raises(regions.GeographyError):
        SimulationCore.load_scenario(good, seed=42)
    # no geography key at all: a normal scenario without a map
    plain = dict(sc)
    del plain["geography"]
    p = tmp_path / "plain.json"
    p.write_text(json.dumps(plain), encoding="utf-8")
    st = SimulationCore.load_scenario(p, seed=42).state
    assert st.province_uid.shape[0] == 0 and st.geo_map_id == "" and regions.geography_errors(st) == []
