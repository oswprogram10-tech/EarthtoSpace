"""SimulationCore orchestrator and facade views matching P0 Spec 2 test harness APIs."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import os

import numba

from game.content import orders as _orders
from game.content.orders.sheet import WeekOrders
from game.core.commands import country_order_ranks, Command, sort_commands
from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    GOOD_CODE_BY_ID,
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    LOCAL_GOOD_OFFSET,
    STOCKPILE_OFFSET,
)
from game.core.loader import load_scenario_into_state
from game.core.rng import splitmix64_next
from game.core.snapshot import StateSnapshot
from game.core.state import SimState
from game.economy.accounting import stage7_accounting_and_dividends, stage7_public_spending, stage7_recirculate_savings
from game.economy.construction import ConstructionQueue
from game.economy.escrow import stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production
from game.economy import delivery_settlement as _delivery
from game.economy import farm_pilot as _farm
from game.economy.farm_pilot import owner_change_events
from game.economy import relief_pilot as _relief
from game.history import civil_journal as _journal
from game.history import resource_discovery as _resources
from game.diplomacy import customs_union as _customs
from game.diplomacy import peace_civil as _peace
from game.diplomacy import treaties as _treaties
from game.politics.independence import update_independence_week
from game.politics.interest_groups import update_interest_groups_week
from game.politics.laws import advance_laws_week
from game.population.baskets import stage3_compute_pop_orders
from game.economy.income_v2 import stage7_public_payroll
from game.population import income_ledger as _income
from game.population import movement_ledger as _moves
from game.core import eras as _eras
from game.core import layout as _layout
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.space.leases import advance_leases_week
from game.space.missions import advance_missions_week
from game.space import arcadia_flow as _arcadia
from game.space import settlement as _settle
from game.space.tech import advance_research_week, advance_research_week_legacy, clear_invalid_active_research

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
        self.construction = ConstructionQueue()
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
    ) -> "SimulationCore":
        state = load_scenario_into_state(path, seed=seed, m3_override=m3_override, pol21=pol21,
                                         pol21_profile=pol21_profile, farm_pilot=farm_pilot,
                                         treaty_pilot=treaty_pilot, civil=civil,
                                         ideology_diplomacy=ideology_diplomacy, relief_pilot=relief_pilot,
                                         civil_journal=civil_journal, m5b_settlement=m5b_settlement,
                                         m5b_power=m5b_power, m5b_combined=m5b_combined,
                                         m5c_delivery=m5c_delivery,
                                         resource_discovery=resource_discovery, resource_data=resource_data)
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

    def record_owner_change(self, ev: dict) -> None:
        """Record an event of an owner change; pilot farms it restored (ETS-M43-C) become events of their own."""
        self.last_week_events.extend(owner_change_events(ev))

    def apply_pending_commands(self) -> list[Command]:
        """Sort and apply all pending CQRS commands deterministically at tick start.

        Player and AI orders take this one way: the same sort, the same handler (``game.content.orders``), the same checks.
        """
        # Reset every week so callers never see last week's refusals again.
        self.last_command_rejections = []
        self.last_command_permission_notes = []
        if not self._command_queue:
            return []
        st = self.state
        ordered = sort_commands(self._command_queue, country_order_ranks(st.country_idx_to_code)
                                if len(st.country_idx_to_code) == int(st.country_id.shape[0]) else None)
        self._command_queue.clear()

        def admit(cmd: Command) -> str | None:  # counted anew each time: a release of the same week adds a country
            return None if 0 <= int(cmd.country_id) < st.country_id.shape[0] else "INVALID_COUNTRY_ID"

        sheet = WeekOrders(st, self.player_country_id)
        _orders.DESK.run(ordered, sheet, admit)
        sheet.close()
        self.last_command_rejections = sheet.rejections
        self.last_command_permission_notes = sheet.notes
        self.last_region_edit_verdicts = sheet.region_edits
        self.last_week_events.extend(sheet.events)
        if sheet.applied:
            self.executed_commands_history.append((int(st.current_week), sheet.applied))
        return sheet.applied

    def cancel_construction_project(self, queue_id: int) -> bool:
        """Cancel an active construction project and refund remaining escrow proportionally to funding sources."""
        return self.construction.cancel(self.state, queue_id)

    @property
    def _passing_countries(self) -> set[int]:
        return self.construction.passing_countries

    def _update_country_construction_capacity(self) -> None:
        self.construction.update_capacity(self.state)

    def _advance_construction_queue(self, *projects) -> None:
        self.last_week_events.extend(self.construction.advance(self.state, *projects))

    def _idle_workers_by_profession(self, region: int) -> np.ndarray:
        return self.construction.idle_workers_by_profession(self.state, region)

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
        ) = self.construction.prepare_orders(st)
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
        marks.append(("s4_market_trade", _now()))

        # Stage 5: Actual-input-constrained production finalization
        if st.m5c_delivery:
            _delivery.before_production(st)
        stage5_finalize_production(st)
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
        self._advance_construction_queue(cproj_good_ids, cproj_alloc_qty, cproj_escrow_cash, prep_meta)
        constr_delta = st.country_treasury - treasury_pre_constr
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
                self.record_owner_change(ie)
        if st.m43_farm:
            # ETS-M43-C owner check after the weekly independence step (the release itself already restores)
            self.last_week_events.extend(_farm.reconcile_owners(st))

        # B2-FIX-02 N01: a re-used empty pop row took a new UID mid-array; leave the tick canonical too, so
        # the AI, the UI and a save between ticks all see the same layout (ledgers are rewritten with it).
        _layout.canonicalize(st)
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
