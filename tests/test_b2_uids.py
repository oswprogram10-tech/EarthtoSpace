"""B2 Phase 3: permanent UIDs, FX-N01 region-order independence and the F-06 semantic hash.

Countries, pops and buildings carry permanent UIDs (regions already had region_uid); new entities get
the next UID and nothing is reused. A pop model 2 scenario is laid out in region-uid order, so listing
or numbering its regions differently gives bit-identical runs (FX-N01). The semantic hash visits
everything by UID and includes building owners (F-06); the official hash is not changed.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.ai import evaluate_all_ai_countries
from game.core.commands import ReleaseRegionCommand
from game.core.constants import OWNER_COUNTRY, OWNER_POP, encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.semantic_hash import compute_semantic_hash
from game.core.uids import country_uid_registry, country_uids
from game.population.lifecycle import _append_pop_cohort
from game.politics.independence import release_region_as_subject

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"


def _unique_positive(a: np.ndarray) -> bool:
    return a.size == np.unique(a).size and bool((a > 0).all())


@pytest.mark.parametrize("name", ["m1_scenario.json", "scenario_1957.json", "scenario_2035.json", "scenario_1836.json"])
def test_every_entity_has_a_permanent_uid(name):
    st = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1).state
    reg = country_uid_registry()
    assert st.country_uid.tolist() == [reg[c] for c in st.country_idx_to_code]
    for arr, nxt in ((st.country_uid, st.next_country_uid), (st.pop_uid, st.next_pop_uid), (st.bldg_uid, st.next_bldg_uid)):
        assert _unique_positive(arr) and nxt > arr.max()


def test_1836_pop_uids_are_the_scenario_ids():
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    st = SimulationCore.load_scenario(str(S1836), seed=1).state
    ids = sorted(p["id"] for r in raw["regions"] for p in r["pops"])
    assert st.pop_uid.tolist() == ids
    bids = sorted(b["id"] for r in raw["regions"] for b in r["buildings"])
    assert st.bldg_uid.tolist() == bids


def test_country_uids_do_not_depend_on_list_order():
    a, _ = country_uids(["USA", "ZZA", "AAB", "FRA"])
    b, w = country_uids(["AAB", "FRA", "ZZA", "USA"])
    assert dict(zip(["USA", "ZZA", "AAB", "FRA"], a.tolist())) == dict(zip(["AAB", "FRA", "ZZA", "USA"], b.tolist()))
    assert w and "AAB" in w[0]
    explicit, _ = country_uids(["USA"], [77])
    assert explicit.tolist() == [77]
    with pytest.raises(ValueError):
        country_uids(["USA", "FRA"], [5, 5])


def test_new_entities_get_new_uids_and_none_is_reused():
    core = SimulationCore.load_scenario(str(S1836), seed=1)
    st = core.state
    used = set(st.pop_uid.tolist())
    p = _append_pop_cohort(st, 0, 2, 0, 0, 0, 5, 10.0, 0.0, 10.0, 0.5, 0.0, 0.0)
    assert int(st.pop_uid[p]) not in used and int(st.pop_uid[p]) < st.next_pop_uid
    # a region split hands out new pop UIDs and the released country a new country UID
    pr = st.province_region_id[st.province_region_id >= 0]
    r = int(np.argmax(np.bincount(pr)))
    owner = int(st.region_owner_country_id[r])
    part = tuple(st.province_uid[st.province_region_id == r][:2].tolist())
    n_c, n_p = int(st.country_id.shape[0]), int(st.pop_id.shape[0])
    old_c = set(st.country_uid.tolist())
    res = release_region_as_subject(st, ReleaseRegionCommand(country_id=owner, region_ids=(), province_ids=part,
                                                             release_type="INDEPENDENT"))
    assert res is not None
    assert st.country_uid.shape[0] == n_c + 1 and int(st.country_uid[-1]) not in old_c
    new_p = st.pop_uid[n_p:]
    assert new_p.size > 0 and not (set(new_p.tolist()) & used)
    for arr, nxt in ((st.country_uid, st.next_country_uid), (st.pop_uid, st.next_pop_uid)):
        assert _unique_positive(arr) and nxt > arr.max()
    assert (np.diff(st.region_uid) > 0).all(), "the split-off region takes the next uid: order kept"
    for _ in range(2):
        core.step_week()


def _shuffled(tmp_path: Path, seed: int) -> Path:
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    rng = random.Random(seed)
    ids = [r["id"] for r in raw["regions"]]
    rng.shuffle(ids)
    for r, nid in zip(raw["regions"], ids):
        r["id"] = nid
    rng.shuffle(raw["regions"])
    raw["geography"] = {**raw["geography"], "geo_dir": str(ROOT / "assets" / "maps" / "earth")}
    out = tmp_path / f"shuffled_{seed}.json"
    out.write_text(json.dumps(raw), encoding="utf-8")
    return out


@pytest.mark.parametrize("ai", [True, False])
def test_fx_n01_region_order_does_not_change_a_b2_run(tmp_path, ai):
    a = SimulationCore.load_scenario(str(S1836), seed=42)
    b = SimulationCore.load_scenario(str(_shuffled(tmp_path, 5)), seed=42)
    assert list(a.state.region_idx_to_code) == list(b.state.region_idx_to_code)
    assert (np.diff(a.state.region_uid) > 0).all()
    for _ in range(30):
        for core in (a, b):
            if ai:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
            core.step_week()
        assert compute_semantic_hash(a.state) == compute_semantic_hash(b.state)
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


def test_f06_semantic_hash_sees_owners_the_official_hash_does_not():
    st = SimulationCore.load_scenario(str(S1836), seed=1).state
    sem, off = compute_semantic_hash(st), st.compute_state_hash()
    b = int(np.flatnonzero(st.bldg_owner_entity_id >> np.int64(56) == OWNER_POP)[0])
    keep = int(st.bldg_owner_entity_id[b])
    st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_COUNTRY, int(st.region_owner_country_id[st.bldg_region_id[b]]))
    assert compute_semantic_hash(st) != sem
    assert st.compute_state_hash() == off, "official hash definition unchanged (F-06 is a separate metric)"
    st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_POP, 10**6)  # dangling
    dangling = compute_semantic_hash(st)
    assert dangling not in (sem,)
    st.bldg_owner_entity_id[b] = keep
    assert compute_semantic_hash(st) == sem


def test_semantic_hash_ignores_row_layout():
    st = SimulationCore.load_scenario(str(S1836), seed=1).state
    sem = compute_semantic_hash(st)
    # swap two pop rows and fix every reference to them: same world, different layout
    i, j = 3, 700
    for name in ("pop_id", "pop_uid", "pop_region_id", "pop_profession", "pop_culture", "pop_religion", "pop_generation",
                 "pop_size", "pop_cash", "pop_wealth", "pop_sol", "pop_literacy", "pop_radical_ratio",
                 "pop_loyalist_ratio", "pop_residency_years"):
        arr = getattr(st, name)
        arr[[i, j]] = arr[[j, i]]
    ids = st.bldg_owner_entity_id
    for x, y in ((i, j), (j, i)):
        m = ids == encode_owner_entity_id(OWNER_POP, x)
        ids[m] = -7 - y
    for y in (i, j):
        ids[ids == -7 - y] = encode_owner_entity_id(OWNER_POP, y)
    assert compute_semantic_hash(st) == sem


def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> None:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))


def test_uids_survive_save_and_old_saves_get_them(tmp_path):
    core = SimulationCore.load_scenario(str(S1836), seed=3)
    for _ in range(2):
        core.step_week()
    p = save_simulation(core, tmp_path / "s.e2s")
    back = load_simulation(p).state
    for name in ("country_uid", "pop_uid", "bldg_uid", "region_uid"):
        np.testing.assert_array_equal(getattr(back, name), getattr(core.state, name))
    assert (back.next_pop_uid, back.next_country_uid) == (core.state.next_pop_uid, core.state.next_country_uid)
    old = _payload(p)
    for k in ("country_uid", "pop_uid", "bldg_uid", "next_country_uid", "next_pop_uid", "next_bldg_uid"):
        old.pop(k)
    _write(tmp_path / "damaged6.e2s", old)
    with pytest.raises(SaveLoadError):  # format 6 must carry them: missing = damaged, not old
        load_simulation(tmp_path / "damaged6.e2s")
    old["__save_format__"] = 5
    _write(tmp_path / "old.e2s", old)
    mig = load_simulation(tmp_path / "old.e2s").state
    np.testing.assert_array_equal(mig.country_uid, core.state.country_uid)
    np.testing.assert_array_equal(mig.bldg_uid, core.state.bldg_uid)
    assert _unique_positive(mig.pop_uid)


@pytest.mark.parametrize("damage", ["duplicate_pop_uid", "zero_country_uid", "stale_next", "region_order"])
def test_broken_uids_are_refused(tmp_path, damage):
    core = SimulationCore.load_scenario(str(S1836), seed=3)
    core.step_week()
    p = save_simulation(core, tmp_path / "s.e2s")
    pl = _payload(p)

    def arr(name):
        a = pl[name]
        return np.frombuffer(a["data"], dtype=np.dtype(a["dtype"])).reshape(a["shape"]).copy()

    def put(name, a):
        pl[name] = {**pl[name], "data": a.tobytes()}

    if damage == "duplicate_pop_uid":
        a = arr("pop_uid"); a[5] = a[4]; put("pop_uid", a)
    elif damage == "zero_country_uid":
        a = arr("country_uid"); a[0] = 0; put("country_uid", a)
    elif damage == "stale_next":
        pl["next_pop_uid"] = int(arr("pop_uid").max())
    else:
        a = arr("region_uid"); a[[0, 1]] = a[[1, 0]]; put("region_uid", a)
    _write(tmp_path / "bad.e2s", pl)
    with pytest.raises(SaveLoadError):
        load_simulation(tmp_path / "bad.e2s")
