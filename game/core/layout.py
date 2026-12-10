"""B2-FIX-02 (N01): row layout of pops and buildings.

Rows of the pop and building groups are storage positions, not identities (identities are the permanent
UIDs). ``permute_rows`` stores the same world with the rows of one group in another order: every per-row
array of the group moves with its row, and every reference to a row (building owners, cargo buyers and
sellers, the construction queue, the building key tables) is rewritten to the row's new position.

Pop model 2 contract (checked by tests/test_b2_fix02_layout.py): the simulation's results do not depend on
the row layout. A world and the same world with its pop or building rows permuted produce, week by week,
the same state per UID and the same commands. The legacy model (pop model 1) keeps its row-ordered
behaviour and its reference hashes; this module is only a tool there.
"""

from __future__ import annotations

from dataclasses import fields

import numpy as np

from game.core.constants import OWNER_POP, decode_owner_entity_id, encode_owner_entity_id
from game.core.state import SimState

GROUPS = {"pop": "pop_id", "bldg": "bldg_id"}


def _group_arrays(state: SimState, group: str) -> list[str]:
    key = GROUPS[group]
    n = int(getattr(state, key).shape[0])
    out = []
    for f in fields(SimState):
        if f.name == key or not f.name.startswith(group + "_"):
            continue
        v = getattr(state, f.name)
        if isinstance(v, np.ndarray) and v.ndim >= 1 and v.shape[0] == n:
            out.append(f.name)
    return out


def _remap_pop_refs(arr: np.ndarray, new_of_old: np.ndarray) -> np.ndarray:
    out = arr.copy()
    n = new_of_old.shape[0]
    for i in range(out.shape[0]):
        etype, eidx = decode_owner_entity_id(int(out[i]))
        if etype == OWNER_POP and 0 <= eidx < n:
            out[i] = encode_owner_entity_id(OWNER_POP, int(new_of_old[eidx]))
    return out


def permute_rows(state: SimState, group: str, order) -> None:
    """Reorder the rows of `group` ("pop" or "bldg") in place: new row i is old row order[i]."""
    key = GROUPS[group]
    n = int(getattr(state, key).shape[0])
    order = np.asarray(order, dtype=np.int64)
    if order.shape != (n,) or not np.array_equal(np.sort(order), np.arange(n)):
        raise ValueError(f"{group}: order is not a permutation of {n} rows")
    new_of_old = np.empty(n, dtype=np.int64)
    new_of_old[order] = np.arange(n)
    for name in _group_arrays(state, group):
        setattr(state, name, np.ascontiguousarray(getattr(state, name)[order]))
    if group == "pop":
        state.bldg_owner_entity_id = _remap_pop_refs(state.bldg_owner_entity_id, new_of_old)
        state.escrow_buyer_entity_id = _remap_pop_refs(state.escrow_buyer_entity_id, new_of_old)
        state.escrow_seller_entity_id = _remap_pop_refs(state.escrow_seller_entity_id, new_of_old)
        return
    o = order.tolist()
    for name in ("bldg_idx_to_key", "bldg_display_names"):
        lst = getattr(state, name)
        if len(lst) == n:
            setattr(state, name, [lst[i] for i in o])
    state.bldg_code_to_idx = {k: int(new_of_old[v]) for k, v in state.bldg_code_to_idx.items()}
    for item in state.construction_queue:
        b = int(item["building_id"])
        if 0 <= b < n:
            item["building_id"] = int(new_of_old[b])


def uid_order(state: SimState, group: str) -> np.ndarray:
    """Rows of `group` sorted by permanent UID (the canonical order)."""
    return np.argsort(getattr(state, f"{group}_uid"), kind="stable")


def align_to(state: SimState, reference: SimState) -> None:
    """Permute the pop and building rows of `state` so each row holds the UID `reference` holds there."""
    for group in GROUPS:
        uids = getattr(state, f"{group}_uid")
        ref = getattr(reference, f"{group}_uid")
        if uids.shape != ref.shape:
            raise ValueError(f"{group}: {uids.shape[0]} rows vs {ref.shape[0]} in the reference")
        pos = {int(u): i for i, u in enumerate(uids.tolist())}
        if len(pos) != uids.shape[0]:
            raise ValueError(f"{group}: duplicate UIDs")
        try:
            order = np.array([pos[int(u)] for u in ref.tolist()], dtype=np.int64)
        except KeyError as exc:
            raise ValueError(f"{group}: UID {exc} missing") from None
        permute_rows(state, group, order)


def state_differences(a: SimState, b: SimState, limit: int = 10) -> list[str]:
    """Fields that differ bit for bit between two states stored in the same layout."""
    out: list[str] = []
    for f in fields(SimState):
        va, vb = getattr(a, f.name), getattr(b, f.name)
        if isinstance(va, np.ndarray):
            same = va.shape == vb.shape and va.dtype == vb.dtype and va.tobytes() == vb.tobytes()
            if not same:
                detail = ""
                if va.shape == vb.shape and va.dtype.kind in "fiub":
                    d = np.flatnonzero((va != vb).reshape(va.shape[0], -1).any(axis=1)) if va.ndim else []
                    if len(d):
                        i = int(d[0])
                        detail = f" first row {i}: {va[i]!r} vs {vb[i]!r}"
                        if va.dtype.kind == "f":
                            detail += f" max|d|={float(np.nanmax(np.abs(va.astype(np.float64) - vb.astype(np.float64)))):.3g}"
                out.append(f"{f.name}{detail}")
        elif va != vb:
            out.append(f"{f.name} (non-array)")
        if len(out) >= limit:
            break
    return out


def is_canonical(state: SimState) -> bool:
    """Pop model 2 contract: pop and building rows are stored in ascending permanent-UID order."""
    for group in GROUPS:
        u = getattr(state, f"{group}_uid")
        if u.shape[0] > 1 and not bool((u[1:] > u[:-1]).all()):
            return False
    return True


def _remap_ledgers(state: SimState, group: str, new_of_old: np.ndarray) -> None:
    """Rewrite this week's movement / income ledger rows after a permutation (audit data follows the rows)."""
    n = new_of_old.shape[0]

    def remap(idx: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
        out = idx.copy()
        ok = (out >= 0) & (out < n)
        if mask is not None:
            ok &= mask
        out[ok] = new_of_old[out[ok]]
        return out

    def remap_start(arr: np.ndarray) -> np.ndarray:
        out = np.zeros(n, dtype=arr.dtype)
        k = min(arr.shape[0], n)
        out[new_of_old[:k]] = arr[:k]
        return out

    from game.population import income_ledger as IL
    from game.population import movement_ledger as M

    if group == "pop":
        led = M.current(state)
        if led is not None:
            a = led.arrays()
            a["src"], a["dst"] = remap(a["src"]), remap(a["dst"])
            led._chunks = [a]
            if getattr(led, "start_size", None) is not None:
                led.start_size = remap_start(led.start_size)
    inc = IL.current(state)
    if inc is not None:
        ent = IL.ENT_POP if group == "pop" else IL.ENT_BUILDING
        inc.payer = [remap(p, t == ent) for p, t in zip(inc.payer, inc.payer_type)]
        inc.payee = [remap(p, t == ent) for p, t in zip(inc.payee, inc.payee_type)]
        key = "pop" if group == "pop" else "bldg"
        if key in inc.start and inc.start[key].shape[0] == n:
            inc.start[key] = inc.start[key][np.argsort(new_of_old, kind="stable")]


def canonicalize(state: SimState) -> bool:
    """Pop model 2: put pop and building rows back in UID order (rewriting every reference and this week's
    ledgers). A re-used empty row takes a new, larger UID in the middle of the pop rows; this restores the
    canonical layout so the results depend on identities only. No-op (False) for the legacy model or when
    the layout is already canonical."""
    if int(state.pop_model_version) != 2:
        return False
    changed = False
    for group in ("bldg", "pop"):
        u = getattr(state, f"{group}_uid")
        if u.shape[0] > 1 and not bool((u[1:] > u[:-1]).all()):
            order = np.argsort(u, kind="stable")
            new_of_old = np.empty(order.shape[0], dtype=np.int64)
            new_of_old[order] = np.arange(order.shape[0])
            permute_rows(state, group, order)
            _remap_ledgers(state, group, new_of_old)
            changed = True
    return changed
