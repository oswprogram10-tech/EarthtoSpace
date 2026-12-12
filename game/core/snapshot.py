"""Immutable read-only StateSnapshot for CQRS AI evaluation (P0 Spec 3 §1.1)."""

from __future__ import annotations

import os
import weakref
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import NamedTuple

import numpy as np
from numba import njit

from game.core.constants import ESCROW_IN_TRANSIT, PROFESSION_COUNT, PROF_UNEMPLOYED
from game.core.state import SimState
from game.economy.logistics import build_region_supply_lead_weeks


@njit(fastmath=False, nogil=True, cache=True)
def _pop_aggregates(pop_size, pop_region_id, pop_profession, pop_radical_ratio, reg_owner, reg_has_atmo, n_c,
                    c_rad, c_pop, c_space_rad, c_space_pop, reg_pop, reg_labor):  # pragma: no cover - numba
    """Region / country pop sums for the snapshot (B2-FIX-02 phase 5: the former Python loop, same row order and
    the same additions, so every sum is bit-identical; only the interpreter overhead is gone)."""
    for p in range(pop_size.shape[0]):
        sz = pop_size[p]
        if sz <= 0:
            continue
        r = pop_region_id[p]
        prof = pop_profession[p]
        rad = np.float64(pop_radical_ratio[p])
        reg_pop[r] += np.int64(sz)
        c = np.int64(reg_owner[r])
        if 0 <= prof < PROFESSION_COUNT:
            reg_labor[r, prof] += sz
        if prof == PROF_UNEMPLOYED:
            reg_labor[r, 2] += sz
        if 0 <= c < n_c:
            c_pop[c] += np.float64(sz)
            c_rad[c] += np.float64(sz) * rad
            if reg_has_atmo[r] == 0:
                c_space_pop[c] += np.float64(sz)
                c_space_rad[c] += np.float64(sz) * rad


def _ro_copy(arr: np.ndarray) -> np.ndarray:
    """Read-only copy of a NumPy array so AI cannot mutate simulation state.

    B2-PERF-03 (B2-U09): the copy's memory is an immutable ``bytes`` object. It shares no memory with the state, its
    WRITEABLE flag cannot be switched back on (NumPy refuses for a read-only buffer) and nothing else can write it,
    so the values stay what they were when the snapshot was made. Same dtype, shape and values as before (C order).
    Object arrays cannot live in bytes: they get the plain read-only copy and are never cache-eligible.

    B2-PERF-07 FIX01: the array is made directly over the bytes object, ``np.ndarray(a.shape, a.dtype, bytes)``: the
    same dtype, shape, C-order strides and values as PERF-05's ``np.frombuffer(...)`` (+ ``reshape`` for other
    ranks), read-only, WRITEABLE cannot be switched on, memory is that bytes object (now the array's own base, no
    intermediate 1-D array). One NumPy constructor call instead of two (three for 2-D and 3-D fields)."""
    a = arr if type(arr) is np.ndarray else np.asarray(arr)
    dt = a.dtype
    if dt.hasobject:
        c = np.array(a, copy=True)
        c.setflags(write=False)
        return c
    # No reshape or intermediate base for a vector. frombuffer requires
    # nonzero itemsize, unlike the ndarray constructor (e.g. dtype V0).
    if a.ndim == 1 and dt.itemsize:
        return np.frombuffer(a.tobytes(), dt)
    return np.ndarray(a.shape, dt, a.tobytes())


def has_immutable_memory(a) -> bool:
    """True if ``a`` is a read-only array whose memory chain ends in a ``bytes`` object (see _ro_copy)."""
    if not isinstance(a, np.ndarray) or a.flags.writeable:
        return False
    b = a.base
    while isinstance(b, np.ndarray):
        b = b.base
    return type(b) is bytes


class IssuedField(NamedTuple):
    """What one array field of an issued snapshot was when StateSnapshot.from_state made it (B2-PERF-04, B2-U14).

    Recorded once at issue time and never derived from the array again: NumPy lets anyone set an ndarray's dtype,
    shape or strides after the fact (B2-AUDIT-07 B2-A07-P01), so the cache compares the array's current metadata
    with this record before every hit. The tuple and everything in it are immutable."""

    name: str
    array: np.ndarray  # the exact object issued for this field (identity is compared, never equality)
    dtype: np.dtype
    shape: tuple
    strides: tuple
    base: object  # array.base at issue time (identity); NumPy does not allow it to be replaced
    immutable: bool  # has_immutable_memory(array) at issue time


# B2-PERF-03/04: snapshots issued by StateSnapshot.from_state in THIS process. Key id(snapshot) -> (weak reference
# to that snapshot, pid of the issuing process, read-only {field name: IssuedField}). The weak reference is compared
# by identity, so a later object that reuses a freed id is never taken for an issued snapshot; the entry goes away
# with the snapshot. Unpickled, copied, dataclasses.replace()d or hand-built snapshots are never in it. The pid
# (B2-U15, B2-A07-P03) makes a snapshot issued before os.fork() untrusted in the child even though the child has a
# copy of this dict; the at-fork hook below also empties the child's copy.
_ISSUED: dict[int, tuple[weakref.ref, int, MappingProxyType]] = {}


def _forget_issued_after_fork() -> None:
    _ISSUED.clear()


if hasattr(os, "register_at_fork"):  # POSIX only; Windows has no fork
    os.register_at_fork(after_in_child=_forget_issued_after_fork)


_SNAPSHOT_FIELD_NAMES: tuple[str, ...] = ()  # every StateSnapshot field name, filled in once below the class


def _register_issued(snap: "StateSnapshot") -> None:
    """Record every array field of a just-issued snapshot (B2-PERF-04 contract, unchanged).

    B2-PERF-05 P05-01b, same records with less per-field overhead: the field names come from a tuple made once
    (dataclasses.fields() rebuilt it on every call); the IssuedField is built with tuple.__new__ (the generated
    NamedTuple __new__ is a Python-level call per field); has_immutable_memory is inlined (the same two facts:
    the WRITEABLE flag is off and the base chain ends in a bytes object).

    B2-PERF-06 FIX06-01: the name tuple is StateSnapshot's own field list, so it is used only for an exact
    StateSnapshot. Any other type from_state builds (a dataclass subclass that adds array fields) is read with
    dataclasses.fields(snap) on every call, as in B2-PERF-04, so every array field it has is recorded.

    B2-PERF-07 FIX01: module names bound to locals once; a base that is a bytes object (every _ro_copy array since
    FIX01) ends the chain at once, so only the WRITEABLE flag is read for it. Same two facts, same records."""
    recs = {}
    new = tuple.__new__
    rec_type = IssuedField
    ndarray = np.ndarray
    names = _SNAPSHOT_FIELD_NAMES if type(snap) is StateSnapshot else tuple(f.name for f in fields(snap))
    for name in names:
        v = getattr(snap, name)
        if isinstance(v, ndarray):
            base = v.base
            if type(base) is bytes:
                imm = not v.flags.writeable
            elif v.flags.writeable:
                imm = False
            else:
                m = base
                while isinstance(m, ndarray):
                    m = m.base
                imm = type(m) is bytes
            recs[name] = new(rec_type, (name, v, v.dtype, v.shape, v.strides, base, imm))
    k = id(snap)

    def _gone(ref, k=k):
        cur = _ISSUED.get(k)
        if cur is not None and cur[0] is ref:
            del _ISSUED[k]

    _ISSUED[k] = (weakref.ref(snap, _gone), os.getpid(), MappingProxyType(recs))


def issued_fields(snap) -> MappingProxyType | None:
    """Read-only {field name: IssuedField} recorded when this process issued ``snap``; None if this process did not
    issue it (hand-built, replaced, unpickled, another process, or issued before a fork). Nothing reachable from the
    result can change the registry: the mapping is a read-only proxy and the records are immutable tuples."""
    ent = _ISSUED.get(id(snap))
    if ent is None or ent[0]() is not snap or ent[1] != os.getpid():
        return None
    return ent[2]


def issued_arrays(snap) -> MappingProxyType | None:
    """Diagnostics: a read-only copy {field name: array} of the arrays ``snap`` was issued with, or None (see
    issued_fields). Changing the copy is refused and could not reach the registry anyway (B2-A07-P02)."""
    recs = issued_fields(snap)
    if recs is None:
        return None
    return MappingProxyType({n: r.array for n, r in recs.items()})


@dataclass(frozen=True, slots=True, weakref_slot=True)
class StateSnapshot:
    """Immutable observation snapshot passed to game/ai/ pure evaluation functions."""

    world_seed: int
    current_week: int
    era: int
    space_tech_gating: bool

    # Country read-only arrays [C]
    country_ids: np.ndarray
    country_codes: tuple[str, ...]
    country_treasury: np.ndarray
    country_weekly_expense: np.ndarray
    country_net_balance: np.ndarray
    country_tax_level: np.ndarray
    country_laws: np.ndarray
    country_bureaucracy: np.ndarray
    country_construction_capacity: np.ndarray
    country_construction_paused: np.ndarray
    country_emergency_supply_flag: np.ndarray
    country_radical_ratio: np.ndarray
    country_space_radical_ratio: np.ndarray
    country_ruling_ig_clout: np.ndarray
    country_revolution_risk: np.ndarray
    country_innovation_per_week: np.ndarray
    country_active_tech_id: np.ndarray
    country_tech_owned: np.ndarray
    country_launchpad_free_slots: np.ndarray
    country_rocket_reliability: np.ndarray
    country_enacting_law_id: np.ndarray
    country_missions_launched: np.ndarray

    # RegionNode read-only arrays [R]
    region_ids: np.ndarray
    region_codes: tuple[str, ...]
    region_owner_country_id: np.ndarray
    region_market_id: np.ndarray
    region_has_atmosphere: np.ndarray
    region_local_goods: np.ndarray
    region_stockpile: np.ndarray
    region_stockpile_max: np.ndarray
    region_qualified_labor: np.ndarray  # [R, PROFESSION_COUNT]

    # BuildingInstance read-only arrays [B]
    bldg_ids: np.ndarray
    bldg_keys: tuple[str, ...]
    bldg_region_id: np.ndarray
    bldg_tier: np.ndarray
    bldg_level: np.ndarray
    bldg_active_pms: np.ndarray
    bldg_pm_last_changed_week: np.ndarray
    bldg_deficit_streak: np.ndarray
    bldg_throttle: np.ndarray
    bldg_revenue: np.ndarray
    bldg_input_cost: np.ndarray
    bldg_wages_paid: np.ndarray
    bldg_out_good_ids: np.ndarray
    bldg_out_qty_per_lvl: np.ndarray
    bldg_in_good_ids: np.ndarray
    bldg_in_qty_per_lvl: np.ndarray

    # Market & Logistics & TradeRoute read-only arrays
    market_owner_country_id: np.ndarray
    market_base_price: np.ndarray
    market_current_price: np.ndarray
    route_active: np.ndarray
    route_exporter_market: np.ndarray
    route_importer_market: np.ndarray
    route_edge_id: np.ndarray
    route_good_id: np.ndarray
    route_volume: np.ndarray
    route_deficit_streak: np.ndarray
    route_hop_count: np.ndarray
    edge_from_region: np.ndarray
    edge_to_region: np.ndarray
    edge_delta_v: np.ndarray
    edge_synodic_weeks: np.ndarray
    edge_window_offset: np.ndarray
    edge_capacity_max: np.ndarray

    # Rival milestone progress: tuple[(country_id, mission_id, eta_weeks)]
    rival_milestones: tuple[tuple[int, str, int], ...]
    construction_queue: tuple[dict, ...] = ()
    m3_space_race_enabled: bool = False
    m3_politics_enabled: bool = False
    m3_independence_enabled: bool = False
    pop_model_version: int = 1
    country_launchpad_lat_deg: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_launchpad_mult: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_launch_experience: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    country_mission_exp: np.ndarray = field(default_factory=lambda: np.zeros((0, 6), dtype=np.int32))
    country_budget_cut_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_fiscal_balance_avg: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    region_latitude: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_turmoil: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    market_buy_orders: np.ndarray = field(default_factory=lambda: np.zeros((0, 66), dtype=np.float64))
    market_sell_orders: np.ndarray = field(default_factory=lambda: np.zeros((0, 66), dtype=np.float64))
    global_milestones: tuple[tuple[str, tuple[str, ...]], ...] = ()
    country_milestones: tuple[tuple[str, tuple[str, ...]], ...] = ()
    country_completed_missions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    active_mission_countries: tuple[int, ...] = ()
    active_leases: tuple[tuple[int, int, int, float], ...] = ()
    independence_crises: tuple[tuple[int, int, float, float, int], ...] = ()
    region_pop: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    bldg_is_bankrupt: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    bldg_min_input_ratio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    bldg_efficiency: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    bldg_employment_ratio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    in_transit_summary: tuple[tuple[int, int, float, int], ...] = ()
    # Derived (not a SimState array): whole-path worst-case resupply lead time per region [R]
    region_supply_lead_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    # M4-1 geography (empty without a map): permanent region uid [R], province uid / region [P]
    region_uids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    # B2 permanent identifiers (game.core.uids)
    country_uids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    pop_uids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    bldg_uids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    province_uids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    province_region_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    # M4-2 v4.2 politics: institution levels [C, 6] and sparse RegionLawOverride rows [K]
    country_institution_levels: np.ndarray = field(default_factory=lambda: np.zeros((0, 6), dtype=np.int8))
    lawovr_region_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    lawovr_slot: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lawovr_value: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lawovr_authority: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    lawovr_until_week: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    # M42-005 anchors: province uid (-1 none) and kind of each building [B] and pop cohort [P]
    bldg_anchor_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    bldg_anchor_kind: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    pop_anchor_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    pop_anchor_kind: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    # M42-010: static facts the map needs after a load (names from the state, so new countries are named)
    start_year: int = 0
    country_display_names: tuple[str, ...] = ()
    country_short_names: tuple[str, ...] = ()
    map_markers: tuple[dict, ...] = ()

    @classmethod
    def from_state(
        cls,
        state: SimState,
        rival_milestones: tuple[tuple[int, str, int], ...] = (),
    ) -> "StateSnapshot":
        """Build an immutable StateSnapshot from SimState without exposing writable references."""
        n_c = state.country_id.shape[0]
        n_r = state.region_id.shape[0]

        # Derive country-wide and space-only radical ratios and qualified labor per region
        c_rad = np.zeros(n_c, dtype=np.float64)
        c_pop = np.zeros(n_c, dtype=np.float64)
        c_space_rad = np.zeros(n_c, dtype=np.float64)
        c_space_pop = np.zeros(n_c, dtype=np.float64)
        reg_pop = np.zeros(n_r, dtype=np.int64)
        reg_labor = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int32)

        reg_has_atmo = state.region_has_atmosphere
        reg_owner = state.region_owner_country_id
        # the unemployed pool is also counted as entry-level labor (profession 2)
        _pop_aggregates(state.pop_size, state.pop_region_id, state.pop_profession, state.pop_radical_ratio,
                        reg_owner, reg_has_atmo, n_c, c_rad, c_pop, c_space_rad, c_space_pop, reg_pop, reg_labor)

        for c in range(n_c):
            c_rad[c] = (c_rad[c] / c_pop[c]) if c_pop[c] > 0.0 else 0.0
            c_space_rad[c] = (c_space_rad[c] / c_space_pop[c]) if c_space_pop[c] > 0.0 else 0.0

        c_rad = _ro_copy(c_rad)
        c_space_rad = _ro_copy(c_space_rad)
        reg_pop = _ro_copy(reg_pop)
        reg_labor = _ro_copy(reg_labor)

        c_codes = (
            tuple(state.country_idx_to_code)
            if len(state.country_idx_to_code) == n_c
            else tuple(f"C{i}" for i in range(n_c))
        )
        r_codes = (
            tuple(state.region_idx_to_code)
            if len(state.region_idx_to_code) == n_r
            else tuple(f"R{i}" for i in range(n_r))
        )
        b_keys = (
            tuple(state.bldg_idx_to_key)
            if len(state.bldg_idx_to_key) == state.bldg_id.shape[0]
            else tuple(f"B{i}" for i in range(state.bldg_id.shape[0]))
        )

        # Cargo still on its way (ESCROW_IN_TRANSIT == 0). This used to select status 1 (delivered), so the
        # AI saw long-delivered cargo as pending and never saw what was actually in transit.
        tr_idxs = np.flatnonzero((state.escrow_status == ESCROW_IN_TRANSIT) & (state.escrow_qty > 0.0))
        if tr_idxs.size > 0:
            in_tr_tup = tuple(
                zip(
                    state.escrow_dest_region[tr_idxs].tolist(),
                    state.escrow_good_id[tr_idxs].tolist(),
                    state.escrow_qty[tr_idxs].tolist(),
                    state.escrow_eta_week[tr_idxs].tolist(),
                )
            )
        else:
            in_tr_tup = ()

        snap = cls(
            world_seed=int(state.seed),
            current_week=int(state.current_week),
            era=int(state.era),
            space_tech_gating=bool(state.m2_space_enabled or state.m3_space_race_enabled),
            country_ids=_ro_copy(state.country_id),
            country_codes=c_codes,
            country_treasury=_ro_copy(state.country_treasury),
            country_weekly_expense=_ro_copy(state.country_weekly_expense),
            country_net_balance=_ro_copy(state.country_net_balance),
            country_tax_level=_ro_copy(state.country_tax_level),
            country_laws=_ro_copy(state.country_laws),
            country_bureaucracy=_ro_copy(state.country_bureaucracy),
            country_construction_capacity=_ro_copy(state.country_construction_capacity),
            country_construction_paused=_ro_copy(state.country_construction_paused),
            country_emergency_supply_flag=_ro_copy(state.country_emergency_supply_flag),
            country_radical_ratio=c_rad,
            country_space_radical_ratio=c_space_rad,
            country_ruling_ig_clout=_ro_copy(state.country_ruling_ig_clout),
            country_revolution_risk=_ro_copy(state.country_revolution_risk),
            country_innovation_per_week=_ro_copy(state.country_innovation_per_week),
            country_active_tech_id=_ro_copy(state.country_active_tech_id),
            country_tech_owned=_ro_copy(state.country_tech_owned),
            country_launchpad_free_slots=_ro_copy(state.country_launchpad_free_slots),
            country_rocket_reliability=_ro_copy(state.country_rocket_reliability),
            country_enacting_law_id=_ro_copy(state.country_enacting_law_id),
            country_missions_launched=_ro_copy(state.country_missions_launched),
            region_ids=_ro_copy(state.region_id),
            region_codes=r_codes,
            region_owner_country_id=_ro_copy(state.region_owner_country_id),
            region_market_id=_ro_copy(state.region_market_id),
            region_has_atmosphere=_ro_copy(state.region_has_atmosphere),
            region_local_goods=_ro_copy(state.region_local_goods),
            region_stockpile=_ro_copy(state.region_stockpile),
            region_stockpile_max=_ro_copy(state.region_stockpile_max),
            region_qualified_labor=reg_labor,
            bldg_ids=_ro_copy(state.bldg_id),
            bldg_keys=b_keys,
            bldg_region_id=_ro_copy(state.bldg_region_id),
            bldg_tier=_ro_copy(state.bldg_tier),
            bldg_level=_ro_copy(state.bldg_level),
            bldg_active_pms=_ro_copy(state.bldg_active_pms),
            bldg_pm_last_changed_week=_ro_copy(state.bldg_pm_last_changed_week),
            bldg_deficit_streak=_ro_copy(state.bldg_deficit_streak),
            bldg_throttle=_ro_copy(state.bldg_throttle),
            bldg_revenue=_ro_copy(state.bldg_revenue),
            bldg_input_cost=_ro_copy(state.bldg_input_cost),
            bldg_wages_paid=_ro_copy(state.bldg_wages_paid),
            bldg_out_good_ids=_ro_copy(state.bldg_out_good_ids),
            bldg_out_qty_per_lvl=_ro_copy(state.bldg_out_qty_per_lvl),
            bldg_in_good_ids=_ro_copy(state.bldg_in_good_ids),
            bldg_in_qty_per_lvl=_ro_copy(state.bldg_in_qty_per_lvl),
            market_owner_country_id=_ro_copy(state.market_owner_country_id),
            market_base_price=_ro_copy(state.market_base_price),
            market_current_price=_ro_copy(state.market_current_price),
            route_active=_ro_copy(state.route_active),
            route_exporter_market=_ro_copy(state.route_exporter_market),
            route_importer_market=_ro_copy(state.route_importer_market),
            route_edge_id=_ro_copy(state.route_edge_id),
            route_good_id=_ro_copy(state.route_good_id),
            route_volume=_ro_copy(state.route_volume),
            route_deficit_streak=_ro_copy(state.route_deficit_streak),
            route_hop_count=_ro_copy(state.route_hop_count),
            edge_from_region=_ro_copy(state.edge_from_region),
            edge_to_region=_ro_copy(state.edge_to_region),
            edge_delta_v=_ro_copy(state.edge_delta_v),
            edge_synodic_weeks=_ro_copy(state.edge_synodic_weeks),
            edge_window_offset=_ro_copy(state.edge_window_offset),
            edge_capacity_max=_ro_copy(state.edge_capacity_max),
            rival_milestones=rival_milestones,
            construction_queue=tuple(dict(q) for q in state.construction_queue),
            m3_space_race_enabled=bool(state.m3_space_race_enabled),
            m3_politics_enabled=bool(state.m3_politics_enabled),
            m3_independence_enabled=bool(state.m3_independence_enabled),
            pop_model_version=int(state.pop_model_version),
            country_launchpad_lat_deg=_ro_copy(state.country_launchpad_lat_deg),
            country_launchpad_mult=_ro_copy(state.country_launchpad_mult),
            country_launch_experience=_ro_copy(state.country_launch_experience),
            country_mission_exp=_ro_copy(state.country_mission_exp),
            country_budget_cut_weeks=_ro_copy(state.country_budget_cut_weeks),
            region_latitude=_ro_copy(state.region_latitude),
            region_turmoil=_ro_copy(state.region_turmoil),
            market_buy_orders=_ro_copy(state.market_buy_orders),
            market_sell_orders=_ro_copy(state.market_sell_orders),
            global_milestones=tuple(
                sorted((str(k), tuple(str(h) for h in (v if isinstance(v, (list, tuple)) else (v,)))) for k, v in state.global_milestones.items())
            ),
            country_milestones=tuple(
                sorted((str(k), tuple(str(m) for m in v)) for k, v in state.country_milestones.items())
            ),
            country_completed_missions=tuple(
                sorted((str(k), tuple(str(m) for m in v)) for k, v in state.country_completed_missions.items())
            ),
            active_mission_countries=tuple(sorted(int(m["country_id"]) for m in state.active_missions)),
            active_leases=tuple(
                (
                    int(tr["lessee_country_id"]),
                    int(tr["host_country_id"]),
                    int(tr["host_region_id"]),
                    float(tr["weekly_fee"]),
                )
                for tr in state.lease_treaties
            ),
            independence_crises=tuple(
                (
                    int(c["region_id"]),
                    int(c["country_id"]),
                    float(c.get("will_w", 0.0)),
                    float(c.get("capability_k", 0.0)),
                    int(c.get("opened_week", 0)),
                )
                for c in state.independence_crises
            ),
            region_pop=reg_pop,
            bldg_is_bankrupt=_ro_copy(state.bldg_is_bankrupt),
            bldg_min_input_ratio=_ro_copy(state.bldg_min_input_ratio),
            bldg_efficiency=_ro_copy(state.bldg_efficiency),
            bldg_employment_ratio=_ro_copy(state.bldg_employment_ratio),
            in_transit_summary=in_tr_tup,
            region_supply_lead_weeks=_ro_copy(build_region_supply_lead_weeks(state)),
            country_fiscal_balance_avg=_ro_copy(state.country_fiscal_balance_avg),
            region_uids=_ro_copy(state.region_uid),
            country_uids=_ro_copy(state.country_uid),
            pop_uids=_ro_copy(state.pop_uid),
            bldg_uids=_ro_copy(state.bldg_uid),
            province_uids=_ro_copy(state.province_uid),
            province_region_id=_ro_copy(state.province_region_id),
            country_institution_levels=_ro_copy(state.country_institution_levels),
            lawovr_region_uid=_ro_copy(state.lawovr_region_uid),
            lawovr_slot=_ro_copy(state.lawovr_slot),
            lawovr_value=_ro_copy(state.lawovr_value),
            lawovr_authority=_ro_copy(state.lawovr_authority),
            lawovr_until_week=_ro_copy(state.lawovr_until_week),
            bldg_anchor_uid=_ro_copy(state.bldg_anchor_uid),
            bldg_anchor_kind=_ro_copy(state.bldg_anchor_kind),
            pop_anchor_uid=_ro_copy(state.pop_anchor_uid),
            pop_anchor_kind=_ro_copy(state.pop_anchor_kind),
            start_year=int(state.start_year),
            country_display_names=tuple(str(n) for n in state.country_display_names),
            country_short_names=tuple(str(n) for n in state.country_short_names),
            map_markers=tuple(dict(m) for m in state.map_markers),
        )
        _register_issued(snap)
        return snap


_SNAPSHOT_FIELD_NAMES = tuple(f.name for f in fields(StateSnapshot))
