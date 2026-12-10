"""M4-1 map style contract (docs/m4_1_plan.md section 4).

``MapStyle`` is the resolved presentation the renderer reads. The theme loader (game/themes) builds
it from a declarative theme package; the renderer only reads it. Every field has a default, so a
theme may omit anything and an empty style draws the built-in antique look. Colors are linear 0..1
RGBA tuples. Styles never change simulation results, unlock rules or what information is visible.

Only the theme work stream may ADD fields here (each with a default); nobody renames or removes one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

RGBA = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class LensPalette:
    """Shared meaning colors for lenses. Themes may retint within contrast limits, never re-mean."""

    good: RGBA = (0.20, 0.55, 0.25, 1.0)
    warn: RGBA = (0.85, 0.60, 0.10, 1.0)
    bad: RGBA = (0.75, 0.15, 0.12, 1.0)
    neutral: RGBA = (0.55, 0.52, 0.47, 1.0)
    no_data: RGBA = (0.40, 0.40, 0.40, 1.0)
    ramp_low: RGBA = (0.93, 0.89, 0.78, 1.0)
    ramp_high: RGBA = (0.36, 0.17, 0.07, 1.0)


@dataclass(frozen=True, slots=True)
class LodRules:
    """Camera-distance LOD thresholds (in globe radii from the surface) with hysteresis.

    Level 0 continents/countries, 1 states, 2 provinces, 3 facilities. Entering level k+1 happens
    below ``enter[k]``; leaving back to k happens above ``enter[k] * (1 + hysteresis)``.
    """

    enter: tuple[float, float, float] = (1.6, 0.6, 0.18)
    hysteresis: float = 0.12
    show_country_labels: tuple[int, ...] = (0, 1)
    show_state_labels: tuple[int, ...] = (1, 2)
    show_province_labels: tuple[int, ...] = (2, 3)


@dataclass(frozen=True, slots=True)
class MapStyle:
    theme_id: str = "builtin.antique"
    display_name: str = "고지도 (기본)"
    # Surface
    paper: RGBA = (0.91, 0.85, 0.71, 1.0)
    ocean: RGBA = (0.70, 0.76, 0.72, 1.0)
    ocean_deep: RGBA = (0.55, 0.63, 0.62, 1.0)
    lake: RGBA = (0.66, 0.74, 0.72, 1.0)
    unowned_land: RGBA = (0.84, 0.78, 0.63, 1.0)
    owner_tint_strength: float = 0.55  # 0 = paper only, 1 = full owner color
    # Lines
    coast_line: RGBA = (0.24, 0.18, 0.12, 1.0)
    country_border: RGBA = (0.30, 0.14, 0.10, 1.0)
    state_border: RGBA = (0.36, 0.28, 0.20, 0.85)
    province_border: RGBA = (0.42, 0.36, 0.28, 0.45)
    country_border_px: float = 2.0
    state_border_px: float = 1.2
    province_border_px: float = 0.7
    river: RGBA = (0.35, 0.45, 0.50, 0.8)
    selection: RGBA = (0.72, 0.52, 0.12, 1.0)
    hover: RGBA = (0.95, 0.85, 0.45, 0.6)
    # Background / space around the globe
    background: RGBA = (0.16, 0.13, 0.10, 1.0)
    atmosphere: RGBA = (0.85, 0.80, 0.65, 0.25)
    # Text
    font_family: str = "Georgia"
    font_family_fallback: str = "Malgun Gothic"
    label_color: RGBA = (0.20, 0.14, 0.09, 1.0)
    label_halo: RGBA = (0.93, 0.88, 0.76, 0.85)
    country_label_pt: float = 14.0
    state_label_pt: float = 10.0
    province_label_pt: float = 8.0
    # Optional texture asset paths (absolute after the loader resolves them); "" = none
    paper_texture: str = ""
    hatching_texture: str = ""
    lod: LodRules = field(default_factory=LodRules)
    lens: LensPalette = field(default_factory=LensPalette)


DEFAULT_STYLE = MapStyle()
