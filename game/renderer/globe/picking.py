"""Globe picking: screen -> ray -> sphere -> lat/lon -> ID-map pixel -> dense province -> region.

Pure NumPy; uses the same CameraSnapshot as the frame that was drawn (I03), and the same pixel rule as
the map contract (game.geo.schema.pixel_of_latlon). The lookup itself is O(1).
"""

from __future__ import annotations

import numpy as np

from game.geo.schema import pixel_of_latlon
from game.renderer.globe.camera import CameraSnapshot, latlon_at_ndc


def dense_at_latlon(lat: float, lon: float, dense_map: np.ndarray) -> int:
    h, w = dense_map.shape
    x, y = pixel_of_latlon(np.array([lat]), np.array([lon]), w, h)
    return int(dense_map[int(y[0]), int(x[0])])


def pick(snapshot: CameraSnapshot, ndc_x: float, ndc_y: float, aspect: float, dense_map: np.ndarray) -> int:
    """Dense province index under the cursor, or -1 off the globe."""
    ll = latlon_at_ndc(snapshot, ndc_x, ndc_y, aspect)
    if ll is None:
        return -1
    return dense_at_latlon(ll[0], ll[1], dense_map)


def region_of_dense(dense: int, province_region_index: np.ndarray) -> int:
    if 0 <= dense < province_region_index.shape[0]:
        return int(province_region_index[dense])
    return -1
