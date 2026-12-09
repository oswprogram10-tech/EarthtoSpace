"""M2 launch agency preview, deterministic mission execution, exploration, and milestones."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.commands import LaunchMissionCommand, SafetyMode
from game.core.rng import splitmix64_next
from game.core.state import SimState
from game.space.leases import get_best_launch_site_for_country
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


MISSION_SPECS: dict[str, MissionDefinition] = {
    "mission.sounding_rocket": MissionDefinition(
        "mission.sounding_rocket", "아궤도 관측 로켓", 800.0, 20.0, 2, 0.94, 10.0, False, "earth_leo_hub", None
    ),
    "mission.geo_comms_sat": MissionDefinition(
        "mission.geo_comms_sat", "GEO 광역 통신 위성망", 2000.0, 45.0, 4, 0.90, 20.0, False, "earth_geo_station", "milestone.geo_network"
    ),
    "mission.orbital_module_launch": MissionDefinition(
        "mission.orbital_module_launch", "LEO 정거장 모듈 증설 발사", 3200.0, 75.0, 5, 0.89, 25.0, False, "earth_leo_hub", "milestone.leo_expansion"
    ),
    "mission.lunar_polar_probe": MissionDefinition(
        "mission.lunar_polar_probe", "달 남극 자원 탐사선", 3500.0, 80.0, 6, 0.87, 35.0, False, "luna_shackleton", "milestone.lunar_survey"
    ),
    "mission.lunar_crewed_landing": MissionDefinition(
        "mission.lunar_crewed_landing", "달 유인 기지 순환 수송", 8000.0, 140.0, 8, 0.88, 60.0, True, "luna_shackleton", "milestone.lunar_crewed"
    ),
    "mission.neo_survey_probe": MissionDefinition(
        "mission.neo_survey_probe", "근지구 소행성(베누) 심우주 탐사", 5000.0, 110.0, 8, 0.85, 70.0, False, "neo_bennu", "milestone.neo_exploration"
    ),
    "mission.mars_crewed_outpost": MissionDefinition(
        "mission.mars_crewed_outpost", "화성 아카디아 유인 보급선", 15000.0, 240.0, 14, 0.86, 120.0, True, "mars_arcadia", "milestone.mars_supply"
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

# M3 1957 Space Race historic missions & milestones (Master Plan §8.1.2)
M3_MISSION_SPECS: dict[str, MissionDefinition] = {
    "mission.first_satellite": MissionDefinition(
        "mission.first_satellite", "최초 인공위성 궤도 진입", 1800.0, 35.0, 5, 0.62, 40.0, False, "earth_leo_hub", "milestone.first_satellite"
    ),
    "mission.first_crewed_orbit": MissionDefinition(
        "mission.first_crewed_orbit", "최초 유인 궤도 비행", 3600.0, 60.0, 7, 0.58, 60.0, True, "earth_leo_hub", "milestone.first_crewed_orbit"
    ),
    "mission.first_lunar_landing": MissionDefinition(
        "mission.first_lunar_landing", "최초 달 유인 착륙", 9500.0, 150.0, 10, 0.56, 100.0, True, "luna_shackleton", "milestone.first_lunar_landing"
    ),
    "mission.first_deep_space_probe": MissionDefinition(
        "mission.first_deep_space_probe", "최초 화성·심우주 무인 탐사", 5200.0, 95.0, 8, 0.60, 70.0, False, "mars_arcadia", "milestone.first_deep_space_probe"
    ),
    "mission.first_orbital_station": MissionDefinition(
        "mission.first_orbital_station", "최초 영구 궤도 정거장 가동", 7500.0, 120.0, 9, 0.62, 85.0, True, "earth_leo_hub", "milestone.first_orbital_station"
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
    lat_mult = float(state.country_launchpad_mult[country_idx]) if state.country_launchpad_mult.shape[0] > country_idx else 1.0
    site_name = (
        state.country_launchpad_names[country_idx]
        if country_idx < len(state.country_launchpad_names)
        else "기본 우주 발사장"
    )
    eff_site_id = launch_site_id
    if eff_site_id < 0 and (state.m3_space_race_enabled or state.lease_treaties):
        best_rid, best_name, _lat_d, best_mult = get_best_launch_site_for_country(state, country_idx)
        eff_site_id = best_rid
        site_name = best_name
        lat_mult = best_mult
    elif 0 <= launch_site_id < state.region_id.shape[0]:
        site_name = (
            state.region_display_names[launch_site_id]
            if launch_site_id < len(state.region_display_names)
            else state.region_idx_to_code[launch_site_id]
        )
        lat_deg = abs(float(state.region_latitude[launch_site_id]) * 180.0 / 3.14159265)
        lat_mult = round(1.0 + 0.003 * lat_deg, 3)

    # Space development law (slot 0) modifier
    law_cost_mult = 1.0
    if state.m2_politics_enabled or state.m3_politics_enabled:
        s_law = int(state.country_laws[country_idx, 0])
        if s_law == 0:
            law_cost_mult = 0.70
        elif s_law == 1:
            law_cost_mult = 0.85

    tech_cost_mult = get_country_launch_cost_mult(state, country_idx)
    c_rel = float(state.country_rocket_reliability[country_idx])

    if state.m3_space_race_enabled:
        # M3 Space Race reliability curve (§8.1.1): 0.55..0.65 start + launch experience + semiconductor bonus
        exp_cnt = int(state.country_launch_experience[country_idx]) if state.country_launch_experience.shape[0] > country_idx else 0
        semi_bonus = 0.06 if int(state.country_tech_owned[country_idx, 1]) != 0 else 0.0
        base_rel = min(0.99, max(0.55, c_rel + min(0.30, 0.025 * exp_cnt) + semi_bonus))
        mode_cost_mult = 1.0
        mode_rel_delta = 0.0
        dur_mult = 1.0
        if safety_mode == SafetyMode.RUSH:
            mode_rel_delta = -0.20
            dur_mult = 0.60
        elif safety_mode == SafetyMode.SAFETY_FIRST:
            mode_cost_mult = 1.25
            mode_rel_delta = +0.15
            dur_mult = 1.40
        rel = min(0.99, max(0.05, base_rel + mode_rel_delta))
        budget_cut_mult = 1.20 if (state.country_budget_cut_weeks.shape[0] > country_idx and int(state.country_budget_cut_weeks[country_idx]) > 0) else 1.0
        cash_cost = round(spec.base_cost * lat_mult * mode_cost_mult * law_cost_mult * tech_cost_mult * budget_cut_mult, 1)
        dur = max(1, int(round(spec.duration_weeks * dur_mult)))
    else:
        mode_cost_mult = 1.0
        mode_rel_delta = 0.0
        mode_dur_delta = 0
        if safety_mode == SafetyMode.RUSH:
            mode_cost_mult = 0.85
            mode_rel_delta = -0.10
            mode_dur_delta = -1
        elif safety_mode == SafetyMode.SAFETY_FIRST:
            mode_cost_mult = 1.25
            mode_rel_delta = +0.07
            mode_dur_delta = +1
        rel = min(0.99, max(0.50, 0.5 * (spec.base_reliability + c_rel) + mode_rel_delta))
        cash_cost = round(spec.base_cost * lat_mult * mode_cost_mult * law_cost_mult * tech_cost_mult, 1)
        dur = max(1, spec.duration_weeks + mode_dur_delta)

    prop_cost = round(spec.base_propellants * lat_mult, 1)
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
    )


def start_mission(state: SimState, cmd: LaunchMissionCommand) -> dict | None:
    """Validate slots & funds, deduct closed-loop launch expense, and enqueue mission."""
    cid = int(cmd.country_id)
    if not (0 <= cid < state.country_id.shape[0]):
        return None
    if int(state.country_launchpad_free_slots[cid]) <= 0:
        return None

    preview = preview_launch(state, cid, cmd.mission_id, cmd.safety_mode, cmd.launch_site_id)
    if float(state.country_treasury[cid]) < preview.cash_cost:
        return None

    # Deduct cost and record burned cash for strict global money invariant audit
    state.country_treasury[cid] -= preview.cash_cost
    state.tick_money_burned += preview.cash_cost
    state.country_launchpad_free_slots[cid] -= 1
    state.country_missions_launched[cid] += 1

    target_r_idx = int(cmd.target_region_id)
    if target_r_idx < 0:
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
    state.active_missions.append(mission_entry)
    return mission_entry


def advance_missions_week(state: SimState) -> list[dict]:
    """Advance active launches by 1 week, resolve arrivals deterministically, and return outcomes."""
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
    # Deterministic order: started_week asc, country_id asc, mission_id asc
    ordered = sorted(
        state.active_missions,
        key=lambda m: (int(m["started_week"]), int(m["country_id"]), str(m["mission_id"])),
    )

    for m in ordered:
        rem = int(m["remaining_weeks"]) - 1
        m["remaining_weeks"] = rem
        if rem > 0:
            still_active.append(m)
            continue

        cid = int(m["country_id"])
        if 0 <= cid < state.country_id.shape[0]:
            state.country_launchpad_free_slots[cid] += 1
            if state.m3_space_race_enabled and state.country_launch_experience.shape[0] > cid:
                state.country_launch_experience[cid] += 1

        new_rng, draw = splitmix64_next(np.uint64(state.rng_state))
        state.rng_state = int(new_rng)
        roll = float(draw % 10000) / 10000.0
        success = roll <= float(m["reliability"])

        spec = ALL_MISSION_SPECS.get(str(m["mission_id"]))
        c_tag = str(m["country_tag"])
        milestone_awarded = ""
        crewed_failure = False

        if success and 0 <= cid < state.country_id.shape[0]:
            state.country_prestige[cid] += float(m["prestige_reward"])
            target_r = int(m.get("target_region_id", -1))
            if 0 <= target_r < state.region_explored.shape[0]:
                state.region_explored[target_r] = 1
            if spec is not None and spec.milestone_id:
                ms_id = spec.milestone_id
                holders = state.global_milestones.setdefault(ms_id, [])
                if c_tag not in holders and len(holders) < 3:
                    rank = len(holders)
                    holders.append(c_tag)
                    rewards = MILESTONE_REWARDS_BY_ID.get(ms_id, (40.0, 25.0, 10.0))
                    state.country_prestige[cid] += rewards[rank]
                    milestone_awarded = ms_id
                    if rank == 0 and state.m3_space_race_enabled:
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
