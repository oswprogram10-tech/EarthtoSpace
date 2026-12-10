"""Zoom level of detail with hysteresis and the label candidates of each level (design v4.1 9.8.2).

Levels: 0 countries/continents, 1 states, 2 provinces, 3 facilities. Facility markers come from
real buildings and anchors (M4-2+); level 3 shows province labels until then.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.geo.schema import GeoData
from game.themes.style import LodRules


class LodTracker:
    def __init__(self, rules: LodRules) -> None:
        self.rules = rules
        self.level: int | None = None

    def set_rules(self, rules: LodRules) -> None:
        self.rules = rules

    def level_without_memory(self, distance: float) -> int:
        lvl = 0
        while lvl < 3 and distance < self.rules.enter[lvl]:
            lvl += 1
        return lvl

    def update(self, distance: float) -> int:
        if self.level is None:
            self.level = self.level_without_memory(distance)
            return self.level
        lvl = self.level
        e, h = self.rules.enter, self.rules.hysteresis
        while lvl < 3 and distance < e[lvl]:
            lvl += 1
        while lvl > 0 and distance > e[lvl - 1] * (1.0 + h):
            lvl -= 1
        self.level = lvl
        return lvl


@dataclass(frozen=True, slots=True)
class Label:
    text: str
    lat: float
    lon: float
    kind: str  # "country" | "state" | "province"
    weight: float  # area; larger labels are placed first


def _vector_mean(lat: np.ndarray, lon: np.ndarray, w: np.ndarray) -> tuple[float, float]:
    la, lo = np.deg2rad(lat), np.deg2rad(lon)
    v = np.stack([np.cos(la) * np.sin(lo), np.sin(la), np.cos(la) * np.cos(lo)], axis=1) * w[:, None]
    s = v.sum(axis=0)
    n = float(np.linalg.norm(s))
    if n == 0.0:
        return float(lat[0]), float(lon[0])
    s /= n
    return float(np.degrees(np.arcsin(s[1]))), float(np.degrees(np.arctan2(s[0], s[2])))


class LabelIndex:
    """Precomputed label points of one map; country labels follow the current owners."""

    def __init__(self, geo: GeoData, use_korean: bool = True) -> None:
        self.geo = geo
        names = geo.raw.get("provinces", [])
        self.province_names = tuple(
            (p.get("name_ko") or p.get("name") or "") if use_korean else (p.get("name") or "") for p in names
        )
        lat = geo.province_latlon[:, 0].astype(np.float64)
        lon = geo.province_latlon[:, 1].astype(np.float64)
        area = geo.province_area_km2
        land = geo.province_kind == 0
        self.province_labels = [
            Label(self.province_names[d], float(lat[d]), float(lon[d]), "province", float(area[d]))
            for d in np.flatnonzero(land).tolist()
        ]
        st_rows = geo.raw.get("states", [])
        self.state_labels = []
        for s, row in enumerate(st_rows):
            mem = np.flatnonzero(geo.province_state_idx == s)
            if mem.size == 0:
                continue
            la, lo = _vector_mean(lat[mem], lon[mem], area[mem])
            text = (row.get("name_ko") or row.get("name") or "") if use_korean else (row.get("name") or "")
            self.state_labels.append(Label(text, la, lo, "state", float(area[mem].sum())))
        self._lat, self._lon, self._area = lat, lon, area

    def country_labels(self, province_region_index: np.ndarray, region_owner: np.ndarray, owner_names: dict[int, str],
                       homes: dict[int, int] | None = None) -> list[Label]:
        """One label per owner, on its home block: the land-connected block holding its capital province
        (homes: owner -> dense index), else its largest block. Never the mean over overseas parts."""
        if province_region_index.shape[0] != self.geo.n_provinces or region_owner.size == 0:
            return []
        reg = province_region_index
        owner = np.where(reg >= 0, region_owner[np.clip(reg, 0, region_owner.shape[0] - 1)], -1)
        out = []
        for c in sorted(set(owner[owner >= 0].tolist())):
            mem = self._home_block(np.flatnonzero(owner == c), (homes or {}).get(int(c), -1))
            la, lo = _vector_mean(self._lat[mem], self._lon[mem], self._area[mem])
            out.append(Label(owner_names.get(int(c), f"#{c}"), la, lo, "country", float(self._area[mem].sum())))
        return out

    def _home_block(self, mem: np.ndarray, home: int) -> np.ndarray:
        if mem.size <= 1:
            return mem
        ptr, nbr = self.geo.neighbor_ptr, self.geo.neighbor_idx
        inside = set(mem.tolist())
        seen: set[int] = set()
        best, best_area = mem, -1.0
        for start in mem.tolist():  # ascending dense order -> deterministic
            if start in seen:
                continue
            comp, stack = [], [start]
            seen.add(start)
            while stack:
                d = stack.pop()
                comp.append(d)
                for n in nbr[ptr[d]:ptr[d + 1]].tolist():
                    if n in inside and n not in seen:
                        seen.add(n)
                        stack.append(n)
            arr = np.array(sorted(comp), dtype=np.int64)
            if home in comp:
                return arr
            a = float(self._area[arr].sum())
            if a > best_area:
                best, best_area = arr, a
        return best

    def candidates(self, level: int, rules: LodRules, province_region_index: np.ndarray, region_owner: np.ndarray,
                   owner_names: dict[int, str], homes: dict[int, int] | None = None) -> list[Label]:
        out: list[Label] = []
        if level in rules.show_country_labels:
            out += self.country_labels(province_region_index, region_owner, owner_names, homes)
        if level in rules.show_state_labels:
            out += self.state_labels
        if level in rules.show_province_labels:
            out += self.province_labels
        return sorted(out, key=lambda lb: (-{"country": 3, "state": 2, "province": 1}[lb.kind], -lb.weight, lb.text))
