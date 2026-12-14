"""RE-C (M4-1-REGION-EDIT-01): independent end-to-end checks of the player's region split / rename.

Written against the contract only (game/geo/region_edit.py reason codes, game/core/commands.py,
docs/tasks/RE-C_verify.md), not against any implementation:

* a command is queued with ``core.enqueue_commands`` and handled by ``apply_pending_commands`` (state
  checks right at the command) or ``step_week`` (flow checks);
* a refusal is read from ``core.last_command_rejections`` as ``(command, "REGION_EDIT_<code>")``;
* ``core.set_player_country(cid)`` (default -1 = no player) decides who may edit.

Choices are deterministic: regions are walked in ascending ``region_uid`` and provinces in ascending uid.
Nothing here is loosened to pass; the tests fail until the feature exists.
"""

from __future__ import annotations

import hashlib
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.commands import RenameRegionCommand, SplitRegionCommand
from game.core.constants import NODE_TYPE_EARTH_STATE, ROUTE_TYPE_LAND_RAIL
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.geo import region_edit as re_
from game.geo.schema import load_geo

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
S1836, S1957, S2035 = (DATA / f"scenario_{y}.json" for y in (1836, 1957, 2035))
GEO_DIR = ROOT / "assets" / "maps" / "earth"
SEED = 42


def _reason(code: str) -> str:
    return f"REGION_EDIT_{code}"


# --------------------------------------------------------------------------- map helpers
@pytest.fixture(scope="module")
def geo():
    g, _ = load_geo(GEO_DIR, check_pixels=False)
    return g


def _core(path: Path = S1836, player: int | None = None) -> SimulationCore:
    core = SimulationCore.load_scenario(str(path), seed=SEED)
    if player is not None:
        core.set_player_country(player)
    return core


def _land_regions(st) -> list[int]:
    """Land (Earth state) region indexes in ascending region uid."""
    idx = [int(r) for r in np.flatnonzero(st.region_node_type == NODE_TYPE_EARTH_STATE)]
    return sorted(idx, key=lambda r: int(st.region_uid[r]))


def _provinces(st, r: int) -> list[int]:
    return sorted(int(u) for u in st.province_uid[st.province_region_id == r])


def _neighbor_uids(geo, uid: int) -> set[int]:
    d = int(geo.dense_of([uid])[0])
    assert d >= 0, f"province {uid} not on the map"
    return {int(geo.province_uid[j]) for j in geo.neighbor_idx[geo.neighbor_ptr[d]:geo.neighbor_ptr[d + 1]]}


def _connected(geo, uids) -> bool:
    todo = set(int(u) for u in uids)
    if not todo:
        return False
    seen, stack = set(), [min(todo)]
    while stack:
        u = stack.pop()
        if u in seen:
            continue
        seen.add(u)
        stack.extend((_neighbor_uids(geo, u) & todo) - seen)
    return seen == todo


def _regions_touch(geo, st, a: int, b: int) -> bool:
    pb = set(_provinces(st, b))
    return any(_neighbor_uids(geo, u) & pb for u in _provinces(st, a))


# --------------------------------------------------------------------------- deterministic 1836 choice
@dataclass(frozen=True)
class Case:
    player: int
    region_uid: int
    moved: tuple[int, ...]  # connected proper subset, remainder connected too
    expected: tuple[int, ...]  # every province of the region
    split_name: str
    other_own_uid: int  # another own land region (names / duplicate checks), -1 when none
    foreign_region_uid: int  # land region of another country with >= 2 provinces
    foreign_moved: tuple[int, ...]
    foreign_province: int  # a province that is not in the chosen region
    gap_region_uid: int  # own region with two provinces that do not touch (disconnected selection)
    gap_moved: tuple[int, ...]
    gap_expected: tuple[int, ...]


def _pick_case(st, geo) -> Case:
    lands = _land_regions(st)
    owner = lambda r: int(st.region_owner_country_id[r])  # noqa: E731

    def gap_for(c: int):
        for r in lands:
            if owner(r) != c:
                continue
            ps = _provinces(st, r)
            if len(ps) < 3:
                continue
            for i, a in enumerate(ps):
                for b in ps[i + 1:]:
                    if b not in _neighbor_uids(geo, a):
                        return r, (a, b), tuple(ps)
        return None

    for r in lands:
        ps = _provinces(st, r)
        if len(ps) < 2 or not _connected(geo, ps):
            continue
        keep = next((p for p in ps if _connected(geo, set(ps) - {p})), None)
        if keep is None:
            continue
        c = owner(r)
        gap = gap_for(c)
        if gap is None:
            continue
        others = [x for x in lands if owner(x) == c and x != r]
        foreign = [x for x in lands if owner(x) != c and len(_provinces(st, x)) >= 2]
        if not foreign:
            continue
        fr = foreign[0]
        fp = _provinces(st, fr)
        other_prov = next(u for u in fp)
        return Case(
            player=c, region_uid=int(st.region_uid[r]), moved=(keep,), expected=tuple(ps),
            split_name="새 경기", other_own_uid=int(st.region_uid[others[0]]) if others else -1,
            foreign_region_uid=int(st.region_uid[fr]), foreign_moved=(fp[0],),
            foreign_province=other_prov, gap_region_uid=int(st.region_uid[gap[0]]),
            gap_moved=gap[1], gap_expected=gap[2],
        )
    raise AssertionError("no suitable 1836 region found: the scenario data changed")


@pytest.fixture(scope="module")
def case(geo) -> Case:
    return _pick_case(SimulationCore.load_scenario(str(S1836), seed=SEED).state, geo)


def test_case_choice_is_deterministic_and_real(geo, case):
    """The selector itself (needs no feature): same pick twice, a real connected proper subset."""
    again = _pick_case(SimulationCore.load_scenario(str(S1836), seed=SEED).state, geo)
    assert again == case
    st = _core().state
    r = int(np.flatnonzero(st.region_uid == case.region_uid)[0])
    assert int(st.region_owner_country_id[r]) == case.player
    assert list(case.expected) == _provinces(st, r)
    assert set(case.moved) < set(case.expected) and _connected(geo, case.moved)
    assert _connected(geo, set(case.expected) - set(case.moved))
    a, b = case.gap_moved
    assert b not in _neighbor_uids(geo, a)  # really apart
    assert case.foreign_province not in case.expected


def _split(case: Case, **kw) -> SplitRegionCommand:
    args = dict(country_id=case.player, region_uid=case.region_uid, province_uids=case.moved,
                expected_province_uids=case.expected, new_region_name=case.split_name)
    args.update(kw)
    return SplitRegionCommand(**args)


# --------------------------------------------------------------------------- state ledger
def _ledger(st) -> dict:
    n_c = int(st.country_id.shape[0])
    pop_by_c = np.bincount(st.region_owner_country_id[st.pop_region_id], weights=st.pop_size, minlength=n_c)
    return {
        "hash": st.compute_state_hash(),
        "n_regions": int(st.region_id.shape[0]),
        "region_uid": st.region_uid.copy(),
        "codes": list(st.region_idx_to_code),
        "prov_uid": st.province_uid.copy(),
        # sea / lake provinces have region -1: map them to -1, not region_uid[-1] (the last region, which a split changes)
        "prov_region_uid": np.where(st.province_region_id >= 0, st.region_uid[np.maximum(st.province_region_id, 0)], -1),
        "owner": st.region_owner_country_id.copy(),
        "market": st.region_market_id.copy(),
        "pop_by_c": pop_by_c.copy(),
        "pop_total": int(st.pop_size.sum()),
        "money": float(st.total_system_money()),
        "stock": float(st.region_stockpile.sum()),
        "next_region_uid": int(st.next_region_uid),
        "next_pop_uid": int(st.next_pop_uid),
        "n_pops": int(st.pop_id.shape[0]),
        "names": list(st.region_display_names),
        "edges": {int(e): (int(st.edge_from_region[i]), int(st.edge_to_region[i]), int(st.edge_route_type[i]))
                  for i, e in enumerate(st.edge_id)},
    }


def _assert_untouched(core, before: dict) -> None:
    after = _ledger(core.state)
    for k in ("hash", "n_regions", "next_region_uid", "next_pop_uid", "n_pops", "names", "codes", "pop_total",
              "money"):
        assert after[k] == before[k], k
    assert np.array_equal(after["prov_region_uid"], before["prov_region_uid"])


def _apply(core, cmd):
    core.enqueue_commands([cmd])
    return core.apply_pending_commands()


def _assert_rejected(core, cmd, *codes: str) -> None:
    before = _ledger(core.state)
    applied = _apply(core, cmd)
    assert cmd not in applied
    got = [r for c, r in core.last_command_rejections if c is cmd]
    assert len(got) == 1 and got[0] in {_reason(c) for c in codes}, (got, codes)
    _assert_untouched(core, before)


# --------------------------------------------------------------------------- 1. successful split
def test_split_success_keeps_ids_owner_market_and_totals(geo, case):
    core = _core(player=case.player)
    st = core.state
    before = _ledger(st)
    r_old = int(np.flatnonzero(st.region_uid == case.region_uid)[0])
    applied = _apply(core, _split(case))
    assert core.last_command_rejections == []
    assert len(applied) == 1

    st = core.state
    after = _ledger(st)
    n = before["n_regions"]
    assert after["n_regions"] == n + 1
    # old regions: same uid, same internal code, same owner and market (by position and by uid)
    assert np.array_equal(after["region_uid"][:n], before["region_uid"])
    assert after["codes"][:n] == before["codes"]
    assert np.array_equal(after["owner"][:n], before["owner"])
    assert np.array_equal(after["market"][:n], before["market"])
    # exactly one new region uid, never an old one, and the counter moved past it
    new_uid = int(after["region_uid"][n])
    assert new_uid not in set(before["region_uid"].tolist())
    assert len(set(after["region_uid"].tolist())) == n + 1
    assert after["next_region_uid"] > new_uid >= before["next_region_uid"]
    assert after["owner"][n] == before["owner"][r_old] == case.player
    assert after["market"][n] == before["market"][r_old]
    # every province uid stays; only the moved ones changed region (to the new uid)
    assert np.array_equal(after["prov_uid"], before["prov_uid"])
    moved_mask = np.isin(after["prov_uid"], np.asarray(case.moved))
    assert np.all(after["prov_region_uid"][moved_mask] == new_uid)
    assert np.array_equal(after["prov_region_uid"][~moved_mask], before["prov_region_uid"][~moved_mask])
    assert set(_provinces(st, n)) == set(case.moved)
    assert set(_provinces(st, r_old)) == set(case.expected) - set(case.moved)
    assert st.region_display_names[n] == case.split_name
    # conservation: people per country and in total, money, stockpiles
    assert np.array_equal(after["pop_by_c"], before["pop_by_c"])
    assert after["pop_total"] == before["pop_total"]
    assert after["money"] == pytest.approx(before["money"], rel=1e-12, abs=1e-6)
    assert after["stock"] == pytest.approx(before["stock"], rel=1e-9, abs=1e-6)


def test_split_new_edges_rest_on_real_map_adjacency(geo, case):
    """No invented LAND_RAIL: every LAND_RAIL edge that did not exist before touches regions that really
    share a province border on the map; a fake link (regions with no adjacent province pair) fails."""
    core = _core(player=case.player)
    before = _ledger(core.state)
    _apply(core, _split(case))
    assert core.last_command_rejections == []
    st = core.state
    new_edges = [i for i, e in enumerate(st.edge_id) if int(e) not in before["edges"]]
    assert new_edges, "a split must link the new region to the network"
    for i in new_edges:
        a, b = int(st.edge_from_region[i]), int(st.edge_to_region[i])
        if int(st.edge_route_type[i]) == ROUTE_TYPE_LAND_RAIL:
            assert _regions_touch(geo, st, a, b), (
                f"fake LAND_RAIL {st.region_idx_to_code[a]} <-> {st.region_idx_to_code[b]}: no adjacent provinces")
    # old edges are not rewritten into something else
    for i, e in enumerate(st.edge_id):
        old = before["edges"].get(int(e))
        if old is not None:
            assert (int(st.edge_from_region[i]), int(st.edge_to_region[i]), int(st.edge_route_type[i])) == old


# --------------------------------------------------------------------------- 2. Korean name, save / load
def test_korean_name_nfc_save_load_roundtrip(geo, case, tmp_path):
    nfd = unicodedata.normalize("NFD", case.split_name)
    assert nfd != case.split_name  # the input really is the decomposed jamo form
    core = _core(player=case.player)
    _apply(core, _split(case, new_region_name=nfd))
    assert core.last_command_rejections == []
    st = core.state
    n = int(st.region_id.shape[0]) - 1
    assert st.region_display_names[n] == case.split_name  # stored as NFC
    assert unicodedata.is_normalized("NFC", st.region_display_names[n])

    h = st.compute_state_hash()
    loaded = load_simulation(save_simulation(core, tmp_path / "split.sav"))
    ls = loaded.state
    assert ls.compute_state_hash() == h
    assert ls.region_display_names == st.region_display_names
    assert ls.region_idx_to_code == st.region_idx_to_code
    assert np.array_equal(ls.region_uid, st.region_uid)
    assert np.array_equal(ls.province_uid, st.province_uid)
    assert np.array_equal(ls.province_region_id, st.province_region_id)
    assert int(ls.next_region_uid) == int(st.next_region_uid)
    core.step_week()
    loaded.step_week()
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


# --------------------------------------------------------------------------- 3. refusals
def test_refuse_foreign_owned_region(case):
    core = _core(player=case.player)
    cmd = SplitRegionCommand(country_id=case.player, region_uid=case.foreign_region_uid,
                             province_uids=case.foreign_moved,
                             expected_province_uids=tuple(_provinces(
                                 core.state, int(np.flatnonzero(core.state.region_uid == case.foreign_region_uid)[0]))))
    _assert_rejected(core, cmd, re_.NOT_OWNER)


def test_refuse_whole_region(case):
    _assert_rejected(_core(player=case.player), _split(case, province_uids=case.expected), re_.WHOLE_REGION)


def test_refuse_empty_selection(case):
    _assert_rejected(_core(player=case.player), _split(case, province_uids=()), re_.EMPTY_SELECTION)


def test_refuse_province_of_another_region(case):
    cmd = _split(case, province_uids=case.moved + (case.foreign_province,))
    _assert_rejected(_core(player=case.player), cmd, re_.FOREIGN_PROVINCE)


def test_refuse_stale_selection(case):
    cmd = _split(case, expected_province_uids=case.expected[:-1])  # the player saw one province fewer
    _assert_rejected(_core(player=case.player), cmd, re_.STALE_SELECTION)


def test_refuse_same_command_twice(case):
    core = _core(player=case.player)
    cmd = _split(case)
    _apply(core, cmd)
    assert core.last_command_rejections == []
    # the second one: the region no longer holds the moved province / the selection is outdated
    _assert_rejected(core, cmd, re_.FOREIGN_PROVINCE, re_.STALE_SELECTION)


def test_refuse_command_of_a_country_that_is_not_the_player(case):
    other = (case.player + 1) % int(_core().state.country_id.shape[0])
    st = _core().state
    r = next(r for r in _land_regions(st) if int(st.region_owner_country_id[r]) == other and len(_provinces(st, r)) >= 2)
    ps = _provinces(st, r)
    cmd = SplitRegionCommand(country_id=other, region_uid=int(st.region_uid[r]), province_uids=(ps[0],),
                             expected_province_uids=tuple(ps))
    _assert_rejected(_core(player=case.player), cmd, re_.NOT_PLAYER)


def test_refuse_everything_when_there_is_no_player(case):
    core = _core()  # default player = -1
    _assert_rejected(core, _split(case), re_.NOT_PLAYER)
    st = core.state
    r = int(np.flatnonzero(st.region_uid == case.region_uid)[0])
    rename = RenameRegionCommand(country_id=case.player, region_uid=case.region_uid, new_name="새 이름",
                                 expected_name=st.region_display_names[r])
    _assert_rejected(core, rename, re_.NOT_PLAYER)


def test_refuse_disconnected_selection(case):
    cmd = _split(case, region_uid=case.gap_region_uid, province_uids=case.gap_moved,
                 expected_province_uids=case.gap_expected)
    _assert_rejected(_core(player=case.player), cmd, re_.DISCONNECTED)


@pytest.mark.parametrize("path", [S1957, S2035], ids=["1957", "2035"])
def test_refuse_split_without_geography(path):
    core = _core(path, player=0)
    st = core.state
    r = next(r for r in _land_regions(st) if int(st.region_owner_country_id[r]) == 0)
    assert int(st.province_uid.shape[0]) == 0
    cmd = SplitRegionCommand(country_id=0, region_uid=int(st.region_uid[r]), province_uids=(1,),
                             expected_province_uids=(1, 2))
    _assert_rejected(core, cmd, re_.NO_GEOGRAPHY)


# --------------------------------------------------------------------------- 4. rename
def _own_land(st, c: int) -> list[int]:
    return [r for r in _land_regions(st) if int(st.region_owner_country_id[r]) == c]


def _data_hashes() -> dict[str, str]:
    files = [S1836, S1957, S2035, GEO_DIR / "earth_geo.json"]
    files += sorted((DATA / "history").rglob("*.json")) if (DATA / "history").is_dir() else []
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}


@pytest.mark.parametrize("path", [S1836, S1957, S2035], ids=["1836", "1957", "2035"])
def test_rename_own_region_korean_only_changes_the_display_name(path):
    core = _core(path)
    st = core.state
    c = int(st.region_owner_country_id[_land_regions(st)[0]])
    core.set_player_country(c)
    r = _own_land(st, c)[0]
    uid = int(st.region_uid[r])
    nfd = unicodedata.normalize("NFD", "  새 이름  ")
    files0 = _data_hashes()
    before = _ledger(st)
    cmd = RenameRegionCommand(country_id=c, region_uid=uid, new_name=nfd, expected_name=st.region_display_names[r])
    applied = _apply(core, cmd)
    assert core.last_command_rejections == [] and len(applied) == 1
    st = core.state
    assert st.region_display_names[r] == "새 이름"
    assert [n for i, n in enumerate(st.region_display_names) if i != r] == \
           [n for i, n in enumerate(before["names"]) if i != r]
    assert list(st.region_idx_to_code) == before["codes"]  # internal codes untouched
    assert all(st.region_code_to_idx[k] == i for i, k in enumerate(before["codes"]))
    assert np.array_equal(st.region_uid, before["region_uid"])
    assert int(st.region_id.shape[0]) == before["n_regions"]
    assert _data_hashes() == files0  # scenario / history / map files were not written


def test_rename_refusals_1836(case):
    core = _core(player=case.player)
    st = core.state
    r = int(np.flatnonzero(st.region_uid == case.region_uid)[0])
    cur = st.region_display_names[r]

    def rn(name, uid=case.region_uid, expected=None, country=case.player):
        return RenameRegionCommand(country_id=country, region_uid=uid, new_name=name,
                                   expected_name=cur if expected is None else expected)

    fr = int(np.flatnonzero(st.region_uid == case.foreign_region_uid)[0])
    _assert_rejected(core, rn("새 이름", uid=case.foreign_region_uid, expected=st.region_display_names[fr]),
                     re_.NOT_OWNER)
    for bad in ("", "   ", "\t \n", "새\x00이름", "새\n이름", "새\x1b이름", "가" * (re_.MAX_NAME_LEN + 1)):
        _assert_rejected(core, rn(bad), re_.BAD_NAME)
    assert case.other_own_uid >= 0, "the chosen player needs a second land region for the duplicate check"
    o = int(np.flatnonzero(st.region_uid == case.other_own_uid)[0])
    _assert_rejected(core, rn(st.region_display_names[o]), re_.DUPLICATE_NAME)
    # the longest allowed name is fine
    ok = rn("가" * re_.MAX_NAME_LEN)
    _apply(core, ok)
    assert core.last_command_rejections == []
    assert core.state.region_display_names[r] == "가" * re_.MAX_NAME_LEN


@pytest.mark.parametrize("path", [S1957, S2035], ids=["1957", "2035"])
def test_rename_refuses_foreign_region_without_geography(path):
    core = _core(path, player=0)
    st = core.state
    foreign = next(r for r in _land_regions(st) if int(st.region_owner_country_id[r]) != 0)
    cmd = RenameRegionCommand(country_id=0, region_uid=int(st.region_uid[foreign]), new_name="새 이름",
                              expected_name=st.region_display_names[foreign])
    _assert_rejected(core, cmd, re_.NOT_OWNER)


# --------------------------------------------------------------------------- 5. retry and determinism
def test_correct_command_works_after_a_refused_one(case):
    core = _core(player=case.player)
    bad = _split(case, province_uids=case.expected)  # whole region
    h0 = core.state.compute_state_hash()
    n0 = int(core.state.region_id.shape[0])
    core.enqueue_commands([bad])
    core.step_week()
    assert [r for c, r in core.last_command_rejections if c is bad] == [_reason(re_.WHOLE_REGION)]
    assert int(core.state.region_id.shape[0]) == n0
    assert int(core.state.next_region_uid) == _ledger(_core(player=case.player).state)["next_region_uid"]
    good = _split(case)
    core.enqueue_commands([good])
    core.step_week()
    assert core.last_command_rejections == []
    assert int(core.state.region_id.shape[0]) == n0 + 1
    assert core.state.compute_state_hash() != h0


def _scripted_run(case: Case) -> tuple[str, list[str], list[int]]:
    core = _core(player=case.player)
    st = core.state
    r = int(np.flatnonzero(st.region_uid == case.region_uid)[0])
    core.enqueue_commands([_split(case, province_uids=case.expected)])  # refused
    core.step_week()
    core.enqueue_commands([_split(case)])
    core.step_week()
    n = int(core.state.region_id.shape[0]) - 1
    core.enqueue_commands([RenameRegionCommand(country_id=case.player, region_uid=int(core.state.region_uid[n]),
                                               new_name="두 번째 이름", expected_name=case.split_name)])
    core.step_week()
    core.step_week()
    return core.state.compute_state_hash(), list(core.state.region_display_names), core.state.region_uid.tolist()


def test_same_seed_same_commands_same_hash(case):
    a, b = _scripted_run(case), _scripted_run(case)
    assert a == b
    assert "두 번째 이름" in a[1]


# --------------------------------------------------------------------------- 6. regression, no edit commands
@pytest.mark.parametrize("path", [S1836, S1957, S2035], ids=["1836", "1957", "2035"])
def test_runs_without_edit_commands_are_unchanged_by_the_feature(path):
    """Fast guard: no edit command -> two runs agree, and merely naming a player changes nothing."""
    def run(player):
        core = _core(path, player=player)
        for _ in range(4):
            core.step_week()
        return core.state.compute_state_hash()

    plain = run(None)
    assert run(None) == plain
    assert run(0) == plain


@pytest.mark.slow  # two 120-week headless runs (~25 s) to compare with the official reference hashes
def test_official_reference_hashes_unchanged():
    """tools/reference_hashes.py CASES: a hash must start with its official prefix, or with the candidate
    prefix the repo already records for it (the tool's own OK / CANDIDATE rule). 2035 AI-off (777) is not
    checked: at the base commit it matches neither list in this environment, so there is no reference."""
    tools = str(ROOT / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import reference_hashes as rh
    from run_headless import run_headless

    checked = 0
    for i, (scenario, weeks, seed, all_ai, official) in enumerate(rh.CASES):
        if weeks != 120 or i not in (0, 2):
            continue
        h = str(run_headless(scenario, weeks=weeks, seed=seed, enable_m3=None, all_ai=all_ai)["state_hash"])
        allowed = [official] + ([rh.CANDIDATES[i][0]] if i in rh.CANDIDATES else [])
        assert any(h.startswith(p) for p in allowed), f"{scenario} {weeks}w seed {seed}: {h[:12]} not in {allowed}"
        checked += 1
    assert checked == 2
