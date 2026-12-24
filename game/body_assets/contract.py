"""Constants of the registration contract and the table of the 42 main body IDs."""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass

ASSEMBLY_ID = "ETS-GFX-S10-41-ASSEMBLY-01"
SCHEMA = "ets.body_assets.manifest/1"
TABLE_SCHEMA = "ets.body_assets.ids/1"
TABLE_PATH = "assets/bodies/body_asset_ids.json"
MANIFEST_NAME = "body_assets_manifest.json"

ENV_SWITCH = "ETS_M5D_BODY_ASSETS"  # "1" turns the registry on; anything else is OFF
ENV_DIR = "EARTHTOSPACE_BODY_ASSET_DIR"  # the user's folder; no path is written in the source
ENV_MANIFEST = "EARTHTOSPACE_BODY_ASSET_MANIFEST"  # optional; default <folder>/body_assets_manifest.json

GLB_LODS = (0, 1, 2)  # in the files 0 is the FINEST
LOD_ORDER = "0_is_finest"
PACK_METRES_PER_UNIT = {"P": 1.0e6, "M": 1.0e6, "S": 1.0}  # P/M: 1 unit = 1000 km; S: 1 unit = 1 m
AXES = "RH_Y_NORTH_Z_LON0_X_90E"  # same body frame as the explore engine's coords.py

CONFIRMED = "CONFIRMED"
MAX_GLB_BYTES = 64 * 1024 * 1024


def engine_level(lod: int) -> int:
    """GLB LOD (0 = finest) -> explore engine level (0 = coarsest)."""
    if lod not in GLB_LODS:
        raise ValueError(f"unknown GLB LOD {lod!r}")
    return len(GLB_LODS) - 1 - lod


def glb_lod(level: int) -> int:
    """Explore engine level (0 = coarsest) -> GLB LOD (0 = finest)."""
    if level not in GLB_LODS:
        raise ValueError(f"unknown engine level {level!r}")
    return len(GLB_LODS) - 1 - level


@dataclass(frozen=True)
class Issue:
    """``scope``: "manifest" stops everything, "body" stops one body, "lod" stops one level, "note" stops nothing."""

    code: str
    scope: str
    text: str
    body_id: str | None = None
    lod: int | None = None


# What ``BodyRef.radius_m`` is, by ``radius_kind`` (P0: area and volume are told apart; the text is shown with the radius).
RADIUS_KINDS = {
    "equatorial": "equatorial radius of an oblate spheroid (the flattening is given)",
    "mean": "mean radius of a round body; the source file does not say more",
    "area_equivalent": "radius of the sphere with the same surface area as the source shape model",
    "volume_equivalent": "radius of the sphere with the same volume as the source shape model",
}
EQUIVALENT_KINDS = ("area_equivalent", "volume_equivalent")  # of a non-spherical body: a representative radius
SHAPE_MODEL_SOURCE = "assets/maps/asteroids/index.json"  # irregular DSK plate models (their radius is volume-equivalent)


@dataclass(frozen=True)
class BodyRef:
    """What main already knows about a body. ``radius_kind`` says which radius ``radius_m`` is."""

    body_id: str
    name_ko: str
    source: str
    radius_m: float
    radius_kind: str  # one of RADIUS_KINDS: "equatorial" | "mean" | "area_equivalent" | "volume_equivalent"
    flattening: float
    pack: str | None  # known only where the pack's own document names the body
    known: dict  # GLB LOD -> (bytes, sha256) seen in this project; empty where nobody has checked a file

    @property
    def mean_radius_m(self) -> float:
        """Representative radius: for an equatorial reference, the volume radius of the oblate spheroid."""
        if self.radius_kind == "equatorial":
            return self.radius_m * (1.0 - self.flattening) ** (1.0 / 3.0)
        return self.radius_m

    @property
    def radius_basis(self) -> str:
        """What the radius is, in words (for reports next to the number)."""
        return RADIUS_KINDS[self.radius_kind]

    @property
    def irregular_shape(self) -> bool:
        """An irregular body whose shape model gives the radius: an area-equivalent catalogue row or a DSK model of the
        asteroid index. A volume-equivalent triaxial approximation (Haumea) is not irregular: it is an ellipsoid."""
        return self.radius_kind == "area_equivalent" or (self.radius_kind == "volume_equivalent" and self.source == SHAPE_MODEL_SOURCE)


def parse_table(doc: dict) -> dict[str, BodyRef]:
    if doc.get("schema") != TABLE_SCHEMA or doc.get("assembly_id") != ASSEMBLY_ID:
        raise ValueError("body id table: wrong schema")
    out = {}
    for b in doc["bodies"]:
        if b.get("radius_kind") not in RADIUS_KINDS:
            raise ValueError(f"body id table: {b.get('body_id')!r} has radius_kind {b.get('radius_kind')!r}, not one of {sorted(RADIUS_KINDS)}")
        known = {int(k): (int(v["bytes"]), str(v["sha256"])) for k, v in b["lods"].items() if v}
        out[b["body_id"]] = BodyRef(b["body_id"], b["name_ko"], b["source"], float(b["radius_m"]), b["radius_kind"],
                                    float(b["flattening"]), b["pack"], known)
    return out


@functools.lru_cache(maxsize=1)
def body_table() -> dict[str, BodyRef]:
    from build.numba_cache import resolve_resource

    return parse_table(json.loads(resolve_resource(TABLE_PATH).read_text(encoding="utf-8")))
