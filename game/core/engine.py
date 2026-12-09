"""SimulationCore orchestrator and facade views matching P0 Spec 2 test harness APIs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from game.core.commands import (
    BuildModuleCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    Command,
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    ReleaseRegionCommand,
    ResolveIndependenceCommand,
    SelectTechCommand,
    SetTaxRateCommand,
    StartLawCommand,
    sort_commands,
)
from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    GOOD_CODE_BY_ID,
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    LOCAL_GOOD_OFFSET,
    PROFESSION_COUNT,
    STOCKPILE_OFFSET,
)
from game.core.loader import load_scenario_into_state
from game.core.rng import splitmix64_next
from game.core.snapshot import StateSnapshot
from game.core.state import SimState
from game.economy.accounting import stage7_accounting_and_dividends
from game.economy.escrow import stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.logistics import find_market_connecting_edge_or_multihop
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production
from game.politics.independence import (
    release_region_as_subject,
    resolve_independence_crisis,
    update_independence_week,
)
from game.politics.interest_groups import update_interest_groups_week
from game.politics.laws import advance_laws_week, start_law_enactment
from game.population.baskets import stage3_compute_pop_orders
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.space.leases import advance_leases_week, cancel_lease_treaty, sign_lease_treaty
from game.space.missions import advance_missions_week, start_mission
from game.space.tech import advance_research_week


BUILDING_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "life_support": ("building.life_support_plant", "life_support"),
    "building.life_support_plant": ("building.life_support_plant", "life_support"),
    "radiator": ("building.radiator_array", "radiator"),
    "building.radiator_array": ("building.radiator_array", "radiator"),
    "solar_array": ("building.space_reactor", "solar_array"),
    "space_reactor": ("building.space_reactor", "space_reactor"),
    "building.space_reactor": ("building.space_reactor", "space_reactor"),
    "space_hab_module": ("building.space_hab_module", "space_hab_module"),
    "building.space_hab_module": ("building.space_hab_module", "space_hab_module"),
    "radiation_shield_dome": ("building.radiation_shield_dome", "radiation_shield_dome"),
    "building.radiation_shield_dome": ("building.radiation_shield_dome", "radiation_shield_dome"),
    "space_isru_plant": ("building.space_isru_plant", "space_isru_plant"),
    "building.space_isru_plant": ("building.space_isru_plant", "space_isru_plant"),
    "asteroid_metal_mine": ("building.space_isru_plant", "asteroid_metal_mine", "building.earth_mine"),
    "orbital_shipyard": ("building.orbital_shipyard", "orbital_shipyard"),
    "building.orbital_shipyard": ("building.orbital_shipyard", "orbital_shipyard"),
    "grain_farm": ("building.earth_farm", "grain_farm"),
    "building.earth_farm": ("building.earth_farm", "grain_farm"),
    "earth_mine": ("building.earth_mine", "earth_mine"),
    "building.earth_mine": ("building.earth_mine", "earth_mine"),
    "steel_mill": ("building.earth_steel_mill", "steel_mill"),
    "building.earth_steel_mill": ("building.earth_steel_mill", "steel_mill"),
    "alloy_semiconductor_fab": ("building.earth_hitech_fab", "alloy_semiconductor_fab"),
    "building.earth_hitech_fab": ("building.earth_hitech_fab", "alloy_semiconductor_fab"),
    "earth_power_plant": ("building.earth_power_plant", "earth_power_plant"),
    "building.earth_power_plant": ("building.earth_power_plant", "earth_power_plant"),
    "earth_spaceport": ("building.spaceport", "earth_spaceport"),
    "building.spaceport": ("building.spaceport", "earth_spaceport"),
    "earth_consumer_works": ("building.earth_hitech_fab", "building.earth_farm", "earth_consumer_works"),
}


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


class SimulationCore:
    """Main M1 headless simulation engine wrapping SimState and 8-stage pipeline."""

    def __init__(self, state: SimState) -> None:
        self.state = state
        self.market = MarketView(state, 0)
        self.orbit_graph = OrbitGraphView(state)
        self.logistics = LogisticsView(state)
        self.ledger = LedgerView(state)
        self._command_queue: list[Command] = []
        self.executed_commands_history: list[tuple[int, list[Command]]] = []
        self.last_week_events: list[dict] = []
        self.last_tick_ms: float = 0.0

    @classmethod
    def load_scenario(cls, path: str | Path, seed: int | None = None) -> "SimulationCore":
        state = load_scenario_into_state(path, seed=seed)
        return cls(state)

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
        return StateSnapshot.from_state(self.state, rival_milestones=rival_milestones)

    def enqueue_commands(self, commands: Iterable[Command]) -> None:
        """Queue CQRS commands to be deterministically sorted and applied at tick start."""
        self._command_queue.extend(commands)

    def apply_pending_commands(self) -> list[Command]:
        """Sort and apply all pending CQRS commands deterministically at tick start."""
        if not self._command_queue:
            return []
        ordered = sort_commands(self._command_queue)
        self._command_queue.clear()

        st = self.state
        applied: list[Command] = []
        tech_costs = (
            2500.0, 3000.0, 3500.0, 2800.0, 3200.0, 4000.0, 3000.0, 3500.0,
            8000.0, 10000.0, 9000.0, 12000.0, 8500.0, 11000.0, 13000.0, 20000.0,
            25000.0, 7500.0, 9500.0, 16000.0,
        )
        tech_id_map = {
            "tech.multistage_rockets": 0,
            "tech.solid_state_semiconductors": 1,
            "tech.commercial_fission": 2,
            "tech.pv_and_rtg": 3,
            "tech.rendezvous_docking": 4,
            "tech.deep_space_probes": 5,
            "tech.equatorial_launch_leases": 6,
            "tech.global_reserve_currency": 7,
            "tech.reusable_launch_vehicles": 8,
            "tech.nuclear_thermal_propulsion": 9,
            "tech.orbital_propellant_depots": 10,
            "tech.orbital_shipyard_complexes": 11,
            "tech.lunar_regolith_3d_printing": 12,
            "tech.centrifugal_artificial_gravity": 13,
            "tech.agentic_ai_automation": 14,
            "tech.early_agi_systems": 15,
            "tech.dt_fusion_breakthrough": 16,
            "tech.commercial_space_charters": 17,
            "tech.belter_labor_unions": 18,
            "tech.ai_tripartite_compact": 19,
        }
        law_map = {
            "law.ppp_space_consortium": (0, 3, 1),
            "law.public_life_support": (1, 2, 2),
            "law.agentic_ai_charter": (2, 1, 2),
        }

        for cmd in ordered:
            cid = int(cmd.country_id)
            if not (0 <= cid < st.country_id.shape[0]):
                continue

            if isinstance(cmd, BuildModuleCommand):
                if st.country_construction_paused[cid] == 1 and cmd.priority_slot > 0:
                    continue
                target_b = -1
                candidate_keys = BUILDING_KEY_ALIASES.get(cmd.module_type_id, (cmd.module_type_id,))
                for cand_key in candidate_keys:
                    for b in range(st.bldg_id.shape[0]):
                        if (
                            int(st.bldg_region_id[b]) == int(cmd.site_id)
                            and b < len(st.bldg_idx_to_key)
                            and st.bldg_idx_to_key[b] == cand_key
                        ):
                            target_b = b
                            break
                    if target_b >= 0:
                        break
                if target_b >= 0:
                    old_lvl = int(st.bldg_level[target_b])
                    new_lvl = old_lvl + 1
                    st.bldg_level[target_b] = new_lvl
                    # Scale job slots while maintaining valid employment ratio
                    tot_slots = 0
                    tot_emp = 0
                    for p in range(PROFESSION_COUNT):
                        s_val = int(st.bldg_job_slots[target_b, p])
                        if old_lvl > 0:
                            new_s = (s_val * new_lvl) // old_lvl
                        else:
                            new_s = 20 if p in (4, 6) else (10 if p == 2 else 0)
                        st.bldg_job_slots[target_b, p] = new_s
                        if old_lvl == 0:
                            st.bldg_employed_by_prof[target_b, p] = new_s
                        tot_slots += new_s
                        tot_emp += int(st.bldg_employed_by_prof[target_b, p])
                    if tot_slots > 0:
                        st.bldg_employment_ratio[target_b] = np.float32(min(1.0, tot_emp / tot_slots))
                    # Closed-loop construction transfer from treasury to building reserve
                    build_cost = min(500.0, max(0.0, float(st.country_treasury[cid])))
                    st.country_treasury[cid] -= build_cost
                    st.bldg_cash_reserve[target_b] += build_cost
                    applied.append(cmd)

            elif isinstance(cmd, ChangePMCommand):
                fid = int(cmd.facility_id)
                if 0 <= fid < st.bldg_id.shape[0]:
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
                if cmd.is_emergency:
                    st.country_emergency_supply_flag[cid] = 1
                # Avoid duplicate active route
                dup = False
                free_slot = -1
                for tr in range(st.route_active.shape[0]):
                    if st.route_active[tr] == 1:
                        if (
                            int(st.route_exporter_market[tr]) == int(cmd.source_market)
                            and int(st.route_importer_market[tr]) == int(cmd.target_market)
                            and int(st.route_good_id[tr]) == int(cmd.good_id)
                        ):
                            dup = True
                            break
                    elif free_slot == -1:
                        free_slot = tr
                if not dup and free_slot >= 0:
                    # Find direct connecting edge or multi-hop bottleneck edge between markets
                    conn_edge = -1
                    if st.m3_space_race_enabled or st.m3_politics_enabled or st.m3_independence_enabled:
                        conn_edge = find_market_connecting_edge_or_multihop(st, int(cmd.source_market), int(cmd.target_market))
                    else:
                        for e in range(st.edge_id.shape[0]):
                            if float(st.edge_capacity_max[e]) <= 0.0:
                                continue
                            ma = int(st.region_market_id[int(st.edge_from_region[e])])
                            mb = int(st.region_market_id[int(st.edge_to_region[e])])
                            if (ma == cmd.source_market and mb == cmd.target_market) or (
                                mb == cmd.source_market and ma == cmd.target_market
                            ):
                                conn_edge = e
                                break
                    if conn_edge >= 0:
                        st.route_active[free_slot] = 1
                        st.route_exporter_market[free_slot] = int(cmd.source_market)
                        st.route_importer_market[free_slot] = int(cmd.target_market)
                        st.route_edge_id[free_slot] = conn_edge
                        st.route_good_id[free_slot] = np.int16(cmd.good_id)
                        st.route_volume[free_slot] = 20.0 if cmd.is_emergency else 8.0
                        st.route_deficit_streak[free_slot] = 0
                        applied.append(cmd)

            elif isinstance(cmd, CloseTradeRouteCommand):
                rid = int(cmd.route_id)
                if 0 <= rid < st.route_active.shape[0] and st.route_active[rid] == 1:
                    st.route_active[rid] = 0
                    st.route_volume[rid] = 0.0
                    st.route_deficit_streak[rid] = 0
                    applied.append(cmd)

            elif isinstance(cmd, SetTaxRateCommand):
                st.country_tax_level[cid] = np.int8(max(1, min(5, int(cmd.new_tax_level))))
                if cmd.pause_construction is not None:
                    st.country_construction_paused[cid] = 1 if cmd.pause_construction else 0
                applied.append(cmd)

            elif isinstance(cmd, StartLawCommand):
                if st.m2_politics_enabled or st.m3_politics_enabled:
                    if start_law_enactment(st, cid, cmd.law_id):
                        applied.append(cmd)
                elif cmd.law_id in law_map:
                    lid_num, slot, val = law_map[cmd.law_id]
                    st.country_enacting_law_id[cid] = np.int16(lid_num)
                    st.country_laws[cid, slot] = np.int16(val)
                    applied.append(cmd)

            elif isinstance(cmd, SelectTechCommand):
                if cmd.tech_id in tech_id_map:
                    tid = tech_id_map[cmd.tech_id]
                    if st.country_tech_owned[cid, tid] == 0:
                        st.country_active_tech_id[cid] = np.int16(tid)
                        applied.append(cmd)

            elif isinstance(cmd, LaunchMissionCommand):
                if st.m2_space_enabled or st.m3_space_race_enabled:
                    if start_mission(st, cmd) is not None:
                        applied.append(cmd)
                elif st.country_launchpad_free_slots[cid] > 0:
                    st.country_launchpad_free_slots[cid] -= 1
                    st.country_missions_launched[cid] += 1
                    applied.append(cmd)

            elif isinstance(cmd, NegotiateLeaseCommand):
                if cmd.action.upper() == "SIGN":
                    entry = sign_lease_treaty(st, cid, int(cmd.host_country_id), int(cmd.host_region_id), float(cmd.weekly_fee))
                    if entry is not None:
                        self.last_week_events.append({"type": "LEASE_SIGNED", **entry})
                        applied.append(cmd)
                elif cmd.action.upper() == "CANCEL":
                    if cancel_lease_treaty(st, cid, int(cmd.host_region_id)):
                        applied.append(cmd)

            elif isinstance(cmd, ResolveIndependenceCommand):
                res = resolve_independence_crisis(st, cmd)
                if res is not None:
                    self.last_week_events.append(res)
                    applied.append(cmd)

            elif isinstance(cmd, ReleaseRegionCommand):
                res = release_region_as_subject(st, cmd)
                if res is not None:
                    self.last_week_events.append(res)
                    applied.append(cmd)

        # Advance active research progress once at command-checked week boundary if active
        _ = tech_costs
        if applied:
            self.executed_commands_history.append((int(st.current_week), applied))
        return applied

    def step_week(self) -> None:
        """Execute one full 8-stage weekly tick."""
        self.step_week_with_metrics()

    def step_week_with_metrics(self) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
        """Execute one full 8-stage weekly tick and return (produced, consumed, lost) maps."""
        import time

        t0 = time.perf_counter()
        st = self.state
        st.tick_goods_produced.fill(0.0)
        st.tick_goods_consumed.fill(0.0)
        st.tick_goods_lost.fill(0.0)
        st.tick_money_minted = 0.0
        st.tick_money_burned = 0.0
        self.last_week_events = []

        treasury_before = st.country_treasury.copy()
        self.apply_pending_commands()

        # Stage 1: Inbound logistics & escrow clearance
        stage1_clear_escrows(st)

        # Stage 2: 4-tier infrastructure & thermal allocation
        stage2_tiered_infrastructure(st)

        # Stage 3: Pre-verified building cash reservation + pop 8-basket orders
        stage3_aggregate_orders(st)
        stage3_compute_pop_orders(st)

        # Stage 4: Strictly serial market clearing, strategic reorders & TradeRoutes
        stage4_clear_markets_and_trade(st)

        # Stage 5: Actual-input-constrained production finalization
        stage5_finalize_production(st)

        # Stage 6: Life-support O2/H2O draw + unspent reservedCash release
        stage6_life_support_judgment(st)
        stage6_release_reserved_cash(st)

        # Stage 7: PnL, wages, taxes, single-owner dividends & 30% investmentPool
        stage7_accounting_and_dividends(st)

        # Stage 8: Pop SoL/wealth/demographics/turmoil + qualification hiring
        stage8_pops_lifecycle(st)

        # Update country fiscal tracking & active research progress
        tech_costs = (
            2500.0, 3000.0, 3500.0, 2800.0, 3200.0, 4000.0, 3000.0, 3500.0,
            8000.0, 10000.0, 9000.0, 12000.0, 8500.0, 11000.0, 13000.0, 20000.0,
            25000.0, 7500.0, 9500.0, 16000.0,
        )
        for c in range(st.country_id.shape[0]):
            t_prev = float(treasury_before[c]) if c < treasury_before.shape[0] else float(st.country_treasury[c])
            net_d = float(st.country_treasury[c] - t_prev)
            st.country_net_balance[c] = net_d
            st.country_weekly_expense[c] = max(0.0, -net_d)
            if not (st.m2_space_enabled or st.m3_space_race_enabled):
                tid = int(st.country_active_tech_id[c])
                if 0 <= tid < 20:
                    st.country_tech_progress[c, tid] += float(st.country_innovation_per_week[c])
                    if st.country_tech_progress[c, tid] >= tech_costs[tid]:
                        st.country_tech_owned[c, tid] = 1
                        st.country_active_tech_id[c] = -1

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

        if st.m2_politics_enabled or st.m3_politics_enabled:
            update_interest_groups_week(st)
            enacted_laws = advance_laws_week(st)
            for c_id, l_id in enacted_laws:
                self.last_week_events.append({"type": "LAW", "country_id": c_id, "law_id": l_id})

        if st.m3_independence_enabled:
            ind_events = update_independence_week(st)
            for ie in ind_events:
                self.last_week_events.append(ie)

        # Advance deterministic RNG state and week counter
        new_rng, _ = splitmix64_next(np.uint64(st.rng_state))
        st.rng_state = int(new_rng)
        st.current_week += 1
        self.last_tick_ms = (time.perf_counter() - t0) * 1000.0

        produced = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_produced[i]) for i in range(GOOD_COUNT)}
        consumed = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_consumed[i]) for i in range(GOOD_COUNT)}
        lost = {GOOD_CODE_BY_ID[i]: float(st.tick_goods_lost[i]) for i in range(GOOD_COUNT)}
        return produced, consumed, lost

    def step_week_money_metrics(self) -> tuple[float, float]:
        """Execute one full 8-stage tick and return (minted, burned)."""
        self.step_week()
        return float(self.state.tick_money_minted), float(self.state.tick_money_burned)
