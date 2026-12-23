"""ETS-M5B-GIANT-ORBITAL-SETTLEMENT-R1: civilian orbital stations around Jupiter, Saturn, Uranus and Neptune (candidate, OFF).

Nothing in the game imports this module: without an explicit call every scenario, save and hash is what it was. It is the
giant-planet half of the M5-B settlement work, kept apart from the shared settlement core while that core is being changed
elsewhere. It adds no rule of its own where the game already has one:

  exploration   the real ``LaunchMissionCommand`` aimed at the site (its cost, propellant, modules, reliability, failure)
  founding      the first real ``BuildModuleCommand`` (its deposit, its refusals) at an explored site nobody holds.
                The game has NO approved way to turn an ownerless site into somebody's base: which country becomes the
                operator is a fixture rule here (``ACTIVATION_RULE``) and refused with GIANT_ACTIVATION_HOLD otherwise
  building      the engine's construction queue: modules and propellants must reach the site as cargo on the real route
  crew, return  the real ``SettlementCommand`` rules of ``game.space.settlement`` (support gates, windows, capacity, cash)

What is only an adapter here, because the shared files belong to the other lane, is listed in ``HOOKS`` with the exact
place each one goes. The adapter works on public module tables and ``SimState`` rows; no shared file is edited.

Approved scope (docs/design/master_design_v4.1.md 4.3, 4.4, 4.5, 6.6, 9.5, 9.6): orbital stations made of the existing
station modules. No ground colony, no province, no planet surface. Everything the design leaves open stays on HOLD and is
refused with its reason instead of being filled with a number: the route (transit weeks, capacity, propellant, delta-v,
windows), the exploration mission, the activation rule, the "hypothetical technology" condition of 9.6, Jupiter's active magnetic shielding, and
every floating atmospheric facility. A caller who wants to run the chain must pass those values itself (``Inputs``), and
only the contract tests do.
"""

from __future__ import annotations

import contextlib
import json
import math
import tempfile
from dataclasses import dataclass, field, fields
from pathlib import Path

import numpy as np

import game.core.engine as _engine  # engine before game.space: import order, see HANDOFF
from game.core import constants as K
from game.core.buildings import get_construction_spec
from game.core.commands import BuildModuleCommand, LaunchMissionCommand
from game.core.state import SimState
from game.geo.regions import derive_region_uids
from game.space import settlement as S
from game.space.missions import ALL_MISSION_SPECS
from game.space.settlement_eligibility import SHARED_HUB_TYPES
from game.space.tech import TECH_INDEX_BY_ID

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "space" / "giant_orbital_sites.json"
SCHEMA = "ets.m5b.giant_orbital_sites"
CODES = ("jupiter_orbital_station", "saturn_orbital_station", "uranus_orbital_station", "neptune_orbital_station")
TEMPLATE_CODE = "earth_leo_hub"  # the scenario's own ORBITAL_STATION: every module row and store size is copied from it
OK = "OK"

POWER, COOLING, HABITAT, LIFE, SHIELD = ("building.space_reactor", "building.radiator_array", "building.space_hab_module",
                                         "building.life_support_plant", "building.radiation_shield_dome")
UNCREWED_MODULES = (POWER, COOLING)  # design 4.4: an uncrewed site needs power, cooling and supply only
STATION_MODULES = (POWER, COOLING, HABITAT, LIFE, SHIELD)
# Named only as table rows in design 6.6: no inputs, outputs, cost, id or node type anywhere in the code or the data
FLOATING_FACILITIES = ("scooper_array", "aerostat_refinery", "floating_city", "orbital_ring")
# Provisional envelope numbers of the settlement block, one per start; the combined pass may renumber them (HOOKS).
_SAVE_FORMATS = (5231, 5232, 5233, 5234)
WORLD_SAVE_FORMAT = 5230  # a candidate world before founding
WORLD_TAG = "ets.experiment.m5b.giant_orbital_world"

# The only activation this module can carry out. Not approved: the caller has to name it (hook ACTIVATE).
ACTIVATION_RULE = "fixture.first_accepted_module_order"

REASON_KO = {
    "GIANT_OFF": "거대행성 궤도 거점 후보가 꺼져 있습니다",
    "GIANT_UNKNOWN_SITE": "거대행성 궤도 거점 목록에 없는 곳입니다",
    "GIANT_FLOATING_HOLD": "대기 부유 시설은 승인된 설계 수치·시설이 없어 보류 중입니다",
    "GIANT_NOT_PLAYER": "조작국만 명령할 수 있습니다",
    "GIANT_ROUTE_HOLD": "이 거점으로 가는 수송로의 승인된 수치가 없어 보류 중입니다",
    "GIANT_MISSION_HOLD": "이 거점을 탐사할 승인된 임무가 없어 보류 중입니다",
    "GIANT_TECH_HOLD": "궤도 개발의 기술 조건이 확정되지 않아 보류 중입니다",
    "GIANT_PREREQUISITE_HOLD": "이 행성에 필요한 선행 조건(목성: 능동 자기장 차폐)이 없어 보류 중입니다",
    "GIANT_ACTIVATION_HOLD": "주인 없는 거점의 운영국을 정하는 승인된 규칙이 없어 보류 중입니다",
    "GIANT_TECH_LOCKED": "필요한 기술을 아직 보유하지 않았습니다",
    "GIANT_ALREADY_EXPLORED": "이미 탐사한 곳입니다",
    "GIANT_UNEXPLORED": "탐사 임무가 끝난 뒤에 건설할 수 있습니다",
    "GIANT_OWNED": "이미 정거장을 세운 나라가 있습니다",
    "GIANT_NOT_MODULE": "무인 단계에서는 전력 모듈 또는 방열판부터 지어야 합니다",
    "GIANT_NO_EARTH_BASE": "보급을 보낼 자국 지구 지역이 없습니다",
    "GIANT_NO_ROUTE": "자국 지구 지역과 이 거점을 잇는 실제 수송 경로가 없습니다",
    "GIANT_TRANSIT_HOLD": "경로가 다른 나라의 거점을 지나며 통과 권리 자료가 없어 보류합니다",
    "GIANT_ONE_BLOCK": "정착 기록 구조가 한 게임에 거점 하나만 담을 수 있습니다",
    "GIANT_SESSION": "정착 규칙에 거대행성 거점이 등록되지 않은 실행입니다",
}


class GiantOrbitalError(ValueError):
    """The candidate cannot be switched on here, or its data or inputs are not acceptable."""


# ------------------------------------------------------------------------------------------------ static data
@dataclass(frozen=True, slots=True)
class SiteEntry:
    code: str
    planet: str
    planet_ko: str
    name_ko: str
    semi_major_axis_au: float
    synodic_weeks_design: int | None
    design_prerequisites: tuple[str, ...]


_ENTRY_KEYS = frozenset({"code", "planet", "planet_ko", "name_ko", "node_type", "layer", "semi_major_axis_au",
                         "synodic_weeks_design", "route", "design_prerequisites", "exploration_mission",
                         "technology_condition"})


def _pos(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x)) and float(x) > 0.0


def load_catalog(path: str | Path = DATA_PATH) -> tuple[SiteEntry, ...]:
    """The four sites. Any other shape is refused: an extra key (an owner, a stock, a population), a surface node, or a
    value where the design has none yet."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if raw["schema"] != SCHEMA or raw["version"] != 1 or raw["status"] != "CANDIDATE_OFF":
            raise GiantOrbitalError("거대행성 궤도 거점 자료의 형식 표시가 맞지 않습니다")
        out = []
        for s in raw["sites"]:
            if set(s) != _ENTRY_KEYS:
                raise GiantOrbitalError(f"거대행성 궤도 거점 자료의 항목이 다릅니다: {sorted(set(s) ^ _ENTRY_KEYS)}")
            if s["node_type"] != "ORBITAL_STATION" or s["layer"] != "DEEP_SPACE":
                raise GiantOrbitalError(f"{s['code']}: 궤도 정거장이 아닌 거점은 쓸 수 없습니다")
            if any(s[k] is not None for k in ("route", "exploration_mission", "technology_condition")):
                raise GiantOrbitalError(f"{s['code']}: 승인되지 않은 수송로·임무·기술 조건 값이 자료에 들어 있습니다")
            syn = s["synodic_weeks_design"]
            if not _pos(s["semi_major_axis_au"]) or not (syn is None or (S._int(syn) and syn > 0)):
                raise GiantOrbitalError(f"{s['code']}: 숫자가 잘못되었습니다")
            out.append(SiteEntry(str(s["code"]), str(s["planet"]), str(s["planet_ko"]), str(s["name_ko"]),
                                 float(s["semi_major_axis_au"]), syn, tuple(str(x) for x in s["design_prerequisites"])))
    except (OSError, KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GiantOrbitalError(f"거대행성 궤도 거점 자료를 읽을 수 없습니다 ({type(exc).__name__}: {exc})") from exc
    if tuple(e.code for e in out) != CODES:
        raise GiantOrbitalError("거대행성 궤도 거점은 목성·토성·천왕성·해왕성 네 곳이어야 합니다")
    return tuple(out)


@dataclass(frozen=True, slots=True)
class RouteInput:
    """One route from an existing shared hub, in the scenario file's own edge fields. Every value comes from the caller."""

    from_code: str
    delta_v: float
    transit_weeks: int
    synodic_weeks: int
    window_offset: int
    propellant_per_unit: float
    capacity_max: float


@dataclass(frozen=True)
class Inputs:
    """What the design has not fixed yet. Missing = HOLD, never a default."""

    label: str                                                       # who gave these values (shown in reports)
    routes: dict[str, RouteInput] = field(default_factory=dict)      # site code -> route
    exploration_mission: str | None = None                           # an existing mission id
    technology: tuple[str, ...] | None = None                        # tech ids; None = the condition is not decided
    prerequisites_met: frozenset[str] = frozenset()                  # design prerequisites the caller vouches for
    activation: str | None = None                                    # ACTIVATION_RULE; None = no approved rule


@dataclass(frozen=True, slots=True)
class Hook:
    key: str
    place: str
    need: str


HOOKS: tuple[Hook, ...] = (
    Hook("ACTIVATE", "game/core/engine.py apply_pending_commands (BuildModuleCommand: owner and facility row checks)",
         "user decision first: which country operates an explored ownerless site, and when. Today only loader.py and "
         "independence.py write region_owner_country_id, so the engine answers UNAUTHORIZED_REGION for ever. Once decided, "
         "one shared step for both lanes: set owner and market and add level-0 facility rows in the same refusal-safe "
         "write as the accepted order (found_station shows it); no other caller may set the owner"),
    Hook("ATMOSPHERE", "game/core/loader.py has_atmosphere, state.region_has_atmosphere",
         "the flag means 'open air, Earth rules', not physics: False for every orbit, moon and planet site, also Titan and "
         "Venus; with True the station modules are refused (SPACE_ONLY_MODULE) and life support is skipped"),
    Hook("UID", "game/geo/regions.py derive_region_uids",
         "sites of both lanes take the UID of their code (SITE_UIDS here), never the next free number, so the order in which "
         "the lanes are switched on does not matter; check with registry_conflicts(); a pop model 2 world also needs its "
         "region rows in rising UID order"),
    Hook("SITES", "game/space/settlement.py SITES",
         "append GIANT_SITES (or a registry call); _CREWED_NAMES and settlement_eligibility._VARIANT_BY_CODE follow it"),
    Hook("LATE_BIND", "game/space/settlement.py enable_crewed",
         "allow the block to start at founding (any week, no residents) instead of week 0 only; see settlement_block()"),
    Hook("STAFFING", "game/core/engine.py M5B_LUNAR_BASE_CODES",
         "add CODES so a finished module is staffed by real residents only; needs the uncrewed-operation decision first"),
    Hook("COMMAND", "game/core/commands.py + engine.apply_pending_commands",
         "a FoundStationCommand(country_id, site_id, module_type_id) that calls found_station; no direct call from UI/AI"),
    Hook("LOADER", "game/core/loader.py load_scenario_into_state",
         "an explicit giant_orbital=Inputs argument that calls enable_state at the 2035 start; default None"),
    Hook("SAVE", "game/core/persistence.py save_simulation / load_simulation",
         "call wrap/unwrap of save_world for a candidate world before founding; save_simulation alone writes a plain file"),
    Hook("FIRST_AIR", "user decision (design 4.4, 4.5: uncrewed operation), then stage 2 / 5",
         "how an uncrewed station gets its first oxygen and water: nobody works there, so its plant makes none, the LIFE "
         "gate stays shut and no crew can be sent"),
    Hook("MISSION", "game/space/missions.py MISSION_SPECS",
         "one approved outer-planet probe (cost, weeks, reliability, milestone); none exists today"),
    Hook("EXPLORED_BY", "game/space/missions.py update_missions_week",
         "record which country explored a region; today region_explored is one flag for everybody"),
    Hook("ROUTES", "data/space/giant_orbital_sites.json route",
         "approved transit weeks, windows, capacity, propellant and delta-v for the four routes"),
    Hook("SLOT_VALUES", "data/space/giant_orbital_sites.json (new approved fields)",
         "store sizes and standing loads of a new station; here they are the LEO station's, as a fixture. 1957 shows the "
         "game's own form of an empty slot: level-0 facility rows plus such values written in the scenario file"),
    Hook("MOON_HUB", "the 31 solid bodies lane",
         "Callisto / Titan ... hubs of design 9.5 (4) stage 1, if the user wants them to come before the orbit station"),
    Hook("PANELS", "game/ui (outliner, map, settlement panel)",
         "show an ownerless, unexplored orbit site; no panel was touched or checked here"),
)


# ------------------------------------------------------------------------------------------------ settlement starts
def _site(i: int, e: SiteEntry) -> S.Site:
    n = f"{e.planet_ko} 궤도 정거장"
    return S.Site(f"m5b_{e.planet}_orbital", e.code, n, f"{n} 정착 시험", f"2035년 {n} 정착 시험 (M5-B)", f"{n} (시험)",
                  f"{n} (시험)", _SAVE_FORMATS[i], f"ets.experiment.m5b.{e.planet}_orbital", f"m5b_{e.planet}_orbital",
                  S._ARCADIA_START_KEYS, False, True, f"{n} 정착 시험")


_ENTRIES = load_catalog()
GIANT_SITES: tuple[S.Site, ...] = tuple(_site(i, e) for i, e in enumerate(_ENTRIES))


@contextlib.contextmanager
def session():
    """Register the four sites with the shared settlement rules for the length of a ``with`` block (hook SITES).

    The shared table is put back on the way out, also after an error, so no other game in the process sees them."""
    before = S.SITES
    S.SITES = before + tuple(g for g in GIANT_SITES if g not in before)
    try:
        yield
    finally:
        S.SITES = before


# Permanent ids: the game's own rule for a region without a given uid (it depends on the code alone).
SITE_UIDS: dict[str, int] = dict(zip(CODES, derive_region_uids(list(CODES)).tolist()))


def registry_conflicts(codes) -> tuple[str, ...]:
    """Codes of another lane that cannot stand next to the four sites: the same code, or another code with the same UID."""
    codes = [str(c) for c in codes]
    out = [c for c in codes if c in SITE_UIDS]
    taken = set(SITE_UIDS.values())
    return tuple(out + [c for c in codes if c not in SITE_UIDS and int(derive_region_uids([c])[0]) in taken])


def _registered(code: str) -> bool:
    return any(x.code == code for x in S.SITES)


# ------------------------------------------------------------------------------------------------ switching on
def _append(arr: np.ndarray, rows: np.ndarray) -> np.ndarray:
    return np.concatenate([arr, np.asarray(rows, dtype=arr.dtype)], axis=0)


def _group(state, prefix: str, key: str) -> list[str]:
    n = int(getattr(state, key).shape[0])
    out = []
    for f in fields(SimState):
        v = getattr(state, f.name)
        if f.name.startswith(prefix) and isinstance(v, np.ndarray):
            if v.ndim < 1 or v.shape[0] != n:
                raise GiantOrbitalError(f"{f.name}: 예상하지 못한 배열 크기입니다")
            out.append(f.name)
    return out


def _check_route(state, e: SiteEntry, r: RouteInput) -> None:
    src = int(state.region_code_to_idx.get(r.from_code, -1))
    if src < 0 or int(state.region_node_type[src]) not in SHARED_HUB_TYPES:
        raise GiantOrbitalError(f"{e.code}: 수송로 출발지 {r.from_code!r}는 기존 공용 허브가 아닙니다")
    if not all(S._int(x) and x > 0 for x in (r.transit_weeks, r.synodic_weeks)) or not S._int(r.window_offset) \
            or not 0 <= r.window_offset < r.synodic_weeks or not _pos(r.capacity_max) or not _pos(r.delta_v) \
            or not (_pos(r.propellant_per_unit) or r.propellant_per_unit == 0):
        raise GiantOrbitalError(f"{e.code}: 수송로 입력값이 잘못되었습니다")
    if e.synodic_weeks_design is not None and r.synodic_weeks != e.synodic_weeks_design:
        raise GiantOrbitalError(f"{e.code}: 회합 주기는 기획서 값 {e.synodic_weeks_design}주여야 합니다")


def is_on(state) -> bool:
    return all(c in state.region_code_to_idx for c in CODES)


def enable_state(state, inputs: Inputs | None = None) -> None:
    """Add the four ownerless, unexplored, empty orbit sites to a fresh normal 2035 start, and a route where ``inputs``
    gives one. Existing rows keep their place and values; nobody gets a region, people, stock, money or a building."""
    entries = _ENTRIES
    inputs = inputs or Inputs("none")
    if int(state.start_year) != 2035 or int(state.current_week) != 0 or int(state.pop_model_version) != 1:
        raise GiantOrbitalError("거대행성 궤도 거점 후보는 2035 시작 시점에서만 켤 수 있습니다")
    if any(getattr(state, n, None) for n in (*S.OTHER_BLOCKS, "m5b_settlement", "m5b_power", "m46_resources")):
        raise GiantOrbitalError("거대행성 궤도 거점 후보는 다른 시험 설정과 함께 켤 수 없습니다")
    if any(c in state.region_code_to_idx for c in CODES):
        raise GiantOrbitalError("거대행성 궤도 거점 후보가 이미 켜져 있습니다")
    if set(inputs.routes) - set(CODES):
        raise GiantOrbitalError("목록에 없는 거점의 수송로 입력입니다")
    tmpl = int(state.region_code_to_idx.get(TEMPLATE_CODE, -1))
    if tmpl < 0 or int(state.region_node_type[tmpl]) != K.NODE_TYPE_ORBITAL_STATION:
        raise GiantOrbitalError("기존 궤도 정거장을 찾을 수 없습니다")
    if inputs.exploration_mission is not None and inputs.exploration_mission not in ALL_MISSION_SPECS:
        raise GiantOrbitalError(f"알 수 없는 탐사 임무입니다: {inputs.exploration_mission!r}")
    if any(t not in TECH_INDEX_BY_ID for t in inputs.technology or ()):
        raise GiantOrbitalError("알 수 없는 기술 조건입니다")
    for e in entries:
        if e.code in inputs.routes:
            _check_route(state, e, inputs.routes[e.code])

    known = state.region_uid.tolist()
    uids = derive_region_uids(list(state.region_idx_to_code) + list(CODES), known + [None] * len(CODES))[len(known):]
    if dict(zip(CODES, uids.tolist())) != SITE_UIDS:  # another region already holds one: a shifted id is not permanent
        raise GiantOrbitalError("거대행성 궤도 거점의 영구 번호를 다른 지역이 이미 쓰고 있습니다")
    region_fields = _group(state, "region_", "region_id")
    edge_fields = _group(state, "edge_", "edge_id")
    n_r = int(state.region_id.shape[0])
    blank = SimState.allocate(1, 0, 1, len(entries), 0, 0, len(inputs.routes), max_routes=1, max_escrows=1)
    next_id = int(state.region_id.max()) + 1
    for i, e in enumerate(entries):
        blank.region_id[i] = next_id + i
        blank.region_uid[i] = SITE_UIDS[e.code]
        blank.region_has_atmosphere[i] = 0  # the "open air" switch of the engine, not the planet's atmosphere
        blank.region_layer[i] = K.LAYER_DEEP_SPACE
        blank.region_node_type[i] = K.NODE_TYPE_ORBITAL_STATION
        blank.region_owner_country_id[i] = -1
        blank.region_market_id[i] = -1
        blank.region_explored[i] = 0
        blank.region_solar_flux[i] = 1.0 / e.semi_major_axis_au**2  # sunlight at that distance (Earth = 1)
        blank.region_edu_inst_lvl[i] = 0
        blank.region_market_access[i] = 0.0
        blank.region_local_defense[i] = 0.0
        blank.region_identity_c[i] = 0.0
    routes = [(e, inputs.routes[e.code]) for e in entries if e.code in inputs.routes]
    next_edge = int(state.edge_id.max()) + 1
    for i, (e, r) in enumerate(routes):
        blank.edge_id[i] = next_edge + i
        blank.edge_from_region[i] = int(state.region_code_to_idx[r.from_code])
        blank.edge_to_region[i] = n_r + entries.index(e)
        blank.edge_route_type[i] = K.ROUTE_TYPE_ORBITAL_TRANSFER
        blank.edge_delta_v[i] = r.delta_v
        blank.edge_transit_weeks[i] = r.transit_weeks
        blank.edge_synodic_weeks[i] = r.synodic_weeks
        blank.edge_window_offset[i] = r.window_offset
        blank.edge_propellant_per_unit[i] = r.propellant_per_unit
        blank.edge_capacity_max[i] = r.capacity_max
    new = {name: _append(getattr(state, name), getattr(blank, name)) for name in region_fields + edge_fields}
    new["escrow_settled_count_by_region"] = _append(state.escrow_settled_count_by_region,
                                                    np.zeros(len(entries), dtype=np.int32))
    for name, arr in new.items():
        setattr(state, name, arr)
    state.next_region_uid = max(int(state.next_region_uid), max(SITE_UIDS.values()) + 1)
    for i, e in enumerate(entries):
        state.region_idx_to_code.append(e.code)
        state.region_code_to_idx[e.code] = n_r + i
        state.region_display_names.append(e.name_ko)
        state.region_parent_code.append(e.planet)


# ------------------------------------------------------------------------------------------------ holds and checks
def _entry(code: str) -> SiteEntry | None:
    return next((e for e in _ENTRIES if e.code == code), None)


def site_index(state, code: str) -> int:
    return int(state.region_code_to_idx.get(code, -1))


def holds(state, inputs: Inputs | None, code: str) -> tuple[str, ...]:
    """What the design still leaves open for this site (empty when the caller gave every value)."""
    e = _entry(code)
    if e is None:
        return ("GIANT_UNKNOWN_SITE",)
    inputs = inputs or Inputs("none")
    out = []
    if inputs.exploration_mission is None:
        out.append("GIANT_MISSION_HOLD")
    if inputs.technology is None:
        out.append("GIANT_TECH_HOLD")
    if set(e.design_prerequisites) - set(inputs.prerequisites_met):
        out.append("GIANT_PREREQUISITE_HOLD")
    if code not in inputs.routes:
        out.append("GIANT_ROUTE_HOLD")
    if inputs.activation != ACTIVATION_RULE:
        out.append("GIANT_ACTIVATION_HOLD")
    return tuple(out)


def _common_block(state, inputs: Inputs | None, country: int, player: int, code: str) -> str:
    if not is_on(state):
        return "GIANT_OFF"
    if _entry(code) is None:
        return "GIANT_UNKNOWN_SITE"
    if int(country) != int(player) or not 0 <= int(country) < int(state.country_id.shape[0]):
        return "GIANT_NOT_PLAYER"
    h = holds(state, inputs, code)
    if h:
        return h[0]
    if any(int(state.country_tech_owned[int(country), TECH_INDEX_BY_ID[t]]) == 0 for t in inputs.technology):
        return "GIANT_TECH_LOCKED"
    return OK


def exploration_order(state, inputs: Inputs | None, country: int, player: int, code: str,
                      safety_mode: str = "STANDARD") -> tuple[str, LaunchMissionCommand | None]:
    """(code, the real mission command to enqueue). The engine still applies every rule of the launch itself."""
    why = _common_block(state, inputs, country, player, code)
    if why == OK and int(state.region_explored[site_index(state, code)]) != 0:
        why = "GIANT_ALREADY_EXPLORED"
    if why != OK:
        return why, None
    return OK, LaunchMissionCommand(country_id=int(country), mission_id=inputs.exploration_mission,
                                    safety_mode=safety_mode, target_region_id=site_index(state, code))


def _route_block(state, country: int, r: int) -> str:
    """The merged transit rule of settlement_eligibility: only shared hubs or the country's own bases may lie between."""
    homes = S._owner_earth_regions(state, int(country))
    if not homes:
        return "GIANT_NO_EARTH_BASE"
    out, back = S.route(state, homes[0], r, int(country)), S.route(state, r, homes[0], int(country))
    if out is None or back is None:
        return "GIANT_NO_ROUTE"
    for h in (*out[0][1:-1], *back[0][1:-1]):
        if int(state.region_node_type[h]) not in SHARED_HUB_TYPES and int(state.region_owner_country_id[h]) != int(country):
            return "GIANT_TRANSIT_HOLD"
    return OK


def found_check(state, inputs: Inputs | None, country: int, player: int, code: str, module: str = POWER) -> str:
    why = _common_block(state, inputs, country, player, code)
    if why != OK:
        return why
    r = site_index(state, code)
    if int(state.region_owner_country_id[r]) >= 0:
        return "GIANT_OWNED"
    if int(state.region_explored[r]) == 0:
        return "GIANT_UNEXPLORED"
    if module in FLOATING_FACILITIES:
        return "GIANT_FLOATING_HOLD"
    spec = get_construction_spec(module)
    if spec is None or spec.canonical_key not in UNCREWED_MODULES:
        return "GIANT_NOT_MODULE"
    if S.is_on(state):
        return "GIANT_ONE_BLOCK"
    if not _registered(code):
        return "GIANT_SESSION"
    return _route_block(state, country, r)


# ------------------------------------------------------------------------------------------------ founding
# The size of the (empty) store, without which no cargo can be received, and the standing loads, which are a cost. Not
# copied, because it would be a gift: batteries, schools, defence, identity, market access (hook SLOT_VALUES).
_REGION_FROM_TEMPLATE = ("region_stockpile_max", "region_base_power_load", "region_base_heat_load")
_BLDG_FROM_TEMPLATE = ("bldg_def_id", "bldg_tier", "bldg_max_reserve", "bldg_wage_rate", "bldg_in_good_ids",
                       "bldg_in_qty_per_lvl", "bldg_out_good_ids", "bldg_out_qty_per_lvl", "bldg_power_req_per_lvl",
                       "bldg_heat_gen_per_lvl", "bldg_power_cap_per_lvl", "bldg_thermal_cap_per_lvl")


def settlement_block(state, code: str) -> dict:
    """The shared settlement block for a station founded now (hook LATE_BIND): no residents, its habitat not built yet."""
    r = site_index(state, code)
    site = next(g for g in GIANT_SITES if g.code == code)
    hab = [b for b in S._site_buildings(state, r) if state.bldg_idx_to_key[b] == HABITAT]
    return {"version": S.BLOCK_VERSION, "scenario_id": S.SCENARIO_2035, "start_variant": site.variant,
            "site_uid": int(state.region_uid[r]), "site_code": code,
            "start": {"residents": 0, "hab_bldg_uid": int(state.bldg_uid[hab[0]]),
                      "owner_uid": int(state.country_uid[int(state.region_owner_country_id[r])])},
            "next_id": 1, "voyages": [], "totals": {"arrived": 0, "returned": 0}}


def _add_module_rows(state, r: int, country: int) -> None:
    """Level-0 rows (nothing built, no money, no workers, no output) with the per-level figures of the LEO station's own
    modules, which is what ``BuildModuleCommand`` needs to find a module to build."""
    t_r = site_index(state, TEMPLATE_CODE)
    names = _group(state, "bldg_", "bldg_uid")
    n = int(state.bldg_uid.shape[0])
    # the new rows are n .. n+4 of an empty table, so their external id is the row count, as for new pop cohorts
    blank = SimState.allocate(1, 0, 1, 1, n + len(STATION_MODULES), 0, 0, max_routes=1, max_escrows=1)
    keys = []
    for i, key in enumerate(STATION_MODULES, start=n):
        t = [b for b in S._site_buildings(state, t_r) if state.bldg_idx_to_key[b] == key]
        if len(t) != 1:
            raise GiantOrbitalError(f"기존 궤도 정거장에서 {key} 모듈을 하나로 찾을 수 없습니다")
        for name in _BLDG_FROM_TEMPLATE:
            getattr(blank, name)[i] = getattr(state, name)[t[0]]
        # an upgraded method (pm.advanced) of the template is that station's, not the new one's
        if int(state.bldg_active_pms[t[0], 0]) == 1:
            blank.bldg_out_qty_per_lvl[i] /= 1.35
            blank.bldg_in_qty_per_lvl[i] /= 1.60
        blank.bldg_uid[i] = int(state.next_bldg_uid) + i - n
        blank.bldg_region_id[i] = r
        blank.bldg_level[i] = 0
        blank.bldg_owner_entity_id[i] = K.encode_owner_entity_id(K.OWNER_COUNTRY, int(country))
        blank.bldg_employment_ratio[i] = 0.0
        blank.bldg_efficiency[i] = 0.0
        keys.append((key, str(state.bldg_display_names[t[0]])))
    for name in names:
        setattr(state, name, _append(getattr(state, name), getattr(blank, name)[n:]))
    state.next_bldg_uid = int(state.next_bldg_uid) + len(keys)
    for i, (key, label) in enumerate(keys):
        state.bldg_idx_to_key.append(key)
        state.bldg_code_to_idx[(r, key)] = n + i
        state.bldg_display_names.append(label)


def found_station(core, inputs: Inputs | None, code: str, module: str = POWER) -> tuple[str, int]:
    """Found the player's station by ordering its first uncrewed module. Returns (code, construction queue id or -1).

    The order is the engine's own ``BuildModuleCommand`` with the engine's own deposit. The country becomes the operator of
    this one station (not of the space around it: design 4.5) only if the engine takes the order; otherwise every row is
    put back and nothing has changed. Materials are not included: they have to arrive as cargo."""
    st = core.state
    country = int(core.player_country_id)
    why = found_check(st, inputs, country, core.player_country_id, code, module)
    if why != OK:
        return why, -1
    r = site_index(st, code)
    home = S._owner_earth_regions(st, country)[0]
    t_r = site_index(st, TEMPLATE_CODE)
    # everything written below is written on a copy, so putting the old objects back undoes the attempt completely
    copied = (*_REGION_FROM_TEMPLATE, "region_owner_country_id", "region_market_id", "bldg_idx_to_key",
              "bldg_display_names", "bldg_code_to_idx")
    keep = {n: getattr(st, n) for n in (*_group(st, "bldg_", "bldg_uid"), *copied, "next_bldg_uid")}
    taken = False
    try:
        for name in copied:
            setattr(st, name, getattr(st, name).copy())
        for name in _REGION_FROM_TEMPLATE:
            getattr(st, name)[r] = getattr(st, name)[t_r]
        st.region_owner_country_id[r] = country
        st.region_market_id[r] = int(st.region_market_id[home])
        _add_module_rows(st, r, country)
        block = settlement_block(st, code)
        # the engine's own command path on this state; the running core's queue of other orders is left alone
        clerk = _engine.SimulationCore(st)
        clerk.set_player_country(country)
        clerk.enqueue_commands([BuildModuleCommand(country_id=country, site_id=r, module_type_id=module, priority_slot=0)])
        taken = bool(clerk.apply_pending_commands()) and not clerk.last_command_rejections
    finally:
        if not taken:
            for name, val in keep.items():
                setattr(st, name, val)
    if not taken:
        return (clerk.last_command_rejections[0][1] if clerk.last_command_rejections else "REJECTED"), -1
    st.m5b_settlement = block
    return OK, int(st.construction_queue[-1]["queue_id"])


# ------------------------------------------------------------------------------------------------ saving
def save_world(core, path: str | Path) -> Path:
    """Save a candidate world. After founding it is the shared settlement save (its own envelope per planet). Before
    founding nothing marks the state as a test, so the normal save is put inside an envelope every normal load refuses."""
    import msgpack
    import zstandard as zstd

    from game.atomic_io import atomic_write_bytes
    from game.core.persistence import SaveLoadError, save_simulation

    st = core.state
    if not is_on(st):
        raise SaveLoadError(REASON_KO["GIANT_OFF"])
    if S.is_on(st):
        return save_simulation(core, path)
    p = int(core.player_country_id)
    if not 0 <= p < int(st.country_id.shape[0]):
        raise SaveLoadError("조작국이 정해지지 않아 저장할 수 없습니다")
    with tempfile.TemporaryDirectory() as tmp:
        inner = save_simulation(core, Path(tmp) / "inner.sav").read_bytes()
    env = {"__save_format__": WORLD_SAVE_FORMAT, "__experiment__": WORLD_TAG, "__experiment_version__": 1,
           "base_format": S.BASE_FORMAT, "scenario_id": S.SCENARIO_2035,
           "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])}, "inner": inner}
    out = Path(path)
    atomic_write_bytes(out, zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return out


def load_world(path: str | Path):
    """Open a save of ``save_world`` (inside ``session()`` once the station is founded). Refuses everything else."""
    import msgpack
    import zstandard as zstd

    from game.core.experiment_save import ExperimentContext
    from game.core.persistence import SaveLoadError, load_simulation

    try:
        env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(path).read_bytes()), raw=False)
    except Exception as exc:
        raise SaveLoadError("거대행성 궤도 거점 저장을 해독할 수 없습니다(손상)") from exc
    if not isinstance(env, dict):
        raise SaveLoadError("거대행성 궤도 거점 저장이 아닙니다")
    site = next((g for g in GIANT_SITES if env.get("__experiment__") == g.tag), None)
    if site is not None:
        return load_simulation(path, experiment=ExperimentContext(True, S.SCENARIO_2035, str(env.get("geo_map_id")), site.kind))
    player = env.get("player")
    if env.get("__experiment__") != WORLD_TAG or env.get("__save_format__") != WORLD_SAVE_FORMAT \
            or env.get("__experiment_version__") != 1 or env.get("base_format") != S.BASE_FORMAT \
            or env.get("scenario_id") != S.SCENARIO_2035 or not isinstance(env.get("inner"), bytes) \
            or not isinstance(player, dict) or not S._int(player.get("uid")):
        raise SaveLoadError("거대행성 궤도 거점 저장이 아니거나 지원하지 않는 판입니다")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "inner.sav"
        f.write_bytes(env["inner"])
        core = load_simulation(f)
    p = S._row_of_uid(core.state.country_uid, player["uid"])
    if not is_on(core.state) or p < 0 or core.state.country_idx_to_code[p] != player.get("code"):
        raise SaveLoadError("거대행성 궤도 거점 저장의 내용이 맞지 않습니다(손상)")
    core.set_player_country(p)
    return core


# ------------------------------------------------------------------------------------------------ read-only audit
@dataclass(frozen=True, slots=True)
class SiteStatus:
    code: str
    planet_ko: str
    stage: str                  # OFF | UNEXPLORED | EXPLORED | UNCREWED | CREWED
    owner: str
    residents: int
    built: tuple[tuple[str, int], ...]
    unstaffed_jobs_filled: int  # jobs the engine filled beyond the people living there (hook STAFFING); 0 when none
    holds: tuple[str, ...]


def contract_errors(state) -> list[str]:
    """What is wrong with the four rows against the shared contract (empty = fine). Reads only; for any lane's world."""
    if not is_on(state):
        return ["GIANT_OFF"]
    out = []
    for e in _ENTRIES:
        r = site_index(state, e.code)
        owner = int(state.region_owner_country_id[r])
        want = [("CODE", state.region_idx_to_code[r] == e.code), ("PARENT", state.region_parent_code[r] == e.planet),
                ("UID", int(state.region_uid[r]) == SITE_UIDS[e.code]
                 and int((state.region_uid == SITE_UIDS[e.code]).sum()) == 1),
                ("NODE_TYPE", int(state.region_node_type[r]) == K.NODE_TYPE_ORBITAL_STATION),
                ("LAYER", int(state.region_layer[r]) == K.LAYER_DEEP_SPACE),
                ("ATMOSPHERE", int(state.region_has_atmosphere[r]) == 0),
                ("PROVINCE", not (state.province_region_id == r).any())]
        if owner < 0:
            want += [("MARKET", int(state.region_market_id[r]) == -1), ("FACILITY", not (state.bldg_region_id == r).any()),
                     ("PEOPLE", not (state.pop_region_id == r).any()),
                     ("STOCK", float(state.region_stockpile[r].sum()) == 0.0)]
        out += [f"{e.code}: {k}" for k, ok in want if not ok]
    return out


def status(state, inputs: Inputs | None, code: str) -> SiteStatus:
    e = _entry(code)
    if e is None:
        raise GiantOrbitalError(REASON_KO["GIANT_UNKNOWN_SITE"])
    if not is_on(state):
        return SiteStatus(code, e.planet_ko, "OFF", "", 0, (), 0, holds(state, inputs, code))
    r = site_index(state, code)
    owner = int(state.region_owner_country_id[r])
    bs = S._site_buildings(state, r)
    people = S.residents(state, r)
    if owner < 0:
        stage = "EXPLORED" if int(state.region_explored[r]) else "UNEXPLORED"
    else:
        stage = "CREWED" if people > 0 else "UNCREWED"
    held = int(state.bldg_employed_by_prof[bs].sum()) if bs else 0
    return SiteStatus(code, e.planet_ko, stage, str(state.country_idx_to_code[owner]) if owner >= 0 else "", people,
                      tuple((state.bldg_idx_to_key[b], int(state.bldg_level[b])) for b in bs), max(0, held - people),
                      holds(state, inputs, code))
