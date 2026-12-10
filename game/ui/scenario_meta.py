"""Static scenario facts the UI needs before the first tick, and the A08 view-unlock rule.

Only static data comes from the scenario file (names, colours, map markers, whether a map is bound);
everything that changes during play still comes from the StateDiff.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from game.core.constants import LAYER_DEEP_SPACE, LAYER_GEO, LAYER_LEO
from game.renderer.picking import VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR

SPACE_AGE_ERA = 4  # TODO(balance): era from which known space nodes are shown even if none is explored yet
FLAG_EXPLORED = 1  # RendererFrameData.node_flags bit0
_VIEW_NODE_LAYERS = {VIEW_LAYER_ORBIT: (LAYER_LEO, LAYER_GEO), VIEW_LAYER_SOLAR: (LAYER_DEEP_SPACE,)}


@dataclass(frozen=True)
class ScenarioMeta:
    path: Path | None = None
    start_year: int = 0
    has_geography: bool = False
    country_names: dict[int, str] = field(default_factory=dict)  # country index -> name
    markers: tuple[dict, ...] = ()
    capitals: dict[int, tuple[float, float]] = field(default_factory=dict)  # country index -> (lat, lon)
    capital_regions: dict[int, str] = field(default_factory=dict)  # country index -> capital region code
    capital_province_uids: dict[int, int] = field(default_factory=dict)  # country index -> capital province uid


def read_scenario_meta(path: str | Path) -> ScenarioMeta:
    """ScenarioMeta of a scenario file; an unreadable file gives an empty meta (the game still starts)."""
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ScenarioMeta(path=p)
    countries = raw.get("countries", [])
    idx = {str(c.get("code", c.get("tag", ""))): i for i, c in enumerate(countries)}
    names = {i: str(c.get("name", c.get("code", ""))) for i, c in enumerate(countries)}
    markers = tuple(m for m in raw.get("map_markers", []) if isinstance(m, dict))
    capitals = {idx[m["owner"]]: (float(m["lat"]), float(m["lon"])) for m in markers
                if m.get("kind") == "capital" and m.get("owner") in idx}
    cap_regions = {idx[m["owner"]]: str(m["region"]) for m in markers
                   if m.get("kind") == "capital" and m.get("owner") in idx and "region" in m}
    cap_uids = {idx[m["owner"]]: int(m["province_uid"]) for m in markers
                if m.get("kind") == "capital" and m.get("owner") in idx and "province_uid" in m}
    return ScenarioMeta(p, int(raw.get("start_year", 0)), isinstance(raw.get("geography"), dict), names, markers, capitals,
                        cap_regions, cap_uids)


def view_unlocked(view_layer: int, node_layer: np.ndarray, node_flags: np.ndarray, era: int) -> bool:
    """A08: ORBIT/SOLAR open once their layer has a known node and the country can reach it.

    Reachable = a node of the layer is explored, or the era is the space age (the 1957 start: nothing
    explored yet, satellites are being raced for). Earth views are always open. In 1836 there are no
    space nodes at all, so both space views stay locked.
    """
    layers = _VIEW_NODE_LAYERS.get(int(view_layer))
    if layers is None:
        return True
    in_view = np.isin(node_layer, layers)
    if not in_view.any():
        return False
    return bool(((node_flags[in_view] & FLAG_EXPLORED) != 0).any() or int(era) >= SPACE_AGE_ERA)
