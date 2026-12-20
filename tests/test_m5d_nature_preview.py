"""M5-D nature placement preview (external tool, default OFF): rules checked on a synthetic DEM, no network."""
from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from tools import m5d_nature_preview as nat

PX_M = 10.0
N = 200  # 2 km square
WINDOW = 1500.0
CENTRE = (N / 2, N / 2)
ZONE = {"id": "synthetic", "koppen": "Cfb"}


def probes() -> dict:
    return nat.load_json(nat.PROBES_FILE)


def entry(cat: dict, eid: str) -> dict:
    return next(e for e in cat["entries"] if e["id"] == eid)


def synthetic_dem() -> np.ndarray:
    """West: sea at -5 m with a checkered 0 / 0.1 m shallow band; middle: flat 50 m land;
    east: a 45 degree ramp (10 m rise per 10 m cell)."""
    dem = np.full((N, N), 50.0)
    dem[:, :60] = -5.0
    shallow = dem[:, 60:70]
    yy, xx = np.indices(shallow.shape)
    shallow[:] = np.where((yy + xx) % 2 == 0, 0.0, 0.1)
    ramp = np.arange(N - 140, dtype=float) * PX_M
    dem[:, 140:] = 50.0 + ramp
    return dem


@pytest.fixture(scope="module")
def field():
    return nat.fields(synthetic_dem(), PX_M)


def test_probe_catalog_is_valid_and_not_the_56_models():
    cat = probes()
    entries = nat.validate_catalog(cat)
    assert len(entries) == cat["expected_entries"] == 8
    assert all(e["kind"] == "probe" for e in entries)
    assert [e["priority"] for e in entries] == sorted(e["priority"] for e in entries)
    held = [e for e in entries if e["dense_use"] == "hold"]
    assert [e["id"] for e in held] == ["probe.heavy_tree_hold"]


def test_catalog_rejects_fake_models_and_probe_files():
    cat = probes()
    bad = copy.deepcopy(cat)
    entry(bad, "probe.rock")["lod"]["lod0"] = {"path": "rock.glb"}
    with pytest.raises(ValueError, match="probe has no model files"):
        nat.validate_catalog(bad)
    bad = copy.deepcopy(cat)
    entry(bad, "probe.rock")["kind"] = "model"
    with pytest.raises(ValueError, match="lod0 and far"):
        nat.validate_catalog(bad)
    bad = copy.deepcopy(cat)
    bad["expected_entries"] = 56
    with pytest.raises(ValueError, match="expected 56"):
        nat.validate_catalog(bad)


def test_schema_file_documents_56_entries_and_rights():
    schema = json.loads((nat.PREVIEW / "nature_catalog.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["entries"]["items"] == {"$ref": "#/$defs/entry"}
    props = schema["$defs"]["entry"]["properties"]
    for key in ("lod", "rights", "dense_use", "climates", "slope_max_deg", "coast_m"):
        assert key in props


def test_held_entry_is_capped_but_keeps_its_own_footprint():
    e = entry(probes(), "probe.heavy_tree_hold")
    assert e["density_per_ha"] > nat.HOLD_MAX_PER_HA  # the catalog asks for dense use
    lim = nat.effective(e)
    assert lim["density_per_ha"] == nat.HOLD_MAX_PER_HA
    assert lim["far_cap_per_km2"] == nat.HOLD_FAR_CAP
    assert lim["spacing_m"] >= nat.HOLD_MIN_SPACING_M
    assert lim["footprint_m"] == e["spacing_m"]  # no clearing punched around it


FLAT_225HA = (1500.0, 10.0, 200)  # window m, px m, cells (2 km square)


def fir_only() -> list[dict]:
    return [entry(probes(), "probe.heavy_tree_hold")]


def pair_distances(pl: np.ndarray) -> np.ndarray:
    xy = np.column_stack([pl["x_m"], pl["y_m"]])
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    return d[np.triu_indices(len(xy), 1)]


def test_codex_control_flat_225ha_tongyeong_fir_only_seed0():
    """Codex review control: flat 225 ha, Tongyeong climate, fir only, seed 0 gave 68 (cap 56, pairs < 60 m)."""
    window, px, n = FLAT_225HA
    f = nat.fields(np.full((n, n), 50.0), px)
    zone = {"id": "flat", "koppen": "Cfa"}
    pl, stats = nat.place(zone, fir_only(), f, px, (n / 2, n / 2), window, 0)
    assert nat.hold_cap(window) == 56
    assert len(pl) <= 56 and float(len(pl)).is_integer()
    assert len(pl) == stats["probe.heavy_tree_hold"]["target"] == 56  # flat land fits the full cap
    assert pair_distances(pl).min() >= nat.HOLD_MIN_SPACING_M
    again, _ = nat.place(zone, fir_only(), f, px, (n / 2, n / 2), window, 0)
    assert pl.tobytes() == again.tobytes()
    bad = nat.violations(pl, fir_only(), f, px, (n / 2, n / 2), window, zone)
    assert bad == {k: 0 for k in bad}


@pytest.mark.parametrize("seed", [1, 2, 3, 42, 777, 1000])
def test_fir_rules_hold_for_many_seeds_with_all_entries(field, seed):
    entries = nat.validate_catalog(probes())
    pl, stats = nat.place(ZONE, entries, field, PX_M, CENTRE, WINDOW, seed)
    k = next(i for i, e in enumerate(entries) if e["id"] == "probe.heavy_tree_hold")
    firs = pl[pl["entry"] == k]
    assert 0 < len(firs) <= nat.hold_cap(WINDOW)
    assert pair_distances(firs).min() >= nat.HOLD_MIN_SPACING_M
    # crown radius 12 m: nothing placed after the fir has its centre closer than 12 m
    others = pl[pl["entry"] > k]
    d = np.hypot(others["x_m"][:, None] - firs["x_m"][None], others["y_m"][:, None] - firs["y_m"][None])
    assert d.min() >= entry(probes(), "probe.heavy_tree_hold")["crown_radius_m"] == 12
    # elevation, slope and water exclusion still apply to the fir
    bad = nat.violations(pl, entries, field, PX_M, CENTRE, WINDOW, ZONE)
    assert bad == {k2: 0 for k2 in bad}
    fir = entry(probes(), "probe.heavy_tree_hold")
    x0 = CENTRE[0] * PX_M - WINDOW / 2
    col = ((x0 + firs["x_m"]) / PX_M).astype(int)
    assert (col >= 60).all()  # never in the sea band
    assert (firs["slope"] <= fir["slope_max_deg"]).all()  # never on the 45 degree ramp


def test_fir_count_scales_with_allowed_area_and_stays_integer():
    window, px, n = FLAT_225HA
    dem = np.full((n, n), 50.0)
    dem[:, : n // 2] = 4000.0  # half of the window above the fir's 3,200 m ceiling
    f = nat.fields(dem, px)
    pl, stats = nat.place({"id": "half", "koppen": "Cfa"}, fir_only(), f, px, (n / 2, n / 2), window, 0)
    s = stats["probe.heavy_tree_hold"]
    allowed_ha = s["allowed_cells_window"] * px * px / 1e4
    assert len(pl) == s["target"] == int(np.floor(nat.HOLD_MAX_PER_HA * allowed_ha + 1e-9)) < 56
    assert (pl["elevation"] <= 3200).all()


def test_violation_check_catches_the_old_failure():
    """Negative control: placements like the reviewed build (68 firs, pairs 42 m apart) must be reported."""
    window, px, n = FLAT_225HA
    f = nat.fields(np.full((n, n), 50.0), px)
    dt = np.dtype([("entry", "i4"), ("x_m", "f8"), ("y_m", "f8"), ("elevation", "f8"), ("slope", "f8"),
                   ("scale", "f8"), ("yaw", "f8")])
    xs = np.r_[np.arange(66) % 11 * 130.0 + 40.0, 500.0, 542.4]
    ys = np.r_[np.arange(66) // 11 * 200.0 + 60.0, 1300.0, 1300.0]
    pl = np.array([(0, x, y, 50.0, 0.0, 1.0, 0.0) for x, y in zip(xs, ys)], dtype=dt)
    bad = nat.violations(pl, fir_only(), f, px, (n / 2, n / 2), window, {"id": "flat", "koppen": "Cfa"})
    assert bad["hold_count"] == 68 - 56
    assert bad["hold_spacing_pairs"] >= 1


def test_sea_mask_majority_fills_checkered_shallow_band(field):
    raw = synthetic_dem() < nat.SEA_LEVEL_M
    water = field["water"]
    assert water[:, :60].all()
    assert water[5:-5, 61:69].all()  # interior of the 0 / 0.1 m band
    assert not water[:, 75:].any()
    assert raw[:, :70].all()  # both band values are below sea level, the majority keeps them sea


def test_water_and_slope_exclusion(field):
    cat = probes()
    grass = entry(cat, "probe.grass_tuft")
    ok, removed = nat.suitability(grass, ZONE, field, PX_M)
    assert not ok[field["water"]].any()
    assert not ok[field["slope"] > grass["slope_max_deg"]].any()
    assert removed["water"] > 0 and removed["slope"] > 0
    assert ok[:, 90:130].all()  # flat land away from the shore


def test_dry_and_wet_climate_split(field):
    cat = probes()
    tree = entry(cat, "probe.broadleaf_tree")
    shrub = entry(cat, "probe.dry_shrub")
    tropical = entry(cat, "probe.tropical_tree")
    desert = {"id": "d", "koppen": "BWh"}
    assert not nat.suitability(tree, desert, field, PX_M)[0].any()
    assert not nat.suitability(tropical, desert, field, PX_M)[0].any()  # no automatic palms in deserts
    assert nat.suitability(shrub, desert, field, PX_M)[0].any()
    assert not nat.suitability(shrub, ZONE, field, PX_M)[0].any()


def test_placement_is_deterministic_and_has_no_violations(field):
    entries = nat.validate_catalog(probes())
    seed = nat.seed_of("synthetic", "catalog", "dem")
    a, stats = nat.place(ZONE, entries, field, PX_M, CENTRE, WINDOW, seed)
    b, _ = nat.place(ZONE, entries, field, PX_M, CENTRE, WINDOW, seed)
    assert a.size > 1000
    assert a.tobytes() == b.tobytes()
    c, _ = nat.place(ZONE, entries, field, PX_M, CENTRE, WINDOW, seed + 1)
    assert a.tobytes() != c.tobytes()
    bad = nat.violations(a, entries, field, PX_M, CENTRE, WINDOW, ZONE)
    assert bad == {k: 0 for k in bad}
    held = stats["probe.heavy_tree_hold"]
    assert held["held"] and held["placed"] <= nat.HOLD_MAX_PER_HA * (WINDOW / 100.0) ** 2


def test_far_view_respects_caps_with_one_call_per_entry(field):
    entries = nat.validate_catalog(probes())
    pl, _ = nat.place(ZONE, entries, field, PX_M, CENTRE, WINDOW, 7)
    keep, calls = nat.far_view(pl, entries, WINDOW)
    area = (WINDOW / 1000.0) ** 2
    ids = [c["entry"] for c in calls]
    assert len(ids) == len(set(ids))
    for c in calls:
        e = next(x for x in entries if x["id"] == c["entry"])
        assert c["instances"] <= int(nat.effective(e)["far_cap_per_km2"] * area)
        assert c["mesh"].startswith("(probe")
    assert int(keep.sum()) == sum(c["instances"] for c in calls)
    keep2, _ = nat.far_view(pl, entries, WINDOW)
    assert np.array_equal(keep, keep2)


def test_zones_cover_distinct_conditions_and_are_locked():
    zones = nat.load_json(nat.ZONES_FILE)["zones"]
    climates = {z["koppen"][:2] for z in zones}
    assert {"Cf", "Df", "BS", "As", "Cw"} <= climates
    assert any(z["id"] == "cusco_slope" for z in zones)
    for z in zones:
        assert len(z["tiles_sha256"]) == nat.MOSAIC ** 2, z["id"]
        assert set(z["tiles_sha256"]) == {f"{t[0]}/{t[1]}/{t[2]}" for t in nat.mosaic_tiles(z, 13)}
