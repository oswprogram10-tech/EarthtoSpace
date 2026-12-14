"""M4-1-REGION-EDIT-01: player split and rename of its own land regions inside one save.

CONTRACT ONLY (filled in by task RE-A). Shared by the core (engine), the UI (read-only checks on a
StateSnapshot) and the verification tests (RE-C). Signatures, reason codes and return shapes here are
fixed; changing them needs the reviewer's approval.

Rules (from the request):
- Applies only inside the running save: scenario / history / base map files are never written.
- The acting country must be the real player country of the command and own the region; the region must
  be a land region bound to the map; the moved provinces must be a non-empty proper subset of the
  provinces the region really holds now, and must match the selection the player saw (stale check).
- Every check runs before any mutation; a refused command changes nothing and consumes no UID.
- Existing region uid / internal code and every province uid stay; only the new region gets a new uid.
  Owner country and market stay for both parts.
- Only real land/sea connections from the map are used for the new region; no invented LAND_RAIL link.
- If keeping or inheriting anything (POPs, buildings, political rights, stockpiles, cash, long contracts,
  cargo, queues, ...) is not certain, the whole split is refused with a concrete reason.
- Names: str.strip + unicodedata NFC, then safety checks; only region_display_names changes.
"""

from __future__ import annotations

import copy
import math
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from game.core.constants import (
    ESCROW_IN_TRANSIT,
    LAYER_EARTH,
    NODE_TYPE_EARTH_STATE,
    ROUTE_TYPE_LAND_RAIL,
    ROUTE_TYPE_SEA_CONVOY,
)
from game.geo import regions as _regions
from game.geo.schema import KIND_CODE, KIND_LAND, KIND_SEA, GeoData, load_geo
from game.geo.transport import BORDER_CAPACITY, INTERNAL_CAPACITY, LAND_KM_PER_WEEK, _gc_km, _unit

# Refusal reason codes. The engine rejects with f"REGION_EDIT_{code}"; the UI shows REASON_TEXT_KO[code].
OK = "OK"
NOT_PLAYER = "NOT_PLAYER"  # command country is not the player country it claims to be
NO_REGION = "NO_REGION"  # region uid unknown (or removed)
NOT_OWNER = "NOT_OWNER"  # region owned by another country
NOT_LAND = "NOT_LAND"  # not a ground region on the Earth map (space / orbit / unmapped)
NO_GEOGRAPHY = "NO_GEOGRAPHY"  # scenario has no province map / connection data (1957, 2035): split unsupported
EMPTY_SELECTION = "EMPTY_SELECTION"
WHOLE_REGION = "WHOLE_REGION"  # selection is every province: not a proper subset
FOREIGN_PROVINCE = "FOREIGN_PROVINCE"  # a selected province is unknown or not in this region now
STALE_SELECTION = "STALE_SELECTION"  # region's provinces differ from what the player saw / name changed
DISCONNECTED = "DISCONNECTED"  # new part or remainder would not be connected by real map adjacency
CONNECTION_LOSS = "CONNECTION_LOSS"  # split would leave an existing connection without a real basis
UNCERTAIN_STATE = "UNCERTAIN_STATE"  # something whose keeping / inheritance is not certain (detail says what)
BAD_NAME = "BAD_NAME"  # empty after trim, too long, control / unsafe characters
DUPLICATE_NAME = "DUPLICATE_NAME"  # same display name as another region of the same country

REASON_CODES: tuple[str, ...] = (
    NOT_PLAYER, NO_REGION, NOT_OWNER, NOT_LAND, NO_GEOGRAPHY, EMPTY_SELECTION, WHOLE_REGION,
    FOREIGN_PROVINCE, STALE_SELECTION, DISCONNECTED, CONNECTION_LOSS, UNCERTAIN_STATE, BAD_NAME,
    DUPLICATE_NAME,
)

REASON_TEXT_KO: dict[str, str] = {
    NOT_PLAYER: "플레이어 국가의 명령이 아닙니다.",
    NO_REGION: "해당 주를 찾을 수 없습니다.",
    NOT_OWNER: "자국이 소유한 주가 아닙니다.",
    NOT_LAND: "지상 지도에 있는 주가 아닙니다.",
    NO_GEOGRAPHY: "이 시나리오에는 프로빈스 지도·연결 정보가 없어 주 분할을 지원하지 않습니다.",
    EMPTY_SELECTION: "떼어 낼 프로빈스를 하나 이상 고르세요.",
    WHOLE_REGION: "주의 모든 프로빈스를 고를 수는 없습니다. 원래 주에 하나 이상 남겨야 합니다.",
    FOREIGN_PROVINCE: "이 주에 속하지 않은 프로빈스가 선택되었습니다.",
    STALE_SELECTION: "선택한 뒤 주의 상태가 바뀌었습니다. 다시 선택하세요.",
    DISCONNECTED: "새 주나 남는 주가 지리적으로 이어지지 않습니다.",
    CONNECTION_LOSS: "이 분할은 기존 교통 연결의 실제 근거를 없앱니다.",
    UNCERTAIN_STATE: "보존·승계를 확실히 할 수 없는 항목이 있어 분할할 수 없습니다.",
    BAD_NAME: "사용할 수 없는 이름입니다.",
    DUPLICATE_NAME: "같은 나라에 이미 같은 이름의 주가 있습니다.",
}

MAX_NAME_LEN = 40  # TODO(balance): display-name length limit (characters after NFC)


@dataclass(frozen=True)
class Verdict:
    """Result of a check. ``code`` is OK or one of REASON_CODES; ``detail`` is a concrete Korean reason."""

    code: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.code == OK




# ---------------------------------------------------------------------------------------------------
# Inventory of everything in SimState that refers to a region, province or edge, and how a player split
# treats it (RE-A). tests/test_region_edit_core.py pins this list to the SimState fields: a new field that
# names a region / province / anchor / edge must be classified here before the tests pass again.
#   "kept"       : exact rule, nothing to decide (region index and uid of the parent stay)
#   "copied"     : the new region row copies the parent's value (character of the place)
#   "zeroed"     : per-tick scratch of the new region row (rebuilt by the next tick)
#   "share"      : divided by area share; the sum is conserved
#   "moved"      : follows its province anchor to the new region
#   "uncertain"  : refused with UNCERTAIN_STATE while the parent region really has such an item
# ---------------------------------------------------------------------------------------------------
STATE_REGION_REFS: dict[str, str] = {
    # region rows (split_region fills the new row: REGION_COPY / REGION_ZERO / REGION_SHARE / REGION_SPECIAL)
    "region_*": "per-row rule in game.geo.regions (copied / zeroed / share / special); the parent row keeps its index",
    "escrow_settled_count_by_region": "zeroed (new row)",
    # province jurisdiction
    "province_region_id": "moved (selected provinces point at the new region)",
    "province_uid": "kept (map table, never changes)", "province_kind": "kept", "province_area_km2": "kept",
    "province_latlon": "kept", "province_state_idx": "kept", "geo_map_id": "kept", "state_codes": "kept",
    "geo_static_hash": "kept", "next_region_uid": "advanced by exactly one on success",
    # buildings and people
    "bldg_region_id": "moved (anchored in a moved province); unanchored buildings stay in the parent (M42-005)",
    "bldg_anchor_uid": "kept", "bldg_anchor_kind": "kept", "bldg_code_to_idx": "moved with the building",
    "pop_region_id": "moved (anchored cohorts) / split by area share (unanchored cohorts, exact totals)",
    "pop_anchor_uid": "kept", "pop_anchor_kind": "kept",
    "lawovr_region_uid": "copied (the parent's regional law exceptions apply to the new region too, M42-004)",
    # logistics graph (edges are never deleted or renumbered)
    "edge_*": "kept (existing edge rows are never changed, deleted or renumbered; a player split only appends)",
    "edge_from_region": "kept (CONNECTION_LOSS refuses a split that would remove a real basis)",
    "edge_to_region": "kept (same)",
    "route_origin_region": "uncertain when an active trade route starts here",
    "route_dest_region": "uncertain when an active trade route ends here",
    "route_edge_id": "kept (edges stay)", "route_hop_edges": "kept (edges stay)",
    "escrow_origin_region": "uncertain while cargo is in transit from here",
    "escrow_dest_region": "uncertain while cargo is in transit to here",
    "escrow_edge_id": "kept (edges stay)", "escrow_path_edges": "kept (edges stay)",
    # lists of dicts
    "construction_queue": "uncertain when a project is queued in the region",
    "active_missions": "uncertain when a launch or target region is this region",
    "lease_treaties": "uncertain when this region hosts a lease",
    "independence_crises": "uncertain when a crisis is open for this region",
    "map_markers": "kept (display only: capital / port markers keep their region code)",
    "geo_split_log": "appended (audit record of every split)",
    "region_code_to_idx": "new code added", "region_idx_to_code": "new code appended",
    "region_display_names": "new name appended (rename changes only this list)",
    "region_parent_code": "new row copies the parent's value",
}

REGION_REF_NAME_PARTS = ("region", "province", "anchor", "edge")
REGION_REF_EXTRA_FIELDS = (
    "construction_queue", "active_missions", "lease_treaties", "independence_crises", "map_markers",
    "geo_split_log", "state_codes", "geo_map_id", "geo_static_hash", "next_region_uid",
)


def region_reference_fields(names) -> list[str]:
    """SimState field names that refer to regions / provinces / edges (what STATE_REGION_REFS must cover)."""
    out = [n for n in names if any(part in n for part in REGION_REF_NAME_PARTS) or n in REGION_REF_EXTRA_FIELDS]
    return sorted(out)


def inventory_covers(field_name: str) -> bool:
    if field_name in STATE_REGION_REFS:
        return True
    return any(k.endswith("*") and field_name.startswith(k[:-1]) for k in STATE_REGION_REFS)


# ---------------------------------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------------------------------
_BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
_ZERO_WIDTH = frozenset(chr(c) for c in (0x200B, 0x200C, 0x200D, 0xFEFF))
_BAD_CATEGORIES = frozenset({"Cc", "Cs", "Cn", "Co", "Cf", "Zl", "Zp"})


def normalize_region_name(raw: str) -> tuple[str, Verdict]:
    """trim + NFC + safety checks. Returns (clean name, verdict). Pure function."""
    if not isinstance(raw, str):
        return "", Verdict(BAD_NAME, "이름이 글자가 아닙니다.")
    name = unicodedata.normalize("NFC", raw.strip())
    if not name:
        return "", Verdict(BAD_NAME, "이름이 비어 있습니다.")
    if len(name) > MAX_NAME_LEN:
        return name, Verdict(BAD_NAME, f"이름이 너무 깁니다(최대 {MAX_NAME_LEN}자, 현재 {len(name)}자).")
    for ch in name:
        if ch in _BIDI:
            return name, Verdict(BAD_NAME, "글자 방향을 바꾸는 제어 문자는 쓸 수 없습니다.")
        if ch in _ZERO_WIDTH:
            return name, Verdict(BAD_NAME, "폭이 없는 보이지 않는 글자는 쓸 수 없습니다.")
        cat = unicodedata.category(ch)
        if cat in _BAD_CATEGORIES:
            if cat == "Cc":
                return name, Verdict(BAD_NAME, "줄바꿈·탭 같은 제어 문자는 쓸 수 없습니다.")
            if cat == "Cs":
                return name, Verdict(BAD_NAME, "깨진 글자(서로게이트)는 쓸 수 없습니다.")
            if cat == "Cn":
                return name, Verdict(BAD_NAME, "정의되지 않은 글자는 쓸 수 없습니다.")
            return name, Verdict(BAD_NAME, "눈에 보이지 않거나 특수한 글자는 쓸 수 없습니다.")
    return name, Verdict(OK)


# ---------------------------------------------------------------------------------------------------
# One reading of SimState / StateSnapshot
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Facts:
    region_uid: np.ndarray
    owner: np.ndarray
    layer: np.ndarray
    node_type: np.ndarray
    names: tuple[str, ...]
    prov_uid: np.ndarray
    prov_region: np.ndarray
    map_id: str | None


def _facts(view) -> _Facts:
    if hasattr(view, "region_uid"):  # SimState
        n_r = int(view.region_uid.shape[0])
        names = tuple(
            str(view.region_display_names[i]) if i < len(view.region_display_names) else str(view.region_idx_to_code[i])
            for i in range(n_r)
        )
        return _Facts(view.region_uid, view.region_owner_country_id, view.region_layer, view.region_node_type,
                      names, view.province_uid, view.province_region_id, str(view.geo_map_id))
    n_r = int(view.region_uids.shape[0])  # StateSnapshot
    names = tuple(view.region_display_names) if len(view.region_display_names) == n_r else tuple(view.region_codes)
    return _Facts(view.region_uids, view.region_owner_country_id, view.region_layers, view.region_node_types,
                  names, view.province_uids, view.province_region_id, None)


def _norm_existing(name: str) -> str:
    return unicodedata.normalize("NFC", str(name).strip())


@lru_cache(maxsize=2)
def _load_geo_cached(folder: str) -> GeoData | None:
    try:
        geo, _ = load_geo(folder, check_pixels=False)
    except Exception:  # missing or damaged map files: the split is simply not offered
        return None
    return geo


def _geo_for(f: _Facts) -> GeoData | None:
    """The map table that matches the provinces of this state (neighbour lists), or None."""
    if f.prov_uid.shape[0] == 0:
        return None
    # Same search as the scenario loader (bind_scenario_geography): scenario folder first, then the repo root.
    # A save does not remember the scenario path or geo_dir, so the shipped default "assets/maps/earth" and
    # the shipped scenario folder (data/) are assumed; the province-uid and map-id checks below catch any mismatch.
    try:
        folder = _regions._resolve_geo_dir("assets/maps/earth", _regions.REPO_ROOT / "data" / "scenario.json")
    except _regions.GeographyError:
        return None
    geo = _load_geo_cached(str(folder))
    if geo is None or not np.array_equal(geo.province_uid.astype(np.int64), f.prov_uid.astype(np.int64)):
        return None
    if f.map_id is not None and f.map_id != geo.map_id:
        return None
    return geo


def _region_index(f: _Facts, region_uid: int) -> int:
    hit = np.flatnonzero(f.region_uid == int(region_uid))
    return int(hit[0]) if hit.size else -1


def _land_region_verdict(f: _Facts, country_id: int, region_uid: int) -> tuple[int, Verdict]:
    r = _region_index(f, region_uid)
    if r < 0:
        return -1, Verdict(NO_REGION, "이 번호의 주가 없습니다(이미 사라졌거나 잘못된 번호).")
    if int(f.owner[r]) != int(country_id):
        return r, Verdict(NOT_OWNER, f"'{f.names[r]}'은(는) 자국이 소유한 주가 아닙니다.")
    if int(f.layer[r]) != LAYER_EARTH or int(f.node_type[r]) != NODE_TYPE_EARTH_STATE:
        return r, Verdict(NOT_LAND, f"'{f.names[r]}'은(는) 지상의 주가 아닙니다(우주·궤도·해역).")
    if f.prov_uid.shape[0] > 0 and not np.any(f.prov_region == r):
        return r, Verdict(NOT_LAND, f"'{f.names[r]}'에는 지도 프로빈스가 연결되어 있지 않습니다.")
    return r, Verdict(OK)


def split_support(view, country_id: int, region_uid: int) -> Verdict:
    """Can this country split this region at all (before choosing provinces)? ``view`` is a SimState or a
    StateSnapshot. Used by the UI to enable the split action or show the reason (NO_GEOGRAPHY on 1957/2035)."""
    f = _facts(view)
    r, v = _land_region_verdict(f, country_id, region_uid)
    if not v.ok:
        return v
    if _geo_for(f) is None:
        return Verdict(NO_GEOGRAPHY, REASON_TEXT_KO[NO_GEOGRAPHY])
    if int(np.count_nonzero(f.prov_region == r)) < 2:
        return Verdict(WHOLE_REGION, f"'{f.names[r]}'은(는) 프로빈스가 하나뿐이라 나눌 수 없습니다.")
    return Verdict(OK)


def rename_support(view, country_id: int, region_uid: int) -> Verdict:
    """Can this country rename this region? Works without map geography (1957/2035) for own land regions."""
    f = _facts(view)
    _, v = _land_region_verdict(f, country_id, region_uid)
    return v


def _is_player(cmd, player_country_id: int) -> Verdict:
    if int(player_country_id) < 0 or int(cmd.country_id) != int(player_country_id):
        return Verdict(NOT_PLAYER, "플레이어 국가가 내린 명령이 아닙니다.")
    return Verdict(OK)


def _names_of_country(f: _Facts, country_id: int, skip: int) -> set[str]:
    return {_norm_existing(f.names[i]) for i in range(len(f.names))
            if i != skip and int(f.owner[i]) == int(country_id)}


# ---------------------------------------------------------------------------------------------------
# Real map adjacency
# ---------------------------------------------------------------------------------------------------
def _neighbors(geo: GeoData, d: int) -> list[int]:
    return geo.neighbor_idx[geo.neighbor_ptr[d]: geo.neighbor_ptr[d + 1]].tolist()


def _is_connected(geo: GeoData, members: set[int]) -> bool:
    """True when the provinces form one piece over real land-to-land adjacency."""
    land = KIND_CODE[KIND_LAND]
    if not members:
        return False
    start = min(members)
    seen = {start}
    todo = deque([start])
    while todo:
        u = todo.popleft()
        for v in _neighbors(geo, u):
            if v in members and v not in seen and int(geo.province_kind[v]) == land:
                seen.add(v)
                todo.append(v)
    return len(seen) == len(members)


def _contacts(geo: GeoData, prov_region: np.ndarray, members: set[int], self_region: int) -> tuple[set[int], bool]:
    """(regions other than ``self_region`` that touch the provinces over land, touches the sea)."""
    land, sea = KIND_CODE[KIND_LAND], KIND_CODE[KIND_SEA]
    regs: set[int] = set()
    coastal = False
    for d in members:
        for v in _neighbors(geo, d):
            if v in members:
                continue
            k = int(geo.province_kind[v])
            if k == sea:
                coastal = True
            elif k == land:
                rv = int(prov_region[v])
                if rv >= 0 and rv != self_region:
                    regs.add(rv)
    return regs, coastal


def _centre(geo: GeoData, unit: np.ndarray, members) -> np.ndarray:
    idx = np.asarray(sorted(members), dtype=np.int64)
    w = geo.province_area_km2[idx].astype(np.float64)
    v = (unit[idx] * w[:, None]).sum(axis=0)
    return v / max(float(np.linalg.norm(v)), 1e-12)


# ---------------------------------------------------------------------------------------------------
# Split plan
# ---------------------------------------------------------------------------------------------------
@dataclass
class SplitPlan:
    region_idx: int = -1
    province_uids: list[int] = field(default_factory=list)
    new_name: str = ""
    parent_name: str = ""  # "" = keep
    links: list[tuple[int, int, float, int]] = field(default_factory=list)  # (other idx, type, capacity, weeks)


def _uncertain_items(st, r: int) -> list[str]:
    """Things attached to region r whose keeping / inheritance a split cannot guarantee (see STATE_REGION_REFS)."""
    out: list[str] = []
    n_cargo = int(np.count_nonzero(
        (st.escrow_status == ESCROW_IN_TRANSIT) & ((st.escrow_origin_region == r) | (st.escrow_dest_region == r))
    ))
    if n_cargo:
        out.append(f"운송 중인 화물 {n_cargo}건(출발지 또는 목적지)")
    n_route = int(np.count_nonzero((st.route_active != 0) & ((st.route_origin_region == r) | (st.route_dest_region == r))))
    if n_route:
        out.append(f"이 주를 지나는 교역로 {n_route}개")
    n_queue = sum(1 for q in st.construction_queue if int(q.get("region_id", -1)) == r)
    if n_queue:
        out.append(f"건설 대기열 {n_queue}건")
    n_lease = sum(1 for t in st.lease_treaties if int(t.get("host_region_id", -1)) == r)
    if n_lease:
        out.append(f"발사장 리스 조약 {n_lease}건")
    n_crisis = sum(1 for c in st.independence_crises if int(c.get("region_id", -1)) == r)
    if n_crisis:
        out.append(f"진행 중인 독립 위기 {n_crisis}건")
    n_mission = sum(1 for m in st.active_missions
                    if int(m.get("launch_site_id", -1)) == r or int(m.get("target_region_id", -1)) == r)
    if n_mission:
        out.append(f"진행 중인 미션 {n_mission}건(발사장 또는 목적지)")
    return out


def _plan_split(state, cmd, player_country_id: int) -> tuple[Verdict, SplitPlan | None]:
    v = _is_player(cmd, player_country_id)
    if not v.ok:
        return v, None
    f = _facts(state)
    r, v = _land_region_verdict(f, int(cmd.country_id), int(cmd.region_uid))
    if not v.ok:
        return v, None
    geo = _geo_for(f)
    if geo is None:
        return Verdict(NO_GEOGRAPHY, REASON_TEXT_KO[NO_GEOGRAPHY]), None
    rname = f.names[r]

    # --- selection (everything is checked against the state as it is now)
    moved_uids = sorted({int(u) for u in cmd.province_uids})
    if not moved_uids:
        return Verdict(EMPTY_SELECTION, REASON_TEXT_KO[EMPTY_SELECTION]), None
    own = np.flatnonzero(f.prov_region == r)
    own_uids = {int(f.prov_uid[i]) for i in own.tolist()}
    foreign = [u for u in moved_uids if u not in own_uids]
    if foreign:
        return Verdict(FOREIGN_PROVINCE, f"프로빈스 {foreign[0]}은(는) '{rname}'에 속해 있지 않습니다"
                                          f"(다른 주이거나 이미 다른 주로 옮겨졌습니다)."), None
    if {int(u) for u in cmd.expected_province_uids} != own_uids:
        return Verdict(STALE_SELECTION, f"'{rname}'의 프로빈스 구성이 선택할 때와 다릅니다. 다시 선택하세요."), None
    if len(moved_uids) >= len(own_uids):
        return Verdict(WHOLE_REGION, REASON_TEXT_KO[WHOLE_REGION]), None

    # --- names
    taken = _names_of_country(f, int(cmd.country_id), skip=r)
    parent_new = ""
    final_parent = _norm_existing(rname)
    if str(cmd.parent_region_name).strip():
        parent_new, nv = normalize_region_name(cmd.parent_region_name)
        if not nv.ok:
            return Verdict(BAD_NAME, "남는 주의 새 이름: " + nv.detail), None
        if parent_new in taken:
            return Verdict(DUPLICATE_NAME, f"'{parent_new}' 이름의 주가 이미 있습니다."), None
        final_parent = parent_new
    if str(cmd.new_region_name).strip():
        new_name, nv = normalize_region_name(cmd.new_region_name)
        if not nv.ok:
            return Verdict(BAD_NAME, "새 주의 이름: " + nv.detail), None
        if new_name in taken or new_name == final_parent:
            return Verdict(DUPLICATE_NAME, f"'{new_name}' 이름의 주가 이미 있습니다."), None
    else:
        base = f"{final_parent} (분할)"
        new_name, k = base, 2
        while new_name in taken or new_name == final_parent:
            new_name = f"{final_parent} (분할 {k})"
            k += 1

    # --- things whose keeping is not certain
    items = _uncertain_items(state, r)
    other_kind_edges = [
        e for e in range(int(state.edge_id.shape[0]))
        if (int(state.edge_from_region[e]) == r or int(state.edge_to_region[e]) == r)
        and int(state.edge_route_type[e]) not in (ROUTE_TYPE_LAND_RAIL, ROUTE_TYPE_SEA_CONVOY)
    ]
    if other_kind_edges:
        items.append(f"발사·궤도 연결 {len(other_kind_edges)}개")
    if items:
        return Verdict(UNCERTAIN_STATE, "보존·승계를 확실히 할 수 없는 항목: " + ", ".join(items)), None

    # --- real connections
    land = KIND_CODE[KIND_LAND]
    dense_of = {int(u): int(d) for u, d in zip(moved_uids, geo.dense_of(moved_uids).tolist(), strict=True)}
    moved = set(dense_of.values())
    all_own = {int(i) for i in own.tolist()}
    rest = all_own - moved
    if any(int(geo.province_kind[d]) != land for d in all_own):
        return Verdict(NOT_LAND, f"'{rname}'에 육지가 아닌 프로빈스가 있습니다."), None
    if not _is_connected(geo, moved):
        return Verdict(DISCONNECTED, "떼어 낼 프로빈스들이 서로 육지로 이어져 있지 않습니다."), None
    if not _is_connected(geo, rest):
        return Verdict(DISCONNECTED, f"분할하면 남는 '{rname}'이(가) 육지로 이어지지 않는 조각으로 갈라집니다."), None

    before_regs, before_coast = _contacts(geo, f.prov_region, all_own, r)
    rest_regs, rest_coast = _contacts(geo, f.prov_region, rest, r)
    for e in range(int(state.edge_id.shape[0])):
        a, b = int(state.edge_from_region[e]), int(state.edge_to_region[e])
        if r not in (a, b):
            continue
        other = b if a == r else a
        rtype = int(state.edge_route_type[e])
        if rtype == ROUTE_TYPE_LAND_RAIL and other in before_regs and other not in rest_regs:
            return Verdict(CONNECTION_LOSS, f"'{rname}'과(와) '{f.names[other]}'의 육상 연결은 떼어 내는 프로빈스의 "
                                            f"맞닿음에 근거하는데, 분할 뒤 남는 주는 그 지역과 맞닿지 않습니다."), None
        if rtype == ROUTE_TYPE_SEA_CONVOY and before_coast and not rest_coast:
            return Verdict(CONNECTION_LOSS, f"'{rname}'의 해상 연결은 바다와 맞닿은 프로빈스에 근거하는데, "
                                            f"분할 뒤 남는 주는 바다에 닿지 않습니다."), None

    unit = _unit(geo.province_latlon)
    new_regs, _ = _contacts(geo, f.prov_region, moved, -1)  # includes r itself (the remainder)
    new_centre = _centre(geo, unit, moved)
    links: list[tuple[int, int, float, int]] = []
    for o in sorted(new_regs):
        members = rest if o == r else {int(i) for i in np.flatnonzero(f.prov_region == o).tolist()}
        km = _gc_km(new_centre, _centre(geo, unit, members))
        cap = INTERNAL_CAPACITY if int(f.owner[o]) == int(f.owner[r]) else BORDER_CAPACITY
        links.append((int(o), ROUTE_TYPE_LAND_RAIL, cap, max(1, math.ceil(km / LAND_KM_PER_WEEK))))
    if r not in {o for o, _, _, _ in links}:
        return Verdict(DISCONNECTED, "새 주와 남는 주가 서로 맞닿지 않습니다."), None
    return Verdict(OK), SplitPlan(r, moved_uids, new_name, parent_new, links)


def check_split(state, cmd, player_country_id: int) -> Verdict:
    """Every check of a SplitRegionCommand, without changing ``state``."""
    return _plan_split(state, cmd, player_country_id)[0]


def apply_split(state, cmd, player_country_id: int) -> tuple[Verdict, int]:
    """Check, then split atomically. Returns (verdict, new region index or -1). Refused => state unchanged."""
    verdict, plan = _plan_split(state, cmd, player_country_id)
    if not verdict.ok or plan is None:
        return verdict, -1
    backup = copy.deepcopy(state)  # safety net only: every known refusal is decided above
    try:
        new_r = _regions.split_region(state, plan.region_idx, plan.province_uids, links=plan.links, new_name=plan.new_name)
        if plan.parent_name:
            state.region_display_names[plan.region_idx] = plan.parent_name
    except Exception as exc:  # an unforeseen failure must still leave the state untouched
        state.__dict__.update(copy.deepcopy(backup).__dict__)  # own copies: nothing is shared with the backup
        _regions.freeze_static_geography(state)
        return Verdict(UNCERTAIN_STATE, f"분할 중 예상하지 못한 문제가 생겨 되돌렸습니다({type(exc).__name__}: {exc})."), -1
    state.geo_split_log[-1]["player_split"] = True
    state.geo_split_log[-1]["links"] = len(plan.links)
    return Verdict(OK), new_r


# ---------------------------------------------------------------------------------------------------
# Rename
# ---------------------------------------------------------------------------------------------------
def _plan_rename(state, cmd, player_country_id: int) -> tuple[Verdict, int, str]:
    v = _is_player(cmd, player_country_id)
    if not v.ok:
        return v, -1, ""
    f = _facts(state)
    r, v = _land_region_verdict(f, int(cmd.country_id), int(cmd.region_uid))
    if not v.ok:
        return v, -1, ""
    name, nv = normalize_region_name(cmd.new_name)
    if not nv.ok:
        return nv, -1, ""
    if str(cmd.expected_name) and _norm_existing(cmd.expected_name) != _norm_existing(f.names[r]):
        return Verdict(STALE_SELECTION, f"주 이름이 선택할 때('{cmd.expected_name}')와 다릅니다(현재 '{f.names[r]}')."), -1, ""
    if name in _names_of_country(f, int(cmd.country_id), skip=r):
        return Verdict(DUPLICATE_NAME, f"'{name}' 이름의 주가 이미 있습니다."), -1, ""
    return Verdict(OK), r, name


def check_rename(state, cmd, player_country_id: int) -> Verdict:
    """Every check of a RenameRegionCommand, without changing ``state``."""
    return _plan_rename(state, cmd, player_country_id)[0]


def apply_rename(state, cmd, player_country_id: int) -> Verdict:
    """Check, then set region_display_names[region]. Refused => state unchanged."""
    verdict, r, name = _plan_rename(state, cmd, player_country_id)
    if not verdict.ok:
        return verdict
    while len(state.region_display_names) < int(state.region_id.shape[0]):  # old saves may lack names
        state.region_display_names.append(str(state.region_idx_to_code[len(state.region_display_names)]))
    state.region_display_names[r] = name
    return Verdict(OK)
