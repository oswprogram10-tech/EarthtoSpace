"""M4-1 simulation-side geography: scenario map binding, permanent region uids, split states.

docs/m4_1_plan.md section 3. A region (RegionNode) owns a set of provinces through
``SimState.province_region_id``. Splitting a region appends a new RegionNode row and moves part of its
provinces there; totals are conserved exactly. M42-005: buildings and pop cohorts anchored in a moved
province move whole; unanchored pops are split by area share and unanchored buildings stay in the
parent (the fallback, recorded in ``SimState.geo_split_log``). M42-004: the parent's law overrides are
copied to the new region uid.
"""

from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import fields
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from game.core.constants import ANCHOR_KIND_CODES, NODE_TYPE_SEA_NODE, ROUTE_TYPE_LAND_RAIL
from game.core.state import SimState
from game.core.uids import next_after
from game.geo import graph
from game.population import movement_ledger as _moves
from game.geo.schema import GEO_JSON_NAME, UID_RANGE, GeoDataError, KIND_CODE, KIND_LAKE, KIND_LAND, KIND_SEA, parse_geo

REPO_ROOT = Path(__file__).resolve().parents[2]

# TODO(balance): capacity/cost of the internal link between a split state and its parent.
SPLIT_LINK_CAPACITY = 1_000_000.0
SPLIT_LINK_DELTA_V = 0.0


class GeographyError(ValueError):
    """Scenario geography or a split/release request does not fit the map."""


# ---------------------------------------------------------------- permanent region uids

def derive_region_uids(codes: list[str], given: list[int | None] | None = None) -> np.ndarray:
    """Permanent int64 uid per region: the scenario's "uid" when given, else crc32(code).

    Collisions (and clashes with given uids) are resolved by probing upward in region order, so the
    result depends only on the codes and is the same for a fresh load and for an old save.
    """
    n = len(codes)
    out = np.zeros(n, dtype=np.int64)
    used: set[int] = set()
    given = given or [None] * n
    for i, g in enumerate(given):
        if g is not None:
            if int(g) <= 0 or int(g) in used:
                raise GeographyError(f"region {codes[i]}: uid {g} is not positive or not unique")
            out[i] = int(g)
            used.add(int(g))
    for i, code in enumerate(codes):
        if given[i] is not None:
            continue
        u = (zlib.crc32(code.encode("utf-8")) & 0x7FFFFFFF) or 1
        while u in used:
            u = (u % 0x7FFFFFFF) + 1
        out[i] = u
        used.add(u)
    return out


def next_free_uid(state: SimState) -> int:
    u = max(int(state.next_region_uid), int(state.region_uid.max()) + 1 if state.region_uid.size else 1)
    taken = set(state.region_uid.tolist())
    while u in taken:
        u += 1
    return u


# ---------------------------------------------------------------- scenario binding

def _resolve_geo_dir(geo_dir: str, scenario_path: Path) -> Path:
    for base in (scenario_path.parent, REPO_ROOT):
        cand = (base / geo_dir).resolve()
        if (cand / GEO_JSON_NAME).is_file():
            return cand
    raise GeographyError(f"geography: no {GEO_JSON_NAME} under '{geo_dir}'")


def bind_scenario_geography(state: SimState, block: dict, scenario_path: Path) -> None:
    """Fill the province arrays from the scenario's "geography" block and the map table.

    block = {"map_id", "geo_dir" (default assets/maps/earth),
             "region_provinces": {region code: [uid, ...]}, "region_states": {region code: [state code]}}
    """
    geo_dir = _resolve_geo_dir(str(block.get("geo_dir", "assets/maps/earth")), scenario_path)
    try:
        geo = parse_geo(json.loads((geo_dir / GEO_JSON_NAME).read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, GeoDataError) as exc:
        raise GeographyError(f"geography: map table in '{geo_dir}' is damaged ({type(exc).__name__}: {exc})") from exc
    want = str(block.get("map_id", ""))
    if want and want != geo.map_id:
        raise GeographyError(f"geography: scenario wants map '{want}', '{geo_dir}' has '{geo.map_id}'")
    n_p = geo.n_provinces
    prov_region = np.full(n_p, -1, dtype=np.int32)
    state_index = {c: i for i, c in enumerate(geo.state_codes)}
    members_of_state: dict[int, list[int]] = {}
    for d in range(n_p):
        s = int(geo.province_state_idx[d])
        if s >= 0:
            members_of_state.setdefault(s, []).append(d)

    def _assign(code: str, dense: list[int]) -> None:
        if code not in state.region_code_to_idx:
            raise GeographyError(f"geography: unknown region code '{code}'")
        r = state.region_code_to_idx[code]
        is_sea_node = int(state.region_node_type[r]) == NODE_TYPE_SEA_NODE
        for d in dense:
            if prov_region[d] >= 0:
                raise GeographyError(f"geography: province {int(geo.province_uid[d])} assigned twice")
            k = int(geo.province_kind[d])
            if k == KIND_CODE[KIND_LAKE]:
                raise GeographyError(f"geography: lake {int(geo.province_uid[d])} cannot belong to a region")
            if (k == KIND_CODE[KIND_SEA]) != is_sea_node:
                raise GeographyError(
                    f"geography: region '{code}' and province {int(geo.province_uid[d])} disagree on land/sea"
                )
            prov_region[d] = r

    for code, uids in sorted(block.get("region_provinces", {}).items()):
        dense = geo.dense_of([int(u) for u in uids])
        if np.any(dense < 0):
            raise GeographyError(f"geography: region '{code}' lists a province uid not on the map")
        _assign(code, dense.tolist())
    for code, scodes in sorted(block.get("region_states", {}).items()):
        dense_l: list[int] = []
        for sc in scodes:
            if sc not in state_index:
                raise GeographyError(f"geography: region '{code}' lists unknown state '{sc}'")
            dense_l.extend(members_of_state[state_index[sc]])
        _assign(code, dense_l)

    state.geo_map_id = geo.map_id
    state.province_uid = geo.province_uid.astype(np.int32).copy()
    state.province_region_id = prov_region
    state.province_state_idx = geo.province_state_idx.astype(np.int32).copy()
    state.province_kind = geo.province_kind.astype(np.int8).copy()
    state.province_area_km2 = geo.province_area_km2.astype(np.float64).copy()
    state.province_latlon = geo.province_latlon.astype(np.float32).copy()
    state.state_codes = list(geo.state_codes)
    state.geo_static_hash = static_geo_hash(state)
    freeze_static_geography(state)


# ---------------------------------------------------------------- A03: map identity and checks

STATIC_GEO_FIELDS = ("province_uid", "province_kind", "province_state_idx", "province_area_km2", "province_latlon")


def static_geo_hash(state: SimState) -> str:
    """SHA-256 of the map tables that never change in play: map id, state codes and the per-province
    uid, kind, state, area and centre. Little-endian bytes, so it is the same on every machine."""
    h = hashlib.sha256()
    h.update(b"earth_geo_static/1\0")
    h.update(state.geo_map_id.encode("utf-8") + b"\0")
    h.update(json.dumps(list(state.state_codes), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    for name in STATIC_GEO_FIELDS:
        arr = np.ascontiguousarray(getattr(state, name))
        h.update(name.encode("ascii") + str(arr.shape).encode("ascii"))
        h.update(arr.astype(arr.dtype.newbyteorder("<")).tobytes())
    return h.hexdigest()


def freeze_static_geography(state: SimState) -> None:
    """Make the immutable map tables read-only, so the cached fingerprint cannot go stale silently."""
    for name in STATIC_GEO_FIELDS:
        getattr(state, name).flags.writeable = False


def geography_errors(state: SimState) -> list[str]:
    """Every problem in the geography of a decoded state (empty = consistent). Korean, for the player.

    A state without a map (no provinces) must carry no map id, state codes or fingerprint either: that
    is a normal map-less scenario. A state with provinces must have all of them and they must agree."""
    errors: list[str] = []
    n_r = int(state.region_id.shape[0])
    n_p = int(state.province_uid.shape[0])
    ru = state.region_uid
    if ru.shape[0] == n_r and n_r:
        if int(ru.min()) <= 0:
            errors.append("region_uid: 0 이하의 영구 지역 번호가 있습니다")
        if np.unique(ru).size != ru.size:
            errors.append("region_uid: 영구 지역 번호가 겹칩니다")
    if int(state.next_region_uid) < 0:
        # Only a hint: next_free_uid() always starts above the largest uid in use.
        errors.append(f"next_region_uid({state.next_region_uid})가 음수입니다")
    if n_p == 0:
        if state.geo_map_id or state.state_codes or state.geo_static_hash:
            errors.append("지도 정보(지도 이름·주 목록·지문)는 있는데 프로빈스 자료가 없습니다")
        return errors

    if not state.geo_map_id:
        errors.append("프로빈스 자료는 있는데 지도 이름(geo_map_id)이 없습니다")
    for name in STATIC_GEO_FIELDS[1:] + ("province_region_id",):
        if getattr(state, name).shape[0] != n_p:
            errors.append(f"{name}: 프로빈스 수({n_p})와 길이가 다릅니다")
    if errors:
        return errors
    uid = state.province_uid.astype(np.int64)
    kind = state.province_kind.astype(np.int64)
    st_idx = state.province_state_idx.astype(np.int64)
    if n_p > 1 and np.any(np.diff(uid) <= 0):
        errors.append("province_uid: 프로빈스 번호가 오름차순이 아니거나 겹칩니다")
    if np.any((kind < 0) | (kind > 2)):
        errors.append("province_kind: 0(육지)·1(바다)·2(호수) 밖의 값이 있습니다")
        return errors
    for name, code in KIND_CODE.items():
        lo, hi = UID_RANGE[name]
        bad = (kind == code) & ((uid < lo) | (uid > hi))
        if bad.any():
            errors.append(f"province_uid: {name} 프로빈스 번호 {int(uid[bad][0]):#x}가 범위를 벗어났습니다")
    n_s = len(state.state_codes)
    if len(set(state.state_codes)) != n_s:
        errors.append("state_codes: 주 코드가 겹칩니다")
    land = kind == KIND_CODE[KIND_LAND]
    if np.any(land & ((st_idx < 0) | (st_idx >= n_s))):
        errors.append("province_state_idx: 육지 프로빈스가 없는 주를 가리킵니다")
    if np.any(~land & (st_idx != -1)):
        errors.append("province_state_idx: 바다·호수 프로빈스가 주에 속해 있습니다")
    if n_s and np.setdiff1d(np.arange(n_s), st_idx[land]).size:
        errors.append("state_codes: 프로빈스가 하나도 없는 주가 있습니다")
    area = state.province_area_km2
    ll = state.province_latlon.astype(np.float64)
    if not np.all(np.isfinite(area)) or np.any(area <= 0.0):
        errors.append("province_area_km2: 면적이 숫자가 아니거나 0 이하입니다")
    if not np.all(np.isfinite(ll)) or np.any(np.abs(ll[:, 0]) > 90.0) or np.any(np.abs(ll[:, 1]) > 180.0):
        errors.append("province_latlon: 위경도가 숫자가 아니거나 범위를 벗어났습니다")
    reg = state.province_region_id.astype(np.int64)
    if np.any((reg < -1) | (reg >= n_r)):
        errors.append("province_region_id: 없는 지역을 가리킵니다")
        return errors
    owned = reg >= 0
    if np.any(owned & (kind == KIND_CODE[KIND_LAKE])):
        errors.append("province_region_id: 호수가 지역에 속해 있습니다")
    if owned.any() and state.region_node_type.shape[0] == n_r:
        sea_node = state.region_node_type[reg[owned]] == NODE_TYPE_SEA_NODE
        if np.any(sea_node != (kind[owned] == KIND_CODE[KIND_SEA])):
            errors.append("province_region_id: 육지/바다 프로빈스와 지역 종류가 맞지 않습니다")
    if errors:
        return errors
    errors.extend(anchor_errors(state))
    if not state.geo_static_hash:
        errors.append("지도 지문(geo_static_hash)이 없습니다")
    elif static_geo_hash(state) != state.geo_static_hash:
        errors.append("지도 자료가 지문과 다릅니다(손상되었거나 다른 지도의 자료입니다)")
    return errors


def anchor_errors(state: SimState) -> list[str]:
    """M42-005: an anchor names a land province of the map that belongs to the anchored row's region."""
    errors: list[str] = []
    kinds = set(ANCHOR_KIND_CODES.values())
    n_p = int(state.province_uid.shape[0])
    for label, uid_arr, kind_arr, reg_arr in (
        ("건물", state.bldg_anchor_uid, state.bldg_anchor_kind, state.bldg_region_id),
        ("인구", state.pop_anchor_uid, state.pop_anchor_kind, state.pop_region_id),
    ):
        if uid_arr.shape[0] != reg_arr.shape[0] or kind_arr.shape[0] != reg_arr.shape[0]:
            continue  # sizes are reported by the save checker
        if kind_arr.size and not set(np.unique(kind_arr).tolist()) <= kinds:
            errors.append(f"{label} 앵커: 없는 앵커 종류가 있습니다")
        has = uid_arr >= 0
        if np.any((kind_arr != 0) != has):
            errors.append(f"{label} 앵커: 번호와 종류가 맞지 않습니다(번호 없이 종류만 있거나 반대)")
        if not has.any():
            continue
        if n_p == 0:
            errors.append(f"{label} 앵커: 지도가 없는데 앵커가 있습니다")
            continue
        u = uid_arr[has]
        pos = np.searchsorted(state.province_uid, u)
        ok = (pos < n_p) & (state.province_uid[np.minimum(pos, n_p - 1)] == u)
        if not ok.all():
            errors.append(f"{label} 앵커: 없는 프로빈스 {int(u[~ok][0])}")
            continue
        if np.any(state.province_region_id[pos] != reg_arr[has]):
            errors.append(f"{label} 앵커: 프로빈스가 그 행의 지역에 속하지 않습니다")
    return errors


# ---------------------------------------------------------------- split states

# How each region_* row of a new split region is filled. Every region-group array must be listed in
# exactly one set (tests/test_m4_1_geography.py checks this, so a new array forces a decision).
REGION_COPY = frozenset({
    "region_layer", "region_node_type", "region_owner_country_id", "region_market_id",
    "region_gravity_g", "region_has_atmosphere", "region_radiation", "region_solar_flux",
    "region_turmoil", "region_market_access", "region_edu_inst_lvl", "region_uni_levels",
    "region_explored", "region_visual_xy", "region_orbit_radius", "region_orbit_angle_deg",
    "region_angular_speed_deg", "region_independence_will", "region_independence_cap",
    "region_independence_quadrant", "region_identity_c", "region_local_defense",
    "region_self_sufficiency_ema", "region_power_override",
})
REGION_ZERO = frozenset({
    "region_base_power_load", "region_base_heat_load", "region_emergency_power_reserve",
    "region_max_battery_cap", "region_prev_residual_power", "region_local_goods",
    "region_weekly_deaths", "region_crisis_weeks", "region_crisis_stage", "region_prod_buf",
    "region_cons_buf", "region_lost_buf", "region_reorder_req", "escrow_settled_count_by_region",
})
REGION_SHARE = frozenset({"region_stockpile", "region_stockpile_max"})  # moved by area share
REGION_SPECIAL = frozenset({"region_id", "region_uid", "region_latitude"})

POP_COPY = frozenset({
    "pop_region_id", "pop_profession", "pop_culture", "pop_religion", "pop_generation",
    "pop_anchor_uid", "pop_anchor_kind",  # share-split rows come from unanchored cohorts only (-1 / none)
    "pop_residency_years", "pop_wealth", "pop_sol", "pop_literacy", "pop_radical_ratio",
    "pop_loyalist_ratio", "pop_basket_fulfillment",
})
POP_ZERO = frozenset({"pop_weekly_deaths", "pop_weekly_births"})
POP_SHARE = frozenset({"pop_cash", "pop_basket_target_cost", "pop_basket_spent", "pop_order_good_qty", "pop_alloc_good_qty"})
POP_SPECIAL = frozenset({"pop_id", "pop_uid", "pop_size"})


def region_group_fields() -> list[str]:
    return [
        f.name for f in fields(SimState)
        if (f.name.startswith("region_") or f.name == "escrow_settled_count_by_region")
        and isinstance(getattr(SimState(), f.name), np.ndarray)
    ]


def pop_group_fields() -> list[str]:
    return [f.name for f in fields(SimState) if f.name.startswith("pop_") and isinstance(getattr(SimState(), f.name), np.ndarray)]


def _append_rows(arr: np.ndarray, rows: np.ndarray) -> np.ndarray:
    out = np.empty((arr.shape[0] + rows.shape[0], *arr.shape[1:]), dtype=arr.dtype)
    out[: arr.shape[0]] = arr
    out[arr.shape[0]:] = rows
    return out


def split_region(
    state: SimState,
    region_idx: int,
    province_uids: list[int] | tuple[int, ...],
    *,
    links: Sequence[tuple[int, int, float, int]] | None = None,
    new_name: str | None = None,
) -> int:
    """Move the given provinces of a region into a new RegionNode and return its index.

    Conserves exactly: population, pop cash, stockpiles. Provinces must currently belong to the region
    and must not be all of them. The new region keeps owner, market and character of the parent.

    Connections (M4-1-REGION-EDIT-01, RE-A):
    - ``links=None`` (release path, unchanged): one LAND_RAIL edge parent -> new region.
    - ``links=[(other_region_idx, route_type, capacity_max, transit_weeks), ...]`` (player split): exactly
      these edges and no others. The caller derived them from real map adjacency. Each edge runs from the
      region with the lower internal code to the higher one (the rule of game.geo.transport).
    ``new_name`` overrides the derived "<parent> (분할)" display name of the new region.

    Atomic: every check that can refuse runs before the first change (a refused split changes nothing and
    consumes no uid).
    """
    n_r = int(state.region_id.shape[0])
    if int(state.province_uid.shape[0]) == 0:
        raise GeographyError("this scenario has no map provinces")
    if not 0 <= region_idx < n_r:
        raise GeographyError(f"no region {region_idx}")
    uids = sorted({int(u) for u in province_uids})
    pos = np.searchsorted(state.province_uid, uids)
    if not uids or np.any(pos >= state.province_uid.shape[0]) or np.any(state.province_uid[np.minimum(pos, state.province_uid.shape[0] - 1)] != uids):
        raise GeographyError("unknown province uid in split request")
    if np.any(state.province_region_id[pos] != region_idx):
        raise GeographyError(f"every province must belong to region {region_idx}")
    owned = np.flatnonzero(state.province_region_id == region_idx)
    if pos.size >= owned.size:
        raise GeographyError("a split must leave at least one province in the original region")

    area_all = float(state.province_area_km2[owned].sum())
    area_new = float(state.province_area_km2[pos].sum())
    share = (area_new / area_all) if area_all > 0.0 else (pos.size / owned.size)

    # --- every refusal comes before the first change (atomic)
    known = REGION_COPY | REGION_ZERO | REGION_SHARE | REGION_SPECIAL
    rfields = region_group_fields()
    unknown = sorted(set(rfields) - known)
    if unknown:
        raise GeographyError(f"split_region does not know how to split {unknown}")
    pknown = POP_COPY | POP_ZERO | POP_SHARE | POP_SPECIAL
    pfields = pop_group_fields()
    punknown = sorted(set(pfields) - pknown)
    if punknown:
        raise GeographyError(f"split_region does not know how to split {punknown}")
    link_rows: list[tuple[int, int, float, int]] = []
    if links is not None:
        for other, rtype, cap, weeks in links:
            if not (0 <= int(other) < n_r):
                raise GeographyError(f"link to unknown region {other}")
            if not (np.isfinite(cap) and float(cap) >= 0.0):
                raise GeographyError("link capacity must be finite and >= 0")
            link_rows.append((int(other), int(rtype), float(cap), max(1, int(weeks))))
        if len({o for o, _, _, _ in link_rows}) != len(link_rows):
            raise GeographyError("duplicate link target")
    if new_name is not None and not str(new_name):
        raise GeographyError("empty region name")

    # --- region row
    new_r = n_r
    for name in rfields:
        arr = getattr(state, name)
        row = arr[region_idx: region_idx + 1].copy()
        if name in REGION_ZERO:
            row[...] = 0
        elif name in REGION_SHARE:
            moved = arr[region_idx] * share
            arr[region_idx] = arr[region_idx] - moved
            row[0] = moved
        elif name == "region_id":
            row[0] = new_r
        elif name == "region_uid":
            row[0] = next_free_uid(state)
        elif name == "region_latitude":
            w = state.province_area_km2[pos]
            lat_deg = float(np.average(state.province_latlon[pos, 0], weights=w)) if float(w.sum()) > 0 else float(state.province_latlon[pos, 0].mean())
            row[0] = np.deg2rad(lat_deg)
        setattr(state, name, _append_rows(arr, row))
    state.next_region_uid = int(state.region_uid[new_r]) + 1

    parent_code = state.region_idx_to_code[region_idx] if region_idx < len(state.region_idx_to_code) else f"R{region_idx}"
    code = f"{parent_code}~{int(state.region_uid[new_r])}"
    state.region_idx_to_code.append(code)
    state.region_code_to_idx[code] = new_r
    pname = state.region_display_names[region_idx] if region_idx < len(state.region_display_names) else parent_code
    state.region_display_names.append(str(new_name) if new_name is not None else f"{pname} (분할)")
    pparent = state.region_parent_code[region_idx] if region_idx < len(state.region_parent_code) else ""
    state.region_parent_code.append(pparent)

    # --- buildings and pop cohorts with an anchor in a moved province move whole (M42-005)
    moved_uids = np.asarray(uids, dtype=np.int64)
    parent_uid = int(state.region_uid[region_idx])
    new_uid = int(state.region_uid[new_r])
    b_in = np.flatnonzero(state.bldg_region_id == region_idx)
    b_move = b_in[np.isin(state.bldg_anchor_uid[b_in], moved_uids)]
    b_fallback = b_in[state.bldg_anchor_uid[b_in] < 0]
    for b in b_move.tolist():
        state.bldg_region_id[b] = new_r
        for key, idx in list(state.bldg_code_to_idx.items()):
            if idx == b and key[0] == region_idx:
                del state.bldg_code_to_idx[key]
                state.bldg_code_to_idx[(new_r, key[1])] = b
    p_in = np.flatnonzero(state.pop_region_id == region_idx)
    p_move = p_in[np.isin(state.pop_anchor_uid[p_in], moved_uids)]
    state.pop_region_id[p_move] = new_r
    for p in p_move.tolist():  # B2 movement ledger: the whole cohort changes region, head count unchanged
        _moves.record(state, _moves.REGION_MOVE, p, p, int(state.pop_size[p]), src_region=region_idx)

    # --- law overrides of the parent apply to the split-off part too (M42-004)
    inherit = np.flatnonzero(state.lawovr_region_uid == parent_uid)
    if inherit.size:
        for name in ("lawovr_region_uid", "lawovr_slot", "lawovr_value", "lawovr_authority", "lawovr_basis",
                     "lawovr_since_week", "lawovr_until_week"):
            arr = getattr(state, name)
            rows = arr[inherit].copy()
            if name == "lawovr_region_uid":
                rows[...] = new_uid
            setattr(state, name, _append_rows(arr, rows))

    # --- people without an anchor: area share (the recorded fallback)
    movers = [int(p) for p in np.flatnonzero(state.pop_region_id == region_idx)
              if int(state.pop_size[p]) > 0 and int(state.pop_anchor_uid[p]) < 0]
    n_fallback_pops = len(movers)
    take = {p: int(int(state.pop_size[p]) * share) for p in movers}
    movers = [p for p in movers if take[p] > 0]
    if movers:
        src = np.asarray(movers, dtype=np.int64)
        frac = np.asarray([take[p] / int(state.pop_size[p]) for p in movers], dtype=np.float64)
        n_p = int(state.pop_id.shape[0])
        next_id = int(state.pop_id.max()) + 1 if n_p else 0
        for name in pfields:
            arr = getattr(state, name)
            rows = arr[src].copy()
            if name in POP_ZERO:
                rows[...] = 0
            elif name in POP_SHARE:
                f = frac.reshape((-1,) + (1,) * (arr.ndim - 1))
                moved = arr[src] * f
                arr[src] = arr[src] - moved
                rows = moved.astype(arr.dtype)
            elif name == "pop_region_id":
                rows[...] = new_r
            elif name == "pop_id":
                rows = np.arange(next_id, next_id + len(movers), dtype=arr.dtype)
            elif name == "pop_uid":
                first = next_after(arr, int(state.next_pop_uid))
                rows = np.arange(first, first + len(movers), dtype=arr.dtype)
                state.next_pop_uid = first + len(movers)
            elif name == "pop_size":
                rows = np.asarray([take[p] for p in movers], dtype=arr.dtype)
                arr[src] = arr[src] - rows
            setattr(state, name, _append_rows(arr, rows))
        for i, src_p in enumerate(movers):
            _moves.record(state, _moves.REGION_SPLIT, src_p, n_p + i, take[src_p])

    # --- provinces and the link to the parent
    state.province_region_id[pos] = new_r
    state.geo_split_log.append({
        "week": int(state.current_week), "parent_uid": parent_uid, "new_uid": new_uid, "provinces": len(uids),
        "area_share": round(float(share), 6),
        "buildings_moved_by_anchor": int(b_move.size), "buildings_kept_by_fallback": int(b_fallback.size),
        "pops_moved_by_anchor": int(p_move.size), "pops_split_by_area_fallback": n_fallback_pops,
        "law_overrides_inherited": int(inherit.size),
    })
    if links is None:
        graph.add_edge(
            state, region_idx, new_r, ROUTE_TYPE_LAND_RAIL,
            delta_v=SPLIT_LINK_DELTA_V, capacity_max=SPLIT_LINK_CAPACITY,
        )
    else:
        for other, rtype, cap, weeks in sorted(link_rows):
            a, b = (other, new_r) if state.region_idx_to_code[other] < code else (new_r, other)
            graph.add_edge(state, a, b, rtype, delta_v=0.0, capacity_max=cap, transit_weeks=weeks)
    return new_r


def plan_province_release(
    state: SimState, country_id: int, province_uids: tuple[int, ...], whole_regions: set[int] | frozenset[int] = frozenset()
) -> tuple[list[int], list[tuple[int, list[int]]]]:
    """Work out a province-level release without changing anything.

    Returns (regions released whole, [(region, province uids split off and released)]). Provinces inside a
    region that is already in ``whole_regions`` are covered by that region and need no split. Every
    province must belong to a region owned by ``country_id``; otherwise GeographyError is raised and the
    state is untouched (A01: a refused release must not leave a split behind).
    """
    uids = sorted({int(u) for u in province_uids})
    pos = np.searchsorted(state.province_uid, uids)
    n_p = int(state.province_uid.shape[0])
    if not uids or n_p == 0 or np.any(pos >= n_p) or np.any(state.province_uid[np.minimum(pos, n_p - 1)] != uids):
        raise GeographyError("unknown province uid in release request")
    by_region: dict[int, list[int]] = {}
    for u, p in zip(uids, pos.tolist(), strict=True):
        r = int(state.province_region_id[p])
        if r < 0 or int(state.region_owner_country_id[r]) != country_id:
            raise GeographyError(f"province {u} is not part of a region owned by country {country_id}")
        by_region.setdefault(r, []).append(u)
    whole: list[int] = []
    splits: list[tuple[int, list[int]]] = []
    for r in sorted(by_region):
        if r in whole_regions:
            continue
        owned = int(np.count_nonzero(state.province_region_id == r))
        if len(by_region[r]) == owned:
            whole.append(r)
        else:
            splits.append((r, by_region[r]))
    return whole, splits


def regions_for_province_release(state: SimState, country_id: int, province_uids: tuple[int, ...]) -> list[int]:
    """Regions to release for a province-level release: whole regions as they are, parts split off.

    Validates everything first (plan_province_release), then splits. Regions are processed in index
    order so the result is deterministic.
    """
    whole, splits = plan_province_release(state, country_id, province_uids)
    return sorted(whole + [split_region(state, r, u) for r, u in splits])


__all__ = [
    "GeographyError",
    "KIND_LAND",
    "bind_scenario_geography",
    "derive_region_uids",
    "freeze_static_geography",
    "geography_errors",
    "plan_province_release",
    "static_geo_hash",
    "region_group_fields",
    "regions_for_province_release",
    "split_region",
]
