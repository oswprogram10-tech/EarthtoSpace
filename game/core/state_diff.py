"""Immutable CQRS StateDiff DTOs and builder for UI + ModernGL consumption."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np

from game.core.commands import SafetyMode
from game.core.construction_status import construction_note, construction_stall_texts
from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    GOOD_ID_BY_CODE,
    LAYER_EARTH,
    LOCAL_COMMS,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_COUNT,
    LOCAL_GOOD_DISPLAY_NAMES,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_SERVICES,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_TRANSPORTATION,
    LOCAL_WATER,
    M2_CORE_GOOD_IDS,
    MARKET_GOOD_COUNT,
    PROF_NAME_BY_ID,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
)
from game.core.display_names import region_display_name as _region_display_name
from game.core.engine import SimulationCore
from game.core.plant_cause import base_lines as _support_causes
from game.core.state import SimState
from game.core.week_label import week_date as _week_date
from game.economy.cargo_eta import cargo_eta as _cargo_eta
from game.economy.logistics import compute_next_window_weeks, get_country_propulsion_tier
from game.economy import farm_pilot as _farm_mod
from game.economy import life_support_account as _ls_account
from game.economy import procurement_check as _procurement
from game.economy import delivery_settlement as _delivery
from game.economy import power_rules as _power_rules
from game.economy import relief_pilot as _relief_mod
from game.economy.subsistence_trial import group_label
from game.economy.relief_pilot import view as _relief_view
from game.history.civil_journal import ENTRY_TITLE as _JOURNAL_TITLE, view as _journal_view
from game.history.resource_discovery import view as _resources_view
from game.space import arcadia_flow as _arcadia
from game.politics import law_gate as _law_gate
from game.politics import polity_foundation as _polity
from game.space import supply_readiness as _supply
from game.diplomacy.treaties import EVENT_KO as _TREATY_EVENT_KO, view as _treaty_view
from game.politics.independence import QUADRANT_NAMES, compute_region_independence_metrics
from game.politics.interest_groups import IG_SPECS, M3_IG_SPECS
from game.politics.laws import (
    LAW_GROUPS,
    M3_LAW_GROUPS,
    TRADE_LAW_GROUP,
    compute_law_pass_chance,
    get_enacted_law_option,
    law_weekly_step,
)
from game.space.leases import get_country_launch_sites_with_leases
from game.space.missions import (
    M3_MILESTONE_DEFS,
    M3_MISSION_SPECS,
    MILESTONE_DEFS,
    MISSION_SPECS,
    preview_launch,
)
from game.space.tech import (
    TECH_REJECT_REASON_TEXT,
    TECH_SPECS,
    can_research_tech,
    effective_tech_cost,
    missing_tech_prerequisites,
    tech_research_block_reason,
)


def _cu_member(st, union_id: int, p_cid: int) -> bool:
    """True when the player country is (or was) a member of this customs union (ETS-M44 alerts only)."""
    d = getattr(st, "m44_treaty", None) or {}
    b = d.get("customs_unions")
    if not b or not (0 <= p_cid < len(st.country_uid)):
        return False
    me = int(st.country_uid[p_cid])
    return any(int(u["id"]) == union_id and any(int(m["uid"]) == me for m in u["members"]) for u in b["unions"])


def _relief_event_text(ev: dict) -> str:
    """ETS-M45: one line for a relief pilot event (the same words the relief tab uses)."""
    kind = str(ev.get("type", ""))
    head = _relief_mod.EVENT_KO.get(kind, kind)
    oid = int(ev.get("order_id", 0))
    parts = [f"구호 발주 {oid}: {head}" if oid else head]
    for key, label in (("destroyed", "손실"), ("possible", "살 수 있던 양"), ("qty", "수량"), ("need", "부족분"),
                       ("served", "제공"),
                       ("money", "금액"), ("released", "약정 해제"), ("returned", "반환")):
        if key in ev:
            parts.append(f"{label} {float(ev[key]):,.0f}")
    # ETS-M45-CIVIL-SLICE-FIX P2: grain over the destination's storage limit is lost; the ledger's figure is shown
    over = float(ev["qty"]) - float(ev["stored"]) if "stored" in ev and "qty" in ev else float(ev.get("excess", 0.0))
    if over > 1e-9:
        parts.append(f"창고 한도 초과 소실 {over:,.2f}")
    why = _relief_mod.why_text(str(ev.get("why", "")))
    if why:
        parts.append(f"사유: {why}")
    return " · ".join(parts)


def _treaty_event_ko(kind: str) -> str:
    return _TREATY_EVENT_KO.get(kind, kind)


@dataclass(frozen=True, slots=True)
class TickHeader:
    week: int
    date_str: str
    era: int
    paused: bool
    speed: int
    tick_ms: float
    player_country_id: int


@dataclass(frozen=True, slots=True)
class CountrySummary:
    country_id: int
    tag: str
    name: str
    color_hex: str
    treasury: float
    net_balance: float
    weekly_expense: float
    investment_pool: float
    bureaucracy: float
    authority: float
    influence: float
    gdp: float
    avg_sol: float
    prestige: float
    tax_level: int
    construction_paused: bool
    emergency_supply: bool
    active_tech_id: int
    active_tech_code: str
    active_tech_name: str
    tech_progress: float
    tech_cost: float
    unlocked_techs: tuple[int, ...]
    enacting_law_id: int
    enacting_law_name: str
    law_progress: float
    launchpad_slots: int
    rocket_reliability: float
    short_name: str = ""  # M42-011: shown where space is short (HUD, map labels); name stays the full name


@dataclass(frozen=True, slots=True)
class AlertItem:
    severity: str  # "CRITICAL" | "WARN" | "INFO"
    category: str  # "LIFE_SUPPORT" | "LAUNCH" | "MILESTONE" | "FISCAL" | "TECH" | "LAW" | "JOURNAL" (ETS-M5A)
    region_id: int
    message: str


@dataclass(frozen=True, slots=True)
class BarTelemetry:
    supply: float
    demand: float
    deficit_ratio: float
    stockpile: float
    stockpile_max: float


@dataclass(frozen=True, slots=True)
class BuildingSummary:
    bldg_id: int
    key: str
    name: str
    tier: int
    level: int
    active_pm: int
    efficiency: float
    employment_ratio: float
    cash_reserve: float
    profit: float
    is_bankrupt: bool
    # ETS-M43-C farm pilot (OFF: ""): "traditional" / "intensive" on the pilot country's farms, and why the
    # player cannot switch it now ("" = can)
    pilot_pm: str = ""
    pilot_lock: str = ""
    # UI-ACC-R1 (C): what this week's production was limited by, read from the engine's own arrays (unchanged):
    # bldg_min_input_ratio (stage 5: the input received / needed, the scarcest market input), and how many of the
    # market inputs it needs were received at all. `efficiency` above is the facility's own (power, heat, throttle).
    input_ratio: float = 1.0
    inputs_needed: int = 0
    inputs_received: int = 0
    # The player's own buildings: waiting expansion orders and why they stand still. On the four unbuilt 1957 sites
    # (ETS-M5B-1957-PROCUREMENT-GUARD) the orders with their deposits, and why a new one could not get its materials.
    build_note: str = ""


@dataclass(frozen=True, slots=True)
class PopSummary:
    pop_id: int
    profession: str
    size: int
    sol: float
    wealth: float
    radical_ratio: float
    group: tuple[str, str] | None = None  # ETS-M5B-SUBSISTENCE trial, ON only: household group and what it means


@dataclass(frozen=True, slots=True)
class LocalGoodEntry:
    good_idx: int
    name: str
    supply: float
    demand: float
    price: float
    deficit_ratio: float
    # UI-ACC-R1 (B): True when nobody here orders this good this week. Only for the goods whose demand the weekly
    # stage 2 never rewrites (transport, services, comms): stage 4 skips a region without orders, so the row still
    # holds an earlier week's demand and shortage; the screen says "수요 없음" instead. Engine arrays are unchanged.
    no_current_demand: bool = False


@dataclass(frozen=True, slots=True)
class RegionSummary:
    region_id: int
    code: str
    name: str
    layer: int
    node_type: int
    is_space: bool
    owner_country_id: int
    owner_tag: str
    market_id: int
    explored: bool
    latitude_deg: float
    launch_mult: float
    gravity_g: float
    radiation: float
    market_access: float
    power: BarTelemetry
    oxygen: BarTelemetry
    water: BarTelemetry
    thermal: BarTelemetry
    habitation: BarTelemetry
    shielding: BarTelemetry
    total_pop: int
    avg_sol: float
    turmoil: float
    weekly_deaths: int
    buildings: tuple[BuildingSummary, ...]
    pops: tuple[PopSummary, ...]
    local_goods: tuple[LocalGoodEntry, ...]
    # ETS-M45-R6-UI: the region's permanent uid and the permanent uids of its map provinces (province index order),
    # read from the same completed state as the rest of this summary. The region edit windows open from these
    # without reading the simulation state again (which waits for a running week).
    region_uid: int = -1
    province_uids: tuple[int, ...] = ()
    # ETS-M4-POWER-OUTAGE-CAUSE-R1: why this space base's support plants ran short last week
    support_causes: tuple[str, ...] = ()
    # ETS-M5C-POLICY-UI-TRUTH-R1: another country's unexplored space site (polity_foundation.site_shown). Only its name,
    # place and natural facts are filled in; owner, market, people, facilities and goods are left out of the screen data.
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class RegionEditFacts:
    """ETS-M45-R6-UI: the fields game.geo.region_edit's support checks read from a StateSnapshot, copied (read-only)
    from the same completed state as the StateDiff that carries them. ``split_support`` / ``rename_support`` give the
    same verdict on these as on a StateSnapshot of that state; the engine checks every edit command again when it
    applies it."""

    region_uids: np.ndarray
    region_owner_country_id: np.ndarray
    region_layers: np.ndarray
    region_node_types: np.ndarray
    region_display_names: tuple[str, ...]
    region_codes: tuple[str, ...]
    province_uids: np.ndarray
    province_region_id: np.ndarray
    # ETS-M45-R7-LOAD-BOUNDARY: the UI worker's load generation of this screen (game.ui.worker stamps it; -1 = none).
    # The edit windows put it into their commands, so a request from a replaced save is dropped after a load.
    timeline: int = -1


@dataclass(frozen=True, slots=True)
class MarketGoodEntry:
    good_id: int
    code: str
    name: str
    base_price: float
    current_price: float
    delta_pct: float
    buy_orders: float
    sell_orders: float


@dataclass(frozen=True, slots=True)
class TradeRouteEntry:
    route_id: int
    exporter_market: int
    exporter_tag: str
    importer_market: int
    importer_tag: str
    good_id: int
    good_name: str
    volume: float
    transport_cost: float
    deficit_streak: int


@dataclass(frozen=True, slots=True)
class LogisticsEdgeEntry:
    edge_id: int
    from_region: int
    to_region: int
    from_name: str
    to_name: str
    delta_v: float
    synodic_weeks: int
    phase_penalty: float
    effective_surcharge: float
    utilization: float


@dataclass(frozen=True, slots=True)
class SynodicWindowEntry:
    edge_id: int
    route_name: str
    synodic_weeks: int
    phase_penalty: float
    window_open: bool
    next_window_weeks: int
    effective_surcharge: float


@dataclass(frozen=True, slots=True)
class StockpileStatusEntry:
    region_name: str
    good_name: str
    amount: float
    max_capacity: float
    fill_pct: float
    status: str


@dataclass(frozen=True, slots=True)
class InTransitCargoEntry:
    cargo_id: int
    origin_name: str
    dest_name: str
    good_name: str
    qty: float
    eta_week: int  # stored arrival week of the current leg; stale while waiting for a window (see status)
    # ETS-M5C-WEEK-DISPLAY-TRUTH-R1 (game.economy.cargo_eta): what may truthfully be said, in top-bar dates
    status: str = ""  # e.g. "구간 1/2 2035년 W05 중계지 … 도착 예정 …" or "… 창 대기 — 다음 창 2036년 W03 (…)"
    state: str = ""  # cargo_eta.MOVING / WAITING / BLOCKED
    status_short: str = ""  # the table cell: the leading fact of ``status`` (which is the cell's tooltip)


@dataclass(frozen=True, slots=True)
class MarketSummary:
    player_market_id: int
    goods: tuple[MarketGoodEntry, ...]
    routes: tuple[TradeRouteEntry, ...]
    edges: tuple[LogisticsEdgeEntry, ...]
    market_options: tuple[tuple[int, str], ...]
    propulsion_tier: str = "화학 로켓 (Era 4)"
    windows: tuple[SynodicWindowEntry, ...] = ()
    stockpiles: tuple[StockpileStatusEntry, ...] = ()
    in_transit: tuple[InTransitCargoEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class LaunchSiteOption:
    region_id: int
    name: str
    latitude_deg: float
    launch_mult: float


@dataclass(frozen=True, slots=True)
class LaunchPreviewSummary:
    mission_id: str
    mission_name: str
    safety_mode: str
    reliability: float
    cash_cost: float
    propellant_cost: float
    duration_weeks: int
    prestige_reward: float
    is_manned: bool


@dataclass(frozen=True, slots=True)
class ActiveMissionEntry:
    country_tag: str
    mission_id: str
    mission_name: str
    safety_mode: str
    remaining_weeks: int
    total_weeks: int
    reliability: float


@dataclass(frozen=True, slots=True)
class MilestoneEntry:
    milestone_id: str
    name: str
    holders: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TechEntry:
    idx: int
    tech_id: str
    name: str
    era: int
    cost: float
    progress: float
    owned: bool
    available: bool
    active: bool
    effect_summary: str
    lock_reason: str = ""  # why the player cannot start it now ("" if available), D01
    # UI-ACC-R1 (D): for an owned tech, the research target cost in force when it was completed, when the engine's
    # state proves it (-1.0: not recorded). `cost` above is this week's quote, which falls as other countries own it.
    cost_at_completion: float = -1.0


START_GRANT_PROGRESS = 999999.0  # game.core.loader: progress of a tech listed in a country's unlocked_techs (a start grant)


def completed_tech_cost(st, country_idx: int, tech_idx: int) -> float:
    """UI-ACC-R1 (D): the target cost an owned tech was completed at, or -1.0 when the state does not record it.

    Read only. With research_frontier_cost_mult M > 1 (fixed by the scenario), advance_research_week sets the progress
    of a tech to exactly its effective cost on the week it is completed, and an owned tech's progress is not touched
    again; effective costs lie in [base, base x M]. A tech owned from the start (loader: progress 999999) or by any
    other path holds no such value (judged first, for every M). With M <= 1 the cost of a tech that research completed is the base
    cost at every moment, so that is the cost."""
    from game.space.tech import TECH_SPECS

    if int(st.country_tech_owned[country_idx, tech_idx]) == 0:
        return -1.0
    base = float(TECH_SPECS[tech_idx].cost)
    m = float(st.research_frontier_cost_mult)
    prog = float(st.country_tech_progress[country_idx, tech_idx])
    # First: what the state cannot have recorded. A tech given at the start (loader sentinel 999999) or owned with progress
    # below its cost was not completed by research in this game: no cost was paid or recorded, whatever the multiplier is.
    if prog >= START_GRANT_PROGRESS or prog < base:
        return -1.0
    if m <= 1.0:
        return base  # completed by research, and the cost never moved
    if prog <= base * m * (1.0 + 1e-12):
        return prog
    return -1.0


def _farm_pilot_pm(st: SimState, b: int, owner: int, p_cid: int, farm_c: int) -> tuple[str, str]:
    """ETS-M43-C: (method, lock text) of one building for the pilot button; ("", "") when not a pilot farm."""
    if not st.m43_farm or owner != farm_c or farm_c < 0 or str(st.bldg_idx_to_key[b]) != _farm_mod.FARM_KEY:
        return "", ""
    on = _farm_mod.is_intensive(st, b)
    target = _farm_mod.PM_TRADITIONAL if on else _farm_mod.PM_INTENSIVE
    why = "BUILDING_BANKRUPT" if st.bldg_is_bankrupt[b] != 0 else _farm_mod.pm_block(st, p_cid, b, target, p_cid)
    return ("intensive" if on else "traditional"), ("" if why is None else _farm_mod.REASON_KO.get(why, why))


def _farm_pilot_tech_entries(st: SimState, p_cid: int) -> tuple["TechEntry", ...]:
    """ETS-M43-C: the pilot tech row of the research window (none when OFF)."""
    if not st.m43_farm:
        return ()
    pt, r = _farm_mod.PILOT_TECH, st.m43_farm["research"]
    why = _farm_mod.research_block(st, p_cid, p_cid)
    return (TechEntry(idx=-1, tech_id=pt.tech_id, name=pt.name, era=pt.era, cost=float(pt.cost),
                      progress=float(r["progress"]), owned=bool(r["owned"]), available=why is None,
                      active=bool(r["active"]), effect_summary=pt.effect_summary,
                      lock_reason="" if why is None else _farm_mod.REASON_KO.get(why, why)),)


def tech_lock_reason_text(st: SimState, country_idx: int, tech_idx: int) -> str:
    """Player-facing reason a tech cannot be started now, or "" if it can."""
    reason = tech_research_block_reason(st, country_idx, tech_idx)
    if reason is None:
        return ""
    if reason == "TECH_PREREQ_MISSING":
        return "선행 기술 부족: " + ", ".join(missing_tech_prerequisites(st, country_idx, tech_idx))
    return TECH_REJECT_REASON_TEXT.get(reason, reason)


@dataclass(frozen=True, slots=True)
class LeaseTreatyEntry:
    lessee_tag: str
    host_country_id: int
    host_tag: str
    host_region_id: int
    host_region_name: str
    latitude_deg: float
    launch_mult: float
    weekly_fee: float


@dataclass(frozen=True, slots=True)
class LeaseHostOption:
    host_country_id: int
    host_tag: str
    host_region_id: int
    region_name: str
    latitude_deg: float
    launch_mult: float


@dataclass(frozen=True, slots=True)
class SpaceAgencySummary:
    launch_sites: tuple[LaunchSiteOption, ...]
    mission_previews: tuple[LaunchPreviewSummary, ...]
    active_missions: tuple[ActiveMissionEntry, ...]
    milestones: tuple[MilestoneEntry, ...]
    techs: tuple[TechEntry, ...]
    launch_experience: int = 0
    budget_cut_weeks: int = 0
    leases: tuple[LeaseTreatyEntry, ...] = ()
    lease_hosts: tuple[LeaseHostOption, ...] = ()


@dataclass(frozen=True, slots=True)
class IGEntry:
    ig_id: str
    name: str
    stance: str
    clout: float
    approval: float
    in_government: bool


@dataclass(frozen=True, slots=True)
class LawOptionEntry:
    option_id: str
    name: str
    effect_summary: str
    weekly_step: float  # percent points an enactment of this law advances a week (a started law never fails)
    is_enacted: bool


@dataclass(frozen=True, slots=True)
class LawGroupEntry:
    group_idx: int
    name: str
    enacted_id: str
    enacted_name: str
    options: tuple[LawOptionEntry, ...]
    group_id: str = ""


@dataclass(frozen=True, slots=True)
class ColonyIndependenceEntry:
    region_id: int
    region_name: str
    will_w: float
    capability_k: float
    autonomy_a: float
    taxation_t: float
    identity_c: float
    self_suff_s: float
    defense_d: float
    quadrant_name: str
    crisis_weeks: int
    has_active_crisis: bool
    # ETS-M5C-NEGOTIATION-SELECTION-GUARD-R1: the region's permanent uid, so the politics screen can check that the row
    # the player selected is still the same region when a crisis button is pressed (0 = unknown: never actionable).
    region_uid: int = 0


@dataclass(frozen=True, slots=True)
class BillOptionEntry:
    """M4-2.1C: one option of the 23 priority categories, with the same eligibility answer the AI reads."""

    law_id: str
    name: str
    category: str
    category_name: str
    status: str  # SUPPORTED / LOCKED (support table)
    code: str  # eligibility code for the player (OK = may propose)
    reason: str
    is_current: bool
    yes: float  # interest-group power share supporting (demand), -1 when not judged; not a vote, not seats
    no: float  # interest-group power share opposing
    outcome: str  # IG support determination now: SUPPORTED / OPPOSED / UNDETERMINED ("" when not judged)


@dataclass(frozen=True, slots=True)
class BillsSummary:
    """M4-2.1C experimental bills of the player's country (None in PoliticsSummary when OFF)."""

    body: str  # the regime that holds final approval and whether its rule is defined
    pref_source: str
    pref_missing: str
    gate_010: tuple[str, ...]
    options: tuple[BillOptionEntry, ...]
    active_bill_id: int
    active_text: str
    history: tuple[str, ...]
    input_status: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True, slots=True)
class PoliticsSummary:
    igs: tuple[IGEntry, ...]
    law_groups: tuple[LawGroupEntry, ...]
    revolution_risk: float
    colonies: tuple[ColonyIndependenceEntry, ...] = ()
    releasable_regions: tuple[tuple[int, str], ...] = ()
    bills: BillsSummary | None = None
    # ETS-M44-A isolated treaty pilot (None = OFF): game.diplomacy.treaties.TreatyView, the codes the engine applies
    treaties: object | None = None
    # ETS-M44-CIVIL-TRANSITION (None = OFF): game.politics.civil_transition.CivilView, the codes the engine applies
    civil: object | None = None


@dataclass(frozen=True, slots=True)
class OutlinerSummary:
    active_missions: tuple[ActiveMissionEntry, ...]
    life_support_warnings: tuple[AlertItem, ...]
    active_tech_text: str
    active_law_text: str


@dataclass(frozen=True, slots=True)
class RendererFrameData:
    """Contiguous arrays uploaded to ModernGL 1D Texture / Texture Buffer."""

    week: int
    region_ids: np.ndarray
    node_names: tuple[str, ...]
    node_codes: tuple[str, ...]
    node_layer: np.ndarray  # int32 [N]
    node_visual_xy: np.ndarray  # float32 [N, 2]
    node_orbit_radius: np.ndarray  # float32 [N]
    node_orbit_angle_deg: np.ndarray  # float32 [N]
    node_owner_rgba: np.ndarray  # float32 [N, 4]
    node_lens_scalars: np.ndarray  # float32 [N, 4]: (political, launch_eff, ls_health, resources)
    node_flags: np.ndarray  # int32 [N]: bit0=explored, bit1=alert, bit2=is_space
    edge_endpoints: np.ndarray  # int32 [E, 2]
    edge_metrics: np.ndarray  # float32 [E, 3]: (delta_v, phase_penalty, utilization)
    # M4-1 geography (docs/m4_1_plan.md): dense province index -> region index (-1 = none). Empty without a map.
    province_region_index: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    geo_map_id: str = ""
    region_owner_id: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))  # [N], -1 = none


@dataclass(frozen=True, slots=True)
class StateDiff:
    tick: TickHeader
    player: CountrySummary
    alerts: tuple[AlertItem, ...]
    regions: tuple[RegionSummary, ...]
    markets: MarketSummary
    space_agency: SpaceAgencySummary
    politics: PoliticsSummary
    outliner: OutlinerSummary
    render_frame: RendererFrameData
    farm_pilot: object | None = None  # ETS-M43-C: game.economy.farm_pilot.FarmPilotView (None = OFF)
    relief: object | None = None  # ETS-M45: game.economy.relief_pilot.ReliefView (None = OFF)
    journal: object | None = None  # ETS-M5A: game.history.civil_journal.JournalView (None = OFF)
    settlement: object | None = None  # ETS-M5B: game.space.settlement.SettlementView (None = OFF)
    supply: object | None = None  # ETS-M5B: game.space.supply_readiness.SupplyView (None = OFF or not 2035 Shackleton)
    arcadia: object | None = None  # ETS-M5B-ARCADIA-R1: game.space.arcadia_flow.ArcadiaView (None = OFF)
    resources: object | None = None  # ETS-M46: game.history.resource_discovery.ResourceView (None = OFF)
    edit_facts: RegionEditFacts | None = None  # ETS-M45-R6-UI: region edit facts of this completed state
    polity: object | None = None  # ETS-M5C: game.politics.polity_foundation.PolityView (None = OFF)
    power_rules: str = ""  # ETS-M5B-POWER-RULES-R1: the notice while the opt-in power rules are on ("" = OFF)
    # ETS-M5C-D04-LIFESUPPORT-R1: last week's oxygen/water need, delivery and payers by region id (read-only)
    life_support: Mapping[int, _ls_account.LifeSupportAccount] = field(default_factory=dict)
    # ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R2: the UI worker's load generation of the game shown (game.ui.worker stamps it;
    # the engine never reads it). -1 = not from the worker.
    timeline: int = -1
    delivery: Mapping[int, _delivery.BaseView] | None = None  # ETS-M5C-D04-SETTLEMENT-A: own space bases (None = OFF)


def _ro(arr) -> np.ndarray:
    """A read-only copy (as game.core.snapshot does for a StateSnapshot)."""
    c = np.array(arr, copy=True)
    c.setflags(write=False)
    return c


def _hex_to_rgba(hex_str: str) -> tuple[float, float, float, float]:
    s = hex_str.lstrip("#")
    if len(s) != 6:
        return (0.22, 0.74, 0.97, 1.0)
    r = int(s[0:2], 16) / 255.0
    g = int(s[2:4], 16) / 255.0
    b = int(s[4:6], 16) / 255.0
    return (r, g, b, 1.0)


def _settlement_view(st, p_cid: int):
    """ETS-M5B settlement test (ON only): read-only view of the base, its support gates and passenger groups."""
    from game.space.settlement import view

    return view(st, p_cid)


def _format_week_date(week: int, start_year: int = 2035) -> str:
    """The top bar's date words; shared with every screen through game.core.week_label."""
    return _week_date(week, start_year)


def _pause_found(st, bill: dict) -> str:
    """What the last PAUSED record of this bill found (missing file / a different file), for the bill line."""
    for rec in reversed(st.pol21["bills"]["ledger"]):
        if int(rec["bill_id"]) == int(bill["bill_id"]) and rec["event"] == "PAUSED":
            found = rec["detail"].get("found", "")
            return f" ({found})" if found else ""
    return ""


def _civil_view(st: SimState):
    if not st.pol21 or "civil" not in st.pol21:
        return None
    from game.politics.civil_transition import view

    return view(st)


def _bills_summary(st: SimState, p_cid: int) -> BillsSummary | None:
    """M4-2.1C: the read-only BillsView (the same one the AI gets in the snapshot) for the player's country."""
    if not st.pol21 or "bills" not in st.pol21:
        return None
    from game.politics import bills as _bills
    from game.politics.pol21 import INPUT_STATUS
    from game.politics.registry import registry

    v = _bills.view(st, p_cid)
    reg = registry()
    dem = {lid: (y, n, o) for lid, y, n, o in v.demands.get(p_cid, ())}
    opts: list[BillOptionEntry] = []
    for row in v.support:
        cat = reg.category(row["category"])
        cur = int(st.country_laws[p_cid, cat.slot])
        for o in cat.options:
            code, why = v.eligibility(p_cid, o.id, True)
            y, n, out = dem.get(o.id, (-1.0, -1.0, ""))
            opts.append(BillOptionEntry(law_id=o.id, name=o.name_ko, category=cat.id, category_name=cat.name_ko,
                                        status=row["status"], code=code, reason=why, is_current=(o.value == cur),
                                        yes=float(y), no=float(n), outcome=out))
    active = next((b for b in v.bills if int(b["country"]) == p_cid and b["stage"] in _bills.ACTIVE_STAGES), None)
    if active is not None:
        sup = active.get("last_support") or {}
        paused = active.get("paused") or ""
        act = (f"법안 #{active['bill_id']} {active['law_id']} — {_bills.STAGE_KO[active['stage']]} "
               f"(심의 {active['progress']}/{int(_bills.balance()['deliberation_weeks'])}주, {active['round']}차 협상, "
               f"실패 {active['failures']}회, 최근 이해집단 지지 판정 "
               f"{_bills.SUPPORT_KO.get(sup.get('outcome', ''), '-')}, 선호 원천 {active['pref']['name']} 고정, 비용 0·미정)")
        if paused:
            if active["stage"] == _bills.APPROVED:
                act += (f" — 시행 멈춤(최종 승인은 그대로, 재승인 없음): {_bills.REASON_KO.get(paused, paused)}"
                        f"{_pause_found(st, active)}")
            else:
                act += f" — 판정 멈춤: {_bills.REASON_KO.get(paused, paused)}{_pause_found(st, active)}"
        if active["stage"] == _bills.AWAITING and active.get("result"):
            act += f" — {active['result']}"
    else:
        act = "진행 중인 법안 없음"
    hist = tuple(
        f"#{b['bill_id']} {b['law_id']}: {_bills.STAGE_KO[b['stage']]}" + (f" — {b['result']}" if b.get("result") else "")
        for b in v.bills if int(b["country"]) == p_cid)
    auth = v.authority[p_cid]
    body = (f"체제: {v.body[p_cid]} — 이해집단 지지 판정은 정당·의석·표결이 아님(정당 M4-6). 최종 승인: "
            + (f"합성 시험 기관 {auth['authority']} ({auth['source']})" if auth["executable"]
               else "규칙 미정의 → 승인 대기(이해집단 지지만으로 승인·시행 안 함)"))
    return BillsSummary(body=body, pref_source=v.pref_source, pref_missing=v.pref_missing, gate_010=v.gate_010,
                        options=tuple(opts), active_bill_id=int(active["bill_id"]) if active is not None else -1,
                        active_text=act, history=hist[-8:], input_status=INPUT_STATUS)


def market_good_ids(st: SimState) -> tuple[int, ...]:
    """Goods the market screen lists: the core list, then every other market good this game's buildings make or use
    (coal in 1836, for example), in good order. Fixed by the building data, so the list does not jump week to week."""
    ids = np.unique(np.concatenate((st.bldg_in_good_ids.ravel(), st.bldg_out_good_ids.ravel())))
    extra = [int(g) for g in ids if 0 <= g < MARKET_GOOD_COUNT and int(g) not in M2_CORE_GOOD_IDS]
    return M2_CORE_GOOD_IDS + tuple(extra)


# Design 8.3.5: a law without a subject is not offered (terraforming in a world without a single celestial body).
_SPACE_ONLY_LAWS = frozenset({"law.env_terraforming"})


def _law_in_force(st, c: int, grp) -> tuple[str, str]:
    """(option id, name) of the law in force; a value the player's list does not offer keeps its registered name."""
    val = int(st.country_laws[c, grp.group_idx])
    if all(o.value != val for o in grp.options):
        from game.politics.registry import registry

        o = registry().option_at(grp.group_idx, val)
        return ("", "정해지지 않음") if o is None else (o.id, o.name_ko)
    cur = get_enacted_law_option(st, c, grp.group_idx)
    return cur.option_id, cur.name


def build_state_diff(
    core: SimulationCore,
    player_country_id: int = 0,
    paused: bool = True,
    speed: int = 1,
    tick_ms: float | None = None,
) -> StateDiff:
    """Construct immutable StateDiff snapshot from SimulationCore."""
    st = core.state
    n_c = int(st.country_id.shape[0])
    p_cid = max(0, min(player_country_id, max(0, n_c - 1)))
    eff_tick_ms = float(core.last_tick_ms if tick_ms is None else tick_ms)

    # Aggregate GDP & pop SoL per country
    n_r = int(st.region_id.shape[0])
    n_b = int(st.bldg_id.shape[0])
    farm_c = _farm_mod.pilot_country(st) if st.m43_farm else -1  # ETS-M43-C (OFF: -1)
    n_p = int(st.pop_id.shape[0])

    # Build regions
    regions_out: list[RegionSummary] = []
    alerts: list[AlertItem] = []
    ls_warnings: list[AlertItem] = []

    country_gdp = np.zeros(n_c, dtype=np.float64)
    country_pop_sum = np.zeros(n_c, dtype=np.float64)
    country_sol_weighted = np.zeros(n_c, dtype=np.float64)

    node_owner_rgba = np.zeros((n_r, 4), dtype=np.float32)
    node_lens_scalars = np.zeros((n_r, 4), dtype=np.float32)
    node_flags = np.zeros(n_r, dtype=np.int32)

    projects_of: dict[int, list[dict]] = {}  # building -> its waiting expansion orders, in queue order
    for q in st.construction_queue:
        projects_of.setdefault(int(q["building_id"]), []).append(q)

    def for_sale(r: int, code: str) -> bool:
        g, m = GOOD_ID_BY_CODE.get(code, -1), int(st.region_market_id[r])
        known = 0 <= g < GENERAL_GOOD_END and 0 <= m < st.market_sell_orders.shape[0]
        return known and float(st.market_sell_orders[m, g]) > 0.0

    stall_texts = construction_stall_texts(
        st.construction_queue, p_cid, float(st.country_construction_capacity[p_cid]) if n_c else 0.0,
        bool(st.country_construction_paused[p_cid]) if n_c else False, for_sale)

    # ETS-M45-R6-UI: each region's map provinces by permanent uid, in province index order
    prov_rid = np.asarray(st.province_region_id)
    prov_uid = np.asarray(st.province_uid)
    prov_order = np.argsort(prov_rid, kind="stable")
    prov_sorted = prov_rid[prov_order]
    prov_lo = np.searchsorted(prov_sorted, np.arange(n_r), side="left")
    prov_hi = np.searchsorted(prov_sorted, np.arange(n_r), side="right")

    # UI-ACC-R1 (B): this week's residents' orders of the local goods stage 2 leaves without a demand, summed as stage 4
    # (game/economy/market.py 3a) sums them; read only
    lg_stale = (LOCAL_TRANSPORTATION, LOCAL_SERVICES, LOCAL_COMMS)
    lg_order_now = np.zeros((n_r, LOCAL_GOOD_COUNT), dtype=np.float64)
    if st.pop_size.shape[0] > 0:
        live = (st.pop_size > 0) & (st.pop_region_id >= 0) & (st.pop_region_id < n_r)
        for lg in lg_stale:
            np.add.at(lg_order_now[:, lg], st.pop_region_id[live], st.pop_order_good_qty[live, LOCAL_GOOD_OFFSET + lg])

    for r in range(n_r):
        oc = int(st.region_owner_country_id[r])
        oc_tag = st.country_idx_to_code[oc] if 0 <= oc < len(st.country_idx_to_code) else f"C{oc}"
        r_name = _region_display_name(st, r)  # display only: the scenario's "(미탐사)" label goes once explored (saved flag)
        layer = int(st.region_layer[r])
        is_space = layer != LAYER_EARTH
        explored = bool(st.region_explored[r] != 0)
        lat_deg = float(np.rad2deg(float(st.region_latitude[r])))
        launch_mult = 1.0 if is_space else round(1.0 + 0.003 * abs(lat_deg), 3)

        # Buildings in this region
        b_list: list[BuildingSummary] = []
        for b in range(n_b):
            if int(st.bldg_region_id[b]) != r:
                continue
            pilot_pm, pilot_lock = _farm_pilot_pm(st, b, oc, p_cid, farm_c)
            b_note = ""
            if oc == p_cid and b < len(st.bldg_idx_to_key):
                try:
                    b_note = _procurement.build_note(st, r, st.bldg_idx_to_key[b], p_cid)
                except Exception:  # the note is only a hint: it must never stop the screen data from being built
                    b_note = ""
            b_rev = float(st.bldg_revenue[b])
            b_cost = float(st.bldg_input_cost[b] + st.bldg_wages_paid[b] + st.bldg_taxes_paid[b])
            if 0 <= oc < n_c:
                country_gdp[oc] += max(0.0, b_rev - float(st.bldg_input_cost[b]))
            b_key = st.bldg_idx_to_key[b] if b < len(st.bldg_idx_to_key) else f"bldg_{b}"
            b_name = st.bldg_display_names[b] if b < len(st.bldg_display_names) else b_key
            in_slots = [k for k in range(4) if 0 <= int(st.bldg_in_good_ids[b, k]) < MARKET_GOOD_COUNT
                        and float(st.bldg_in_qty_per_lvl[b, k]) > 0.0]
            b_list.append(
                BuildingSummary(
                    bldg_id=b,
                    key=b_key,
                    name=b_name,
                    tier=int(st.bldg_tier[b]),
                    level=int(st.bldg_level[b]),
                    active_pm=int(st.bldg_active_pms[b, 0]),
                    efficiency=float(st.bldg_efficiency[b]),
                    employment_ratio=float(st.bldg_employment_ratio[b]),
                    cash_reserve=float(st.bldg_cash_reserve[b]),
                    profit=b_rev - b_cost,
                    is_bankrupt=bool(st.bldg_is_bankrupt[b] != 0),
                    pilot_pm=pilot_pm,
                    pilot_lock=pilot_lock,
                    input_ratio=float(st.bldg_min_input_ratio[b]),
                    inputs_needed=len(in_slots),
                    inputs_received=sum(1 for k in in_slots if float(st.bldg_alloc_in_qty[b, k]) > 0.0),
                    build_note=b_note or (construction_note(projects_of.get(b, []), stall_texts) if oc == p_cid else ""),
                )
            )

        # Pops in this region
        p_list: list[PopSummary] = []
        r_pop_sum = 0
        r_sol_sum = 0.0
        for p in range(n_p):
            if int(st.pop_region_id[p]) != r:
                continue
            sz = int(st.pop_size[p])
            sol = float(st.pop_sol[p])
            r_pop_sum += sz
            r_sol_sum += sz * sol
            if 0 <= oc < n_c:
                country_pop_sum[oc] += sz
                country_sol_weighted[oc] += sz * sol
            prof_id = int(st.pop_profession[p])
            prof_name = PROF_NAME_BY_ID[prof_id] if 0 <= prof_id < len(PROF_NAME_BY_ID) else "UNKNOWN"
            pop_group = None
            if st.m5b_subsistence:  # ETS-M5B-SUBSISTENCE trial, ON only: which of the household groups the row is
                pop_group = group_label(st, p)
            p_list.append(
                PopSummary(
                    pop_id=p,
                    profession=prof_name,
                    size=sz,
                    sol=sol,
                    wealth=float(st.pop_wealth[p]),
                    radical_ratio=float(st.pop_radical_ratio[p]),
                    group=pop_group,
                )
            )
        r_avg_sol = (r_sol_sum / r_pop_sum) if r_pop_sum > 0 else 10.0

        def _bar(lg_idx: int, sp_idx: int | None = None) -> BarTelemetry:
            sup = float(st.region_local_goods[r, lg_idx, 0])
            dem = float(st.region_local_goods[r, lg_idx, 1])
            d_r = float(st.region_local_goods[r, lg_idx, 3])
            if sp_idx is not None:
                stk = float(st.region_stockpile[r, sp_idx])
                stk_max = float(st.region_stockpile_max[r, sp_idx])
            else:
                stk = 0.0
                stk_max = 0.0
            return BarTelemetry(sup, dem, d_r, stk, stk_max)

        power_bar = BarTelemetry(
            float(st.region_local_goods[r, LOCAL_ELECTRICITY, 0]),
            float(st.region_local_goods[r, LOCAL_ELECTRICITY, 1]),
            float(st.region_local_goods[r, LOCAL_ELECTRICITY, 3]),
            float(st.region_emergency_power_reserve[r]),
            float(st.region_max_battery_cap[r]),
        )
        o2_bar = _bar(LOCAL_OXYGEN, 10)  # gid 57 - 47
        h2o_bar = _bar(LOCAL_WATER, 11)  # gid 58 - 47
        therm_bar = _bar(LOCAL_THERMAL)
        hab_bar = _bar(LOCAL_HABITATION)
        shld_bar = _bar(LOCAL_SHIELDING)

        lg_entries = tuple(
            LocalGoodEntry(
                good_idx=lg,
                name=LOCAL_GOOD_DISPLAY_NAMES.get(lg, f"local_{lg}"),
                supply=float(st.region_local_goods[r, lg, 0]),
                demand=float(st.region_local_goods[r, lg, 1]),
                price=float(st.region_local_goods[r, lg, 2]),
                deficit_ratio=float(st.region_local_goods[r, lg, 3]),
                no_current_demand=lg in lg_stale and not lg_order_now[r, lg] > 0.0,
            )
            for lg in range(LOCAL_GOOD_COUNT)
        )

        hidden = not _polity.site_shown(st, p_cid, r)
        if hidden:
            power_bar = o2_bar = h2o_bar = therm_bar = hab_bar = shld_bar = BarTelemetry(0.0, 0.0, 0.0, 0.0, 0.0)
            b_list, p_list, lg_entries, r_pop_sum, r_avg_sol = [], [], (), 0, 0.0

        # Space life support deficit alert check
        max_ls_def = max(
            power_bar.deficit_ratio,
            o2_bar.deficit_ratio,
            h2o_bar.deficit_ratio,
            therm_bar.deficit_ratio,
            hab_bar.deficit_ratio,
            shld_bar.deficit_ratio,
        )
        has_alert = False
        if is_space and r_pop_sum > 0 and max_ls_def > 0.05:
            has_alert = True
            sev = "CRITICAL" if max_ls_def > 0.25 or o2_bar.deficit_ratio > 0.05 or h2o_bar.deficit_ratio > 0.05 else "WARN"
            item = AlertItem(
                severity=sev,
                category="LIFE_SUPPORT",
                region_id=r,
                message=f"{r_name}: 생명유지/전력 적자 ({max_ls_def*100:.0f}%)",
            )
            ls_warnings.append(item)
            if oc == p_cid:
                alerts.append(item)

        # Renderer GPU arrays
        c_hex = st.country_colors_hex[oc] if 0 <= oc < len(st.country_colors_hex) else "#38BDF8"
        rgba = _hex_to_rgba(c_hex)
        if not explored:
            rgba = (0.35, 0.40, 0.50, 0.70)
        node_owner_rgba[r] = rgba
        node_lens_scalars[r, 0] = 0.0 if hidden else float(oc + 1) / max(1.0, float(n_c))
        node_lens_scalars[r, 1] = min(1.0, max(0.0, (launch_mult - 0.95) / 0.20)) if not is_space else 0.1
        node_lens_scalars[r, 2] = max(0.0, 1.0 - max_ls_def)
        # Resources richness proxy from ice/propellants stockpile + metal output
        res_score = 0.0 if hidden else min(1.0, float(np.sum(st.region_stockpile[r, :5])) / 600.0)
        node_lens_scalars[r, 3] = res_score
        node_flags[r] = (1 if explored else 0) | (2 if has_alert else 0) | (4 if is_space else 0)

        regions_out.append(
            RegionSummary(
                region_id=r,
                code=st.region_idx_to_code[r],
                name=r_name,
                layer=layer,
                node_type=int(st.region_node_type[r]),
                is_space=is_space,
                owner_country_id=-1 if hidden else oc,
                owner_tag="" if hidden else oc_tag,
                market_id=-1 if hidden else int(st.region_market_id[r]),
                explored=explored,
                latitude_deg=lat_deg,
                launch_mult=launch_mult,
                gravity_g=float(st.region_gravity_g[r]),
                radiation=float(st.region_radiation[r]),
                market_access=0.0 if hidden else float(st.region_market_access[r]),
                power=power_bar,
                oxygen=o2_bar,
                water=h2o_bar,
                thermal=therm_bar,
                habitation=hab_bar,
                shielding=shld_bar,
                total_pop=r_pop_sum,
                avg_sol=r_avg_sol,
                turmoil=0.0 if hidden else float(st.region_turmoil[r]),
                weekly_deaths=0 if hidden else int(st.region_weekly_deaths[r]),
                buildings=tuple(b_list),
                pops=tuple(p_list),
                local_goods=lg_entries,
                region_uid=int(st.region_uid[r]),
                province_uids=tuple(int(u) for u in prov_uid[prov_order[prov_lo[r]:prov_hi[r]]]),
                support_causes=_support_causes(st, r) if is_space and r_pop_sum > 0 and not hidden else (),
                hidden=hidden,
            )
        )

    # Events from last tick
    for ev in core.last_week_events:
        if ev.get("type") == "MISSION":
            status_txt = "성공" if ev.get("success") else "실패"
            alerts.append(
                AlertItem(
                    severity="INFO" if ev.get("success") else "WARN",
                    category="LAUNCH",
                    region_id=int(ev.get("target_region_id", -1)),
                    message=f"[{ev.get('country_tag')}] {ev.get('mission_name')} {status_txt}",
                )
            )
        elif ev.get("type") == "ERA":
            alerts.append(AlertItem(severity="INFO", category="TECH", region_id=-1,
                                    message=f"Era {int(ev['era'])} 시대가 시작되었습니다"))
        elif ev.get("type") == "TECH" and int(ev.get("country_id", -1)) == p_cid:
            alerts.append(
                AlertItem(
                    severity="INFO",
                    category="TECH",
                    region_id=-1,
                    message=f"기술 연구 완료: {ev.get('tech_id')}",
                )
            )
        elif ev.get("type") == "M43C_FARM_RESTORED" and p_cid in (int(ev.get("pilot_country_id", -1)),
                                                                     int(ev.get("new_owner_id", -1))):
            alerts.append(AlertItem(severity="WARN", category="TECH", region_id=-1,
                                    message="집약 농법(시험) 농장이 다른 나라로 넘어가 전환 전 농법으로 돌아갔습니다"))
        elif str(ev.get("type", "")).startswith("TREATY_") and ev.get("type") != "TREATY_IMPLEMENTED" \
                and 0 <= p_cid < len(st.country_idx_to_code) and st.country_idx_to_code[p_cid] in ev.get("parties", ()):
            # ETS-M44-A: life-cycle steps of a treaty the player is party to (weekly implementation is in the tab)
            kind = str(ev["type"])[len("TREATY_"):]
            text = {"REJECTED": "거절", "SCHEDULED": f"양국 비준 완료, {ev.get('entry_week')}주 발효 예약",
                    "NOTICE": f"종료 통보, {ev.get('end_week')}주 종료"}.get(kind, _treaty_event_ko(kind))
            alerts.append(AlertItem(severity="INFO", category="LAW", region_id=-1,
                                    message=f"조약 {ev.get('treaty_id')} ({' ↔ '.join(ev.get('parties', ()))}): {text}"))
        elif str(ev.get("type", "")).startswith("CU_") and ev.get("type") != "CU_IMPLEMENTED" \
                and _cu_member(st, int(ev.get("union_id", -1)), p_cid):
            # ETS-M44: life-cycle steps of a customs union the player is in (weekly implementation is in the tab)
            from game.diplomacy.customs_union import EVENT_KO as _CU_EVENT_KO

            kind = str(ev["type"])[len("CU_"):]
            who = ""
            if int(ev.get("country_uid", -1)) >= 0:
                rows = np.nonzero(np.asarray(st.country_uid) == int(ev["country_uid"]))[0]
                who = f" {st.country_idx_to_code[int(rows[0])]}" if rows.shape[0] == 1 else ""
            alerts.append(AlertItem(severity="INFO", category="LAW", region_id=-1,
                                    message=f"관세동맹 {ev.get('union_id')}:{who} {_CU_EVENT_KO.get(kind, kind)}"
                                            f" (동맹 상태: {ev.get('status', '')})"))
        elif str(ev.get("type", "")).startswith("M45_") and st.m45_relief \
                and _relief_mod.pilot_country(st) == p_cid and ev.get("type") != "M45_DISPATCHED":
            # ETS-M45 relief pilot: disaster, order, arrival/loss, service and closing steps of the player's order
            alerts.append(AlertItem(severity="WARN" if ev["type"] in ("M45_DISASTER", "M45_LOST", "M45_SERVICE_SHORT")
                                    else "INFO", category="LAW", region_id=-1, message=_relief_event_text(ev)))
        elif ev.get("type") == "M5A_JOURNAL_OCCURRED" and int(ev.get("country_id", -1)) == p_cid:
            # ETS-M5A civilian journal: emitted only in the week the persisted condition was met (never on reload)
            alerts.append(AlertItem(severity="INFO", category="JOURNAL", region_id=-1,
                                    message=f"역사 저널: {_JOURNAL_TITLE} — 새 기록이 열렸습니다(정치 화면 '역사 저널' 탭)"))
        elif ev.get("type") == "M46_RESOURCE_DISCOVERED" and p_cid in ev.get("owner_ids", ()):
            # ETS-M46 resource discovery: only in the week the yearly check found it (never on reload)
            df = st.m46_resources["defs"].get(str(ev.get("deposit_id")), {})
            names = ", ".join(str(st.region_display_names[r]) for r in ev.get("region_ids", ())
                              if 0 <= r < len(st.region_display_names))
            alerts.append(AlertItem(severity="INFO", category="JOURNAL", region_id=int((ev.get("region_ids") or [-1])[0]),
                                    message=f"자원 발견(시험): {df.get('name_ko', ev.get('deposit_id'))} — "
                                            f"{df.get('resource_name_ko', '')} ({names}, {ev.get('year')}년)"))
        elif ev.get("type") == "M43C_TECH_COMPLETED" and int(ev.get("country_id", -1)) == p_cid:
            alerts.append(AlertItem(severity="INFO", category="TECH", region_id=-1,
                                    message=f"기술 연구 완료: {_farm_mod.PILOT_TECH.name} — 농장에서 집약 농법을 고를 수 있습니다"))
        elif ev.get("type") == "LAW" and int(ev.get("country_id", -1)) == p_cid:
            alerts.append(
                AlertItem(
                    severity="INFO",
                    category="LAW",
                    region_id=-1,
                    message=f"법률 제정 완료: {ev.get('law_id')}",
                )
            )
        elif ev.get("type") == "LEASE_NATIONALIZATION":
            alerts.append(
                AlertItem(
                    severity="CRITICAL",
                    category="LAUNCH",
                    region_id=int(ev.get("host_region_id", -1)),
                    message=f"발사장 조차 국유화 위기: {ev.get('host_region_name')}",
                )
            )
        elif ev.get("type") == "INDEPENDENCE_CRISIS" and _polity.site_shown(st, p_cid, int(ev["region_id"])):
            alerts.append(
                AlertItem(
                    severity="CRITICAL",
                    category="LAW",
                    region_id=int(ev.get("region_id", -1)),
                    message=f"식민지 독립 협상 위기: {ev.get('region_name')} (W={ev.get('will_w'):.0f}, K={ev.get('capability_k'):.0f})",
                )
            )
        elif ev.get("type") == "SUBJECT_RELEASED":
            alerts.append(
                AlertItem(
                    severity="INFO",
                    category="LAW",
                    region_id=-1,
                    message=f"자치 정부 해방: {ev.get('new_name')} ({ev.get('release_type')})",
                )
            )

    # Player summary
    p_tag = st.country_idx_to_code[p_cid] if p_cid < len(st.country_idx_to_code) else "USA"
    p_name = st.country_display_names[p_cid] if p_cid < len(st.country_display_names) else p_tag
    p_short = st.country_short_names[p_cid] if p_cid < len(st.country_short_names) else p_name
    p_color = st.country_colors_hex[p_cid] if p_cid < len(st.country_colors_hex) else "#38BDF8"
    p_avg_sol = float(country_sol_weighted[p_cid] / max(1.0, country_pop_sum[p_cid]))
    active_tid = int(st.country_active_tech_id[p_cid])
    if 0 <= active_tid < len(TECH_SPECS):
        t_spec = TECH_SPECS[active_tid]
        t_code = t_spec.tech_id
        t_name = t_spec.name
        t_prog = float(st.country_tech_progress[p_cid, active_tid])
        t_cost = float(effective_tech_cost(st, p_cid, active_tid))
    else:
        t_code = ""
        t_name = "없음"
        t_prog = 0.0
        t_cost = 1.0
    if st.m43_farm and st.m43_farm["research"]["active"] and farm_c == p_cid:
        # ETS-M43-C: the pilot tech holds the player's research slot
        t_code = _farm_mod.PILOT_TECH.tech_id
        t_name = _farm_mod.PILOT_TECH.name
        t_prog = float(st.m43_farm["research"]["progress"])
        t_cost = float(_farm_mod.PILOT_TECH.cost)
    unlocked = tuple(i for i in range(len(TECH_SPECS)) if int(st.country_tech_owned[p_cid, i]) != 0)
    en_opt_idx = int(st.country_enacting_law_option[p_cid])
    en_law_name = "없음"
    if en_opt_idx >= 0:
        from game.politics.laws import LAW_OPTION_LIST
        if en_opt_idx < len(LAW_OPTION_LIST):
            en_law_name = LAW_OPTION_LIST[en_opt_idx].name

    player_summary = CountrySummary(
        country_id=p_cid,
        tag=p_tag,
        name=p_name,
        short_name=p_short,
        color_hex=p_color,
        treasury=float(st.country_treasury[p_cid]),
        net_balance=float(st.country_net_balance[p_cid]),
        weekly_expense=float(st.country_weekly_expense[p_cid]),
        investment_pool=float(st.country_investment_pool[p_cid]),
        bureaucracy=float(st.country_bureaucracy[p_cid]),
        authority=float(st.country_authority[p_cid]),
        influence=float(st.country_influence[p_cid]),
        gdp=float(country_gdp[p_cid]),
        avg_sol=p_avg_sol,
        prestige=float(st.country_prestige[p_cid]),
        tax_level=int(st.country_tax_level[p_cid]),
        construction_paused=bool(st.country_construction_paused[p_cid] != 0),
        emergency_supply=bool(st.country_emergency_supply_flag[p_cid] != 0),
        active_tech_id=active_tid,
        active_tech_code=t_code,
        active_tech_name=t_name,
        tech_progress=t_prog,
        tech_cost=t_cost,
        unlocked_techs=unlocked,
        enacting_law_id=int(st.country_enacting_law_id[p_cid]),
        enacting_law_name=en_law_name,
        law_progress=float(st.country_law_progress[p_cid]),
        launchpad_slots=int(st.country_launchpad_free_slots[p_cid]),
        rocket_reliability=float(st.country_rocket_reliability[p_cid]),
    )

    # Market & Orbital Logistics summary
    p_market = 0
    for r in range(n_r):
        if int(st.region_owner_country_id[r]) == p_cid:
            p_market = int(st.region_market_id[r])
            break

    m_goods: list[MarketGoodEntry] = []
    for gid in market_good_ids(st):
        code = GOOD_CODE_BY_ID[gid]
        bp = float(st.market_base_price[p_market, gid])
        cp = float(st.market_current_price[p_market, gid])
        dp = ((cp - bp) / max(1e-6, bp)) * 100.0
        m_goods.append(
            MarketGoodEntry(
                good_id=gid,
                code=code,
                name=GOOD_DISPLAY_NAMES.get(code, code),
                base_price=bp,
                current_price=cp,
                delta_pct=dp,
                buy_orders=float(st.market_buy_orders[p_market, gid]),
                sell_orders=float(st.market_sell_orders[p_market, gid]),
            )
        )

    def _market_tag(mid: int) -> str:
        if 0 <= mid < st.market_owner_country_id.shape[0]:
            oc = int(st.market_owner_country_id[mid])
            return st.country_idx_to_code[oc] if 0 <= oc < len(st.country_idx_to_code) else f"M{mid}"
        return f"M{mid}"

    routes_out: list[TradeRouteEntry] = []
    for tr in range(int(st.route_active.shape[0])):
        if int(st.route_active[tr]) != 1:
            continue
        em = int(st.route_exporter_market[tr])
        im = int(st.route_importer_market[tr])
        gid = int(st.route_good_id[tr])
        gcode = GOOD_CODE_BY_ID[gid] if 0 <= gid < len(GOOD_CODE_BY_ID) else f"g{gid}"
        routes_out.append(
            TradeRouteEntry(
                route_id=tr,
                exporter_market=em,
                exporter_tag=_market_tag(em),
                importer_market=im,
                importer_tag=_market_tag(im),
                good_id=gid,
                good_name=GOOD_DISPLAY_NAMES.get(gcode, gcode),
                volume=float(st.route_volume[tr]),
                transport_cost=float(st.route_transport_cost[tr]),
                deficit_streak=int(st.route_deficit_streak[tr]),
            )
        )

    n_e = int(st.edge_id.shape[0])
    edges_out: list[LogisticsEdgeEntry] = []
    windows_out: list[SynodicWindowEntry] = []
    edge_endpoints = np.zeros((n_e, 2), dtype=np.int32)
    edge_metrics = np.zeros((n_e, 3), dtype=np.float32)
    prop_price = float(st.market_current_price[p_market, 50])  # goods.propellants
    tier_name, tech_base_mult, tech_swing_amp = get_country_propulsion_tier(st, p_cid)
    for e in range(n_e):
        rf = int(st.edge_from_region[e])
        rt = int(st.edge_to_region[e])
        syn = int(st.edge_synodic_weeks[e])
        off = int(st.edge_window_offset[e])
        dv = float(st.edge_delta_v[e])
        cap_max = max(1.0, float(st.edge_capacity_max[e]))
        cap_used = float(st.edge_capacity_used[e])
        util = min(1.0, cap_used / cap_max)
        if syn > 1:
            phase = float(0.5 * (1.0 - np.cos(2.0 * np.pi * (st.current_week - off) / syn)))
        else:
            phase = 0.0
        surcharge = dv * (prop_price / 100.0) * tech_base_mult * (1.0 + tech_swing_amp * phase)
        win_open, next_w = compute_next_window_weeks(int(st.current_week), off, syn)
        from_n = st.region_display_names[rf] if rf < len(st.region_display_names) else str(rf)
        to_n = st.region_display_names[rt] if rt < len(st.region_display_names) else str(rt)
        edge_endpoints[e, 0] = rf
        edge_endpoints[e, 1] = rt
        edge_metrics[e, 0] = dv
        edge_metrics[e, 1] = phase
        edge_metrics[e, 2] = util
        edges_out.append(
            LogisticsEdgeEntry(
                edge_id=e,
                from_region=rf,
                to_region=rt,
                from_name=from_n,
                to_name=to_n,
                delta_v=dv,
                synodic_weeks=syn,
                phase_penalty=phase,
                effective_surcharge=surcharge,
                utilization=util,
            )
        )
        if syn > 1 or dv > 0.0:
            windows_out.append(
                SynodicWindowEntry(
                    edge_id=e,
                    route_name=f"{from_n} ↔ {to_n}",
                    synodic_weeks=syn,
                    phase_penalty=phase,
                    window_open=win_open,
                    next_window_weeks=next_w,
                    effective_surcharge=surcharge,
                )
            )

    stockpiles_out: list[StockpileStatusEntry] = []
    for r in range(n_r):
        if int(st.region_layer[r]) == LAYER_EARTH and int(st.region_owner_country_id[r]) != p_cid:
            continue
        if not _polity.site_shown(st, p_cid, r):
            continue
        r_n = st.region_display_names[r] if r < len(st.region_display_names) else st.region_idx_to_code[r]
        for sp_i in range(STOCKPILE_COUNT):
            cap = float(st.region_stockpile_max[r, sp_i])
            if cap <= 0.0:
                continue
            amt = float(st.region_stockpile[r, sp_i])
            pct = (amt / cap) * 100.0
            status = "긴급(<20%)" if pct < 20.0 else ("보충(<50%)" if pct < 50.0 else "충분")
            g_code = GOOD_CODE_BY_ID[STOCKPILE_OFFSET + sp_i]
            g_name = GOOD_DISPLAY_NAMES.get(g_code, LOCAL_GOOD_DISPLAY_NAMES.get(STOCKPILE_OFFSET + sp_i - 57, g_code))
            stockpiles_out.append(StockpileStatusEntry(r_n, g_name, amt, cap, pct, status))

    in_transit_out: list[InTransitCargoEntry] = []
    for es in range(int(st.escrow_status.shape[0])):
        if int(st.escrow_status[es]) != ESCROW_IN_TRANSIT:
            continue
        orig = int(st.escrow_origin_region[es])
        dest = int(st.escrow_dest_region[es])
        ends = [r for r in (orig, dest) if 0 <= r < n_r]
        if not all(_polity.site_shown(st, p_cid, r) for r in ends) \
                and not any(int(st.region_owner_country_id[r]) == p_cid for r in ends):
            continue  # other countries' supplies of a site the player has not explored
        gid = int(st.escrow_good_id[es])
        o_n = st.region_display_names[orig] if 0 <= orig < len(st.region_display_names) else str(orig)
        d_n = st.region_display_names[dest] if 0 <= dest < len(st.region_display_names) else str(dest)
        gc = GOOD_CODE_BY_ID[gid] if 0 <= gid < len(GOOD_CODE_BY_ID) else str(gid)
        in_transit_out.append(
            InTransitCargoEntry(
                cargo_id=int(st.escrow_cargo_id[es]),
                origin_name=o_n,
                dest_name=d_n,
                good_name=GOOD_DISPLAY_NAMES.get(gc, gc),
                qty=float(st.escrow_qty[es]),
                eta_week=int(st.escrow_eta_week[es]),
                status=(eta := _cargo_eta(st, es)).text,
                state=eta.state,
                status_short=eta.short,
            )
        )

    market_options = tuple(
        (m, f"{_market_tag(m)} 시장") for m in range(int(st.market_id.shape[0]))
    )
    market_summary = MarketSummary(
        player_market_id=p_market,
        goods=tuple(m_goods),
        routes=tuple(routes_out),
        edges=tuple(edges_out),
        market_options=market_options,
        propulsion_tier=tier_name,
        windows=tuple(windows_out[:24]),
        stockpiles=tuple(stockpiles_out[:36]),
        in_transit=tuple(in_transit_out[:24]),
    )

    # Space Agency summary (with leased equatorial sites + M3 Space Race specs)
    launch_sites: list[LaunchSiteOption] = [
        LaunchSiteOption(rid, s_name, lat_d, l_mult)
        for rid, s_name, lat_d, l_mult, _is_lease in get_country_launch_sites_with_leases(st, p_cid)
    ]
    if not launch_sites:
        launch_sites.append(LaunchSiteOption(-1, st.country_launchpad_names[p_cid], float(st.country_launchpad_lat_deg[p_cid]), float(st.country_launchpad_mult[p_cid])))

    default_site = launch_sites[0].region_id
    mission_pool = M3_MISSION_SPECS if st.m3_space_race_enabled else MISSION_SPECS
    previews: list[LaunchPreviewSummary] = []
    for mid in mission_pool:
        for mode in (SafetyMode.RUSH, SafetyMode.STANDARD, SafetyMode.SAFETY_FIRST):
            pv = preview_launch(st, p_cid, mid, mode, default_site)
            previews.append(
                LaunchPreviewSummary(
                    mission_id=pv.mission_id,
                    mission_name=pv.mission_name,
                    safety_mode=mode,
                    reliability=pv.reliability,
                    cash_cost=pv.cash_cost,
                    propellant_cost=pv.propellant_cost,
                    duration_weeks=pv.duration_weeks,
                    prestige_reward=pv.prestige_reward,
                    is_manned=pv.is_manned,
                )
            )

    active_missions = tuple(
        ActiveMissionEntry(
            country_tag=str(m["country_tag"]),
            mission_id=str(m["mission_id"]),
            mission_name=str(m["mission_name"]),
            safety_mode=str(m["safety_mode"]),
            remaining_weeks=int(m["remaining_weeks"]),
            total_weeks=int(m["total_weeks"]),
            reliability=float(m["reliability"]),
        )
        for m in st.active_missions
    )
    ms_pool = M3_MILESTONE_DEFS if st.m3_space_race_enabled else MILESTONE_DEFS
    milestones = tuple(
        MilestoneEntry(
            milestone_id=ms_id,
            name=ms_name,
            holders=tuple(st.global_milestones.get(ms_id, ())),
        )
        for ms_id, ms_name, _ in ms_pool
    )
    tech_entries = tuple(
        TechEntry(
            idx=t.idx,
            tech_id=t.tech_id,
            name=t.name,
            era=t.era,
            cost=float(effective_tech_cost(st, p_cid, t.idx)),
            progress=float(st.country_tech_progress[p_cid, t.idx]),
            owned=bool(st.country_tech_owned[p_cid, t.idx] != 0),
            available=can_research_tech(st, p_cid, t.idx),
            active=(active_tid == t.idx),
            effect_summary=t.effect_summary,
            lock_reason=tech_lock_reason_text(st, p_cid, t.idx),
            cost_at_completion=completed_tech_cost(st, p_cid, t.idx),
        )
        for t in TECH_SPECS
    ) + _farm_pilot_tech_entries(st, p_cid)
    leases_out = tuple(
        LeaseTreatyEntry(
            lessee_tag=str(tr["lessee_tag"]),
            host_country_id=int(tr["host_country_id"]),
            host_tag=str(tr["host_tag"]),
            host_region_id=int(tr["host_region_id"]),
            host_region_name=str(tr["host_region_name"]),
            latitude_deg=float(tr["latitude_deg"]),
            launch_mult=float(tr["launch_mult"]),
            weekly_fee=float(tr["weekly_fee"]),
        )
        for tr in st.lease_treaties
        if int(tr["lessee_country_id"]) == p_cid or int(tr["host_country_id"]) == p_cid
    )
    lease_hosts_out: list[LeaseHostOption] = []
    for r in range(n_r):
        if int(st.region_layer[r]) != LAYER_EARTH:
            continue
        hc = int(st.region_owner_country_id[r])
        if hc == p_cid or not (0 <= hc < n_c):
            continue
        lat_d = float(np.rad2deg(float(st.region_latitude[r])))
        if abs(lat_d) <= 15.0:
            lease_hosts_out.append(
                LeaseHostOption(
                    host_country_id=hc,
                    host_tag=st.country_idx_to_code[hc],
                    host_region_id=r,
                    region_name=st.region_display_names[r] if r < len(st.region_display_names) else st.region_idx_to_code[r],
                    latitude_deg=lat_d,
                    launch_mult=round(1.0 + 0.003 * abs(lat_d), 3),
                )
            )
    space_summary = SpaceAgencySummary(
        launch_sites=tuple(launch_sites),
        mission_previews=tuple(previews),
        active_missions=active_missions,
        milestones=milestones,
        techs=tech_entries,
        launch_experience=int(st.country_launch_experience[p_cid]) if st.country_launch_experience.shape[0] > p_cid else 0,
        budget_cut_weeks=int(st.country_budget_cut_weeks[p_cid]) if st.country_budget_cut_weeks.shape[0] > p_cid else 0,
        leases=leases_out,
        lease_hosts=tuple(lease_hosts_out),
    )

    # Politics summary (4 IGs / 3 laws in M2; 7 IGs / 5 laws + independence in M3)
    ig_pool = M3_IG_SPECS if st.m3_politics_enabled else IG_SPECS
    n_ig = len(ig_pool)
    clout_vec = st.country_ig_clout[p_cid, :n_ig]
    top2_thresh = float(np.sort(clout_vec)[-2]) if clout_vec.shape[0] >= 2 else 0.0
    igs_out = tuple(
        IGEntry(
            ig_id=ig.ig_id,
            name=ig.name,
            stance=ig.stance,
            clout=float(clout_vec[ig.idx]),
            approval=float(st.country_ig_approval[p_cid, ig.idx]),
            in_government=bool(float(clout_vec[ig.idx]) >= top2_thresh - 1e-6),
        )
        for ig in ig_pool
    )
    law_pool = _law_gate.offered_groups(st, p_cid, M3_LAW_GROUPS if st.m3_politics_enabled else (*LAW_GROUPS, TRADE_LAW_GROUP))
    law_groups_out: list[LawGroupEntry] = []
    has_space = bool((st.region_layer != LAYER_EARTH).any())
    for grp in law_pool:
        cur_id, cur_name = _law_in_force(st, p_cid, grp)
        opts_out = tuple(
            LawOptionEntry(
                option_id=opt.option_id,
                name=opt.name,
                effect_summary=opt.effect_summary,
                weekly_step=law_weekly_step(compute_law_pass_chance(st, p_cid, opt.option_id)),
                is_enacted=(opt.option_id == cur_id),
            )
            for opt in grp.options
            if has_space or opt.option_id not in _SPACE_ONLY_LAWS or opt.option_id == cur_id
        )
        law_groups_out.append(
            LawGroupEntry(
                group_idx=grp.group_idx,
                group_id=grp.group_id,
                name=grp.name,
                enacted_id=cur_id,
                enacted_name=cur_name,
                options=opts_out,
            )
        )
    active_crisis_rids = {int(cr["region_id"]) for cr in st.independence_crises}
    colonies_out: list[ColonyIndependenceEntry] = []
    releasable_out: list[tuple[int, str]] = []
    for r in range(n_r):
        if int(st.region_owner_country_id[r]) != p_cid:
            continue
        r_n = st.region_display_names[r] if r < len(st.region_display_names) else st.region_idx_to_code[r]
        if int(st.region_layer[r]) != LAYER_EARTH:
            m_ind = compute_region_independence_metrics(st, r, advance_residency=False)
            colonies_out.append(
                ColonyIndependenceEntry(
                    region_id=r,
                    region_name=r_n,
                    will_w=m_ind.will_w,
                    capability_k=m_ind.capability_k,
                    autonomy_a=m_ind.autonomy_a,
                    taxation_t=m_ind.taxation_t,
                    identity_c=m_ind.identity_c,
                    self_suff_s=m_ind.self_sufficiency_s,
                    defense_d=m_ind.defense_d,
                    quadrant_name=QUADRANT_NAMES[m_ind.quadrant],
                    crisis_weeks=int(st.region_crisis_weeks[r]),
                    has_active_crisis=(r in active_crisis_rids),
                    region_uid=int(st.region_uid[r]) if r < st.region_uid.shape[0] else 0,
                )
            )
            releasable_out.append((r, r_n))

    politics_summary = PoliticsSummary(
        igs=igs_out,
        law_groups=tuple(law_groups_out),
        revolution_risk=float(st.country_revolution_risk[p_cid]),
        colonies=tuple(colonies_out),
        releasable_regions=tuple(releasable_out),
        bills=_bills_summary(st, p_cid),
        treaties=_treaty_view(st) if st.m44_treaty else None,
        civil=_civil_view(st),
    )

    outliner_summary = OutlinerSummary(
        active_missions=tuple(m for m in active_missions if m.country_tag == p_tag or len(active_missions) <= 6)[:8],
        life_support_warnings=tuple(sorted(ls_warnings, key=lambda x: x.severity)[:8]),
        active_tech_text=f"{t_name} ({min(100.0, t_prog / max(1.0, t_cost) * 100.0):.0f}%)" if active_tid >= 0 else "연구 대기 중",
        active_law_text=f"{en_law_name} ({player_summary.law_progress:.0f}%)" if en_opt_idx >= 0 else "제정 없음",
    )

    # Read-only GPU arrays
    r_ids = np.array(st.region_id, copy=True)
    r_ids.setflags(write=False)
    n_layer = np.array(st.region_layer, dtype=np.int32, copy=True)
    n_layer.setflags(write=False)
    n_xy = np.array(st.region_visual_xy, copy=True)
    n_xy.setflags(write=False)
    n_rad = np.array(st.region_orbit_radius, copy=True)
    n_rad.setflags(write=False)
    n_ang = np.array(st.region_orbit_angle_deg + st.region_angular_speed_deg * float(st.current_week), copy=True)
    n_ang.setflags(write=False)
    node_owner_rgba.setflags(write=False)
    node_lens_scalars.setflags(write=False)
    node_flags.setflags(write=False)
    edge_endpoints.setflags(write=False)
    edge_metrics.setflags(write=False)

    render_frame = RendererFrameData(
        week=int(st.current_week),
        region_ids=r_ids,
        node_names=tuple(_region_display_name(st, r) for r in range(n_r)),
        node_codes=tuple(st.region_idx_to_code),
        node_layer=n_layer,
        node_visual_xy=n_xy,
        node_orbit_radius=n_rad,
        node_orbit_angle_deg=n_ang,
        node_owner_rgba=node_owner_rgba,
        node_lens_scalars=node_lens_scalars,
        node_flags=node_flags,
        edge_endpoints=edge_endpoints,
        edge_metrics=edge_metrics,
        province_region_index=st.province_region_id.astype(np.int32, copy=True),
        geo_map_id=str(st.geo_map_id),
        region_owner_id=np.array([-1 if x.hidden else int(st.region_owner_country_id[x.region_id]) for x in regions_out],
                                 dtype=np.int32),
    )

    r_codes = tuple(st.region_idx_to_code) if len(st.region_idx_to_code) == n_r else tuple(f"R{i}" for i in range(n_r))
    edit_facts = RegionEditFacts(  # the same values a StateSnapshot of this state holds (game.core.snapshot)
        region_uids=_ro(st.region_uid),
        region_owner_country_id=_ro(st.region_owner_country_id),
        region_layers=_ro(st.region_layer),
        region_node_types=_ro(st.region_node_type),
        region_display_names=tuple(str(st.region_display_names[i]) if i < len(st.region_display_names)
                                   else str(r_codes[i]) for i in range(n_r)),
        region_codes=r_codes,
        province_uids=_ro(st.province_uid),
        province_region_id=_ro(st.province_region_id),
    )

    return StateDiff(
        tick=TickHeader(
            week=int(st.current_week),
            date_str=_format_week_date(int(st.current_week), int(st.start_year)),
            era=int(st.era),
            paused=paused,
            speed=speed,
            tick_ms=eff_tick_ms,
            player_country_id=p_cid,
        ),
        player=player_summary,
        alerts=tuple(alerts),
        regions=tuple(regions_out),
        markets=market_summary,
        space_agency=space_summary,
        politics=politics_summary,
        outliner=outliner_summary,
        render_frame=render_frame,
        farm_pilot=_farm_mod.view(st) if st.m43_farm else None,
        relief=_relief_view(st) if st.m45_relief else None,
        journal=_journal_view(st, p_cid) if st.m5a_journal else None,
        settlement=_settlement_view(st, p_cid) if st.m5b_settlement else None,
        # ETS-M5B-SHACKLETON-SUPPLY-R1: read-only, opt-in (ETS_M5B_SUPPLY_PANEL=1), same pass as the rest of this diff
        supply=_supply.safe_supply_view(st) if _supply.enabled() else None,
        arcadia=_arcadia.flow_view(core),  # ETS-M5B-ARCADIA-R1: read-only, None unless ETS_M5B_ARCADIA_FLOW=1
        resources=_resources_view(st) if st.m46_resources else None,
        edit_facts=edit_facts,
        polity=_polity.safe_view(st, p_cid) if _polity.enabled() else None,  # ETS-M5C: read-only, opt-in
        power_rules=_power_rules.status_text(st),
        life_support=MappingProxyType(_ls_account.accounts(st, p_cid)),
        delivery=_delivery.views(st, p_cid),
    )
