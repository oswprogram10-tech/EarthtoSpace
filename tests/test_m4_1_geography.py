"""M4-1 simulation-side geography: map binding, permanent uids, split states, province release,
graph changes and save compatibility (docs/m4_1_plan.md section 3)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core.commands import ReleaseRegionCommand
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.snapshot import StateSnapshot
from game.core.state_diff import build_state_diff
from game.economy import logistics as L
from game.geo import graph, regions
from game.geo.fixtures import write_synthetic_geo
from game.geo.schema import UID_SEA_MIN
from game.politics.independence import release_region_as_subject

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import bench_scale  # noqa: E402

N_LAND = 4  # land regions, one synthetic state each (ST_k_W: 4 provinces)


def _scenario(tmp_path: Path) -> Path:
    geo = write_synthetic_geo(tmp_path / "geo")
    sc = bench_scale.make_scenario(N_LAND, 2, True)
    land_codes = [r["code"] for r in sc["regions"]]
    sea_tpl = copy.deepcopy(sc["regions"][0])
    for k in ("buildings", "pops", "stockpiles"):
        sea_tpl[k] = [] if k != "stockpiles" else {}
    sea_tpl.update({"node_type": "SEA_NODE"})
    for i, sea in enumerate((0, 3)):
        r = copy.deepcopy(sea_tpl)
        r.update({"id": N_LAND + i, "code": f"sea_{sea}", "name": f"Sea {sea}"})
        sc["regions"].append(r)
    e_tpl = copy.deepcopy(sc["edges"][0])
    next_id = max(int(e["id"]) for e in sc["edges"]) + 1
    for k, (a, b) in enumerate(((land_codes[0], "sea_0"), (land_codes[-1], "sea_3"))):
        sc["edges"].append(dict(e_tpl, id=next_id + k, **{"from": a, "to": b, "route_type": "SEA_CONVOY"}))
    sc["regions"][1]["uid"] = 777_000  # one explicit uid, the rest derived from codes
    sc["geography"] = {
        "map_id": geo.map_id,
        "geo_dir": "geo",
        "region_states": {code: [f"ST_{k}_W"] for k, code in enumerate(land_codes)},
        "region_provinces": {"sea_0": [UID_SEA_MIN], "sea_3": [UID_SEA_MIN + 3]},
    }
    p = tmp_path / "geo_scenario.json"
    p.write_text(json.dumps(sc), encoding="utf-8")
    return p


def _totals(st) -> tuple[int, float, np.ndarray, float]:
    return (int(st.pop_size.sum()), float(st.pop_cash.sum()), st.region_stockpile.sum(axis=0), float(st.total_system_money()))


def test_binding_fills_province_arrays_and_uids(tmp_path):
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    st = core.state
    assert st.province_uid.shape[0] == 36 and st.geo_map_id.startswith("synthetic")
    assert int(st.region_uid[1]) == 777_000 and np.unique(st.region_uid).size == st.region_uid.size
    for k in range(N_LAND):
        assert int(np.count_nonzero(st.province_region_id == k)) == 4
    assert int(st.province_region_id[st.province_uid == UID_SEA_MIN][0]) == N_LAND
    snap = StateSnapshot.from_state(st)
    assert np.array_equal(snap.province_region_id, st.province_region_id) and not snap.province_region_id.flags.writeable
    frame = build_state_diff(core, player_country_id=0).render_frame
    assert np.array_equal(frame.province_region_index, st.province_region_id)


def test_binding_rejects_bad_geography(tmp_path):
    p = _scenario(tmp_path)
    sc = json.loads(p.read_text(encoding="utf-8"))
    sc["geography"]["region_provinces"]["sea_0"] = [1]  # land province on a sea node
    p.write_text(json.dumps(sc), encoding="utf-8")
    with pytest.raises(regions.GeographyError):
        SimulationCore.load_scenario(p, seed=42)


def test_every_region_and_pop_array_has_a_split_rule():
    assert set(regions.region_group_fields()) == regions.REGION_COPY | regions.REGION_ZERO | regions.REGION_SHARE | regions.REGION_SPECIAL
    assert set(regions.pop_group_fields()) == regions.POP_COPY | regions.POP_ZERO | regions.POP_SHARE | regions.POP_SPECIAL


def test_split_conserves_people_money_goods_and_keeps_running(tmp_path):
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    for _ in range(3):
        core.step_week()
    st = core.state
    before = _totals(st)
    n_r, n_e = int(st.region_id.shape[0]), int(st.edge_id.shape[0])
    part = st.province_uid[st.province_region_id == 1][:1].tolist()
    new_r = regions.split_region(st, 1, part)
    assert new_r == n_r and int(st.region_id.shape[0]) == n_r + 1
    after = _totals(st)
    assert after[0] == before[0]
    assert after[1] == pytest.approx(before[1], rel=1e-12)
    assert np.allclose(after[2], before[2], rtol=1e-12)
    assert after[3] == pytest.approx(before[3], rel=1e-12)
    assert int(st.pop_size[st.pop_region_id == new_r].sum()) > 0
    assert graph.find_edge(st, 1, new_r) == n_e  # linked to the parent
    hops, length = L.build_region_path_tables(st)
    assert int(length[0, new_r]) >= 1  # reachable through the graph (market and logistics connection)
    for _ in range(4):
        core.step_week()
    assert np.isfinite(core.state.country_treasury).all()
    assert core.state.total_system_money() == pytest.approx(after[3], rel=1e-9)


def test_split_is_deterministic(tmp_path):
    p = _scenario(tmp_path)
    hashes = []
    for _ in range(2):
        core = SimulationCore.load_scenario(p, seed=7)
        core.step_week()
        regions.split_region(core.state, 2, core.state.province_uid[core.state.province_region_id == 2][:2].tolist())
        for _ in range(3):
            core.step_week()
        hashes.append(core.state.compute_state_hash())
    assert hashes[0] == hashes[1]


def test_split_rejects_bad_requests(tmp_path):
    st = SimulationCore.load_scenario(_scenario(tmp_path), seed=42).state
    whole = st.province_uid[st.province_region_id == 0].tolist()
    with pytest.raises(regions.GeographyError):
        regions.split_region(st, 0, whole)  # nothing left behind
    with pytest.raises(regions.GeographyError):
        regions.split_region(st, 0, st.province_uid[st.province_region_id == 1][:1].tolist())  # not its province
    with pytest.raises(regions.GeographyError):
        regions.split_region(st, 0, [0x7FFF00])  # not on the map


def test_release_by_province_splits_then_releases(tmp_path):
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    core.step_week()
    st = core.state
    owner = int(st.region_owner_country_id[0])
    money_before = st.total_system_money()
    part = tuple(st.province_uid[st.province_region_id == 0][:2].tolist())
    res = release_region_as_subject(st, ReleaseRegionCommand(country_id=owner, region_ids=(), province_ids=part, release_type="INDEPENDENT"))
    assert res is not None
    new_r = res["region_ids"][0]
    assert int(st.region_owner_country_id[new_r]) == res["new_country_id"]
    assert int(st.region_owner_country_id[0]) == owner
    assert set(st.province_uid[st.province_region_id == new_r].tolist()) == set(part)
    assert 0 <= int(st.region_market_id[new_r]) < int(st.market_id.shape[0])
    assert st.total_system_money() == pytest.approx(money_before, rel=1e-12)
    for _ in range(3):
        core.step_week()
    assert np.isfinite(core.state.country_treasury).all()
    # Someone else's province: refused with no change
    n_r = int(st.region_id.shape[0])
    other = tuple(st.province_uid[st.province_region_id == 3][:1].tolist())
    assert int(st.region_owner_country_id[3]) != owner
    assert release_region_as_subject(st, ReleaseRegionCommand(country_id=owner, region_ids=(), province_ids=other)) is None
    assert int(st.region_id.shape[0]) == n_r


def test_canal_open_close_changes_paths(tmp_path):
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    st = core.state
    canal = {"code": "canal.synthetic", "sea_a": UID_SEA_MIN, "sea_b": UID_SEA_MIN + 3}
    s0, s3 = N_LAND, N_LAND + 1
    _, length = L.build_region_path_tables(st)
    long_way = int(length[s0, s3])
    assert long_way > 1
    e = graph.open_canal(st, canal)
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s3]) == 1
    core.step_week()
    assert graph.close_canal(st, canal) == e
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s3]) == long_way
    assert graph.open_canal(st, canal) == e  # re-opening reuses the same edge
    core.step_week()


def test_save_restore_with_geography_and_split(tmp_path):
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    core.step_week()
    regions.split_region(core.state, 1, core.state.province_uid[core.state.province_region_id == 1][:1].tolist())
    path = save_simulation(core, tmp_path / "geo.sav")
    loaded = load_simulation(path)
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    assert np.array_equal(loaded.state.region_uid, core.state.region_uid)
    loaded.step_week()
    core.step_week()
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


def test_old_save_without_geography_fields_loads(tmp_path):
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    core.step_week()
    path = save_simulation(core, tmp_path / "new.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    for k in [k for k in payload if k.startswith("province_") or k in ("region_uid", "next_region_uid", "geo_map_id", "state_codes")]:
        del payload[k]
    payload["__save_format__"] = 1
    old = tmp_path / "old.sav"
    old.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    loaded = load_simulation(old)
    assert np.array_equal(loaded.state.region_uid, core.state.region_uid)  # same uids as a fresh load
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


def test_graph_add_edge_validates_and_appends(tmp_path):
    st = SimulationCore.load_scenario(_scenario(tmp_path), seed=42).state
    n_e = int(st.edge_id.shape[0])
    with pytest.raises(graph.GraphChangeError):
        graph.add_edge(st, 0, 0, 0, delta_v=0.0, capacity_max=1.0)
    with pytest.raises(graph.GraphChangeError):
        graph.add_edge(st, 0, 1, 0, delta_v=-1.0, capacity_max=1.0)
    e = graph.add_edge(st, 0, 2, 0, delta_v=0.1, capacity_max=5.0)
    assert e == n_e and int(st.edge_id[e]) == int(st.edge_id[:n_e].max()) + 1
    assert all(getattr(st, f).shape[0] == n_e + 1 for f in ("edge_from_region", "edge_capacity_used", "edge_delta_v"))
    graph.set_edge_capacity(st, e, 0.0)
    assert float(st.edge_capacity_max[e]) == 0.0


def _rejected_unchanged(core, cmd):
    st = core.state
    h0 = st.compute_state_hash()
    money0 = st.total_system_money()
    sizes0 = {name: getattr(st, name).shape for name in ("region_id", "pop_id", "edge_id", "country_id", "market_id")}
    prov0 = st.province_region_id.copy()
    core.enqueue_commands([cmd])
    assert core.apply_pending_commands() == []
    assert [r for _, r in core.last_command_rejections] == ["INVALID_REGION_RELEASE"]
    st = core.state
    assert st.compute_state_hash() == h0
    assert st.total_system_money() == money0
    assert {name: getattr(st, name).shape for name in sizes0} == sizes0
    assert np.array_equal(st.province_region_id, prov0)


def test_refused_mixed_release_changes_nothing(tmp_path):
    """A01 (Codex repro): every owned region plus one province of region 0 -> refused, and no split
    may be left behind (the region count used to go 6 -> 7 and the hash changed)."""
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    st = core.state
    owner = 0
    owned = tuple(int(r) for r in np.flatnonzero(st.region_owner_country_id == owner))
    assert owned == (0, 1, 4, 5)
    prov = (int(st.province_uid[st.province_region_id == 0][0]),)
    _rejected_unchanged(core, ReleaseRegionCommand(country_id=owner, region_ids=owned, province_ids=prov, release_type="INDEPENDENT"))
    # Own provinces split from two regions plus a province of a foreign region: refused before any split
    mine = tuple(st.province_uid[st.province_region_id == 0][:1].tolist() + st.province_uid[st.province_region_id == 1][:1].tolist())
    foreign = tuple(st.province_uid[st.province_region_id == 3][:1].tolist())
    _rejected_unchanged(core, ReleaseRegionCommand(country_id=owner, region_ids=(), province_ids=mine + foreign))
    # An owned region together with a region of another country: refused as a whole
    _rejected_unchanged(core, ReleaseRegionCommand(country_id=owner, region_ids=(1, 3)))
    # Out-of-range region id
    _rejected_unchanged(core, ReleaseRegionCommand(country_id=owner, region_ids=(1, 999)))


def test_duplicate_region_ids_count_once(tmp_path):
    """A01: region_ids=(1, 1) releases region 1 once; the overlord's bureaucracy relief is applied once."""
    core_a = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    core_b = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    res_a = release_region_as_subject(core_a.state, ReleaseRegionCommand(country_id=0, region_ids=(1,)))
    res_b = release_region_as_subject(core_b.state, ReleaseRegionCommand(country_id=0, region_ids=(1, 1, 1)))
    assert res_a is not None and res_b is not None
    assert res_b["region_ids"] == (1,)
    assert core_a.state.compute_state_hash() == core_b.state.compute_state_hash()


def test_release_whole_region_plus_its_own_province_needs_no_split(tmp_path):
    """A province inside a region that is released whole is already covered: no extra split."""
    core = SimulationCore.load_scenario(_scenario(tmp_path), seed=42)
    st = core.state
    n_r = int(st.region_id.shape[0])
    prov = (int(st.province_uid[st.province_region_id == 1][0]),)
    res = release_region_as_subject(st, ReleaseRegionCommand(country_id=0, region_ids=(1,), province_ids=prov))
    assert res is not None and res["region_ids"] == (1,)
    assert int(st.region_id.shape[0]) == n_r
