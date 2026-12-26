"""SimulationCore orchestrator and facade views matching P0 Spec 2 test harness APIs."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
import os

import numba

from game.content import orders as _orders
from game.content.modules import ModuleRuntime
from game.content.orders.sheet import WeekOrders
from game.content.week import Week, week_plan
from game.core import eras as _eras
from game.core import layout as _layout
from game.core.commands import Command, country_order_ranks, sort_commands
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
from game.economy.accounting import (
    stage7_accounting_and_dividends,
    stage7_public_spending,
    stage7_recirculate_savings,
)
from game.economy.construction import ConstructionQueue
from game.economy.escrow import stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.farm_pilot import owner_change_events
from game.economy.income_v2 import stage7_public_payroll
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production
from game.kernel.clock import StageClock
from game.kernel.errors import RecordError
from game.kernel.modules import ModuleSet
from game.kernel.week import WeekStep
from game.population import movement_ledger as _moves
from game.population.baskets import stage3_compute_pop_orders
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.space import arcadia_flow as _arcadia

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

    def __init__(self, state: SimState, modules: ModuleSet | None = None) -> None:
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
        # ETS-20-E01: the content modules this session has (None = none, as shipped). Which of them are on is in the state.
        if modules is None and state.module_blocks:
            raise RecordError("추가 모듈이 켜진 게임인데 모듈이 주어지지 않았습니다")
        self.step_spy: Callable[[str, bool], None] | None = None  # measuring tools only (tools/writer_ledger.py)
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
        # Last: modules open things outside the state, so nothing after them may fail without closing them again.
        self.week_plan = WEEK_PLAN
        self.modules = ModuleRuntime(modules, state) if modules is not None else None
        if self.modules is not None:
            try:
                self.week_plan = week_plan(ENGINE_STEPS, self.modules.week_steps())
            except BaseException as exc:
                self.abandon(exc)
                raise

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
        modules: ModuleSet | None = None,
    ) -> "SimulationCore":
        """A new game. ``modules``: content modules to play it with, all switched on from the start (``game.content.host.module_set``)."""
        state = load_scenario_into_state(path, seed=seed, m3_override=m3_override, pol21=pol21,
                                         pol21_profile=pol21_profile, farm_pilot=farm_pilot,
                                         treaty_pilot=treaty_pilot, civil=civil,
                                         ideology_diplomacy=ideology_diplomacy, relief_pilot=relief_pilot,
                                         civil_journal=civil_journal, m5b_settlement=m5b_settlement,
                                         m5b_power=m5b_power, m5b_combined=m5b_combined,
                                         m5c_delivery=m5c_delivery,
                                         resource_discovery=resource_discovery, resource_data=resource_data)
        core = cls(state, modules)
        try:
            if core.modules is not None:
                core.modules.switch_on([s.id for s in core.modules.specs], core.last_week_events)
            if endgame_settlement is None:
                endgame_settlement = endgame_settlement_requested()
            if endgame_settlement:
                from endgame.settlement import attach as _endgame_attach

                core.endgame = _endgame_attach(state)
        except BaseException as exc:
            core.abandon(exc)
            raise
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

    def close(self) -> None:
        """This game is over (another one was loaded, the window closes): modules free what they opened for it."""
        if self.modules is not None:
            self.modules.close()

    def abandon(self, exc: BaseException) -> None:
        """``close`` for a game that is given up because of ``exc``: raises nothing, a module that fails to close is noted on ``exc``."""
        if self.modules is not None:
            self.modules.abandon(exc)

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

        sheet = WeekOrders(st, self.player_country_id, self.modules)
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
        """Execute one full 8-stage weekly tick and return (produced, consumed, lost) maps.

        What runs, and in which order: ``game.content.week.STAGES``.
        """
        clock = StageClock()
        # Thread-local in Numba: set on whichever thread runs the tick (the GUI uses a worker thread).
        numba.set_num_threads(sim_thread_count())
        self.week_plan.run(self, Week(), clock, self.step_spy)
        self.last_tick_ms = clock.total_ms
        self.last_stage_ms = clock.stage_ms

        st = self.state
        produced = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_produced[i]) for i in range(GOOD_COUNT)}
        consumed = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_consumed[i]) for i in range(GOOD_COUNT)}
        lost = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_lost[i]) for i in range(GOOD_COUNT)}
        return produced, consumed, lost

    def step_week_money_metrics(self) -> tuple[float, float]:
        """Execute one full 8-stage tick and return (minted, burned)."""
        self.step_week()
        return float(self.state.tick_money_minted), float(self.state.tick_money_burned)


# --- the frame of the week and its eight stages (the order is in game.content.week.STAGES) ------------------------------------
# The stage functions are looked up in this module when a step runs, so measuring tools and tests can wrap them here.

def _open_week(core: SimulationCore, week: Week) -> None:
    st = core.state
    st.tick_goods_produced.fill(0.0)
    st.tick_goods_consumed.fill(0.0)
    st.tick_goods_lost.fill(0.0)
    st.tick_money_minted = 0.0
    st.tick_money_burned = 0.0
    core.last_week_events = []
    week.treasury_start = st.country_treasury.copy()
    # B2-FIX-02 N01: a pop model 2 state always enters the tick in the canonical layout (rows in UID
    # order), so no result depends on where a row happens to be stored. No-op for the legacy model.
    _layout.canonicalize(st)
    # B2: this week's population movement ledger (actual head-count changes, design 8.3.31); an audit
    # record on the state object, never saved or hashed. Commands (region splits) already move people.
    _moves.begin(st, int(st.current_week))


def _apply_orders(core: SimulationCore, week: Week) -> None:
    core.apply_pending_commands()


def _capacity_after_orders(core: SimulationCore, week: Week) -> None:
    core._update_country_construction_capacity()
    # Operating balance baseline: after command deposits (construction, missions, laws)
    week.treasury_after_orders = core.state.country_treasury.copy()


def _stage1(core: SimulationCore, week: Week) -> None:
    """Inbound logistics & escrow clearance."""
    week.lost_and_landed = stage1_clear_escrows(core.state)


def _stage2(core: SimulationCore, week: Week) -> None:
    """4-tier infrastructure & thermal allocation."""
    stage2_tiered_infrastructure(core.state)


def _stage3(core: SimulationCore, week: Week) -> None:
    """Pre-verified building cash reservation + pop 8-basket orders & construction material orders."""
    stage3_aggregate_orders(core.state)
    stage3_compute_pop_orders(core.state)
    week.projects = core.construction.prepare_orders(core.state)


def _stage4(core: SimulationCore, week: Week) -> None:
    """Strictly serial market clearing, strategic reorders & TradeRoutes."""
    market, good_ids, order_qty, alloc_qty, escrow_cash, _meta = week.projects
    stage4_clear_markets_and_trade(
        core.state,
        market,
        good_ids,
        order_qty,
        alloc_qty,
        escrow_cash,
        export_waiver=week.waiver,
        waived_duty_out=week.duty_waived,
        charged_duty_out=week.duty_charged,
        customs=week.customs[0] if week.customs is not None else None,
    )


def _stage5(core: SimulationCore, week: Week) -> None:
    """Actual-input-constrained production finalization."""
    stage5_finalize_production(core.state)


def _capacity_after_production(core: SimulationCore, week: Week) -> None:
    core._update_country_construction_capacity()


def _stage6(core: SimulationCore, week: Week) -> None:
    """Life-support O2/H2O draw + unspent reservedCash release."""
    stage6_life_support_judgment(core.state)
    stage6_release_reserved_cash(core.state)


def _stage6_construction(core: SimulationCore, week: Week) -> None:
    """Advance queued construction projects using actual Stage 4 allocations, capacity & stockpiles."""
    before = core.state.country_treasury.copy()
    _market, good_ids, _order_qty, alloc_qty, escrow_cash, meta = week.projects
    core._advance_construction_queue(good_ids, alloc_qty, escrow_cash, meta)
    week.construction_paid = core.state.country_treasury - before


def _stage7(core: SimulationCore, week: Week) -> None:
    """PnL, wages, taxes, single-owner dividends & 30% investmentPool."""
    stage7_accounting_and_dividends(core.state)


def _stage7_payroll(core: SimulationCore, week: Week) -> None:
    """Stage 7c (B2): public payroll of bureaucrats, soldiers, academics and clergy, from the treasury."""
    stage7_public_payroll(core.state)


def _stage7_recirculation(core: SimulationCore, week: Week) -> None:
    """Stage 7a: idle pop savings and investment-pool overflow return to the treasury (HANDOFF §2 #17)."""
    stage7_recirculate_savings(core.state)
    core._update_fiscal_balance_avg(core.state.country_treasury - week.treasury_after_orders - week.construction_paid)


def _stage7_spending(core: SimulationCore, week: Week) -> None:
    """Stage 7b: government transfers keep money circulating back to pops (HANDOFF §2 #1)."""
    stage7_public_spending(core.state)


def _stage8(core: SimulationCore, week: Week) -> None:
    """Pop SoL/wealth/demographics/turmoil + qualification hiring."""
    stage8_pops_lifecycle(core.state)


def _close_layout(core: SimulationCore, week: Week) -> None:
    """B2-FIX-02 N01: a re-used empty pop row took a new UID mid-array; leave the tick canonical too, so the AI, the UI and a save
    between ticks all see the same layout (ledgers are rewritten with it)."""
    _layout.canonicalize(core.state)


def _next_week(core: SimulationCore, week: Week) -> None:
    """Advance deterministic RNG state and week counter."""
    st = core.state
    new_rng, _ = splitmix64_next(np.uint64(st.rng_state))
    st.rng_state = int(new_rng)
    st.current_week += 1


def _endgame_record(core: SimulationCore, week: Week) -> None:
    """ETS-M5C-ENDGAME-2100-A: reads the finished week; writes only the record (OFF: nothing runs)."""
    if core.endgame is not None:
        from endgame.settlement import observe as _endgame_observe

        core.endgame = _endgame_observe(core.endgame, core.state)


ENGINE_STEPS: tuple[WeekStep, ...] = (
    WeekStep("frame.open", _open_week),
    WeekStep("frame.orders", _apply_orders),
    WeekStep("frame.capacity", _capacity_after_orders),
    WeekStep("stage1.arrivals", _stage1),
    WeekStep("stage2.infrastructure", _stage2),
    WeekStep("stage3.orders", _stage3),
    WeekStep("stage4.market", _stage4),
    WeekStep("stage5.production", _stage5),
    WeekStep("stage5.capacity", _capacity_after_production),
    WeekStep("stage6.life_support", _stage6),
    WeekStep("stage6.construction", _stage6_construction),
    WeekStep("stage7.accounting", _stage7),
    WeekStep("stage7.public_payroll", _stage7_payroll, lambda core, week: int(core.state.pop_model_version) == 2),
    WeekStep("stage7.recirculation", _stage7_recirculation),
    WeekStep("stage7.public_spending", _stage7_spending),
    WeekStep("stage8.pops", _stage8),
    WeekStep("frame.layout", _close_layout),
    WeekStep("frame.next_week", _next_week),
    WeekStep("endgame.record", _endgame_record, lambda core, week: core.endgame is not None),
)
WEEK_PLAN = week_plan(ENGINE_STEPS)
