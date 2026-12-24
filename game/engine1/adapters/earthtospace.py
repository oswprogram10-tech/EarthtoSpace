"""EarthtoSpace adapter: scene, assets, time and site props for the Engine 1.0 foundation (display only).

Inputs, all read-only:
* assets/engine1/earthtospace_scene.json: presentation orbits, radii, sites, Korean labels;
* assets/giants/giants_spec.json: Saturn's ring radii, gap and colour (the existing giants view's values);
* existing visual assets: assets/maps/earth/earth_provinces.png (land/sea), assets/maps/moon lola8 heights;
  every file is checked against the checksum its own manifest already records;
* optionally the dated sky (adapters/dated_sky.py: real positions and rotations instead of those orbits);
* the game's StateSnapshot (week, region names, buildings of the Shackleton region) through ``read_snapshot``.
It never sends a Command and never writes anything.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from ..assets import AssetStore, Provider
from ..scene import BodySpec, Orbit, Prop, RingSpec, Scene, SiteSpec

ROOT = Path(__file__).resolve().parents[3]
SCENE_FILE = ROOT / "assets/engine1/earthtospace_scene.json"
GIANTS_FILE = ROOT / "assets/giants/giants_spec.json"
EARTH_GEO = ROOT / "assets/maps/earth/earth_geo.json"
EARTH_IDS = ROOT / "assets/maps/earth/earth_provinces.png"
MOON_DIR = ROOT / "assets/maps/moon"
DAY = 86400.0
UID_SEA_MIN = 0x800000  # game.geo.schema: sea 0x800000.., lake 0xC00000..


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_spec(path: Path = SCENE_FILE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _rings_from(ref: str) -> RingSpec | None:
    file, _, key = ref.partition("#")
    spec = json.loads((ROOT / file).read_text(encoding="utf-8"))
    r = spec["bodies"][key]["rings"]
    if not r:
        return None
    return RingSpec(inner=float(r["inner_eq_radii"]), outer=float(r["outer_eq_radii"]), gaps=(tuple(r["gap_v"]),),
                    inner_clear_v=float(r.get("inner_clear_v", 0.0)), shadow_on_planet=float(r.get("shadow_on_planet", 0.62)))


SITE_ASSET_KEYS = {"moon_site_heights": "{}:heights", "earth_coast_landfrac": "{}:landfrac"}


def build_scene(spec: dict | None = None, props: dict | None = None, sites: tuple[str, ...] | None = None,
                source=None, start_year: int = 0) -> Scene:
    """``source`` (dated_sky.SkySource): real dates where it has a provider; without one the presentation circles."""
    spec = spec or load_spec()
    bodies = {}
    for key, b in spec["bodies"].items():
        orbit = None
        if b.get("parent"):
            orbit = Orbit(float(b["a_m"]), float(b["period_d"]) * DAY, float(b.get("phase_deg", 0.0)), float(b.get("inclination_deg", 0.0)))
        rot_p, rot_ph = float(b.get("rotation_period_s", 0.0)), float(b.get("rotation_phase_deg", 0.0))
        if b.get("synchronous"):  # near side (lon 0) toward the parent: spin = orbit angle - 90 deg
            rot_p, rot_ph = orbit.period_s, orbit.phase_deg - 90.0
        bodies[key] = BodySpec(
            id=key, label=spec["labels_ko"].get(key, key), kind=b["kind"], radius_m=float(b["radius_m"]),
            orbit_parent=b.get("parent"), orbit=orbit, flattening=float(b.get("flattening", 0.0)),
            obliquity_deg=float(b.get("obliquity_deg", 0.0)), rotation_period_s=rot_p, rotation_phase_deg=rot_ph,
            surface=b.get("surface", "flat"), color=tuple(b.get("color", (0.6, 0.6, 0.6))),
            rings=_rings_from(b["rings_from"]) if b.get("rings_from") else None, asset=b.get("asset"), legacy=b.get("legacy"))
    out_sites = {}
    for key, s in spec["sites"].items():
        if sites is not None and key not in sites:
            continue
        out_sites[key] = SiteSpec(id=key, label=s.get("label_ko", spec["labels_ko"].get(key, key)), body=s["body"],
                                  lat_deg=float(s["lat_deg"]), lon_deg=float(s["lon_deg"]), half_size_m=float(s["half_size_m"]),
                                  style=s.get("style", "terrain"), asset=SITE_ASSET_KEYS[s["asset"]].format(key) if s.get("asset") else None,
                                  props=tuple((props or {}).get(key, ())),
                                  look_azimuth_deg=s.get("view", {}).get("look_azimuth_deg"),
                                  view_pitch_deg=float(s.get("view", {}).get("pitch_deg", 32.0)),
                                  view_distance_halfs=float(s.get("view", {}).get("distance_halfs", 1.25)))
    if source is None:
        return Scene(bodies, out_sites)
    from .dated_sky import DatedScene, physical_body, pluto_bodies, satellite_bodies

    if source.provider is not None:
        bodies = {k: physical_body(b, source.provider) for k, b in bodies.items()}
        bodies.update(satellite_bodies(source, bodies))  # none unless the satellite switch is on (default off)
        bodies.update(pluto_bodies(source, bodies))  # none unless the Pluto-system switch is on (default off)
    return DatedScene(bodies, out_sites, source=source, start_year=int(start_year or 0))


def scene_time(week: int, hour_offset: float = 0.0, spec: dict | None = None) -> float:
    spec = spec or load_spec()
    return float(week) * float(spec["epoch"]["week_seconds"]) + float(hour_offset) * 3600.0


# ----------------------------------------------------------------------------------------- snapshot inputs
def site_labels(snapshot, spec: dict | None = None) -> dict[str, str]:
    """Site labels from the game's region names where a site is tied to a region (e.g. "달 남극 섀클턴 기지")."""
    spec = spec or load_spec()
    out = {}
    if snapshot is None:
        return out
    codes = list(getattr(snapshot, "region_codes", ()) or ())
    names = list(getattr(snapshot, "region_display_names", ()) or ())
    for key, s in spec["sites"].items():
        code = s.get("region_code")
        if code and code in codes and codes.index(code) < len(names):
            out[key] = str(names[codes.index(code)])
    return out


def site_props(snapshot, spec: dict | None = None) -> dict[str, tuple[Prop, ...]]:
    """Structures for site details: one box per built building of the site's game region (read-only).

    Placement is a presentation grid on the crater rim side of the site, by building index (no game rule)."""
    spec = spec or load_spec()
    out: dict[str, tuple[Prop, ...]] = {}
    if snapshot is None:
        return out
    codes = list(getattr(snapshot, "region_codes", ()) or ())
    keys = tuple(getattr(snapshot, "bldg_keys", ()) or ())
    reg = np.asarray(getattr(snapshot, "bldg_region_id", np.zeros(0)), dtype=np.int64)
    lvl = np.asarray(getattr(snapshot, "bldg_level", np.zeros(0)), dtype=np.int64)
    for key, s in spec["sites"].items():
        code = s.get("region_code")
        if not code or code not in codes:
            continue
        r = codes.index(code)
        idx = [int(i) for i in np.flatnonzero((reg == r) & (lvl > 0))]
        props = []
        for n, b in enumerate(idx):
            ring, k = divmod(n, 6)
            ang = math.radians(35.0 + k * 22.0)
            rad = 11800.0 + ring * 900.0  # just outside the rim (crater radius ~10.5 km). TODO(balance): presentation
            name = keys[b] if b < len(keys) else ""
            hab = "hab" in name
            props.append(Prop(rad * math.sin(ang), rad * math.cos(ang), 120.0 if hab else 80.0, 60.0 if hab else 35.0,
                              (0.86, 0.86, 0.82) if hab else (0.7, 0.72, 0.76), name))
        out[key] = tuple(props)
    return out


# ----------------------------------------------------------------------------------------- assets
def _earth_ids_ok() -> bool:
    geo = json.loads(EARTH_GEO.read_text(encoding="utf-8"))
    return EARTH_IDS.is_file() and _sha256(EARTH_IDS) == geo["id_map"]["sha256"]


_EARTH_WATER = None


def earth_water() -> np.ndarray:
    """(2048, 4096) float32 1 = water (sea or lake), 0 = land, from the existing province id map."""
    global _EARTH_WATER
    if _EARTH_WATER is None:
        from PIL import Image

        with Image.open(EARTH_IDS) as im:
            red = np.asarray((im if im.mode == "RGB" else im.convert("RGB")).getchannel(0))
        # id = R<<16 | G<<8 | B and UID_SEA_MIN has no low bits, so the red byte alone decides sea/lake
        _EARTH_WATER = (red >= UID_SEA_MIN >> 16).astype(np.float32)
    return _EARTH_WATER


def _earth_rgba(lat: np.ndarray, w: np.ndarray) -> np.ndarray:
    """RGBA8 colour of cells at latitude ``lat`` (deg) with water share ``w`` (0..1): the globe's colour formula."""
    ice = np.clip((np.abs(lat) - 62.0) / 10.0, 0, 1) * (lat < 0) + np.clip((np.abs(lat) - 72.0) / 8.0, 0, 1) * (lat > 0)
    arid = np.exp(-((np.abs(lat) - 24.0) / 9.0) ** 2)
    land = np.stack([0.30 + 0.28 * arid, 0.34 + 0.12 * arid, 0.18 + 0.08 * arid], -1)
    land = land * (1 - ice[..., None]) + 0.88 * ice[..., None]
    sea = np.stack([0.03 + 0 * lat, 0.08 + 0 * lat, 0.20 + 0 * lat], -1)
    sea = sea * (1 - ice[..., None] * 0.7) + 0.8 * ice[..., None] * 0.7
    rgb = land * (1 - w[..., None]) + sea * w[..., None]
    out = np.empty((*w.shape, 4), np.uint8)
    out[..., :3] = np.clip(rgb * 255, 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(w * 255, 0, 255).astype(np.uint8)  # alpha = water (specular)
    return out


def earth_albedo(level: int) -> np.ndarray:
    """RGBA8 equirect albedo: sea / land tinted by latitude, polar ice. Level 0 = 1024x512, 1 = 2048x1024, 2 = 4096x2048.

    A cell averages step x step water flags, so its water share is one of k / step^2 exactly. The formula therefore
    runs once per (latitude row, k) and every cell looks its colour up: same bytes as running it on every cell."""
    step = {0: 4, 1: 2, 2: 1}[level]
    hgt, wid, cells = 2048 // step, 4096 // step, step * step
    k = earth_water().astype(np.uint8)
    while k.shape[0] > hgt:  # water flags per cell, 0..cells
        k = k[0::2] + k[1::2]
        k = k[:, 0::2] + k[:, 1::2]
    lat = np.linspace(90, -90, hgt)[:, None] * np.ones((1, cells + 1))
    share = np.broadcast_to(np.arange(cells + 1, dtype=np.float32) / cells, lat.shape)
    lut = _earth_rgba(lat, share).view(np.uint32)[..., 0]  # one RGBA8 cell per item, moved whole
    out = np.empty((hgt, wid), np.uint32)
    for r in range(hgt):
        np.take(lut[r], k[r], out=out[r], mode="clip")
    return out.view(np.uint8).reshape(hgt, wid, 4)


def _moon_manifest() -> dict:
    return json.loads((MOON_DIR / "surface_runtime_manifest.json").read_text(encoding="utf-8"))


def _moon_ok() -> bool:
    p = MOON_DIR / "data/lola8.i16le"
    return p.is_file() and _sha256(p) == _moon_manifest()["sha256"]["data/lola8.i16le"]


_LOLA = None


def lola() -> np.ndarray:
    global _LOLA
    if _LOLA is None:
        _LOLA = np.fromfile(MOON_DIR / "data/lola8.i16le", dtype="<i2").reshape(1440, 2880).astype(np.float32) * 0.5
    return _LOLA


def moon_height(level: int) -> np.ndarray:
    """float32 metres, equirect north->south rows. Level 0 = 720x360, 1 = 1440x720, 2 = 2880x1440."""
    z = lola()
    step = {0: 4, 1: 2, 2: 1}[level]
    return np.ascontiguousarray(z.reshape(1440 // step, step, 2880 // step, step).mean(axis=(1, 3)))


def sample_equirect(grid: np.ndarray, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Bilinear sample of a north->south equirect grid (wraps in longitude)."""
    h, w = grid.shape
    col = ((lon + 180.0) * (w / 360.0) - 0.5) % w
    row = np.clip((90.0 - lat) * (h / 180.0) - 0.5, 0, h - 1)
    c0 = np.floor(col).astype(np.int64)
    r0 = np.floor(row).astype(np.int64)
    fc, fr = col - c0, row - r0
    c1, r1 = (c0 + 1) % w, np.minimum(r0 + 1, h - 1)
    return ((grid[r0, c0] * (1 - fc) + grid[r0, c1] * fc) * (1 - fr) + (grid[r1, c0] * (1 - fc) + grid[r1, c1] * fc) * fr)


def site_latlon(site: SiteSpec, radius_m: float, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(east, north) metre grid of a site patch and the lat/lon of each point (azimuthal, exact on the sphere)."""
    xs = np.linspace(-site.half_size_m, site.half_size_m, n)
    e, nn = np.meshgrid(xs, xs[::-1])  # row 0 = north edge
    la0, lo0 = math.radians(site.lat_deg), math.radians(site.lon_deg)
    rho = np.hypot(e, nn)
    c = rho / radius_m
    az = np.arctan2(e, nn)
    lat = np.arcsin(np.clip(math.sin(la0) * np.cos(c) + math.cos(la0) * np.sin(c) * np.cos(az), -1, 1))
    lon = lo0 + np.arctan2(np.sin(az) * np.sin(c) * math.cos(la0), np.cos(c) - math.sin(la0) * np.sin(lat))
    return e, np.degrees(lat), (np.degrees(lon) + 180.0) % 360.0 - 180.0


SITE_N = (65, 129, 257)  # terrain grid per LOD level. TODO(balance): presentation


LOLA_ROW_M = math.pi * 1.7374e6 / 1440  # 8 px/deg grid: ~3.8 km per latitude row (the limit of the shipped asset)


def blur(a: np.ndarray, sigma_cells: float) -> np.ndarray:
    """Separable Gaussian with edge padding (no SciPy in the runtime)."""
    if sigma_cells <= 0.3:
        return a
    r = int(math.ceil(sigma_cells * 3.0))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_cells) ** 2)
    k /= k.sum()
    p = np.pad(a.astype(np.float64), r, mode="edge")
    p = np.apply_along_axis(lambda v: np.convolve(v, k, "valid"), 1, p)
    p = np.apply_along_axis(lambda v: np.convolve(v, k, "valid"), 0, p)
    return p


def moon_site_heights(site: SiteSpec, level: int) -> np.ndarray:
    """Site heightfield from the global LOLA grid. Near the pole the grid is ~3.8 km per row but only metres per
    column, so plain bilinear sampling leaves radial streaks; a Gaussian of half a row evens that out (presentation
    smoothing, no new data)."""
    n = SITE_N[level]
    _, lat, lon = site_latlon(site, 1.7374e6, n)
    h = sample_equirect(lola(), lat, lon)
    dx = 2.0 * site.half_size_m / (n - 1)
    return blur(h, 0.5 * LOLA_ROW_M / dx).astype(np.float32)  # TODO(balance): presentation


def earth_site_landfrac(site: SiteSpec, level: int) -> np.ndarray:
    _, lat, lon = site_latlon(site, 6.371e6, SITE_N[level])
    return np.clip(1.0 - sample_equirect(earth_water(), lat, lon), 0.0, 1.0).astype(np.float32)


def make_assets(scene: Scene) -> AssetStore:
    st = AssetStore()
    earth = lambda: (_earth_ids_ok(),) * 3  # noqa: E731
    moon = lambda: (_moon_ok(),) * 3  # noqa: E731
    st.register("earth_albedo", Provider(3, earth, earth_albedo, "earth_provinces.png (id map sha in earth_geo.json)"))
    st.register("moon_height", Provider(3, moon, moon_height, "lola8.i16le (sha in surface_runtime_manifest.json)"))
    for sid, s in scene.sites.items():
        if s.asset == f"{sid}:heights":
            st.register(s.asset, Provider(3, moon, lambda lv, s=s: moon_site_heights(s, lv)))
        elif s.asset == f"{sid}:landfrac":
            st.register(s.asset, Provider(3, earth, lambda lv, s=s: earth_site_landfrac(s, lv)))
    return st
