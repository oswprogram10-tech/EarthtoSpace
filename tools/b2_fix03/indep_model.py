"""B2-FIX-03 independent model of the row contract (B202-01 / B202-04), shared by the tests and the evidence runs.

Written apart from game.core.layout: ``indep_permute`` permutes rows and rewrites every row reference itself,
``uid_form`` turns a whole SimState into a layout-free form (rows sorted by permanent UID, row references
replaced by UIDs), ``ledger_form`` does the same for the week's movement / income ledgers and asserts that their
current-row views agree with the UIDs they recorded.
"""

from __future__ import annotations

import copy
from dataclasses import fields

import numpy as np

from game.ai import evaluate_all_ai_countries
from game.core.constants import OWNER_POP
from game.core.state import SimState
from game.population import income_ledger as IL
from game.population import movement_ledger as M

POP_REFS = ("bldg_owner_entity_id", "escrow_buyer_entity_id", "escrow_seller_entity_id")
LOW32 = np.int64(0xFFFFFFFF)


# --- independent model ---------------------------------------------------------------------------------
def _row_fields(st: SimState, group: str) -> list[str]:
    n = int(getattr(st, f"{group}_uid").shape[0])
    out = []
    for f in fields(SimState):
        v = getattr(st, f.name)
        if isinstance(v, np.ndarray) and v.ndim and v.shape[0] == n and f.name.split("_", 1)[0] == group:
            out.append(f.name)
    # no array of another prefix may be a per-row array of this group (it would not be permuted)
    for f in fields(SimState):
        v = getattr(st, f.name)
        if isinstance(v, np.ndarray) and v.ndim and v.shape[0] == n and f.name.split("_", 1)[0] != group:
            assert f.name.split("_", 1)[0] in ("pop", "bldg"), f"{f.name} has the length of the {group} rows"
    return out


def _pop_ref_parts(a: np.ndarray):
    a = a.astype(np.int64)
    return (a >> np.int64(56)) & np.int64(0xFF), a & LOW32


def indep_permute(st: SimState, group: str, order: np.ndarray) -> None:
    """New row i = old row order[i]; every row reference rewritten. Written apart from layout.permute_rows."""
    n = int(getattr(st, f"{group}_uid").shape[0])
    order = np.asarray(order, dtype=np.int64)
    new_row = np.empty(n, dtype=np.int64)
    new_row[order] = np.arange(n)
    for name in _row_fields(st, group):
        setattr(st, name, np.ascontiguousarray(getattr(st, name)[order]))
    if group == "pop":
        for name in POP_REFS:
            a = getattr(st, name).astype(np.int64).copy()
            t, i = _pop_ref_parts(a)
            m = (t == OWNER_POP) & (i < n)
            a[m] = (a[m] & ~LOW32) | new_row[i[m]]
            setattr(st, name, a.astype(getattr(st, name).dtype))
    else:
        st.bldg_idx_to_key = [st.bldg_idx_to_key[int(i)] for i in order]
        st.bldg_display_names = [st.bldg_display_names[int(i)] for i in order]
        st.bldg_code_to_idx = {k: int(new_row[v]) for k, v in st.bldg_code_to_idx.items()}
        for item in st.construction_queue:
            item["building_id"] = int(new_row[int(item["building_id"])])


def uid_form(st: SimState) -> dict:
    """The whole declared state with rows in UID order and row references as UIDs."""
    pu, bu = st.pop_uid.astype(np.int64), st.bldg_uid.astype(np.int64)
    po, bo = np.argsort(pu, kind="stable"), np.argsort(bu, kind="stable")
    pop_rows, bldg_rows = set(_row_fields(st, "pop")), set(_row_fields(st, "bldg"))
    out: dict = {}
    for f in fields(SimState):
        v = getattr(st, f.name)
        if isinstance(v, np.ndarray):
            if f.name in POP_REFS:
                a = v.astype(np.int64).copy()
                t, i = _pop_ref_parts(a)
                m = (t == OWNER_POP) & (i < pu.shape[0])
                a[m] = (a[m] & ~LOW32) | pu[i[m]]
                v = a
            if f.name in pop_rows:
                v = v[po]
            elif f.name in bldg_rows:
                v = v[bo]
            out[f.name] = (v.dtype.str, v.shape, v.tobytes())
        elif f.name in ("bldg_idx_to_key", "bldg_display_names"):
            out[f.name] = [v[int(i)] for i in bo] if len(v) == bu.shape[0] else list(v)
        elif f.name == "bldg_code_to_idx":
            out[f.name] = {k: int(bu[i]) for k, i in v.items()}
        elif f.name == "construction_queue":
            out[f.name] = [{**q, "building_id": int(bu[int(q["building_id"])])} for q in v]
        else:
            out[f.name] = copy.deepcopy(v)
    return out


def form_diff(a: dict, b: dict) -> list[str]:
    return [k for k in a if a[k] != b[k]]


def ledger_form(st: SimState) -> dict:
    """The week's ledgers by UID, plus a check that their current-row view agrees with that UID form."""
    il, mv = IL.current(st), M.current(st)
    out: dict = {}
    if il is not None:
        a = il.frame_arrays()
        rows = sorted(zip(a["kind"].tolist(), a["payer_type"].tolist(),
                          np.where(a["payer_uid"] >= 0, a["payer_uid"], a["payer"]).tolist(), a["payee_type"].tolist(),
                          np.where(a["payee_uid"] >= 0, a["payee_uid"], a["payee"]).tolist(), a["amount"].tolist()))
        out["income_rows"] = rows
        for g, key in (("pop", "pop"), ("bldg", "bldg")):
            by_uid = dict(zip(il.frame_uid[g].tolist(), il.frame_start[key].tolist()))
            out[f"start_{g}"] = sorted(by_uid.items())
            view = il.start[key]
            now = getattr(st, f"{g}_uid").tolist()
            assert view.shape[0] == len(now)
            assert [by_uid.get(u, 0.0) for u in now] == view.tolist(), f"start view of {g} rows"
        if il.frame_bldg_paid is not None:
            for k, v in il.frame_bldg_paid.items():
                by_uid = dict(zip(il.frame_uid["bldg"].tolist(), v.tolist()))
                out[f"bldg_paid_{k}"] = sorted(by_uid.items())
                assert [by_uid.get(u, 0.0) for u in st.bldg_uid.tolist()] == il.bldg_paid[k].tolist()
        cur = il.arrays()
        uid_now = {"pop": st.pop_uid.tolist(), "bldg": st.bldg_uid.tolist()}
        for col in ("payer", "payee"):
            for ent, g in ((IL.ENT_POP, "pop"), (IL.ENT_BUILDING, "bldg")):
                m = cur[col + "_type"] == ent
                for r, u in zip(cur[col][m].tolist(), cur[col + "_uid"][m].tolist()):
                    assert (r == -1 and u not in uid_now[g]) or uid_now[g][r] == u, (col, g, r, u)
    if mv is not None:
        r = mv.recorded()
        out["moves"] = sorted(zip(r["kind"].tolist(), r["src_uid"].tolist(), r["dst_uid"].tolist(), r["n"].tolist(),
                                  r["cash"].tolist()))
        out["move_start"] = sorted(zip(mv.start_uid.tolist(), mv.frame_start_size.tolist()))
    return out


def _step(core, ai=True):
    cmds = []
    if ai:
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id))))
        core.enqueue_commands(cmds)
    core.step_week()
    return [repr(c) for c in cmds]


def _with_references(core, weeks=6):
    """1836 after a few AI weeks (real construction queue and cargo in transit), with pop owners on some
    buildings."""
    st = core.state
    for _ in range(weeks):
        _step(core)
    pops = np.flatnonzero(st.pop_size > 0)[:: max(1, st.pop_size.shape[0] // 7)][:6]
    for b, p in zip(range(3, 3 + len(pops)), pops):
        st.bldg_owner_entity_id[b] = (np.int64(OWNER_POP) << np.int64(56)) | np.int64(p)
    assert st.construction_queue and (st.escrow_status == 0).any(), "queue and cargo references exist"
    return core
