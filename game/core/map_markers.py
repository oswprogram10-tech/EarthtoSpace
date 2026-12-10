"""FX-N02 (M42-010 remainder): map markers for saves written before they were saved.

Map markers (capitals, ports) are display data, not hashed. Saves from before 4c6815a (all of format 4 and
the first format-5 saves) do not carry them, so such a save loaded with no markers at all.

They are restored only when the save's own source can be verified, and nothing else in the save is touched:
1. the save has a map (``geo_map_id``) and no ``map_markers`` entry;
2. exactly one scenario in ``data/`` has the same map id and markers, the save holds every region code of
   that scenario, and a fresh load of it has the same static geography fingerprint (``geo_static_hash``:
   map id, state codes and every province's uid, kind, state, area and centre) as the save;
3. each marker is kept only if its region still exists in the save, its province is still in that region,
   and (for a capital) the region still belongs to the marker's country.
Anything else leaves the markers empty and returns a warning saying why, so the player sees the map is
missing its markers rather than silently getting markers from a different scenario.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"


def _candidates(map_id: str, data_dir: Path) -> list[tuple[Path, dict]]:
    out: list[tuple[Path, dict]] = []
    for p in sorted(data_dir.glob("*.json")):
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("geography"), dict):
            continue
        if raw["geography"].get("map_id") == map_id and raw.get("map_markers"):
            out.append((p, raw))
    return out


def restore_map_markers(state, data_dir: Path = DATA_DIR) -> tuple[list[dict], list[str]]:
    """Markers to put on a save that has none, and warnings. Does not change ``state``."""
    if not state.geo_map_id:
        return [], []  # map-less scenario (M1, 1957, 2035): there were never any markers
    region_codes = set(state.region_idx_to_code)
    matches: list[tuple[Path, dict]] = []
    for path, raw in _candidates(state.geo_map_id, data_dir):
        codes = {str(r.get("code")) for r in raw.get("regions", [])}
        if not codes <= region_codes:
            continue
        try:
            from game.core.engine import SimulationCore

            fresh = SimulationCore.load_scenario(str(path), seed=1).state
        except Exception:  # noqa: BLE001 - a scenario that no longer loads cannot vouch for the save
            continue
        if fresh.geo_static_hash and fresh.geo_static_hash == state.geo_static_hash:
            matches.append((path, raw))
    if not matches:
        return [], ["지도 표식 없음: 이 저장을 만든 시나리오를 확인할 수 없어 수도·항구 표식을 복원하지 않았습니다"
                    f" (지도 {state.geo_map_id})"]
    if len(matches) > 1:
        names = ", ".join(p.name for p, _ in matches)
        return [], [f"지도 표식 없음: 이 저장과 맞는 시나리오가 여럿이라({names}) 표식을 복원하지 않았습니다"]

    path, raw = matches[0]
    code_to_idx = {c: i for i, c in enumerate(state.region_idx_to_code)}
    prov_region = {int(u): int(r) for u, r in zip(state.province_uid.tolist(), state.province_region_id.tolist())}
    codes = list(state.country_idx_to_code)
    kept: list[dict] = []
    dropped = 0
    for m in raw.get("map_markers", []):
        if not isinstance(m, dict):
            continue
        r = code_to_idx.get(str(m.get("region")))
        ok = r is not None and prov_region.get(int(m.get("province_uid", -1))) == r
        if ok and m.get("kind") == "capital":
            owner = int(state.region_owner_country_id[r])
            ok = 0 <= owner < len(codes) and codes[owner] == m.get("owner")
        if ok:
            kept.append(dict(m))
        else:
            dropped += 1
    warnings = [f"지도 표식 {len(kept)}개를 원본 시나리오 {path.name}에서 복원했습니다(저장에 없던 표시 정보, 지리 지문 일치)"]
    if dropped:
        warnings.append(f"지도 표식 {dropped}개는 저장 이후 지역·소유가 바뀌어 복원하지 않았습니다")
    return kept, warnings
