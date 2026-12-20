"""Run python -m tools.audit_earth_terrain from the repository root.

Read-only baseline for optional Earth rendering. The virtual 256-pixel chunks
exercise the existing ID/coast rasters. They are not elevation tiles. No DEM,
mesh seam, displaced pick or terrain crossfade is certified by this audit.
"""
import json
import math
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from game.geo.schema import dense_id_map, latlon_of_pixel, load_geo, sha256_file
from game.geo.world1836 import load_world_layer
from game.renderer.globe.camera import CameraSnapshot
from game.renderer.globe.lod import LodTracker
from game.renderer.globe.picking import pick
from game.themes.style import DEFAULT_STYLE

MAPS = Path(__file__).resolve().parents[1] / "assets/maps"
BASE = "2c04037b7296a951dacea9d02a65afc5abd0fe1d"
PINNED = {
    "earth/earth_provinces.png": "191464c2ea44c6b42af0384a84cc285acb1867ad5f30b62c9c917ed8b47209e3",
    "earth/earth_coast_mask.png": "fce3c47c5a0dab9e6c94c9e6bfa7e404005b609a15d976e757f975e7bbb8e2cb",
    "history/world_1836/world_1836_uid.npz": "811057aca7f7e59fbd9901d8f9d0858fda758ee5eb868a2b879c8cfd5327dc78",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def coast_audit(land, mask, size=256):
    """Reconstruct land-side coast using one-cell halos, wrapping only longitude."""
    h, w = land.shape
    require(mask.shape == land.shape, "coast dimensions")
    tiles = 0
    for y in range(0, h, size):
        rows = np.arange(y - 1, min(y + size, h) + 1).clip(0, h - 1)
        for x in range(0, w, size):
            cols = np.arange(x - 1, min(x + size, w) + 1) % w
            a = land[np.ix_(rows, cols)]
            inside = a[:-2, 1:-1] & a[2:, 1:-1] & a[1:-1, :-2] & a[1:-1, 2:]
            coast = a[1:-1, 1:-1] & ~inside
            actual = mask[y:y + size, x:x + size]
            require(np.array_equal(actual, 255 * coast), f"coast mismatch in chunk at {x},{y}")
            tiles += 1
    return {"chunks": tiles, "chunk_size": size, "coast_cells": int(np.count_nonzero(mask))}


def lod_samples():
    rules = DEFAULT_STYLE.lod
    distances = []
    for level, enter in enumerate(rules.enter):
        leave = enter * (1 + rules.hysteresis)
        tracker = LodTracker(rules)
        for d, expected in ((enter, level), (math.nextafter(enter, 0), level + 1),
                            (leave, level + 1), (math.nextafter(leave, math.inf), level)):
            require(tracker.update(d) == expected, f"globe LOD transition at {d}")
            distances.append(d)
    return distances


def check_picks(geo, uid, dense, samples, distances):
    from PySide6.QtGui import QImage, QPainter
    from game.renderer.globe.widget import GlobeViewport

    require(np.all(dense >= 0) and np.array_equal(geo.province_uid[dense], uid), "UID round trip")
    h, w = uid.shape
    view = GlobeViewport()
    view.resize(w, h + 20)
    try:
        view.set_geo(geo, uid, dense_map=dense)
        with (patch("moderngl.create_context", side_effect=RuntimeError("audit unavailable GL")),
              patch("game.renderer.globe.widget.log.warning")):
            view.initializeGL()
        require(not view.using_gpu and "audit unavailable GL" in view.gpu_error, "fallback path")
        image = QImage(w, h + 20, QImage.Format.Format_RGB32)
        with QPainter(image) as painter:
            view._paint_fallback(painter, w, h + 20)
        require(not view._fallback_img.isNull() and view.pick_at(0, 0) == -1, "fallback paint or margin")
        lat, lon = latlon_of_pixel(samples[:, 1], samples[:, 0], w, h)
        for (y, x), la, lo in zip(samples, lat, lon, strict=True):
            expected = dense[y, x]
            require(view.pick_at(x + .5, y + 10.5) == expected, f"2D pick at {x},{y}")
            for d in distances:
                result = pick(CameraSnapshot(lo, la, d), 0, 0, 1, dense)
                require(result == expected, f"sphere pick at {x},{y} distance {d}")
        return {"provinces": geo.n_provinces, "uid_cells": uid.size, "fallback_picks": len(samples),
                "sphere_picks": len(samples) * len(distances)}
    finally:
        view.close()


def main():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    for name, digest in PINNED.items():
        require(sha256_file(MAPS / name) == digest, f"baseline changed: {name}")
    geo, uid = load_geo(MAPS / "earth")
    dense = dense_id_map(uid, geo)
    with Image.open(MAPS / "earth/earth_coast_mask.png") as image:
        mask = np.asarray(image)
    coast = coast_audit(geo.province_kind[dense] == 0, mask)
    h, w = uid.shape
    edges = [(y, x) for y in range(0, h, 256) for x in (0, w - 1)]
    samples = np.vstack([edges, np.argwhere(mask)[::1024]])
    distances = lod_samples()
    base = check_picks(geo, uid, dense, samples, distances)
    layer = load_world_layer(geo, uid, MAPS / "history/world_1836")
    historical = check_picks(layer.geo, layer.uid_map, layer.dense_map, samples, distances)
    print(json.dumps({"reference": BASE, "assets": PINNED, "virtual_raster": coast,
                      "globe_lod_distances": distances, "base": base, "1836_raw": historical,
                      "displaced_terrain": "untested; requires reviewed R3 source and assets"},
                     sort_keys=True, indent=2))
    app.processEvents()


if __name__ == "__main__":
    main()
