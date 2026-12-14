"""ETS-M4-SPLIT-STATE-01: build the isolated synthetic fixture (map + scenario + era layer).

Real Rhineland-Palatinate data holds no evidence-backed two-country StateRegion, so the structure is run
on a synthetic map (game.geo.fixtures) and a synthetic scenario (tools/bench_scale.make_scenario, the
2035 template economy). Every source in the layer is SYNTHETIC; nothing here is a historical claim.

    python tools/ets_m4_split_state_01_fixture.py            # writes data/candidates/ets_m4_split_state_01/

Layout (synthetic map 8x4 provinces; state ST_r_W = uids r*8+1..r*8+4, ST_r_E = r*8+5..r*8+8):
- ST_0_W  two countries: uids 1,2 -> C000 region "state_00000"; uid 3 -> C001 region "state_00002";
          uid 4 no play region, layer DISPUTED between C000 and C001
- ST_1_W  one country: uids 9..12 -> C000 region "state_00001"; layer: 9 COUNTRY C000 (confirmed),
          10 UNKNOWN_MIXED (one shape, two polities: split candidate), 11 COUNTRY C001 (conflict with
          the play region owner), 12 no record (scenario only)
- ST_0_E  one country: uids 5..8 -> C001 region "state_00003"; layer: uid 5 recorded twice
          (duplicate), uid 6 records the wrong play region (mismatch)
- every other land province: no play region, no record (missing data)
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from game.geo.fixtures import write_synthetic_geo  # noqa: E402

OUT = ROOT / "data" / "candidates" / "ets_m4_split_state_01"
SRC = "SYN_FIXTURE"


def _row(geo, uid: int, **kw) -> dict:
    d = int(geo.dense_of([uid])[0])
    row = {"uid": uid, "code": geo.province_codes[d], "name": geo.province_names[d], "presence_complete": True,
           "effective_control": "UNKNOWN", "claims": "UNKNOWN"}
    row.update(kw)
    return row


def build(out: Path = OUT) -> Path:
    import bench_scale

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    geo = write_synthetic_geo(out / "geo")
    sc = bench_scale.make_scenario(4, 2, True)  # regions state_00000..3; 0,1 -> C000, 2,3 -> C001
    sc["scenario_id"] = "ets_m4_split_state_01_fixture"
    sc["_comment"] = "ETS-M4-SPLIT-STATE-01 synthetic fixture (isolated candidate, not a game scenario)"
    sc["geography"] = {
        "map_id": geo.map_id,
        "geo_dir": "geo",
        "region_provinces": {
            "state_00000": [1, 2],
            "state_00001": [9, 10, 11, 12],
            "state_00002": [3],
            "state_00003": [5, 6, 7, 8],
        },
    }
    (out / "scenario.json").write_text(json.dumps(sc, ensure_ascii=False, indent=1), encoding="utf-8")

    ent = lambda i, c: {"id": i, "name": i, "name_ko": i, "sovereign": c, "scenario_country": c, "evidence": [SRC]}  # noqa: E731
    layer = {
        "schema": "ets.era_map_pilot.v1",
        "task_id": "ETS-M4-SPLIT-STATE-01",
        "sample": "합성 fixture (실제 역사 자료 아님)",
        "reference_date": "fixture",
        "scenario_file": "data/candidates/ets_m4_split_state_01/scenario.json",
        "scenario_start_year": int(sc["start_year"]),
        "map_id": geo.map_id,
        "status": "fixture",
        "inactive_reason_ko": "합성 구조 시험용. 공식 지도·시나리오에 적용하지 않는다.",
        "policy": {"geometry": "existing_province_uid_only", "new_coordinates": False, "new_uids": False,
                   "changes_play_regions": False, "changes_ownership": False,
                   "changes_markets_population_saves": False},
        "sources": [{"id": SRC, "class": "SYNTHETIC", "title": "synthetic fixture (no historical meaning)"}],
        "entities": [ent("SYN_A", "C000"), ent("SYN_B", "C001")],
        "provinces": [
            _row(geo, 4, play_region=None, present_entities=["SYN_A", "SYN_B"], legal_attribution="DISPUTED",
                 claims="DISPUTED", claimants=["C000", "C001"], presence_complete=False),
            _row(geo, 9, play_region="state_00001", present_entities=["SYN_A"], legal_attribution="COUNTRY",
                 attributed_country="C000", attribution_evidence=[SRC], shape_matches_boundary=True),
            _row(geo, 10, play_region="state_00001", present_entities=["SYN_A", "SYN_B"],
                 legal_attribution="UNKNOWN_MIXED", effective_control="UNKNOWN_MIXED"),
            _row(geo, 11, play_region="state_00001", present_entities=["SYN_B"], legal_attribution="COUNTRY",
                 attributed_country="C001", attribution_evidence=[SRC], shape_matches_boundary=True),
            _row(geo, 5, play_region="state_00003", present_entities=["SYN_B"], legal_attribution="UNKNOWN"),
            _row(geo, 5, play_region="state_00003", present_entities=["SYN_A"], legal_attribution="UNKNOWN"),
            _row(geo, 6, play_region="state_00002", present_entities=["SYN_B"], legal_attribution="UNKNOWN"),
        ],
        "r03_a_units": [],
        "missing_data": [],
    }
    (out / "layer.json").write_text(json.dumps(layer, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(build())
