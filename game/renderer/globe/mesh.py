"""Unit-sphere mesh for the globe. Only positions are needed: the fragment shader derives lat/lon (and
so the ID-map texel) from the interpolated position, which keeps the +-180 seam free of UV artefacts."""

from __future__ import annotations

import numpy as np


def uv_sphere(lat_segments: int = 96, lon_segments: int = 192) -> tuple[np.ndarray, np.ndarray]:
    """(vertices float32 [V, 3], indices int32 [T*3]); lat rings from north to south."""
    lat = np.linspace(np.pi / 2, -np.pi / 2, lat_segments + 1)
    lon = np.linspace(-np.pi, np.pi, lon_segments + 1)
    la, lo = np.meshgrid(lat, lon, indexing="ij")
    verts = np.stack([np.cos(la) * np.sin(lo), np.sin(la), np.cos(la) * np.cos(lo)], axis=-1).reshape(-1, 3)
    i, j = np.meshgrid(np.arange(lat_segments), np.arange(lon_segments), indexing="ij")
    a = (i * (lon_segments + 1) + j).ravel()
    b = a + lon_segments + 1
    idx = np.stack([a, b, a + 1, a + 1, b, b + 1], axis=1).ravel()
    return verts.astype(np.float32), idx.astype(np.int32)
