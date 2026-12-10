"""B2 Phase 5: save format 6 for pop model 2 states (design 11.8.5 / 11.8.6).

Round trip and next-tick equality, atomic refusal of damaged saves, old formats load on the legacy pop
model without being reclassified, saves of different scenarios load independently, a save made after
a region split and a released country round-trips, and dangling references are refused. The weekly
ledgers are audit records and are not saved. Old owner references are kept as they are (no automatic
relocation of an owner to another cohort).
"""

from __future__ import annotations

from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.ai import evaluate_all_ai_countries
from game.core.commands import ReleaseRegionCommand
from game.core.constants import OWNER_POP, decode_owner_entity_id, encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.persistence import SAVE_FORMAT_VERSION, SaveLoadError, load_simulation, save_simulation
from game.core.semantic_hash import compute_semantic_hash
from game.politics.independence import release_region_as_subject
from game.population import income_ledger as IL
from game.population import movement_ledger as M

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"


def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> Path:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _arr(pl: dict, name: str) -> np.ndarray:
    a = pl[name]
    return np.frombuffer(a["data"], dtype=np.dtype(a["dtype"])).reshape(a["shape"]).copy()


def _put(pl: dict, name: str, a: np.ndarray) -> None:
    pl[name] = {**pl[name], "data": a.tobytes()}


def _step(core: SimulationCore, weeks: int, ai: bool = True) -> None:
    for _ in range(weeks):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()


@pytest.fixture(scope="module")
def running() -> SimulationCore:
    core = SimulationCore.load_scenario(str(S1836), seed=42)
    _step(core, 8)
    return core


def test_round_trip_and_next_ticks_match(running, tmp_path):
    p = save_simulation(running, tmp_path / "b2.sav")
    pl = _payload(p)
    assert pl["__save_format__"] == SAVE_FORMAT_VERSION == 6
    assert pl["pop_model_version"] == 2 and pl["__politics_model_version__"] == 1
    assert not any(k.startswith("_pop_moves") or k.startswith("_income") for k in pl), "ledgers are not saved"
    back = load_simulation(p)
    a, b = running.state, back.state
    assert b.compute_state_hash() == a.compute_state_hash()
    assert compute_semantic_hash(b) == compute_semantic_hash(a)
    import copy

    fork = copy.deepcopy(running)
    _step(fork, 3)
    _step(back, 3)
    assert back.state.compute_state_hash() == fork.state.compute_state_hash()
    assert M.check(back.state) == [] and IL.check(back.state) == [], "ledgers rebuild from the first week"


@pytest.mark.parametrize("damage", ["pop_model", "politics_newer", "missing_pop_uid", "dangling_owner", "region_out"])
def test_damaged_b2_saves_are_refused_atomically(running, tmp_path, damage):
    h = running.state.compute_state_hash()
    p = save_simulation(running, tmp_path / "ok.sav")
    pl = _payload(p)
    if damage == "pop_model":
        pl["pop_model_version"] = 3
    elif damage == "politics_newer":
        pl["__politics_model_version__"] = 99
    elif damage == "missing_pop_uid":
        del pl["pop_uid"]
    elif damage == "dangling_owner":
        own = _arr(pl, "bldg_owner_entity_id")
        b = int(np.flatnonzero((own >> np.int64(56)) == OWNER_POP)[0])
        own[b] = encode_owner_entity_id(OWNER_POP, int(_arr(pl, "pop_id").shape[0]) + 5)
        _put(pl, "bldg_owner_entity_id", own)
    else:
        r = _arr(pl, "pop_region_id")
        r[0] = 10_000
        _put(pl, "pop_region_id", r)
    with pytest.raises(SaveLoadError):
        load_simulation(_write(tmp_path / "bad.sav", pl))
    assert running.state.compute_state_hash() == h, "a refused load changes nothing"


def test_pre_b2_1836_save_stays_on_the_legacy_pop_model(running, tmp_path):
    pl = _payload(save_simulation(running, tmp_path / "s.sav"))
    pl["__save_format__"] = 5
    for k in ("pop_model_version", "country_uid", "pop_uid", "bldg_uid", "next_country_uid", "next_pop_uid",
              "next_bldg_uid", "__politics_model_version__"):
        del pl[k]
    prof = _arr(pl, "pop_profession")
    core = load_simulation(_write(tmp_path / "v5.sav", pl))
    st = core.state
    assert st.pop_model_version == 1, "an old save is not reclassified or switched to pop v2 on load"
    np.testing.assert_array_equal(st.pop_profession, prof)
    assert (st.pop_uid > 0).all() and np.unique(st.pop_uid).size == st.pop_uid.size
    _step(core, 2, ai=False)
    assert M.check(st) == []


def test_saves_of_different_scenarios_load_independently(running, tmp_path):
    other = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1957.json"), seed=1)
    _step(other, 3)
    p1 = save_simulation(running, tmp_path / "a.sav")
    p2 = save_simulation(other, tmp_path / "b.sav")
    want = (running.state.compute_state_hash(), other.state.compute_state_hash())
    got = []
    for p in (p1, p2, p1, p2):
        got.append(load_simulation(p).state.compute_state_hash())
    assert got == [want[0], want[1], want[0], want[1]]
    assert load_simulation(p2).state.pop_model_version == 1


def test_save_after_split_and_new_country(tmp_path):
    core = SimulationCore.load_scenario(str(S1836), seed=9)
    _step(core, 2, ai=False)
    st = core.state
    pr = st.province_region_id[st.province_region_id >= 0]
    r = int(np.argmax(np.bincount(pr)))
    part = tuple(st.province_uid[st.province_region_id == r][:2].tolist())
    res = release_region_as_subject(st, ReleaseRegionCommand(country_id=int(st.region_owner_country_id[r]), region_ids=(),
                                                             province_ids=part, release_type="INDEPENDENT"))
    assert res is not None
    back = load_simulation(save_simulation(core, tmp_path / "split.sav"))
    assert back.state.compute_state_hash() == st.compute_state_hash()
    assert compute_semantic_hash(back.state) == compute_semantic_hash(st)
    import copy

    fork = copy.deepcopy(core)
    _step(fork, 2, ai=False)
    _step(back, 2, ai=False)
    assert back.state.compute_state_hash() == fork.state.compute_state_hash()


def test_old_owner_references_are_kept_as_they_are(running, tmp_path):
    pl = _payload(save_simulation(running, tmp_path / "s.sav"))
    own = _arr(pl, "bldg_owner_entity_id")
    breg = _arr(pl, "bldg_region_id")
    preg = _arr(pl, "pop_region_id")
    b = int(np.flatnonzero((own >> np.int64(56)) == OWNER_POP)[0])
    foreign = int(np.flatnonzero(preg != breg[b])[0])  # a real cohort of another region: valid, unusual
    own[b] = encode_owner_entity_id(OWNER_POP, foreign)
    _put(pl, "bldg_owner_entity_id", own)
    pl["__save_format__"] = 5
    st = load_simulation(_write(tmp_path / "old_owner.sav", pl)).state
    assert decode_owner_entity_id(int(st.bldg_owner_entity_id[b])) == (OWNER_POP, foreign)
