"""FX-N02: a save written before map markers were saved gets them back only from a verified source."""

from __future__ import annotations

import shutil
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.core.engine import SimulationCore
from game.core.map_markers import restore_map_markers
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"


def _old_save(core, tmp_path, name="v4.sgs") -> Path:
    """Re-write a current save the way format 4 had it: no anchors, no split log, no markers."""
    path = save_simulation(core, tmp_path / "v5.sgs")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False, strict_map_key=False)
    payload["__save_format__"] = 4
    for k in ("bldg_anchor_uid", "bldg_anchor_kind", "pop_anchor_uid", "pop_anchor_kind", "geo_split_log",
              "map_markers"):
        payload.pop(k, None)
    old = tmp_path / name
    old.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return old


@pytest.fixture(scope="module")
def core1836():
    core = SimulationCore.load_scenario(str(S1836), seed=7)
    for _ in range(3):
        core.step_week()
    return core


def test_format4_1836_save_gets_its_markers_back(core1836, tmp_path):
    loaded = load_simulation(_old_save(core1836, tmp_path))
    assert len(loaded.state.map_markers) == len(core1836.state.map_markers) == 73
    assert loaded.state.map_markers == core1836.state.map_markers
    assert any("복원" in w and "scenario_1836.json" in w for w in loaded.load_warnings)
    # Nothing else was taken from the scenario: markers are display data outside the hash, and the
    # economy is the save's own. (The hash itself differs from core1836 only because format 4 had no
    # building anchors, which 1836 buildings carry and which the hash includes when present.)
    h = loaded.state.compute_state_hash()
    loaded.state.map_markers = []
    assert loaded.state.compute_state_hash() == h
    for name in ("pop_cash", "pop_size", "country_treasury", "bldg_owner_entity_id", "region_owner_country_id",
                 "country_laws"):
        assert np.array_equal(getattr(loaded.state, name), getattr(core1836.state, name)), name
    assert (loaded.state.bldg_anchor_uid == -1).all()  # format 4 had none


def test_a_save_that_already_has_markers_is_left_alone(core1836, tmp_path):
    loaded = load_simulation(save_simulation(core1836, tmp_path / "v5.sgs"))
    assert loaded.state.map_markers == core1836.state.map_markers
    assert not any("지도 표식" in w for w in loaded.load_warnings)


def test_map_less_saves_need_no_markers(tmp_path):
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=3)
    loaded = load_simulation(_old_save(core, tmp_path))
    assert loaded.state.map_markers == [] and not any("지도 표식" in w for w in loaded.load_warnings)


def test_no_verifiable_source_means_no_markers_and_a_warning(core1836, tmp_path):
    empty = tmp_path / "data_none"
    empty.mkdir()
    markers, notes = restore_map_markers(core1836.state, empty)
    assert markers == [] and "확인할 수 없어" in notes[0]


def test_two_matching_sources_is_ambiguous(core1836, tmp_path):
    d = tmp_path / "data_two"
    d.mkdir()
    shutil.copy(S1836, d / "a.json")
    shutil.copy(S1836, d / "b.json")
    markers, notes = restore_map_markers(core1836.state, d)
    assert markers == [] and "여럿" in notes[0]


def test_a_capital_whose_region_changed_hands_is_not_restored(core1836, tmp_path):
    st = core1836.state
    cap = next(m for m in st.map_markers if m["kind"] == "capital")
    r = st.region_idx_to_code.index(cap["region"])
    owner0 = int(st.region_owner_country_id[r])
    st.region_owner_country_id[r] = (owner0 + 1) % int(st.country_id.shape[0])
    try:
        markers, notes = restore_map_markers(st)
    finally:
        st.region_owner_country_id[r] = owner0
    assert cap not in markers and len(markers) == 72
    assert any("1개는" in n for n in notes)
