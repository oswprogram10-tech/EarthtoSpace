"""Fast binary save/load persistence using msgpack + zstandard with exact SoA fidelity.

Loading never touches the running game (D02): the file is decoded into a new SimState, checked
(format version, required fields, array dtypes and sizes, ID references), wrapped in a new
SimulationCore and test-run on a copy. Only when every check passes does the caller swap cores.
Any failure raises SaveLoadError with a reason the player can read.
"""

from __future__ import annotations

import copy
from dataclasses import fields
from pathlib import Path
from typing import Any

import msgpack
import numpy as np
import zstandard as zstd

from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_EMPTY,
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    GOOD_COUNT,
    MAX_ROUTE_HOPS,
)
from game.core.engine import SimulationCore
from game.core.state import SimState

# Version 0 = saves written before the version key existed (same layout). Bump when the layout changes.
# 2 = M4-1 geography fields (region_uid, province_*); version 0/1 saves get region_uid derived on load.
# 3 = A03: geo_static_hash (fingerprint of the map tables); version 2 saves get it computed on load,
#     after every structural geography check has passed.
# 4 = M4-2 v4.2 politics: country_laws (C,6)->(C,40), IG clout/approval (C,7)->(C,18), institution levels (C,6),
#     sparse RegionLawOverride rows. Older saves are widened on load (new law categories unset, legacy
#     composites such as UBI mirrored into their v4.2 categories, new groups and institutions zero).
SAVE_FORMAT_VERSION = 6  # 6: B2 pop model version and permanent country / pop / building UIDs
_VERSION_KEY = "__save_format__"
# Design 11.8.5: the save format and the politics model version are independent numbers. The politics
# model (game.politics.ideology_registry.POLITICS_MODEL_VERSION) is written beside the format; a save
# from a newer politics model is refused, an older or absent one is the legacy model (0).
_POLITICS_KEY = "__politics_model_version__"
# From format 6 on a save must carry these; a missing one means a damaged file, not an old one.
B2_FIELDS_V6: tuple[str, ...] = (
    "pop_model_version", "country_uid", "pop_uid", "bldg_uid", "next_country_uid", "next_pop_uid", "next_bldg_uid",
)

# From format 2 on a save must carry every geography field (possibly empty for a map-less scenario);
# a missing one means a damaged file, not an old one.
GEO_FIELDS_V2: tuple[str, ...] = (
    "region_uid", "province_uid", "province_region_id", "province_state_idx", "province_kind",
    "province_area_km2", "province_latlon", "next_region_uid", "geo_map_id", "state_codes",
)

# A save must carry these; everything else may fall back to defaults (fields added after the save was
# written), and array sizes are then checked against these group keys.
REQUIRED_FIELDS: tuple[str, ...] = (
    "current_week",
    "seed",
    "rng_state",
    "era",
    "country_id",
    "region_id",
    "market_id",
    "bldg_id",
    "pop_id",
)

# Array prefix -> field whose length every array of that group must share on axis 0.
_GROUP_KEY: dict[str, str] = {
    "country": "country_id",
    "corp": "corp_id",
    "market": "market_id",
    "region": "region_id",
    "bldg": "bldg_id",
    "pop": "pop_id",
    "edge": "edge_id",
    "route": "route_id",
    "escrow": "escrow_cargo_id",
    "province": "province_uid",
    "lawovr": "lawovr_region_uid",
}
# Arrays whose axis 0 belongs to another group than their prefix says.
_GROUP_OVERRIDE: dict[str, str] = {"escrow_settled_count_by_region": "region"}


class SaveLoadError(Exception):
    """A save file that cannot be loaded; str(exc) is a Korean reason for the player."""


def _encode_state(state: SimState) -> dict[str, Any]:
    from game.politics.ideology_registry import POLITICS_MODEL_VERSION

    payload: dict[str, Any] = {_VERSION_KEY: SAVE_FORMAT_VERSION, _POLITICS_KEY: int(POLITICS_MODEL_VERSION)}
    for f in fields(SimState):
        val = getattr(state, f.name)
        if f.name == "pol21":
            if val:  # M4-2.1B/C runtime block; OFF writes nothing (OFF saves stay byte-identical)
                from game.politics.pol21 import encode as _pol21_encode

                payload[f.name] = _pol21_encode(state)
            continue
        if f.name == "m43_farm":
            if val:  # M4-3C farm pilot block; OFF writes nothing (OFF saves stay byte-identical)
                from game.economy.farm_pilot import encode as _farm_encode

                payload[f.name] = _farm_encode(state)
            continue
        if f.name == "m44_treaty":
            if val:  # M4-4A treaty pilot block; OFF writes nothing (OFF saves stay byte-identical)
                from game.diplomacy.treaties import encode as _treaty_encode

                payload[f.name] = _treaty_encode(state)
            continue
        if f.name == "m45_relief":
            if val:  # M4-5 relief pilot block; OFF writes nothing (OFF saves stay byte-identical)
                from game.economy.relief_pilot import encode as _relief_encode

                payload[f.name] = _relief_encode(state)
            continue
        if f.name == "m5a_journal":
            if val:  # M5-A civilian journal block; OFF writes nothing (OFF saves stay byte-identical)
                from game.history.civil_journal import encode as _journal_encode

                payload[f.name] = _journal_encode(state)
            continue
        if f.name == "m5b_settlement":
            if val:  # M5-B settlement test block; OFF writes nothing (OFF saves stay byte-identical)
                from game.space.settlement import encode as _settle_encode

                payload[f.name] = _settle_encode(state)
            continue
        if f.name == "m5b_power":
            if val:  # M5-B power rules block; OFF writes nothing (OFF saves stay byte-identical)
                from game.economy.power_rules import encode as _power_encode

                payload[f.name] = _power_encode(state)
            continue
        if f.name == "m5b_staffing_cash":
            if val:  # M5-B staffing/cash comparison block; OFF writes nothing (OFF saves stay byte-identical)
                from game.economy.staffing_cash import encode as _sc_encode

                payload[f.name] = _sc_encode(state)
            continue
        if f.name == "m5c_delivery":
            if val:  # M5-C delivery settlement block; OFF writes nothing (OFF saves stay byte-identical)
                from game.economy.delivery_settlement import encode as _delivery_encode

                payload[f.name] = _delivery_encode(state)
            continue
        if f.name == "m46_resources":
            if val:  # M4-6 resource discovery block; OFF writes nothing (OFF saves stay byte-identical)
                from game.history.resource_discovery import encode as _resource_encode

                payload[f.name] = _resource_encode(state)
            continue
        if isinstance(val, np.ndarray):
            payload[f.name] = {
                "__ndarray__": True,
                "dtype": str(val.dtype),
                "shape": list(val.shape),
                "data": val.tobytes(),
            }
        elif isinstance(val, dict):
            # bldg_code_to_idx uses tuple(int, str) keys which are serialized as [int, str] pairs
            if f.name == "bldg_code_to_idx":
                payload[f.name] = {"__bldg_map__": [[int(k[0]), str(k[1]), int(v)] for k, v in val.items()]}
            else:
                payload[f.name] = val
        else:
            payload[f.name] = val
    return payload


def _decode_state(payload: dict[str, Any]) -> SimState:
    version = int(payload.get(_VERSION_KEY, 0))
    if version >= 6:
        missing6 = [k for k in B2_FIELDS_V6 if k not in payload]
        if missing6:
            raise SaveLoadError(f"형식 {version} 저장 파일에 인구 모델·영구 UID 항목이 없습니다(손상): " + ", ".join(missing6))
    if version >= 2:
        missing = [k for k in GEO_FIELDS_V2 if k not in payload]
        if version >= 3 and "geo_static_hash" not in payload:
            missing.append("geo_static_hash")
        if missing:
            raise SaveLoadError(f"형식 {version} 저장 파일에 지리 항목이 없습니다(손상): " + ", ".join(missing))
    else:
        present = [k for k in ("province_uid", "geo_map_id") if payload.get(k) not in (None, "")]
        prov = payload.get("province_uid")
        if isinstance(prov, dict) and prov.get("shape", [0])[0] == 0:
            present = [k for k in present if k != "province_uid"]
        if present:
            raise SaveLoadError(f"형식 {version} 저장 파일에 있을 수 없는 지리 항목이 있습니다(손상): " + ", ".join(present))
    kwargs: dict[str, Any] = {}
    for f in fields(SimState):
        if f.name not in payload or f.name in ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal",
                                                  "m5b_settlement", "m5b_power", "m5b_staffing_cash", "m5c_delivery",
                                                  "m46_resources"):
            continue
        raw = payload[f.name]
        try:
            if isinstance(raw, dict) and raw.get("__ndarray__"):
                arr = np.frombuffer(raw["data"], dtype=np.dtype(raw["dtype"])).reshape(tuple(raw["shape"])).copy()
                kwargs[f.name] = arr
            elif isinstance(raw, dict) and "__bldg_map__" in raw:
                kwargs[f.name] = {(int(r), str(k)): int(v) for r, k, v in raw["__bldg_map__"]}
            else:
                kwargs[f.name] = raw
        except Exception as exc:  # wrong byte count, bad dtype string, malformed map
            raise SaveLoadError(f"'{f.name}' 데이터가 손상되었습니다 ({exc})") from exc
    if version < 4:
        _widen_politics(kwargs)
    if version < 5:
        _add_anchors(kwargs)
    state = SimState(**kwargs)
    if "region_uid" not in payload:
        # Saves written before M4-1: same uids a fresh load of the scenario would give (codes are permanent).
        from game.geo.regions import derive_region_uids

        n_r = int(state.region_id.shape[0])
        codes = state.region_idx_to_code if len(state.region_idx_to_code) == n_r else [f"R{i}" for i in range(n_r)]
        state.region_uid = derive_region_uids(list(codes))
        state.next_region_uid = int(state.region_uid.max()) + 1 if n_r else 1
    if "country_uid" not in payload or "pop_uid" not in payload or "bldg_uid" not in payload:
        _add_uids(state, payload)
    if payload.get("pol21"):
        from game.politics.pol21 import Pol21Error, decode as _pol21_decode

        try:
            state.pol21 = _pol21_decode(payload["pol21"], state)
        except (Pol21Error, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"정치 런타임(2.1B/C) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m43_farm"):
        from game.economy.farm_pilot import FarmPilotError, decode as _farm_decode

        try:
            state.m43_farm = _farm_decode(payload["m43_farm"], state)
        except (FarmPilotError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"농업 시험판(M4-3C) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m44_treaty"):
        from game.diplomacy.treaties import TreatyPilotError, decode as _treaty_decode

        try:
            state.m44_treaty = _treaty_decode(payload["m44_treaty"], state)
        except (TreatyPilotError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"조약 시험판(M4-4A) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m45_relief"):
        from game.economy.relief_pilot import ReliefPilotError, decode as _relief_decode

        try:
            state.m45_relief = _relief_decode(payload["m45_relief"], state)
        except (ReliefPilotError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"구호 조달 시험판(M4-5) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m5a_journal"):
        from game.history.civil_journal import JournalPilotError, decode as _journal_decode

        try:
            state.m5a_journal = _journal_decode(payload["m5a_journal"], state)
        except (JournalPilotError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"역사 저널 시험판(M5-A) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m5b_settlement"):
        from game.space.settlement import SettlementError, block_name as _settle_name, decode as _settle_decode

        try:
            state.m5b_settlement = _settle_decode(payload["m5b_settlement"], state)
        except (SettlementError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"{_settle_name(payload['m5b_settlement'])}(M5-B) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m5b_power"):
        from game.economy.power_rules import PowerRulesError, decode as _power_decode

        try:
            state.m5b_power = _power_decode(payload["m5b_power"], state)
        except (PowerRulesError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"[잘못된 저장] 전력 규칙 시험(M5-B) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m5b_staffing_cash"):
        from game.economy.staffing_cash import NAME as _SC_NAME, StaffingCashError, decode as _sc_decode

        try:
            state.m5b_staffing_cash = _sc_decode(payload["m5b_staffing_cash"], state)
        except (StaffingCashError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"[잘못된 저장] {_SC_NAME} 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m5c_delivery"):
        from game.economy.delivery_settlement import DeliveryError, decode as _delivery_decode

        try:
            state.m5c_delivery = _delivery_decode(payload["m5c_delivery"], state)
        except (DeliveryError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise SaveLoadError(f"[잘못된 저장] 생명유지 실인도 정산 시험(M5-C) 저장 블록이 손상되었습니다 ({exc})") from exc
    if payload.get("m46_resources"):
        from game.history.resource_discovery import ResourcePilotError, decode as _resource_decode

        try:
            state.m46_resources = _resource_decode(payload["m46_resources"], state)
        except (ResourcePilotError, KeyError, TypeError, ValueError) as exc:
            raise SaveLoadError(f"자원 발견 시험판(M4-6) 저장 블록이 손상되었습니다 ({exc})") from exc
    if version == 2 and state.province_uid.shape[0] > 0 and state.province_kind.shape[0] == state.province_uid.shape[0]:
        # Format 2 had no fingerprint: compute it from the arrays; geography_errors still checks them.
        from game.geo.regions import STATIC_GEO_FIELDS, static_geo_hash

        if all(getattr(state, n).shape[0] == state.province_uid.shape[0] for n in STATIC_GEO_FIELDS):
            state.geo_static_hash = static_geo_hash(state)
    return state


def _widen_politics(kwargs: dict[str, Any]) -> None:
    """Format 0-3 -> 4: grow the law and interest-group tables to the v4.2 sizes (design 8.3.10)."""
    from game.core.constants import IG_COUNT, INSTITUTION_COUNT, LAW_CATEGORY_COUNT
    from game.politics.registry import widen_columns, widen_country_laws

    laws = kwargs.get("country_laws")
    if isinstance(laws, np.ndarray) and laws.ndim == 2 and laws.shape[1] < LAW_CATEGORY_COUNT:
        kwargs["country_laws"] = widen_country_laws(laws)
    for name in ("country_ig_clout", "country_ig_approval"):
        arr = kwargs.get(name)
        if isinstance(arr, np.ndarray) and arr.ndim == 2 and arr.shape[1] < IG_COUNT:
            kwargs[name] = widen_columns(arr, IG_COUNT)
    ids = kwargs.get("country_id")
    if "country_institution_levels" not in kwargs and isinstance(ids, np.ndarray):
        kwargs["country_institution_levels"] = np.zeros((ids.shape[0], INSTITUTION_COUNT), dtype=np.int8)


def _add_uids(state: SimState, payload: dict) -> None:
    """Saves written before B2 Phase 3: permanent UIDs as a fresh load would derive them (country codes
    through data/country_uids.json, pop/building ids when unique and positive, else row + 1)."""
    from game.core.uids import country_uids, next_after, uids_from_ids

    if "country_uid" not in payload:
        n_c = int(state.country_id.shape[0])
        codes = list(state.country_idx_to_code) if len(state.country_idx_to_code) == n_c else [f"C{i}" for i in range(n_c)]
        state.country_uid, _w = country_uids(codes)
        state.next_country_uid = next_after(state.country_uid)
    if "pop_uid" not in payload:
        state.pop_uid = uids_from_ids(state.pop_id.tolist())
        state.next_pop_uid = next_after(state.pop_uid)
    if "bldg_uid" not in payload:
        state.bldg_uid = uids_from_ids(state.bldg_id.tolist())
        state.next_bldg_uid = next_after(state.bldg_uid)


def _add_anchors(kwargs: dict[str, Any]) -> None:
    """Format 0-4 -> 5: no building or pop had an anchor (every split used the fallback)."""
    for group, key in (("bldg", "bldg_id"), ("pop", "pop_id")):
        ids = kwargs.get(key)
        if isinstance(ids, np.ndarray) and f"{group}_anchor_uid" not in kwargs:
            kwargs[f"{group}_anchor_uid"] = np.full(ids.shape[0], -1, dtype=np.int64)
            kwargs[f"{group}_anchor_kind"] = np.zeros(ids.shape[0], dtype=np.int8)


def _check_payload(payload: Any) -> None:
    if not isinstance(payload, dict) or not payload:
        raise SaveLoadError("저장 데이터가 비어 있거나 형식이 맞지 않습니다")
    version = payload.get(_VERSION_KEY, 0)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise SaveLoadError(f"저장 형식 버전을 읽을 수 없습니다 ({version!r})")
    if version > SAVE_FORMAT_VERSION:
        raise SaveLoadError(
            f"더 새로운 게임 버전의 저장 파일입니다 (파일 형식 {version}, 지원 형식 {SAVE_FORMAT_VERSION} 이하)"
        )
    missing = [name for name in REQUIRED_FIELDS if name not in payload]
    if missing:
        raise SaveLoadError("필수 항목이 없습니다: " + ", ".join(missing))
    from game.politics.ideology_registry import POLITICS_MODEL_VERSION

    pmv = payload.get(_POLITICS_KEY, 0)
    if not isinstance(pmv, int) or isinstance(pmv, bool) or pmv < 0:
        raise SaveLoadError(f"정치 모델 버전을 읽을 수 없습니다 ({pmv!r})")
    if pmv > POLITICS_MODEL_VERSION:
        raise SaveLoadError(f"더 새로운 정치 모델의 저장 파일입니다 (정치 모델 {pmv}, 지원 {POLITICS_MODEL_VERSION} 이하)")


def escrow_errors(state: SimState, n_r: int, n_e: int) -> list[str]:
    """F-03: cargo in transit must point at real regions, edges, a good and payer/payee, with sane amounts.

    The old check used ``escrow_status != 0``, but IN_TRANSIT is 0 (EMPTY is -1), so it skipped exactly the
    cargo in transit. Settled rows (DELIVERED / LOST) are history and are only checked for their status.
    """
    from game.core.owners import entity_ref_error

    errors: list[str] = []
    st = state.escrow_status
    known = (st == ESCROW_EMPTY) | (st == ESCROW_IN_TRANSIT) | (st == ESCROW_DELIVERED) | (st == ESCROW_LOST)
    for i in np.nonzero(~known)[0][:5]:
        errors.append(f"화물 칸 {int(i)}: 상태 값 {int(st[i])}을 알 수 없습니다")
    for i in np.nonzero(st == ESCROW_IN_TRANSIT)[0]:
        i = int(i)
        bad: list[str] = []
        for name, arr in (("출발 지역", state.escrow_origin_region), ("도착 지역", state.escrow_dest_region)):
            if not 0 <= int(arr[i]) < n_r:
                bad.append(f"{name} {int(arr[i])}")
        if not 0 <= int(state.escrow_good_id[i]) < GOOD_COUNT:
            bad.append(f"재화 {int(state.escrow_good_id[i])}")
        qty, money = float(state.escrow_qty[i]), float(state.escrow_amount_money[i])
        if not (np.isfinite(qty) and qty >= 0.0):
            bad.append(f"수량 {qty}")
        if not (np.isfinite(money) and money >= 0.0):
            bad.append(f"대금 {money}")
        for name, eid in (("구매자", state.escrow_buyer_entity_id[i]), ("판매자", state.escrow_seller_entity_id[i])):
            why = entity_ref_error(state, int(eid))
            if why:
                bad.append(f"{name} {why}")
        plen, hop = int(state.escrow_path_len[i]), int(state.escrow_current_hop[i])
        if not 1 <= plen <= MAX_ROUTE_HOPS:
            bad.append(f"경로 길이 {plen}")
        elif not 0 <= hop < plen:
            bad.append(f"현재 구간 {hop}(경로 길이 {plen})")
        else:
            path = state.escrow_path_edges[i, :plen]
            if (path < 0).any() or (path >= n_e).any():
                bad.append(f"경로 연결 {path.tolist()}")
            elif not bad:
                bad.extend(_cargo_path_errors(state, i, path.tolist(), hop))
        if not -1 <= int(state.escrow_edge_id[i]) < n_e:
            bad.append(f"현재 연결 {int(state.escrow_edge_id[i])}")
        if int(state.escrow_waiting_window[i]) not in (0, 1):
            bad.append(f"대기 표시 {int(state.escrow_waiting_window[i])}")
        cid = int(state.escrow_cargo_id[i])
        if not 0 < cid < int(state.escrow_next_cargo_id):
            bad.append(f"화물 번호 {cid}(다음 번호 {int(state.escrow_next_cargo_id)})")
        if bad:
            errors.append(f"운송 중 화물 칸 {i}: " + ", ".join(bad))
    # B2-FIX-03 B202-02: a cargo id names one shipment in transit. Two in-transit rows with the same id would
    # be one shipment counted twice (or two shipments one settlement could confuse); the save is refused as a
    # whole, never renumbered or deduplicated.
    live = np.nonzero(st == ESCROW_IN_TRANSIT)[0]
    ids, first, counts = np.unique(state.escrow_cargo_id[live], return_index=True, return_counts=True)
    for cid, cnt in zip(ids[counts > 1].tolist(), counts[counts > 1].tolist()):
        rows = live[state.escrow_cargo_id[live] == cid].tolist()
        errors.append(f"운송 중 화물 번호 {int(cid)}가 {int(cnt)}칸에서 겹칩니다 (칸 {rows[:5]})")
    return errors


def _cargo_path_errors(state: SimState, i: int, path: list[int], hop: int) -> list[str]:
    """B2-FIX-02 N02: an in-transit path must be a walk over the route graph from the cargo's origin to its
    destination. Edges are undirected (the path finder walks both ways), so each edge must touch the region
    the walk has reached and leads to its other end; the current edge must be the current hop's edge.
    Edge ids inside the valid range that do not connect are refused, not only ids outside it."""
    out: list[str] = []
    node = int(state.escrow_origin_region[i])
    for k, e in enumerate(path):
        a, b = int(state.edge_from_region[e]), int(state.edge_to_region[e])
        if node == a:
            node = b
        elif node == b:
            node = a
        else:
            out.append(f"경로 {k}번째 연결 {e}({a}-{b})이 지역 {node}에 닿지 않습니다")
            return out
    if node != int(state.escrow_dest_region[i]):
        out.append(f"경로가 도착 지역 {int(state.escrow_dest_region[i])}이 아닌 {node}에서 끝납니다")
    if len(set(path)) != len(path):
        out.append(f"경로에 같은 연결이 반복됩니다 {path}")
    if int(state.escrow_edge_id[i]) != path[hop]:
        out.append(f"현재 연결 {int(state.escrow_edge_id[i])}이 현재 구간 {hop}의 연결 {path[hop]}과 다릅니다")
    return out


def validate_loaded_state(state: SimState) -> list[str]:
    """Return every problem found in a decoded state (empty list = consistent)."""
    errors: list[str] = []
    default = SimState()

    for f in fields(SimState):
        val = getattr(state, f.name)
        ref = getattr(default, f.name)
        if isinstance(ref, np.ndarray):
            if not isinstance(val, np.ndarray):
                errors.append(f"{f.name}: 배열이 아닙니다")
        elif isinstance(ref, bool):
            if not isinstance(val, bool):
                errors.append(f"{f.name}: 참/거짓 값이 아닙니다")
        elif isinstance(ref, int):
            if not isinstance(val, int) or isinstance(val, bool):
                errors.append(f"{f.name}: 정수가 아닙니다")
        elif isinstance(ref, float):
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not np.isfinite(float(val)):
                errors.append(f"{f.name}: 숫자가 아닙니다")
        elif isinstance(ref, list) and not isinstance(val, list):
            errors.append(f"{f.name}: 목록이 아닙니다")
        elif isinstance(ref, dict) and not isinstance(val, dict):
            errors.append(f"{f.name}: 사전이 아닙니다")
    if errors:
        return errors

    if state.current_week < 0:
        errors.append(f"current_week가 음수입니다 ({state.current_week})")
    if not (1 <= state.era <= 6):
        errors.append(f"era 값이 범위를 벗어났습니다 ({state.era})")
    if int(state.pop_model_version) not in (1, 2):
        errors.append(f"인구 모델 버전이 1 또는 2가 아닙니다 ({state.pop_model_version})")
    from game.core.uids import uid_errors

    errors.extend(uid_errors(state))

    sizes: dict[str, int] = {}
    for group, key in _GROUP_KEY.items():
        arr = getattr(state, key)
        sizes[group] = int(arr.shape[0]) if arr.ndim >= 1 else -1
    if sizes["country"] < 1:
        errors.append("국가가 하나도 없습니다")
    if sizes["region"] < 1:
        errors.append("지역이 하나도 없습니다")

    for f in fields(SimState):
        val = getattr(state, f.name)
        ref = getattr(default, f.name)
        if not isinstance(ref, np.ndarray):
            continue
        if val.dtype != ref.dtype:
            errors.append(f"{f.name}: 자료형 {val.dtype} (기대 {ref.dtype})")
            continue
        if val.ndim != ref.ndim:
            errors.append(f"{f.name}: 차원 {val.ndim} (기대 {ref.ndim})")
            continue
        group = _GROUP_OVERRIDE.get(f.name, f.name.split("_", 1)[0])
        if group in sizes:
            expected = (sizes[group],) + tuple(ref.shape[1:])
        else:
            expected = tuple(ref.shape)  # fixed-size arrays such as tick_goods_*
        if tuple(val.shape) != expected:
            errors.append(f"{f.name}: 크기 {tuple(val.shape)} (기대 {expected})")
    if errors:
        return errors

    n_c, n_r, n_m = sizes["country"], sizes["region"], sizes["market"]

    def _range(name: str, arr: np.ndarray, lo: int, hi: int) -> None:
        if arr.size and (int(arr.min()) < lo or int(arr.max()) >= hi):
            errors.append(f"{name}: 범위 [{lo}, {hi}) 밖의 번호가 있습니다 ({int(arr.min())}~{int(arr.max())})")

    _range("region_owner_country_id", state.region_owner_country_id, -1, n_c)
    _range("region_market_id", state.region_market_id, -1, n_m)
    _range("market_owner_country_id", state.market_owner_country_id, -1, n_c)
    _range("corp_hq_country_id", state.corp_hq_country_id, -1, n_c)
    _range("bldg_region_id", state.bldg_region_id, 0, n_r)
    _range("pop_region_id", state.pop_region_id, 0, n_r)
    _range("edge_from_region", state.edge_from_region, 0, n_r)
    _range("edge_to_region", state.edge_to_region, 0, n_r)
    from game.geo.regions import geography_errors

    errors.extend(geography_errors(state))  # A03: uids, kinds, states, area, centres, jurisdiction, fingerprint
    _range("country_active_tech_id", state.country_active_tech_id, -1, int(state.country_tech_owned.shape[1]))
    active_routes = state.route_active != 0
    _range("route_exporter_market", state.route_exporter_market[active_routes], 0, n_m)
    _range("route_importer_market", state.route_importer_market[active_routes], 0, n_m)
    _range("route_edge_id", state.route_edge_id[active_routes], 0, sizes["edge"])
    errors.extend(escrow_errors(state, n_r, sizes["edge"]))

    for name, expected in (
        ("country_idx_to_code", n_c),
        ("region_idx_to_code", n_r),
        ("bldg_idx_to_key", sizes["bldg"]),
    ):
        lst = getattr(state, name)
        if lst and len(lst) != expected:
            errors.append(f"{name}: 길이 {len(lst)} (기대 {expected})")
    for name in ("country_code_to_idx", "region_code_to_idx"):
        limit = n_c if name.startswith("country") else n_r
        bad = [k for k, v in getattr(state, name).items() if not (isinstance(v, int) and 0 <= v < limit)]
        if bad:
            errors.append(f"{name}: 잘못된 번호 {bad[:3]}")

    money = np.concatenate([state.country_treasury, state.country_investment_pool])
    if money.size and not np.all(np.isfinite(money)):
        errors.append("국고 또는 투자금에 숫자가 아닌 값이 있습니다")
    # B2-VALIDATION-01 (B204-01): a pop's standard of living is always finite and positive (the lifecycle keeps
    # it in [1, 99] since the first save format; scenarios give positive values). NaN / Inf / zero / negative
    # values can only come from a damaged file; they are refused, never corrected. Only the identified damage
    # (non-finite or <= 0) is refused, not values outside [1, 99], so no legal save of any format is affected.
    sol = state.pop_sol
    bad_sol = np.flatnonzero(~(np.isfinite(sol) & (sol > 0.0)))
    if bad_sol.size:
        i = int(bad_sol[0])
        errors.append(f"인구 생활수준(pop_sol)에 숫자가 아니거나 0 이하인 값이 {bad_sol.size}개 있습니다 "
                      f"(첫 행 {i}, UID {int(state.pop_uid[i])}, 값 {float(sol[i])!r})")
    from game.politics.registry import politics_errors

    errors.extend(politics_errors(state))  # M42-003: law options, institutions, IG numbers, region overrides
    from game.core.owners import owner_errors

    errors.extend(owner_errors(state))  # M42-012: building owners point at a real country / pop / corporation
    from game.politics.pol21 import errors as pol21_errors

    errors.extend(pol21_errors(state))  # M4-2.1B/C runtime block (empty when OFF)
    from game.economy.farm_pilot import errors as farm_errors

    errors.extend(farm_errors(state))  # M4-3C farm pilot block (empty when OFF)
    from game.diplomacy.treaties import errors as treaty_errors

    errors.extend(treaty_errors(state))  # M4-4A treaty pilot block (empty when OFF)
    from game.economy.relief_pilot import errors as relief_errors

    errors.extend(relief_errors(state))  # M4-5 relief pilot block (empty when OFF)
    from game.history.civil_journal import errors as journal_errors

    errors.extend(journal_errors(state))  # M5-A civilian journal block (empty when OFF)
    from game.space.settlement import errors as settle_errors

    errors.extend(settle_errors(state))  # M5-B settlement test block (empty when OFF)
    from game.economy.power_rules import errors as power_errors

    errors.extend(power_errors(state))  # M5-B power rules block (empty when OFF)
    from game.economy.staffing_cash import errors as sc_errors

    errors.extend(sc_errors(state))  # M5-B staffing/cash comparison block (empty when OFF)
    from game.economy.delivery_settlement import errors as delivery_errors

    errors.extend(delivery_errors(state))  # M5-C delivery settlement block (empty when OFF)
    from game.history.resource_discovery import errors as resource_errors

    errors.extend(resource_errors(state))  # M4-6 resource discovery block (empty when OFF)
    return errors


def _research_warnings(core: SimulationCore) -> list[str]:
    """Clear research that breaks the research rule and report owned techs that skipped a prerequisite."""
    from game.space.tech import TECH_SPECS, clear_invalid_active_research

    st = core.state
    warnings: list[str] = []
    for c, tid, reason in clear_invalid_active_research(st):
        warnings.append(f"국가 {c}: 규칙에 맞지 않는 연구 '{TECH_SPECS[tid].name if 0 <= tid < len(TECH_SPECS) else tid}' 중단 ({reason})")
    n_t = min(len(TECH_SPECS), int(st.country_tech_owned.shape[1]))
    for c in range(int(st.country_id.shape[0])):
        for t in range(n_t):
            if int(st.country_tech_owned[c, t]) == 0:
                continue
            lacking = [p for p in TECH_SPECS[t].prerequisites if int(st.country_tech_owned[c, p]) == 0]
            if lacking:
                warnings.append(f"국가 {c}: '{TECH_SPECS[t].name}'을(를) 선행 기술 없이 보유 중 (이전 버전 저장)")
    return warnings


def save_simulation(core: SimulationCore, path: str | Path) -> Path:
    """Serialize SimulationCore state via msgpack + zstandard compressed binary."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _encode_state(core.state)
    from game.history import belgium_pilot as _bp

    if core.state.m5b_staffing_cash:
        # ETS-M5B-BENNU-CASH-STAFFING-COMPARE-R1: its own envelope; asked first, so no other envelope can carry the block
        from game.economy.staffing_cash import wrap as _sc_wrap

        payload = _sc_wrap(core, payload)
    elif _bp.state_has_pilot(core.state):
        # ETS-M4-6: a Belgium pilot game gets its own envelope (scenario, pilot flag, canonical country UIDs and the
        # player by permanent UID); it is never a normal format-6 save. Games without BEL are written as before.
        payload = _bp.wrap(core, payload)
    elif core.state.pol21:
        # ETS-M421BC-FIX P0: an opted-in experimental game is never written as a normal format-6 save (an older
        # version would drop its political block); it gets its own envelope every existing loader refuses.
        from game.core.experiment_save import encode as _xs_encode

        payload = _xs_encode(core, payload)
    elif core.state.m43_farm:
        # ETS-M43-C: the farm pilot gets its own envelope too (never a normal format-6 save)
        from game.economy.farm_pilot import wrap as _farm_wrap

        payload = _farm_wrap(core, payload)
    elif core.state.m44_treaty:
        # ETS-M44-A: the treaty pilot gets its own envelope too (never a normal format-6 save)
        from game.diplomacy.treaties import wrap as _treaty_wrap

        payload = _treaty_wrap(core, payload)
    elif core.state.m45_relief:
        # ETS-M45-CIVIL-SLICE: the relief pilot gets its own envelope too (never a normal format-6 save)
        from game.economy.relief_pilot import wrap as _relief_wrap

        payload = _relief_wrap(core, payload)
    elif core.state.m5a_journal:
        # ETS-M5A-CIVIL-JOURNAL-R1: the 1957 journal gets its own envelope too (never a normal format-6 save)
        from game.history.civil_journal import wrap as _journal_wrap

        payload = _journal_wrap(core, payload)
    elif core.state.m5b_settlement and core.state.m5b_power:
        # ETS-M5B-COMBINED-SETTLEMENT-ENVELOPE-R1: both tests in one game get a third envelope, never one of the single ones
        from game.space.settlement_power import wrap as _pair_wrap

        payload = _pair_wrap(core, payload)
    elif core.state.m5b_settlement:
        # ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: the settlement test gets its own envelope (never a normal format-6 save)
        from game.space.settlement import wrap as _settle_wrap

        payload = _settle_wrap(core, payload)
    elif core.state.m5b_power:
        # ETS-M5B-POWER-RULES-R1: its own envelope too, so no version or session without the rules plays the game on
        from game.economy.power_rules import wrap as _power_wrap

        payload = _power_wrap(core, payload)
    elif core.state.m5c_delivery:
        # ETS-M5C-D04-SETTLEMENT-A: its own envelope too, so no version or session without it plays the game on
        from game.economy.delivery_settlement import wrap as _delivery_wrap

        payload = _delivery_wrap(core, payload)
    elif core.state.m46_resources:
        # ETS-M46-RESOURCE-DISCOVERY-R1: its own envelope too (never a normal format-6 save)
        from game.history.resource_discovery import wrap as _resource_wrap

        payload = _resource_wrap(core, payload)
    raw_bytes = msgpack.packb(payload, use_bin_type=True)
    if core.endgame is not None:
        # ETS-M5C-ENDGAME-2100-A: the 2100 record goes around the finished bytes, whatever kind of save they are
        from endgame.save import wrap as _endgame_wrap

        raw_bytes = _endgame_wrap(core.endgame, raw_bytes, core.state)  # refuses a record of another game
    compressed = zstd.ZstdCompressor(level=3).compress(raw_bytes)
    from game.atomic_io import atomic_write_bytes  # installer foundation: same bytes, but a failed write keeps the old save

    atomic_write_bytes(out_path, compressed)
    return out_path


def load_simulation(path: str | Path, experiment=None) -> SimulationCore:
    """Restore a SimulationCore from a save file, or raise SaveLoadError without side effects.

    The returned core is new; nothing about any running core is changed here. Research that breaks
    the research rule, and a law being enacted that this world could not start, are stopped and listed in
    core.load_warnings.

    ``experiment`` is the running session's ``experiment_save.ExperimentContext``. Only an opted-in 1836 isolated
    run may open an experimental M4-2.1B/C save; its player country is then restored by permanent UID into
    ``core.player_country_id``. Without it (the default, every OFF session) such a file is refused, and a normal
    format-6 file carrying a political block (first candidate) is always refused unchanged.

    ETS-M4-6: a Belgium pilot save opens only with a pilot context (``belgium_pilot.session_context``, which
    ``experiment_save.context_of`` returns for a running pilot game with the flag on); its player is restored by
    permanent UID. A game with BEL in any other form is refused.
    """
    p = Path(path)
    try:
        compressed = p.read_bytes()
    except OSError as exc:
        raise SaveLoadError(f"파일을 읽을 수 없습니다 ({exc.strerror or exc})") from exc
    return load_save_bytes(compressed, experiment)


def load_save_bytes(compressed: bytes, experiment=None) -> SimulationCore:
    """``load_simulation`` for the bytes of a save file that were already read (every check is here)."""
    if not compressed:
        raise SaveLoadError("빈 파일입니다")
    try:
        raw_bytes = zstd.ZstdDecompressor().decompress(compressed)
    except zstd.ZstdError as exc:
        raise SaveLoadError("압축을 풀 수 없습니다. 파일이 잘렸거나 손상되었습니다") from exc
    try:
        payload = msgpack.unpackb(raw_bytes, raw=False)
    except Exception as exc:
        raise SaveLoadError("저장 데이터를 해독할 수 없습니다. 파일이 손상되었습니다") from exc
    from game.core.experiment_save import is_endgame_payload

    endgame_record = None
    if is_endgame_payload(payload):
        # ETS-M5C-ENDGAME-2100-A: take the record off; the bytes inside are an ordinary save, opened by its own rules below
        from endgame.save import unwrap as _endgame_unwrap

        raw_bytes, endgame_record = _endgame_unwrap(raw_bytes, experiment)
        try:
            payload = msgpack.unpackb(raw_bytes, raw=False)
        except Exception as exc:
            raise SaveLoadError("저장 데이터를 해독할 수 없습니다. 파일이 손상되었습니다") from exc
        if is_endgame_payload(payload):
            raise SaveLoadError("2100 결산 기록이 두 번 들어 있는 저장입니다(손상)")
    from game.history import civil_journal as _journal

    if _journal.is_payload(payload) or _journal.raw_marks_envelope(raw_bytes):
        # ETS-M5A-CIVIL-JOURNAL-R3: a journal envelope is decoded again from the same bytes with a repeated-key check on
        # every map, so no recorded value can be silently replaced by a later copy of its key. Other saves: unchanged.
        payload = _journal.strict_unpack(raw_bytes)
    from game.space import settlement as _settle

    if _settle.is_payload(payload) or _settle.raw_marks_envelope(raw_bytes):
        # ETS-M5B: a settlement envelope is decoded again with the same repeated-key check (other saves: unchanged)
        payload = _settle.strict_unpack(raw_bytes)
    from game.economy import power_rules as _power

    if _power.is_payload(payload) or _power.raw_marks_envelope(raw_bytes):
        # ETS-M5B power rules: decoded again with the same repeated-key check (other saves: unchanged)
        payload = _power.strict_unpack(raw_bytes)
    from game.space import settlement_power as _pair

    if _pair.is_payload(payload) or _pair.raw_marks_envelope(raw_bytes):
        # ETS-M5B combined tests: decoded again with the same repeated-key check (other saves: unchanged)
        payload = _pair.strict_unpack(raw_bytes)
    from game.economy import staffing_cash as _sc

    if _sc.is_payload(payload) or _sc.raw_marks_envelope(raw_bytes):
        # ETS-M5B staffing/cash comparison: decoded again with the same repeated-key check (other saves: unchanged)
        payload = _sc.strict_unpack(raw_bytes)
    from game.economy import delivery_settlement as _delivery

    if _delivery.is_payload(payload) or _delivery.raw_marks_envelope(raw_bytes):
        # ETS-M5C delivery settlement: decoded again with the same repeated-key check (other saves: unchanged)
        payload = _delivery.strict_unpack(raw_bytes)
    from game.history import belgium_pilot as _bp

    if _bp.is_payload(payload) or _bp.raw_marks_envelope(raw_bytes):
        # ETS-M4-6: a pilot envelope is decoded again with the same repeated-key check (other saves: unchanged)
        payload = _bp.strict_unpack(raw_bytes)
    from game.history import resource_discovery as _rd

    if _rd.is_payload(payload) or _rd.raw_marks_envelope(raw_bytes):
        # ETS-M46 resource discovery: decoded again with the same repeated-key check (other saves: unchanged)
        payload = _rd.strict_unpack(raw_bytes)

    from game.core import experiment_save as _xs

    from game.economy import farm_pilot as _farm
    from game.diplomacy import treaties as _treaty
    from game.economy import relief_pilot as _relief

    player = None
    farm_player = treaty_player = relief_player = journal_player = pilot_player = settle_player = False
    resource_player = power_player = delivery_player = sc_player = False
    if _sc.is_payload(payload):  # ETS-M5B staffing/cash comparison envelope: only a session started with the same rules
        payload, player = _sc.unwrap(payload, experiment)
        sc_player = True
    elif _rd.is_payload(payload):  # ETS-M46 resource discovery envelope: only a session with the same data
        payload, player = _rd.unwrap(payload, experiment)
        resource_player = True
    elif _bp.is_payload(payload):  # ETS-M4-6 Belgium pilot envelope: only an opted-in pilot session
        payload, player = _bp.unwrap(payload, experiment)
        pilot_player = True
    elif _journal.is_payload(payload):  # ETS-M5A civilian journal envelope: only an opted-in 1957 journal session
        payload, player = _journal.unwrap(payload, experiment)
        journal_player = True
    elif _pair.is_payload(payload):  # ETS-M5B combined envelope: only a session started with both tests
        payload, player = _pair.unwrap(payload, experiment)
        settle_player = power_player = True  # both blocks are in their own envelope; the player is found the same way
    elif _settle.is_payload(payload):  # ETS-M5B settlement envelope: only a session started as the test start
        _pair.refuse_single(experiment)
        payload, player = _settle.unwrap(payload, experiment)
        settle_player = True
    elif _power.is_payload(payload):  # ETS-M5B power rules envelope: only a session started with the rules
        _pair.refuse_single(experiment)
        payload, player = _power.unwrap(payload, experiment)
        power_player = True
    elif _delivery.is_payload(payload):  # ETS-M5C delivery settlement envelope: only a session started with it
        payload, player = _delivery.unwrap(payload, experiment)
        delivery_player = True
    elif _relief.is_payload(payload):  # ETS-M45 relief pilot envelope: only an opted-in 1836 relief session
        payload, player = _relief.unwrap(payload, experiment)
        relief_player = True
    elif _farm.is_payload(payload):  # ETS-M43-C farm pilot envelope: only an opted-in 1836 farm-pilot session
        payload, player = _farm.unwrap(payload, experiment)
        farm_player = True
    elif _treaty.is_payload(payload):  # ETS-M44-A treaty pilot envelope: only an opted-in 1836 treaty session
        payload, player = _treaty.unwrap(payload, experiment)
        treaty_player = True
    elif _xs.is_experiment_payload(payload):
        payload, player = _xs.unwrap(payload, experiment)
    elif isinstance(payload, dict) and "pol21" in payload:
        raise SaveLoadError(_xs.MSG_LEGACY_V6)
    elif isinstance(payload, dict) and "m43_farm" in payload:
        raise SaveLoadError(_farm.MSG_PLAIN_BLOCK)
    elif isinstance(payload, dict) and "m44_treaty" in payload:
        raise SaveLoadError(_treaty.MSG_PLAIN_BLOCK)
    if not relief_player and isinstance(payload, dict) and "m45_relief" in payload:
        # a relief block outside its own envelope (a normal save or another experiment's envelope) is never opened
        raise SaveLoadError(_relief.MSG_PLAIN_BLOCK)
    if not resource_player and isinstance(payload, dict) and "m46_resources" in payload:
        # a resource discovery block outside its own envelope is never opened
        raise SaveLoadError(_rd.MSG_PLAIN_BLOCK)
    if not journal_player and isinstance(payload, dict) and "m5a_journal" in payload:
        # a journal block outside its own envelope (a normal save or another experiment's envelope) is never opened
        raise SaveLoadError(_journal.MSG_PLAIN_BLOCK)
    if not settle_player and isinstance(payload, dict) and "m5b_settlement" in payload:
        # a settlement block outside its own envelope (a normal save or another experiment's envelope) is never opened
        raise SaveLoadError(_settle.plain_block_message(payload["m5b_settlement"]))
    if not power_player and isinstance(payload, dict) and "m5b_power" in payload:
        # a power rules block outside its own envelope is never opened
        raise SaveLoadError(_power.MSG_PLAIN_BLOCK)
    if not sc_player and isinstance(payload, dict) and "m5b_staffing_cash" in payload:
        # a staffing/cash block outside its own envelope is never opened
        raise SaveLoadError(_sc.MSG_PLAIN_BLOCK)
    if not delivery_player and isinstance(payload, dict) and "m5c_delivery" in payload:
        # a delivery settlement block outside its own envelope is never opened
        raise SaveLoadError(_delivery.MSG_PLAIN_BLOCK)
    _check_payload(payload)
    try:
        state = _decode_state(payload)
    except SaveLoadError:
        raise
    except Exception as exc:
        raise SaveLoadError(f"저장 데이터를 게임 상태로 바꿀 수 없습니다 ({exc})") from exc

    errors = validate_loaded_state(state)
    if errors:
        more = f" 외 {len(errors) - 3}건" if len(errors) > 3 else ""
        raise SaveLoadError("저장 데이터가 맞지 않습니다: " + "; ".join(errors[:3]) + more)

    if pilot_player or _bp.state_has_pilot(state):
        # ETS-M4-6: before any lookup by code (player, canonical countries) the country code <-> index mappings must
        # match the actual country list; the same check runs again inside check_loaded (core and worker)
        bad = _bp.mapping_errors(state)
        if bad:
            raise SaveLoadError(_bp.MSG_MAPPING + ": " + "; ".join(bad[:3]))
    if not pilot_player and _bp.state_has_pilot(state):
        # a BEL game outside its own envelope (an fd5ac3f candidate save or another format) has no player record
        raise SaveLoadError(_bp.MSG_PLAIN_PILOT)

    if player is None:
        player_row = -1
    elif sc_player:
        player_row = _sc.resolve_player(state, player)
    elif resource_player:
        player_row = _rd.resolve_player(state, player)
    elif pilot_player:
        player_row = _bp.resolve_player(state, player)
    elif journal_player:
        player_row = _journal.resolve_player(state, player)
    elif settle_player:
        player_row = _settle.resolve_player(state, player)
    elif power_player:
        player_row = _power.resolve_player(state, player)
    elif delivery_player:
        player_row = _delivery.resolve_player(state, player)
    elif relief_player:
        player_row = _relief.resolve_player(state, player)
    elif farm_player:
        player_row = _farm.resolve_player(state, player)
    elif treaty_player:
        player_row = _treaty.resolve_player(state, player)
    else:
        player_row = _xs.resolve_player(state, player)

    # ETS-M43-C-FARM-OWNER-FIX: a farm-pilot save written before the owner fix can hold a pilot farm that
    # already left the pilot country. Its record was just verified byte for byte (errors() above, else the
    # load was refused), so the exact pre-switch recipe is put back in memory only; the file is never written.
    farm_restored = _farm.reconcile_owners(state) if state.m43_farm else []

    from game.geo.regions import freeze_static_geography

    freeze_static_geography(state)
    try:
        core = SimulationCore(state)
        if player is not None:
            core.set_player_country(player_row)
        _bp.check_loaded(core, experiment, envelope=pilot_player)  # ETS-M4-6: the same contract as the UI worker
        # ETS-M5C-APPROVED-ERA-COMMAND-GATE-R2: a law an older build let start in a world that cannot have it (1836
        # terraforming) is stopped like invalid research: only that enactment ends, with its reason first in the list
        from game.politics import law_gate as _law_gate

        core.load_warnings = [_law_gate.stop_notice(state, *row) for row in _law_gate.stop_blocked_enactments(state)]
        core.load_warnings += _research_warnings(core)
        for ev in farm_restored:
            core.load_warnings.append(
                f"농업 시험판: 다른 나라로 넘어간 집약 농장(UID {ev['bldg_uid']})을 전환 전 농법으로 되돌렸습니다"
                " (이전 주 생산·결제는 그대로, 파일은 바꾸지 않음)")
        if "map_markers" not in payload:  # FX-N02: saves written before markers were saved
            from game.core.map_markers import restore_map_markers

            state.map_markers, notes = restore_map_markers(state)
            core.load_warnings.extend(notes)
        if endgame_record is not None:
            from endgame.save import restore as _endgame_restore

            core.endgame = _endgame_restore(endgame_record, state)
        elif getattr(experiment, "endgame", False):
            # ETS-M5C-ENDGAME-2100-A: a save without a record opened in a session that keeps one: recording starts here
            from endgame.settlement import attach as _endgame_attach

            core.endgame = _endgame_attach(state)
        core.create_snapshot()
        state.compute_state_hash()
        # Test-run one week on a copy so a state that only fails inside the tick is caught here.
        trial = SimulationCore(copy.deepcopy(state))
        trial.endgame = core.endgame  # immutable: the trial week makes its own record
        trial.step_week()
        if not np.all(np.isfinite(trial.state.country_treasury)):
            raise ValueError("시험 실행 후 국고가 숫자가 아님")
    except SaveLoadError:
        raise
    except Exception as exc:
        raise SaveLoadError(f"불러온 상태로 게임을 진행할 수 없습니다 ({type(exc).__name__}: {exc})") from exc
    return core
