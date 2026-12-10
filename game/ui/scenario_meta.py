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
    start_year: int = 0  # 0 = unknown (unreadable file); a file without one starts in 2035, as the loader does
    has_geography: bool = False
    country_names: dict[int, str] = field(default_factory=dict)  # country index -> name
    markers: tuple[dict, ...] = ()
    capitals: dict[int, tuple[float, float]] = field(default_factory=dict)  # country index -> (lat, lon)
    capital_regions: dict[int, str] = field(default_factory=dict)  # country index -> capital region code
    capital_province_uids: dict[int, int] = field(default_factory=dict)  # country index -> capital province uid
    short_names: dict[int, str] = field(default_factory=dict)  # M42-011: country index -> short name (labels)


def read_scenario_meta(path: str | Path) -> ScenarioMeta:
    """ScenarioMeta of a scenario file; an unreadable file gives an empty meta (the game still starts)."""
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ScenarioMeta(path=p)
    countries = raw.get("countries", [])
    codes = [str(c.get("code", c.get("tag", ""))) for c in countries]
    names = [str(c.get("name", c.get("code", ""))) for c in countries]
    shorts = [str(c.get("short_name") or n) for c, n in zip(countries, names)]
    return _build_meta(p, int(raw.get("start_year", 2035)), isinstance(raw.get("geography"), dict), codes, names,
                       raw.get("map_markers", []), shorts)


def scenario_meta_from_snapshot(snap) -> ScenarioMeta:
    """ScenarioMeta of a running or loaded game (M42-010).

    Built from the StateSnapshot, so a save from another scenario brings its own start year, names and
    markers. Names come from the state, so a country created by independence is named too.
    """
    codes = list(snap.country_codes)
    names = list(snap.country_display_names)
    names += codes[len(names):]  # a state without display names shows its codes
    shorts = list(snap.country_short_names)
    shorts += names[len(shorts):]  # a save without short names uses the full ones
    has_geo = int(snap.province_uids.shape[0]) > 0
    return _build_meta(None, int(snap.start_year), has_geo, codes, names, snap.map_markers, shorts)


def _build_meta(p: Path | None, start_year: int, has_geo: bool, codes: list[str], names: list[str],
                raw_markers, shorts: list[str]) -> ScenarioMeta:
    idx = {c: i for i, c in enumerate(codes)}
    names = {i: n for i, n in enumerate(names)}
    short_names = {i: n for i, n in enumerate(shorts)}
    markers = tuple(dict(m) for m in raw_markers if isinstance(m, dict))
    capitals = {idx[m["owner"]]: (float(m["lat"]), float(m["lon"])) for m in markers
                if m.get("kind") == "capital" and m.get("owner") in idx}
    cap_regions = {idx[m["owner"]]: str(m["region"]) for m in markers
                   if m.get("kind") == "capital" and m.get("owner") in idx and "region" in m}
    cap_uids = {idx[m["owner"]]: int(m["province_uid"]) for m in markers
                if m.get("kind") == "capital" and m.get("owner") in idx and "province_uid" in m}
    return ScenarioMeta(p, int(start_year), bool(has_geo), names, markers, capitals, cap_regions, cap_uids, short_names)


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
