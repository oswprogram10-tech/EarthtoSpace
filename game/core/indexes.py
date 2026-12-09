"""M4-0 derived lookup indexes (design v3.9 11.8.1).

CSR ("compressed sparse row") groupings such as region -> buildings and market -> pops, so kernels can
visit only the members of one group instead of scanning every building or pop and filtering.

Rules that keep the simulation unchanged:

* Members of each group are stored in ascending original index order, so a loop over
  ``idx[ptr[g]:ptr[g+1]]`` visits exactly the same elements in exactly the same order as the old
  ``for b in range(n): if key[b] != g: continue`` scan. Floating-point sums therefore stay bit-identical.
* The indexes are derived data. They are never saved, never hashed and never authoritative. They are
  rebuilt from the SimState arrays at the start of each stage that uses them (one O(n) pass, a few
  microseconds), so building construction or removal, pop growth or death, migration, profession change,
  region ownership or market change, independence (new country) and save restore can never leave a
  stale index behind. ``validate_csr`` checks an index against its source array (used by tests).
* Keys outside ``0..n_groups-1`` (for example -1 "no market") belong to no group, matching the old
  scans, which never matched a negative key against a valid group id.
"""

from __future__ import annotations

import numpy as np
from numba import njit


@njit(cache=True, nogil=True)
def build_csr(keys: np.ndarray, n_groups: int) -> tuple[np.ndarray, np.ndarray]:
    """Group element indices by key: members of group g are idx[ptr[g]:ptr[g+1]], ascending."""
    ptr = np.zeros(n_groups + 1, dtype=np.int64)
    n = keys.shape[0]
    for i in range(n):
        k = int(keys[i])
        if 0 <= k < n_groups:
            ptr[k + 1] += 1
    for g in range(n_groups):
        ptr[g + 1] += ptr[g]
    idx = np.empty(ptr[n_groups], dtype=np.int64)
    fill = ptr[:n_groups].copy()
    for i in range(n):
        k = int(keys[i])
        if 0 <= k < n_groups:
            idx[fill[k]] = i
            fill[k] += 1
    return ptr, idx


@njit(cache=True, nogil=True)
def lookup_keys(outer_keys: np.ndarray, inner_map: np.ndarray) -> np.ndarray:
    """keys[i] = inner_map[outer_keys[i]] (e.g. building -> region -> market); -1 when outer key invalid.

    Negative outer keys follow the old kernels, which indexed ``inner_map[-1]`` with wraparound, so the
    derived key is exactly what the old filter compared against.
    """
    n = outer_keys.shape[0]
    m = inner_map.shape[0]
    out = np.full(n, -1, dtype=np.int64)
    for i in range(n):
        k = int(outer_keys[i])
        if -m <= k < m:
            out[i] = int(inner_map[k])
    return out


@njit(cache=True, nogil=True)
def build_edge_incidence(edge_from: np.ndarray, edge_to: np.ndarray, n_regions: int) -> tuple[np.ndarray, np.ndarray]:
    """Edges touching each region (as either end), ascending edge index; a self-loop is listed once.

    Equivalent to ``for e in range(n_edges): if edge_from[e] == r or edge_to[e] == r``.
    """
    n_e = edge_from.shape[0]
    ptr = np.zeros(n_regions + 1, dtype=np.int64)
    for e in range(n_e):
        a = int(edge_from[e])
        b = int(edge_to[e])
        if 0 <= a < n_regions:
            ptr[a + 1] += 1
        if b != a and 0 <= b < n_regions:
            ptr[b + 1] += 1
    for r in range(n_regions):
        ptr[r + 1] += ptr[r]
    idx = np.empty(ptr[n_regions], dtype=np.int64)
    fill = ptr[:n_regions].copy()
    for e in range(n_e):
        a = int(edge_from[e])
        b = int(edge_to[e])
        if 0 <= a < n_regions:
            idx[fill[a]] = e
            fill[a] += 1
        if b != a and 0 <= b < n_regions:
            idx[fill[b]] = e
            fill[b] += 1
    return ptr, idx


@njit(cache=True, nogil=True)
def build_market_good_csr(
    bldg_market: np.ndarray, good_ids: np.ndarray, n_markets: int, n_goods: int
) -> tuple[np.ndarray, np.ndarray]:
    """Buildings of market m that list good g in any of their slots: idx[ptr[m*n_goods+g]:ptr[...+1]].

    Each building appears once per distinct good (ascending building index). A market x good loop over
    these lists visits exactly the buildings whose slot loop could match g, in the same order as a scan
    over all of the market's buildings; buildings without g in a slot contributed nothing there.
    """
    n_b = bldg_market.shape[0]
    n_slots = good_ids.shape[1]
    n_keys = n_markets * n_goods
    ptr = np.zeros(n_keys + 1, dtype=np.int64)
    for b in range(n_b):
        m = int(bldg_market[b])
        if m < 0 or m >= n_markets:
            continue
        for s in range(n_slots):
            g = int(good_ids[b, s])
            if g < 0 or g >= n_goods:
                continue
            dup = False
            for s2 in range(s):
                if int(good_ids[b, s2]) == g:
                    dup = True
                    break
            if not dup:
                ptr[m * n_goods + g + 1] += 1
    for k in range(n_keys):
        ptr[k + 1] += ptr[k]
    idx = np.empty(ptr[n_keys], dtype=np.int64)
    fill = ptr[:n_keys].copy()
    for b in range(n_b):
        m = int(bldg_market[b])
        if m < 0 or m >= n_markets:
            continue
        for s in range(n_slots):
            g = int(good_ids[b, s])
            if g < 0 or g >= n_goods:
                continue
            dup = False
            for s2 in range(s):
                if int(good_ids[b, s2]) == g:
                    dup = True
                    break
            if not dup:
                k = m * n_goods + g
                idx[fill[k]] = b
                fill[k] += 1
    return ptr, idx


def validate_csr(keys: np.ndarray, n_groups: int, ptr: np.ndarray, idx: np.ndarray) -> list[str]:
    """Return problems found when checking (ptr, idx) against the source keys (empty list = valid)."""
    errs: list[str] = []
    if ptr.shape[0] != n_groups + 1 or ptr[0] != 0:
        return [f"ptr shape {ptr.shape} / start {ptr[0] if ptr.size else None} for {n_groups} groups"]
    if np.any(np.diff(ptr) < 0):
        errs.append("ptr not monotone")
    seen = np.zeros(keys.shape[0], dtype=np.int64)
    for g in range(n_groups):
        members = idx[ptr[g]:ptr[g + 1]]
        if members.size > 1 and np.any(np.diff(members) <= 0):
            errs.append(f"group {g} not strictly ascending")
        for i in members:
            if int(keys[i]) != g:
                errs.append(f"element {int(i)} key {int(keys[i])} listed under group {g}")
            seen[i] += 1
    for i in range(keys.shape[0]):
        want = 1 if 0 <= int(keys[i]) < n_groups else 0
        if seen[i] != want:
            errs.append(f"element {i} (key {int(keys[i])}) listed {int(seen[i])} times, expected {want}")
    return errs


class SpatialIndex:
    """Region / market groupings of buildings, pops and regions, rebuilt from the current SimState."""

    __slots__ = (
        "reg_bldg_ptr", "reg_bldg_idx", "reg_pop_ptr", "reg_pop_idx",
        "mkt_bldg_ptr", "mkt_bldg_idx", "mkt_pop_ptr", "mkt_pop_idx",
        "mkt_reg_ptr", "mkt_reg_idx",
    )

    def __init__(self, state) -> None:
        n_r = int(state.region_id.shape[0])
        n_m = int(state.market_id.shape[0])
        self.reg_bldg_ptr, self.reg_bldg_idx = build_csr(state.bldg_region_id, n_r)
        self.reg_pop_ptr, self.reg_pop_idx = build_csr(state.pop_region_id, n_r)
        bldg_mkt = lookup_keys(state.bldg_region_id, state.region_market_id)
        pop_mkt = lookup_keys(state.pop_region_id, state.region_market_id)
        self.mkt_bldg_ptr, self.mkt_bldg_idx = build_csr(bldg_mkt, n_m)
        self.mkt_pop_ptr, self.mkt_pop_idx = build_csr(pop_mkt, n_m)
        self.mkt_reg_ptr, self.mkt_reg_idx = build_csr(state.region_market_id, n_m)
