"""M5-D opt-in detail map (default OFF).

The detail map is a separate view with its own camera: it is entered and left only through an explicit
button ("상세 지도(시험)" / "지구본으로 돌아가기"), never through the globe's zoom or distance. The globe
never imports this package's data, GPU or view modules, so zooming the globe in creates, loads and draws
no detail object.

Switch: EARTHTOSPACE_DETAIL_MAP=1 (anything else, or unset, keeps it off).
Data (local only, built by tools/m5d_detail_kit.py and tools/m5d_detail_map.py from the user's approved
originals and SHA-locked terrain tiles; nothing of it is committed):
    EARTHTOSPACE_DETAIL_SCENES (default local_data/m5d_detail_scenes)
    EARTHTOSPACE_DETAIL_KIT    (default local_data/m5d_detail_kit)
This module imports nothing heavy: it only reads the switch and resolves paths.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV = "EARTHTOSPACE_DETAIL_MAP"
ENV_SCENES = "EARTHTOSPACE_DETAIL_SCENES"
ENV_KIT = "EARTHTOSPACE_DETAIL_KIT"
_ROOT = Path(__file__).resolve().parents[3]
# The only scenes built before states_by_year existed (tools/m5d_detail/states_1836.json): id -> (state, region uid)
PILOTS = {"jeolla_beopseongpo": ("hist1836.JOS_JEOLLA", 1019078490),
          "gangwon_jeongseon": ("hist1836.JOS_GANGWON", 1454598767),
          "gyeonggi_anseong": ("hist1836.JOS_GYEONGGI", 2082423381)}


def enabled() -> bool:
    return os.environ.get(ENV, "").strip() == "1"


def scenes_dir() -> Path:
    p = os.environ.get(ENV_SCENES, "")
    return Path(p) if p else _ROOT / "local_data" / "m5d_detail_scenes"


def kit_dir() -> Path:
    p = os.environ.get(ENV_KIT, "")
    return Path(p) if p else _ROOT / "local_data" / "m5d_detail_kit"


def scene_ids_by_state() -> dict[str, str]:
    """state code -> scene id for scenes whose JSON and terrain files are present. Cheap: reads one small
    summary JSON; loads no scene, model or GPU object."""
    import json

    d = scenes_dir()
    s = d / "summary.json"
    if not s.is_file():
        return {}
    try:
        data = json.loads(s.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for sid, v in sorted(data.get("states", {}).items()):
        if (d / f"{sid}.json").is_file() and (d / f"{sid}_terrain.npz").is_file():
            out[str(v["state"])] = sid
    return out


def scene_ids_for(year: int) -> dict[str, str]:
    """state code -> scene id for a scenario year. The 1836 pilots come from summary.json; world scenes
    (tools/m5d_detail_world.py) from summary_world.json, each only for the years it lists. Same cost as above."""
    import json

    out = {}
    if int(year) == 1836:  # summary.json holds the old format: only the reviewed pilots, by exact id and state
        out = {c: sid for c, sid in scene_ids_by_state().items() if PILOTS.get(sid, ("",))[0] == c}
    d = scenes_dir()
    try:
        data = json.loads((d / "summary_world.json").read_text(encoding="utf-8"))
        rows = [(sid, str(v["states_by_year"].get(str(int(year)), ""))) for sid, v in sorted(data["regions"].items())]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return out  # none built, or unreadable: the reviewed pilots stay available
    for sid, code in rows:
        if code and code not in out and (d / f"{sid}.json").is_file() and (d / f"{sid}_terrain.npz").is_file():
            out[code] = sid
    return out
