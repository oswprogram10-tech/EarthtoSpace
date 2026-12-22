"""B2-FIX-02 (N01): row layout of pops and buildings.

Rows of the pop and building groups are storage positions, not identities (identities are the permanent
UIDs). ``permute_rows`` stores the same world with the rows of one group in another order: every per-row
array of the group moves with its row, and every reference to a row (building owners, cargo buyers and
sellers, the construction queue, the building key tables) is rewritten to the row's new position.

Pop model 2 contract (checked by tests/test_b2_fix02_layout.py): the simulation's results do not depend on
the row layout. A world and the same world with its pop or building rows permuted produce, week by week,
the same state per UID and the same commands. The legacy model (pop model 1) keeps its row-ordered
behaviour and its reference hashes; this module is only a tool there.

Three kinds of number name a pop or a building (B2-FIX-03 B202-04):
- the permanent UID (``pop_uid`` / ``bldg_uid``): the identity; unique, never re-used;
- the external id (``pop_id`` / ``bldg_id``): the scenario file's "id" of the entity (loader.py; building owners
  name pops by it, owners.py shows it, pre-UID saves derive UIDs from it). It belongs to the entity and moves
  with its row like every other per-row value. Entities made during play get a number by the legacy rules
  (append: the row count at that moment; region split: max + 1), which is not unique: it is never used to
  find an entity;
- the dense row index: a storage position, valid only until rows move. References between rows (building
  owners, cargo buyers / sellers, the construction queue, the building key tables) are row indices and are
  rewritten by ``permute_rows``. The weekly ledgers keep the UIDs they recorded and only re-read the layout
  (``sync_ledgers``); see game.population.income_ledger / movement_ledger.
"""



from __future__ import annotations

from dataclasses import fields

import numpy as np

from game.core.constants import OWNER_CORP, OWNER_POP, decode_owner_entity_id, encode_owner_entity_id
from game.core.state import SimState

GROUPS = {"pop": "pop_id", "bldg": "bldg_id"}
_OWNER_COLUMNS = ("bldg_owner_entity_id", "escrow_buyer_entity_id", "escrow_seller_entity_id")
_CORP_COLUMNS = ("corp_id", "corp_hq_country_id", "corp_capital")


def _group_arrays(state: SimState, group: str) -> list[str]:
    key = GROUPS[group]
    n = int(getattr(state, key).shape[0])
    out = []
    for f in fields(SimState):
        # every per-row array of the group, the external id (pop_id / bldg_id) included: it belongs to the entity
        if not f.name.startswith(group + "_") and f.name != key:
            continue
        v = getattr(state, f.name)
        if isinstance(v, np.ndarray) and v.ndim >= 1 and v.shape[0] == n:
            out.append(f.name)
    return out


def _remap_refs(arr: np.ndarray, new_of_old: np.ndarray, owner_type: int) -> np.ndarray:
    out = arr.copy()
    n = new_of_old.shape[0]
    for i in range(out.shape[0]):
        etype, eidx = decode_owner_entity_id(int(out[i]))
        if etype == owner_type and 0 <= eidx < n:
            out[i] = encode_owner_entity_id(owner_type, int(new_of_old[eidx]))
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
        for name in _OWNER_COLUMNS:
            setattr(state, name, _remap_refs(getattr(state, name), new_of_old, OWNER_POP))
        sync_ledgers(state)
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
    sync_ledgers(state)


def permute_corporations(state: SimState, order) -> None:
    """Reorder the corporation rows in place (new row i is old row order[i]) with every reference to them.

    The game itself never moves corporation rows; this is the tool that checks nothing depends on their position. It is
    kept out of GROUPS (canonical order, ``align_to``) so no existing save or run is laid out differently. This week's
    income ledger names corporations by the rows of its own week: read it before moving rows."""
    n = int(state.corp_id.shape[0])
    order = np.asarray(order, dtype=np.int64)
    if order.shape != (n,) or not np.array_equal(np.sort(order), np.arange(n)):
        raise ValueError(f"corp: order is not a permutation of {n} rows")
    new_of_old = np.empty(n, dtype=np.int64)
    new_of_old[order] = np.arange(n)
    for name in _CORP_COLUMNS:
        setattr(state, name, np.ascontiguousarray(getattr(state, name)[order]))
    for name in _OWNER_COLUMNS:
        setattr(state, name, _remap_refs(getattr(state, name), new_of_old, OWNER_CORP))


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


def sync_ledgers(state: SimState) -> None:
    """Tell this week's movement / income ledgers where every UID is stored now. The ledgers keep the UIDs they
    recorded (nothing is rewritten); their row view follows the new layout, and a UID whose row was re-used
    for a new cohort keeps its own records instead of passing them to the new cohort."""
    from game.population import income_ledger as IL
    from game.population import movement_ledger as M

    for led in (M.current(state), IL.current(state)):
        if led is not None:
            led.sync(state)


def canonicalize(state: SimState) -> bool:
    """Pop model 2: put pop and building rows back in UID order (rewriting every reference; the ledgers are
    re-synced by UID). A re-used empty row takes a new, larger UID in the middle of the pop rows; this restores the
    canonical layout so the results depend on identities only. No-op (False) for the legacy model or when
    the layout is already canonical."""
    if int(state.pop_model_version) != 2:
        return False
    changed = False
    for group in ("bldg", "pop"):
        u = getattr(state, f"{group}_uid")
        if u.shape[0] > 1 and not bool((u[1:] > u[:-1]).all()):
            permute_rows(state, group, np.argsort(u, kind="stable"))
            changed = True
    # rows may also have been appended or re-used in place without breaking the order: always re-sync
    sync_ledgers(state)
    return changed
