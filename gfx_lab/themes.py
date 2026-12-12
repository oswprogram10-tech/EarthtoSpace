"""Read-only cartography adapter. All eight overlays are graphics fixtures."""

from functools import lru_cache
from pathlib import Path

import numpy as np

from game.geo.schema import KIND_CODE, KIND_LAND, GeoData
from game.themes.loader import ThemeRegistry
from game.themes.settings import DEFAULT_THEME_ID, MapThemeSettings

STYLES = Path(__file__).with_name("styles")
IDS = {
    "A": "gfx.copperplate",
    "B": "gfx.meridian",
    "C": "gfx.downlink",
    "D": "gfx.vector",
}
LENSES = (
    "Political",
    "Economy",
    "Population",
    "Resources",
    "Diplomacy",
    "Military",
    "Logistics",
    "Launch",
)
_LEGENDS = (
    "Modern admin groups / test only",
    "Market index / teal 0 to gold 100",
    "Density index / teal 0 to gold 100",
    "Abundance / teal 0 to gold 100",
    "Relations / red -1 to green +1",
    "Supply index / teal 0 to gold 100",
    "Capacity used / teal 0 to gold 100%",
    "Latitude / teal 1.0x to gold 1.4x",
)


@lru_cache(maxsize=1)
def registry() -> ThemeRegistry:
    """Use the product validator and fallback, isolated from installed player add-ons."""
    return ThemeRegistry(user_dir=STYLES)


def get_theme(era: int, pinned: str = "auto") -> dict:
    """A-D override the era. Unknown keys and unavailable packages use the antique fallback."""
    themes = registry()
    settings = (
        MapThemeSettings()
        if pinned == "auto"
        else MapThemeSettings("fixed", IDS.get(pinned, "gfx.missing"))
    )
    style, reason = themes.resolve_for_era(era, settings)
    key = next((k for k, tid in IDS.items() if tid == style.theme_id), "A")
    if style.theme_id == DEFAULT_THEME_ID:
        reason = reason or f"No lab style for era {era}"
    return {
        "key": key,
        "name": "Antique" if reason else style.display_name,
        "fallback": reason,
        "land": style.unowned_land[:3],
        "ocean": style.ocean[:3],
        "deep": style.ocean_deep[:3],
        "ink": style.country_border[:3],
        "accent": style.selection[:3],
        "font": style.font_family,
        "coast": style.coast_line[:3],
        "sky": style.atmosphere[:3],
        "river": style.river[:3],
        "border_px": style.country_border_px,
        "tint": style.owner_tint_strength,
        "lod": style.lod,
    }


def legend(lens: int) -> str:
    if not 0 <= lens < len(LENSES):
        raise ValueError(f"Unknown lens {lens}")
    return _LEGENDS[lens]


def _admin_groups(geo: GeoData) -> np.ndarray:
    # Modern Natural Earth administrative units for line and tint tests, never owners.
    names = [
        p.get("adm0") or p["state_code"]
        for p in geo.raw["provinces"]
        if p["kind"] == KIND_LAND
    ]
    ids = np.zeros(geo.n_provinces, dtype=np.int32)
    ids[geo.province_kind == KIND_CODE[KIND_LAND]] = (
        np.unique(names, return_inverse=True)[1] + 1
    )
    return ids


def _political(geo: GeoData, groups: np.ndarray) -> np.ndarray:
    """Avoid same-colour neighbours without random state or mutable ownership tables."""
    paints = np.array(
        [
            [194, 110, 86],
            [114, 158, 134],
            [221, 177, 93],
            [119, 154, 182],
            [180, 143, 168],
            [162, 171, 92],
            [211, 149, 114],
            [104, 168, 172],
        ],
        dtype=np.float32,
    )
    adjacent = [set() for _ in range(int(groups.max()) + 1)]
    a = np.repeat(groups, np.diff(geo.neighbor_ptr))
    b = groups[geo.neighbor_idx]
    for i, j in zip(a, b):
        if i and j and i != j:
            adjacent[i].add(j)
    # Use the most distinct available tint at each step. Rotate the tie-break
    # so separate landmasses do not all start with the same colour.
    distance = np.linalg.norm(paints[:, None, :] - paints[None, :, :], axis=2)
    colors = np.full(len(adjacent), -1, dtype=int)
    for i in sorted(range(1, len(adjacent)), key=lambda n: -len(adjacent[n])):
        used = [colors[j] for j in adjacent[i] if colors[j] >= 0]
        options = [(i + k) % len(paints) for k in range(len(paints))]
        colors[i] = (
            max(options, key=lambda k: distance[k, used].min()) if used else options[0]
        )
    return paints[colors[groups]]


def lens_table(geo: GeoData, lens: int) -> np.ndarray:
    """Dense province -> RGB and border group, for RGBA32F. Upload on lens changes only."""
    if not 0 <= lens < len(LENSES):
        raise ValueError(f"Unknown lens {lens}")
    groups = _admin_groups(geo)
    table = np.zeros((geo.n_provinces, 4), dtype=np.float32)
    table[:, 3] = groups
    if lens == 0:
        rgb = _political(geo, groups)
    else:
        if lens == 7:
            # Representative value at each anchor. The globe can interpolate by fragment latitude.
            t = np.cos(np.deg2rad(geo.province_latlon[:, 0].astype(np.float64)))
        else:
            # Synthetic indices with no simulation, ownership or historical interpretation.
            key = groups if lens == 4 else geo.province_state_idx
            t = ((key * (29 + 6 * lens) + 19 * lens) % 101) / 100
        if lens == 4:
            # Warm neutral midpoint distinguishes neutral relations from hostile and friendly.
            rgb = np.array(
                [
                    np.interp(t, [0, 0.5, 1], stops)
                    for stops in ([203, 228, 42], [71, 216, 155], [71, 187, 112])
                ]
            ).T
        else:
            rgb = [39, 105, 131] + t[:, None] * np.array([216, 105, -17])
    table[:, :3] = rgb / 255
    table[groups == 0] = 0
    return table
