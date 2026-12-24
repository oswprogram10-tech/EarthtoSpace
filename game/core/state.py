"""NumPy Structure-of-Arrays (SoA) simulation state container."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from game.core.constants import (
    ESCROW_EMPTY,
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_BASE_PRICES,
    GOOD_COUNT,
    IG_COUNT,
    INSTITUTION_COUNT,
    LAW_CATEGORY_COUNT,
    LAW_SLOT_TRADE,
    LAW_VALUE_UNSET,
    LEGACY_IG_COUNT,
    LEGACY_LAW_SLOT_COUNT,
    LOCAL_GOOD_COUNT,
    MAX_ROUTE_HOPS,
    TECH_SLOT_COUNT,
    PROFESSION_COUNT,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
    TRADE_LAW_FREE_TRADE,
)


@dataclass
class SimState:
    """Flat contiguous 1D/2D NumPy SoA container for all M1 entities."""

    # Global simulation scalars
    current_week: int = 0
    start_year: int = 2035
    era: int = 5
    # Research cost multiplier for a technology no other country owns yet (frontier research), falling to 1
    # as other countries acquire it (design §5.2 tech spread). 1.0 = off; the 1957 scenario sets it.
    research_frontier_cost_mult: float = 1.0
    seed: int = 42
    rng_state: int = 42
    escrow_next_cargo_id: int = 1
    construction_next_queue_id: int = 1

    # --- Country [C] ---
    country_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    country_tag: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    country_treasury: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_investment_pool: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_loss_account: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_laws: np.ndarray = field(default_factory=lambda: np.zeros((0, 40), dtype=np.int16))  # LAW_CATEGORY_COUNT, -1 = unset
    country_bureaucracy: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_tax_level: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    country_weekly_expense: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_net_balance: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    # Smoothed weekly operating balance (stages 1-7: income minus upkeep/imports; excludes construction,
    # missions, commands and government transfers). AI fiscal discipline signal (HANDOFF §2 #16).
    country_fiscal_balance_avg: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_construction_capacity: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_construction_paused: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    country_emergency_supply_flag: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    country_ruling_ig_clout: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_revolution_risk: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_innovation_per_week: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_active_tech_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_tech_owned: np.ndarray = field(default_factory=lambda: np.zeros((0, TECH_SLOT_COUNT), dtype=np.int8))
    country_tech_progress: np.ndarray = field(default_factory=lambda: np.zeros((0, TECH_SLOT_COUNT), dtype=np.float64))
    country_launchpad_free_slots: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_rocket_reliability: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_enacting_law_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_missions_launched: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    country_authority: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_influence: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_prestige: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    country_ig_clout: np.ndarray = field(default_factory=lambda: np.zeros((0, 18), dtype=np.float32))  # IG_COUNT
    country_ig_approval: np.ndarray = field(default_factory=lambda: np.zeros((0, 18), dtype=np.float32))
    country_institution_levels: np.ndarray = field(default_factory=lambda: np.zeros((0, 6), dtype=np.int8))  # 0-5, design 8.3.8
    country_law_progress: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_enacting_law_option: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_launchpad_lat_deg: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_launchpad_mult: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    country_subject_of: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    country_subject_type: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    country_launch_experience: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    country_mission_exp: np.ndarray = field(default_factory=lambda: np.zeros((0, 6), dtype=np.int32))
    country_budget_cut_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_milestone_research_bonus_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    country_milestone_influence_bonus_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    # --- MultinationalCorp [K] ---
    corp_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    corp_hq_country_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    corp_capital: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))

    # --- Market [M] ---
    market_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    market_owner_country_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    market_base_price: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    market_current_price: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    market_prev_price: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    market_buy_orders: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    market_sell_orders: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    market_inbound_general_supply: np.ndarray = field(default_factory=lambda: np.zeros((0, GENERAL_GOOD_END), dtype=np.float64))

    # --- RegionNode [R] (always sorted by region_id ascending) ---
    region_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_layer: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    region_node_type: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    region_owner_country_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_market_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_latitude: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_gravity_g: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_has_atmosphere: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    region_radiation: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_solar_flux: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_turmoil: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_market_access: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_base_power_load: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    region_base_heat_load: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    region_power_override: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    region_emergency_power_reserve: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    region_max_battery_cap: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    region_prev_residual_power: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    # [supply, demand, price, deficitRatio] for 9 local goods
    region_local_goods: np.ndarray = field(default_factory=lambda: np.zeros((0, LOCAL_GOOD_COUNT, 4), dtype=np.float64))
    region_stockpile: np.ndarray = field(default_factory=lambda: np.zeros((0, STOCKPILE_COUNT), dtype=np.float64))
    region_stockpile_max: np.ndarray = field(default_factory=lambda: np.zeros((0, STOCKPILE_COUNT), dtype=np.float64))
    region_weekly_deaths: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_edu_inst_lvl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_uni_levels: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_explored: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    region_visual_xy: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), dtype=np.float32))
    region_orbit_radius: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_orbit_angle_deg: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_angular_speed_deg: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_independence_will: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_independence_cap: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_independence_quadrant: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    region_crisis_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    region_identity_c: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_local_defense: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_self_sufficiency_ema: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    region_crisis_stage: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))

    # --- BuildingInstance [B] ---
    bldg_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    bldg_def_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    bldg_region_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    bldg_tier: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    bldg_level: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    bldg_active_pms: np.ndarray = field(default_factory=lambda: np.zeros((0, 8), dtype=np.int16))
    bldg_owner_entity_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    # M4-2 (M42-005) anchor: province uid the building sits in (-1 none) and its kind (ANCHOR_* constants)
    bldg_anchor_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    bldg_anchor_kind: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    bldg_cash_reserve: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_max_reserve: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_reserved_cash: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_wage_rate: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_employment_ratio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    bldg_efficiency: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    bldg_min_input_ratio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    bldg_is_bankrupt: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    bldg_prev_tick_actual_output: np.ndarray = field(default_factory=lambda: np.zeros((0, 4), dtype=np.float64))
    bldg_in_good_ids: np.ndarray = field(default_factory=lambda: np.full((0, 4), -1, dtype=np.int16))
    bldg_in_qty_per_lvl: np.ndarray = field(default_factory=lambda: np.zeros((0, 4), dtype=np.float64))
    bldg_out_good_ids: np.ndarray = field(default_factory=lambda: np.full((0, 4), -1, dtype=np.int16))
    bldg_out_qty_per_lvl: np.ndarray = field(default_factory=lambda: np.zeros((0, 4), dtype=np.float64))
    bldg_power_req_per_lvl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_heat_gen_per_lvl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_power_cap_per_lvl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_thermal_cap_per_lvl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_job_slots: np.ndarray = field(default_factory=lambda: np.zeros((0, PROFESSION_COUNT), dtype=np.int32))
    bldg_employed_by_prof: np.ndarray = field(default_factory=lambda: np.zeros((0, PROFESSION_COUNT), dtype=np.int32))
    # Per-tick building scratch arrays
    bldg_submitted_in_qty: np.ndarray = field(default_factory=lambda: np.zeros((0, 4), dtype=np.float64))
    bldg_alloc_in_qty: np.ndarray = field(default_factory=lambda: np.zeros((0, 4), dtype=np.float64))
    bldg_revenue: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_input_cost: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_wages_paid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_taxes_paid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_expected_wages: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_expected_tax: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    bldg_pm_last_changed_week: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    bldg_deficit_streak: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    bldg_insolvent_streak: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    bldg_throttle: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))

    # --- PopGroup [P] ---
    pop_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    pop_region_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    pop_profession: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    pop_culture: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    pop_religion: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    pop_generation: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    pop_residency_years: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    pop_anchor_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))  # M42-005, -1 none
    pop_anchor_kind: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    pop_size: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    pop_wealth: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    pop_cash: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    pop_sol: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    pop_literacy: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    pop_radical_ratio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    pop_loyalist_ratio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    pop_weekly_deaths: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    pop_weekly_births: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    pop_basket_target_cost: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    pop_basket_spent: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    pop_basket_fulfillment: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    pop_order_good_qty: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    pop_alloc_good_qty: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))

    # --- LogisticsEdge [E] ---
    edge_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    edge_from_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    edge_to_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    edge_route_type: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    edge_delta_v: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    edge_transit_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    edge_synodic_weeks: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    edge_window_offset: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    edge_propellant_per_unit: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    edge_capacity_max: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    edge_capacity_used: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))

    # --- TradeRoute Fixed Pool [TR] ---
    route_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    route_active: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    route_exporter_market: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    route_importer_market: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    route_edge_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    route_good_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    route_volume: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    route_transport_cost: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    route_export_tariff: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    route_import_tariff: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    route_deficit_streak: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    route_hop_edges: np.ndarray = field(default_factory=lambda: np.full((0, MAX_ROUTE_HOPS), -1, dtype=np.int32))
    route_hop_count: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    route_origin_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    route_dest_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))

    # --- EscrowLedger Fixed Pool [ES] ---
    escrow_cargo_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    escrow_edge_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    escrow_origin_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    escrow_dest_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    escrow_buyer_entity_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    escrow_seller_entity_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    escrow_amount_money: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    escrow_good_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    escrow_qty: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    escrow_eta_week: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    escrow_status: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    escrow_path_edges: np.ndarray = field(default_factory=lambda: np.full((0, MAX_ROUTE_HOPS), -1, dtype=np.int32))
    escrow_path_len: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    escrow_current_hop: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    escrow_waiting_window: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))

    # --- Conservation, Accounting & Per-Region Parallel Buffers ---
    tick_goods_produced: np.ndarray = field(default_factory=lambda: np.zeros(GOOD_COUNT, dtype=np.float64))
    tick_goods_consumed: np.ndarray = field(default_factory=lambda: np.zeros(GOOD_COUNT, dtype=np.float64))
    tick_goods_lost: np.ndarray = field(default_factory=lambda: np.zeros(GOOD_COUNT, dtype=np.float64))
    tick_money_minted: float = 0.0
    tick_money_burned: float = 0.0
    region_prod_buf: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    region_cons_buf: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    region_lost_buf: np.ndarray = field(default_factory=lambda: np.zeros((0, GOOD_COUNT), dtype=np.float64))
    escrow_settled_count_by_region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    region_reorder_req: np.ndarray = field(default_factory=lambda: np.zeros((0, STOCKPILE_COUNT), dtype=np.float64))

    # --- M4-1 geography (docs/m4_1_plan.md section 3; game/geo/regions.py) ---
    # Permanent region uid (scenario "uid" or crc32 of the code); dense index = array position.
    region_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    # Provinces of the bound map, uid ascending (empty when the scenario has no "geography" block).
    province_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    province_region_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))  # -1 = none
    province_state_idx: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))  # -1 = sea/lake
    province_kind: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))  # 0 land 1 sea 2 lake
    province_area_km2: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    province_latlon: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), dtype=np.float32))
    next_region_uid: int = 0
    # RegionLawOverride (design 8.3.8): sparse rows, never a law array per region or province.
    # authority: 0 national, 1 federal delegation, 2 regional autonomy, 3 special zone, 4 emergency.
    # basis: 0 constitution, 1 statute, 2 charter, 3 treaty, 4 decree. until_week -1 = no end.
    lawovr_region_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    lawovr_slot: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lawovr_value: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lawovr_authority: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    lawovr_basis: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    lawovr_since_week: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    lawovr_until_week: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    geo_map_id: str = ""
    state_codes: list[str] = field(default_factory=list)
    # M42-005: one entry per split_region (week, parent/new uid, what moved by anchor, what fell back)
    geo_split_log: list[dict] = field(default_factory=list)
    # M42-010: the scenario's static map markers (capitals, ports), display only and not hashed; saved
    # so a save from another scenario brings its own markers to the map.
    map_markers: list[dict] = field(default_factory=list)
    # A03: SHA-256 of the map tables that never change in play (map id, state codes, province uid, kind,
    # state, area, centre). Set when the map is bound, checked against the arrays on load, hashed in
    # compute_state_hash instead of re-reading the tables every time (game.geo.regions.static_geo_hash).
    geo_static_hash: str = ""

    # --- Metadata Maps (outside Numba) ---
    region_code_to_idx: dict[str, int] = field(default_factory=dict)
    region_idx_to_code: list[str] = field(default_factory=list)
    bldg_code_to_idx: dict[tuple[int, str], int] = field(default_factory=dict)
    bldg_idx_to_key: list[str] = field(default_factory=list)
    country_code_to_idx: dict[str, int] = field(default_factory=dict)
    country_idx_to_code: list[str] = field(default_factory=list)
    country_display_names: list[str] = field(default_factory=list)
    # M42-011: short display name per country (HUD, map labels); a save without it falls back to the
    # full name. Not hashed (display only).
    country_short_names: list[str] = field(default_factory=list)
    country_colors_hex: list[str] = field(default_factory=list)
    country_launchpad_names: list[str] = field(default_factory=list)
    region_display_names: list[str] = field(default_factory=list)
    region_parent_code: list[str] = field(default_factory=list)
    bldg_display_names: list[str] = field(default_factory=list)
    active_missions: list[dict] = field(default_factory=list)
    global_milestones: dict[str, list[str]] = field(default_factory=dict)
    country_milestones: dict[str, list[str]] = field(default_factory=dict)
    country_completed_missions: dict[str, list[str]] = field(default_factory=dict)
    construction_queue: list[dict] = field(default_factory=list)
    m2_politics_enabled: bool = False
    m2_space_enabled: bool = False
    m3_politics_enabled: bool = False
    m3_space_race_enabled: bool = False
    m3_independence_enabled: bool = False
    # B2 (design 8.3.38): 1 = legacy pop/income model (M1/1957/2035, old saves), 2 = pop v2 (1836): wages by
    # actual employment, public payroll, safe cohort moves. Hashed only when not 1 (legacy hashes unchanged).
    pop_model_version: int = 1
    # B2 permanent identifiers (game.core.uids): positive, unique, never reused; hashed for pop model 2 only.
    country_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    pop_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    bldg_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    next_country_uid: int = 1
    next_pop_uid: int = 1
    next_bldg_uid: int = 1
    lease_treaties: list[dict] = field(default_factory=list)
    independence_crises: list[dict] = field(default_factory=list)
    # M4-2.1B/C experimental political runtime (game.politics.pol21 / bills). Empty dict = OFF (the default):
    # nothing computed, saved or hashed. ON only by an explicit isolated choice (pol21=True, --pol21,
    # ETS_POL21_EXPERIMENT=1) on a pop model 2 scenario. Saved as one block, hashed only when on.
    pol21: dict = field(default_factory=dict)
    # ETS-M43-C isolated 1836 farm-research pilot (game.economy.farm_pilot). Empty dict = OFF (the default):
    # nothing computed, saved or hashed. ON only by an explicit isolated choice (farm_pilot=True,
    # ETS_M43C_FARM_PILOT=1) on the 1836 scenario; saved only inside its own experimental envelope.
    m43_farm: dict = field(default_factory=dict)
    # ETS-M44-A isolated 1836 peacetime treaty pilot (game.diplomacy.treaties). Empty dict = OFF (the default):
    # nothing computed, saved or hashed. ON only by an explicit isolated choice (treaty_pilot=True,
    # ETS_M44A_TREATY_PILOT=1) on the 1836 scenario; saved only inside its own experimental envelope.
    m44_treaty: dict = field(default_factory=dict)
    # ETS-M45-CIVIL-SLICE isolated 1836 relief procurement pilot (game.economy.relief_pilot). Empty dict = OFF (the
    # default): nothing computed, saved or hashed. ON only by an explicit isolated choice (relief_pilot=True,
    # ETS_M45_RELIEF_PILOT=1) on the 1836 scenario; saved only inside its own experimental envelope.
    m45_relief: dict = field(default_factory=dict)
    # ETS-M5A-CIVIL-JOURNAL-R1 isolated 1957 civilian journal entry (game.history.civil_journal). Empty dict = OFF (the
    # default): nothing computed, saved or hashed. ON only by an explicit isolated choice (civil_journal=True,
    # ETS_M5A_CIVIL_JOURNAL=1) on the 1957 scenario; saved only inside its own experimental envelope.
    m5a_journal: dict = field(default_factory=dict)
    # ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1 2035 Shackleton settlement test start (game.space.settlement). Empty dict =
    # OFF (the default): nothing computed, saved or hashed. ON only by the explicit test start (m5b_settlement=True);
    # saved only inside its own experimental envelope.
    m5b_settlement: dict = field(default_factory=dict)
    # ETS-M5B-POWER-RULES-R1 the 2035 electricity fixes as an opt-in rule set (game.economy.power_rules). Empty dict = OFF
    # (the default): nothing computed, saved or hashed. ON only by an explicit choice at the start of a 2035 game
    # (m5b_power=True, ETS_M5B_POWER_RULES=1); saved only inside its own experimental envelope.
    m5b_power: dict = field(default_factory=dict)
    # ETS-M5C-D04-SETTLEMENT-A public payment for delivered oxygen/water by contract (game.economy.delivery_settlement).
    # Empty dict = OFF (the default): nothing computed, saved or hashed. ON only by an explicit choice at the start of a
    # game (m5c_delivery=True, ETS_M5C_DELIVERY_SETTLEMENT=1); saved only inside its own experimental envelope.
    m5c_delivery: dict = field(default_factory=dict)
    # ETS-M46-RESOURCE-DISCOVERY-R1 isolated 1836 resource visibility and yearly hidden-deposit discovery
    # (game.history.resource_discovery). Empty dict = OFF (the default): nothing computed, saved or hashed. ON only by
    # an explicit isolated choice (resource_discovery=True, ETS_M46_RESOURCE_DISCOVERY=1) on the 1836 scenario; saved
    # only inside its own experimental envelope.
    m46_resources: dict = field(default_factory=dict)
    # ETS-M5B-B05-C08-R1 tax / social security comparison trial (game.economy.fiscal_trial). Empty dict = OFF (the
    # default): nothing computed, saved or hashed. ON only by a fixture given to the loader (fiscal_trial={...}).
    m5b_fiscal: dict = field(default_factory=dict)

    @classmethod
    def allocate(
        cls,
        n_countries: int,
        n_corps: int,
        n_markets: int,
        n_regions: int,
        n_buildings: int,
        n_pops: int,
        n_edges: int,
        max_routes: int = 64,
        max_escrows: int = 512,
        seed: int = 42,
        era: int = 5,
    ) -> "SimState":
        """Allocate all contiguous SoA arrays with fixed pool sizes."""
        state = cls(current_week=0, era=era, seed=seed, rng_state=seed, escrow_next_cargo_id=1)

        state.country_id = np.arange(n_countries, dtype=np.int32)
        state.country_tag = np.zeros(n_countries, dtype=np.int32)
        state.country_uid = np.arange(1, n_countries + 1, dtype=np.int64)
        state.next_country_uid = n_countries + 1
        state.country_treasury = np.zeros(n_countries, dtype=np.float64)
        state.country_investment_pool = np.zeros(n_countries, dtype=np.float64)
        state.country_loss_account = np.zeros(n_countries, dtype=np.float64)
        state.country_laws = np.full((n_countries, LAW_CATEGORY_COUNT), LAW_VALUE_UNSET, dtype=np.int16)
        state.country_laws[:, :LEGACY_LAW_SLOT_COUNT] = 0
        state.country_laws[:, LAW_SLOT_TRADE] = np.int16(TRADE_LAW_FREE_TRADE)
        state.country_bureaucracy = np.zeros(n_countries, dtype=np.float32)
        state.country_tax_level = np.full(n_countries, 2, dtype=np.int8)
        state.country_weekly_expense = np.zeros(n_countries, dtype=np.float64)
        state.country_net_balance = np.zeros(n_countries, dtype=np.float64)
        state.country_fiscal_balance_avg = np.zeros(n_countries, dtype=np.float64)
        state.country_construction_capacity = np.full(n_countries, 100.0, dtype=np.float64)
        state.country_construction_paused = np.zeros(n_countries, dtype=np.int8)
        state.country_emergency_supply_flag = np.zeros(n_countries, dtype=np.int8)
        state.country_ruling_ig_clout = np.full(n_countries, 0.50, dtype=np.float32)
        state.country_revolution_risk = np.full(n_countries, 0.15, dtype=np.float32)
        state.country_innovation_per_week = np.full(n_countries, 300.0, dtype=np.float64)
        state.country_active_tech_id = np.full(n_countries, -1, dtype=np.int16)
        state.country_tech_owned = np.zeros((n_countries, TECH_SLOT_COUNT), dtype=np.int8)
        state.country_tech_progress = np.zeros((n_countries, TECH_SLOT_COUNT), dtype=np.float64)
        state.country_launchpad_free_slots = np.full(n_countries, 2, dtype=np.int16)
        state.country_rocket_reliability = np.full(n_countries, 0.85, dtype=np.float32)
        state.country_enacting_law_id = np.full(n_countries, -1, dtype=np.int16)
        state.country_missions_launched = np.zeros(n_countries, dtype=np.int32)
        state.country_authority = np.full(n_countries, 200.0, dtype=np.float32)
        state.country_influence = np.full(n_countries, 300.0, dtype=np.float32)
        state.country_prestige = np.full(n_countries, 50.0, dtype=np.float64)
        state.country_ig_clout = np.zeros((n_countries, IG_COUNT), dtype=np.float32)
        state.country_ig_clout[:, :4] = 0.25
        state.country_ig_approval = np.zeros((n_countries, IG_COUNT), dtype=np.float32)
        state.country_institution_levels = np.zeros((n_countries, INSTITUTION_COUNT), dtype=np.int8)
        state.country_law_progress = np.zeros(n_countries, dtype=np.float32)
        state.country_enacting_law_option = np.full(n_countries, -1, dtype=np.int16)
        state.country_launchpad_lat_deg = np.full(n_countries, 28.5, dtype=np.float32)
        state.country_launchpad_mult = np.ones(n_countries, dtype=np.float32)
        state.country_subject_of = np.full(n_countries, -1, dtype=np.int32)
        state.country_subject_type = np.zeros(n_countries, dtype=np.int8)
        state.country_launch_experience = np.zeros(n_countries, dtype=np.int32)
        state.country_mission_exp = np.zeros((n_countries, 6), dtype=np.int32)
        state.country_budget_cut_weeks = np.zeros(n_countries, dtype=np.int16)
        state.country_milestone_research_bonus_weeks = np.zeros(n_countries, dtype=np.int16)
        state.country_milestone_influence_bonus_weeks = np.zeros(n_countries, dtype=np.int16)
        state.country_idx_to_code = [f"C{i}" for i in range(n_countries)]
        state.country_display_names = [f"Country {i}" for i in range(n_countries)]
        state.country_short_names = [f"Country {i}" for i in range(n_countries)]
        state.country_colors_hex = ["#38BDF8" for _ in range(n_countries)]
        state.country_launchpad_names = ["Launch Site" for _ in range(n_countries)]

        state.corp_id = np.arange(n_corps, dtype=np.int32)
        state.corp_hq_country_id = np.zeros(n_corps, dtype=np.int32)
        state.corp_capital = np.zeros(n_corps, dtype=np.float64)

        state.market_id = np.arange(n_markets, dtype=np.int32)
        state.market_owner_country_id = np.zeros(n_markets, dtype=np.int32)
        state.market_base_price = np.tile(GOOD_BASE_PRICES, (n_markets, 1)) if n_markets > 0 else np.zeros((0, GOOD_COUNT), dtype=np.float64)
        state.market_current_price = state.market_base_price.copy()
        state.market_prev_price = state.market_base_price.copy()
        state.market_buy_orders = np.zeros((n_markets, GOOD_COUNT), dtype=np.float64)
        state.market_sell_orders = np.zeros((n_markets, GOOD_COUNT), dtype=np.float64)
        state.market_inbound_general_supply = np.zeros((n_markets, GENERAL_GOOD_END), dtype=np.float64)

        state.region_id = np.arange(n_regions, dtype=np.int32)
        state.region_layer = np.zeros(n_regions, dtype=np.int8)
        state.region_node_type = np.zeros(n_regions, dtype=np.int8)
        state.region_owner_country_id = np.zeros(n_regions, dtype=np.int32)
        state.region_market_id = np.zeros(n_regions, dtype=np.int32)
        state.region_latitude = np.zeros(n_regions, dtype=np.float32)
        state.region_gravity_g = np.zeros(n_regions, dtype=np.float32)
        state.region_has_atmosphere = np.zeros(n_regions, dtype=np.int8)
        state.region_radiation = np.zeros(n_regions, dtype=np.float32)
        state.region_solar_flux = np.ones(n_regions, dtype=np.float32)
        state.region_turmoil = np.zeros(n_regions, dtype=np.float32)
        state.region_market_access = np.ones(n_regions, dtype=np.float32)
        state.region_base_power_load = np.zeros(n_regions, dtype=np.float64)
        state.region_base_heat_load = np.zeros(n_regions, dtype=np.float64)
        state.region_power_override = np.full(n_regions, -1.0, dtype=np.float64)
        state.region_emergency_power_reserve = np.zeros(n_regions, dtype=np.float64)
        state.region_max_battery_cap = np.zeros(n_regions, dtype=np.float64)
        state.region_prev_residual_power = np.zeros(n_regions, dtype=np.float64)
        state.region_local_goods = np.zeros((n_regions, LOCAL_GOOD_COUNT, 4), dtype=np.float64)
        for lg in range(LOCAL_GOOD_COUNT):
            state.region_local_goods[:, lg, 2] = GOOD_BASE_PRICES[57 + lg]
        state.region_stockpile = np.zeros((n_regions, STOCKPILE_COUNT), dtype=np.float64)
        state.region_stockpile_max = np.zeros((n_regions, STOCKPILE_COUNT), dtype=np.float64)
        state.region_weekly_deaths = np.zeros(n_regions, dtype=np.int32)
        state.region_edu_inst_lvl = np.ones(n_regions, dtype=np.int32)
        state.region_uni_levels = np.zeros(n_regions, dtype=np.int32)
        state.region_explored = np.ones(n_regions, dtype=np.int8)
        state.region_visual_xy = np.zeros((n_regions, 2), dtype=np.float32)
        state.region_orbit_radius = np.zeros(n_regions, dtype=np.float32)
        state.region_orbit_angle_deg = np.zeros(n_regions, dtype=np.float32)
        state.region_angular_speed_deg = np.zeros(n_regions, dtype=np.float32)
        state.region_independence_will = np.zeros(n_regions, dtype=np.float32)
        state.region_independence_cap = np.zeros(n_regions, dtype=np.float32)
        state.region_independence_quadrant = np.zeros(n_regions, dtype=np.int8)
        state.region_crisis_weeks = np.zeros(n_regions, dtype=np.int16)
        state.region_identity_c = np.full(n_regions, 10.0, dtype=np.float32)
        state.region_local_defense = np.full(n_regions, 15.0, dtype=np.float32)
        state.region_self_sufficiency_ema = np.full(n_regions, -1.0, dtype=np.float32)
        state.region_crisis_stage = np.zeros(n_regions, dtype=np.int8)
        state.region_display_names = [f"Region {i}" for i in range(n_regions)]
        state.region_parent_code = ["" for _ in range(n_regions)]
        state.bldg_display_names = [f"Building {i}" for i in range(n_buildings)]

        state.bldg_id = np.arange(n_buildings, dtype=np.int32)
        state.bldg_def_id = np.zeros(n_buildings, dtype=np.int16)
        state.bldg_region_id = np.zeros(n_buildings, dtype=np.int32)
        state.bldg_tier = np.zeros(n_buildings, dtype=np.int8)
        state.bldg_level = np.ones(n_buildings, dtype=np.int32)
        state.bldg_active_pms = np.zeros((n_buildings, 8), dtype=np.int16)
        state.bldg_owner_entity_id = np.zeros(n_buildings, dtype=np.int64)
        state.bldg_cash_reserve = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_max_reserve = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_reserved_cash = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_wage_rate = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_employment_ratio = np.ones(n_buildings, dtype=np.float32)
        state.bldg_efficiency = np.ones(n_buildings, dtype=np.float32)
        state.bldg_min_input_ratio = np.ones(n_buildings, dtype=np.float32)
        state.bldg_is_bankrupt = np.zeros(n_buildings, dtype=np.int8)
        state.bldg_prev_tick_actual_output = np.zeros((n_buildings, 4), dtype=np.float64)
        state.bldg_in_good_ids = np.full((n_buildings, 4), -1, dtype=np.int16)
        state.bldg_in_qty_per_lvl = np.zeros((n_buildings, 4), dtype=np.float64)
        state.bldg_out_good_ids = np.full((n_buildings, 4), -1, dtype=np.int16)
        state.bldg_out_qty_per_lvl = np.zeros((n_buildings, 4), dtype=np.float64)
        state.bldg_power_req_per_lvl = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_heat_gen_per_lvl = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_power_cap_per_lvl = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_thermal_cap_per_lvl = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_job_slots = np.zeros((n_buildings, PROFESSION_COUNT), dtype=np.int32)
        state.bldg_employed_by_prof = np.zeros((n_buildings, PROFESSION_COUNT), dtype=np.int32)
        state.bldg_submitted_in_qty = np.zeros((n_buildings, 4), dtype=np.float64)
        state.bldg_alloc_in_qty = np.zeros((n_buildings, 4), dtype=np.float64)
        state.bldg_revenue = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_input_cost = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_wages_paid = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_taxes_paid = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_expected_wages = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_expected_tax = np.zeros(n_buildings, dtype=np.float64)
        state.bldg_pm_last_changed_week = np.full(n_buildings, -12, dtype=np.int32)
        state.bldg_deficit_streak = np.zeros(n_buildings, dtype=np.int16)
        state.bldg_insolvent_streak = np.zeros(n_buildings, dtype=np.int16)
        state.bldg_throttle = np.ones(n_buildings, dtype=np.float32)
        state.bldg_anchor_uid = np.full(n_buildings, -1, dtype=np.int64)
        state.bldg_uid = np.arange(1, n_buildings + 1, dtype=np.int64)
        state.next_bldg_uid = n_buildings + 1
        state.bldg_anchor_kind = np.zeros(n_buildings, dtype=np.int8)

        state.pop_id = np.arange(n_pops, dtype=np.int32)
        state.pop_region_id = np.zeros(n_pops, dtype=np.int32)
        state.pop_profession = np.zeros(n_pops, dtype=np.int8)
        state.pop_culture = np.zeros(n_pops, dtype=np.int16)
        state.pop_religion = np.zeros(n_pops, dtype=np.int16)
        state.pop_generation = np.zeros(n_pops, dtype=np.int8)
        state.pop_residency_years = np.zeros(n_pops, dtype=np.float32)
        state.pop_anchor_uid = np.full(n_pops, -1, dtype=np.int64)
        state.pop_uid = np.arange(1, n_pops + 1, dtype=np.int64)
        state.next_pop_uid = n_pops + 1
        state.pop_anchor_kind = np.zeros(n_pops, dtype=np.int8)
        state.pop_size = np.zeros(n_pops, dtype=np.int32)
        state.pop_wealth = np.full(n_pops, 10.0, dtype=np.float32)
        state.pop_cash = np.zeros(n_pops, dtype=np.float64)
        state.pop_sol = np.full(n_pops, 10.0, dtype=np.float32)
        state.pop_literacy = np.full(n_pops, 0.7, dtype=np.float32)
        state.pop_radical_ratio = np.zeros(n_pops, dtype=np.float32)
        state.pop_loyalist_ratio = np.zeros(n_pops, dtype=np.float32)
        state.pop_weekly_deaths = np.zeros(n_pops, dtype=np.int32)
        state.pop_weekly_births = np.zeros(n_pops, dtype=np.int32)
        state.pop_basket_target_cost = np.zeros(n_pops, dtype=np.float64)
        state.pop_basket_spent = np.zeros(n_pops, dtype=np.float64)
        state.pop_basket_fulfillment = np.ones(n_pops, dtype=np.float64)
        state.pop_order_good_qty = np.zeros((n_pops, GOOD_COUNT), dtype=np.float64)
        state.pop_alloc_good_qty = np.zeros((n_pops, GOOD_COUNT), dtype=np.float64)

        state.edge_id = np.arange(n_edges, dtype=np.int32)
        state.edge_from_region = np.zeros(n_edges, dtype=np.int32)
        state.edge_to_region = np.zeros(n_edges, dtype=np.int32)
        state.edge_route_type = np.zeros(n_edges, dtype=np.int8)
        state.edge_delta_v = np.zeros(n_edges, dtype=np.float32)
        state.edge_transit_weeks = np.ones(n_edges, dtype=np.int16)
        state.edge_synodic_weeks = np.ones(n_edges, dtype=np.int16)
        state.edge_window_offset = np.zeros(n_edges, dtype=np.int16)
        state.edge_propellant_per_unit = np.zeros(n_edges, dtype=np.float32)
        state.edge_capacity_max = np.zeros(n_edges, dtype=np.float32)
        state.edge_capacity_used = np.zeros(n_edges, dtype=np.float32)

        state.route_id = np.arange(max_routes, dtype=np.int32)
        state.route_active = np.zeros(max_routes, dtype=np.int8)
        state.route_exporter_market = np.zeros(max_routes, dtype=np.int32)
        state.route_importer_market = np.zeros(max_routes, dtype=np.int32)
        state.route_edge_id = np.zeros(max_routes, dtype=np.int32)
        state.route_good_id = np.zeros(max_routes, dtype=np.int16)
        state.route_volume = np.zeros(max_routes, dtype=np.float64)
        state.route_transport_cost = np.zeros(max_routes, dtype=np.float64)
        state.route_export_tariff = np.zeros(max_routes, dtype=np.float64)
        state.route_import_tariff = np.zeros(max_routes, dtype=np.float64)
        state.route_deficit_streak = np.zeros(max_routes, dtype=np.int16)
        state.route_hop_edges = np.full((max_routes, MAX_ROUTE_HOPS), -1, dtype=np.int32)
        state.route_hop_count = np.zeros(max_routes, dtype=np.int8)
        state.route_origin_region = np.full(max_routes, -1, dtype=np.int32)
        state.route_dest_region = np.full(max_routes, -1, dtype=np.int32)

        state.escrow_cargo_id = np.zeros(max_escrows, dtype=np.int64)
        state.escrow_edge_id = np.full(max_escrows, -1, dtype=np.int32)
        state.escrow_origin_region = np.full(max_escrows, -1, dtype=np.int32)
        state.escrow_dest_region = np.full(max_escrows, -1, dtype=np.int32)
        state.escrow_buyer_entity_id = np.zeros(max_escrows, dtype=np.int64)
        state.escrow_seller_entity_id = np.zeros(max_escrows, dtype=np.int64)
        state.escrow_amount_money = np.zeros(max_escrows, dtype=np.float64)
        state.escrow_good_id = np.full(max_escrows, -1, dtype=np.int16)
        state.escrow_qty = np.zeros(max_escrows, dtype=np.float64)
        state.escrow_eta_week = np.zeros(max_escrows, dtype=np.int32)
        state.escrow_status = np.full(max_escrows, ESCROW_EMPTY, dtype=np.int8)
        state.escrow_path_edges = np.full((max_escrows, MAX_ROUTE_HOPS), -1, dtype=np.int32)
        state.escrow_path_len = np.ones(max_escrows, dtype=np.int8)
        state.escrow_current_hop = np.zeros(max_escrows, dtype=np.int8)
        state.escrow_waiting_window = np.zeros(max_escrows, dtype=np.int8)

        state.region_prod_buf = np.zeros((n_regions, GOOD_COUNT), dtype=np.float64)
        state.region_cons_buf = np.zeros((n_regions, GOOD_COUNT), dtype=np.float64)
        state.region_lost_buf = np.zeros((n_regions, GOOD_COUNT), dtype=np.float64)
        state.escrow_settled_count_by_region = np.zeros(n_regions, dtype=np.int32)
        state.region_reorder_req = np.zeros((n_regions, STOCKPILE_COUNT), dtype=np.float64)
        state.region_uid = np.arange(1, n_regions + 1, dtype=np.int64)  # loader replaces with permanent uids
        return state

    def snapshot_all_goods(self) -> np.ndarray:
        """Compute global inventory across all 66 goods (stockpiles + in-transit + prev_tick_actual_output)."""
        totals = np.zeros(GOOD_COUNT, dtype=np.float64)

        # 1) Stockpile (12 strategic + life-support tanks: goodId 47..58)
        if self.region_stockpile.shape[0] > 0:
            totals[STOCKPILE_OFFSET : STOCKPILE_OFFSET + STOCKPILE_COUNT] += np.sum(
                self.region_stockpile, axis=0
            )

        # 2) In-transit escrow cargos (status == ESCROW_IN_TRANSIT)
        for i in range(self.escrow_status.shape[0]):
            if self.escrow_status[i] == ESCROW_IN_TRANSIT:
                gid = int(self.escrow_good_id[i])
                if 0 <= gid < GOOD_COUNT:
                    totals[gid] += float(self.escrow_qty[i])

        # 3) General 47 goods carryover buffer (prev_tick_actual_output) + inbound general imports
        n_bldgs = self.bldg_out_good_ids.shape[0]
        for b in range(n_bldgs):
            for slot in range(4):
                gid = int(self.bldg_out_good_ids[b, slot])
                if 0 <= gid < GENERAL_GOOD_END:
                    totals[gid] += float(self.bldg_prev_tick_actual_output[b, slot])
        if self.market_inbound_general_supply.shape[0] > 0:
            totals[:GENERAL_GOOD_END] += np.sum(self.market_inbound_general_supply, axis=0)

        # 4) ETS-M45 relief pilot (ON only): delivered relief grain held for the relief service
        if self.m45_relief:
            from game.economy.relief_pilot import _good as _relief_good, relief_stock

            totals[_relief_good()] += relief_stock(self)

        return totals

    def total_system_money(self) -> float:
        """Sum all currency across Country, InvestmentPool, Corp, Buildings, Pops, and Escrows (P0 Spec 1 §6.2)."""
        total = 0.0
        total += float(np.sum(self.country_treasury))
        total += float(np.sum(self.country_investment_pool))
        total += float(np.sum(self.corp_capital))
        total += float(np.sum(self.bldg_cash_reserve))
        total += float(np.sum(self.bldg_reserved_cash))
        total += float(np.sum(self.pop_cash))
        in_transit = self.escrow_status == ESCROW_IN_TRANSIT
        if np.any(in_transit):
            total += float(np.sum(self.escrow_amount_money[in_transit]))
        for item in self.construction_queue:
            total += float(item.get("escrow_cash", 0.0))
        if self.m5b_settlement:
            # ETS-M5B settlement test (ON only): cash travelling with settlers who left their cohort and have not landed
            from game.space.settlement import cash_in_transit

            total += cash_in_transit(self)
        if self.m5b_fiscal:
            # B05/C08 comparison trial (ON only): the insurance funds
            from game.economy.fiscal_trial import fund_money

            total += fund_money(self)
        return total

    def compute_state_hash(self) -> str:
        """Compute deterministic SHA-256 hash over canonical little-endian SoA arrays."""
        h = hashlib.sha256()
        h.update(np.int32(self.current_week).tobytes())
        h.update(np.int8(self.era).tobytes())
        if self.research_frontier_cost_mult != 1.0:
            # Only hashed when used, so states without it (2035, M1) keep their existing hashes
            h.update(np.float64(self.research_frontier_cost_mult).tobytes())
        h.update(np.uint64(self.rng_state).tobytes())
        h.update(np.int64(self.escrow_next_cargo_id).tobytes())

        arrays = (
            self.country_treasury,
            self.country_investment_pool,
            self.country_loss_account,
            self.country_laws[:, :LEGACY_LAW_SLOT_COUNT],
            self.country_bureaucracy,
            self.country_tax_level,
            self.country_construction_paused,
            self.country_emergency_supply_flag,
            self.country_active_tech_id,
            self.country_tech_owned,
            self.country_tech_progress,
            self.country_enacting_law_id,
            self.country_missions_launched,
            self.country_prestige,
            self.country_ig_clout[:, :LEGACY_IG_COUNT],
            self.country_ig_approval[:, :LEGACY_IG_COUNT],
            self.country_law_progress,
            self.country_enacting_law_option,
            self.country_subject_of,
            self.country_subject_type,
            self.country_launch_experience,
            self.country_mission_exp,
            self.country_budget_cut_weeks,
            self.country_fiscal_balance_avg,
            self.region_explored,
            self.region_owner_country_id,
            self.region_market_id,
            self.region_independence_will,
            self.region_independence_cap,
            self.region_independence_quadrant,
            self.region_crisis_weeks,
            self.region_crisis_stage,
            self.region_identity_c,
            self.region_self_sufficiency_ema,
            self.corp_capital,
            self.market_current_price,
            self.market_prev_price,
            self.region_turmoil,
            self.region_market_access,
            self.region_emergency_power_reserve,
            self.region_prev_residual_power,
            self.region_local_goods,
            self.region_stockpile,
            self.region_weekly_deaths,
            self.bldg_level,
            self.bldg_active_pms,
            self.bldg_cash_reserve,
            self.bldg_reserved_cash,
            self.bldg_wage_rate,
            self.bldg_employment_ratio,
            self.bldg_efficiency,
            self.bldg_min_input_ratio,
            self.bldg_is_bankrupt,
            self.bldg_prev_tick_actual_output,
            self.bldg_employed_by_prof,
            self.bldg_pm_last_changed_week,
            self.bldg_deficit_streak,
            self.bldg_insolvent_streak,
            self.bldg_throttle,
            self.pop_region_id,
            self.pop_profession,
            self.pop_generation,
            self.pop_residency_years,
            self.pop_size,
            self.pop_wealth,
            self.pop_cash,
            self.pop_sol,
            self.pop_radical_ratio,
            self.pop_loyalist_ratio,
            self.pop_weekly_deaths,
            self.edge_capacity_used,
            self.route_active,
            self.route_volume,
            self.route_deficit_streak,
            self.route_hop_edges,
            self.route_hop_count,
            self.escrow_cargo_id,
            self.escrow_amount_money,
            self.escrow_good_id,
            self.escrow_qty,
            self.escrow_eta_week,
            self.escrow_status,
            self.escrow_path_edges,
            self.escrow_path_len,
            self.escrow_current_hop,
            self.escrow_waiting_window,
            self.market_inbound_general_supply,
        )
        for arr in arrays:
            c_arr = np.ascontiguousarray(arr)
            if c_arr.dtype.byteorder == ">":
                c_arr = c_arr.byteswap().newbyteorder("<")
            h.update(c_arr.tobytes())
        extra_laws = self.country_laws[:, LEGACY_LAW_SLOT_COUNT:]
        extra_ig = (self.country_ig_clout[:, LEGACY_IG_COUNT:], self.country_ig_approval[:, LEGACY_IG_COUNT:])
        if (
            (extra_laws != LAW_VALUE_UNSET).any()
            or any(a.any() for a in extra_ig)
            or self.country_institution_levels.any()
            or self.lawovr_region_uid.shape[0] > 0
        ):
            # M4-2 v4.2 politics; only hashed when used, so 1957/2035/M1 states keep their existing hashes.
            for arr in (extra_laws, *extra_ig, self.country_institution_levels, self.lawovr_region_uid, self.lawovr_slot,
                        self.lawovr_value, self.lawovr_authority, self.lawovr_basis, self.lawovr_since_week,
                        self.lawovr_until_week):
                h.update(np.ascontiguousarray(arr).tobytes())
        if (self.bldg_anchor_uid >= 0).any() or (self.pop_anchor_uid >= 0).any():
            # M42-005 anchors; only hashed when used, so anchor-less states keep their hashes.
            for arr in (self.bldg_anchor_uid, self.bldg_anchor_kind, self.pop_anchor_uid, self.pop_anchor_kind):
                h.update(np.ascontiguousarray(arr).tobytes())
        if int(self.pop_model_version) != 1:
            h.update(b"pop_model_version")
            h.update(np.int64(self.pop_model_version).tobytes())
            for arr in (self.country_uid, self.pop_uid, self.bldg_uid):
                h.update(np.ascontiguousarray(arr).astype("<i8").tobytes())
            h.update(np.asarray([self.next_country_uid, self.next_pop_uid, self.next_bldg_uid], dtype="<i8").tobytes())
        if self.pol21:
            # M4-2.1B/C runtime; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.politics.pol21 import hash_update

            hash_update(h, self)
        if self.m43_farm:
            # M4-3C pilot; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.economy.farm_pilot import hash_update as _farm_hash

            _farm_hash(h, self)
        if self.m44_treaty:
            # M4-4A treaty pilot; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.diplomacy.treaties import hash_update as _treaty_hash

            _treaty_hash(h, self)
        if self.m45_relief:
            # M4-5 relief pilot; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.economy.relief_pilot import hash_update as _relief_hash

            _relief_hash(h, self)
        if self.m5a_journal:
            # M5-A civilian journal; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.history.civil_journal import hash_update as _journal_hash

            _journal_hash(h, self)
        if self.m5b_settlement:
            # M5-B settlement test; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.space.settlement import hash_update as _settle_hash

            _settle_hash(h, self)
        if self.m5b_power:
            # M5-B power rules; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.economy.power_rules import hash_update as _power_hash

            _power_hash(h, self)
        if self.m5c_delivery:
            # M5-C delivery settlement; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.economy.delivery_settlement import hash_update as _delivery_hash

            _delivery_hash(h, self)
        if self.m46_resources:
            # M4-6 resource discovery; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.history.resource_discovery import hash_update as _resource_hash

            _resource_hash(h, self)
        if self.m5b_fiscal:
            # B05/C08 comparison trial; only hashed when switched on, so every OFF state keeps its existing hash.
            from game.economy.fiscal_trial import hash_update as _fiscal_hash

            _fiscal_hash(h, self)
        if self.province_uid.shape[0] > 0:
            # M4-1 geography; only hashed when a map is bound, so map-less states keep their hashes.
            # A03: the immutable map tables (area, centre, kind, state, map id) enter through their
            # verified fingerprint; jurisdiction (province -> region) and region uids are hashed directly.
            h.update(self.geo_static_hash.encode("ascii"))
            for arr in (self.region_uid, self.province_uid, self.province_region_id):
                h.update(np.ascontiguousarray(arr).astype(arr.dtype.newbyteorder("<")).tobytes())
            h.update(np.int64(self.next_region_uid).tobytes())
        if (
            self.active_missions
            or self.global_milestones
            or self.country_milestones
            or self.country_completed_missions
            or self.lease_treaties
            or self.independence_crises
            or self.construction_queue
        ):
            meta_blob = json.dumps(
                {
                    "missions": self.active_missions,
                    "milestones": self.global_milestones,
                    "country_milestones": self.country_milestones,
                    "country_completed_missions": self.country_completed_missions,
                    "leases": self.lease_treaties,
                    "crises": self.independence_crises,
                    "construction": self.construction_queue,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            h.update(meta_blob)
        return h.hexdigest()
