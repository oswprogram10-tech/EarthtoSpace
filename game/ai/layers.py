"""M2 Hierarchical National AI evaluation layers L1..L4 (P0 Spec 3 §3)."""

from __future__ import annotations

import math

from game.ai.determinism import hash_uint64
from game.ai.profiles import (
    MISSION_CATALOG,
    MODULE_SPECS,
    RLV_TECH_IDX,
    TECH_CATALOG,
    CountryAIProfile,
)
from game.core.commands import (
    PRIORITY_L1,
    PRIORITY_L2,
    PRIORITY_L3,
    PRIORITY_L4,
    BuildModuleCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    Command,
    LaunchMissionCommand,
    OpenTradeRouteCommand,
    SafetyMode,
    SelectTechCommand,
    SetTaxRateCommand,
    StartLawCommand,
)
from game.core.constants import (
    GOOD_ID_BY_CODE,
    LOCAL_ELECTRICITY,
    LOCAL_OXYGEN,
    LOCAL_THERMAL,
    LOCAL_WATER,
    MARKET_GOOD_COUNT,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
)
from game.core.snapshot import StateSnapshot

# Space life-support critical local resource -> emergency module mapping
_SPACE_RESOURCE_MODULES: tuple[tuple[int, int, str], ...] = (
    (LOCAL_OXYGEN, 10, "life_support"),
    (LOCAL_WATER, 11, "life_support"),
    (LOCAL_THERMAL, -1, "radiator"),
    (LOCAL_ELECTRICITY, -1, "solar_array"),
)

# Strategic goods checked by L1 emergency supply flag (< 15% storage)
_STRATEGIC_EMERGENCY_GOODS: tuple[int, ...] = (
    GOOD_ID_BY_CODE["goods.water_ice"],
    GOOD_ID_BY_CODE["goods.packaged_food"],
    GOOD_ID_BY_CODE["goods.grain"],
    GOOD_ID_BY_CODE["goods.nuclear_fuel"],
)


def _find_connecting_market(snapshot: StateSnapshot, my_market: int, my_country: int) -> int:
    """Find a connected foreign market across LogisticsEdges for trade route proposals."""
    n_edges = snapshot.edge_from_region.shape[0]
    for e in range(n_edges):
        if float(snapshot.edge_capacity_max[e]) <= 0.0:
            continue
        r_a = int(snapshot.edge_from_region[e])
        r_b = int(snapshot.edge_to_region[e])
        m_a = int(snapshot.region_market_id[r_a])
        m_b = int(snapshot.region_market_id[r_b])
        if m_a == my_market and m_b != my_market:
            return m_b
        if m_b == my_market and m_a != my_market:
            return m_a
    # Fallback: any other market owned by another country
    for m in range(snapshot.market_owner_country_id.shape[0]):
        if m != my_market and int(snapshot.market_owner_country_id[m]) != my_country:
            return m
    return -1


def _has_connecting_edge(snapshot: StateSnapshot, m_a: int, m_b: int) -> bool:
    if m_a == m_b:
        return False
    for e in range(snapshot.edge_from_region.shape[0]):
        if float(snapshot.edge_capacity_max[e]) <= 0.0:
            continue
        ma = int(snapshot.region_market_id[int(snapshot.edge_from_region[e])])
        mb = int(snapshot.region_market_id[int(snapshot.edge_to_region[e])])
        if (ma == m_a and mb == m_b) or (ma == m_b and mb == m_a):
            return True
    return False


def _is_space_node_in_crisis(snapshot: StateSnapshot, r: int) -> bool:
    if snapshot.region_has_atmosphere[r] != 0:
        return False
    for lg_idx, sp_idx, _ in _SPACE_RESOURCE_MODULES:
        if float(snapshot.region_local_goods[r, lg_idx, 3]) > 0.05:
            return True
        if sp_idx >= 0:
            cap = float(snapshot.region_stockpile_max[r, sp_idx])
            if cap > 0.0 and (float(snapshot.region_stockpile[r, sp_idx]) / cap) < 0.20:
                return True
    return False


def evaluate_l1_emergency(snapshot: StateSnapshot, country_id: int) -> list[Command]:
    """L1 Emergency Response (1w): space life-support crisis, <15% reserve, bankruptcy guard."""
    cmds: list[Command] = []
    n_regions = snapshot.region_ids.shape[0]
    n_bldgs = snapshot.bldg_ids.shape[0]

    for r in range(n_regions):
        if int(snapshot.region_owner_country_id[r]) != country_id:
            continue

        # 1) Space node life-support crisis
        if snapshot.region_has_atmosphere[r] == 0:
            deficient_modules: list[str] = []
            for lg_idx, sp_idx, mod_id in _SPACE_RESOURCE_MODULES:
                def_ratio = float(snapshot.region_local_goods[r, lg_idx, 3])
                low_reserve = False
                if sp_idx >= 0:
                    cap = float(snapshot.region_stockpile_max[r, sp_idx])
                    if cap > 0.0 and (float(snapshot.region_stockpile[r, sp_idx]) / cap) < 0.20:
                        low_reserve = True
                if def_ratio > 0.05 or low_reserve:
                    # Prefer space_reactor if solar_array isn't present on this site
                    chosen_mod = mod_id
                    if mod_id == "solar_array":
                        has_solar = any(
                            int(snapshot.bldg_region_id[b]) == r and snapshot.bldg_keys[b] == "solar_array"
                            for b in range(n_bldgs)
                        )
                        if not has_solar:
                            chosen_mod = "space_reactor"
                    if chosen_mod not in deficient_modules:
                        deficient_modules.append(chosen_mod)

            if deficient_modules:
                # Throttle Tier 3 industry on site r to 50%
                for b in range(n_bldgs):
                    if (
                        int(snapshot.bldg_region_id[b]) == r
                        and int(snapshot.bldg_tier[b]) == TIER_INDUSTRY
                        and float(snapshot.bldg_throttle[b]) > 0.55
                    ):
                        cmds.append(
                            ChangePMCommand(
                                country_id=country_id,
                                facility_id=b,
                                target_pm_id="pm.tier3_throttle_50",
                                priority=PRIORITY_L1,
                            )
                        )
                # Force emergency LS module at priority_slot = 0
                for mod_id in deficient_modules:
                    has_slot = any(
                        int(snapshot.bldg_region_id[b]) == r and snapshot.bldg_keys[b] == mod_id
                        for b in range(n_bldgs)
                    )
                    if has_slot:
                        cmds.append(
                            BuildModuleCommand(
                                country_id=country_id,
                                site_id=r,
                                module_type_id=mod_id,
                                priority_slot=0,
                                priority=PRIORITY_L1,
                            )
                        )

        # 2) Strategic stockpile < 15% emergency procurement flag
        my_market = int(snapshot.region_market_id[r])
        for gid in _STRATEGIC_EMERGENCY_GOODS:
            sp_idx = gid - STOCKPILE_OFFSET
            cap = float(snapshot.region_stockpile_max[r, sp_idx])
            if cap > 0.0 and (float(snapshot.region_stockpile[r, sp_idx]) / cap) < 0.15:
                src_m = _find_connecting_market(snapshot, my_market, country_id)
                if src_m >= 0:
                    cmds.append(
                        OpenTradeRouteCommand(
                            country_id=country_id,
                            source_market=src_m,
                            target_market=my_market,
                            good_id=gid,
                            is_import=True,
                            is_emergency=True,
                            priority=PRIORITY_L1,
                        )
                    )
                    break

    # 3) Fiscal bankruptcy guard
    treasury = float(snapshot.country_treasury[country_id])
    net_bal = float(snapshot.country_net_balance[country_id])
    if treasury < 0.0 and net_bal < 0.0:
        cur_tax = int(snapshot.country_tax_level[country_id])
        rad = float(snapshot.country_radical_ratio[country_id])
        new_tax = min(cur_tax + 1, 4) if rad < 0.35 else cur_tax
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=new_tax,
                pause_construction=True,
                priority=PRIORITY_L1,
            )
        )

    return cmds


def _labor_availability_factor(snapshot: StateSnapshot, region_idx: int, req_jobs: dict[int, int]) -> float:
    if not req_jobs:
        return 1.0
    min_ratio = 1.0
    for prof_id, demand in req_jobs.items():
        if demand <= 0:
            continue
        avail = float(snapshot.region_qualified_labor[region_idx, prof_id])
        ratio = avail / float(demand)
        if ratio < min_ratio:
            min_ratio = ratio
    return max(0.2, min(1.0, min_ratio))


def evaluate_l2_economy(
    snapshot: StateSnapshot,
    country_id: int,
    profile: CountryAIProfile,
) -> list[Command]:
    """L2 Economic Operations (4w): build_score construction, PM switching, TradeRoute open/close."""
    cmds: list[Command] = []
    n_regions = snapshot.region_ids.shape[0]
    n_bldgs = snapshot.bldg_ids.shape[0]
    n_markets = snapshot.market_owner_country_id.shape[0]

    # Restore throttled Tier 3 buildings when space node is healthy again
    for r in range(n_regions):
        if int(snapshot.region_owner_country_id[r]) != country_id:
            continue
        if snapshot.region_has_atmosphere[r] == 0 and not _is_space_node_in_crisis(snapshot, r):
            for b in range(n_bldgs):
                if (
                    int(snapshot.bldg_region_id[b]) == r
                    and int(snapshot.bldg_tier[b]) == TIER_INDUSTRY
                    and float(snapshot.bldg_throttle[b]) < 0.99
                ):
                    cmds.append(
                        ChangePMCommand(
                            country_id=country_id,
                            facility_id=b,
                            target_pm_id="pm.tier3_normal_100",
                            priority=PRIORITY_L2,
                        )
                    )

    # 1) BuildModuleCommand via build_score
    treasury = float(snapshot.country_treasury[country_id])
    paused = snapshot.country_construction_paused[country_id] == 1
    constr_cap = float(snapshot.country_construction_capacity[country_id])

    if not paused and constr_cap > 0.0:
        best_score = 0.0
        best_tie = 0
        best_candidate: tuple[int, str] | None = None

        for r in range(n_regions):
            if int(snapshot.region_owner_country_id[r]) != country_id:
                continue
            m = int(snapshot.region_market_id[r])
            is_space = snapshot.region_has_atmosphere[r] == 0

            for b in range(n_bldgs):
                if int(snapshot.bldg_region_id[b]) != r:
                    continue
                mod_key = snapshot.bldg_keys[b]
                spec = MODULE_SPECS.get(mod_key)
                if spec is None:
                    continue
                if spec.space_only and not is_space:
                    continue
                if spec.earth_only and is_space:
                    continue
                if treasury <= 8.0 * spec.weekly_construction_cost:
                    continue

                gid = spec.primary_good_id
                if gid < MARKET_GOOD_COUNT:
                    p_base = float(snapshot.market_base_price[m, gid])
                    p_curr = float(snapshot.market_current_price[m, gid])
                else:
                    lg = gid - 57
                    p_base = float(snapshot.market_base_price[m, gid])
                    p_curr = float(snapshot.region_local_goods[r, lg, 2])
                price_ratio = (p_curr / p_base) if p_base > 0.0 else 1.0

                cur_profit = float(snapshot.bldg_revenue[b] - snapshot.bldg_input_cost[b] - snapshot.bldg_wages_paid[b])
                expected_profit = max(spec.base_expected_profit, cur_profit)
                strat_w = profile.module_weights.get(mod_key, 1.0)
                labor_f = _labor_availability_factor(snapshot, r, spec.required_jobs)
                score = (price_ratio - 0.95) * max(1.0, expected_profit) * strat_w * labor_f

                tie = hash_uint64(snapshot.world_seed, country_id, snapshot.current_week + b, 2)
                if score > best_score or (score > 0.0 and score == best_score and tie > best_tie):
                    best_score = score
                    best_tie = tie
                    best_candidate = (r, mod_key)

        if best_candidate is not None:
            cmds.append(
                BuildModuleCommand(
                    country_id=country_id,
                    site_id=best_candidate[0],
                    module_type_id=best_candidate[1],
                    priority_slot=1,
                    priority=PRIORITY_L2,
                )
            )

    # 2) PM Upgrade / Downgrade evaluation
    for b in range(n_bldgs):
        r = int(snapshot.bldg_region_id[b])
        if int(snapshot.region_owner_country_id[r]) != country_id:
            continue
        if int(snapshot.bldg_level[b]) <= 0:
            continue

        m = int(snapshot.region_market_id[r])
        cur_pm = int(snapshot.bldg_active_pms[b, 0])
        rev = float(snapshot.bldg_revenue[b])
        in_cost = float(snapshot.bldg_input_cost[b])
        wages = float(snapshot.bldg_wages_paid[b])
        cur_profit = rev - in_cost - wages
        streak = int(snapshot.bldg_deficit_streak[b])

        # Downgrade rollback ignores 12w cooldown after 8 consecutive deficit weeks
        if cur_pm == 1 and streak >= 8:
            exp_basic_profit = (rev / 1.35) - (in_cost / 1.60) - wages
            if exp_basic_profit > 0.0 and exp_basic_profit > cur_profit:
                cmds.append(
                    ChangePMCommand(
                        country_id=country_id,
                        facility_id=b,
                        target_pm_id="pm.basic",
                        priority=PRIORITY_L2,
                    )
                )
                continue

        # Upgrade requires +15% expected profit, all inputs < 1.35 price ratio, and 12w cooldown
        if cur_pm == 0 and (snapshot.current_week - int(snapshot.bldg_pm_last_changed_week[b])) >= 12:
            if cur_profit > 0.0:
                exp_new_profit = (rev * 1.35) - (in_cost * 1.60) - wages
                if exp_new_profit >= cur_profit * 1.15:
                    inputs_cheap = True
                    for slot in range(4):
                        gid = int(snapshot.bldg_in_good_ids[b, slot])
                        if 0 <= gid < MARKET_GOOD_COUNT:
                            pb = float(snapshot.market_base_price[m, gid])
                            pc = float(snapshot.market_current_price[m, gid])
                            if pb > 0.0 and (pc / pb) >= 1.35:
                                inputs_cheap = False
                                break
                    if inputs_cheap:
                        cmds.append(
                            ChangePMCommand(
                                country_id=country_id,
                                facility_id=b,
                                target_pm_id="pm.advanced",
                                priority=PRIORITY_L2,
                            )
                        )

    # 3) TradeRoute Close & Open evaluation
    my_markets = [m for m in range(n_markets) if int(snapshot.market_owner_country_id[m]) == country_id]
    my_market_set = set(my_markets)
    active_routes_count = 0

    for tr in range(snapshot.route_active.shape[0]):
        if snapshot.route_active[tr] != 1:
            continue
        imp_m = int(snapshot.route_importer_market[tr])
        exp_m = int(snapshot.route_exporter_market[tr])
        if imp_m in my_market_set or exp_m in my_market_set:
            if imp_m in my_market_set:
                active_routes_count += 1
            if int(snapshot.route_deficit_streak[tr]) >= 8 or float(snapshot.route_volume[tr]) < 0.5:
                cmds.append(
                    CloseTradeRouteCommand(
                        country_id=country_id,
                        route_id=tr,
                        priority=PRIORITY_L2,
                    )
                )

    max_routes = 5 + int(max(0.0, float(snapshot.country_bureaucracy[country_id])) // 20.0)
    if active_routes_count < max_routes and my_markets:
        best_margin = 0.0
        best_trade: tuple[int, int, int, bool] | None = None

        for my_m in my_markets:
            for other_m in range(n_markets):
                if other_m == my_m or not _has_connecting_edge(snapshot, my_m, other_m):
                    continue
                for gid in range(47, MARKET_GOOD_COUNT):
                    p_base = float(snapshot.market_base_price[my_m, gid])
                    if p_base <= 0.0:
                        continue
                    p_my = float(snapshot.market_current_price[my_m, gid])
                    p_oth = float(snapshot.market_current_price[other_m, gid])
                    ratio = p_my / p_base

                    # Check duplicate active route
                    already_open = False
                    for tr in range(snapshot.route_active.shape[0]):
                        if snapshot.route_active[tr] == 1 and int(snapshot.route_good_id[tr]) == gid:
                            if (
                                (int(snapshot.route_exporter_market[tr]) == other_m and int(snapshot.route_importer_market[tr]) == my_m)
                                or (int(snapshot.route_exporter_market[tr]) == my_m and int(snapshot.route_importer_market[tr]) == other_m)
                            ):
                                already_open = True
                                break
                    if already_open:
                        continue

                    if ratio > 1.25:
                        margin = p_my - p_oth
                        if margin > 0.05 * p_base and margin > best_margin:
                            best_margin = margin
                            best_trade = (other_m, my_m, gid, True)
                    elif ratio < 0.80:
                        margin = p_oth - p_my
                        if margin > 0.05 * p_base and margin > best_margin:
                            best_margin = margin
                            best_trade = (my_m, other_m, gid, False)

        if best_trade is not None:
            cmds.append(
                OpenTradeRouteCommand(
                    country_id=country_id,
                    source_market=best_trade[0],
                    target_market=best_trade[1],
                    good_id=best_trade[2],
                    is_import=best_trade[3],
                    is_emergency=(snapshot.country_emergency_supply_flag[country_id] == 1),
                    priority=PRIORITY_L2,
                )
            )

    return cmds


def evaluate_l3_policy(snapshot: StateSnapshot, country_id: int) -> list[Command]:
    """L3 National Policy (12w): tax rate bands and M2 law enactment."""
    cmds: list[Command] = []
    treasury = float(snapshot.country_treasury[country_id])
    expense = float(snapshot.country_weekly_expense[country_id])
    net_bal = float(snapshot.country_net_balance[country_id])
    cur_tax = int(snapshot.country_tax_level[country_id])
    rad = float(snapshot.country_radical_ratio[country_id])
    paused = snapshot.country_construction_paused[country_id] == 1

    # 1) Tax level adjustment
    if expense > 0.0 and treasury > 26.0 * expense and rad > 0.20 and cur_tax > 1:
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=max(1, cur_tax - 1),
                pause_construction=False if paused else None,
                priority=PRIORITY_L3,
            )
        )
    elif expense > 0.0 and treasury < 8.0 * expense and net_bal < 0.0 and cur_tax < 4:
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=min(4, cur_tax + 1),
                priority=PRIORITY_L3,
            )
        )
    elif paused and treasury > 0.0 and net_bal >= 0.0:
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=cur_tax,
                pause_construction=False,
                priority=PRIORITY_L3,
            )
        )

    # 2) Law enactment (clout >= 40% & revolution_risk < 50%)
    clout = float(snapshot.country_ruling_ig_clout[country_id])
    rev_risk = float(snapshot.country_revolution_risk[country_id])
    enacting = int(snapshot.country_enacting_law_id[country_id])
    if enacting < 0 and clout >= 0.40 and rev_risk < 0.50:
        space_rad = float(snapshot.country_space_radical_ratio[country_id])
        space_nodes = sum(
            1
            for r in range(snapshot.region_ids.shape[0])
            if int(snapshot.region_owner_country_id[r]) == country_id and snapshot.region_has_atmosphere[r] == 0
        )
        rlv_owned = int(snapshot.country_tech_owned[country_id, RLV_TECH_IDX]) == 1

        if space_rad > 0.25 and int(snapshot.country_laws[country_id, 2]) != 2:
            cmds.append(StartLawCommand(country_id=country_id, law_id="law.public_life_support", priority=PRIORITY_L3))
        elif space_nodes >= 2 and rlv_owned and int(snapshot.country_laws[country_id, 3]) != 1:
            cmds.append(StartLawCommand(country_id=country_id, law_id="law.ppp_space_consortium", priority=PRIORITY_L3))

    return cmds


def evaluate_l4_strategy(
    snapshot: StateSnapshot,
    country_id: int,
    profile: CountryAIProfile,
) -> list[Command]:
    """L4 National Strategy (52w): tech_score research selection and mission launch safety modes."""
    cmds: list[Command] = []

    # 1) Tech selection when no active research
    if int(snapshot.country_active_tech_id[country_id]) < 0:
        innov = max(1.0, float(snapshot.country_innovation_per_week[country_id]))
        best_tech_score = -1.0
        best_tech_id: str | None = None

        for tech in TECH_CATALOG:
            if int(snapshot.country_tech_owned[country_id, tech.idx]) == 1:
                continue
            if tech.era > snapshot.era:
                continue
            prereqs_met = all(
                int(snapshot.country_tech_owned[country_id, pre]) == 1 for pre in tech.prerequisites
            )
            if not prereqs_met:
                continue

            cost_ratio = tech.cost / innov
            era_urgency = 1.25 if tech.era <= snapshot.era else 0.8
            track_w = profile.track_weights.get(tech.track, 1.0)
            bottleneck_bonus = 1.5 if tech.unblocks_pm else 1.0
            score = (1.0 / max(1e-6, cost_ratio)) * era_urgency * track_w * bottleneck_bonus

            if score > best_tech_score:
                best_tech_score = score
                best_tech_id = tech.tech_id

        if best_tech_id is not None:
            cmds.append(SelectTechCommand(country_id=country_id, tech_id=best_tech_id, priority=PRIORITY_L4))

    # 2) Space mission launch mode control
    free_slots = int(snapshot.country_launchpad_free_slots[country_id])
    treasury = float(snapshot.country_treasury[country_id])
    reliability = float(snapshot.country_rocket_reliability[country_id])
    launched = int(snapshot.country_missions_launched[country_id])

    if free_slots > 0 and launched < len(MISSION_CATALOG):
        mission = MISSION_CATALOG[launched]
        if snapshot.era >= mission.min_era and treasury > mission.cost:
            if mission.is_manned:
                # Mandatory Safety First for all manned missions (P0 Spec 3 §3.4)
                safety_mode = SafetyMode.SAFETY_FIRST
            else:
                rival_close = any(
                    rc != country_id and rm == mission.mission_id and reta <= 12
                    for rc, rm, reta in snapshot.rival_milestones
                )
                if rival_close and reliability >= 0.75:
                    safety_mode = SafetyMode.RUSH
                else:
                    safety_mode = SafetyMode.STANDARD

            cmds.append(
                LaunchMissionCommand(
                    country_id=country_id,
                    mission_id=mission.mission_id,
                    safety_mode=safety_mode,
                    priority=PRIORITY_L4,
                )
            )

    return cmds
