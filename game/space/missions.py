"""M2 launch agency preview, deterministic mission execution, exploration, and milestones."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.commands import LaunchMissionCommand, SafetyMode
from game.core.constants import (
    EXP_CREWED,
    EXP_DEEP_SPACE,
    EXP_DOCKING,
    EXP_LANDING,
    EXP_LAUNCH,
    EXP_SATELLITE,
    LAW_SLOT_SPACE,
    STOCKPILE_OFFSET,
    compute_latitude_multiplier_deg,
    compute_latitude_multiplier_rad,
)
from game.core.rng import splitmix64_next
from game.core.state import SimState
from game.space.leases import get_best_launch_site_for_country, is_country_authorized_for_launch_site
from game.space.tech import get_country_launch_cost_mult


@dataclass(frozen=True, slots=True)
class MissionDefinition:
    """Static specification for a launch/exploration mission."""

    mission_id: str
    name: str
    base_cost: float
    base_propellants: float
    duration_weeks: int
    base_reliability: float
    prestige_reward: float
    is_manned: bool
    default_target_code: str
    milestone_id: str | None = None
    min_era: int = 4
    required_milestones: tuple[str, ...] = ()
    base_modules: float = 2.0  # TODO(balance): spacecraft_modules consumed per launch
    required_techs: tuple[int, ...] = ()
    exp_category: int = EXP_LAUNCH
    min_domain_exp: tuple[tuple[int, int], ...] = ()


MISSION_SPECS: dict[str, MissionDefinition] = {
    "mission.sounding_rocket": MissionDefinition(
        "mission.sounding_rocket", "아궤도 관측 로켓", 800.0, 20.0, 2, 0.94, 10.0, False, "earth_leo_hub", None,
        min_era=4, base_modules=1.0, exp_category=EXP_LAUNCH,
    ),
    "mission.geo_comms_sat": MissionDefinition(
        "mission.geo_comms_sat", "GEO 광역 통신 위성망", 2000.0, 45.0, 4, 0.90, 20.0, False, "earth_geo_station", "milestone.geo_network",
        min_era=4, base_modules=2.5, exp_category=EXP_SATELLITE,
    ),
    "mission.orbital_module_launch": MissionDefinition(
        "mission.orbital_module_launch", "LEO 정거장 모듈 증설 발사", 3200.0, 75.0, 5, 0.89, 25.0, False, "earth_leo_hub", "milestone.leo_expansion",
        min_era=4, base_modules=4.0, exp_category=EXP_DOCKING,
    ),
    "mission.lunar_polar_probe": MissionDefinition(
        "mission.lunar_polar_probe", "달 남극 자원 탐사선", 3500.0, 80.0, 6, 0.87, 35.0, False, "luna_shackleton", "milestone.lunar_survey",
        min_era=4, base_modules=3.0, exp_category=EXP_DEEP_SPACE,
    ),
    "mission.lunar_crewed_landing": MissionDefinition(
        "mission.lunar_crewed_landing", "달 유인 기지 순환 수송", 8000.0, 140.0, 8, 0.88, 60.0, True, "luna_shackleton", "milestone.lunar_crewed",
        min_era=4, base_modules=6.0, exp_category=EXP_LANDING,
    ),
    "mission.neo_survey_probe": MissionDefinition(
        "mission.neo_survey_probe", "근지구 소행성(베누) 심우주 탐사", 5000.0, 110.0, 8, 0.85, 70.0, False, "neo_bennu", "milestone.neo_exploration",
        min_era=5, base_modules=4.0, exp_category=EXP_DEEP_SPACE,
    ),
    "mission.mars_crewed_outpost": MissionDefinition(
        "mission.mars_crewed_outpost", "화성 아카디아 유인 보급선", 15000.0, 240.0, 14, 0.86, 120.0, True, "mars_arcadia", "milestone.mars_supply",
        min_era=5, base_modules=10.0, exp_category=EXP_LANDING,
    ),
}

MILESTONE_DEFS: tuple[tuple[str, str, tuple[float, float, float]], ...] = (
    ("milestone.leo_expansion", "LEO 궤도 정거장 상업 확장", (40.0, 25.0, 10.0)),
    ("milestone.geo_network", "정지궤도(GEO) 물류·통신 허브 구축", (50.0, 30.0, 15.0)),
    ("milestone.lunar_survey", "달 남극 영구음영 얼음 정밀 탐사", (60.0, 35.0, 20.0)),
    ("milestone.lunar_crewed", "달 유인 전초기지 정기 수송 달성", (80.0, 45.0, 25.0)),
    ("milestone.neo_exploration", "근지구 소행성(베누) 심우주 첫 탐사", (100.0, 60.0, 30.0)),
    ("milestone.mars_supply", "화성 아카디아 유인 전초기지 정기 보급", (140.0, 80.0, 40.0)),
)

# M3 1957 Space Race historic missions & milestones (Master Plan §8.1.2, P0-03 & P0-04)
M3_MISSION_SPECS: dict[str, MissionDefinition] = {
    "mission.first_satellite": MissionDefinition(
        "mission.first_satellite", "최초 인공위성 궤도 진입", 4500.0, 45.0, 6, 0.62, 40.0, False, "earth_leo_hub", "milestone.first_satellite",
        min_era=4, required_milestones=(), base_modules=2.0, required_techs=(0,), exp_category=EXP_SATELLITE,
    ),
    "mission.first_crewed_orbit": MissionDefinition(
        "mission.first_crewed_orbit", "최초 유인 궤도 비행", 24000.0, 90.0, 10, 0.56, 60.0, True, "earth_leo_hub", "milestone.first_crewed_orbit",
        min_era=4, required_milestones=("milestone.first_satellite",), base_modules=4.5, required_techs=(0, 1), exp_category=EXP_CREWED,
    ),
    "mission.first_deep_space_probe": MissionDefinition(
        "mission.first_deep_space_probe", "최초 화성·심우주 무인 탐사", 36000.0, 120.0, 16, 0.55, 70.0, False, "mars_arcadia", "milestone.first_deep_space_probe",
        min_era=4, required_milestones=("milestone.first_satellite",), base_modules=6.0, required_techs=(0, 3, 5), exp_category=EXP_DEEP_SPACE,
    ),
    "mission.first_orbital_station": MissionDefinition(
        "mission.first_orbital_station", "최초 영구 궤도 정거장 가동", 55000.0, 180.0, 16, 0.56, 85.0, True, "earth_leo_hub", "milestone.first_orbital_station",
        min_era=4, required_milestones=("milestone.first_crewed_orbit",), base_modules=9.0, required_techs=(0, 3, 4), exp_category=EXP_DOCKING,
    ),
    "mission.first_lunar_landing": MissionDefinition(
        "mission.first_lunar_landing", "최초 달 유인 착륙", 140000.0, 340.0, 20, 0.46, 100.0, True, "luna_shackleton", "milestone.first_lunar_landing",
        min_era=4,
        required_milestones=("milestone.first_crewed_orbit", "milestone.first_orbital_station", "milestone.first_deep_space_probe"),
        base_modules=18.0,
        required_techs=(0, 1, 2, 3, 4, 5),
        exp_category=EXP_LANDING,
        min_domain_exp=((EXP_CREWED, 2), (EXP_DOCKING, 1), (EXP_DEEP_SPACE, 1)),
    ),
}

M3_MILESTONE_DEFS: tuple[tuple[str, str, tuple[float, float, float]], ...] = (
    ("milestone.first_satellite", "최초 인공위성 발사", (150.0, 75.0, 37.5)),
    ("milestone.first_crewed_orbit", "최초 유인 궤도 비행", (200.0, 100.0, 50.0)),
    ("milestone.first_lunar_landing", "최초 달 유인 착륙", (400.0, 200.0, 100.0)),
    ("milestone.first_deep_space_probe", "최초 화성·심우주 무인 탐사", (250.0, 125.0, 62.5)),
    ("milestone.first_orbital_station", "최초 영구 궤도 정거장 가동", (300.0, 150.0, 75.0)),
)

ALL_MISSION_SPECS: dict[str, MissionDefinition] = {**MISSION_SPECS, **M3_MISSION_SPECS}

MILESTONE_NAME_BY_ID: dict[str, str] = {m[0]: m[1] for m in (*MILESTONE_DEFS, *M3_MILESTONE_DEFS)}
MILESTONE_REWARDS_BY_ID: dict[str, tuple[float, float, float]] = {m[0]: m[2] for m in (*MILESTONE_DEFS, *M3_MILESTONE_DEFS)}


@dataclass(frozen=True, slots=True)
class LaunchPreview:
    """Computed preview numbers for UI Launch Dashboard & execution."""

    mission_id: str
    mission_name: str
    safety_mode: str
    launch_site_id: int
    launch_site_name: str
    latitude_mult: float
    reliability: float
    cash_cost: float
    propellant_cost: float
    duration_weeks: int
    prestige_reward: float
    is_manned: bool
    site_authorized: bool = True
    module_cost: float = 2.0
    prerequisites_met: bool = True


def can_country_launch_mission(state: SimState, country_idx: int, mission_id: str) -> tuple[bool, str]:
    """Validate era, own techs, own milestone heritage & domain experience identically for player and AI (P0-04)."""
    spec = ALL_MISSION_SPECS.get(mission_id)
    if spec is None:
        return False, "UNKNOWN_MISSION"
    if not (0 <= country_idx < state.country_id.shape[0]):
        return False, "INVALID_COUNTRY"
    if int(state.era) < int(spec.min_era):
        return False, f"ERA_LOCKED:{spec.min_era}"

    for tid in spec.required_techs:
        if state.country_tech_owned.shape[1] > tid and int(state.country_tech_owned[country_idx, tid]) == 0:
            return False, f"MISSING_TECH:{tid}"

    c_tag = (
        state.country_idx_to_code[country_idx]
        if country_idx < len(state.country_idx_to_code)
        else f"C{country_idx}"
    )
    own_ms = set(state.country_milestones.get(c_tag, ()))
    if state.m3_space_race_enabled and mission_id in MISSION_SPECS and mission_id != "mission.sounding_rocket":
        if "milestone.first_satellite" not in own_ms:
            return False, "MISSING_OWN_PREREQ:milestone.first_satellite"
        if mission_id in ("mission.lunar_crewed_landing", "mission.mars_crewed_outpost"):
            if "milestone.first_crewed_orbit" not in own_ms:
                return False, "MISSING_OWN_PREREQ:milestone.first_crewed_orbit"
    for req_ms in spec.required_milestones:
        if req_ms not in own_ms:
            return False, f"MISSING_OWN_PREREQ:{req_ms}"

    if state.country_mission_exp.shape[0] > country_idx:
        for exp_cat, min_cnt in spec.min_domain_exp:
            if int(state.country_mission_exp[country_idx, exp_cat]) < min_cnt:
                return False, f"MISSING_EXP:{exp_cat}"

    return True, "OK"


def preview_launch(
    state: SimState,
    country_idx: int,
    mission_id: str,
    safety_mode: str = SafetyMode.STANDARD,
    launch_site_id: int = -1,
) -> LaunchPreview:
    """Calculate launch cost, reliability, propellant, duration, and prestige."""
    spec = ALL_MISSION_SPECS.get(
        mission_id,
        MISSION_SPECS["mission.geo_comms_sat"],
    )
    lat_deg = float(state.country_launchpad_lat_deg[country_idx]) if state.country_launchpad_lat_deg.shape[0] > country_idx else 28.5
    lat_mult = round(compute_latitude_multiplier_deg(lat_deg), 4)
    site_name = (
        state.country_launchpad_names[country_idx]
        if country_idx < len(state.country_launchpad_names)
        else "기본 우주 발사장"
    )
    eff_site_id = launch_site_id
    site_authorized = True
    if eff_site_id < 0:
        best_rid, best_name, _lat_d, best_mult = get_best_launch_site_for_country(state, country_idx)
        eff_site_id = best_rid
        site_name = best_name
        lat_mult = round(best_mult, 4)
    elif 0 <= launch_site_id < state.region_id.shape[0]:
        site_authorized = is_country_authorized_for_launch_site(state, country_idx, launch_site_id)
        site_name = (
            state.region_display_names[launch_site_id]
            if launch_site_id < len(state.region_display_names)
            else state.region_idx_to_code[launch_site_id]
        )
        lat_mult = round(compute_latitude_multiplier_rad(float(state.region_latitude[launch_site_id])), 4)
    else:
        site_authorized = False

    # Space development law (slot 0) modifier
    law_cost_mult = 1.0
    if state.m2_politics_enabled or state.m3_politics_enabled:
        s_law = int(state.country_laws[country_idx, LAW_SLOT_SPACE])
        if s_law == 0:
            law_cost_mult = 0.70
        elif s_law == 1:
            law_cost_mult = 0.85

    tech_cost_mult = get_country_launch_cost_mult(state, country_idx)
    c_rel = float(state.country_rocket_reliability[country_idx])
    gen_launch_exp = (
        int(state.country_mission_exp[country_idx, EXP_LAUNCH])
        if state.country_mission_exp.shape[0] > country_idx
        else 0
    )
    legacy_exp = int(state.country_launch_experience[country_idx]) if state.country_launch_experience.shape[0] > country_idx else 0
    launch_exp = max(gen_launch_exp, legacy_exp)
    domain_exp = (
        int(state.country_mission_exp[country_idx, spec.exp_category])
        if (state.country_mission_exp.shape[0] > country_idx and spec.exp_category != EXP_LAUNCH)
        else 0
    )
    exp_bonus = min(0.10, 0.01 * launch_exp) + min(0.18, 0.045 * domain_exp)
    semi_bonus = 0.04 if (int(state.country_tech_owned[country_idx, 1]) != 0 and spec.mission_id != "mission.first_satellite") else 0.0

    # Unified reliability curve: generic launch experience capped separately from domain heritage (P0-03)
    base_rel = min(0.99, max(0.35, 0.50 * spec.base_reliability + 0.50 * c_rel + exp_bonus + semi_bonus))
    mode_cost_mult = 1.0
    mode_rel_delta = 0.0
    dur_mult = 1.0
    if safety_mode == SafetyMode.RUSH:
        mode_cost_mult = 0.85
        mode_rel_delta = -0.20
        dur_mult = 0.60
    elif safety_mode == SafetyMode.SAFETY_FIRST:
        mode_cost_mult = 1.25
        mode_rel_delta = +0.15
        dur_mult = 1.40

    rel = min(0.99, max(0.05, base_rel + mode_rel_delta))
    budget_cut_mult = (
        1.20
        if (state.country_budget_cut_weeks.shape[0] > country_idx and int(state.country_budget_cut_weeks[country_idx]) > 0)
        else 1.0
    )
    cash_cost = round(spec.base_cost * lat_mult * mode_cost_mult * law_cost_mult * tech_cost_mult * budget_cut_mult, 1)
    dur = max(1, int(round(spec.duration_weeks * dur_mult)))
    prop_cost = round(spec.base_propellants * lat_mult, 1)
    mod_cost = round(spec.base_modules, 1)
    prereqs_ok, _ = can_country_launch_mission(state, country_idx, spec.mission_id)

    return LaunchPreview(
        mission_id=spec.mission_id,
        mission_name=spec.name,
        safety_mode=safety_mode,
        launch_site_id=eff_site_id,
        launch_site_name=site_name,
        latitude_mult=lat_mult,
        reliability=rel,
        cash_cost=cash_cost,
        propellant_cost=prop_cost,
        duration_weeks=dur,
        prestige_reward=spec.prestige_reward,
        is_manned=spec.is_manned,
        site_authorized=site_authorized,
        module_cost=mod_cost,
        prerequisites_met=prereqs_ok,
    )


def _resolve_stockpile_launch_region(state: SimState, cid: int, eff_site_id: int) -> int:
    n_r = int(state.region_id.shape[0])
    if 0 <= eff_site_id < n_r:
        return eff_site_id
    for r in range(n_r):
        if int(state.region_owner_country_id[r]) == cid and int(state.region_has_atmosphere[r]) == 1:
            return r
    for r in range(n_r):
        if int(state.region_owner_country_id[r]) == cid:
            return r
    return -1


@dataclass(frozen=True, slots=True)
class LaunchCheck:
    """Answer of ``launch_check``: ``code`` OK or the first condition that is not met, and what a launch would take."""

    code: str
    preview: LaunchPreview | None = None
    stock_region: int = -1
    host_country: int = -1
    stock_payment: float = 0.0


def launch_check(state: SimState, cmd: LaunchMissionCommand) -> LaunchCheck:
    """Every condition of a launch, in the order it is judged. Reads only: ``start_mission`` launches exactly when this says
    OK, so an answer given before the order and the order itself cannot differ on the same state."""
    cid = int(cmd.country_id)
    if not (0 <= cid < state.country_id.shape[0]):
        return LaunchCheck("INVALID_COUNTRY")
    if int(state.country_launchpad_free_slots[cid]) <= 0:
        return LaunchCheck("NO_LAUNCH_SLOT")

    prereqs_ok, why = can_country_launch_mission(state, cid, cmd.mission_id)
    if not prereqs_ok:
        return LaunchCheck(why)

    preview = preview_launch(state, cid, cmd.mission_id, cmd.safety_mode, cmd.launch_site_id)
    if not preview.site_authorized:
        return LaunchCheck("SITE_NOT_AUTHORIZED", preview)
    if float(state.country_treasury[cid]) < preview.cash_cost:
        return LaunchCheck("NO_FUNDS", preview)

    prop_r = _resolve_stockpile_launch_region(state, cid, preview.launch_site_id)
    if prop_r < 0:
        return LaunchCheck("NO_STOCK_REGION", preview)
    if float(state.region_stockpile[prop_r, 50 - STOCKPILE_OFFSET]) < preview.propellant_cost:
        return LaunchCheck("NO_PROPELLANT", preview, prop_r)
    if float(state.region_stockpile[prop_r, 51 - STOCKPILE_OFFSET]) < preview.module_cost:
        return LaunchCheck("NO_MODULES", preview, prop_r)
    # Launching from a leased site uses the host's propellant and modules: the lessee buys them from
    # the host treasury at the site's market price (a transfer, so total money is unchanged). Without
    # this a poor host restocked every launch of a richer lessee out of its own treasury.
    host_cid = int(state.region_owner_country_id[prop_r])
    stock_payment = 0.0
    if host_cid != cid and 0 <= host_cid < state.country_id.shape[0]:
        m_host = int(state.region_market_id[prop_r])
        stock_payment = (
            preview.propellant_cost * float(state.market_current_price[m_host, 50])
            + preview.module_cost * float(state.market_current_price[m_host, 51])
        )
        if float(state.country_treasury[cid]) < preview.cash_cost + stock_payment:
            return LaunchCheck("NO_FUNDS", preview, prop_r, host_cid, stock_payment)
    return LaunchCheck("OK", preview, prop_r, host_cid, stock_payment)


def start_mission(
    state: SimState, cmd: LaunchMissionCommand, host_credits: list[tuple[int, float]] | None = None,
    *, world_body: str = "", min_weeks: int = 0,
) -> dict | None:
    """Validate slots, prerequisites, launchpad auth, propellants/modules & funds (``launch_check``), then launch.

    host_credits: when given, the payment for a leased site's stock is queued here as (host, amount)
    and credited by the caller after all of the week's commands, so the host's own launch checks in the
    same week do not depend on which country's command runs first.

    world_body (ETS-M5B new worlds only): the same mission, cost and reliability flown to a body that has no region; it
    takes at least min_weeks (the real trip) and earns no prestige or milestone of the mission's own destination.
    """
    cid = int(cmd.country_id)
    chk = launch_check(state, cmd)
    if chk.code != "OK":
        return None
    preview, prop_r, host_cid, stock_payment = chk.preview, chk.stock_region, chk.host_country, chk.stock_payment
    prop_sp_idx = 50 - STOCKPILE_OFFSET
    mod_sp_idx = 51 - STOCKPILE_OFFSET

    # Physical resource deduction with exact conservation tracking + cash burn
    state.region_stockpile[prop_r, prop_sp_idx] -= preview.propellant_cost
    state.tick_goods_consumed[50] += preview.propellant_cost
    state.region_stockpile[prop_r, mod_sp_idx] -= preview.module_cost
    state.tick_goods_consumed[51] += preview.module_cost

    state.country_treasury[cid] -= preview.cash_cost
    state.tick_money_burned += preview.cash_cost
    if stock_payment > 0.0:
        state.country_treasury[cid] -= stock_payment
        if host_credits is not None:
            host_credits.append((host_cid, stock_payment))
        else:
            state.country_treasury[host_cid] += stock_payment
    state.country_launchpad_free_slots[cid] -= 1
    state.country_missions_launched[cid] += 1

    target_r_idx = int(cmd.target_region_id)
    if target_r_idx < 0 and not world_body:
        spec = ALL_MISSION_SPECS.get(cmd.mission_id)
        if spec is not None and spec.default_target_code in state.region_code_to_idx:
            target_r_idx = state.region_code_to_idx[spec.default_target_code]

    mission_entry = {
        "country_id": cid,
        "country_tag": state.country_idx_to_code[cid] if cid < len(state.country_idx_to_code) else f"C{cid}",
        "mission_id": preview.mission_id,
        "mission_name": preview.mission_name,
        "safety_mode": preview.safety_mode,
        "launch_site_id": preview.launch_site_id,
        "target_region_id": target_r_idx,
        "reliability": float(preview.reliability),
        "remaining_weeks": int(preview.duration_weeks),
        "total_weeks": int(preview.duration_weeks),
        "prestige_reward": float(preview.prestige_reward),
        "started_week": int(state.current_week),
    }
    if world_body:
        weeks = max(int(min_weeks), int(preview.duration_weeks))
        mission_entry.update({"world_body": world_body, "target_region_id": -1, "remaining_weeks": weeks,
                              "total_weeks": weeks, "prestige_reward": 0.0})
    state.active_missions.append(mission_entry)
    return mission_entry


def _deterministic_tag_rng(base_rng: int, country_tag: str, mission_id: str, started_week: int) -> float:
    """Order-invariant deterministic RNG draw keyed by country tag & mission instead of array index (P0-05)."""
    acc = (int(base_rng) ^ int(started_week)) & 0xFFFFFFFFFFFFFFFF
    for ch in country_tag:
        acc = (acc * 1315423911 + ord(ch)) & 0xFFFFFFFFFFFFFFFF
    for ch in mission_id:
        acc = (acc * 2654435761 + ord(ch)) & 0xFFFFFFFFFFFFFFFF
    _, draw = splitmix64_next(np.uint64(acc))
    return float(draw % 10000) / 10000.0


def advance_missions_week(state: SimState) -> list[dict]:
    """Advance active launches by 1 week, resolve arrivals deterministically & symmetrically, and return outcomes."""
    # Decrement M3 Space Race temporary timers
    for c in range(state.country_id.shape[0]):
        if state.country_budget_cut_weeks.shape[0] > c and int(state.country_budget_cut_weeks[c]) > 0:
            state.country_budget_cut_weeks[c] -= 1
        if state.country_milestone_influence_bonus_weeks.shape[0] > c and int(state.country_milestone_influence_bonus_weeks[c]) > 0:
            state.country_milestone_influence_bonus_weeks[c] -= 1

    if not state.active_missions:
        return []

    outcomes: list[dict] = []
    still_active: list[dict] = []
    arriving: list[dict] = []
    # Order-invariant sorting: started_week, mission_id, country_tag (NOT internal country_id!)
    ordered = sorted(
        state.active_missions,
        key=lambda m: (int(m["started_week"]), str(m["mission_id"]), str(m["country_tag"])),
    )

    for m in ordered:
        rem = int(m["remaining_weeks"]) - 1
        m["remaining_weeks"] = rem
        if rem > 0:
            still_active.append(m)
        else:
            arriving.append(m)

    if arriving:
        base_rng = int(state.rng_state)
        next_rng, _ = splitmix64_next(np.uint64(base_rng))
        state.rng_state = int(next_rng)

        # Snapshot pre-tick milestone holder counts so same-tick successes tie jointly at rank_before (P0-05)
        pre_tick_milestone_ranks = {
            ms_id: len(holders)
            for ms_id, holders in state.global_milestones.items()
        }

        for m in arriving:
            cid = int(m["country_id"])
            c_tag = str(m["country_tag"])
            spec = ALL_MISSION_SPECS.get(str(m["mission_id"]))

            if 0 <= cid < state.country_id.shape[0]:
                state.country_launchpad_free_slots[cid] += 1
                if state.country_mission_exp.shape[0] > cid:
                    state.country_mission_exp[cid, EXP_LAUNCH] += 1
                if state.m3_space_race_enabled and state.country_launch_experience.shape[0] > cid:
                    state.country_launch_experience[cid] += 1

            roll = _deterministic_tag_rng(base_rng, c_tag, str(m["mission_id"]), int(m["started_week"]))
            success = roll <= float(m["reliability"])

            milestone_awarded = ""
            crewed_failure = False

            if m.get("world_body"):
                # ETS-M5B: a survey of a world without a region marks that world only (no region, milestone or prestige)
                from game.space.frontier import survey_ended

                survey_ended(state, m, success)
                if success and spec is not None and spec.exp_category != EXP_LAUNCH \
                        and state.country_mission_exp.shape[0] > cid:
                    state.country_mission_exp[cid, spec.exp_category] += 1
            elif success and 0 <= cid < state.country_id.shape[0]:
                state.country_prestige[cid] += float(m["prestige_reward"])
                if spec is not None and spec.exp_category != EXP_LAUNCH and state.country_mission_exp.shape[0] > cid:
                    state.country_mission_exp[cid, spec.exp_category] += 1

                c_done_list = state.country_completed_missions.setdefault(c_tag, [])
                if str(m["mission_id"]) not in c_done_list:
                    c_done_list.append(str(m["mission_id"]))

                target_r = int(m.get("target_region_id", -1))
                if 0 <= target_r < state.region_explored.shape[0]:
                    state.region_explored[target_r] = 1
                if spec is not None and spec.milestone_id:
                    ms_id = spec.milestone_id
                    c_ms_list = state.country_milestones.setdefault(c_tag, [])
                    if ms_id not in c_ms_list:
                        c_ms_list.append(ms_id)

                    holders = state.global_milestones.setdefault(ms_id, [])
                    rank_base = pre_tick_milestone_ranks.get(ms_id, 0)
                    # Same-tick co-winners receive identical rank_base prestige & rank-0 race bonuses
                    if c_tag not in holders and (rank_base < 3 or len(holders) < 3):
                        if rank_base < 3:
                            holders.append(c_tag)
                            rewards = MILESTONE_REWARDS_BY_ID.get(ms_id, (40.0, 25.0, 10.0))
                            state.country_prestige[cid] += rewards[rank_base]
                            milestone_awarded = ms_id
                            if rank_base == 0 and state.m3_space_race_enabled:
                                if ms_id == "milestone.first_satellite":
                                    state.country_milestone_research_bonus_weeks[cid] = 156
                                elif ms_id == "milestone.first_lunar_landing":
                                    state.country_milestone_influence_bonus_weeks[cid] = 520
                                    state.country_influence[cid] = np.float32(float(state.country_influence[cid]) * 1.15)
                                elif ms_id == "milestone.first_crewed_orbit":
                                    for p in range(state.pop_id.shape[0]):
                                        r_p = int(state.pop_region_id[p])
                                        if int(state.region_owner_country_id[r_p]) == cid:
                                            state.pop_loyalist_ratio[p] = np.float32(min(1.0, float(state.pop_loyalist_ratio[p]) + 0.05))
            elif not success and 0 <= cid < state.country_id.shape[0] and state.m3_space_race_enabled:
                is_manned = spec.is_manned if spec is not None else False
                if is_manned:
                    crewed_failure = True
                    state.country_prestige[cid] = max(0.0, float(state.country_prestige[cid]) - 60.0)
                    state.country_budget_cut_weeks[cid] = 26
                    for p in range(state.pop_id.shape[0]):
                        r_p = int(state.pop_region_id[p])
                        if int(state.region_owner_country_id[r_p]) == cid:
                            state.pop_radical_ratio[p] = np.float32(min(1.0, float(state.pop_radical_ratio[p]) + 0.08))
                else:
                    state.country_prestige[cid] = max(0.0, float(state.country_prestige[cid]) - 10.0)

            outcomes.append(
                {
                    "country_id": cid,
                    "country_tag": c_tag,
                    "mission_id": m["mission_id"],
                    "mission_name": m["mission_name"],
                    "success": success,
                    "crewed_failure": crewed_failure,
                    "target_region_id": int(m.get("target_region_id", -1)),
                    "milestone_id": milestone_awarded,
                }
            )

    state.active_missions = still_active
    return outcomes
