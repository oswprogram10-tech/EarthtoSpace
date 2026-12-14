"""M4-1-REGION-EDIT-01 (RE-A): core logic of the player's region split and rename.

Covers game/geo/region_edit.py, split_region's connection modes, the engine's command handling and the
StateSnapshot names. Map adjacency is re-derived here from earth_geo.json, independent of the code under test.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.commands import RenameRegionCommand, SplitRegionCommand
from game.core.constants import ESCROW_IN_TRANSIT, ROUTE_TYPE_LAND_RAIL
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.snapshot import StateSnapshot
from game.core.state import SimState
from game.geo import region_edit as re_
from game.geo.regions import GeographyError, split_region
from game.geo.schema import load_geo

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
S1957 = ROOT / "data" / "scenario_1957.json"
S2035 = ROOT / "data" / "scenario_2035.json"
GEO, _ = load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)
LAND = 0


# ---------------------------------------------------------------- helpers

def _fingerprint(st: SimState) -> str:
    """Every SimState field, byte for byte (arrays, lists, dicts, scalars), not only the official hash."""
    h = hashlib.sha256()
    for f in fields(SimState):
        v = getattr(st, f.name)
        h.update(f.name.encode())
        if isinstance(v, np.ndarray):
            h.update(str(v.shape).encode() + str(v.dtype).encode() + np.ascontiguousarray(v).tobytes())
        else:
            h.update(repr(v).encode())
    return h.hexdigest()


def _core(path=S1836, seed: int = 42) -> SimulationCore:
    return SimulationCore.load_scenario(str(path), seed=seed)


def _provs(st, r) -> list[int]:
    return [int(u) for u in st.province_uid[st.province_region_id == r]]


def _cmd(st, r, moved, **kw) -> SplitRegionCommand:
    return SplitRegionCommand(
        int(st.region_owner_country_id[r]), int(st.region_uid[r]), tuple(moved), tuple(_provs(st, r)), **kw
    )


def _touch_pairs(st, ra: int, rb: int) -> bool:
    """Real map contact between two regions (land-land neighbours), derived from the map table only."""
    pa = {int(d) for d in np.flatnonzero(st.province_region_id == ra)}
    pb = {int(d) for d in np.flatnonzero(st.province_region_id == rb)}
    for d in pa:
        for v in GEO.neighbor_idx[GEO.neighbor_ptr[d]: GEO.neighbor_ptr[d + 1]].tolist():
            if v in pb:
                return True
    return False


def _find(st, want: str, *, limit: int = 400):
    """First (region, province-uid tuple) in region order whose single-province split gives verdict `want`."""
    n = 0
    for r in range(st.region_id.shape[0]):
        ps = _provs(st, r)
        if len(ps) < 2:
            continue
        for p in ps:
            c = int(st.region_owner_country_id[r])
            v = re_.check_split(st, _cmd(st, r, (p,)), c)
            if v.code == want:
                return r, (p,)
            n += 1
            if n > limit:
                return None
    return None


def _run(core, cmds, player):
    core.set_player_country(player)
    core.enqueue_commands(cmds)
    core.apply_pending_commands()
    return list(core.last_command_rejections)


def _split_ok(core, r, moved):
    st = core.state
    c = int(st.region_owner_country_id[r])
    rej = _run(core, [_cmd(st, r, moved)], c)
    assert rej == [], rej
    return c


@pytest.fixture(scope="module")
def sample():
    """A fixed, successful 1836 split with more than one new link (searched, not hard-coded)."""
    st = _core().state
    best = None
    for r in range(st.region_id.shape[0]):
        ps = _provs(st, r)
        if len(ps) < 3:
            continue
        for p in ps:
            c = int(st.region_owner_country_id[r])
            plan = re_._plan_split(st, _cmd(st, r, (p,)), c)[1]
            if plan is not None and len(plan.links) >= 2:
                best = (r, (p,))
                break
        if best:
            break
    assert best is not None
    return best


# ---------------------------------------------------------------- inventory pin

def test_inventory_covers_every_region_reference_field():
    names = [f.name for f in fields(SimState)]
    missing = [n for n in re_.region_reference_fields(names) if not re_.inventory_covers(n)]
    assert missing == [], f"classify these SimState fields in region_edit.STATE_REGION_REFS: {missing}"
    stale = [k for k in re_.STATE_REGION_REFS if not k.endswith("*") and k not in names]
    assert stale == [], f"STATE_REGION_REFS names fields that no longer exist: {stale}"


def test_every_reason_code_has_text_and_names():
    assert set(re_.REASON_TEXT_KO) == set(re_.REASON_CODES)


# ---------------------------------------------------------------- names

@pytest.mark.parametrize("raw,expected", [
    ("  한국  ", "한국"),
    ("東京都", "東京都"),
    ("New York", "New York"),
    ("한", "한"),  # combining jamo -> precomposed syllable (NFC)
    ("é", "é"),
])
def test_names_are_trimmed_and_nfc(raw, expected):
    name, v = re_.normalize_region_name(raw)
    assert v.ok and name == expected == unicodedata.normalize("NFC", expected)


@pytest.mark.parametrize("raw", [
    "", "   ", "a\nb", "a\tb", "a\x00b", "a‮b", "a⁦b", "a​b", "﻿abc", "a\ud800b",
    "a͸b", "x" * (re_.MAX_NAME_LEN + 1), "a b", "a­b",
])
def test_unsafe_names_are_refused(raw):
    _, v = re_.normalize_region_name(raw)
    assert v.code == re_.BAD_NAME and v.detail


def test_name_at_the_limit_is_fine():
    assert re_.normalize_region_name("가" * re_.MAX_NAME_LEN)[1].ok


# ---------------------------------------------------------------- 1836 split success

def test_split_success_conserves_everything_and_keeps_uids(sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    before = dict(
        pop=int(st.pop_size.sum()), cash=float(st.pop_cash.sum()), stock=float(st.region_stockpile.sum()),
        money=st.total_system_money(), bldgs=int(st.bldg_id.shape[0]), goods=st.snapshot_all_goods().copy(),
        region_uid=st.region_uid.copy(), prov_uid=st.province_uid.copy(), codes=list(st.region_idx_to_code),
        owner=st.region_owner_country_id.copy(), market=st.region_market_id.copy(),
        pop_uid=set(st.pop_uid.tolist()), next_pop=int(st.next_pop_uid), next_region=int(st.next_region_uid),
        names=list(st.region_display_names), n_r=int(st.region_id.shape[0]), prov_reg=st.province_region_id.copy(),
    )
    rej = _run(core, [_cmd(st, r, moved)], c)
    assert rej == []
    n_r = before["n_r"]
    assert st.region_id.shape[0] == n_r + 1
    # people, cash, stock, goods, money, buildings are conserved
    assert int(st.pop_size.sum()) == before["pop"]
    assert float(st.pop_cash.sum()) == pytest.approx(before["cash"], rel=1e-12)
    assert float(st.region_stockpile.sum()) == pytest.approx(before["stock"], rel=1e-12)
    assert st.total_system_money() == pytest.approx(before["money"], rel=1e-12)
    assert int(st.bldg_id.shape[0]) == before["bldgs"]
    np.testing.assert_allclose(st.snapshot_all_goods(), before["goods"], rtol=1e-12)
    # existing uids and codes stay, exactly one new region uid
    assert st.region_uid[:n_r].tolist() == before["region_uid"].tolist()
    assert st.province_uid.tolist() == before["prov_uid"].tolist()
    assert st.region_idx_to_code[:n_r] == before["codes"]
    new_uid = int(st.region_uid[n_r])
    assert new_uid not in before["region_uid"].tolist()
    assert st.next_region_uid == new_uid + 1
    assert st.region_display_names[:n_r] == before["names"]
    # owner and market stay for both parts
    assert int(st.region_owner_country_id[n_r]) == c == int(st.region_owner_country_id[r])
    assert int(st.region_market_id[n_r]) == int(before["market"][r]) == int(st.region_market_id[r])
    # only the chosen provinces changed hands
    changed = np.flatnonzero(st.province_region_id != before["prov_reg"])
    assert sorted(int(st.province_uid[i]) for i in changed) == sorted(moved)
    assert all(int(st.province_region_id[i]) == n_r for i in changed)
    # pop uids: old ones all still there
    assert before["pop_uid"] <= set(st.pop_uid.tolist())
    # event
    ev = [e for e in core.last_week_events if e["type"] == "REGION_SPLIT"]
    assert len(ev) == 1 and ev[0]["new_region_uid"] == new_uid and ev[0]["provinces_moved"] == len(moved)
    # the simulation still runs
    core.step_week()


def test_new_edges_all_rest_on_real_map_contact(sample):
    core = _core()
    st = core.state
    r, moved = sample
    n_e = int(st.edge_id.shape[0])
    old_edges = (st.edge_from_region.copy(), st.edge_to_region.copy(), st.edge_id.copy())
    _split_ok(core, r, moved)
    n_r = int(st.region_id.shape[0]) - 1
    new_idx = range(n_e, int(st.edge_id.shape[0]))
    assert len(new_idx) >= 2
    targets = set()
    for e in new_idx:
        a, b = int(st.edge_from_region[e]), int(st.edge_to_region[e])
        assert n_r in (a, b)
        other = b if a == n_r else a
        targets.add(other)
        assert int(st.edge_route_type[e]) == ROUTE_TYPE_LAND_RAIL  # no invented sea / rail link
        assert _touch_pairs(st, n_r, other), f"edge {e} has no real contact"
        assert st.region_idx_to_code[a] < st.region_idx_to_code[b]  # transport rule: lower code first
        assert int(st.edge_transit_weeks[e]) >= 1
    # and every really touching land region got its link
    really = {o for o in range(n_r) if _touch_pairs(st, n_r, o)}
    assert targets == really
    # old edges untouched and in place
    assert st.edge_from_region[:n_e].tolist() == old_edges[0].tolist()
    assert st.edge_to_region[:n_e].tolist() == old_edges[1].tolist()
    assert st.edge_id[:n_e].tolist() == old_edges[2].tolist()


def test_new_part_and_remainder_are_land_connected(sample):
    core = _core()
    st = core.state
    r, moved = sample
    _split_ok(core, r, moved)
    n_r = int(st.region_id.shape[0]) - 1
    for reg in (r, n_r):
        members = {int(d) for d in np.flatnonzero(st.province_region_id == reg)}
        assert re_._is_connected(GEO, members)


def test_player_split_is_deterministic(sample):
    a, b = _core(), _core()
    r, moved = sample
    _split_ok(a, r, moved)
    _split_ok(b, r, moved)
    assert a.state.compute_state_hash() == b.state.compute_state_hash()
    assert _fingerprint(a.state) == _fingerprint(b.state)
    for _ in range(3):
        a.step_week()
        b.step_week()
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


def test_default_and_custom_names(sample):
    core = _core()
    st = core.state
    r, moved = sample
    old = st.region_display_names[r]
    _split_ok(core, r, moved)
    n_r = int(st.region_id.shape[0]) - 1
    assert st.region_display_names[n_r] == f"{old} (분할)"
    assert st.region_display_names[r] == old
    # a second split of the same region does not collide with the first default name
    left = [int(p) for p in _provs(st, r)]
    again = None
    for p in left:
        c = int(st.region_owner_country_id[r])
        if re_.check_split(st, _cmd(st, r, (p,)), c).ok:
            again = p
            break
    if again is not None:
        _split_ok(core, r, (again,))
        assert st.region_display_names[-1] == f"{old} (분할 2)"

    core2 = _core()
    st2 = core2.state
    c = int(st2.region_owner_country_id[r])
    rej = _run(core2, [_cmd(st2, r, moved, new_region_name="  새 땅  ", parent_region_name="남은 땅")], c)
    assert rej == []
    assert st2.region_display_names[-1] == "새 땅" and st2.region_display_names[r] == "남은 땅"


# ---------------------------------------------------------------- refusals

def _assert_refused(core, cmd, player, code, *, count_uids=True):
    st = core.state
    fp, h = _fingerprint(st), st.compute_state_hash()
    nr, npop = int(st.next_region_uid), int(st.next_pop_uid)
    n_events = len(core.last_week_events)
    rej = _run(core, [cmd], player)
    assert [x[1] for x in rej] == [f"REGION_EDIT_{code}"], rej
    assert _fingerprint(st) == fp  # byte for byte
    assert st.compute_state_hash() == h
    assert int(st.next_region_uid) == nr and int(st.next_pop_uid) == npop
    assert len(core.last_week_events) == n_events
    verdict = core.last_region_edit_verdicts[-1][1]
    assert verdict.code == code and verdict.detail


def test_refusal_not_player_and_wrong_country(sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    cmd = _cmd(st, r, moved)
    _assert_refused(core, cmd, -1, "NOT_PLAYER")  # nobody plays
    _assert_refused(core, cmd, (c + 1) % int(st.country_id.shape[0]), "NOT_PLAYER")  # another country plays
    other = (c + 1) % int(st.country_id.shape[0])
    forged = SplitRegionCommand(other, int(st.region_uid[r]), moved, tuple(_provs(st, r)))
    _assert_refused(core, forged, other, "NOT_OWNER")  # the player, but not the owner


def test_refusal_no_region_and_not_owner(sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    bad = SplitRegionCommand(c, 999_999_999, moved, tuple(_provs(st, r)))
    _assert_refused(core, bad, c, "NO_REGION")


def test_refusal_selection_codes(sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    uid, ps = int(st.region_uid[r]), tuple(_provs(st, r))
    _assert_refused(core, SplitRegionCommand(c, uid, (), ps), c, "EMPTY_SELECTION")
    _assert_refused(core, SplitRegionCommand(c, uid, ps, ps), c, "WHOLE_REGION")
    _assert_refused(core, SplitRegionCommand(c, uid, (987654321,), ps), c, "FOREIGN_PROVINCE")
    foreign = _provs(st, (r + 1) % int(st.region_id.shape[0]))[0]
    _assert_refused(core, SplitRegionCommand(c, uid, (foreign,), ps), c, "FOREIGN_PROVINCE")
    _assert_refused(core, SplitRegionCommand(c, uid, moved, ps[:-1]), c, "STALE_SELECTION")
    _assert_refused(core, SplitRegionCommand(c, uid, moved, ()), c, "STALE_SELECTION")


def test_refusal_bad_and_duplicate_names(sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    _assert_refused(core, _cmd(st, r, moved, new_region_name="a\nb"), c, "BAD_NAME")
    _assert_refused(core, _cmd(st, r, moved, parent_region_name="x" * 99), c, "BAD_NAME")
    mate = next(i for i in range(st.region_id.shape[0]) if i != r and int(st.region_owner_country_id[i]) == c)
    _assert_refused(core, _cmd(st, r, moved, new_region_name=st.region_display_names[mate]), c, "DUPLICATE_NAME")
    _assert_refused(core, _cmd(st, r, moved, parent_region_name=st.region_display_names[mate]), c, "DUPLICATE_NAME")
    _assert_refused(core, _cmd(st, r, moved, new_region_name="같음", parent_region_name="같음"), c, "DUPLICATE_NAME")


def test_refusal_disconnected_and_connection_loss():
    core = _core()
    st = core.state
    for want in ("DISCONNECTED", "CONNECTION_LOSS"):
        found = _find(st, want, limit=2000)
        assert found is not None, want
        r, moved = found
        _assert_refused(core, _cmd(st, r, moved), int(st.region_owner_country_id[r]), want)


def test_connection_loss_needs_a_real_basis_lost():
    """CONNECTION_LOSS means a land edge of the region rested on the contact the split removes."""
    core = _core()
    st = core.state
    r, moved = _find(st, "CONNECTION_LOSS", limit=2000)
    c = int(st.region_owner_country_id[r])
    v = re_.check_split(st, _cmd(st, r, moved), c)
    assert "맞닿" in v.detail or "바다" in v.detail


def _first_ok(st):
    r, moved = _find(st, "OK")
    return r, moved, int(st.region_owner_country_id[r])


def test_uncertain_state_items_refuse_the_whole_split():
    cases = {
        "cargo": lambda st, r: _set_cargo(st, r),
        "queue": lambda st, r: st.construction_queue.append({"queue_id": 1, "region_id": r, "escrow_cash": 0.0}),
        "lease": lambda st, r: st.lease_treaties.append({"host_region_id": r, "lessee_country_id": 0}),
        "crisis": lambda st, r: st.independence_crises.append({"region_id": r, "country_id": 0}),
        "mission": lambda st, r: st.active_missions.append({"launch_site_id": r, "target_region_id": -1}),
        "route": lambda st, r: _set_route(st, r),
    }
    for name, setup in cases.items():
        core = _core()
        st = core.state
        r, moved, c = _first_ok(st)
        setup(st, r)
        _assert_refused(core, _cmd(st, r, moved), c, "UNCERTAIN_STATE")
        assert core.last_region_edit_verdicts[-1][1].detail, name


def _set_cargo(st, r):
    st.escrow_status[0] = ESCROW_IN_TRANSIT
    st.escrow_origin_region[0] = r
    st.escrow_dest_region[0] = 0


def _set_route(st, r):
    st.route_active[0] = 1
    st.route_origin_region[0] = 0
    st.route_dest_region[0] = r


def test_unrelated_items_do_not_block_a_split():
    core = _core()
    st = core.state
    r, moved, c = _first_ok(st)
    other = (r + 7) % int(st.region_id.shape[0])
    st.construction_queue.append({"queue_id": 1, "region_id": other, "escrow_cash": 0.0})
    st.lease_treaties.append({"host_region_id": other, "lessee_country_id": 0})
    assert re_.check_split(st, _cmd(st, r, moved), c).ok


def test_launch_edges_make_the_split_uncertain():
    core = _core()
    st = core.state
    r, moved, c = _first_ok(st)
    st.edge_route_type[int(np.flatnonzero((st.edge_from_region == r) | (st.edge_to_region == r))[0])] = 2
    assert re_.check_split(st, _cmd(st, r, moved), c).code == "UNCERTAIN_STATE"


def test_same_command_twice_in_one_week_is_refused_the_second_time(sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    cmd = _cmd(st, r, moved)
    core.set_player_country(c)
    core.enqueue_commands([cmd, cmd])
    core.apply_pending_commands()
    assert [x[1] for x in core.last_command_rejections] in (
        ["REGION_EDIT_FOREIGN_PROVINCE"], ["REGION_EDIT_STALE_SELECTION"])
    assert int(st.region_id.shape[0]) == len(st.region_idx_to_code)
    assert sum(1 for e in core.last_week_events if e["type"] == "REGION_SPLIT") == 1


# ---------------------------------------------------------------- legacy path and atomicity of split_region

def test_failed_split_region_changes_nothing_and_uses_no_uid():
    st = _core().state
    r = _find(st, "OK")[0]
    ps = _provs(st, r)
    cases = [
        lambda: split_region(st, r, [987654321]),
        lambda: split_region(st, r, ps),
        lambda: split_region(st, r, []),
        lambda: split_region(st, r, ps[:1], links=[(10_000, ROUTE_TYPE_LAND_RAIL, 1.0, 1)]),
        lambda: split_region(st, r, ps[:1], links=[(0, ROUTE_TYPE_LAND_RAIL, float("nan"), 1)]),
        lambda: split_region(st, r, ps[:1], links=[(0, ROUTE_TYPE_LAND_RAIL, 1.0, 1)] * 2),
    ]
    fp = _fingerprint(st)
    for call in cases:
        with pytest.raises(GeographyError):
            call()
        assert _fingerprint(st) == fp


def test_unknown_pop_field_is_refused_before_any_change(monkeypatch):
    from game.geo import regions

    st = _core().state
    r = _find(st, "OK")[0]
    fp = _fingerprint(st)
    monkeypatch.setattr(regions, "POP_COPY", frozenset(set(regions.POP_COPY) - {"pop_culture"}))
    with pytest.raises(GeographyError):
        split_region(st, r, _provs(st, r)[:1])
    assert _fingerprint(st) == fp


def test_release_path_still_links_parent_by_one_land_rail():
    st = _core().state
    r = _find(st, "OK")[0]
    n_e = int(st.edge_id.shape[0])
    new = split_region(st, r, _provs(st, r)[:1])
    assert int(st.edge_id.shape[0]) == n_e + 1
    assert (int(st.edge_from_region[n_e]), int(st.edge_to_region[n_e])) == (r, new)
    assert st.region_display_names[new].endswith(" (분할)")


# ---------------------------------------------------------------- 1957 / 2035 and the player gate

@pytest.mark.parametrize("path", [S1957, S2035])
def test_no_geography_scenarios_cannot_split_but_can_rename(path):
    core = _core(path, seed=1000)
    st = core.state
    assert st.province_uid.shape[0] == 0
    earth = [r for r in range(st.region_id.shape[0])
             if int(st.region_layer[r]) == 0 and int(st.region_node_type[r]) == 0 and int(st.region_owner_country_id[r]) >= 0]
    assert earth
    r = earth[0]
    c = int(st.region_owner_country_id[r])
    uid = int(st.region_uid[r])
    assert re_.split_support(st, c, uid).code == "NO_GEOGRAPHY"
    assert re_.rename_support(st, c, uid).ok
    snap = core.create_snapshot()
    assert re_.split_support(snap, c, uid).code == "NO_GEOGRAPHY"
    _assert_refused(core, SplitRegionCommand(c, uid, (1,), (1, 2)), c, "NO_GEOGRAPHY")

    h = st.compute_state_hash()
    code_before = list(st.region_idx_to_code)
    old = st.region_display_names[r]
    rej = _run(core, [RenameRegionCommand(c, uid, "  새 이름  ", expected_name=old)], c)
    assert rej == []
    assert st.region_display_names[r] == "새 이름"
    assert st.region_idx_to_code == code_before
    assert st.compute_state_hash() == h  # a display name is not part of the official hash
    assert [e for e in core.last_week_events if e["type"] == "REGION_RENAMED"][0]["new_name"] == "새 이름"
    assert core.create_snapshot().region_display_names[r] == "새 이름"


def test_space_region_is_not_land():
    core = _core(S1957)
    st = core.state
    sp = next(r for r in range(st.region_id.shape[0]) if int(st.region_layer[r]) != 0)
    uid = int(st.region_uid[sp])
    for fn in (re_.split_support, re_.rename_support):  # whoever asks, a space node is never a land region
        assert fn(st, int(st.region_owner_country_id[sp]), uid).code in ("NOT_LAND", "NOT_OWNER")
    own = next(r for r in range(st.region_id.shape[0])
               if int(st.region_layer[r]) != 0 and int(st.region_owner_country_id[r]) >= 0)
    oc, ouid = int(st.region_owner_country_id[own]), int(st.region_uid[own])
    assert re_.split_support(st, oc, ouid).code == "NOT_LAND"
    assert re_.rename_support(st, oc, ouid).code == "NOT_LAND"
    _assert_refused(core, RenameRegionCommand(oc, ouid, "우주 이름"), oc, "NOT_LAND")


def test_rename_refusals_and_idempotence():
    core = _core()
    st = core.state
    r = _find(st, "OK")[0]
    c = int(st.region_owner_country_id[r])
    uid = int(st.region_uid[r])
    old = st.region_display_names[r]
    _assert_refused(core, RenameRegionCommand(c, uid, "새 이름"), -1, "NOT_PLAYER")
    other = (c + 1) % int(st.country_id.shape[0])
    _assert_refused(core, RenameRegionCommand(c, uid, "새 이름"), other, "NOT_PLAYER")
    _assert_refused(core, RenameRegionCommand(other, uid, "새 이름"), other, "NOT_OWNER")
    _assert_refused(core, RenameRegionCommand(c, 999_999_999, "새 이름"), c, "NO_REGION")
    _assert_refused(core, RenameRegionCommand(c, uid, "  "), c, "BAD_NAME")
    _assert_refused(core, RenameRegionCommand(c, uid, "a‮b"), c, "BAD_NAME")
    _assert_refused(core, RenameRegionCommand(c, uid, "새 이름", expected_name="다른 이름"), c, "STALE_SELECTION")
    mate = next(i for i in range(st.region_id.shape[0]) if i != r and int(st.region_owner_country_id[i]) == c)
    _assert_refused(core, RenameRegionCommand(c, uid, st.region_display_names[mate]), c, "DUPLICATE_NAME")
    # NFC form of a mate's name also counts as the same name
    decomposed = unicodedata.normalize("NFD", st.region_display_names[mate])
    _assert_refused(core, RenameRegionCommand(c, uid, "  " + decomposed + " "), c, "DUPLICATE_NAME")
    # renaming to your own current name is harmless
    assert _run(core, [RenameRegionCommand(c, uid, old, expected_name=old)], c) == []
    # a same-name region of ANOTHER country is allowed
    foreign = next(i for i in range(st.region_id.shape[0]) if int(st.region_owner_country_id[i]) != c)
    assert _run(core, [RenameRegionCommand(c, uid, st.region_display_names[foreign])], c) == []


def test_rename_nfc_hangul_and_trim_end_to_end():
    core = _core()
    st = core.state
    r = _find(st, "OK")[0]
    c = int(st.region_owner_country_id[r])
    uid = int(st.region_uid[r])
    code_before = st.region_idx_to_code[r]
    assert _run(core, [RenameRegionCommand(c, uid, "\t 한글  ")], c) == []
    assert st.region_display_names[r] == "한글"
    assert st.region_idx_to_code[r] == code_before


def test_rename_and_split_survive_save_and_load(tmp_path, sample):
    core = _core()
    st = core.state
    r, moved = sample
    c = _split_ok(core, r, moved)
    assert _run(core, [RenameRegionCommand(c, int(st.region_uid[r]), "저장된 이름")], c) == []
    core.step_week()
    path = save_simulation(core, tmp_path / "s.sav")
    back = load_simulation(path)
    assert back.state.region_display_names == st.region_display_names
    assert back.state.compute_state_hash() == st.compute_state_hash()
    assert back.state.region_uid.tolist() == st.region_uid.tolist()


def test_snapshot_exposes_names_and_follows_renames(sample):
    core = _core()
    st = core.state
    snap = core.create_snapshot()
    assert isinstance(snap.region_display_names, tuple) and len(snap.region_display_names) == int(st.region_id.shape[0])
    assert snap.region_display_names[0] == st.region_display_names[0]
    r, moved = sample
    _split_ok(core, r, moved)
    snap2 = core.create_snapshot()
    assert snap2.region_display_names[-1] == st.region_display_names[-1]
    assert re_.split_support(snap2, int(st.region_owner_country_id[r]), int(st.region_uid[r])).code in ("OK", "WHOLE_REGION")
    assert isinstance(snap2, StateSnapshot)


def test_split_support_on_snapshot_matches_state(sample):
    core = _core()
    st = core.state
    snap = core.create_snapshot()
    for r in range(0, int(st.region_id.shape[0]), 9):
        c = int(st.region_owner_country_id[r])
        uid = int(st.region_uid[r])
        assert re_.split_support(st, c, uid).code == re_.split_support(snap, c, uid).code
        assert re_.split_support(st, (c + 1) % 6, uid).code == "NOT_OWNER"


def test_engine_default_has_no_player_and_refuses_everything(sample):
    core = _core()
    assert core.player_country_id == -1
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    fp = _fingerprint(st)
    core.enqueue_commands([_cmd(st, r, moved), RenameRegionCommand(c, int(st.region_uid[r]), "x")])
    core.apply_pending_commands()
    assert sorted(x[1] for x in core.last_command_rejections) == ["REGION_EDIT_NOT_PLAYER"] * 2
    assert _fingerprint(st) == fp


def test_release_path_result_is_byte_identical_to_before_the_change():
    """Three legacy splits on 1836 (seed 42) give the official hash recorded before RE-A touched split_region."""
    st = _core().state
    for r in (15, 40, 100):
        ps = _provs(st, r)
        if len(ps) > 1:
            split_region(st, r, ps[:1])
    assert st.compute_state_hash() == "82d2cada4b9b066df363ec388c4a4104422c294692a87a7b452fca6870c737c5"


# ---------------------------------------------------------------- rollback safety net (apply_split except path)

def _half_done_split(boom):
    """A split_region stand-in that really changes arrays and counters, then fails."""
    def fake(state, region_idx, province_uids, **kw):
        pos = np.flatnonzero(state.province_region_id == region_idx)[:1]
        state.province_region_id = state.province_region_id.copy()
        state.province_region_id[pos] = 999
        state.region_uid = np.append(state.region_uid, 424242).astype(state.region_uid.dtype)
        state.region_display_names.append("half")
        state.geo_split_log.append({"half": True})
        state.next_region_uid += 7
        state.next_pop_uid += 3
        raise boom
    return fake


def test_rollback_restores_state_exactly_and_state_still_works(monkeypatch, sample):
    from game.geo import regions

    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    cmd = _cmd(st, r, moved)
    fp, h = _fingerprint(st), st.compute_state_hash()
    keep = (int(st.next_region_uid), int(st.next_pop_uid), list(st.region_display_names), len(st.geo_split_log))
    with monkeypatch.context() as m:
        m.setattr(regions, "split_region", _half_done_split(RuntimeError("boom")))
        verdict, new_r = re_.apply_split(st, cmd, c)
    assert (verdict.code, new_r) == ("UNCERTAIN_STATE", -1) and "RuntimeError" in verdict.detail
    assert _fingerprint(st) == fp and st.compute_state_hash() == h
    assert (int(st.next_region_uid), int(st.next_pop_uid), st.region_display_names, len(st.geo_split_log)) == keep
    assert not st.province_uid.flags.writeable  # static map tables frozen again
    # a normal split and a tick work afterwards
    assert _run(core, [cmd], c) == []
    core.step_week()


def test_rollback_through_the_engine(monkeypatch, sample):
    from game.geo import regions

    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    fp = _fingerprint(st)
    monkeypatch.setattr(regions, "split_region", _half_done_split(ValueError("x")))
    rej = _run(core, [_cmd(st, r, moved)], c)
    assert [x[1] for x in rej] == ["REGION_EDIT_UNCERTAIN_STATE"]
    assert _fingerprint(st) == fp


def test_restored_arrays_are_not_shared_with_anything_else(monkeypatch, sample):
    from game.geo import regions

    core = _core()
    st = core.state
    r, moved = sample
    c = int(st.region_owner_country_id[r])
    seen = {}
    real_copy = re_.copy.deepcopy

    def spy(obj):
        out = real_copy(obj)
        seen.setdefault("backup", out)  # the first copy is the backup; later ones are the restore copy
        return out

    monkeypatch.setattr(re_.copy, "deepcopy", spy)
    monkeypatch.setattr(regions, "split_region", _half_done_split(RuntimeError("boom")))
    assert re_.apply_split(st, _cmd(st, r, moved), c)[1] == -1
    backup = seen["backup"]
    for name in ("province_region_id", "region_uid", "pop_size", "region_stockpile"):
        a, b = getattr(st, name), getattr(backup, name)
        assert not np.shares_memory(a, b), name
    fp_backup = _fingerprint(backup)
    st.pop_size[:] += 1
    st.region_display_names.append("later")
    assert _fingerprint(backup) == fp_backup
