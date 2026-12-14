"""ETS-M4-SPLIT-STATE-01: read-only view of an upper geographic state (StateRegion) and the split states
of the countries inside it.

Reuses the existing model only (master design 9.x "주 + 프로빈스 2계층 및 분할 주", docs/m4_1_plan.md 3):

- StateRegion   = a map state: ``StateSnapshot.state_codes`` / ``province_state_idx`` (static, never edited)
- split state   = a play region (RegionNode) owning provinces: ``province_region_id`` +
                  ``region_owner_country_id``. Several countries' regions may share one StateRegion.
- evidence      = an era layer (game.geo.era_map_pilot): per existing province_uid, legal attribution,
                  effective control and claims kept apart from the play-region membership.

Nothing here writes state, registers anything or creates ids. The StateRegion id (state code) and the
country play-region / province membership stay separate: the view only reads both and compares them
with the layer. UI and tools read it through a StateSnapshot.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Per-province status in the view (Korean labels in STATUS_KO).
CONFIRMED = "CONFIRMED"  # layer: COUNTRY with evidence and a shape that follows the boundary; owner agrees
SCENARIO_ONLY = "SCENARIO_ONLY"  # in a play region, no layer record: scenario approximation, not confirmed
MIXED_NEEDS_SPLIT = "MIXED_NEEDS_SPLIT"  # one shape holds several polities: candidate for a selective split
UNKNOWN = "UNKNOWN"  # layer record without attribution evidence
DISPUTED = "DISPUTED"  # competing claimants recorded, none confirmed
UNASSIGNED = "UNASSIGNED"  # no play region and no layer record (missing data, not terra nullius)
CONFLICT = "CONFLICT"  # layer attribution and live play-region owner disagree

STATUS_ORDER = (CONFIRMED, SCENARIO_ONLY, MIXED_NEEDS_SPLIT, UNKNOWN, DISPUTED, UNASSIGNED, CONFLICT)
STATUS_KO = {
    CONFIRMED: "확인된 연결",
    SCENARIO_ONLY: "시나리오 배정만(근거 미확인)",
    MIXED_NEEDS_SPLIT: "다국 혼합 도형(추후 선별 분할 후보)",
    UNKNOWN: "귀속 미상",
    DISPUTED: "분쟁",
    UNASSIGNED: "미배정(자료 없음)",
    CONFLICT: "충돌",
}


@dataclass(frozen=True)
class ProvinceEntry:
    uid: int
    region_id: int  # -1 = no play region
    owner: str | None  # country code of the play region's owner
    status: str
    detail: str = ""


@dataclass(frozen=True)
class SplitState:
    region_id: int
    region_uid: int
    region_code: str
    region_name: str
    owner: str | None
    province_uids: tuple[int, ...]
    status_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class StateRegionView:
    state_idx: int
    state_code: str
    provinces: tuple[ProvinceEntry, ...]
    split_states: tuple[SplitState, ...]
    unassigned: tuple[ProvinceEntry, ...]
    countries: tuple[str, ...]
    issues: tuple[str, ...]

    @property
    def is_multi_country(self) -> bool:
        return len(self.countries) >= 2


def _owner_code(snap, region_id: int) -> str | None:
    if region_id < 0:
        return None
    c = int(snap.region_owner_country_id[region_id])
    return snap.country_codes[c] if 0 <= c < len(snap.country_codes) else None


def _region_name(snap, rid: int) -> str:
    names = getattr(snap, "region_display_names", ())
    return str(names[rid]) if rid < len(names) and names[rid] else snap.region_codes[rid]


def _classify(uid: int, region_id: int, owner: str | None, rec) -> ProvinceEntry:
    if rec is None:
        return ProvinceEntry(uid, region_id, owner, SCENARIO_ONLY if region_id >= 0 else UNASSIGNED)
    approx = f"시나리오는 도형 전체를 {owner}에 근사 배정(확인 아님)" if owner else "플레이 주 없음"
    la = rec.legal_attribution
    if la == "COUNTRY":
        if owner == rec.attributed_country:
            return ProvinceEntry(uid, region_id, owner, CONFIRMED, f"근거: {rec.attributed_country}")
        return ProvinceEntry(uid, region_id, owner, CONFLICT,
                             f"레이어 귀속 {rec.attributed_country} ≠ 플레이 주 소유 {owner or '없음'}")
    if la == "UNKNOWN_MIXED":
        return ProvinceEntry(uid, region_id, owner, MIXED_NEEDS_SPLIT,
                             f"포함 정치체 {', '.join(rec.present_entities)}; {approx}")
    if la == "DISPUTED" or rec.claimants:
        return ProvinceEntry(uid, region_id, owner, DISPUTED, f"주장국 {', '.join(rec.claimants)}; {approx}")
    return ProvinceEntry(uid, region_id, owner, UNKNOWN, approx)


def _layer_index(layer) -> dict[int, object]:
    return {} if layer is None else {int(p.uid): p for p in layer.provinces}


def state_index(snap, state: str | int) -> int:
    if isinstance(state, (int, np.integer)):
        s = int(state)
        if not 0 <= s < len(snap.state_codes):
            raise KeyError(f"state index {s} out of range")
        return s
    try:
        return list(snap.state_codes).index(str(state))
    except ValueError as exc:
        raise KeyError(f"unknown state code {state!r}") from exc


def state_region_view(snap, state: str | int, layer=None) -> StateRegionView:
    """Composition of one StateRegion: split states per country, unassigned provinces, layer status."""
    s = state_index(snap, state)
    dense = np.flatnonzero(np.asarray(snap.province_state_idx) == s)
    rec_of = _layer_index(layer)
    entries: list[ProvinceEntry] = []
    for d in dense.tolist():
        uid = int(snap.province_uids[d])
        rid = int(snap.province_region_id[d])
        entries.append(_classify(uid, rid, _owner_code(snap, rid), rec_of.get(uid)))
    by_region: dict[int, list[ProvinceEntry]] = {}
    for e in entries:
        if e.region_id >= 0:
            by_region.setdefault(e.region_id, []).append(e)
    splits: list[SplitState] = []
    for rid in sorted(by_region):
        es = by_region[rid]
        counts = tuple((st, n) for st in STATUS_ORDER if (n := sum(1 for e in es if e.status == st)))
        ruid = int(snap.region_uids[rid]) if len(snap.region_uids) > rid else -1
        splits.append(SplitState(rid, ruid, snap.region_codes[rid], _region_name(snap, rid),
                                 es[0].owner, tuple(e.uid for e in es), counts))
    uids = {e.uid for e in entries}
    issues = [] if layer is None else [i.detail for i in layer.issues if i.uid in uids]
    issues += [f"UID {e.uid}: {e.detail}" for e in entries if e.status == CONFLICT]
    countries = tuple(sorted({sp.owner for sp in splits if sp.owner}))
    return StateRegionView(s, snap.state_codes[s], tuple(entries), tuple(splits),
                           tuple(e for e in entries if e.region_id < 0), countries, tuple(issues))


def state_regions_of_region(snap, region_id: int) -> list[int]:
    """StateRegions (indexes, ascending) that hold provinces of a play region."""
    pri = np.asarray(snap.province_region_id)
    psi = np.asarray(snap.province_state_idx)
    if pri.size == 0 or psi.size != pri.size:
        return []
    return sorted({int(x) for x in psi[(pri == region_id) & (psi >= 0)].tolist()})


def multi_country_state_regions(snap) -> list[str]:
    """State codes whose provinces belong to play regions of two or more countries."""
    pri = np.asarray(snap.province_region_id)
    psi = np.asarray(snap.province_state_idx)
    owners: dict[int, set[int]] = {}
    for d in np.flatnonzero((pri >= 0) & (psi >= 0)).tolist():
        owners.setdefault(int(psi[d]), set()).add(int(snap.region_owner_country_id[int(pri[d])]))
    return [snap.state_codes[s] for s in sorted(owners) if len(owners[s]) >= 2]


def format_view_ko(view: StateRegionView, namer: Callable[[int], str] | None = None) -> str:
    """Plain Korean text for the inspector panel and the query tool."""
    name = namer or (lambda u: f"프로빈스 {u}")
    lines = [f"상위 지리 주 {view.state_code}: 프로빈스 {len(view.provinces)}개, "
             f"국가 {len(view.countries)}개{' (여러 국가 분할 주 공존)' if view.is_multi_country else ''}"]
    for sp in view.split_states:
        counts = ", ".join(f"{STATUS_KO[st]} {n}" for st, n in sp.status_counts)
        lines.append(f"· {sp.owner or '?'} 분할 주 '{sp.region_name}' (uid {sp.region_uid}) — 프로빈스 {len(sp.province_uids)}: {counts}")
    if view.unassigned:
        counts: dict[str, int] = {}
        for e in view.unassigned:
            counts[e.status] = counts.get(e.status, 0) + 1
        lines.append("· 플레이 주 없음 — " + ", ".join(f"{STATUS_KO[st]} {counts[st]}" for st in STATUS_ORDER if st in counts))
    for e in view.provinces:
        if e.status not in (SCENARIO_ONLY, UNASSIGNED):
            lines.append(f"  - {name(e.uid)} [{STATUS_KO[e.status]}] {e.detail}")
    for i in view.issues:
        lines.append(f"! {i}")
    return "\n".join(lines)


# ---------------------------------------------------------------- query tool (isolated candidate only)

def _main(argv: list[str] | None = None) -> int:
    from game.core.engine import SimulationCore
    from game.geo.era_map_pilot import inspect_layer
    from game.geo.regions import _resolve_geo_dir
    from game.geo.schema import load_geo

    ap = argparse.ArgumentParser(description="StateRegion / split-state view (ETS-M4-SPLIT-STATE-01, read-only)")
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--layer", help="era layer json (game.geo.era_map_pilot)")
    ap.add_argument("--state", action="append", default=[], help="state code (repeatable)")
    ap.add_argument("--uid", type=int, action="append", default=[], help="province uid: show its StateRegion")
    ap.add_argument("--multi", action="store_true", help="list StateRegions with two or more countries")
    a = ap.parse_args(argv)
    scen_path = Path(a.scenario)
    snap = SimulationCore.load_scenario(scen_path, seed=0).create_snapshot()
    layer = None
    if a.layer:
        scenario = json.loads(scen_path.read_text(encoding="utf-8"))
        geo_dir = _resolve_geo_dir(str(scenario["geography"].get("geo_dir", "assets/maps/earth")), scen_path)
        layer = inspect_layer(a.layer, load_geo(geo_dir, check_pixels=False)[0], scenario)
    states = list(a.state)
    for u in a.uid:
        d = np.flatnonzero(np.asarray(snap.province_uids) == u)
        if d.size == 0 or int(snap.province_state_idx[d[0]]) < 0:
            print(f"UID {u}: 지도에 없거나 상위 지리 주가 없음")
            continue
        states.append(snap.state_codes[int(snap.province_state_idx[d[0]])])
    if a.multi:
        multi = multi_country_state_regions(snap)
        print(f"여러 국가가 공존하는 상위 지리 주 {len(multi)}개: {', '.join(multi)}")
    for sc in dict.fromkeys(states):
        print(format_view_ko(state_region_view(snap, sc, layer)))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
