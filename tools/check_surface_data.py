"""Check all grid IDs (4-connectivity across the seam) and native small-body faces."""

import hashlib
import json
from pathlib import Path
import numpy as np
from numba import njit


@njit
def root(parent, i):
    while i != parent[i]:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


@njit
def connect(parent, i, j):
    a, b = root(parent, i), root(parent, j)
    if a != b:
        parent[max(a, b)] = min(a, b)
        return 1
    return 0


@njit
def components(grid):
    # A maximal row run starts one component. Join equal runs at the seam and adjacent rows.
    h, w = grid.shape
    runs = h
    for y in range(h):
        for x in range(1, w):
            if grid[y, x] != grid[y, x - 1]:
                runs += 1
    parent = np.arange(runs, dtype=np.int32)
    last = np.empty(w, dtype=np.int32)
    curr = np.empty(w, dtype=np.int32)
    i = -1
    cnt = runs
    for y in range(h):
        for x in range(w):
            a = grid[y, x]
            if not x or a != grid[y, x - 1]:
                i += 1
            curr[x] = i
            if y and a == grid[y - 1, x] and (not x or curr[x] != curr[x - 1] or last[x] != last[x - 1]):
                cnt -= connect(parent, i, last[x])
        if grid[y, 0] == grid[y, -1]:
            cnt -= connect(parent, curr[0], curr[w - 1])
        last, curr = curr, last
    return cnt


def check_faces(z, n, total):
    t = z["triangles"]
    v = z["vertices_km"].astype("float64")
    ids = z["face_province_index"]
    assert np.array_equal(np.unique(ids), np.arange(1, n + 1)) and t.min() == 0 and t.max() == len(v) - 1
    edges = np.stack([t, t[:, [1, 2, 0]]], axis=-1).reshape(-1, 2)
    ab = np.sort(edges, axis=1)
    order = np.lexsort((ab[:, 1], ab[:, 0]))
    pairs = order.reshape(-1, 2)
    assert np.array_equal(edges[pairs[:, 0]], edges[pairs[:, 1], ::-1])
    assert not np.any(np.all(ab[pairs[1:, 0]] == ab[pairs[:-1, 0]], axis=1))
    assert len(v) - len(pairs) + len(t) == 2
    neigh = set()
    parent = np.arange(len(t))
    for a, b in pairs // 3:
        if ids[a] == ids[b]:
            connect(parent, a, b)
        else:
            neigh.add(tuple(sorted((int(ids[a]), int(ids[b])))))
    assert np.count_nonzero(parent == np.arange(len(t))) == n
    assert neigh == set(map(tuple, z["adjacency"]))
    p, q, r = v[t].transpose(1, 0, 2)
    area = np.linalg.norm(np.cross(q - p, r - p), axis=1) * 0.5
    assert np.all(area > 0) and np.isclose(area.sum(), total, rtol=1.0e-5)
    assert np.allclose(np.bincount(ids, area)[1:], z["province_area_km2"], rtol=1.0e-5)


def check_regional(root_dir, original):
    from game.surface_hub.regional import Region

    rows = json.loads((root_dir / "assets/maps/provinces/catalog.json").read_bytes())
    totals = json.loads((root_dir / "assets/maps/surface_credits/provinces27.json").read_bytes())
    assert len(rows) == 27 and not (original.keys() & rows.keys())
    assert sum(row["count"] for row in rows.values()) == 238490
    for name, archive in totals.items():
        assert sum(r["count"] for r in rows.values() if r["region"] == name) == archive["count"]
    for key, row in rows.items():
        base = root_dir / row["root"]
        assert set(f.name for f in base.iterdir()) == set(row["files"]) | {"surface_runtime_manifest.json"}
        for name, expected in row["files"].items():
            assert hashlib.sha256((base / name).read_bytes()).hexdigest() == expected, (key, name)
        s = Region(key, row, root_dir)
        assert s.credits()
        n, grid = s.count, s.grid
        assert n == max(1, round(row["area_km2"] / (149078979.4 / 79974)))
        assert (s.area > 0).all() and np.isclose(s.area.sum(), row["area_km2"], rtol=1e-7)
        assert grid.shape[1] == 2 * grid.shape[0]
        assert np.count_nonzero(np.bincount(grid.ravel())) == n and components(grid) == n
        assert np.all(grid[0] == grid[0, 0]) and np.all(grid[-1] == grid[-1, 0])
        assert all(s.cell(lat, 180) == s.cell(lat, -180) for lat in range(-90, 91))
        if s.mesh:
            ids = s.face_province_index
            assert len(np.unique(ids)) == n and s.hit(len(ids) - 1)["index"] == ids[-1]
        if s.region == "outer":
            with np.load(base / "surface_runtime.npz", allow_pickle=False) as z:
                ptr, adj = z["adjptr"][1:], z["adj"] - 1
        elif s.mesh:
            with np.load(base / "surface_provinces.npz", allow_pickle=False) as z:
                ptr, adj = z["neighbor_ptr"], z["neighbor_idx"]
        else:
            ptr, adj = s.ptr, s.neighbors
        assert len(ptr) == n + 1 and ptr[0] == 0 and ptr[-1] == len(adj)
        assert ((adj >= 0) & (adj < n)).all() and (n == 1 or np.diff(ptr).min() > 0)
        src = np.repeat(np.arange(n, dtype=np.int64), np.diff(ptr))
        assert np.all(src != adj)
        dst = adj.astype(np.int64)
        edges = np.unique(src * n + dst)
        assert len(edges) == len(src) and np.array_equal(edges, np.sort(dst * n + src))
        print("PASS", key, n, grid.shape, "connected, symmetric", len(edges) // 2, "pairs")
        del s, grid


def main():
    root_dir = Path.cwd()
    audit = json.loads((root_dir / "assets/maps/surface_credits/terrain9.json").read_bytes())
    for name, expected in audit["files"].items():
        assert hashlib.sha256((root_dir / name).read_bytes()).hexdigest() == expected, name
    catalog = json.loads((root_dir / "assets/maps/surfaces.json").read_bytes())
    assert len(catalog) == 9 and sum(row["count"] for row in catalog.values()) == 385378
    for key, row in catalog.items():
        base = root_dir / row["root"]
        raw = (base / "surface_runtime_manifest.json").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row["sha256"]
        m = json.loads(raw)
        n = row["count"]
        assert m["schema_version"] == 1 and m["body_id"] == key and n == m["count"]
        assert n == max(1, round(row["area_km2"] / (149078979.4 / 79974)))
        with np.load(base / "surface_provinces.npz", allow_pickle=False) as z:
            grid = z["province_index"]
            assert grid.dtype == np.int32 and grid.shape[1] == 2 * grid.shape[0]
            assert grid.min() == 1 and grid.max() == n and np.count_nonzero(np.bincount(grid.ravel())) == n
            assert (grid[0] == 1).all() and (grid[-1] == n).all()
            if "triangles" in z:
                check_faces(z, n, row["area_km2"])
                mode = "native triangular surface"
            else:
                for axis in ("latitude", "latitude_deg", "lat", "longitude", "longitude_deg", "lon"):
                    if axis in z:
                        assert np.all(np.diff(z[axis]) * (-1 if axis.startswith("lat") else 1) > 0)
                assert components(grid) == n
                mode = "periodic grid"
            print("PASS", key, n, grid.shape, mode, "connected")
            del grid
    check_regional(root_dir, catalog)


if __name__ == "__main__":
    main()
