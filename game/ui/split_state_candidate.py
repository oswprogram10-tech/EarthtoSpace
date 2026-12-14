"""ETS-M4-SPLIT-STATE-01 isolated candidate switch for the UI.

Off unless the environment variable ``ETS_SPLIT_STATE_CANDIDATE`` is ``1``. When off, the scenario list,
the region inspector and every scenario behave exactly as before. When on:

- the scenario dialog also lists the synthetic fixture scenario (data/candidates/ets_m4_split_state_01);
- the region inspector shows a read-only "상위 지리 주" section built from the snapshot and an era layer
  (the fixture layer for the fixture scenario, the inactive Rhineland-Palatinate pilot for 1836).
Nothing is written to the simulation; the layer is only read.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ENV_VAR = "ETS_SPLIT_STATE_CANDIDATE"
REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = Path("data") / "candidates" / "ets_m4_split_state_01"
FIXTURE_SCENARIO = FIXTURE_DIR / "scenario.json"
FIXTURE_LAYER = FIXTURE_DIR / "layer.json"
PILOT_1836_LAYER = Path("data") / "history" / "1836" / "map_pilot" / "ets_p0_map_pilot_01.json"
FIXTURE_LABEL = "후보 ETS-M4-SPLIT-STATE-01: 분할 주 합성 표본 (격리 시험용)"


def enabled() -> bool:
    return os.environ.get(ENV_VAR, "") == "1"


def _resolve(rel: Path, near: Path | None = None) -> Path:
    for base in ([near] if near is not None else []) + [REPO_ROOT]:
        cand = (base / rel)
        if cand.exists():
            return cand
    return REPO_ROOT / rel


def fixture_scenario_path(data_dir: Path | None = None) -> Path:
    """The fixture scenario next to the given data/ folder (or in the repository)."""
    near = data_dir.parent if data_dir is not None else None
    return _resolve(FIXTURE_SCENARIO, near)


def layer_path_for(scenario_path: str | Path) -> Path | None:
    """The era layer the candidate view uses for this scenario, or None (no view)."""
    p = Path(scenario_path).resolve()
    if p.name == FIXTURE_SCENARIO.name and p.parent.name == FIXTURE_DIR.name:
        return p.parent / FIXTURE_LAYER.name
    if p.name == "scenario_1836.json":
        return _resolve(PILOT_1836_LAYER, p.parent.parent)
    return None


def globe_geo_dir(scenario_path: str | Path) -> Path | None:
    """The fixture's synthetic map folder when the candidate is on and the fixture scenario is open."""
    if not enabled():
        return None
    p = Path(scenario_path).resolve()
    if p.name == FIXTURE_SCENARIO.name and p.parent.name == FIXTURE_DIR.name and (p.parent / "geo").is_dir():
        return p.parent / "geo"
    return None


def load_layer_for(scenario_path: str | Path):
    """(layer or None, Korean message). Only when the candidate is enabled; never raises."""
    if not enabled():
        return None, ""
    lp = layer_path_for(scenario_path)
    if lp is None or not lp.is_file():
        return None, "분할 주 후보: 이 시나리오에는 시대별 레이어가 없습니다."
    try:
        from game.geo.era_map_pilot import inspect_layer
        from game.geo.regions import _resolve_geo_dir
        from game.geo.schema import load_geo

        sp = Path(scenario_path)
        scenario = json.loads(sp.read_text(encoding="utf-8"))
        geo_dir = _resolve_geo_dir(str((scenario.get("geography") or {}).get("geo_dir", "assets/maps/earth")), sp)
        layer = inspect_layer(lp, load_geo(geo_dir, check_pixels=False)[0], scenario)
    except Exception as exc:  # candidate only: report, keep the game running unchanged
        return None, f"분할 주 후보 레이어를 읽지 못했습니다: {type(exc).__name__}: {exc}"
    return layer, f"분할 주 후보 켜짐: {lp.name} (문제 {len(layer.issues)}건)"
