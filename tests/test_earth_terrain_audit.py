"""Virtual Earth raster edges, independent of the optional terrain renderer."""
import numpy as np
import pytest

from tools.audit_earth_terrain import coast_audit, lod_samples


def test_partial_chunks_and_wrap_with_no_polar_wrap():
    land = np.ones((5, 7), dtype=bool)
    land[0, 0] = False
    land[2, 3] = False
    mask = np.zeros_like(land, dtype=np.uint8)
    for y, x in ((0, 6), (0, 1), (1, 0), (2, 2), (2, 4), (1, 3), (3, 3)):
        mask[y, x] = 255
    assert coast_audit(land, mask, 3) == {"chunks": 6, "chunk_size": 3, "coast_cells": 7}
    for y, x in ((0, 6), (2, 2), (4, 0)):
        broken = mask.copy()
        broken[y, x] ^= 255
        with pytest.raises(ValueError, match="coast mismatch"):
            coast_audit(land, broken, 3)


def test_both_sides_of_each_globe_lod_threshold():
    assert len(lod_samples()) == 12
