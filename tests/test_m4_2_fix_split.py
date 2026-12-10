"""M42-004 / M42-005: a split carries the parent's law overrides, and anchored rows move with their province.

Codex audit: splitting province 468 off Goias with a C01 override on Goias left the new region on the
national law; buildings and pops had no anchors and every split was an unrecorded area share.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.constants import ANCHOR_SITE, ANCHOR_STATE_CENTROID, LAW_SLOT_SLAVERY
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.geo.regions import GeographyError, anchor_errors, split_region
from game.politics.registry import effective_law, registry

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
LEGAL, ABOLISHED = 0, 2


def _core():
    return SimulationCore.load_scenario(str(S1836), seed=42)


def _region(st, code):
    return st.region_code_to_idx[f"hist1836.{code}"]


def _provinces(st, r):
    return st.province_uid[st.province_region_id == r].tolist()


def _add_override(st, r, slot, value, since=0, until=-1):
    vals = {"lawovr_region_uid": int(st.region_uid[r]), "lawovr_slot": slot, "lawovr_value": value,
            "lawovr_authority": 2, "lawovr_basis": 1, "lawovr_since_week": since, "lawovr_until_week": until}
    for name, v in vals.items():
        arr = getattr(st, name)
        setattr(st, name, np.concatenate([arr, np.array([v], dtype=arr.dtype)]))


def _totals(st):
    return (int(st.pop_size.sum()), round(float(st.pop_cash.sum()), 4), int(st.bldg_id.shape[0]),
            round(float(st.region_stockpile.sum()), 4))


def test_goias_partial_split_inherits_the_override():
    core = _core()
    st = core.state
    r = _region(st, "BRZ_GOIAS")
    assert int(st.country_laws[st.region_owner_country_id[r], LAW_SLOT_SLAVERY]) != ABOLISHED  # 1836 Brazil: trade banned
    _add_override(st, r, LAW_SLOT_SLAVERY, ABOLISHED)
    rows = st.lawovr_region_uid.shape[0]
    new = split_region(st, r, [468])
    assert effective_law(st, r, LAW_SLOT_SLAVERY) == ABOLISHED
    assert effective_law(st, new, LAW_SLOT_SLAVERY) == ABOLISHED
    assert st.lawovr_region_uid.shape[0] == rows + 1
    k = int(np.flatnonzero(st.lawovr_region_uid == st.region_uid[new])[0])
    assert (int(st.lawovr_authority[k]), int(st.lawovr_basis[k]), int(st.lawovr_until_week[k])) == (2, 1, -1)
    assert st.geo_split_log[-1]["law_overrides_inherited"] == 1


def test_us_free_territory_split_keeps_abolition_with_its_period():
    core = _core()
    st = core.state
    r = _region(st, "USA_WISCONSIN_TERRITORY")
    assert effective_law(st, r, LAW_SLOT_SLAVERY) == ABOLISHED  # a free territory in a slave-holding republic
    k0 = int(np.flatnonzero(st.lawovr_region_uid == st.region_uid[r])[0])
    st.lawovr_until_week[k0] = 300  # a period must be inherited as it is
    new = split_region(st, r, _provinces(st, r)[:1])
    assert effective_law(st, new, LAW_SLOT_SLAVERY) == ABOLISHED
    k = int(np.flatnonzero(st.lawovr_region_uid == st.region_uid[new])[0])
    assert int(st.lawovr_until_week[k]) == 300 and int(st.lawovr_since_week[k]) == int(st.lawovr_since_week[k0])
    st.current_week = 300  # the period ends for both at the same week
    assert effective_law(st, r, LAW_SLOT_SLAVERY) == effective_law(st, new, LAW_SLOT_SLAVERY) == LEGAL


def test_buildings_follow_their_anchor_province_and_pops_fall_back_to_area():
    core = _core()
    st = core.state
    r = _region(st, "BRZ_GOIAS")
    b_in = np.flatnonzero(st.bldg_region_id == r)
    centre = int(st.bldg_anchor_uid[b_in[0]])
    assert set(st.bldg_anchor_uid[b_in].tolist()) == {centre} and set(st.bldg_anchor_kind[b_in].tolist()) == {ANCHOR_STATE_CENTROID}
    before = _totals(st)
    other = [u for u in _provinces(st, r) if u != centre]
    # splitting off provinces without the anchor: buildings stay
    new1 = split_region(st, r, other[:1])
    assert (st.bldg_region_id[b_in] == r).all()
    log = st.geo_split_log[-1]
    assert log["buildings_moved_by_anchor"] == 0 and log["buildings_kept_by_fallback"] == 0
    assert log["pops_split_by_area_fallback"] > 0 and log["pops_moved_by_anchor"] == 0
    # splitting off the anchor province: every building moves with it
    new2 = split_region(st, r, [centre])
    assert (st.bldg_region_id[b_in] == new2).all()
    assert st.geo_split_log[-1]["buildings_moved_by_anchor"] == len(b_in)
    for b in b_in.tolist():
        assert st.bldg_code_to_idx[(new2, st.bldg_idx_to_key[b])] == b
        assert (r, st.bldg_idx_to_key[b]) not in st.bldg_code_to_idx
    assert _totals(st) == before
    assert not anchor_errors(st)
    assert new1 != new2


def test_an_anchored_pop_cohort_moves_whole():
    core = _core()
    st = core.state
    r = _region(st, "BRZ_GOIAS")
    prov = _provinces(st, r)
    p = int(np.flatnonzero(st.pop_region_id == r)[0])
    st.pop_anchor_uid[p] = prov[0]
    st.pop_anchor_kind[p] = ANCHOR_SITE
    size, cash = int(st.pop_size[p]), float(st.pop_cash[p])
    n_p = st.pop_id.shape[0]
    new = split_region(st, r, prov[:1])
    assert int(st.pop_region_id[p]) == new and int(st.pop_size[p]) == size and float(st.pop_cash[p]) == cash
    assert st.geo_split_log[-1]["pops_moved_by_anchor"] == 1
    # the anchored cohort was not also split by area share
    new_rows = np.arange(n_p, st.pop_id.shape[0])
    assert (st.pop_anchor_uid[new_rows] == -1).all()


def test_split_save_and_next_ticks_stay_identical(tmp_path):
    core = _core()
    st = core.state
    r = _region(st, "BRZ_GOIAS")
    _add_override(st, r, LAW_SLOT_SLAVERY, ABOLISHED)
    split_region(st, r, [468])
    p = tmp_path / "split.sgs"
    save_simulation(core, p)
    other = load_simulation(p)
    assert other.state.geo_split_log == st.geo_split_log
    assert (other.state.bldg_anchor_uid == st.bldg_anchor_uid).all()
    for _ in range(5):
        core.step_week()
        other.step_week()
    assert other.state.compute_state_hash() == core.state.compute_state_hash()


def test_bad_anchors_are_refused(tmp_path):
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    reg = raw["regions"]
    reg[0]["buildings"][0]["anchor"]["province_uid"] = reg[1]["buildings"][0]["anchor"]["province_uid"]  # other state
    bad = tmp_path / "bad_anchor.json"
    bad.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(GeographyError, match="앵커"):
        SimulationCore.load_scenario(str(bad), seed=1)

    core = _core()
    core.state.pop_anchor_uid[0] = 999_999_999  # not a province
    core.state.pop_anchor_kind[0] = ANCHOR_SITE
    p = tmp_path / "bad_anchor.sgs"
    save_simulation(core, p)
    with pytest.raises(SaveLoadError):
        load_simulation(p)


def test_format_4_save_loads_without_anchors(tmp_path):
    import msgpack
    import zstandard as zstd

    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=3)
    core.step_week()
    path = save_simulation(core, tmp_path / "v5.sgs")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False, strict_map_key=False)
    payload["__save_format__"] = 4
    for k in ("bldg_anchor_uid", "bldg_anchor_kind", "pop_anchor_uid", "pop_anchor_kind", "geo_split_log"):
        del payload[k]
    old = tmp_path / "v4.sgs"
    old.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    loaded = load_simulation(old)
    assert (loaded.state.bldg_anchor_uid == -1).all() and (loaded.state.pop_anchor_uid == -1).all()
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


def test_only_the_1836_buildings_carry_anchors_and_old_hashes_ignore_them():
    for name in ("m1_scenario.json", "scenario_1957.json", "scenario_2035.json"):
        st = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1).state
        assert (st.bldg_anchor_uid == -1).all() and (st.pop_anchor_uid == -1).all()
    st = _core().state
    assert (st.bldg_anchor_uid >= 0).all() and (st.pop_anchor_uid == -1).all()
    _ = registry()
