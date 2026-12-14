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


def layer_key_for_identity(identity) -> tuple[str, str] | None:
    """Which registered (layer, scenario) pair a game uses; separate from the map key, because one map can
    carry different layers (e.g. the official map with and without the 1836 pilot). None = no layer."""
    from game.ui.map_identity import KIND_FIXTURE, KIND_OFFICIAL

    if not enabled() or identity is None:
        return None
    if identity.kind == KIND_FIXTURE:
        return str(FIXTURE_LAYER), str(FIXTURE_SCENARIO)
    if identity.kind == KIND_OFFICIAL and identity.start_year == 1836:
        return str(PILOT_1836_LAYER), str(Path("data") / "scenario_1836.json")
    return None


def load_layer_for_identity(identity):
    """(layer or None, Korean message) for the map a game is drawn on (game.ui.map_identity).

    The layer and the scenario it is checked against are registered files in this repository, chosen by
    the identified map and start year, never by a save's name or path. Off: (None, ""). Never raises."""
    if not enabled():
        return None, ""
    if identity is None:
        return None, "분할 주 후보: 지도를 확인하지 못해 레이어를 쓰지 않습니다."
    key = layer_key_for_identity(identity)
    if key is None:
        return None, "분할 주 후보: 이 게임에는 시대별 레이어가 없습니다."
    layer_rel, scen_rel = Path(key[0]), Path(key[1])
    try:
        from game.geo.era_map_pilot import inspect_layer
        from game.geo.schema import load_geo

        scenario = json.loads((REPO_ROOT / scen_rel).read_text(encoding="utf-8"))
        layer = inspect_layer(REPO_ROOT / layer_rel, load_geo(identity.geo_dir, check_pixels=False)[0], scenario)
    except Exception as exc:  # candidate only: report, keep the game running unchanged
        return None, f"분할 주 후보 레이어를 읽지 못했습니다: {type(exc).__name__}: {exc}"
    return layer, f"분할 주 후보 켜짐: {(REPO_ROOT / layer_rel).name} (문제 {len(layer.issues)}건)"
