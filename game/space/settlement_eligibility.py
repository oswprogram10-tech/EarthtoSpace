"""ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: which already-existing space bases can run the passenger / return flow, and why not.

Read only. It adds no rule, owner, route, window, capacity, price or support condition: every fact below is read from the
state the scenario file made (owner of the region, the region path table the weekly market ships on, the launch windows
and capacities of its legs, the built facilities, the exploration flag). It answers one question per base: may the existing
passenger block (``game.space.settlement``) be started for it?

The one structural rule is about the legs between Earth and the base, and it is the precedent that is already merged:
the Arcadia flow (PR #38) lets the European owner's people pass through the shared low-orbit hub that the scenario files
under another country. A route whose hops are only such shared hubs (orbital stations and logistics hubs) is accepted.
A route that passes *another country's base* (a surface outpost, colony, mine or exploration site owned by someone else)
has no transit right anywhere in the approved data, so it is ``HOLD`` (not refused for ever: held until a right exists).

Nothing here changes a game; ``SettlementAudit`` is a plain value.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core import constants as K
from game.space import settlement as S

START = "START"              # a start of the passenger block exists for it and the checks hold
HOLD = "HOLD"                # a precondition is missing or unknown: nothing is started
NOT_SPACE_SITE = "NOT_SPACE_SITE"
SHARED_HUB_TYPES = (K.NODE_TYPE_ORBITAL_STATION, K.NODE_TYPE_LOGISTICS_HUB)

# a base the block can run for: only those with a ``Site`` start; the others are reported with the reason
_VARIANT_BY_CODE = {s.code: s.variant for s in S.SITES}


@dataclass(frozen=True, slots=True)
class Check:
    key: str
    ok: bool
    text: str


@dataclass(frozen=True, slots=True)
class SiteAudit:
    code: str
    name: str
    owner: str
    explored: bool
    residents: int
    status: str                  # START | HOLD | NOT_SPACE_SITE
    variant: str                 # the start that runs it ("" when none)
    checks: tuple[Check, ...]
    hold_reasons: tuple[str, ...]
    route_out: tuple[str, ...]   # region codes, owner's first Earth region -> base ("" when none)
    route_back: tuple[str, ...]
    legs: tuple[tuple[int, int, int, int, float], ...]  # (edge, transit weeks, synodic weeks, window offset, capacity max)


def _cc(st, c: int) -> str:
    return str(st.country_idx_to_code[int(c)]) if int(c) >= 0 else "-"


def _owner_regions(st, c: int) -> list[int]:
    return [r for r in range(int(st.region_id.shape[0]))
            if int(st.region_owner_country_id[r]) == int(c) and int(st.region_has_atmosphere[r]) == 1]


def _live(st, r: int, pred) -> bool:
    return any(int(st.bldg_region_id[b]) == r and int(st.bldg_level[b]) > 0 and int(st.bldg_is_bankrupt[b]) == 0
               and pred(b) for b in range(int(st.bldg_region_id.shape[0])))


def _route(st, a: int, b: int):
    from game.economy.logistics import build_region_path_tables

    a, b = int(a), int(b)
    if a == b:
        return None
    hops_t, lens_t = build_region_path_tables(st)
    edges = tuple(int(e) for e in hops_t[a, b, : int(lens_t[a, b])] if int(e) >= 0)
    if not edges:
        return None
    regions = [a]
    for e in edges:
        cur, f, t = regions[-1], int(st.edge_from_region[e]), int(st.edge_to_region[e])
        regions.append(t if cur == f else f if cur == t else -1)
        if regions[-1] < 0:
            return None
    return (tuple(regions), edges) if regions[-1] == b else None


def audit_site(st, code: str) -> SiteAudit:
    """The audit of one region (by its scenario code) for the passenger / return flow."""
    r = int(st.region_code_to_idx.get(code, -1))
    if r < 0 or int(st.region_has_atmosphere[r]) == 1 or int(st.region_layer[r]) == K.LAYER_EARTH:
        return SiteAudit(code, code, "-", False, 0, NOT_SPACE_SITE, "", (), (f"{code}: 우주 거점 지역이 아님",), (), (), ())
    name = str(st.region_display_names[r]) if r < len(st.region_display_names) else code
    owner = int(st.region_owner_country_id[r])
    residents = S.residents(st, r)
    explored = bool(int(st.region_explored[r]) != 0)
    checks: list[Check] = []
    hold: list[str] = []

    def add(key: str, ok: bool, text: str, holds: bool = True) -> None:
        checks.append(Check(key, bool(ok), text))
        if not ok and holds:
            hold.append(f"{key}: {text}")

    add("OWNER", owner >= 0, f"관할국 {_cc(st, owner)}")
    origins = _owner_regions(st, owner) if owner >= 0 else []
    add("CREW_SOURCE", bool(origins), "출발지: 관할국의 지구 지역 " + (", ".join(st.region_idx_to_code[o] for o in origins) or "없음"))
    out = back = None
    if origins:
        out, back = _route(st, origins[0], r), _route(st, r, origins[0])
    add("ROUTE_OUT", out is not None, "지구 → 거점 실제 경로(화물과 같은 경로표) " + ("있음" if out else "없음"))
    add("ROUTE_BACK", back is not None, "거점 → 지구 실제 경로 " + ("있음" if back else "없음"))
    legs: list[tuple[int, int, int, int, float]] = []
    if out is not None:
        regions, edges = out
        for e in edges:
            legs.append((e, int(st.edge_transit_weeks[e]), int(st.edge_synodic_weeks[e]), int(st.edge_window_offset[e]),
                         float(st.edge_capacity_max[e])))
        add("WINDOW_CAPACITY", all(g[2] > 0 and g[4] > 0.0 for g in legs),
            "각 구간 발사 창 주기·수송량 " + ", ".join(f"[{st.region_idx_to_code[int(st.edge_from_region[g[0]])]}→{st.region_idx_to_code[int(st.edge_to_region[g[0]])]}: "
                                                       f"{g[1]}주, 창 {g[2]}주마다, 최대 {g[4]:,.0f}]" for g in legs))
        for h in regions[1:-1]:
            hub = int(st.region_node_type[h]) in SHARED_HUB_TYPES
            same = int(st.region_owner_country_id[h]) == owner
            add("TRANSIT_" + st.region_idx_to_code[h], hub or same,
                f"환승 {st.region_idx_to_code[h]}: 소유 {_cc(st, int(st.region_owner_country_id[h]))}, "
                + ("공용 허브(아르카디아 여객 흐름이 이미 쓰는 저궤도 선례)" if hub else
                   "관할국 자신의 거점" if same else "다른 나라 거점 — 통과 권리 자료 없음(불명)"))
    add("EXPLORED", explored, "탐사 완료" if explored else "미탐사(시나리오 시작 상태 그대로, 주민 수는 건드리지 않음)", holds=False)
    add("HABITATION", _live(st, r, lambda b: _out(st, b, S.GID_HAB) > 0.0), "거주 모듈 가동 시설 있음")
    add("LIFE_SUPPORT", _live(st, r, lambda b: _out(st, b, S.GID_O2) > 0.0), "생명유지(산소) 설비 가동 시설 있음")
    add("POWER", _live(st, r, lambda b: float(st.bldg_power_cap_per_lvl[b]) > 0.0)
        and _live(st, r, lambda b: float(st.bldg_thermal_cap_per_lvl[b]) > 0.0), "원자로와 방열판 가동 시설 있음")
    variant = _VARIANT_BY_CODE.get(code, "")
    status = START if not hold and variant else HOLD
    if not hold and not variant:
        hold.append("START: 이 거점의 시작 방식이 승인 범위에 없음")
    return SiteAudit(code, name, _cc(st, owner), explored, residents, status, variant, tuple(checks), tuple(hold),
                     tuple(st.region_idx_to_code[h] for h in out[0]) if out else (),
                     tuple(st.region_idx_to_code[h] for h in back[0]) if back else (), tuple(legs))


def _out(st, b: int, gid: int) -> float:
    ids = st.bldg_out_good_ids[b]
    for k in range(ids.shape[0]):
        if int(ids[k]) == gid:
            return float(st.bldg_out_qty_per_lvl[b, k])
    return 0.0


def audit_all(st) -> tuple[SiteAudit, ...]:
    """Every space base region of the scenario, in region order."""
    return tuple(audit_site(st, st.region_idx_to_code[r]) for r in range(int(st.region_id.shape[0]))
                 if int(st.region_has_atmosphere[r]) == 0 and int(st.region_layer[r]) != K.LAYER_EARTH
                 and int(st.region_node_type[r]) in (K.NODE_TYPE_SURFACE_OUTPOST, K.NODE_TYPE_COLONY_STAGE_1,
                                                     K.NODE_TYPE_DEEP_MINE_OUTPOST, K.NODE_TYPE_EXPLORATION_SITE,
                                                     K.NODE_TYPE_ASTEROID_BASE))
