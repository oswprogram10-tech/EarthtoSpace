"""SimulationCore orchestrator and facade views matching P0 Spec 2 test harness APIs."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import os

import numba
from numba import njit

from game.core.buildings import (
    BUILDING_KEY_ALIASES,
    canonical_building_key,
    candidate_building_keys,
    estimate_construction_deposit,
    get_construction_spec,
    good_has_source,
    material_reject_code,
    material_without_source,
)
from game.core.commands import (
    country_order_ranks,
    BuildModuleCommand,
    AckJournalCommand,
    CancelReliefOrderCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    Command,
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    PlaceReliefOrderCommand,
    ReleaseRegionCommand,
    ProposeBillCommand,
    ProposeTreatyCommand,
    DeliveryContractCommand,
    RespondMovementCommand,
    ProposeCustomsUnionCommand,
    ProposePeaceAgreementCommand,
    CustomsUnionActionCommand,
    RenameRegionCommand,
    SplitRegionCommand,
    ResolveIndependenceCommand,
    SelectTechCommand,
    SetTaxRateCommand,
    SettlementCommand,
    StartLawCommand,
    TreatyActionCommand,
    WithdrawBillCommand,
    sort_commands,
)
from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    LAW_SLOT_AI,
    LAW_SLOT_LIFE_SUPPORT,
    LAW_SLOT_SPACE,
    LOCAL_GOOD_OFFSET,
    MARKET_GOOD_COUNT,
    MAX_ROUTE_HOPS,
    PROFESSION_COUNT,
    PROF_UNEMPLOYED,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
)
from game.core.loader import load_scenario_into_state
from game.core.rng import splitmix64_next
from game.core.snapshot import StateSnapshot
from game.core.state import SimState
from game.economy.accounting import (
    stage7_accounting_and_dividends,
    stage7_public_spending,
    stage7_recirculate_savings,
)
from game.economy.escrow import stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.logistics import find_market_connecting_path
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production
from game.economy import delivery_settlement as _delivery
from game.economy import farm_pilot as _farm
from game.economy import relief_pilot as _relief
from game.economy import subsistence_trial as _subsistence
from game.history import civil_journal as _journal
from game.history import resource_discovery as _resources
from game.diplomacy import customs_union as _customs
from game.diplomacy import peace_civil as _peace
from game.diplomacy import treaties as _treaties
from game.politics.independence import (
    release_region_as_subject,
    resolve_independence_crisis,
    update_independence_week,
)
from game.politics.interest_groups import update_interest_groups_week
from game.politics.laws import advance_laws_week, start_law_enactment
from game.politics.permissions import (
    PERM_IMPORT_EXPORT,
    PERM_NEW_CONSTRUCTION,
    PERM_PRIVATE_INVESTMENT_FUNDS,
    PERM_PRIVATE_PRODUCTION_METHOD,
    PERM_PRODUCTION_TARGETS,
    PERM_PUBLIC_INVESTMENT,
    building_action,
    decide,
)
from game.population.baskets import stage3_compute_pop_orders
from game.economy.income_v2 import stage7_public_payroll
from game.population import income_ledger as _income
from game.population import movement_ledger as _moves
from game.core import eras as _eras
from game.core import layout as _layout
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.space.leases import advance_leases_week, cancel_lease_treaty, sign_lease_treaty
from game.space.missions import advance_missions_week, start_mission
from game.space import arcadia_flow as _arcadia
from game.space import settlement as _settle
from game.space.tech import (
    advance_research_week,
    advance_research_week_legacy,
    clear_invalid_active_research,
    select_tech_block,
)


BUILDING_KEY_ALIASES_UNUSED = BUILDING_KEY_ALIASES

# TODO(balance): weight of the newest week in country_fiscal_balance_avg (~26-week memory).
FISCAL_BALANCE_AVG_ALPHA = 1.0 / 26.0


class BuildingView:
    """Read/inspect facade for a single BuildingInstance in SimState."""

    def __init__(self, state: SimState, b_idx: int) -> None:
        self._s = state
        self._idx = b_idx

    @property
    def id(self) -> int:
        return int(self._s.bldg_id[self._idx])

    @property
    def key(self) -> str:
        return self._s.bldg_idx_to_key[self._idx]

    @property
    def is_bankrupt(self) -> bool:
        return bool(self._s.bldg_is_bankrupt[self._idx] != 0)

    @property
    def cash_reserve(self) -> float:
        return float(self._s.bldg_cash_reserve[self._idx])

    @property
    def throughput(self) -> float:
        return float(self._s.bldg_efficiency[self._idx] * self._s.bldg_min_input_ratio[self._idx])

    @property
    def efficiency(self) -> float:
        return float(self._s.bldg_efficiency[self._idx])


class PopView:
    """Read/inspect facade for a single PopGroup in SimState."""

    def __init__(self, state: SimState, p_idx: int) -> None:
        self._s = state
        self._idx = p_idx

    @property
    def id(self) -> int:
        return int(self._s.pop_id[self._idx])

    @property
    def standard_of_living(self) -> float:
        return float(self._s.pop_sol[self._idx])

    @property
    def size(self) -> int:
        return int(self._s.pop_size[self._idx])

    @property
    def radical_ratio(self) -> float:
        return float(self._s.pop_radical_ratio[self._idx])


class NodeView:
    """Read/mutate facade for a single RegionNode in SimState."""

    def __init__(self, state: SimState, r_idx: int) -> None:
        self._s = state
        self._idx = r_idx

    @property
    def id(self) -> int:
        return int(self._s.region_id[self._idx])

    @property
    def code(self) -> str:
        return self._s.region_idx_to_code[self._idx]

    @property
    def weekly_deaths(self) -> int:
        return int(self._s.region_weekly_deaths[self._idx])

    @property
    def total_radicals(self) -> float:
        mask = self._s.pop_region_id == self._idx
        if not np.any(mask):
            return 0.0
        return float(np.sum(self._s.pop_size[mask].astype(np.float64) * self._s.pop_radical_ratio[mask].astype(np.float64)))

    def get_stockpile(self, good_code: str) -> float:
        gid = GOOD_ID_BY_CODE[good_code]
        sp_idx = gid - STOCKPILE_OFFSET
        return float(self._s.region_stockpile[self._idx, sp_idx])

    def set_stockpile(self, good_code: str, amount: float) -> None:
        gid = GOOD_ID_BY_CODE[good_code]
        sp_idx = gid - STOCKPILE_OFFSET
        self._s.region_stockpile[self._idx, sp_idx] = float(amount)

    def get_deficit_ratio(self, good_code: str) -> float:
        gid = GOOD_ID_BY_CODE[good_code]
        lg_idx = gid - LOCAL_GOOD_OFFSET
        return float(self._s.region_local_goods[self._idx, lg_idx, 3])

    def override_power_generation(self, mw: float) -> None:
        self._s.region_power_override[self._idx] = float(mw)

    def get_building(self, bldg_key: str) -> BuildingView:
        b_idx = self._s.bldg_code_to_idx[(self._idx, bldg_key)]
        return BuildingView(self._s, b_idx)


class MarketView:
    """Market price facade across registered goods (defaulting to primary/first market)."""

    def __init__(self, state: SimState, market_idx: int = 0) -> None:
        self._s = state
        self._m = market_idx

    def get_base_price(self, good_code: str) -> float:
        gid = GOOD_ID_BY_CODE[good_code]
        return float(self._s.market_base_price[self._m, gid])

    def get_current_price(self, good_code: str, market_idx: int | None = None) -> float:
        gid = GOOD_ID_BY_CODE[good_code]
        m = self._m if market_idx is None else market_idx
        return float(self._s.market_current_price[m, gid])


class OrbitGraphView:
    """Orbital logistics phase-penalty query helper."""

    def __init__(self, state: SimState) -> None:
        self._s = state

    def get_phase_penalty(self, from_code: str, to_code: str) -> float:
        r_from = self._s.region_code_to_idx[from_code]
        r_to = self._s.region_code_to_idx[to_code]
        for e_idx in range(self._s.edge_id.shape[0]):
            ef = int(self._s.edge_from_region[e_idx])
            et = int(self._s.edge_to_region[e_idx])
            if (ef == r_from and et == r_to) or (ef == r_to and et == r_from):
                syn = int(self._s.edge_synodic_weeks[e_idx])
                if syn <= 1:
                    return 0.0
                off = int(self._s.edge_window_offset[e_idx])
                return float(0.5 * (1.0 - np.cos(2.0 * np.pi * (self._s.current_week - off) / syn)))
        raise KeyError(f"No edge between {from_code} and {to_code}")


@dataclass(frozen=True)
class CargoView:
    cargo_id: int
    destination: str
    origin: str
    good_code: str
    qty: float
    eta_week: int


class LogisticsView:
    """In-transit escrow cargo query helper."""

    def __init__(self, state: SimState) -> None:
        self._s = state

    @property
    def in_transit_cargos(self) -> list[CargoView]:
        out: list[CargoView] = []
        for i in range(self._s.escrow_status.shape[0]):
            if self._s.escrow_status[i] == ESCROW_IN_TRANSIT:
                dest_idx = int(self._s.escrow_dest_region[i])
                orig_idx = int(self._s.escrow_origin_region[i])
                gid = int(self._s.escrow_good_id[i])
                out.append(
                    CargoView(
                        cargo_id=int(self._s.escrow_cargo_id[i]),
                        destination=self._s.region_idx_to_code[dest_idx],
                        origin=self._s.region_idx_to_code[orig_idx],
                        good_code=GOOD_CODE_BY_ID[gid],
                        qty=float(self._s.escrow_qty[i]),
                        eta_week=int(self._s.escrow_eta_week[i]),
                    )
                )
        return out


class LedgerView:
    """Escrow settlement verification helper."""

    def __init__(self, state: SimState) -> None:
        self._s = state

    def verify_escrow_settled(self, region_id: int) -> bool:
        return bool(self._s.escrow_settled_count_by_region[region_id] > 0)

    def delivered_count(self) -> int:
        return int(np.sum(self._s.escrow_status == ESCROW_DELIVERED))


# M4-0: thread count for the parallel (prange) stage kernels. Measured on the 6-core/12-thread dev PC
# (docs/m4_0_scalability_report.md 6.2): Numba's default of every hardware thread was the slowest
# setting at 600-1000 regions, because idle worker threads keep spinning and slow the serial kernels
# and the Python AI that run right after; 4 threads were fastest or near-fastest everywhere. Results do
# not depend on the thread count (state hashes identical for 1/2/4/12). Override with the environment
# variable EARTHTOSPACE_SIM_THREADS (or NUMBA_NUM_THREADS, which caps it).
SIM_THREADS_DEFAULT = 4


def sim_thread_count() -> int:
    """Threads the parallel stage kernels use: EARTHTOSPACE_SIM_THREADS or 4, capped by Numba's pool."""
    try:
        want = int(os.environ.get("EARTHTOSPACE_SIM_THREADS", SIM_THREADS_DEFAULT))
    except ValueError:
        want = SIM_THREADS_DEFAULT
    return max(1, min(want, int(numba.config.NUMBA_NUM_THREADS)))


@njit(cache=True, nogil=True)
def _construction_capacity_kernel(
    cs_idx: np.ndarray,
    n_countries: int,
    bldg_is_bankrupt: np.ndarray,
    bldg_level: np.ndarray,
    bldg_region_id: np.ndarray,
    region_owner_country_id: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_throttle: np.ndarray,
) -> np.ndarray:
    """Country construction capacity from operating construction_sector buildings (P1-01), ascending b."""
    new_cap = np.full(n_countries, 10.0, dtype=np.float64)
    n_r = region_owner_country_id.shape[0]
    for k in range(cs_idx.shape[0]):
        b = cs_idx[k]
        if bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0:
            continue
        br = int(bldg_region_id[b])
        if not (0 <= br < n_r):
            continue
        cid = int(region_owner_country_id[br])
        if not (0 <= cid < n_countries):
            continue
        prod_factor = (
            float(bldg_employment_ratio[b])
            * float(bldg_efficiency[b])
            * float(bldg_min_input_ratio[b])
            * float(bldg_throttle[b])
        )
        clamped = prod_factor
        if clamped != clamped:  # NaN: the old max(0.0, min(1.0, x)) returned 1.0
            clamped = 1.0
        if clamped > 1.0:
            clamped = 1.0
        if clamped < 0.0:
            clamped = 0.0
        new_cap[cid] += 30.0 * float(bldg_level[b]) * clamped
    return new_cap


def _region_index_of_uid(st: SimState, region_uid: int) -> int:
    hit = np.flatnonzero(st.region_uid == int(region_uid))
    return int(hit[0]) if hit.size else -1


# ETS-M5-B r3: where a new building is staffed only from real idle workers when it completes: the Shackleton lunar base
# (internal region code from the scenario data) of a game started from the 2035 scenario (start_year, also from the
# scenario data; both are saved with the game). Everywhere else nothing changes; see _advance_construction_queue.
M5B_LUNAR_BASE_START_YEAR = 2035
M5B_LUNAR_BASE_CODES: frozenset[str] = frozenset({"luna_shackleton"})

# stalled_reason of a queued project whose country's construction capacity went to the projects ahead of it this week
STALL_WAITING_CAPACITY = "WAITING_CAPACITY"


def endgame_settlement_requested() -> bool:
    """ETS-M5C-ENDGAME-2100-A switch, read once when a game starts (default OFF)."""
    return os.environ.get("EARTHTOSPACE_ENDGAME_SETTLEMENT", "").strip().lower() in ("1", "on", "true", "yes")


class SimulationCore:
    """Main M1 headless simulation engine wrapping SimState and 8-stage pipeline."""

    def __init__(self, state: SimState) -> None:
        self.state = state
        # B2-FIX-02 N01: pop model 2 runs on the canonical row layout (pop / building rows in UID order)
        _layout.canonicalize(state)
        self.market = MarketView(state, 0)
        self.orbit_graph = OrbitGraphView(state)
        self.logistics = LogisticsView(state)
        self.ledger = LedgerView(state)
        self._command_queue: list[Command] = []
        self.executed_commands_history: list[tuple[int, list[Command]]] = []
        self.last_command_rejections: list[tuple[Command, str]] = []
        # M4-2 (8.3.15): applied commands that used an 'induce'/'conditional' permission (option 가: allowed, recorded)
        self.last_command_permission_notes: list[tuple[Command, str, str]] = []
        self.last_week_events: list[dict] = []
        self._passing_countries: set[int] = set()  # this week's countries whose construction capacity is passed on
        self.last_tick_ms: float = 0.0
        self.last_stage_ms: dict[str, float] = {}  # M4-0: per-stage wall time of the last tick
        self.load_warnings: list[str] = []  # set by persistence.load_simulation (D01/D02)
        # M4-1-REGION-EDIT-01: the engine does not know who plays. The UI tells it every tick; region split /
        # rename commands are only honoured for this country (-1 = nobody, every such command is refused).
        # Not part of SimState: not hashed, not saved.
        self.player_country_id: int = -1
        # (command, Verdict) of every refused region-edit command of the last apply_pending_commands (UI detail text)
        self.last_region_edit_verdicts: list[tuple[Command, object]] = []
        # ETS-M5B-ARCADIA-R1: read-only recorder of the 2035 Arcadia resupply (None = OFF, the default). Not part of
        # SimState: not hashed, not saved; it only reads the state between the stages of the weekly step.
        self.arcadia_flow = _arcadia.recorder_for(state)
        # ETS-M4-ERA-PROGRESSION-R1: the era follows the design's year table (OFF by default). A setting of the session,
        # not of the game: not hashed, not saved; the era it reaches is the ordinary saved field.
        self.era_calendar: bool = _eras.enabled_by_environment()
        # ETS-M5C-ENDGAME-2100-A: the 2100 settlement record (endgame.settlement.EndgameLedger, immutable; None = OFF, the
        # default). Not part of SimState: not hashed, no rule reads it; a save carries it around the ordinary bytes.
        self.endgame = None

    @classmethod
    def load_scenario(
        cls,
        path: str | Path,
        seed: int | None = None,
        m3_override: bool | None = None,
        pol21: bool | None = None,
        pol21_profile: str | Path | None = None,
        farm_pilot: bool | None = None,
        treaty_pilot: bool | None = None,
        civil: bool | None = None,
        ideology_diplomacy: bool | None = None,
        relief_pilot: bool | None = None,
        civil_journal: bool | None = None,
        m5b_settlement: bool | str | None = None,
        m5b_power: bool | None = None,
        m5b_combined: bool | None = None,
        m5c_delivery: bool | None = None,
        resource_discovery: bool | None = None,
        resource_data: str | Path | None = None,
        endgame_settlement: bool | None = None,
        subsistence_trial: dict | None = None,
    ) -> "SimulationCore":
        state = load_scenario_into_state(path, seed=seed, m3_override=m3_override, pol21=pol21,
                                         pol21_profile=pol21_profile, farm_pilot=farm_pilot,
                                         treaty_pilot=treaty_pilot, civil=civil,
                                         ideology_diplomacy=ideology_diplomacy, relief_pilot=relief_pilot,
                                         civil_journal=civil_journal, m5b_settlement=m5b_settlement,
                                         m5b_power=m5b_power, m5b_combined=m5b_combined,
                                         m5c_delivery=m5c_delivery,
                                         resource_discovery=resource_discovery, resource_data=resource_data,
                                         subsistence_trial=subsistence_trial)
        core = cls(state)
        if endgame_settlement is None:
            endgame_settlement = endgame_settlement_requested()
        if endgame_settlement:
            from endgame.settlement import attach as _endgame_attach

            core.endgame = _endgame_attach(state)
        return core

    @property
    def current_week(self) -> int:
        return int(self.state.current_week)

    @property
    def buildings(self) -> list[BuildingView]:
        return [BuildingView(self.state, i) for i in range(self.state.bldg_id.shape[0])]

    @property
    def pops(self) -> list[PopView]:
        return [PopView(self.state, i) for i in range(self.state.pop_id.shape[0])]

    @property
    def registered_goods(self) -> list[str]:
        return list(GOOD_CODE_BY_ID)

    def get_node(self, region_code: str) -> NodeView:
        r_idx = self.state.region_code_to_idx[region_code]
        return NodeView(self.state, r_idx)

    def snapshot_all_goods(self) -> dict[str, float]:
        arr = self.state.snapshot_all_goods()
        return {GOOD_CODE_BY_ID[i]: float(arr[i]) for i in range(GOOD_COUNT)}

    def get_total_system_money(self) -> float:
        return self.state.total_system_money()

    def get_state_hash(self) -> str:
        return self.state.compute_state_hash()

    def create_snapshot(
        self,
        rival_milestones: tuple[tuple[int, str, int], ...] = (),
    ) -> StateSnapshot:
        """Create a read-only CQRS StateSnapshot for AI evaluation."""
        snap = StateSnapshot.from_state(self.state, rival_milestones=rival_milestones)
        return snap if self.endgame is None else dataclasses.replace(snap, endgame=self.endgame)

    def enqueue_commands(self, commands: Iterable[Command]) -> None:
        """Queue CQRS commands to be deterministically sorted and applied at tick start."""
        self._command_queue.extend(commands)

    def set_player_country(self, country_id: int) -> None:
        """Tell the engine which country the human plays (-1 = none). Only that country may split / rename regions."""
        self.player_country_id = int(country_id)

    def _append_event(self, ev: dict) -> None:
        """Record an event; pilot farms restored by an owner change (ETS-M43-C) become events of their own."""
        restored = ev.pop("m43c_farms_restored", ())
        self.last_week_events.append(ev)
        self.last_week_events.extend(restored)

    def apply_pending_commands(self) -> list[Command]:
        """Sort and apply all pending CQRS commands deterministically at tick start."""
        # Reset every week so callers never see last week's refusals again.
        self.last_command_rejections = []
        self.last_command_permission_notes = []
        if not self._command_queue:
            return []
        ordered = sort_commands(self._command_queue, country_order_ranks(self.state.country_idx_to_code)
                                if len(self.state.country_idx_to_code) == int(self.state.country_id.shape[0]) else None)
        self._command_queue.clear()

        st = self.state
        applied: list[Command] = []
        host_credits: list[tuple[int, float]] = []
        law_map = {
            "law.ppp_space_consortium": (0, LAW_SLOT_SPACE, 1),
            "law.public_life_support": (1, LAW_SLOT_LIFE_SUPPORT, 1),
            "law.agentic_ai_charter": (2, LAW_SLOT_AI, 2),
        }
        self.last_command_rejections = []
        self.last_region_edit_verdicts = []

        def _reject(c: Command, reason: str) -> None:
            self.last_command_rejections.append((c, reason))

        def _refused(c: Command, decision) -> bool:
            """Canonical permission gate (8.3.15): True = rejected; induce/conditional are noted."""
            if decision is None:
                return False
            if not decision.allowed:
                _reject(c, decision.reason)
                return True
            if decision.level in ("induce", "conditional"):
                self.last_command_permission_notes.append((c, decision.permission, decision.level))
            return False

        for cmd in ordered:
            cid = int(cmd.country_id)
            if not (0 <= cid < st.country_id.shape[0]):
                _reject(cmd, "INVALID_COUNTRY_ID")
                continue

            if isinstance(cmd, BuildModuleCommand):
                r = int(cmd.site_id)
                if not (0 <= r < st.region_id.shape[0]):
                    _reject(cmd, "INVALID_REGION_ID")
                    continue
                if int(st.region_owner_country_id[r]) != cid:
                    _reject(cmd, "UNAUTHORIZED_REGION")
                    continue
                if st.country_construction_paused[cid] == 1 and cmd.priority_slot > 0:
                    _reject(cmd, "CONSTRUCTION_PAUSED")
                    continue

                canon_key = canonical_building_key(cmd.module_type_id)
                spec = get_construction_spec(canon_key)
                if spec is None:
                    _reject(cmd, "UNKNOWN_BUILDING_TYPE")
                    continue
                is_space = st.region_has_atmosphere[r] == 0
                if spec.space_only and not is_space:
                    _reject(cmd, "SPACE_ONLY_MODULE")
                    continue
                if spec.earth_only and is_space:
                    _reject(cmd, "EARTH_ONLY_MODULE")
                    continue
                if (st.m2_space_enabled or st.m3_space_race_enabled) and spec.required_tech_idx >= 0:
                    if st.country_tech_owned[cid, spec.required_tech_idx] == 0:
                        _reject(cmd, "TECH_LOCKED")
                        continue

                target_b = -1
                cand_keys = candidate_building_keys(cmd.module_type_id)
                # M4-0: only this region's buildings, ascending (same first match as the full scan)
                region_bldgs = np.flatnonzero(st.bldg_region_id == r).tolist()
                for cand_key in cand_keys:
                    for b in region_bldgs:
                        if b < len(st.bldg_idx_to_key) and st.bldg_idx_to_key[b] == cand_key:
                            target_b = b
                            break
                    if target_b >= 0:
                        break
                if target_b < 0:
                    _reject(cmd, "BUILDING_NOT_FOUND")
                    continue
                if st.bldg_is_bankrupt[target_b] != 0:
                    _reject(cmd, "BUILDING_BANKRUPT")
                    continue
                if _refused(cmd, building_action(st, cid, target_b, PERM_NEW_CONSTRUCTION)):
                    continue
                no_source = material_without_source(spec, lambda g: good_has_source(
                    g, st.bldg_out_good_ids, st.region_stockpile,
                    st.escrow_good_id[(st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_qty > 0.0)].tolist()))
                if no_source is not None:  # nothing to buy anywhere: refused before any deposit is taken
                    _reject(cmd, material_reject_code(no_source))
                    continue
                funds_perm = decide(st, cid, PERM_PRIVATE_INVESTMENT_FUNDS)
                mkt_b = int(st.region_market_id[r])
                n_mkts_b = int(st.market_id.shape[0])
                m_prices = st.market_current_price[mkt_b] if 0 <= mkt_b < n_mkts_b else None
                deposit_cash = estimate_construction_deposit(spec, m_prices)

                inv_avail = (
                    float(st.country_investment_pool[cid])
                    if (
                        st.country_laws.shape[1] > LAW_SLOT_SPACE
                        and int(st.country_laws[cid, LAW_SLOT_SPACE]) != 0
                        and (funds_perm is None or funds_perm.allowed)  # 8.3.15 #02: no state use of private funds
                    )
                    else 0.0
                )
                inv_share = min(inv_avail, 0.5 * deposit_cash)
                treas_share = deposit_cash - inv_share
                if float(st.country_treasury[cid]) < treas_share:
                    _reject(cmd, "INSUFFICIENT_TREASURY")
                    continue

                # Deduct upfront cash deposit (treasury + private investment pool share) into closed-loop escrow
                st.country_treasury[cid] -= treas_share
                if inv_share > 0.0:
                    st.country_investment_pool[cid] -= inv_share
                qid = int(st.construction_next_queue_id)
                st.construction_next_queue_id = qid + 1
                st.construction_queue.append(
                    {
                        "queue_id": qid,
                        "country_id": cid,
                        "region_id": r,
                        "building_id": target_b,
                        "module_key": str(st.bldg_idx_to_key[target_b]),
                        "canonical_key": canon_key,
                        "priority_slot": int(cmd.priority_slot),
                        "points_done": 0.0,
                        "required_points": float(spec.required_points),
                        "weeks_elapsed": 0,
                        "min_weeks": int(spec.min_weeks),
                        "materials_remaining": {str(gid): float(qty) for gid, qty in spec.materials.items()},
                        "materials_buffered": {},
                        "init_cash_cost": float(spec.cash_cost),
                        "escrow_cash": float(deposit_cash),
                        "funded_treasury": float(treas_share),
                        "funded_investment_pool": float(inv_share),
                        "working_capital_grant": 0.0,
                        "stalled_reason": "",
                        "started_week": int(st.current_week),
                    }
                )
                applied.append(cmd)

            elif isinstance(cmd, ChangePMCommand):
                fid = int(cmd.facility_id)
                if not (0 <= fid < st.bldg_id.shape[0]):
                    _reject(cmd, "INVALID_FACILITY_ID")
                    continue
                b_reg = int(st.bldg_region_id[fid])
                if not (0 <= b_reg < st.region_id.shape[0]) or int(st.region_owner_country_id[b_reg]) != cid:
                    _reject(cmd, "UNAUTHORIZED_FACILITY")
                    continue
                if st.bldg_is_bankrupt[fid] != 0:
                    _reject(cmd, "BUILDING_BANKRUPT")
                    continue
                if st.m43_farm and cmd.target_pm_id in _farm.PM_IDS:
                    # ETS-M43-C pilot farm method, chosen by the player per farm (OFF: INVALID_PM_ID below)
                    why = _farm.pm_block(st, cid, fid, cmd.target_pm_id, self.player_country_id)
                    if why is not None:
                        _reject(cmd, why)
                        continue
                    if _refused(cmd, building_action(st, cid, fid, PERM_PRIVATE_PRODUCTION_METHOD)):
                        continue
                    self.last_week_events.append(_farm.apply_pm(st, fid, cmd.target_pm_id))
                    applied.append(cmd)
                    continue
                if cmd.target_pm_id not in ("pm.tier3_throttle_50", "pm.tier3_normal_100", "pm.advanced", "pm.basic"):
                    _reject(cmd, "INVALID_PM_ID")
                    continue
                if st.m43_farm and cmd.target_pm_id in ("pm.advanced", "pm.basic") and _farm.is_intensive(st, fid):
                    _reject(cmd, "M43C_PILOT_PM_ACTIVE")  # never stack on (or undo) the pilot's recorded recipe
                    continue
                if cmd.target_pm_id == "pm.advanced" and (st.m2_space_enabled or st.m3_space_race_enabled):
                    if st.country_tech_owned[cid, 1] == 0:
                        _reject(cmd, "TECH_LOCKED_PM")
                        continue
                pm_perm = PERM_PRODUCTION_TARGETS if cmd.target_pm_id.startswith("pm.tier3_") else PERM_PRIVATE_PRODUCTION_METHOD
                if _refused(cmd, building_action(st, cid, fid, pm_perm)):
                    continue

                if cmd.target_pm_id == "pm.tier3_throttle_50":
                    st.bldg_throttle[fid] = np.float32(0.5)
                elif cmd.target_pm_id == "pm.tier3_normal_100":
                    st.bldg_throttle[fid] = np.float32(1.0)
                elif cmd.target_pm_id == "pm.advanced" and st.bldg_active_pms[fid, 0] == 0:
                    st.bldg_active_pms[fid, 0] = 1
                    st.bldg_out_qty_per_lvl[fid, :] *= 1.35
                    st.bldg_in_qty_per_lvl[fid, :] *= 1.60
                    st.bldg_pm_last_changed_week[fid] = st.current_week
                elif cmd.target_pm_id == "pm.basic" and st.bldg_active_pms[fid, 0] == 1:
                    st.bldg_active_pms[fid, 0] = 0
                    st.bldg_out_qty_per_lvl[fid, :] /= 1.35
                    st.bldg_in_qty_per_lvl[fid, :] /= 1.60
                    st.bldg_pm_last_changed_week[fid] = st.current_week
                applied.append(cmd)

            elif isinstance(cmd, OpenTradeRouteCommand):
                src_m = int(cmd.source_market)
                dst_m = int(cmd.target_market)
                gid = int(cmd.good_id)
                n_mkts = int(st.market_id.shape[0])
                if not (0 <= src_m < n_mkts and 0 <= dst_m < n_mkts) or src_m == dst_m or not (0 <= gid < MARKET_GOOD_COUNT):
                    _reject(cmd, "INVALID_TRADE_ROUTE_PARAMS")
                    continue
                if int(st.market_owner_country_id[src_m]) != cid and int(st.market_owner_country_id[dst_m]) != cid:
                    _reject(cmd, "UNAUTHORIZED_TRADE_MARKET")
                    continue
                if _refused(cmd, decide(st, cid, PERM_IMPORT_EXPORT)):
                    continue
                if cmd.is_emergency:
                    st.country_emergency_supply_flag[cid] = 1
                dup = False
                free_slot = -1
                for tr in range(st.route_active.shape[0]):
                    if st.route_active[tr] == 1:
                        if (
                            int(st.route_exporter_market[tr]) == src_m
                            and int(st.route_importer_market[tr]) == dst_m
                            and int(st.route_good_id[tr]) == gid
                        ):
                            dup = True
                            break
                    elif free_slot == -1:
                        free_slot = tr
                if dup:
                    _reject(cmd, "DUPLICATE_TRADE_ROUTE")
                    continue
                if free_slot < 0:
                    _reject(cmd, "NO_FREE_ROUTE_SLOT")
                    continue

                path_info = find_market_connecting_path(st, src_m, dst_m)
                if path_info is None:
                    _reject(cmd, "NO_LOGISTICS_PATH")
                    continue
                orig_r, dest_r, hop_edges = path_info
                hlen = min(MAX_ROUTE_HOPS, len(hop_edges))
                st.route_active[free_slot] = 1
                st.route_exporter_market[free_slot] = src_m
                st.route_importer_market[free_slot] = dst_m
                st.route_edge_id[free_slot] = hop_edges[0]
                st.route_origin_region[free_slot] = orig_r
                st.route_dest_region[free_slot] = dest_r
                st.route_hop_count[free_slot] = np.int8(hlen)
                st.route_hop_edges[free_slot, :] = -1
                for hk in range(hlen):
                    st.route_hop_edges[free_slot, hk] = np.int32(hop_edges[hk])
                st.route_good_id[free_slot] = np.int16(gid)
                st.route_volume[free_slot] = 20.0 if cmd.is_emergency else 8.0
                st.route_deficit_streak[free_slot] = 0
                applied.append(cmd)

            elif isinstance(cmd, CloseTradeRouteCommand):
                rid = int(cmd.route_id)
                if not (0 <= rid < st.route_active.shape[0] and st.route_active[rid] == 1):
                    _reject(cmd, "INVALID_ROUTE_ID")
                    continue
                exp_m = int(st.route_exporter_market[rid])
                imp_m = int(st.route_importer_market[rid])
                if int(st.market_owner_country_id[exp_m]) != cid and int(st.market_owner_country_id[imp_m]) != cid:
                    _reject(cmd, "UNAUTHORIZED_TRADE_ROUTE")
                    continue
                if _refused(cmd, decide(st, cid, PERM_IMPORT_EXPORT)):
                    continue
                st.route_active[rid] = 0
                st.route_volume[rid] = 0.0
                st.route_deficit_streak[rid] = 0
                st.route_hop_count[rid] = 0
                st.route_hop_edges[rid, :] = -1
                applied.append(cmd)

            elif isinstance(cmd, SetTaxRateCommand):
                st.country_tax_level[cid] = np.int8(max(1, min(5, int(cmd.new_tax_level))))
                if cmd.pause_construction is not None:
                    st.country_construction_paused[cid] = 1 if cmd.pause_construction else 0
                applied.append(cmd)

            elif isinstance(cmd, StartLawCommand):
                # ETS-M5C-APPROVED-ERA-COMMAND-GATE-R1: the same validator as the screen list, the AI, the weekly
                # enactment step and loading a save (a hidden option is not the guarantee); a refusal changes nothing
                from game.politics.law_gate import start_block

                gate = start_block(st, cid, cmd.law_id)
                if gate is not None:
                    _reject(cmd, gate)
                    continue
                if st.pol21:
                    # R01 (11.8.6): while M4-2.1C is on, the 23 priority slots change only through bills; the old
                    # immediate path (and its progress carry-over) is closed for every country, player or AI.
                    from game.politics.bills import legacy_command_block

                    blk = legacy_command_block(st, cmd.law_id)
                    if blk is not None:
                        _reject(cmd, blk)
                        continue
                if st.m2_politics_enabled or st.m3_politics_enabled:
                    if start_law_enactment(st, cid, cmd.law_id):
                        applied.append(cmd)
                elif cmd.law_id in law_map:
                    lid_num, slot, val = law_map[cmd.law_id]
                    st.country_enacting_law_id[cid] = np.int16(lid_num)
                    st.country_laws[cid, slot] = np.int16(val)
                    applied.append(cmd)

            elif isinstance(cmd, (ProposeBillCommand, WithdrawBillCommand)):
                # M4-2.1C (experimental): only the player's own country; the same codes the UI and AI see
                from game.politics import bills as _bills

                is_player = cid == int(self.player_country_id)
                if isinstance(cmd, ProposeBillCommand):
                    code, why, bid = _bills.propose(st, cid, cmd.law_id, is_player)
                else:
                    code, why = _bills.withdraw(st, cid, int(cmd.bill_id), is_player)
                    bid = int(cmd.bill_id)
                if code != _bills.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.append({"type": "BILL_PROPOSED" if isinstance(cmd, ProposeBillCommand)
                                              else "BILL_WITHDRAWN", "country_id": cid, "bill_id": bid})
                applied.append(cmd)

            elif isinstance(cmd, RespondMovementCommand):
                # ETS-M44-CIVIL-TRANSITION (OFF: refused with CIVIL_OFF and nothing changes). Any government, player
                # or AI, answers its own movements through the same rule the UI and the AI read.
                from game.politics import civil_transition as _civil

                code, evs = _civil.respond(st, cid, int(cmd.movement_id), str(cmd.response),
                                           list(cmd.categories) if cmd.categories else None)
                if code != _civil.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, (ProposeTreatyCommand, TreatyActionCommand)):
                # ETS-M44-A (isolated test setting, OFF: refused with M44A_OFF and nothing changes). One rule for
                # every country, player or AI: game.diplomacy.treaties.action_block, the codes the UI and AI see.
                if isinstance(cmd, ProposeTreatyCommand):
                    code, evs = _treaties.apply(st, cid, "propose", partner=int(cmd.partner_country_id),
                                                clause=str(cmd.clause_id), entry_delay=cmd.entry_delay_weeks,
                                                duration=cmd.duration_weeks)
                else:
                    code, evs = _treaties.apply(st, cid, str(cmd.action), int(cmd.treaty_id))
                if code != _treaties.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, ProposePeaceAgreementCommand):
                # ETS-M44 peace agreement, civil implementation (same isolated setting; OFF: M44A_OFF). The terms
                # are checked first, then the one treaty rule; a refusal changes nothing.
                rep = grant = admin = None
                if cmd.reparation_payer_id >= 0:
                    rep = _peace.Reparation(int(cmd.reparation_payer_id), float(cmd.reparation_amount),
                                            int(cmd.reparation_count), int(cmd.reparation_first_offset),
                                            int(cmd.reparation_interval_weeks))
                if cmd.grant_funder_id >= 0:
                    grant = _peace.Reconstruction(int(cmd.grant_funder_id), tuple(int(r) for r in cmd.grant_region_ids),
                                                  float(cmd.grant_weekly), int(cmd.grant_weeks))
                if cmd.admin_country_id >= 0:
                    admin = _peace.CivilAdmin(int(cmd.admin_country_id), tuple(int(r) for r in cmd.admin_region_ids))
                code, evs = _peace.propose(st, cid, int(cmd.partner_country_id), int(cmd.entry_delay_weeks),
                                           int(cmd.duration_weeks), rep, grant, admin)
                if code != _treaties.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, (ProposeCustomsUnionCommand, CustomsUnionActionCommand)):
                # ETS-M44 customs union (same isolated setting; OFF: M44A_OFF, nothing changes). One rule for every
                # country, player or AI: game.diplomacy.customs_union.action_block, the codes the UI and AI see.
                if isinstance(cmd, ProposeCustomsUnionCommand):
                    code, evs = _customs.apply(st, cid, "cu_propose", invitees=tuple(cmd.invitee_country_ids),
                                               cet_rate=cmd.cet_rate, excluded_goods=tuple(cmd.excluded_goods),
                                               excluded_regions=tuple(cmd.excluded_region_uids),
                                               entry_delay=cmd.entry_delay_weeks, duration=cmd.duration_weeks)
                else:
                    code, evs = _customs.apply(st, cid, str(cmd.action), int(cmd.union_id))
                if code != _treaties.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, (PlaceReliefOrderCommand, CancelReliefOrderCommand)):
                # ETS-M45-CIVIL-SLICE (isolated 1836 test setting, OFF: refused with M45_OFF, nothing changes). The
                # player's own orders only; one rule (game.economy.relief_pilot.place_block / cancel_block) that the
                # UI also shows. A refusal changes nothing.
                if isinstance(cmd, PlaceReliefOrderCommand):
                    code, evs = _relief.place(st, cid, self.player_country_id, int(cmd.region_id), float(cmd.qty),
                                              float(cmd.capacity))
                else:
                    code, evs = _relief.cancel(st, cid, self.player_country_id, int(cmd.order_id))
                if code != _relief.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, AckJournalCommand):
                # ETS-M5A-CIVIL-JOURNAL-R1 (isolated 1957 test setting, OFF: refused with M5A_OFF, nothing changes). The
                # player's "확인" of its own journal entry; only the entry's record changes (no money, goods, effect).
                code, evs = _journal.ack(st, cid, self.player_country_id, str(cmd.entry_id))
                if code != _journal.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, SettlementCommand):
                # ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1 (2035 Shackleton test start only; OFF: refused with M5B_OFF,
                # nothing changes). The base owner's passenger orders; one rule (game.space.settlement) the screen shows.
                code, evs = _settle.apply_command(st, cid, self.player_country_id, cmd)
                if code != _settle.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, DeliveryContractCommand):
                # ETS-M5C-D04-SETTLEMENT-A (OFF: refused with M5C_OFF, nothing changes). One rule, which the screen shows.
                if _refused(cmd, decide(st, cid, PERM_PUBLIC_INVESTMENT)):
                    continue
                code, evs = _delivery.apply_command(st, cid, cmd)
                if code != _delivery.OK:
                    _reject(cmd, code)
                    continue
                self.last_week_events.extend(evs)
                applied.append(cmd)

            elif isinstance(cmd, SelectTechCommand):
                # D01: the canonical research rule (prerequisites, era, ownership) from game/space/tech.py.
                # A refused order leaves the current research and all progress untouched.
                if st.m43_farm and cmd.tech_id == _farm.PILOT_TECH.tech_id:
                    # ETS-M43-C pilot tech (OFF: an unknown id, refused below as before)
                    block = _farm.select_research(st, cid, self.player_country_id)
                    if block is not None:
                        _reject(cmd, block)
                    else:
                        applied.append(cmd)
                    continue
                tid, block = select_tech_block(st, cid, cmd.tech_id)
                if block is not None:
                    _reject(cmd, block)
                else:
                    st.country_active_tech_id[cid] = np.int16(tid)
                    if st.m43_farm:
                        _farm.on_runtime_tech_selected(st, cid)
                    applied.append(cmd)

            elif isinstance(cmd, LaunchMissionCommand):
                if st.m2_space_enabled or st.m3_space_race_enabled:
                    if start_mission(st, cmd, host_credits) is not None:
                        applied.append(cmd)
                elif st.country_launchpad_free_slots[cid] > 0:
                    st.country_launchpad_free_slots[cid] -= 1
                    st.country_missions_launched[cid] += 1
                    applied.append(cmd)

            elif isinstance(cmd, NegotiateLeaseCommand):
                if cmd.action.upper() in ("SIGN", "PROPOSE"):
                    entry = sign_lease_treaty(st, cid, int(cmd.host_country_id), int(cmd.host_region_id), float(cmd.weekly_fee))
                    if entry is not None:
                        self.last_week_events.append({"type": "LEASE_SIGNED", **entry})
                        applied.append(cmd)
                    else:
                        _reject(cmd, "LEASE_CONSENT_DENIED")
                elif cmd.action.upper() == "CANCEL":
                    if cancel_lease_treaty(st, cid, int(cmd.host_region_id)):
                        applied.append(cmd)
                    else:
                        _reject(cmd, "LEASE_CANCEL_INVALID")

            elif isinstance(cmd, ResolveIndependenceCommand):
                res = resolve_independence_crisis(st, cmd)
                if res is not None:
                    self._append_event(res)
                    applied.append(cmd)
                else:
                    _reject(cmd, "INVALID_INDEPENDENCE_RESOLUTION")

            elif isinstance(cmd, ReleaseRegionCommand):
                res = release_region_as_subject(st, cmd)
                if res is not None:
                    self._append_event(res)
                    applied.append(cmd)
                else:
                    _reject(cmd, "INVALID_REGION_RELEASE")

            elif isinstance(cmd, SplitRegionCommand):
                # region_edit imports game.core.constants, which initializes this package.
                from game.geo.region_edit import apply_split

                verdict, new_r = apply_split(st, cmd, self.player_country_id)
                if verdict.ok:
                    r_old = _region_index_of_uid(st, int(cmd.region_uid))
                    self.last_week_events.append({
                        "type": "REGION_SPLIT", "country_id": cid, "region_uid": int(cmd.region_uid),
                        "region_id": r_old, "new_region_uid": int(st.region_uid[new_r]), "new_region_id": int(new_r),
                        "new_region_name": str(st.region_display_names[new_r]),
                        "region_name": str(st.region_display_names[r_old]),
                        "provinces_moved": len({int(u) for u in cmd.province_uids}),
                    })
                    applied.append(cmd)
                else:
                    self.last_region_edit_verdicts.append((cmd, verdict))
                    _reject(cmd, f"REGION_EDIT_{verdict.code}")

            elif isinstance(cmd, RenameRegionCommand):
                from game.geo.region_edit import apply_rename

                verdict = apply_rename(st, cmd, self.player_country_id)
                if verdict.ok:
                    r_idx = _region_index_of_uid(st, int(cmd.region_uid))
                    self.last_week_events.append({
                        "type": "REGION_RENAMED", "country_id": cid, "region_uid": int(cmd.region_uid),
                        "region_id": r_idx, "new_name": str(st.region_display_names[r_idx]),
                    })
                    applied.append(cmd)
                else:
                    self.last_region_edit_verdicts.append((cmd, verdict))
                    _reject(cmd, f"REGION_EDIT_{verdict.code}")

        # Leased launch-site stock payments reach the host only after every command of the week
        for host_cid, amount in host_credits:
            st.country_treasury[host_cid] += amount
        if applied:
            self.executed_commands_history.append((int(st.current_week), applied))
        # keep notes only for commands that were actually applied (a later check may still refuse one)
        applied_ids = {id(c) for c in applied}
        self.last_command_permission_notes = [n for n in self.last_command_permission_notes if id(n[0]) in applied_ids]
        return applied

    def _construction_sector_indices(self) -> list[int]:
        """Ascending building indices whose canonical key is building.construction_sector (M4-0 cache).

        Derived from st.bldg_idx_to_key; recomputed whenever that list differs from the cached copy
        (new building, load, independence), checked with one C-level list comparison per call.
        """
        keys = self.state.bldg_idx_to_key
        cache = getattr(self, "_cs_cache", None)
        if cache is None or cache[0] is not keys or cache[1] != keys:
            idx = [
                b for b in range(len(keys))
                if canonical_building_key(str(keys[b])) == "building.construction_sector"
            ]
            self._cs_cache = (keys, list(keys), idx)
            return idx
        return cache[2]

    def _update_country_construction_capacity(self) -> None:
        """Couple country_construction_capacity dynamically to operating construction_sector facilities (P1-01)."""
        st = self.state
        n_bldgs = int(st.bldg_id.shape[0])
        cs_indices = [b for b in self._construction_sector_indices() if b < n_bldgs]
        if not cs_indices:
            return

        st.country_construction_capacity[:] = _construction_capacity_kernel(
            np.asarray(cs_indices, dtype=np.int64),
            int(st.country_id.shape[0]),
            st.bldg_is_bankrupt,
            st.bldg_level,
            st.bldg_region_id,
            st.region_owner_country_id,
            st.bldg_employment_ratio,
            st.bldg_efficiency,
            st.bldg_min_input_ratio,
            st.bldg_throttle,
        )

    def _countries_with_sourceless_projects(self, known: dict[int, bool], moving: list[int]) -> set[int]:
        """Countries with a queued project that lacks a material existing nowhere in the game: no building makes it, no
        store holds it, none is on its way (the rule new orders are refused by, so only older saves have such projects).

        Only there is capacity passed on. Every other queue, a shortage that ends by itself included, stays as it was."""
        return {int(q["country_id"]) for q in self.state.construction_queue
                if self._sourceless_material(q, known, moving) is not None}

    def _sourceless_material(self, item: dict, known: dict[int, bool], moving: list[int]) -> int | None:
        """First material this project still has to buy that exists nowhere, or None. ``known``: answers of this week."""
        st = self.state
        held = item.get("materials_buffered", {})
        for gid_s, mq in sorted(item.get("materials_remaining", {}).items(), key=lambda x: int(x[0])):
            gid = int(gid_s)
            if float(mq) - float(held.get(gid_s, 0.0)) <= 1e-9:
                continue
            if gid not in known:
                known[gid] = good_has_source(gid, st.bldg_out_good_ids, st.region_stockpile, moving)
            if not known[gid]:
                return gid
        return None

    def _prepare_construction_orders(
        self,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict[int, tuple[int, float, float]]]:
        """Pack active construction projects' general-good demands into Stage 4 clearing buffers (P0-06)."""
        st = self.state
        if not st.construction_queue:
            return (
                np.zeros(0, dtype=np.int32),
                np.full((0, 4), -1, dtype=np.int16),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros(0, dtype=np.float64),
                {},
            )

        ordered_items = sorted(
            st.construction_queue,
            key=lambda q: (int(q["country_id"]), int(q.get("priority_slot", 1)), int(q.get("queue_id", 0))),
        )
        rem_cap_by_country = {
            c: float(st.country_construction_capacity[c])
            for c in range(int(st.country_id.shape[0]))
        }

        cproj_market_l: list[int] = []
        cproj_good_ids_l: list[list[int]] = []
        cproj_order_qty_l: list[list[float]] = []
        cproj_escrow_l: list[float] = []
        prep_meta: dict[int, tuple[int, float, float]] = {}
        moving = st.escrow_good_id[(st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_qty > 0.0)].tolist()
        known: dict[int, bool] = {}  # good -> does it exist anywhere (asked once a week)
        passing = self._passing_countries = self._countries_with_sourceless_projects(known, moving)
        wished_cap = dict(rem_cap_by_country)  # what is left if every project ahead got all the points it wishes for

        for item in ordered_items:
            cid = int(item["country_id"])
            if not (0 <= cid < st.country_id.shape[0]):
                continue
            r = int(item["region_id"])
            target_b = int(item["building_id"])
            if st.bldg_is_bankrupt[target_b] != 0:
                continue
            if st.country_construction_paused[cid] == 1 and int(item.get("priority_slot", 1)) > 0:
                continue
            cap_avail = rem_cap_by_country.get(cid, 0.0)
            req_pts = float(item["required_points"])
            pts_done = float(item["points_done"])
            rem_pts = max(0.0, req_pts - pts_done)
            if rem_pts <= 1e-6:
                continue
            if cap_avail <= 0.0:
                if cid in passing:
                    item["stalled_reason"] = STALL_WAITING_CAPACITY
                continue

            desired_pts = min(cap_avail, rem_pts)
            frac = min(1.0, desired_pts / rem_pts)
            idle = False
            if cid in passing:
                # A project that cannot make a point this week (a material that exists nowhere, or no deposit money left)
                # sets no capacity aside: it passes to the projects behind, as stage 6 does with the points really made.
                # Stage 6 still serves this one first, so the country's capacity is never spent twice.
                gone = self._sourceless_material(item, known, moving)
                idle = gone is not None or float(item.get("escrow_cash", 0.0)) <= 1e-9
                had_turn = wished_cap[cid] > 0.0
                wished_cap[cid] = max(0.0, wished_cap[cid] - rem_pts)
                if gone is not None and not had_turn:
                    # It never had a turn to buy: the capacity passed on is for the projects that can be built, not for
                    # piling up the other materials of one that cannot.
                    item["stalled_reason"] = f"MISSING_{GOOD_CODE_BY_ID[gone]}"
                    continue
            if not idle:
                rem_cap_by_country[cid] = max(0.0, cap_avail - desired_pts)

            mats_rem: dict[str, float] = item.get("materials_remaining", {})
            mats_buf: dict[str, float] = item.setdefault("materials_buffered", {})
            gids = [-1, -1, -1, -1]
            oqtys = [0.0, 0.0, 0.0, 0.0]
            slot = 0
            for gid_s in sorted(mats_rem.keys(), key=lambda x: int(x)):
                mq = float(mats_rem[gid_s])
                if mq <= 1e-9:
                    continue
                gid = int(gid_s)
                if 0 <= gid < GENERAL_GOOD_END and slot < 4:
                    need = max(0.0, mq * frac - float(mats_buf.get(gid_s, 0.0)))
                    if need > 1e-9:
                        gids[slot] = gid
                        oqtys[slot] = need
                        slot += 1

            qid = int(item.get("queue_id", 0))
            if slot > 0:
                row_idx = len(cproj_market_l)
                cproj_market_l.append(int(st.region_market_id[r]))
                cproj_good_ids_l.append(gids)
                cproj_order_qty_l.append(oqtys)
                cproj_escrow_l.append(float(item.get("escrow_cash", 0.0)))
                prep_meta[qid] = (row_idx, desired_pts, rem_pts)
            else:
                prep_meta[qid] = (-1, desired_pts, rem_pts)

        n_cproj = len(cproj_market_l)
        if n_cproj == 0:
            return (
                np.zeros(0, dtype=np.int32),
                np.full((0, 4), -1, dtype=np.int16),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros(0, dtype=np.float64),
                prep_meta,
            )

        return (
            np.asarray(cproj_market_l, dtype=np.int32),
            np.asarray(cproj_good_ids_l, dtype=np.int16),
            np.asarray(cproj_order_qty_l, dtype=np.float64),
            np.zeros((n_cproj, 4), dtype=np.float64),
            np.asarray(cproj_escrow_l, dtype=np.float64),
            prep_meta,
        )

    def _credit_construction_service_fee(self, cid: int, fee: float) -> None:
        """Pay proportional construction service fee to country's construction_sector or treasury fallback."""
        if fee <= 0.0:
            return
        st = self.state
        n_bldgs = int(st.bldg_id.shape[0])
        total_w = 0.0
        weights: list[tuple[int, float]] = []
        # M4-0: cached ascending construction_sector list, narrowed to this country's regions with one
        # vectorised owner lookup; the remaining checks and the float math are unchanged.
        cs_arr = np.asarray(self._construction_sector_indices(), dtype=np.int64)
        cs_arr = cs_arr[cs_arr < n_bldgs]
        if cs_arr.size:
            cs_reg = st.bldg_region_id[cs_arr].astype(np.int64)
            ok = (cs_reg >= 0) & (cs_reg < st.region_id.shape[0])
            cs_arr = cs_arr[ok]
            cs_arr = cs_arr[st.region_owner_country_id[cs_reg[ok]] == cid]
        for b_np in cs_arr:
            b = int(b_np)
            if st.bldg_is_bankrupt[b] != 0 or st.bldg_level[b] <= 0:
                continue
            br = int(st.bldg_region_id[b])
            if 0 <= br < st.region_id.shape[0] and int(st.region_owner_country_id[br]) == cid:
                w = (
                    float(st.bldg_level[b])
                    * float(st.bldg_employment_ratio[b])
                    * float(st.bldg_efficiency[b])
                    * float(st.bldg_throttle[b])
                )
                if w > 0.0:
                    total_w += w
                    weights.append((b, w))
        if total_w > 0.0:
            for b, w in weights:
                st.bldg_revenue[b] += fee * (w / total_w)
        else:
            st.country_treasury[cid] += fee

    def _refund_construction_escrow(self, cid: int, item: dict, amount: float) -> None:
        """Refund unused construction escrow proportionally back to original funding sources."""
        if amount <= 0.0:
            return
        st = self.state
        if not (0 <= cid < st.country_id.shape[0]):
            return
        ft = max(0.0, float(item.get("funded_treasury", 0.0)))
        fi = max(0.0, float(item.get("funded_investment_pool", 0.0)))
        tot = ft + fi
        if tot > 1e-9 and fi > 0.0:
            inv_ret = amount * (fi / tot)
            treas_ret = amount - inv_ret
            st.country_investment_pool[cid] += inv_ret
            st.country_treasury[cid] += treas_ret
        else:
            st.country_treasury[cid] += amount

    def cancel_construction_project(self, queue_id: int) -> bool:
        """Cancel an active construction project and refund remaining escrow proportionally to funding sources."""
        st = self.state
        for idx, item in enumerate(st.construction_queue):
            if int(item.get("queue_id", -1)) == int(queue_id):
                cid = int(item.get("country_id", -1))
                rem = max(0.0, float(item.get("escrow_cash", 0.0)))
                self._refund_construction_escrow(cid, item, rem)
                item["escrow_cash"] = 0.0
                st.construction_queue.pop(idx)
                return True
        return False

    def _pay_strategic_material_suppliers(self, region_id: int, gid: int, amount: float) -> None:
        """Credit strategic construction material purchase price from construction escrow to suppliers."""
        if amount <= 0.0:
            return
        st = self.state
        prod_cap_r = 0.0
        contribs: list[tuple[int, float]] = []
        # M4-0: only this region's buildings, ascending (read from the live array, never stale)
        for b_np in np.flatnonzero(st.bldg_region_id == region_id):
            b = int(b_np)
            if st.bldg_is_bankrupt[b] != 0 or int(st.bldg_region_id[b]) != region_id:
                continue
            b_cap = 0.0
            for slot in range(4):
                if int(st.bldg_out_good_ids[b, slot]) == gid:
                    b_cap += (
                        float(st.bldg_out_qty_per_lvl[b, slot])
                        * float(st.bldg_level[b])
                        * float(st.bldg_employment_ratio[b])
                        * float(st.bldg_efficiency[b])
                    )
            if b_cap > 0.0:
                prod_cap_r += b_cap
                contribs.append((b, b_cap))
        if prod_cap_r > 0.0:
            for b, b_cap in contribs:
                st.bldg_revenue[b] += amount * (b_cap / prod_cap_r)
        else:
            r_owner = int(st.region_owner_country_id[region_id])
            st.country_treasury[r_owner] += amount

    def _advance_construction_queue(
        self,
        cproj_good_ids: np.ndarray | None = None,
        cproj_alloc_qty: np.ndarray | None = None,
        cproj_escrow_cash: np.ndarray | None = None,
        prep_meta: dict[int, tuple[int, float, float]] | None = None,
    ) -> None:
        """Advance construction projects deterministically using real Stage 4 allocations, capacity & stockpiles."""
        st = self.state
        if not st.construction_queue:
            return

        n_markets = int(st.market_id.shape[0])
        ordered_items = sorted(
            st.construction_queue,
            key=lambda q: (int(q["country_id"]), int(q.get("priority_slot", 1)), int(q.get("queue_id", 0))),
        )
        rem_cap_by_country = {
            c: float(st.country_construction_capacity[c])
            for c in range(int(st.country_id.shape[0]))
        }

        # Apply Stage 4 general-good purchases into each project's delivered buffer
        if prep_meta and cproj_good_ids is not None and cproj_alloc_qty is not None and cproj_escrow_cash is not None:
            for item in ordered_items:
                qid = int(item.get("queue_id", 0))
                if qid not in prep_meta:
                    continue
                row_idx, _, _ = prep_meta[qid]
                if row_idx < 0:
                    continue
                item["escrow_cash"] = float(cproj_escrow_cash[row_idx])
                mats_buf: dict[str, float] = item.setdefault("materials_buffered", {})
                for slot in range(4):
                    gid = int(cproj_good_ids[row_idx, slot])
                    alloc = float(cproj_alloc_qty[row_idx, slot])
                    if 0 <= gid < GENERAL_GOOD_END and alloc > 0.0:
                        gid_s = str(gid)
                        mats_buf[gid_s] = float(mats_buf.get(gid_s, 0.0)) + alloc

        remaining_queue: list[dict] = []
        for item in ordered_items:
            cid = int(item["country_id"])
            if not (0 <= cid < st.country_id.shape[0]):
                continue
            r = int(item["region_id"])
            target_b = int(item["building_id"])
            if st.bldg_is_bankrupt[target_b] != 0 or int(st.region_owner_country_id[r]) != cid:
                # Refund unspent escrow cash proportionally to funding sources on bankrupt/ownership cancellation (BUG-05)
                self._refund_construction_escrow(cid, item, max(0.0, float(item.get("escrow_cash", 0.0))))
                item["escrow_cash"] = 0.0
                continue

            if st.country_construction_paused[cid] == 1 and int(item.get("priority_slot", 1)) > 0:
                item["stalled_reason"] = "PAUSED"
                remaining_queue.append(item)
                continue

            req_pts = float(item["required_points"])
            pts_done = float(item["points_done"])
            rem_pts = max(0.0, req_pts - pts_done)

            if rem_pts <= 1e-6:
                item["stalled_reason"] = ""
                item["weeks_elapsed"] = int(item["weeks_elapsed"]) + 1
            else:
                cap_avail = rem_cap_by_country.get(cid, 0.0)
                if cap_avail <= 0.0:
                    if cid in self._passing_countries and prep_meta and int(item.get("queue_id", 0)) in prep_meta:
                        item["stalled_reason"] = STALL_WAITING_CAPACITY  # ordered, but the projects ahead used it all
                    remaining_queue.append(item)
                    continue

                qid = int(item.get("queue_id", 0))
                desired_pts = min(cap_avail, rem_pts)
                if prep_meta and qid in prep_meta:
                    desired_pts = min(desired_pts, float(prep_meta[qid][1]))
                if desired_pts <= 1e-9:
                    remaining_queue.append(item)
                    continue

                mats_rem: dict[str, float] = item.get("materials_remaining", {})
                mats_buf = item.setdefault("materials_buffered", {})
                frac = min(1.0, desired_pts / rem_pts)
                avail_ratio = 1.0
                missing_reason = ""
                mkt = int(st.region_market_id[r])
                strat_cost_desired = 0.0

                for gid_s in sorted(mats_rem.keys(), key=lambda x: int(x)):
                    mq = float(mats_rem[gid_s])
                    if mq <= 1e-9:
                        continue
                    gid = int(gid_s)
                    need = mq * frac
                    if need <= 1e-9:
                        continue
                    if STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END:
                        sp_idx = gid - STOCKPILE_OFFSET
                        avail = float(st.region_stockpile[r, sp_idx])
                        if avail <= 1e-9:
                            avail_ratio = 0.0
                            missing_reason = f"MISSING_{GOOD_CODE_BY_ID[gid]}"
                            break
                        avail_ratio = min(avail_ratio, avail / need)
                        p_unit = float(st.market_current_price[mkt, gid]) if 0 <= mkt < n_markets else 10.0
                        strat_cost_desired += need * max(0.0, p_unit)
                    elif 0 <= gid < GENERAL_GOOD_END:
                        avail = float(mats_buf.get(gid_s, 0.0))
                        if avail <= 1e-9:
                            avail_ratio = 0.0
                            missing_reason = f"MISSING_{GOOD_CODE_BY_ID[gid]}"
                            break
                        avail_ratio = min(avail_ratio, avail / need)

                init_cash = float(item.get("init_cash_cost", 0.0))
                if init_cash <= 0.0 and "init_cash_cost" not in item:
                    spec = get_construction_spec(str(item.get("canonical_key", item.get("module_key", ""))))
                    init_cash = float(spec.cash_cost) if spec is not None else float(item.get("escrow_cash", 0.0))
                svc_desired = max(0.0, 0.25 * init_cash * (desired_pts / max(1e-9, req_pts)))

                # Validate joint affordability across ALL strategic materials + service fee BEFORE advancing (BUG-04)
                escrow_avail = max(0.0, float(item.get("escrow_cash", 0.0)))
                total_cash_needed = strat_cost_desired + svc_desired
                if avail_ratio > 0.0 and total_cash_needed > escrow_avail + 1e-9:
                    if escrow_avail <= 1e-9:
                        avail_ratio = 0.0
                        missing_reason = "INSUFFICIENT_ESCROW"
                    else:
                        cash_ratio = escrow_avail / total_cash_needed
                        if cash_ratio < avail_ratio:
                            avail_ratio = cash_ratio
                            missing_reason = "INSUFFICIENT_ESCROW"

                actual_pts = desired_pts * avail_ratio
                if actual_pts <= 1e-9:
                    # Where capacity is passed on, one that had no turn keeps the reason the order stage gave it
                    if cid not in self._passing_countries or not prep_meta or qid in prep_meta:
                        item["stalled_reason"] = missing_reason or "NO_MATERIALS"
                    remaining_queue.append(item)
                    continue

                # Consume actually delivered general materials & affordable region strategic stockpiles
                item["stalled_reason"] = "" if avail_ratio >= 0.9999 else missing_reason
                use_frac = min(1.0, actual_pts / rem_pts)
                for gid_s in sorted(list(mats_rem.keys()), key=lambda x: int(x)):
                    mq = float(mats_rem[gid_s])
                    if mq <= 1e-9:
                        mats_rem[gid_s] = 0.0
                        continue
                    used = min(mq, mq * use_frac)
                    gid = int(gid_s)
                    if STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END:
                        sp_idx = gid - STOCKPILE_OFFSET
                        used = min(used, float(st.region_stockpile[r, sp_idx]))
                        p_unit = float(st.market_current_price[mkt, gid]) if 0 <= mkt < n_markets else 10.0
                        rem_escrow = max(0.0, float(item.get("escrow_cash", 0.0)))
                        if p_unit > 1e-9:
                            used = min(used, rem_escrow / p_unit)
                        st.region_stockpile[r, sp_idx] -= used
                        st.tick_goods_consumed[gid] += used
                        pay = min(rem_escrow, used * max(0.0, p_unit))
                        if pay > 0.0:
                            item["escrow_cash"] = rem_escrow - pay
                            self._pay_strategic_material_suppliers(r, gid, pay)
                    elif 0 <= gid < GENERAL_GOOD_END:
                        buf_amt = float(mats_buf.get(gid_s, 0.0))
                        used = min(used, buf_amt)
                        mats_buf[gid_s] = max(0.0, buf_amt - used)
                    mats_rem[gid_s] = max(0.0, mq - used)

                svc_fee = min(
                    max(0.0, float(item.get("escrow_cash", 0.0))),
                    0.25 * init_cash * (actual_pts / max(1e-9, req_pts)),
                )
                if svc_fee > 0.0:
                    item["escrow_cash"] = max(0.0, float(item.get("escrow_cash", 0.0)) - svc_fee)
                    self._credit_construction_service_fee(cid, svc_fee)

                rem_cap_by_country[cid] = max(0.0, cap_avail - actual_pts)
                item["points_done"] = pts_done + actual_pts
                item["weeks_elapsed"] = int(item["weeks_elapsed"]) + 1

            if float(item["points_done"]) + 1e-6 >= req_pts and int(item["weeks_elapsed"]) >= int(item["min_weeks"]):
                old_lvl = int(st.bldg_level[target_b])
                new_lvl = old_lvl + 1
                st.bldg_level[target_b] = new_lvl
                tot_slots = 0
                tot_emp = 0
                # ETS-M5-B r3: only at the 2035 Shackleton lunar base (internal region code and scenario start year,
                # never a display name or array number) does a new building (level 0 -> 1) hire, before this week's
                # payroll, just the region's idle workers of the same profession, as an added level already does
                # everywhere. Everywhere else a new building still opens with its template jobs filled (unchanged).
                b_region = int(st.bldg_region_id[target_b])
                lunar_base = (int(st.start_year) == M5B_LUNAR_BASE_START_YEAR
                              and 0 <= b_region < len(st.region_idx_to_code)
                              and st.region_idx_to_code[b_region] in M5B_LUNAR_BASE_CODES)
                idle_by_prof = (self._idle_workers_by_profession(b_region)
                                if old_lvl > 0 or lunar_base else None)
                for p in range(PROFESSION_COUNT):
                    s_val = int(st.bldg_job_slots[target_b, p])
                    if old_lvl > 0:
                        new_s = (s_val * new_lvl) // old_lvl
                    else:
                        new_s = 20 if p in (4, 6) else (10 if p == 2 else 0)
                    st.bldg_job_slots[target_b, p] = new_s
                    if old_lvl == 0 and lunar_base:
                        hire = min(new_s, int(idle_by_prof[p]))
                        st.bldg_employed_by_prof[target_b, p] = hire
                        idle_by_prof[p] -= hire
                    elif old_lvl == 0:
                        st.bldg_employed_by_prof[target_b, p] = new_s
                    elif idle_by_prof is not None and new_s > s_val and idle_by_prof[p] > 0:
                        # Staff the added level from this region's idle workers of the same profession (a new
                        # building starts fully staffed too). Weekly hiring only draws on unemployed pops, so
                        # an added level otherwise stayed empty and its wage rate rose 2% a week until the
                        # building's profit, and the owner's dividends, were gone.
                        hire = min(new_s - s_val, int(idle_by_prof[p]))
                        st.bldg_employed_by_prof[target_b, p] += hire
                        idle_by_prof[p] -= hire
                    tot_slots += new_s
                    tot_emp += int(st.bldg_employed_by_prof[target_b, p])
                if tot_slots > 0:
                    st.bldg_employment_ratio[target_b] = np.float32(min(1.0, tot_emp / tot_slots))

                # Explicit bounded working-capital grant for new/cash-starved sites; refund remainder to treasury
                escrow_cash = float(item.get("escrow_cash", 0.0))
                init_cash = float(item.get("init_cash_cost", 0.0))
                if init_cash <= 0.0:
                    spec = get_construction_spec(str(item.get("canonical_key", item.get("module_key", ""))))
                    init_cash = float(spec.cash_cost) if spec is not None else escrow_cash
                wc_grant = 0.0
                if old_lvl == 0 or float(st.bldg_cash_reserve[target_b]) < 1000.0:
                    wc_grant = min(escrow_cash, 0.15 * init_cash)
                    st.bldg_cash_reserve[target_b] += wc_grant
                    escrow_cash -= wc_grant
                item["working_capital_grant"] = float(item.get("working_capital_grant", 0.0)) + wc_grant
                if escrow_cash > 0.0:
                    self._refund_construction_escrow(cid, item, escrow_cash)
                item["escrow_cash"] = 0.0

                self.last_week_events.append(
                    {
                        "type": "CONSTRUCTION_COMPLETE",
                        "country_id": cid,
                        "region_id": r,
                        "building_id": target_b,
                        "module_key": item["module_key"],
                        "new_level": new_lvl,
                    }
                )
            else:
                remaining_queue.append(item)

        st.construction_queue = remaining_queue

    def _idle_workers_by_profession(self, region: int) -> np.ndarray:
        """Workers of each profession in region not holding a job (pops minus jobs filled), never negative."""
        st = self.state
        idle = np.zeros(PROFESSION_COUNT, dtype=np.int64)
        in_r = (st.pop_region_id == region) & (st.pop_size > 0)
        prof = st.pop_profession[in_r].astype(np.int64)
        ok = (prof >= 0) & (prof < PROFESSION_COUNT)
        np.add.at(idle, prof[ok], st.pop_size[in_r][ok].astype(np.int64))
        working = (st.bldg_region_id == region) & (st.bldg_level > 0)
        if np.any(working):
            idle -= st.bldg_employed_by_prof[working].astype(np.int64).sum(axis=0)
        idle[PROF_UNEMPLOYED] = 0
        np.maximum(idle, 0, out=idle)
        return idle

    def _update_fiscal_balance_avg(self, ops_delta: np.ndarray) -> None:
        """Exponential average of each country's weekly operating balance (AI fiscal discipline)."""
        st = self.state
        n_c = int(st.country_treasury.shape[0])
        if st.country_fiscal_balance_avg.shape[0] != n_c:
            # Old saves without the array: start from this week's value
            st.country_fiscal_balance_avg = np.array(ops_delta[:n_c], dtype=np.float64)
            return
        if st.current_week <= 0:
            st.country_fiscal_balance_avg[:] = ops_delta[:n_c]
            return
        st.country_fiscal_balance_avg += FISCAL_BALANCE_AVG_ALPHA * (ops_delta[:n_c] - st.country_fiscal_balance_avg)

    def step_week(self) -> None:
        """Execute one full 8-stage weekly tick."""
        self.step_week_with_metrics()

    def step_week_with_metrics(self) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
        """Execute one full 8-stage weekly tick and return (produced, consumed, lost) maps."""
        import time

        t0 = time.perf_counter()
        _now = time.perf_counter
        # Thread-local in Numba: set on whichever thread runs the tick (the GUI uses a worker thread).
        numba.set_num_threads(sim_thread_count())
        marks: list[tuple[str, float]] = []  # M4-0 stage profile: (stage, end time); state is not touched
        st = self.state
        st.tick_goods_produced.fill(0.0)
        st.tick_goods_consumed.fill(0.0)
        st.tick_goods_lost.fill(0.0)
        st.tick_money_minted = 0.0
        st.tick_money_burned = 0.0
        self.last_week_events = []

        treasury_before = st.country_treasury.copy()
        # B2-FIX-02 N01: a pop model 2 state always enters the tick in the canonical layout (rows in UID
        # order), so no result depends on where a row happens to be stored. No-op for the legacy model.
        _layout.canonicalize(st)
        # B2: this week's population movement ledger (actual head-count changes, design 8.3.31); an audit
        # record on the state object, never saved or hashed. Commands (region splits) already move people.
        _moves.begin(st, int(st.current_week))
        self.apply_pending_commands()
        if st.m43_farm:
            # ETS-M43-C owner check after the commands, before stage 3 orders and stage 5 production
            self.last_week_events.extend(_farm.reconcile_owners(st))
        treaty_waiver = treaty_waived = treaty_charged = None
        customs = None
        if st.m44_treaty:
            # ETS-M44-A calendar after this week's treaty commands, before any market: scheduled entry into force
            # and end. The duty waiver of the treaties in force this week goes to stage 4 below.
            self.last_week_events.extend(_treaties.advance_week_start(st))
            treaty_waiver = _treaties.export_waiver_matrix(st)
            treaty_waived = np.zeros(treaty_waiver.shape, dtype=np.float64)
            treaty_charged = np.zeros(treaty_waiver.shape, dtype=np.float64)
            # ETS-M44 peace agreements (only once one has been proposed): this week's civil contracts, once
            self.last_week_events.extend(_peace.advance_week(st))
            # ETS-M44 customs unions (only once one has been proposed): calendar, then this week's union markets
            self.last_week_events.extend(_customs.advance_week_start(st))
            customs = _customs.market_arrays(st)
        relief_pre = None
        if st.m45_relief:
            # ETS-M45 relief pilot: the scheduled disaster and the jurisdiction check, after this week's commands
            self.last_week_events.extend(_relief.week_start(st))
            relief_pre = _relief.pre_arrivals(st)
        if st.m5c_delivery:
            _delivery.week_start(st)  # ETS-M5C-D04-SETTLEMENT-A: reservations (a ceiling; no money moves)
        self._update_country_construction_capacity()
        # Operating balance baseline: after command deposits (construction, missions, laws)
        treasury_ops_start = st.country_treasury.copy()
        marks.append(("commands_capacity", _now()))

        flow = self.arcadia_flow  # ETS-M5B-ARCADIA-R1 (None = OFF: nothing runs)
        if flow is not None:
            flow.before_arrivals(st)
        # Stage 1: Inbound logistics & escrow clearance
        s1_flags = stage1_clear_escrows(st)
        if flow is not None:
            flow.after_arrivals(st)
        if customs is not None:
            # customs composition of the cargo that arrived (or was lost): free-circulation arrivals by market, good
            _customs.take_arrivals(st, s1_flags, customs)
        if relief_pre is not None:
            # ETS-M45: relief cargo the escrow delivered (seller paid once) or lost (buyer refunded) this week
            self.last_week_events.extend(_relief.take_arrivals(st, s1_flags, relief_pre))
        marks.append(("s1_escrow", _now()))

        # Stage 2: 4-tier infrastructure & thermal allocation
        stage2_tiered_infrastructure(st)
        if st.m5b_subsistence:
            _subsistence.harvest(st)  # ETS-M5B-SUBSISTENCE trial (OFF: nothing runs, here and below)
        if flow is not None:
            flow.after_infrastructure(st)
        marks.append(("s2_infrastructure", _now()))

        # Stage 3: Pre-verified building cash reservation + pop 8-basket orders & construction material orders
        stage3_aggregate_orders(st)
        stage3_compute_pop_orders(st)
        (
            cproj_market,
            cproj_good_ids,
            cproj_order_qty,
            cproj_alloc_qty,
            cproj_escrow_cash,
            prep_meta,
        ) = self._prepare_construction_orders()
        if st.m45_relief:
            # ETS-M45: relief cargo is not part of the stricken region's normal inventory position (existing rule)
            self.last_week_events.extend(_relief.after_orders(st))
        marks.append(("s3_orders", _now()))

        # Stage 4: Strictly serial market clearing, strategic reorders & TradeRoutes
        stage4_clear_markets_and_trade(
            st,
            cproj_market,
            cproj_good_ids,
            cproj_order_qty,
            cproj_alloc_qty,
            cproj_escrow_cash,
            export_waiver=treaty_waiver,
            waived_duty_out=treaty_waived,
            charged_duty_out=treaty_charged,
            customs=customs[0] if customs is not None else None,
        )
        if treaty_waived is not None:
            # ETS-M44-A: one source, the cargo that actually departed in this week's settlement. The implementation
            # ledger books the waived duty once per treaty and week; the same week's charged/waived duty by country
            # pair is kept as the measured record the treaty screen and the AI read (never the planned volumes).
            self.last_week_events.extend(_treaties.record_week(st, treaty_charged, treaty_waived))
        if customs is not None:
            self.last_week_events.extend(_customs.record_week(st, customs))
        if st.m45_relief:
            # ETS-M45: after the normal market used its share (essential demand, shared transport capacity), ship the
            # relief order from real surplus over leftover capacity, then give the relief stock to unmet need
            self.last_week_events.extend(_relief.after_market(st))
        if flow is not None:
            flow.after_market(st)
        if st.m5b_subsistence:
            _subsistence.pay_for_grain(st)
        marks.append(("s4_market_trade", _now()))

        # Stage 5: Actual-input-constrained production finalization
        if st.m5c_delivery:
            _delivery.before_production(st)
        if st.m5b_subsistence:
            _subsistence.before_production(st)
        stage5_finalize_production(st)
        if st.m5b_subsistence:
            _subsistence.store_surplus(st)
        if st.m5c_delivery:
            _delivery.after_production(st)
        if flow is not None:
            flow.after_production(st)
        self._update_country_construction_capacity()
        marks.append(("s5_production_capacity", _now()))

        # Stage 6: Life-support O2/H2O draw + unspent reservedCash release
        stage6_life_support_judgment(st)
        stage6_release_reserved_cash(st)
        if st.m5c_delivery:
            # ETS-M5C-D04-SETTLEMENT-A: what the residents just received, by contract, once, before stage 7 closes the books
            self.last_week_events.extend(_delivery.settle(st))

        # Advance queued construction projects using actual Stage 4 allocations, capacity & stockpiles
        treasury_pre_constr = st.country_treasury.copy()
        self._advance_construction_queue(
            cproj_good_ids=cproj_good_ids,
            cproj_alloc_qty=cproj_alloc_qty,
            cproj_escrow_cash=cproj_escrow_cash,
            prep_meta=prep_meta,
        )
        constr_delta = st.country_treasury - treasury_pre_constr
        if st.m5b_subsistence:
            _subsistence.after_stage8(st)  # a facility finished this week was staffed: before anyone is paid
        if flow is not None:
            flow.after_life_support(st)
        marks.append(("s6_life_support_construction", _now()))

        # Stage 7: PnL, wages, taxes, single-owner dividends & 30% investmentPool
        pop_v2 = int(st.pop_model_version) == 2
        if pop_v2:
            _income.begin(st, int(st.current_week))  # B2 income ledger (pop model 2 only)
        stage7_accounting_and_dividends(st)
        if pop_v2:
            # Stage 7c (B2): public payroll of bureaucrats, soldiers, academics and clergy, from the treasury
            stage7_public_payroll(st)
        # Stage 7a: idle pop savings and investment-pool overflow return to the treasury (HANDOFF §2 #17)
        stage7_recirculate_savings(st)
        self._update_fiscal_balance_avg(st.country_treasury - treasury_ops_start - constr_delta)
        # Stage 7b: government transfers keep money circulating back to pops (HANDOFF §2 #1)
        stage7_public_spending(st)
        if pop_v2:
            # B2-FIX-03: the income ledger audits stage 7 only; its end balances are taken here, before stage 8
            # moves people, cash and rows (that span is the movement ledger's)
            _income.close(st)
        marks.append(("s7_accounting", _now()))

        # Stage 8: Pop SoL/wealth/demographics/turmoil + qualification hiring
        if st.m5b_subsistence:
            _subsistence.living_standard(st, stage8_pops_lifecycle)
            _subsistence.after_stage8(st)
        else:
            stage8_pops_lifecycle(st)
        if st.m5b_settlement:
            # ETS-M5B settlement test (ON only): passenger groups land, then take their next leg over capacity this
            # week's market left on that leg (after stage 8, so no row appears or shrinks mid-tick; OFF: nothing runs)
            # R2: first the oxygen/water plant gets the fewest qualified residents it needs (test base only)
            self.last_week_events.extend(_settle.prioritize_life_support(st))
            # R3: then the habitation modules, never at the cost of oxygen/water (test base only)
            self.last_week_events.extend(_settle.prioritize_habitation(st))
            self.last_week_events.extend(_settle.advance_week(st))
        marks.append(("s8_pops", _now()))

        if st.pol21:
            # M4-2.1B (experimental, OFF by default): this tick's movement ledger -> region x profession ideology
            # buckets -> frozen inputs -> 4-week staggered spread -> interest-group aggregates (design 8.3.31
            # order). Runs after the real stage 8; the stage order itself is unchanged.
            from game.politics import pol21 as _pol21

            self.last_week_events.extend(_pol21.step_week(st))
            if "bills" in st.pol21:
                # M4-2.1C bills: deliberation / vote / implementation on this week's interest groups
                from game.politics import bills as _bills

                self.last_week_events.extend(_bills.advance_week(st))
            if "civil" in st.pol21:
                # ETS-M44-CIVIL-TRANSITION: amendments, then movements, on this week's interest groups
                from game.politics import civil_transition as _civil

                self.last_week_events.extend(_civil.advance_week(st))
            marks.append(("pol21", _now()))

        # Update country fiscal tracking & active research progress
        # D01: research that breaks the rule (e.g. restored from an old save) stops before it can progress.
        for c_id, t_idx, reason in clear_invalid_active_research(st):
            self.last_week_events.append(
                {"type": "TECH_RESEARCH_CANCELLED", "country_id": c_id, "tech_idx": t_idx, "reason": reason}
            )
        for c in range(st.country_id.shape[0]):
            t_prev = float(treasury_before[c]) if c < treasury_before.shape[0] else float(st.country_treasury[c])
            net_d = float(st.country_treasury[c] - t_prev)
            st.country_net_balance[c] = net_d
            st.country_weekly_expense[c] = max(0.0, -net_d)
        if not (st.m2_space_enabled or st.m3_space_race_enabled):
            advance_research_week_legacy(st)  # M1 path, kept apart from the M2/M3 rules below

        if st.m2_space_enabled or st.m3_space_race_enabled:
            completed_techs = advance_research_week(st)
            for c_id, t_id in completed_techs:
                self.last_week_events.append({"type": "TECH", "country_id": c_id, "tech_id": t_id})
            mission_outcomes = advance_missions_week(st)
            for out in mission_outcomes:
                self.last_week_events.append({"type": "MISSION", **out})
            lease_events = advance_leases_week(st)
            for le in lease_events:
                self.last_week_events.append(le)
        if st.m43_farm:
            # ETS-M43-C pilot research: same weekly innovation gain as a runtime tech (OFF: nothing runs)
            self.last_week_events.extend(_farm.advance_week(st))
        if st.m5a_journal:
            # ETS-M5A civilian journal: read the persisted research ownership after this week's research step; a
            # pending entry whose condition is now met is recorded once with this week (OFF: nothing runs)
            self.last_week_events.extend(_journal.advance_week(st))

        if st.m2_politics_enabled or st.m3_politics_enabled:
            update_interest_groups_week(st)
            enacted_laws = advance_laws_week(st)
            for c_id, l_id in enacted_laws:
                self.last_week_events.append({"type": "LAW", "country_id": c_id, "law_id": l_id})

        if st.m3_independence_enabled:
            ind_events = update_independence_week(st)
            for ie in ind_events:
                self._append_event(ie)
        if st.m43_farm:
            # ETS-M43-C owner check after the weekly independence step (the release itself already restores)
            self.last_week_events.extend(_farm.reconcile_owners(st))

        # B2-FIX-02 N01: a re-used empty pop row took a new UID mid-array; leave the tick canonical too, so
        # the AI, the UI and a save between ticks all see the same layout (ledgers are rewritten with it).
        _layout.canonicalize(st)
        if st.m5b_subsistence:
            _subsistence.align(st)
        if flow is not None:
            flow.end_week(st)
        # Advance deterministic RNG state and week counter
        new_rng, _ = splitmix64_next(np.uint64(st.rng_state))
        st.rng_state = int(new_rng)
        st.current_week += 1
        if self.era_calendar:
            self.last_week_events.extend(_eras.advance_era(st))
        if st.m46_resources:
            # ETS-M46 resource discovery: after the week counter moved, each eligible hidden deposit is checked once per
            # game year entered; reads no RNG stream and changes nothing but its own block (OFF: nothing runs)
            self.last_week_events.extend(_resources.advance_week(st))
        if self.endgame is not None:
            # ETS-M5C-ENDGAME-2100-A: reads the finished week; writes only the record (OFF: nothing runs)
            from endgame.settlement import observe as _endgame_observe

            self.endgame = _endgame_observe(self.endgame, st)
        t_end = _now()
        marks.append(("research_space_politics", t_end))
        self.last_tick_ms = (t_end - t0) * 1000.0
        prev = t0
        stage_ms: dict[str, float] = {}
        for name, t_mark in marks:
            stage_ms[name] = (t_mark - prev) * 1000.0
            prev = t_mark
        self.last_stage_ms = stage_ms

        produced = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_produced[i]) for i in range(GOOD_COUNT)}
        consumed = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_consumed[i]) for i in range(GOOD_COUNT)}
        lost = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_lost[i]) for i in range(GOOD_COUNT)}
        return produced, consumed, lost

    def step_week_money_metrics(self) -> tuple[float, float]:
        """Execute one full 8-stage tick and return (minted, burned)."""
        self.step_week()
        return float(self.state.tick_money_minted), float(self.state.tick_money_burned)
