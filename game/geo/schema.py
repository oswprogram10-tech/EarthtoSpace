"""M4-1 geography asset contract (docs/m4_1_plan.md section 2).

The earth map is two files in one folder:
- ``earth_provinces.png``: 4096x2048 RGB8 equirectangular ID map; pixel value = province uid
  (R<<16 | G<<8 | B). x 0..W-1 spans longitude -180..+180, y 0..H-1 spans latitude +90..-90.
- ``earth_geo.json``: the tables (schema "earth_geo/1").

Permanent IDs (uid) are what saves, data files and add-ons refer to. The dense index of a province is
its position in the uid-ascending ``provinces`` list; renderers and simulation arrays use dense indexes.
This module only reads and checks the contract; it never writes simulation state.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SCHEMA_ID = "earth_geo/1"
GEO_JSON_NAME = "earth_geo.json"

UID_NONE = 0
UID_LAND_MIN, UID_LAND_MAX = 0x000001, 0x7FFFFF
UID_SEA_MIN, UID_SEA_MAX = 0x800000, 0xBFFFFF
UID_LAKE_MIN, UID_LAKE_MAX = 0xC00000, 0xFFFFFF

KIND_LAND, KIND_SEA, KIND_LAKE = "land", "sea", "lake"
KIND_CODE = {KIND_LAND: 0, KIND_SEA: 1, KIND_LAKE: 2}
_UID_RANGE = {
    KIND_LAND: (UID_LAND_MIN, UID_LAND_MAX),
    KIND_SEA: (UID_SEA_MIN, UID_SEA_MAX),
    KIND_LAKE: (UID_LAKE_MIN, UID_LAKE_MAX),
}
UID_RANGE = _UID_RANGE  # public name: uid range of each province kind


class GeoDataError(Exception):
    """The geography asset breaks the contract; str(exc) says where."""


@dataclass(frozen=True, slots=True)
class GeoData:
    """Parsed earth_geo.json. Arrays are indexed by dense province index (uid ascending)."""

    map_id: str
    width: int
    height: int
    province_uid: np.ndarray  # int32 [P], ascending
    province_kind: np.ndarray  # int8 [P], KIND_CODE values
    province_state_idx: np.ndarray  # int32 [P], -1 for sea/lake
    province_latlon: np.ndarray  # float32 [P, 2]
    province_area_km2: np.ndarray  # float64 [P]
    province_coastal: np.ndarray  # int8 [P]
    neighbor_ptr: np.ndarray  # int32 [P+1] CSR over dense indexes
    neighbor_idx: np.ndarray  # int32 [nnz]
    province_codes: tuple[str, ...]
    province_names: tuple[str, ...]
    state_codes: tuple[str, ...]
    state_names: tuple[str, ...]
    canals: tuple[dict, ...]
    raw: dict = field(repr=False, compare=False)
    # A05: navigable sea-node links {"a", "b" (uids, a < b), "kind": "open_sea" | "strait", ...}.
    # Canals are not in here: they are opened and closed by the game (game.geo.graph).
    sea_links: tuple[dict, ...] = ()

    @property
    def n_provinces(self) -> int:
        return int(self.province_uid.shape[0])

    def dense_of(self, uids: np.ndarray | list[int]) -> np.ndarray:
        """Dense indexes of the given uids (-1 where a uid is unknown)."""
        u = np.asarray(uids, dtype=np.int64)
        pos = np.searchsorted(self.province_uid, u)
        pos_c = np.minimum(pos, max(0, self.n_provinces - 1))
        ok = (self.n_provinces > 0) & (self.province_uid[pos_c] == u)
        return np.where(ok, pos_c, -1).astype(np.int32)


def encode_uid_rgb(uid: np.ndarray) -> np.ndarray:
    """uid int array [...] -> uint8 [..., 3]."""
    u = np.asarray(uid, dtype=np.uint32)
    return np.stack(((u >> 16) & 0xFF, (u >> 8) & 0xFF, u & 0xFF), axis=-1).astype(np.uint8)


def decode_rgb_uid(rgb: np.ndarray) -> np.ndarray:
    """uint8 [..., 3] -> uid int32 [...]."""
    a = np.asarray(rgb, dtype=np.uint32)
    return ((a[..., 0] << 16) | (a[..., 1] << 8) | a[..., 2]).astype(np.int32)


def dense_id_map(uid_map: np.ndarray, geo: GeoData) -> np.ndarray:
    """uid per pixel -> dense index per pixel (int32; -1 for uids not in the table)."""
    return geo.dense_of(uid_map.reshape(-1)).reshape(uid_map.shape)


def pixel_of_latlon(lat: np.ndarray, lon: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """Equirectangular pixel (x, y) containing each lat/lon (lon wraps, lat clamps)."""
    lon_w = (np.asarray(lon, dtype=np.float64) + 180.0) % 360.0
    x = np.floor(lon_w / 360.0 * width).astype(np.int64) % width
    y = np.floor((90.0 - np.asarray(lat, dtype=np.float64)) / 180.0 * height).astype(np.int64)
    return x, np.clip(y, 0, height - 1)


def latlon_of_pixel(x: np.ndarray, y: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """Lat/lon of pixel centres."""
    lon = (np.asarray(x, dtype=np.float64) + 0.5) / width * 360.0 - 180.0
    lat = 90.0 - (np.asarray(y, dtype=np.float64) + 0.5) / height * 180.0
    return lat, lon


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_geo(raw: dict) -> GeoData:
    """Build GeoData from the JSON dict and check the table rules (not the pixels)."""
    if raw.get("schema") != SCHEMA_ID:
        raise GeoDataError(f"schema must be {SCHEMA_ID!r}, got {raw.get('schema')!r}")
    for key in ("map_id", "width", "height", "provinces", "states"):
        if key not in raw:
            raise GeoDataError(f"missing key {key!r}")
    if raw.get("projection", "equirectangular") != "equirectangular":
        raise GeoDataError("projection must be equirectangular")
    provs = raw["provinces"]
    uids = [int(p["uid"]) for p in provs]
    if any(b <= a for a, b in zip(uids, uids[1:], strict=False)):
        raise GeoDataError("provinces must be sorted by uid with no duplicates")
    codes = [str(p["code"]) for p in provs]
    if len(set(codes)) != len(codes):
        raise GeoDataError("province codes must be unique")
    state_codes = [str(s["code"]) for s in raw["states"]]
    if len(set(state_codes)) != len(state_codes):
        raise GeoDataError("state codes must be unique")
    state_index = {c: i for i, c in enumerate(state_codes)}
    n = len(provs)
    kind = np.zeros(n, dtype=np.int8)
    st_idx = np.full(n, -1, dtype=np.int32)
    for i, p in enumerate(provs):
        k = str(p.get("kind", ""))
        if k not in _UID_RANGE:
            raise GeoDataError(f"province {codes[i]}: bad kind {k!r}")
        lo, hi = _UID_RANGE[k]
        if not lo <= uids[i] <= hi:
            raise GeoDataError(f"province {codes[i]}: uid {uids[i]:#x} outside the {k} range")
        kind[i] = KIND_CODE[k]
        sc = str(p.get("state_code", ""))
        if k == KIND_LAND:
            if sc not in state_index:
                raise GeoDataError(f"land province {codes[i]} has unknown state {sc!r}")
            st_idx[i] = state_index[sc]
        elif sc:
            raise GeoDataError(f"{k} province {codes[i]} must not belong to a state")
    uid_arr = np.asarray(uids, dtype=np.int32)
    pos_of = {u: i for i, u in enumerate(uids)}
    # A06: a state's member list and the provinces' state references must be the same sets, exactly.
    listed_by_state: dict[int, set[int]] = {}
    for s in raw["states"]:
        members = [int(u) for u in s.get("province_uids", [])]
        if not members:
            raise GeoDataError(f"state {s['code']} has no provinces")
        if len(set(members)) != len(members):
            dup = sorted({u for u in members if members.count(u) > 1})
            raise GeoDataError(f"state {s['code']} lists province {dup[0]} more than once")
        for u in members:
            if u not in pos_of or st_idx[pos_of[u]] != state_index[str(s["code"])]:
                raise GeoDataError(f"state {s['code']} lists province {u} that does not point back to it")
        listed_by_state[state_index[str(s["code"])]] = set(members)
    for i in range(n):
        if kind[i] == KIND_CODE[KIND_LAND] and uids[i] not in listed_by_state.get(int(st_idx[i]), set()):
            raise GeoDataError(f"land province {codes[i]} points to state {state_codes[st_idx[i]]} that does not list it")
    for i, p in enumerate(provs):
        lat, lon, area = float(p.get("lat", 0.0)), float(p.get("lon", 0.0)), float(p.get("area_km2", 0.0))
        if not (np.isfinite(lat) and np.isfinite(lon) and abs(lat) <= 90.0 and abs(lon) <= 180.0):
            raise GeoDataError(f"province {codes[i]}: centre ({lat}, {lon}) is not a valid position")
        if not (np.isfinite(area) and area > 0.0):
            raise GeoDataError(f"province {codes[i]}: area {area} must be a positive number")
    ptr = np.zeros(n + 1, dtype=np.int32)
    nbr: list[int] = []
    nbr_sets: list[set[int]] = []
    for i, p in enumerate(provs):
        ns = sorted({int(u) for u in p.get("neighbors", [])})
        for u in ns:
            if u not in pos_of or u == uids[i]:
                raise GeoDataError(f"province {codes[i]}: bad neighbor {u}")
        nbr_sets.append(set(ns))
        nbr.extend(pos_of[u] for u in ns)
        ptr[i + 1] = len(nbr)
    for i in range(n):
        for u in nbr_sets[i]:
            if uids[i] not in nbr_sets[pos_of[u]]:
                raise GeoDataError(f"neighbors not symmetric: {codes[i]} -> {u}")
    for c in raw.get("canals", []):
        for key in ("sea_a", "sea_b"):
            u = int(c.get(key, -1))
            if u not in pos_of or kind[pos_of[u]] != KIND_CODE[KIND_SEA]:
                raise GeoDataError(f"canal {c.get('code')}: {key} must be a sea province uid")
    sea_links = _parse_sea_links(raw.get("sea_links", []), pos_of, kind, raw.get("canals", []))
    return GeoData(
        map_id=str(raw["map_id"]),
        width=int(raw["width"]),
        height=int(raw["height"]),
        province_uid=uid_arr,
        province_kind=kind,
        province_state_idx=st_idx,
        province_latlon=np.asarray([[float(p.get("lat", 0.0)), float(p.get("lon", 0.0))] for p in provs], dtype=np.float32).reshape(n, 2),
        province_area_km2=np.asarray([float(p.get("area_km2", 0.0)) for p in provs], dtype=np.float64),
        province_coastal=np.asarray([1 if p.get("coastal") else 0 for p in provs], dtype=np.int8),
        neighbor_ptr=ptr,
        neighbor_idx=np.asarray(nbr, dtype=np.int32),
        province_codes=tuple(codes),
        province_names=tuple(str(p.get("name", "")) for p in provs),
        state_codes=tuple(state_codes),
        state_names=tuple(str(s.get("name", "")) for s in raw["states"]),
        canals=tuple(dict(c) for c in raw.get("canals", [])),
        raw=raw,
        sea_links=sea_links,
    )


SEA_LINK_KINDS = ("open_sea", "strait")


def _parse_sea_links(rows: list, pos_of: dict[int, int], kind: np.ndarray, canals: list) -> tuple[dict, ...]:
    """A05 checks: both ends are sea provinces, a < b, one link per pair, known kind, straits named."""
    seen: set[tuple[int, int]] = set()
    codes: set[str] = set()
    out = []
    for ln in rows:
        a, b, k = int(ln.get("a", -1)), int(ln.get("b", -1)), str(ln.get("kind", ""))
        for u in (a, b):
            if u not in pos_of or kind[pos_of[u]] != KIND_CODE[KIND_SEA]:
                raise GeoDataError(f"sea link {a}-{b}: {u} is not a sea province")
        if not a < b:
            raise GeoDataError(f"sea link {a}-{b}: ends must be in ascending uid order")
        if (a, b) in seen:
            raise GeoDataError(f"sea link {a}-{b} is listed twice")
        if k not in SEA_LINK_KINDS:
            raise GeoDataError(f"sea link {a}-{b}: kind must be one of {SEA_LINK_KINDS}, got {k!r}")
        if k == "strait":
            code = str(ln.get("code", ""))
            if not code.startswith("strait.") or code in codes:
                raise GeoDataError(f"sea link {a}-{b}: a strait needs a unique 'strait.*' code, got {code!r}")
            codes.add(code)
        seen.add((a, b))
        out.append(dict(ln))
    for c in canals:
        pair = tuple(sorted((int(c["sea_a"]), int(c["sea_b"]))))
        if pair in seen:
            raise GeoDataError(f"canal {c.get('code')}: its seas are already linked, the canal would change nothing")
    return tuple(out)


def validate_id_map(geo: GeoData, uid_map: np.ndarray) -> list[str]:
    """Pixel-level checks; returns a list of problems (empty = valid)."""
    problems: list[str] = []
    if uid_map.shape != (geo.height, geo.width):
        problems.append(f"id map is {uid_map.shape}, table says {(geo.height, geo.width)}")
        return problems
    if np.any(uid_map == UID_NONE):
        problems.append(f"{int(np.count_nonzero(uid_map == UID_NONE))} pixels have uid 0")
    present = np.unique(uid_map)
    present = present[present != UID_NONE]
    unknown = present[geo.dense_of(present) < 0]
    if unknown.size:
        problems.append(f"{unknown.size} uids in the map are not in the table (first {int(unknown[0]):#x})")
    missing = np.setdiff1d(geo.province_uid, present)
    if missing.size:
        problems.append(f"{missing.size} provinces have no pixel (first uid {int(missing[0]):#x})")
    return problems


def load_geo(folder: Path | str, check_pixels: bool = True) -> tuple[GeoData, np.ndarray | None]:
    """Load earth_geo.json (+ the ID map when check_pixels) and verify the contract and file hashes."""
    folder = Path(folder)
    raw = json.loads((folder / GEO_JSON_NAME).read_text(encoding="utf-8"))
    geo = parse_geo(raw)
    if not check_pixels:
        return geo, None
    from PIL import Image  # local import: the simulation core never needs Pillow

    idm = raw.get("id_map", {})
    path = folder / str(idm.get("file", "earth_provinces.png"))
    want = str(idm.get("sha256", ""))
    if want and sha256_file(path) != want:
        raise GeoDataError(f"{path.name}: SHA-256 does not match earth_geo.json")
    with Image.open(path) as im:
        if im.mode != "RGB":
            raise GeoDataError(f"{path.name}: mode {im.mode}, expected RGB")
        uid_map = decode_rgb_uid(np.asarray(im))
    problems = validate_id_map(geo, uid_map)
    if problems:
        raise GeoDataError("; ".join(problems))
    return geo, uid_map
