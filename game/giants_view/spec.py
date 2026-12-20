"""Load and check giants_spec.json; camera / sun frames in the body frame (pole = +Y)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import BODY_KEYS

# under assets/ so source runs and packaged builds (which bundle data/ and assets/) find it the same way
SPEC_FILE = Path(__file__).resolve().parents[2] / "assets" / "giants" / "giants_spec.json"
SCHEMA = "ets.m5d.giants_runtime/1"
BODY_INDEX = {k: i for i, k in enumerate(BODY_KEYS)}
RING_KIND = {None: 0, "saturn_concept": 1, "thin_set": 2}
MAX_BANDS = 12


class SpecError(ValueError):
    pass


def load_spec(path: Path | str = SPEC_FILE) -> dict:
    try:
        s = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SpecError(f"사양 파일을 읽을 수 없습니다: {exc}") from exc
    if s.get("schema") != SCHEMA:
        raise SpecError(f"사양 형식이 다릅니다 (필요: {SCHEMA})")
    bodies = s.get("bodies") or {}
    if tuple(bodies) != BODY_KEYS:
        raise SpecError("사양의 천체 목록은 목성·토성·천왕성·해왕성이어야 합니다")
    for k, b in bodies.items():
        if not 0.0 <= float(b["flattening"]) < 0.2:
            raise SpecError(f"{k}: 편평도 범위 밖")
        if not 0.0 <= float(b["obliquity_deg"]) <= 180.0:
            raise SpecError(f"{k}: 자전축 기울기 범위 밖")
        r = b.get("rings")
        if (r or {}).get("kind") not in RING_KIND:
            raise SpecError(f"{k}: 모르는 고리 종류")
        if r and r["kind"] == "thin_set" and not 0 < len(r["bands"]) <= MAX_BANDS:
            raise SpecError(f"{k}: 가는 고리는 1~{MAX_BANDS}개")
        if not b.get("rings") and b["rings_in_prior_concept"].get("drawn_here"):
            raise SpecError(f"{k}: 값이 없는 고리를 그리라고 되어 있습니다")
    return s


@dataclass(frozen=True, slots=True)
class Camera:
    """Observation camera around the body, in world axes (+Y = orbit normal). Presentation only."""

    yaw_deg: float = 0.0
    elevation_deg: float = 14.0
    distance: float = 12.5  # in equatorial radii

    @classmethod
    def default(cls, spec: dict) -> "Camera":
        v = spec["view"]
        return cls(0.0, float(v["camera_elevation_deg"]), float(v["camera_distance_eq_radii"]))

    def clamped(self, spec: dict) -> "Camera":
        lim = spec["camera_limits"]
        return Camera(
            float(self.yaw_deg) % 360.0,
            min(lim["elevation_max_deg"], max(lim["elevation_min_deg"], float(self.elevation_deg))),
            min(lim["distance_max_eq_radii"], max(lim["distance_min_eq_radii"], float(self.distance))),
        )


def _rot_z(deg: float) -> np.ndarray:
    a = math.radians(deg)
    return np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]])


def _rot_y(deg: float) -> np.ndarray:
    a = math.radians(deg)
    return np.array([[math.cos(a), 0.0, math.sin(a)], [0.0, 1.0, 0.0], [-math.sin(a), 0.0, math.cos(a)]])


def frames(spec: dict, key: str, cam: Camera) -> dict:
    """Eye, view axes and sun direction in the body frame (as tools/m5d_gas_giant_preview.view_frames, plus an
    interactive yaw). Physics: the pole is tilted from +Y by obliquity_deg. Presentation: pole_azimuth_deg turns
    that tilt about +Y, screen_roll_deg rolls the camera, yaw/elevation/distance place the camera."""
    body = spec["bodies"][key]
    view = spec["view"]
    pres = body.get("presentation", {})
    e, y = math.radians(cam.elevation_deg), math.radians(cam.yaw_deg)
    eye_w = cam.distance * np.array([math.sin(y) * math.cos(e), math.sin(e), math.cos(y) * math.cos(e)])
    fwd_w = -eye_w / np.linalg.norm(eye_w)
    right_w = np.cross(fwd_w, [0.0, 1.0, 0.0])
    right_w /= np.linalg.norm(right_w)
    up_w = np.cross(right_w, fwd_w)
    roll = math.radians(pres.get("screen_roll_deg", 0.0))
    right_w, up_w = (math.cos(roll) * right_w + math.sin(roll) * up_w,
                     -math.sin(roll) * right_w + math.cos(roll) * up_w)
    az, el = math.radians(view["sun_azimuth_deg"]), math.radians(view["sun_elevation_deg"])
    sun_w = np.array([math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)])
    w2b = (_rot_y(pres.get("pole_azimuth_deg", 0.0)) @ _rot_z(body["obliquity_deg"])).T
    return {"eye": w2b @ eye_w, "fwd": w2b @ fwd_w, "right": w2b @ right_w, "up": w2b @ up_w,
            "sun": w2b @ sun_w, "tan_half": math.tan(math.radians(view["fov_deg"]) / 2.0)}


def ring_params(spec: dict, key: str) -> dict:
    """Ring uniforms shared by the GPU and CPU paths (zeros when the body has no drawn ring)."""
    body = spec["bodies"][key]
    r = body.get("rings")
    pres = body.get("presentation", {})
    kind = RING_KIND[(r or {}).get("kind")]
    p = {"kind": kind, "r_in": 0.0, "r_out": 0.0, "v_clear": 0.0, "gap0": 0.0, "gap1": 0.0,
         "shadow": float((r or {}).get("shadow_on_planet", 0.0)), "opacity": float(pres.get("ring_opacity", 1.0)),
         "min_px": float(pres.get("ring_min_px", 1.0)), "colour": tuple(map(float, pres.get("ring_colour", (0.6, 0.6, 0.6)))),
         "n": 0, "band_r": [0.0] * MAX_BANDS, "band_w": [0.0] * MAX_BANDS, "band_a": [0.0] * MAX_BANDS}
    if kind == 1:
        p.update(r_in=float(r["inner_eq_radii"]), r_out=float(r["outer_eq_radii"]), v_clear=float(r["inner_clear_v"]),
                 gap0=float(r["gap_v"][0]), gap1=float(r["gap_v"][1]))
    elif kind == 2:
        bands = r["bands"]
        p["n"] = len(bands)
        for i, b in enumerate(bands):
            p["band_r"][i] = float(b["radius_eq_radii"])
            p["band_w"][i] = float(b["width_eq_radii"])
            p["band_a"][i] = float(b["weight"])
        p["r_in"] = min(b["radius_eq_radii"] for b in bands)
        p["r_out"] = max(b["radius_eq_radii"] for b in bands)
    return p


def marker_angle_deg(spec: dict, key: str, week: int) -> float:
    """Schematic angle on the solar view: concept phase + week x (Earth's 1.4 deg/week / period in years)."""
    m = spec["bodies"][key]["solar_marker"]
    rate = float(spec["solar_markers"]["earth_deg_per_week"]) / float(m["orbital_period_years"])
    return (float(m["phase_deg"]) + rate * int(week)) % 360.0
