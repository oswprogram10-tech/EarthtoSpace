"""Level of detail with hysteresis, over assets that may be missing.

Levels are chosen by projected size in pixels (radius of a body, or the screen size of a site patch). A level
is entered when the size goes above ``enter[k]`` and left only when it falls below ``enter[k] * (1 - h)``, so
a camera hovering at a threshold does not flip every frame. The chosen level is then resolved against the
assets that exist: a missing level steps down to the next coarser one that exists; when none exists the
answer is LEGACY and the caller shows the existing renderer instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field

LEGACY = -1


@dataclass
class LodSelector:
    enter: tuple[float, ...]  # px thresholds, increasing: level k+1 entered above enter[k]
    hysteresis: float = 0.15  # TODO(balance): presentation
    level: int = 0
    changes: int = 0

    def __post_init__(self) -> None:
        if any(b <= a for a, b in zip(self.enter, self.enter[1:])):
            raise ValueError("LOD thresholds must increase")
        if not 0.0 <= self.hysteresis < 1.0:
            raise ValueError("hysteresis must be in [0, 1)")

    @property
    def max_level(self) -> int:
        return len(self.enter)

    def update(self, size_px: float) -> int:
        lv = self.level
        while lv < self.max_level and size_px > self.enter[lv]:
            lv += 1
        while lv > 0 and size_px < self.enter[lv - 1] * (1.0 - self.hysteresis):
            lv -= 1
        if lv != self.level:
            self.changes += 1
            self.level = lv
        return lv

    def reset(self, size_px: float) -> int:
        """Jump straight to the level for this size (a new view), without counting a change."""
        lv = 0
        while lv < self.max_level and size_px > self.enter[lv]:
            lv += 1
        self.level = lv
        return lv


@dataclass
class AssetLevels:
    """Which levels of one asset exist. ``available[k]`` is True when level k can be drawn."""

    available: tuple[bool, ...]
    notes: dict = field(default_factory=dict)

    def resolve(self, wanted: int) -> int:
        k = min(wanted, len(self.available) - 1)
        while k >= 0:
            if self.available[k]:
                return k
            k -= 1
        return LEGACY


def projected_radius_px(radius: float, distance: float, fov_y_deg: float, height_px: int) -> float:
    """Screen radius of a sphere of ``radius`` seen from ``distance`` (centre), vertical fov, viewport height."""
    import math

    if distance <= radius:
        return float(height_px)
    ang = math.asin(min(1.0, radius / distance))
    return float(math.tan(ang) / math.tan(math.radians(fov_y_deg) * 0.5) * height_px * 0.5)
