"""M3 Generational Identity, 2-Axis Independence (W x K), 26w Crisis & Subject Release."""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

from game.core.commands import ReleaseRegionCommand, ResolveIndependenceCommand
from game.core.constants import (
    GENERAL_GOOD_END,
    GOOD_COUNT,
    LAW_SLOT_AI,
    LAW_SLOT_COLONY,
    LAW_SLOT_ENV,
    LAW_SLOT_LIFE_SUPPORT,
    LAW_SLOT_SPACE,
    LAW_SLOT_TRADE,
    LAYER_EARTH,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_WATER,
    OWNER_COUNTRY,
    TIER_LIFE_SUPPORT,
    TIER_RADIATOR,
    decode_owner_entity_id,
    encode_owner_entity_id,
)
from game.core.state import SimState
from game.core.uids import issue_country_uid
from game.politics.registry import effective_law, end_region_law, set_region_law

# ETS-M5C-REGIONAL-COLONY-LAW-R1 (opt-in, OFF by default): the politics screen and the AI answer an independence crisis
# with scope="REGION". The engine never reads this switch: the scope is in the command, the result in the saved
# regional law table (lawovr_*), so a command log or a save means the same with the switch ON or OFF.
REGIONAL_AUTONOMY_FLAG = "ETS_M5C_REGIONAL_AUTONOMY"
CRISIS_SCOPES = ("NATIONAL", "REGION")


def crisis_scope() -> str:
    """The scope the player's screen and the AI put in a new ResolveIndependenceCommand."""
    return "REGION" if os.environ.get(REGIONAL_AUTONOMY_FLAG, "").strip() == "1" else "NATIONAL"

QUAD_COMPLIANT = 0
QUAD_UNREST = 1
QUAD_PARTNER = 2
QUAD_CRISIS = 3

QUADRANT_NAMES: dict[int, str] = {
    QUAD_COMPLIANT: "순응적 종속 (COMPLIANT)",
    QUAD_UNREST: "시위·자치 요구 (UNREST)",
    QUAD_PARTNER: "안정적 자치·파트너 (PARTNER)",
    QUAD_CRISIS: "독립 협상 위기 (CRISIS)",
}

GEN_EARTHBORN = 0
GEN_SPACEBORN = 1
GEN_NATIVE_3RD = 2

SUBJECT_INDEPENDENT = 0
SUBJECT_DOMINION = 1
SUBJECT_PUPPET = 2
SUBJECT_CHARTER_CORP = 3

SUBJECT_TYPE_BY_NAME: dict[str, int] = {
    "INDEPENDENT": SUBJECT_INDEPENDENT,
    "DOMINION": SUBJECT_DOMINION,
    "PUPPET": SUBJECT_PUPPET,
    "CHARTER_CORP": SUBJECT_CHARTER_CORP,
}


@dataclass(frozen=True, slots=True)
class IndependenceMetrics:
    region_id: int
    autonomy_a: float
    taxation_t: float
    identity_c: float
    self_sufficiency_s: float
    life_support_fulfillment: float
    defense_d: float
    will_w: float
    capability_k: float
    quadrant: int


_GOOD_GRAIN = 47
_GOOD_PACKAGED_FOOD = 48
_GOOD_WATER_ICE = 49
_GOOD_PROPELLANTS = 50
_GOOD_NUCLEAR_FUEL = 52
_SELF_SUFF_EMA_ALPHA = 0.25  # TODO(balance): EMA smoothing for self-sufficiency S


def _compute_local_self_sufficiency_pct(state: SimState, region_idx: int, total_pop: float) -> float:
    """Compute sustainable local-production self-sufficiency S (0..100), excluding imports & stockpiles."""
    n_b = int(state.bldg_id.shape[0])
    local_prod = np.zeros(GOOD_COUNT, dtype=np.float64)
    ice_dem = 0.0
    prop_dem = 0.0
    nuc_dem = 0.0
    general_dem: dict[tuple[int, int], float] = {}  # (tier, good) -> weekly need of radiator and habitat plants

    for b in range(n_b):
        if int(state.bldg_region_id[b]) != region_idx:
            continue
        if int(state.bldg_level[b]) <= 0 or int(state.bldg_is_bankrupt[b]) == 1:
            continue
        lvl = float(state.bldg_level[b])
        emp = float(state.bldg_employment_ratio[b]) if state.bldg_employment_ratio.shape[0] > b else 1.0
        eff = float(state.bldg_efficiency[b]) if state.bldg_efficiency.shape[0] > b else 1.0
        min_in = float(state.bldg_min_input_ratio[b]) if state.bldg_min_input_ratio.shape[0] > b else 1.0
        th = float(state.bldg_throttle[b]) if state.bldg_throttle.shape[0] > b else 1.0
        if th <= 1e-6:
            continue
        actual_scale = lvl * emp * eff * min_in
        for slot in range(4):
            ogid = int(state.bldg_out_good_ids[b, slot])
            if 0 <= ogid < GOOD_COUNT:
                # Use Stage 5 actual output scale (prev_tick_actual_output zeroes stockpiled/local goods by design)
                local_prod[ogid] += float(state.bldg_out_qty_per_lvl[b, slot]) * actual_scale
        if int(state.bldg_tier[b]) <= 2:
            for slot in range(4):
                igid = int(state.bldg_in_good_ids[b, slot])
                iq = float(state.bldg_in_qty_per_lvl[b, slot]) * lvl * th
                if 0 <= igid < GENERAL_GOOD_END and iq > 1e-6:
                    tier_good = (int(state.bldg_tier[b]), igid)
                    general_dem[tier_good] = general_dem.get(tier_good, 0.0) + iq
                if igid == _GOOD_WATER_ICE:
                    ice_dem += iq
                elif igid == _GOOD_PROPELLANTS:
                    prop_dem += iq
                elif igid == _GOOD_NUCLEAR_FUEL:
                    nuc_dem += iq

    def _util_ratio(local_idx: int, need: float) -> float:
        prod = float(local_prod[LOCAL_GOOD_OFFSET + local_idx])
        if need <= 1e-6:
            return 1.0 if prod > 1e-6 else 0.0
        return min(1.0, max(0.0, prod / need))

    def _general_input_ratio(tier: int) -> float:
        """Local share of the scarcest non-storable input (alloys, steel) of the region's plants of one tier."""
        return min((min(1.0, float(local_prod[g]) / need) for (t, g), need in general_dem.items() if t == tier), default=1.0)

    elec_need = float(state.region_local_goods[region_idx, LOCAL_ELECTRICITY, 1])
    therm_need = float(state.region_local_goods[region_idx, LOCAL_THERMAL, 1])
    elec_raw = _util_ratio(LOCAL_ELECTRICITY, elec_need)
    therm_ratio = _util_ratio(LOCAL_THERMAL, therm_need)

    food_need = max(1.0, 0.015 * total_pop) if total_pop > 0.0 else 0.0
    food_prod = float(local_prod[_GOOD_GRAIN] + local_prod[_GOOD_PACKAGED_FOOD])
    food_ratio = min(1.0, max(0.0, food_prod / food_need)) if food_need > 0.0 else 1.0

    ice_ratio = min(1.0, float(local_prod[_GOOD_WATER_ICE]) / ice_dem) if ice_dem > 1e-6 else 1.0
    prop_ratio = min(1.0, float(local_prod[_GOOD_PROPELLANTS]) / prop_dem) if prop_dem > 1e-6 else 1.0
    nuc_ratio = min(1.0, float(local_prod[_GOOD_NUCLEAR_FUEL]) / nuc_dem) if nuc_dem > 1e-6 else 1.0

    # Local feedstock coverage (weighted toward physical bulk life-support/propellant feedstocks)
    feed_dem_val = ice_dem * 1.0 + prop_dem * 1.0 + nuc_dem * 0.5
    feed_loc_val = (
        min(ice_dem, float(local_prod[_GOOD_WATER_ICE])) * 1.0
        + min(prop_dem, float(local_prod[_GOOD_PROPELLANTS])) * 1.0
        + min(nuc_dem, float(local_prod[_GOOD_NUCLEAR_FUEL])) * 0.5
    )
    strategic_feed_ratio = (feed_loc_val / feed_dem_val) if feed_dem_val > 1e-6 else 0.0

    if int(state.region_has_atmosphere[region_idx]) == 1:
        util_avg = 0.5 * (elec_raw + therm_ratio)
        raw_s = 100.0 * (0.80 * util_avg + 0.20 * food_ratio)
        crit_min = elec_raw
    else:
        o2_raw = _util_ratio(LOCAL_OXYGEN, total_pop)
        h2o_raw = _util_ratio(LOCAL_WATER, total_pop)
        hab_ratio = _util_ratio(LOCAL_HABITATION, total_pop)
        sh_raw = _util_ratio(LOCAL_SHIELDING, total_pop)

        # Penalize facilities that depend on imported water_ice/propellants/nuclear_fuel or on imported alloys/steel
        o2_eff = o2_raw * (0.35 + 0.65 * ice_ratio)
        h2o_eff = h2o_raw * (0.35 + 0.65 * ice_ratio)
        elec_eff = elec_raw * (0.85 + 0.15 * nuc_ratio)
        sh_eff = sh_raw * (0.45 + 0.55 * prop_ratio)
        # Radiator alloys and habitat steel cannot be stored: a base that imports them loses heat rejection, then power
        # and air, in the first week outside its old market (Ceres, docs/colony_longrun_collapse_r1_report.md)
        therm_eff = therm_ratio * (0.35 + 0.65 * _general_input_ratio(TIER_RADIATOR))
        hab_eff = hab_ratio * (0.35 + 0.65 * _general_input_ratio(TIER_LIFE_SUPPORT))
        util_avg = (elec_eff + therm_eff + o2_eff + h2o_eff + hab_eff + sh_eff) / 6.0
        raw_s = 100.0 * (0.65 * util_avg + 0.30 * strategic_feed_ratio + 0.05 * food_ratio)
        crit_min = min(o2_raw, h2o_raw, elec_raw)

    # Anti-masking factor: complete lack of a critical survival good caps max S
    raw_s *= 0.35 + 0.65 * crit_min
    return min(100.0, max(0.0, raw_s))


def compute_region_independence_metrics(
    state: SimState,
    region_idx: int,
    advance_residency: bool = False,
) -> IndependenceMetrics:
    """Evaluate §8.4.3 generational C, Will (W), Capability (K), and 4-quadrant classification."""
    oc = int(state.region_owner_country_id[region_idx])
    n_c = int(state.country_id.shape[0])
    if not (0 <= oc < n_c):
        return IndependenceMetrics(region_idx, 50.0, 20.0, 10.0, 100.0, 100.0, 50.0, 25.0, 82.0, QUAD_COMPLIANT)

    # 1) Generational identity C = base(gen) + min(25, residency_years)
    n_p = int(state.pop_id.shape[0])
    pop_sum = 0.0
    c_weighted = 0.0
    for p in range(n_p):
        if int(state.pop_region_id[p]) != region_idx or int(state.pop_size[p]) <= 0:
            continue
        if advance_residency and int(state.region_layer[region_idx]) != LAYER_EARTH:
            state.pop_residency_years[p] = np.float32(float(state.pop_residency_years[p]) + (1.0 / 52.0))
        gen = int(state.pop_generation[p])
        base_c = 10.0 if gen == GEN_EARTHBORN else (45.0 if gen == GEN_SPACEBORN else 85.0)
        res_bonus = min(25.0, max(0.0, float(state.pop_residency_years[p])))
        sz = float(state.pop_size[p])
        pop_sum += sz
        c_weighted += sz * min(100.0, base_c + res_bonus)
    identity_c = (c_weighted / pop_sum) if pop_sum > 0.0 else 10.0

    # 2) Autonomy A from the colony governance law in force in this region (own exception, else national) + subject status
    col_law = effective_law(state, region_idx, LAW_SLOT_COLONY)
    a_by_law = {0: 10.0, 1: 35.0, 2: 70.0, 3: 90.0}
    autonomy_a = a_by_law.get(col_law, 35.0)
    subj_type = int(state.country_subject_type[oc]) if state.country_subject_type.shape[0] > oc else 0
    if subj_type == SUBJECT_DOMINION:
        autonomy_a = min(100.0, autonomy_a + 15.0)
    elif subj_type == SUBJECT_CHARTER_CORP:
        autonomy_a = min(100.0, autonomy_a + 10.0)
    elif subj_type == SUBJECT_PUPPET:
        autonomy_a = max(0.0, autonomy_a - 10.0)

    # 3) Extraction/tax intensity T from tax level & life-support oxygen tax
    tax_lvl = int(state.country_tax_level[oc])
    ls_law = effective_law(state, region_idx, LAW_SLOT_LIFE_SUPPORT)
    taxation_t = min(100.0, max(0.0, (tax_lvl - 1) * 15.0 + 10.0 + (25.0 if ls_law == 0 else 0.0)))

    will_w = float(round(min(100.0, max(0.0, 0.35 * (100.0 - autonomy_a) + 0.35 * taxation_t + 0.30 * identity_c))))

    # 4) Life-support demand fulfillment (includes imports/stockpile draws) vs sustainable S
    ls_indices = (LOCAL_OXYGEN, LOCAL_WATER, LOCAL_THERMAL, LOCAL_HABITATION, LOCAL_SHIELDING)
    avg_def = float(sum(float(state.region_local_goods[region_idx, idx, 3]) for idx in ls_indices) / 5.0)
    ls_fulfillment = min(100.0, max(0.0, (1.0 - avg_def) * 100.0))

    raw_s = _compute_local_self_sufficiency_pct(state, region_idx, pop_sum)
    if state.region_self_sufficiency_ema.shape[0] > region_idx:
        prev_ema = float(state.region_self_sufficiency_ema[region_idx])
        if prev_ema < 0.0:
            self_suff_s = raw_s
        else:
            self_suff_s = (1.0 - _SELF_SUFF_EMA_ALPHA) * prev_ema + _SELF_SUFF_EMA_ALPHA * raw_s
        if advance_residency:
            state.region_self_sufficiency_ema[region_idx] = np.float32(self_suff_s)
    else:
        self_suff_s = raw_s

    # 5) Defense D vs overlord projection
    local_def = float(state.region_local_defense[region_idx]) if state.region_local_defense.shape[0] > region_idx else 15.0
    overlord_proj = max(
        20.0,
        float(state.country_influence[oc]) * 0.25 + float(state.country_missions_launched[oc]) * 2.0,
    )
    defense_d = min(100.0, max(0.0, (local_def / max(1.0, local_def + overlord_proj)) * 100.0))

    cap_k = float(round(min(100.0, max(0.0, 0.65 * self_suff_s + 0.35 * defense_d))))

    if will_w >= 65.0 and cap_k >= 65.0:
        quad = QUAD_CRISIS
    elif will_w >= 65.0:
        quad = QUAD_UNREST
    elif cap_k >= 65.0:
        quad = QUAD_PARTNER
    else:
        quad = QUAD_COMPLIANT

    return IndependenceMetrics(
        region_idx,
        autonomy_a,
        taxation_t,
        identity_c,
        self_suff_s,
        ls_fulfillment,
        defense_d,
        will_w,
        cap_k,
        quad,
    )


def update_independence_week(state: SimState) -> list[dict]:
    """Update generational identity, 2-axis WxK metrics, and 26-week independence crises."""
    if not state.m3_independence_enabled:
        return []

    events: list[dict] = []
    n_r = int(state.region_id.shape[0])
    active_regions = {int(c["region_id"]) for c in state.independence_crises}

    for r in range(n_r):
        if int(state.region_layer[r]) == LAYER_EARTH:
            continue
        m = compute_region_independence_metrics(state, r, advance_residency=True)
        state.region_identity_c[r] = np.float32(m.identity_c)
        state.region_independence_will[r] = np.float32(m.will_w)
        state.region_independence_cap[r] = np.float32(m.capability_k)
        state.region_independence_quadrant[r] = np.int8(m.quadrant)

        if m.quadrant == QUAD_CRISIS:
            state.region_crisis_weeks[r] = np.int16(int(state.region_crisis_weeks[r]) + 1)
            if int(state.region_crisis_weeks[r]) >= 26 and r not in active_regions:
                oc = int(state.region_owner_country_id[r])
                c_tag = state.country_idx_to_code[oc] if 0 <= oc < len(state.country_idx_to_code) else f"C{oc}"
                r_name = state.region_display_names[r] if r < len(state.region_display_names) else state.region_idx_to_code[r]
                crisis = {
                    "region_id": r,
                    "region_name": r_name,
                    "country_id": oc,
                    "country_tag": c_tag,
                    "will_w": m.will_w,
                    "capability_k": m.capability_k,
                    "opened_week": int(state.current_week),
                    "stage": 1,
                }
                state.independence_crises.append(crisis)
                if state.region_crisis_stage.shape[0] > r:
                    state.region_crisis_stage[r] = np.int8(1)
                active_regions.add(r)
                events.append({"type": "INDEPENDENCE_CRISIS", **crisis})
            elif r in active_regions:
                # Escalate unresolved independence crisis over time (demands -> unrest -> unilateral declaration)
                crisis_obj = next((c for c in state.independence_crises if int(c["region_id"]) == r), None)
                if crisis_obj is not None:
                    age = int(state.current_week) - int(crisis_obj.get("opened_week", state.current_week))
                    prev_stage = int(crisis_obj.get("stage", 1))
                    if age >= 24:
                        oc = int(state.region_owner_country_id[r])
                        rel_evt = release_region_as_subject(
                            state,
                            ReleaseRegionCommand(
                                country_id=oc,
                                region_ids=(r,),
                                release_type="INDEPENDENT",
                                custom_name="",
                                play_as=False,
                            ),
                        )
                        if state.region_crisis_stage.shape[0] > r:
                            state.region_crisis_stage[r] = np.int8(3 if rel_evt is None else 0)
                        if rel_evt is not None:
                            active_regions.discard(r)
                            events.append({**rel_evt, "type": "INDEPENDENCE_UNILATERAL_DECLARATION"})
                    elif age >= 12:
                        crisis_obj["stage"] = 2
                        if state.region_crisis_stage.shape[0] > r:
                            state.region_crisis_stage[r] = np.int8(2)
                        state.region_turmoil[r] = np.float32(min(1.0, float(state.region_turmoil[r]) + 0.03))
                        for p in range(state.pop_id.shape[0]):
                            if int(state.pop_region_id[p]) == r:
                                state.pop_radical_ratio[p] = np.float32(min(1.0, float(state.pop_radical_ratio[p]) + 0.02))
                        if prev_stage < 2:
                            events.append(
                                {
                                    "type": "INDEPENDENCE_CRISIS_ESCALATED",
                                    "region_id": r,
                                    "stage": 2,
                                    "week": int(state.current_week),
                                }
                            )
        elif m.quadrant == QUAD_UNREST:
            state.region_turmoil[r] = np.float32(min(1.0, float(state.region_turmoil[r]) + 0.02))
            state.region_crisis_weeks[r] = np.int16(max(0, int(state.region_crisis_weeks[r]) - 1))
        else:
            state.region_crisis_weeks[r] = np.int16(max(0, int(state.region_crisis_weeks[r]) - 1))
            if r not in active_regions and state.region_crisis_stage.shape[0] > r:
                state.region_crisis_stage[r] = np.int8(0)

    return events


def _apply_colony_law(state: SimState, cid: int, rid: int, value: int, scope: str) -> None:
    """The D03 change of an autonomy (2) / federation (3) answer. D03 values rise with autonomy (A = 10/35/70/90)."""
    if scope == "REGION":  # R2D-APP-11: this region only; never less autonomy than it already has
        if effective_law(state, rid, LAW_SLOT_COLONY) < value:
            set_region_law(state, rid, LAW_SLOT_COLONY, value,
                           "federal_delegation" if value == 3 else "regional_autonomy", "charter")
        return
    state.country_laws[cid, LAW_SLOT_COLONY] = np.int16(value)
    if effective_law(state, rid, LAW_SLOT_COLONY) < value:  # the region's own lower law would hide the national answer
        end_region_law(state, rid, LAW_SLOT_COLONY)


def resolve_independence_crisis(state: SimState, cmd: ResolveIndependenceCommand) -> dict | None:
    """Handle one of the 4 negotiation crisis resolutions (Master Plan §8.4.3)."""
    rid = int(cmd.region_id)
    cid = int(cmd.country_id)
    if not (0 <= rid < state.region_id.shape[0]):
        return None
    if int(state.region_owner_country_id[rid]) != cid:
        return None

    choice = str(cmd.choice).upper()
    valid_choices = {"GRANT_AUTONOMY", "FEDERAL_COMPACT", "PEACEFUL_INDEPENDENCE", "CRACKDOWN"}
    if choice not in valid_choices:
        return None
    if cmd.scope not in CRISIS_SCOPES:
        return None
    if not any(int(c["region_id"]) == rid for c in state.independence_crises):
        return None

    state.independence_crises = [c for c in state.independence_crises if int(c["region_id"]) != rid]

    if choice == "GRANT_AUTONOMY":
        _apply_colony_law(state, cid, rid, 2, cmd.scope)
        state.region_crisis_weeks[rid] = 0
        if state.region_crisis_stage.shape[0] > rid:
            state.region_crisis_stage[rid] = np.int8(0)
        state.region_turmoil[rid] = np.float32(max(0.0, float(state.region_turmoil[rid]) - 0.15))
        return {"type": "INDEPENDENCE_RESOLVED", "choice": choice, "region_id": rid}

    if choice == "FEDERAL_COMPACT":
        _apply_colony_law(state, cid, rid, 3, cmd.scope)
        state.region_crisis_weeks[rid] = 0
        if state.region_crisis_stage.shape[0] > rid:
            state.region_crisis_stage[rid] = np.int8(0)
        for p in range(state.pop_id.shape[0]):
            if int(state.pop_region_id[p]) == rid:
                state.pop_loyalist_ratio[p] = np.float32(min(1.0, float(state.pop_loyalist_ratio[p]) + 0.10))
                state.pop_radical_ratio[p] = np.float32(max(0.0, float(state.pop_radical_ratio[p]) - 0.10))
        return {"type": "INDEPENDENCE_RESOLVED", "choice": choice, "region_id": rid}

    if choice == "PEACEFUL_INDEPENDENCE":
        state.region_crisis_weeks[rid] = 0
        if state.region_crisis_stage.shape[0] > rid:
            state.region_crisis_stage[rid] = np.int8(0)
        return release_region_as_subject(
            state,
            ReleaseRegionCommand(
                country_id=cid,
                region_ids=(rid,),
                release_type="INDEPENDENT",
                custom_name="",
                play_as=False,
            ),
        )

    if choice == "CRACKDOWN":
        state.region_crisis_weeks[rid] = np.int16(10)
        if state.region_crisis_stage.shape[0] > rid:
            state.region_crisis_stage[rid] = np.int8(0)
        state.region_turmoil[rid] = np.float32(min(1.0, float(state.region_turmoil[rid]) + 0.18))
        for p in range(state.pop_id.shape[0]):
            if int(state.pop_region_id[p]) == rid:
                state.pop_radical_ratio[p] = np.float32(min(1.0, float(state.pop_radical_ratio[p]) + 0.08))
        return {"type": "INDEPENDENCE_RESOLVED", "choice": choice, "region_id": rid}

    return None


def release_region_as_subject(state: SimState, cmd: ReleaseRegionCommand) -> dict | None:
    """Release specified regions into a new Independent/Dominion/Puppet/CharterCorp nation."""
    overlord_cid = int(cmd.country_id)
    n_c = int(state.country_id.shape[0])
    n_r = int(state.region_id.shape[0])
    if not (0 <= overlord_cid < n_c) or not (cmd.region_ids or cmd.province_ids):
        return None

    # A01: decide the whole release first and change nothing until every check has passed. A refused
    # command (bad region, someone else's province, nothing left for the overlord) leaves the state as is.
    rids = sorted({int(r) for r in cmd.region_ids})  # duplicates must not count twice
    if any(not (0 <= r < n_r) or int(state.region_owner_country_id[r]) != overlord_cid for r in rids):
        return None
    splits: list[tuple[int, list[int]]] = []
    if cmd.province_ids:
        from game.geo.regions import GeographyError, plan_province_release, split_region

        try:
            whole, splits = plan_province_release(state, overlord_cid, tuple(cmd.province_ids), frozenset(rids))
        except GeographyError:
            return None
        rids = sorted(set(rids) | set(whole))
    if not rids and not splits:
        return None
    # The overlord must keep at least one region. A split always leaves its parent with the overlord.
    owned_count = sum(1 for r in range(n_r) if int(state.region_owner_country_id[r]) == overlord_cid)
    if len(rids) >= owned_count:
        return None

    # --- every check passed: apply
    if splits:
        rids = sorted(rids + [split_region(state, r, u) for r, u in splits])
    valid_rids = rids

    rtype = str(cmd.release_type).upper()
    subj_code_val = SUBJECT_TYPE_BY_NAME.get(rtype, SUBJECT_DOMINION)
    new_cid = n_c

    first_r = valid_rids[0]
    base_name = cmd.custom_name.strip() if cmd.custom_name.strip() else f"{state.region_display_names[first_r]} 자치정부"
    new_tag = f"S{new_cid:02d}"
    tag_suffix = 0
    while new_tag in state.country_code_to_idx:
        new_tag = f"X{new_cid:02d}" if tag_suffix == 0 else f"X{new_cid:02d}_{tag_suffix}"
        tag_suffix += 1

    # Append 1 row to every country_* NumPy SoA array consistently
    def _append_row(arr: np.ndarray, fill_val: float | int | np.ndarray) -> np.ndarray:
        new_shape = (arr.shape[0] + 1, *arr.shape[1:])
        out = np.zeros(new_shape, dtype=arr.dtype)
        if arr.shape[0] > 0:
            out[: arr.shape[0]] = arr
        out[-1] = fill_val
        return out

    seed_treasury = min(25000.0, max(0.0, float(state.country_treasury[overlord_cid]) * 0.10))
    state.country_treasury[overlord_cid] -= seed_treasury

    state.country_id = _append_row(state.country_id, new_cid)
    state.country_uid = _append_row(state.country_uid, issue_country_uid(state))  # B2: never reused
    state.country_tag = _append_row(state.country_tag, 0)
    state.country_treasury = _append_row(state.country_treasury, seed_treasury)
    state.country_investment_pool = _append_row(state.country_investment_pool, 0.0)
    state.country_loss_account = _append_row(state.country_loss_account, 0.0)
    # Legacy slots as before; v4.2 categories are inherited from the overlord (design 8.3.8 inheritance).
    laws_row = state.country_laws[overlord_cid].copy()
    laws_row[LAW_SLOT_SPACE] = 1
    laws_row[LAW_SLOT_LIFE_SUPPORT] = 1
    laws_row[LAW_SLOT_AI] = 1
    laws_row[LAW_SLOT_TRADE] = 3
    laws_row[LAW_SLOT_COLONY] = 2 if subj_code_val == SUBJECT_DOMINION else 1
    laws_row[LAW_SLOT_ENV] = 0
    state.country_laws = _append_row(state.country_laws, laws_row)
    state.country_bureaucracy = _append_row(state.country_bureaucracy, 120.0)
    state.country_tax_level = _append_row(state.country_tax_level, 2)
    state.country_weekly_expense = _append_row(state.country_weekly_expense, 0.0)
    state.country_net_balance = _append_row(state.country_net_balance, 0.0)
    state.country_fiscal_balance_avg = _append_row(state.country_fiscal_balance_avg, 0.0)
    state.country_construction_capacity = _append_row(state.country_construction_capacity, 40.0)
    state.country_construction_paused = _append_row(state.country_construction_paused, 0)
    state.country_emergency_supply_flag = _append_row(state.country_emergency_supply_flag, 0)
    state.country_ruling_ig_clout = _append_row(state.country_ruling_ig_clout, 0.50)
    state.country_revolution_risk = _append_row(state.country_revolution_risk, 0.05)
    state.country_innovation_per_week = _append_row(state.country_innovation_per_week, 120.0)
    state.country_active_tech_id = _append_row(state.country_active_tech_id, -1)
    state.country_tech_owned = _append_row(state.country_tech_owned, state.country_tech_owned[overlord_cid].copy())
    state.country_tech_progress = _append_row(state.country_tech_progress, state.country_tech_progress[overlord_cid].copy())
    state.country_launchpad_free_slots = _append_row(state.country_launchpad_free_slots, 1)
    state.country_rocket_reliability = _append_row(state.country_rocket_reliability, float(state.country_rocket_reliability[overlord_cid]))
    state.country_enacting_law_id = _append_row(state.country_enacting_law_id, -1)
    state.country_missions_launched = _append_row(state.country_missions_launched, 0)
    state.country_authority = _append_row(state.country_authority, 150.0)
    state.country_influence = _append_row(state.country_influence, 120.0)
    state.country_prestige = _append_row(state.country_prestige, 40.0)
    state.country_ig_clout = _append_row(state.country_ig_clout, state.country_ig_clout[overlord_cid].copy())
    state.country_ig_approval = _append_row(state.country_ig_approval, np.zeros(state.country_ig_approval.shape[1], dtype=np.float32))
    state.country_institution_levels = _append_row(state.country_institution_levels, 0)
    state.country_law_progress = _append_row(state.country_law_progress, 0.0)
    state.country_enacting_law_option = _append_row(state.country_enacting_law_option, -1)
    state.country_launchpad_lat_deg = _append_row(state.country_launchpad_lat_deg, 0.0)
    state.country_launchpad_mult = _append_row(state.country_launchpad_mult, 1.0)
    state.country_subject_of = _append_row(state.country_subject_of, -1 if subj_code_val == SUBJECT_INDEPENDENT else overlord_cid)
    state.country_subject_type = _append_row(state.country_subject_type, subj_code_val)
    state.country_launch_experience = _append_row(state.country_launch_experience, 0)
    if state.country_mission_exp.shape[0] == new_cid:
        state.country_mission_exp = _append_row(state.country_mission_exp, np.zeros(6, dtype=np.int32))
    state.country_budget_cut_weeks = _append_row(state.country_budget_cut_weeks, 0)
    state.country_milestone_research_bonus_weeks = _append_row(state.country_milestone_research_bonus_weeks, 0)
    state.country_milestone_influence_bonus_weeks = _append_row(state.country_milestone_influence_bonus_weeks, 0)

    if state.pol21:  # M4-2.1B/C runtime rows of the new country (nothing available, no leader, no bills)
        from game.politics.pol21 import on_country_added

        on_country_added(state)

    state.country_code_to_idx[new_tag] = new_cid
    state.country_idx_to_code.append(new_tag)
    state.country_display_names.append(base_name)
    if len(state.country_short_names) == new_cid:
        state.country_short_names.append(base_name)
    state.country_colors_hex.append("#22D3EE")
    state.country_launchpad_names.append(f"{base_name} 우주기지")

    # If independent, allocate an independent market
    new_market_id = -1
    if subj_code_val == SUBJECT_INDEPENDENT:
        new_market_id = int(state.market_id.shape[0])
        state.market_id = _append_row(state.market_id, new_market_id)
        state.market_owner_country_id = _append_row(state.market_owner_country_id, new_cid)
        src_m = int(state.region_market_id[first_r])
        state.market_base_price = _append_row(state.market_base_price, state.market_base_price[src_m].copy())
        state.market_current_price = _append_row(state.market_current_price, state.market_current_price[src_m].copy())
        state.market_prev_price = _append_row(state.market_prev_price, state.market_prev_price[src_m].copy())
        state.market_buy_orders = _append_row(state.market_buy_orders, np.zeros(GOOD_COUNT, dtype=np.float64))
        state.market_sell_orders = _append_row(state.market_sell_orders, np.zeros(GOOD_COUNT, dtype=np.float64))
        state.market_inbound_general_supply = _append_row(
            state.market_inbound_general_supply,
            np.zeros(GENERAL_GOOD_END, dtype=np.float64),
        )

    # Transfer regions and country-owned buildings
    for r in valid_rids:
        state.region_owner_country_id[r] = new_cid
        if np.any(state.lawovr_slot == LAW_SLOT_COLONY):  # autonomy the former overlord delegated ends with its rule
            end_region_law(state, r, LAW_SLOT_COLONY)
        state.region_crisis_weeks[r] = 0
        state.region_turmoil[r] = np.float32(max(0.0, float(state.region_turmoil[r]) * 0.3))
        if new_market_id >= 0:
            state.region_market_id[r] = new_market_id

        for b in range(state.bldg_id.shape[0]):
            if int(state.bldg_region_id[b]) == r:
                otype, _ = decode_owner_entity_id(int(state.bldg_owner_entity_id[b]))
                if otype == OWNER_COUNTRY:
                    state.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_COUNTRY, new_cid)

    # Relieve overlord bureaucracy burden
    state.country_bureaucracy[overlord_cid] = np.float32(float(state.country_bureaucracy[overlord_cid]) + 25.0 * len(valid_rids))
    state.independence_crises = [c for c in state.independence_crises if int(c["region_id"]) not in valid_rids]

    restored: list[dict] = []
    if state.m43_farm:
        # ETS-M43-C isolated farm pilot (OFF: never runs): a pilot farm that left the pilot country goes back to
        # its recorded pre-switch recipe right here, before the new owner's first production or payment.
        from game.economy.farm_pilot import reconcile_owners

        restored = reconcile_owners(state)

    evt = {
        "type": "SUBJECT_RELEASED",
        "overlord_id": overlord_cid,
        "new_country_id": new_cid,
        "new_tag": new_tag,
        "new_name": base_name,
        "release_type": rtype,
        "region_ids": tuple(valid_rids),
        "play_as": bool(cmd.play_as),
    }
    if restored:
        evt["m43c_farms_restored"] = restored
    return evt
