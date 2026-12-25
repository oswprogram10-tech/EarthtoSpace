"""JSON scenario loader populating SimState SoA arrays deterministically."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LAW_SLOT_AI,
    LAW_SLOT_COLONY,
    LAW_SLOT_ENV,
    LAW_SLOT_LIFE_SUPPORT,
    LAW_SLOT_SPACE,
    LAW_SLOT_TRADE,
    LAYER_BY_NAME,
    LEGACY_IG_COUNT,
    LOCAL_GOOD_OFFSET,
    NODE_TYPE_BY_NAME,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    PROFESSION_COUNT,
    PROF_ID_BY_NAME,
    ROUTE_TYPE_BY_NAME,
    STOCKPILE_OFFSET,
    TIER_BY_NAME,
    TRADE_LAW_BY_NAME,
    compute_latitude_multiplier_deg,
    encode_owner_entity_id,
)
from game.core.owners import owner_errors
from game.core.state import SimState
from game.core.uids import country_uids, next_after, uids_from_ids
from game.geo.regions import GeographyError, anchor_errors, bind_scenario_geography, derive_region_uids
from game.politics.laws import resolve_law_option
from game.politics.registry import load_country_politics, load_law_overrides
from game.space.tech import TECH_INDEX_BY_ID

_IG_LOADER_MAP: dict[str, int] = {
    "ig_terrestrial_bureaucrats": 0,
    "ig_sol_corporations": 1,
    "ig_belter_unions": 2,
    "ig_technocrats": 3,
    "ig_ecologists": 4,
    "ig_earth_welfare": 5,
    "ig_space_forces": 6,
}

_SUBJECT_TYPE_MAP: dict[str, int] = {
    "INDEPENDENT": 0,
    "DOMINION": 1,
    "PUPPET": 2,
    "CHARTER_CORP": 3,
}


def _encode_tag(tag_str: str) -> int:
    padded = (tag_str.encode("ascii", errors="ignore") + b"    ")[:4]
    return int.from_bytes(padded, byteorder="little", signed=True)


def _read_anchor(spec: Any) -> tuple[int, int]:
    """Scenario "anchor": {"province_uid": int, "kind": "state_centroid" | "coastal_province" | "site"}."""
    if not spec:
        return -1, 0
    from game.core.constants import ANCHOR_KIND_CODES

    kind = str(spec.get("kind", "site"))
    if kind not in ANCHOR_KIND_CODES or kind == "none":
        raise GeographyError(f"anchor: unknown kind {kind!r}")
    return int(spec["province_uid"]), ANCHOR_KIND_CODES[kind]


def _resolve_owner_id(owner_spec: dict[str, Any] | int, country_map: dict[str, int],
                      pop_id_map: dict[int, int] | None = None) -> int:
    """Building owner -> encoded entity id. A POP owner is {"pop_id": id}: the pop's permanent scenario
    id, resolved to its row after the loader's id sort (M42-002, M42-012). The legacy {"index": n} is
    refused: it was read as a row of the sorted pop list, which pointed 1957/2035 owners at other
    countries' pops or past the end of the list (tools/migrate_pop_owner_refs.py converts old files)."""
    if isinstance(owner_spec, int):
        return owner_spec
    otype = owner_spec.get("type", "COUNTRY").upper()
    if otype == "COUNTRY":
        cid = owner_spec.get("country", "SOL")
        idx = country_map[cid] if isinstance(cid, str) else int(cid)
        return encode_owner_entity_id(OWNER_COUNTRY, idx)
    if otype == "POP":
        if "pop_id" in owner_spec:
            pid = int(owner_spec["pop_id"])
            if pop_id_map is None or pid not in pop_id_map:
                raise ValueError(f"building owner pop_id {pid} is not a pop of this scenario")
            return encode_owner_entity_id(OWNER_POP, pop_id_map[pid])
        raise ValueError(f"POP owner {owner_spec} has no pop_id (a legacy row number is not accepted; "
                         "convert it with tools/migrate_pop_owner_refs.py)")
    if otype == "CORP":
        return encode_owner_entity_id(OWNER_CORP, int(owner_spec.get("index", 0)))
    raise ValueError(f"Unknown owner type: {otype}")


def load_scenario_into_state(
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
    m5b_staffing_cash: str | None = None,
    m5c_delivery: bool | None = None,
    resource_discovery: bool | None = None,
    resource_data: str | Path | None = None,
) -> SimState:
    """Parse scenario JSON file and populate a contiguous SimState.

    ``pol21`` switches the experimental M4-2.1B/C political runtime on (game.politics.pol21); None reads the
    isolated-run switch ETS_POL21_EXPERIMENT=1 (and ETS_POL21_PROFILE). OFF is the default. Only pop model 2
    scenarios (1836) support it: an explicit True elsewhere is an error, the environment switch is ignored there
    (1957 / 2035 / M1 always run their legacy politics).

    ``civil`` (ETS-M44-CIVIL-TRANSITION) additionally switches the political movement / constitutional transition
    test on top of the 2.1B/C runtime; None reads ETS_M44_CIVIL_TRANSITION=1. OFF by default.

    ``ideology_diplomacy`` (ETS-M44, None reads ETS_M44_IDEOLOGY_DIPLOMACY=1) lets ``treaty_pilot`` run together
    with ``pol21``; an explicit True without both is an error (game.diplomacy.ideology_diplomacy). With ``civil``
    as well the session is the combined kind (game.core.experiment_save.ENVELOPES, envelope version 4)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))

    countries = raw.get("countries", [])
    corps = raw.get("corps", [])
    markets = raw.get("markets", [])
    regions = sorted(raw.get("regions", []), key=lambda r: int(r["id"]))
    v2_region_uid: dict[str, int] | None = None
    if int(raw.get("pop_model_version", 1)) == 2:
        # B2 FX-N01: pop model 2 lays regions out in permanent-uid order, so a scenario that lists (or
        # numbers) its regions differently gives the same dense layout and the same results. Uids are
        # resolved over the codes in code order (collision probing must not depend on the list either).
        by_code = sorted(regions, key=lambda r: str(r["code"]))
        u = derive_region_uids([str(r["code"]) for r in by_code], [int(r["uid"]) if "uid" in r else None for r in by_code])
        v2_region_uid = {str(r["code"]): int(x) for r, x in zip(by_code, u.tolist())}
        regions = sorted(regions, key=lambda r: v2_region_uid[str(r["code"])])
    edges = raw.get("edges", [])

    # Flatten buildings and pops while preserving deterministic region->id order
    buildings_flat: list[tuple[int, dict[str, Any]]] = []
    pops_flat: list[tuple[int, dict[str, Any]]] = []
    region_code_to_idx: dict[str, int] = {}
    region_idx_to_code: list[str] = []

    for r_idx, reg in enumerate(regions):
        r_code = str(reg["code"])
        region_code_to_idx[r_code] = r_idx
        region_idx_to_code.append(r_code)
        for b in reg.get("buildings", []):
            buildings_flat.append((r_idx, b))
        for p in reg.get("pops", []):
            pops_flat.append((r_idx, p))

    buildings_flat.sort(key=lambda item: int(item[1].get("id", 0)))
    pops_flat.sort(key=lambda item: int(item[1].get("id", 0)))

    eff_seed = int(raw.get("seed", 42) if seed is None else seed)
    era = int(raw.get("era", 5))

    state = SimState.allocate(
        n_countries=len(countries),
        n_corps=len(corps),
        n_markets=len(markets),
        n_regions=len(regions),
        n_buildings=len(buildings_flat),
        n_pops=len(pops_flat),
        n_edges=len(edges),
        max_routes=int(raw.get("max_routes", 64)),
        max_escrows=int(raw.get("max_escrows", 512)),
        seed=eff_seed,
        era=era,
    )
    state.start_year = int(raw.get("start_year", 2035))
    state.map_markers = [dict(m) for m in raw.get("map_markers", []) if isinstance(m, dict)]
    state.research_frontier_cost_mult = float(raw.get("research", {}).get("frontier_cost_mult", 1.0))
    state.region_code_to_idx = region_code_to_idx
    state.region_idx_to_code = region_idx_to_code
    if v2_region_uid is not None:
        state.region_uid = np.asarray([v2_region_uid[c] for c in region_idx_to_code], dtype=np.int64)
    else:
        state.region_uid = derive_region_uids(
            region_idx_to_code, [int(r["uid"]) if "uid" in r else None for r in regions]
        )
    state.next_region_uid = int(state.region_uid.max()) + 1 if state.region_uid.size else 1
    state.m2_space_enabled = bool(raw.get("m2_mode", False) or raw.get("m2_space_enabled", False))
    state.m2_politics_enabled = bool(raw.get("m2_mode", False) or raw.get("m2_politics_enabled", False))
    state.pop_model_version = int(raw.get("pop_model_version", 1))
    if state.pop_model_version not in (1, 2):
        raise ValueError(f"pop_model_version must be 1 or 2, not {state.pop_model_version}")
    m3_flag = bool(raw.get("m3_mode", False))
    if m3_override is None:
        state.m3_space_race_enabled = bool(raw.get("m3_space_race_enabled", m3_flag))
        state.m3_politics_enabled = bool(raw.get("m3_politics_enabled", m3_flag))
        state.m3_independence_enabled = bool(raw.get("m3_independence_enabled", m3_flag))
    elif m3_override:
        # Scenario-specific 1957 Space Race remains gated by scenario flag unless scenario enables it
        state.m3_space_race_enabled = bool(raw.get("m3_space_race_enabled", m3_flag))
        state.m3_politics_enabled = True
        state.m3_independence_enabled = True
    else:
        state.m3_space_race_enabled = False
        state.m3_politics_enabled = False
        state.m3_independence_enabled = False

    country_code_to_idx: dict[str, int] = {}
    country_idx_to_code: list[str] = []
    country_ext_id_to_idx: dict[int, int] = {}
    for c_idx, c in enumerate(countries):
        code = str(c.get("code") or c.get("tag") or f"C{c_idx}")
        country_code_to_idx[code] = c_idx
        country_idx_to_code.append(code)
        ext_cid = int(c.get("id", c_idx))
        country_ext_id_to_idx[ext_cid] = c_idx
        # For M1/M2 consistency, keep country_id indexed 0..C-1 while accepting id mapping
        state.country_id[c_idx] = c_idx
        state.country_tag[c_idx] = _encode_tag(code)
        state.country_display_names[c_idx] = str(c.get("name", code))
        state.country_short_names[c_idx] = str(c.get("short_name") or c.get("name", code))
        state.country_colors_hex[c_idx] = str(c.get("color_hex", "#38BDF8"))
        state.country_launchpad_names[c_idx] = str(c.get("launchpad_name", f"{code} Launch Complex"))
        state.country_launchpad_lat_deg[c_idx] = np.float32(float(c.get("launchpad_latitude", 28.5)))
        state.country_launchpad_mult[c_idx] = np.float32(
            round(compute_latitude_multiplier_deg(float(state.country_launchpad_lat_deg[c_idx])), 4)
        )

        state.country_treasury[c_idx] = float(c.get("treasury", 0.0))
        state.country_investment_pool[c_idx] = float(c.get("investment_pool", 0.0))
        state.country_loss_account[c_idx] = float(c.get("loss_account", 0.0))
        if "innovation_per_week" in c:
            state.country_innovation_per_week[c_idx] = float(c["innovation_per_week"])
        if "prestige" in c:
            state.country_prestige[c_idx] = float(c["prestige"])
        if "launchpad_slots" in c:
            state.country_launchpad_free_slots[c_idx] = np.int16(int(c["launchpad_slots"]))
        if "rocket_reliability" in c:
            state.country_rocket_reliability[c_idx] = np.float32(float(c["rocket_reliability"]))

        caps = c.get("capacities", {})
        if caps:
            state.country_bureaucracy[c_idx] = float(caps.get("bureaucracy", 100.0))
            state.country_authority[c_idx] = float(caps.get("authority", 200.0))
            state.country_influence[c_idx] = float(caps.get("influence", 300.0))
        else:
            state.country_bureaucracy[c_idx] = float(c.get("bureaucracy", 100.0))

        laws = c.get("laws", {})
        if (state.m2_politics_enabled or state.m3_politics_enabled) and (
            "space_development" in laws or "life_support" in laws or "ai_automation" in laws
        ):
            opt0 = resolve_law_option(str(laws.get("space_development", "law.space_ppp")))
            opt1 = resolve_law_option(str(laws.get("life_support", "law.ls_market")))
            opt2 = resolve_law_option(str(laws.get("ai_automation", "law.ai_licensed_agents")))
            opt4 = resolve_law_option(str(laws.get("colony_governance", "law.col_governor")))
            opt5 = resolve_law_option(str(laws.get("planetary_environment", "law.env_unrestricted")))
            state.country_laws[c_idx, LAW_SLOT_SPACE] = np.int16(opt0.value if opt0 else 1)
            state.country_laws[c_idx, LAW_SLOT_LIFE_SUPPORT] = np.int16(opt1.value if opt1 else 0)
            state.country_laws[c_idx, LAW_SLOT_AI] = np.int16(opt2.value if opt2 else 1)
            state.country_laws[c_idx, LAW_SLOT_TRADE] = np.int16(
                TRADE_LAW_BY_NAME.get(str(laws.get("trade_law", "FREE_TRADE")), 3)
            )
            state.country_laws[c_idx, LAW_SLOT_COLONY] = np.int16(opt4.value if opt4 else 1)
            state.country_laws[c_idx, LAW_SLOT_ENV] = np.int16(opt5.value if opt5 else 0)
        else:
            trade_law = laws.get("trade_law", "FREE_TRADE")
            state.country_laws[c_idx, LAW_SLOT_SPACE] = int(laws.get("space_agency_law", 1))
            state.country_laws[c_idx, LAW_SLOT_LIFE_SUPPORT] = int(laws.get("life_support_law", 1))
            state.country_laws[c_idx, LAW_SLOT_AI] = int(laws.get("ai_automation", laws.get("tax_law", 1)))
            state.country_laws[c_idx, LAW_SLOT_TRADE] = np.int16(TRADE_LAW_BY_NAME.get(str(trade_law), 3))
            state.country_laws[c_idx, LAW_SLOT_COLONY] = int(laws.get("colony_governance", 1))
            state.country_laws[c_idx, LAW_SLOT_ENV] = int(laws.get("planetary_environment", 0))

        state.country_launch_experience[c_idx] = int(c.get("launch_experience", 0))
        st_type_str = str(c.get("subject_type", "INDEPENDENT")).upper()
        state.country_subject_type[c_idx] = np.int8(_SUBJECT_TYPE_MAP.get(st_type_str, 0))
        if "subject_of" in c and c["subject_of"] is not None:
            sub_ref = c["subject_of"]
            if isinstance(sub_ref, int):
                state.country_subject_of[c_idx] = country_ext_id_to_idx.get(sub_ref, sub_ref)
            else:
                state.country_subject_of[c_idx] = -1  # Resolved after loop if tag

        for t_id in c.get("unlocked_techs", []):
            if t_id in TECH_INDEX_BY_ID:
                t_idx = TECH_INDEX_BY_ID[t_id]
                state.country_tech_owned[c_idx, t_idx] = 1
                state.country_tech_progress[c_idx, t_idx] = 999999.0

        ig_cfg = c.get("ig_clout", {})
        if ig_cfg:
            n_ig = 7 if state.m3_politics_enabled else 4
            vec = np.zeros(LEGACY_IG_COUNT, dtype=np.float64)
            for ig_id, val in ig_cfg.items():
                ig_idx = _IG_LOADER_MAP.get(ig_id, -1)
                if 0 <= ig_idx < n_ig:
                    vec[ig_idx] = float(val)
            if np.sum(vec) > 0.0:
                vec /= np.sum(vec)
                state.country_ig_clout[c_idx, :LEGACY_IG_COUNT] = vec.astype(np.float32)

        load_country_politics(state, c_idx, c)  # M4-2 v4.2 categories and institutions

    # Resolve string subject_of tags after country_code_to_idx is complete
    for c_idx, c in enumerate(countries):
        sub_ref = c.get("subject_of")
        if isinstance(sub_ref, str) and sub_ref in country_code_to_idx:
            state.country_subject_of[c_idx] = country_code_to_idx[sub_ref]

    state.country_code_to_idx = country_code_to_idx
    state.country_idx_to_code = country_idx_to_code

    for k_idx, corp in enumerate(corps):
        state.corp_id[k_idx] = int(corp.get("id", k_idx))
        hq = corp.get("hq_country", "SOL")
        if isinstance(hq, str):
            state.corp_hq_country_id[k_idx] = country_code_to_idx[hq]
        else:
            state.corp_hq_country_id[k_idx] = country_ext_id_to_idx.get(int(hq), int(hq))
        state.corp_capital[k_idx] = float(corp.get("capital", 0.0))

    market_code_to_idx: dict[str, int] = {}
    market_ext_id_to_idx: dict[int, int] = {}
    price_overrides = raw.get("market_base_price_overrides", {})
    for m_idx, m in enumerate(markets):
        m_code = str(m["code"])
        market_code_to_idx[m_code] = m_idx
        ext_mid = int(m.get("id", m_idx))
        market_ext_id_to_idx[ext_mid] = m_idx
        state.market_id[m_idx] = m_idx
        oc = m.get("owner_country", m.get("owner_country_id", 0))
        if isinstance(oc, str):
            state.market_owner_country_id[m_idx] = country_code_to_idx[oc]
        else:
            state.market_owner_country_id[m_idx] = country_ext_id_to_idx.get(int(oc), int(oc))
        for g_key, g_price in price_overrides.items():
            full_key = g_key if g_key.startswith(("goods.", "local.")) else f"goods.{g_key}"
            if full_key in GOOD_ID_BY_CODE:
                gid = GOOD_ID_BY_CODE[full_key]
                state.market_base_price[m_idx, gid] = float(g_price)
                state.market_current_price[m_idx, gid] = float(g_price)
                state.market_prev_price[m_idx, gid] = float(g_price)

    for r_idx, reg in enumerate(regions):
        state.region_id[r_idx] = int(reg["id"])
        state.region_display_names[r_idx] = str(reg.get("name", reg["code"]))
        state.region_layer[r_idx] = LAYER_BY_NAME[str(reg["layer"])]
        state.region_node_type[r_idx] = NODE_TYPE_BY_NAME[str(reg["node_type"])]
        oc = reg.get("owner_country", reg.get("owner_country_id", 0))
        if isinstance(oc, str):
            state.region_owner_country_id[r_idx] = country_code_to_idx[oc]
        else:
            state.region_owner_country_id[r_idx] = country_ext_id_to_idx.get(int(oc), int(oc))
        mk = reg.get("market", reg.get("market_id", 0))
        if isinstance(mk, str):
            state.region_market_id[r_idx] = market_code_to_idx[mk]
        else:
            state.region_market_id[r_idx] = market_ext_id_to_idx.get(int(mk), int(mk))

        if "latitude_rad" in reg:
            state.region_latitude[r_idx] = float(reg["latitude_rad"])
        elif "latitude" in reg:
            state.region_latitude[r_idx] = float(np.deg2rad(float(reg["latitude"])))
        else:
            state.region_latitude[r_idx] = 0.0
        state.region_gravity_g[r_idx] = float(reg.get("gravity_g", 1.0))
        state.region_has_atmosphere[r_idx] = 1 if reg.get("has_atmosphere", False) else 0
        state.region_radiation[r_idx] = float(reg.get("radiation", 0.0))
        state.region_solar_flux[r_idx] = float(reg.get("solar_flux", 1.0))
        state.region_turmoil[r_idx] = float(reg.get("turmoil", 0.0))
        state.region_explored[r_idx] = 1 if reg.get("explored", True) else 0

        vis = reg.get("visual", {})
        exy = vis.get("earth_xy", [0.0, 0.0])
        state.region_visual_xy[r_idx, 0] = np.float32(float(exy[0]))
        state.region_visual_xy[r_idx, 1] = np.float32(float(exy[1]))
        state.region_orbit_radius[r_idx] = np.float32(float(vis.get("orbit_radius", 0.0)))
        state.region_orbit_angle_deg[r_idx] = np.float32(float(vis.get("orbit_angle_deg", 0.0)))
        state.region_angular_speed_deg[r_idx] = np.float32(float(vis.get("angular_speed_deg_wk", 0.0)))
        state.region_parent_code[r_idx] = str(vis.get("parent_code") or "")
        state.region_base_power_load[r_idx] = float(reg.get("base_power_load", 0.0))
        state.region_base_heat_load[r_idx] = float(reg.get("base_heat_load", 0.0))
        state.region_emergency_power_reserve[r_idx] = float(reg.get("emergency_power_reserve", 0.0))
        state.region_max_battery_cap[r_idx] = float(reg.get("max_battery_cap", 0.0))
        state.region_prev_residual_power[r_idx] = float(reg.get("prev_residual_power", 0.0))
        state.region_edu_inst_lvl[r_idx] = int(reg.get("edu_inst_lvl", 2))
        state.region_uni_levels[r_idx] = int(reg.get("uni_levels", 2))
        state.region_local_defense[r_idx] = np.float32(float(reg.get("local_defense", 15.0)))

        for g_code, sp_cfg in reg.get("stockpiles", {}).items():
            gid = GOOD_ID_BY_CODE[g_code]
            sp_idx = gid - STOCKPILE_OFFSET
            if not (0 <= sp_idx < 12):
                raise ValueError(f"Good {g_code} is not a stockpile good")
            state.region_stockpile[r_idx, sp_idx] = float(sp_cfg.get("amount", 0.0))
            state.region_stockpile_max[r_idx, sp_idx] = float(sp_cfg.get("max_capacity", 0.0))

    bldg_code_to_idx: dict[tuple[int, str], int] = {}
    bldg_idx_to_key: list[str] = []
    pop_id_map: dict[int, int] | None = None
    if any(isinstance(b.get("owner"), dict) and "pop_id" in b["owner"] for _r, b in buildings_flat):
        pop_id_map = {}
        for p_idx, (_r, p) in enumerate(pops_flat):
            pid = int(p.get("id", p_idx))
            if pid in pop_id_map:
                raise ValueError(f"pop id {pid} is not unique; pop_id owner references need unique pop ids")
            pop_id_map[pid] = p_idx
    for b_idx, (r_idx, b) in enumerate(buildings_flat):
        b_key = str(b["key"])
        bldg_code_to_idx[(r_idx, b_key)] = b_idx
        bldg_idx_to_key.append(b_key)
        state.bldg_display_names[b_idx] = str(b.get("name", b_key))

        state.bldg_id[b_idx] = int(b.get("id", b_idx))
        state.bldg_def_id[b_idx] = int(b.get("def_id", b_idx))
        state.bldg_region_id[b_idx] = r_idx
        state.bldg_tier[b_idx] = TIER_BY_NAME[str(b["tier"])]
        lvl = int(b.get("level", 1))
        state.bldg_level[b_idx] = lvl
        state.bldg_owner_entity_id[b_idx] = _resolve_owner_id(b.get("owner", {"type": "COUNTRY", "country": "SOL"}),
                                                              country_code_to_idx, pop_id_map)
        cash_res = float(b.get("cash_reserve", 10000.0))
        state.bldg_cash_reserve[b_idx] = cash_res
        state.bldg_max_reserve[b_idx] = float(b.get("max_reserve", max(cash_res * 2.0, 50000.0)))
        state.bldg_wage_rate[b_idx] = float(b.get("wage_rate", 1.0))
        state.bldg_employment_ratio[b_idx] = float(b.get("employment_ratio", 1.0))
        state.bldg_efficiency[b_idx] = 1.0
        state.bldg_min_input_ratio[b_idx] = 1.0

        state.bldg_power_req_per_lvl[b_idx] = float(b.get("power_req_per_lvl", 0.0))
        state.bldg_heat_gen_per_lvl[b_idx] = float(b.get("heat_gen_per_lvl", 0.0))
        state.bldg_power_cap_per_lvl[b_idx] = float(b.get("power_cap_per_lvl", 0.0))
        state.bldg_thermal_cap_per_lvl[b_idx] = float(b.get("thermal_cap_per_lvl", 0.0))

        # Inputs (up to 4 slots)
        inputs = b.get("inputs", {})
        for slot, (g_code, qty) in enumerate(list(inputs.items())[:4]):
            state.bldg_in_good_ids[b_idx, slot] = GOOD_ID_BY_CODE[g_code]
            state.bldg_in_qty_per_lvl[b_idx, slot] = float(qty)

        # Outputs (up to 4 slots) & initial t=0 output pool
        outputs = b.get("outputs", {})
        init_out = b.get("init_output_t0", {})
        for slot, (g_code, qty) in enumerate(list(outputs.items())[:4]):
            gid = GOOD_ID_BY_CODE[g_code]
            state.bldg_out_good_ids[b_idx, slot] = gid
            state.bldg_out_qty_per_lvl[b_idx, slot] = float(qty)
            if g_code in init_out:
                state.bldg_prev_tick_actual_output[b_idx, slot] = float(init_out[g_code])
            else:
                state.bldg_prev_tick_actual_output[b_idx, slot] = float(qty) * lvl

        # Jobs per level (total slots)
        jobs = b.get("jobs", {})
        total_slots = 0
        for prof_name, count in jobs.items():
            pid = PROF_ID_BY_NAME[prof_name]
            c_int = int(count) * lvl
            state.bldg_job_slots[b_idx, pid] = c_int
            emp = int(round(c_int * float(state.bldg_employment_ratio[b_idx])))
            state.bldg_employed_by_prof[b_idx, pid] = emp
            total_slots += c_int
        if total_slots == 0:
            state.bldg_employment_ratio[b_idx] = 1.0

    state.bldg_code_to_idx = bldg_code_to_idx
    state.bldg_idx_to_key = bldg_idx_to_key
    for b_idx, (_r, b) in enumerate(buildings_flat):
        state.bldg_anchor_uid[b_idx], state.bldg_anchor_kind[b_idx] = _read_anchor(b.get("anchor"))
    for p_idx, (_r, p) in enumerate(pops_flat):
        state.pop_anchor_uid[p_idx], state.pop_anchor_kind[p_idx] = _read_anchor(p.get("anchor"))

    # B2 permanent identifiers (game.core.uids)
    state.country_uid, _uid_warn = country_uids(
        list(country_idx_to_code), [int(c["uid"]) if "uid" in c else None for c in countries]
    )
    state.next_country_uid = next_after(state.country_uid)
    state.pop_uid = uids_from_ids([p.get("id") for _r, p in pops_flat])
    state.next_pop_uid = next_after(state.pop_uid)
    state.bldg_uid = uids_from_ids([b.get("id") for _r, b in buildings_flat])
    state.next_bldg_uid = next_after(state.bldg_uid)

    for p_idx, (r_idx, p) in enumerate(pops_flat):
        state.pop_id[p_idx] = int(p.get("id", p_idx))
        state.pop_region_id[p_idx] = r_idx
        state.pop_profession[p_idx] = PROF_ID_BY_NAME[str(p["profession"])]
        state.pop_culture[p_idx] = int(p.get("culture", 0))
        state.pop_religion[p_idx] = int(p.get("religion", 0))
        state.pop_generation[p_idx] = int(p.get("generation", 0))
        state.pop_residency_years[p_idx] = float(p.get("residency_years", 1.0))
        state.pop_size[p_idx] = int(p["size"])
        state.pop_wealth[p_idx] = float(p.get("wealth", 10.0))
        state.pop_cash[p_idx] = float(p.get("cash", 0.0))
        state.pop_sol[p_idx] = float(p.get("sol", 10.0))
        state.pop_literacy[p_idx] = float(p.get("literacy", 0.8))
        state.pop_radical_ratio[p_idx] = float(p.get("radical_ratio", 0.02))
        state.pop_loyalist_ratio[p_idx] = float(p.get("loyalist_ratio", 0.20))

    for e_idx, e in enumerate(edges):
        state.edge_id[e_idx] = int(e.get("id", e_idx))
        from_key = str(e.get("from") or e.get("from_code"))
        to_key = str(e.get("to") or e.get("to_code"))
        state.edge_from_region[e_idx] = region_code_to_idx[from_key]
        state.edge_to_region[e_idx] = region_code_to_idx[to_key]
        rt = str(e.get("route_type") or e.get("edge_type") or "ORBITAL_TRANSFER")
        state.edge_route_type[e_idx] = ROUTE_TYPE_BY_NAME[rt]
        state.edge_delta_v[e_idx] = float(e.get("delta_v", 0.0))
        state.edge_transit_weeks[e_idx] = int(e.get("transit_weeks", 1))
        state.edge_synodic_weeks[e_idx] = int(e.get("synodic_weeks", 1))
        state.edge_window_offset[e_idx] = int(e.get("window_offset", 0))
        state.edge_propellant_per_unit[e_idx] = float(e.get("propellant_per_unit", 0.0))
        state.edge_capacity_max[e_idx] = float(e.get("capacity_max", 10000.0))

    # A03: no "geography" key = a normal map-less scenario. A key that is present must be a usable map
    # binding; anything else (wrong type, missing or damaged map files) is an error, never "no map".
    if "geography" in raw:
        if not isinstance(raw["geography"], dict):
            raise GeographyError(f"geography: expected an object, got {type(raw['geography']).__name__}")
        bind_scenario_geography(state, raw["geography"], Path(path))

    bad_owner = owner_errors(state)  # M42-012: every owner points at a real country / pop / corporation
    if bad_owner:
        raise ValueError("; ".join(bad_owner))

    bad_anchor = anchor_errors(state)
    if bad_anchor:
        raise GeographyError("; ".join(bad_anchor))

    if raw.get("law_overrides"):
        load_law_overrides(state, list(raw["law_overrides"]), region_code_to_idx)

    if isinstance(raw.get("initial_milestones"), dict):
        state.global_milestones = {str(k): list(v) for k, v in raw["initial_milestones"].items()}

    if isinstance(raw.get("initial_leases"), list):
        for l_cfg in raw["initial_leases"]:
            lessee = str(l_cfg.get("lessee_country", ""))
            host = str(l_cfg.get("host_country", ""))
            reg_code = str(l_cfg.get("host_region", ""))
            if lessee in country_code_to_idx and host in country_code_to_idx and reg_code in region_code_to_idx:
                r_i = region_code_to_idx[reg_code]
                lat_d = float(np.rad2deg(float(state.region_latitude[r_i])))
                state.lease_treaties.append({
                    "lessee_country_id": country_code_to_idx[lessee],
                    "lessee_tag": lessee,
                    "host_country_id": country_code_to_idx[host],
                    "host_tag": host,
                    "host_region_id": r_i,
                    "host_region_name": state.region_display_names[r_i],
                    "latitude_deg": lat_d,
                    "launch_mult": round(1.0 + 0.003 * abs(lat_d), 3),
                    "weekly_fee": float(l_cfg.get("weekly_fee", 1500.0)),
                    "signed_week": 0,
                })

    _maybe_enable_pol21(state, pol21, pol21_profile, str(raw.get("scenario_id", "")), civil)
    # ETS-M43-C: the isolated 1836 farm-research pilot (OFF unless farm_pilot=True or ETS_M43C_FARM_PILOT=1)
    from game.economy.farm_pilot import maybe_enable as _farm_maybe_enable

    _farm_maybe_enable(state, farm_pilot, str(raw.get("scenario_id", "")))
    # ETS-M44-A: the isolated 1836 treaty pilot (OFF unless treaty_pilot=True or ETS_M44A_TREATY_PILOT=1)
    from game.diplomacy.treaties import maybe_enable as _treaty_maybe_enable

    # ETS-M44 ideology diplomacy: the only switch that lets the treaty pilot run with the political experiment
    from game.diplomacy import ideology_diplomacy as _ideo

    _treaty_maybe_enable(state, treaty_pilot, str(raw.get("scenario_id", "")),
                         allow_pol21=_ideo.requested(ideology_diplomacy))
    _ideo.check_enabled(state, ideology_diplomacy)
    # ETS-M45-CIVIL-SLICE: the isolated 1836 relief procurement pilot (OFF unless relief_pilot=True or
    # ETS_M45_RELIEF_PILOT=1); never together with the other experimental settings above
    from game.economy.relief_pilot import maybe_enable as _relief_maybe_enable

    _relief_maybe_enable(state, relief_pilot, str(raw.get("scenario_id", "")))
    # ETS-M5A-CIVIL-JOURNAL-R1: the isolated 1957 civilian journal entry (OFF unless civil_journal=True or
    # ETS_M5A_CIVIL_JOURNAL=1); 1957 only, never together with the other experimental settings above
    from game.history.civil_journal import maybe_enable as _journal_maybe_enable

    _journal_maybe_enable(state, civil_journal, str(raw.get("scenario_id", "")))
    # ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: the 2035 Shackleton uncrewed test start (OFF unless m5b_settlement=True;
    # the ETS_M5B_SETTLEMENT flag only offers that start in the dialog); 2035 only, never with another test setting.
    # ETS-M5B-ARCADIA-SETTLEMENT-FLOW-R1: m5b_settlement="m5b_arcadia_passengers" = the Arcadia passenger test instead
    from game.space.settlement import maybe_enable as _settle_maybe_enable

    _settle_maybe_enable(state, m5b_settlement, str(raw.get("scenario_id", "")))
    # ETS-M46-RESOURCE-DISCOVERY-R1: 1836 resource visibility and yearly discovery (OFF unless resource_discovery=True or
    # ETS_M46_RESOURCE_DISCOVERY=1); 1836 only, never together with the other experimental settings above
    from game.history.resource_discovery import maybe_enable as _resource_maybe_enable

    _resource_maybe_enable(state, resource_discovery, str(raw.get("scenario_id", "")), resource_data)
    # ETS-M5B-POWER-RULES-R1: the 2035 electricity fixes (OFF unless m5b_power=True or ETS_M5B_POWER_RULES=1); 2035 only,
    # never together with another experimental setting above, except the settlement test when the start also asks for
    # the combined test (ETS-M5B-COMBINED-SETTLEMENT-ENVELOPE-R1: m5b_combined=True or ETS_M5B_COMBINED=1)
    from game.economy.power_rules import maybe_enable as _power_maybe_enable
    from game.space import settlement_power as _pair

    _power_maybe_enable(state, m5b_power, str(raw.get("scenario_id", "")), with_settlement=_pair.requested(m5b_combined))
    _pair.check_enabled(state, m5b_combined)
    # ETS-M5C-D04-SETTLEMENT-A: payment for delivered oxygen/water by contract (OFF unless m5c_delivery=True or
    # ETS_M5C_DELIVERY_SETTLEMENT=1); last, because it is never combined with any setting above
    from game.economy.delivery_settlement import maybe_enable as _delivery_maybe_enable

    _delivery_maybe_enable(state, m5c_delivery, str(raw.get("scenario_id", "")))
    # ETS-M5B-BENNU-CASH-STAFFING-COMPARE-R1: two experimental rules to be compared (OFF unless m5b_staffing_cash=... or
    # ETS_M5B_STAFFING_CASH=staffing|cash|both); last, because they are never combined with any setting above
    from game.economy.staffing_cash import maybe_enable as _sc_maybe_enable

    _sc_maybe_enable(state, m5b_staffing_cash, str(raw.get("scenario_id", "")))
    return state


def _maybe_enable_pol21(state: SimState, pol21: bool | None, profile: str | Path | None, scenario_id: str = "",
                        civil: bool | None = None) -> None:
    from game.politics import civil_transition as _civil
    from game.politics import pol21 as _pol21

    requested = _pol21.env_requested() if pol21 is None else bool(pol21)
    want_civil = _civil.env_requested() if civil is None else bool(civil)
    if not requested:
        if civil:
            raise _civil.CivilError("정치운동·헌정 전환은 2.1B/C 정치 실험(1836)을 함께 켤 때만 쓸 수 있습니다")
        return
    from game.history.belgium_pilot import SCENARIO_ID as _BEL_PILOT

    if scenario_id == _BEL_PILOT:  # ETS-M4-6: the Belgium pilot is not combined with the politics experiments
        if pol21:
            raise _pol21.Pol21Error("M4-2.1B 정치 실험은 벨기에 플레이 파일럿(M4-6) 시나리오와 함께 켤 수 없습니다")
        _pol21.log.warning("ETS_POL21_EXPERIMENT ignored: %s keeps the default 1836 politics", scenario_id)
        return
    if profile is None and pol21 is None:
        profile = _pol21.env_profile()
    if int(state.pop_model_version) != 2:
        if pol21:
            raise _pol21.Pol21Error("M4-2.1B 정치 런타임은 인구 모델 2(1836 시나리오)에서만 켤 수 있습니다")
        _pol21.log.warning("ETS_POL21_EXPERIMENT ignored: pop model %s scenario keeps legacy politics",
                           state.pop_model_version)
        return
    _pol21.enable(state, profile, scenario_id=scenario_id)
    if want_civil:
        _civil.enable(state)  # ETS-M44-CIVIL-TRANSITION: its own block inside pol21 (absent = OFF)
