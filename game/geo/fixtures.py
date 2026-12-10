"""Small synthetic earth map that follows the M4-1 contract (for tests and for renderer/theme work
before the real Natural Earth map exists). Deterministic; needs no downloads.

Layout: a grid of ``cols x rows`` land provinces fills the band between latitude +-lat_band; two
land states per grid row (west half / east half). Everything else is split into ``n_seas`` sea
provinces by longitude. One canal joins sea 0 and the last sea.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from game.geo.schema import (
    GEO_JSON_NAME,
    SCHEMA_ID,
    UID_SEA_MIN,
    encode_uid_rgb,
    latlon_of_pixel,
    parse_geo,
    sha256_file,
    GeoData,
)


def make_synthetic_geo(
    width: int = 512,
    height: int = 256,
    cols: int = 8,
    rows: int = 4,
    n_seas: int = 4,
    lat_band: float = 60.0,
) -> tuple[dict, np.ndarray]:
    """Return (earth_geo.json dict, uid map int32 [height, width])."""
    ys, xs = np.mgrid[0:height, 0:width]
    lat, lon = latlon_of_pixel(xs, ys, width, height)
    uid_map = np.zeros((height, width), dtype=np.int32)
    land = np.abs(lat) < lat_band
    col = np.clip(((lon + 180.0) / 360.0 * cols).astype(np.int64), 0, cols - 1)
    row = np.clip(((lat_band - lat) / (2.0 * lat_band) * rows).astype(np.int64), 0, rows - 1)
    uid_map[land] = (1 + row[land] * cols + col[land]).astype(np.int32)
    sea_i = np.clip(((lon + 180.0) / 360.0 * n_seas).astype(np.int64), 0, n_seas - 1)
    uid_map[~land] = (UID_SEA_MIN + sea_i[~land]).astype(np.int32)

    uids = np.unique(uid_map)
    nbr: dict[int, set[int]] = {int(u): set() for u in uids}
    for a, b in (
        (uid_map[:, :-1], uid_map[:, 1:]),
        (uid_map[:-1, :], uid_map[1:, :]),
        (uid_map[:, -1:], uid_map[:, :1]),  # wrap at +-180
    ):
        diff = a != b
        for u, v in set(zip(a[diff].tolist(), b[diff].tolist(), strict=True)):
            nbr[u].add(v)
            nbr[v].add(u)

    provinces = []
    states: dict[str, list[int]] = {}
    for u in uids.tolist():
        mask = uid_map == u
        plat = float(lat[mask].mean())
        plon = float(lon[mask].mean())
        if u < UID_SEA_MIN:
            r, c = divmod(u - 1, cols)
            sc = f"ST_{r}_{'W' if c < cols // 2 else 'E'}"
            states.setdefault(sc, []).append(u)
            kind, code, name = "land", f"P{r}_{c}", f"Province {r}-{c}"
            coastal = any(n >= UID_SEA_MIN for n in nbr[u])
        else:
            sc, kind, code, name, coastal = "", "sea", f"SEA{u - UID_SEA_MIN}", f"Sea {u - UID_SEA_MIN}", False
        provinces.append(
            {
                "uid": u, "code": code, "kind": kind, "state_code": sc, "name": name, "name_ko": name,
                "adm0": "SYN", "lat": round(plat, 4), "lon": round(plon, 4),
                "area_km2": float(mask.sum()) * 1000.0, "pixels": int(mask.sum()),
                "coastal": coastal, "neighbors": sorted(nbr[u]),
            }
        )
    geo = {
        "schema": SCHEMA_ID,
        "map_id": f"synthetic_{width}x{height}_{cols}x{rows}",
        "width": width,
        "height": height,
        "projection": "equirectangular",
        "id_map": {"file": "earth_provinces.png", "sha256": ""},
        "provinces": provinces,
        "states": [{"code": k, "name": k, "adm0": "SYN", "province_uids": v} for k, v in sorted(states.items())],
        # neighbouring seas are open sea; the pair across the date line (sea 0 / last sea) is left out on
        # purpose, so the canal between them is a real shortcut in tests
        "sea_links": [
            {"a": UID_SEA_MIN + i, "b": UID_SEA_MIN + i + 1, "kind": "open_sea", "contact_px": 1}
            for i in range(n_seas - 1)
            if (UID_SEA_MIN + i + 1) in nbr[UID_SEA_MIN + i]
        ],
        "canals": [
            {"code": "canal.synthetic", "name": "Synthetic canal", "sea_a": UID_SEA_MIN,
             "sea_b": UID_SEA_MIN + n_seas - 1, "land_province_uids": [1], "lat": 0.0, "lon": 0.0}
        ],
        "source": {"dataset": "synthetic (game.geo.fixtures)", "license": "generated"},
    }
    return geo, uid_map


def write_synthetic_geo(folder: Path | str, **kwargs) -> GeoData:
    """Write earth_provinces.png + earth_geo.json into folder and return the parsed GeoData."""
    from PIL import Image

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    geo, uid_map = make_synthetic_geo(**kwargs)
    png = folder / "earth_provinces.png"
    Image.fromarray(encode_uid_rgb(uid_map), mode="RGB").save(png, optimize=False, compress_level=6)
    geo["id_map"]["sha256"] = sha256_file(png)
    (folder / GEO_JSON_NAME).write_text(json.dumps(geo, ensure_ascii=False, indent=1), encoding="utf-8")
    return parse_geo(geo)
