"""B2-FIX-03 B202-01 reproduction: in ONE real tick (1836, seed 42, week 1) a new pop row is appended in one
region and an empty middle row of a 48-cohort region is re-used, both by stage-8 hiring.

The expected values are taken independently of game.core.layout: the stage-7 start cash of every pop is
recorded by UID when the engine opens the income ledger, and the stage-7 end cash by UID when stage 8 starts.
After the tick the script checks, per UID:
  - the ledger's start balance for the row that now holds the UID (current-row view);
  - start + ledger net == stage-7 end, for every UID that existed at stage 7 (re-used-away UIDs included);
  - a UID created after stage 7 has start 0 and no ledger rows;
  - IL.check / M.check report nothing.

    .venv\\Scripts\\python tools/b2_fix03/repro_b202_01.py [--json OUT]

Exit 0 only if every check passes. Written for B2-FIX-03 from the B2-AUDIT-02 description (Codex's own script
was not available here); it does not change any state the engine would not change.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core  # noqa: E402,F401
from game.core import engine as E  # noqa: E402
from game.core.constants import (  # noqa: E402
    MAX_POP_GROUPS_PER_REGION, OWNER_POP, PROF_LABORER, PROF_OFFICER_SOLDIER, PROF_UNEMPLOYED,
)
from game.core.engine import SimulationCore  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as M  # noqa: E402
from game.population.lifecycle import _append_pop_cohort  # noqa: E402

S1836 = str(ROOT / "data" / "scenario_1836.json")


def _owned_pop_rows(st) -> set[int]:
    owners = st.bldg_owner_entity_id.astype(np.int64)
    return set((owners[((owners >> 56) & 0xFF) == OWNER_POP] & 0xFFFFFFFF).tolist())


def build(seed: int = 42, reuse_region: int = 2, append_region: int = 9, extra_reuse: int = 0, extra_append: int = 0,
          n_reuse: int | None = None, n_append: int | None = None):
    """World where stage-8 hiring re-uses a middle row of `reuse_region` (at the 48-row cap) and appends a new
    cohort in `append_region` (under the cap) in the same tick. extra_*: more regions doing the same.
    n_reuse / n_append (optional) give the total number of regions of each kind directly (0 = none)."""
    core = SimulationCore.load_scenario(S1836, seed=seed)
    st = core.state
    owned = _owned_pop_rows(st)
    n_r = int(st.region_id.shape[0])
    open_b = (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0) & (st.bldg_throttle > 1e-6)
    cand = [r for r in range(n_r) if (open_b & (st.bldg_region_id == r)).any()
            and len([p for p in np.flatnonzero(st.pop_region_id == r).tolist() if p not in owned]) >= 2]
    if n_reuse is not None:
        extra_reuse = max(n_reuse - 1, 0)
    if n_append is not None:
        extra_append = max(n_append - 1, 0)
    reuse_regions = [reuse_region] + [r for r in cand if r not in (reuse_region, append_region)][:extra_reuse]
    append_regions = [append_region] + [r for r in cand if r not in reuse_regions + [append_region]][:extra_append]
    if n_reuse == 0:
        reuse_regions = []
    if n_append == 0:
        append_regions = []
    info = {"reuse": [], "append": []}
    culture = 900
    for r in reuse_regions:
        rows = [p for p in np.flatnonzero(st.pop_region_id == r).tolist() if p not in owned]
        mid = int(rows[1])
        st.pop_size[mid] = 0
        st.pop_cash[mid] = 0.0
        st.pop_profession[mid] = PROF_LABORER
        st.pop_culture[mid] = culture
        culture += 1
        st.pop_size[(st.pop_region_id == r) & (st.pop_profession == PROF_OFFICER_SOLDIER)] = 0
        st.bldg_employed_by_prof[st.bldg_region_id == r, PROF_OFFICER_SOLDIER] = 0
        src = _append_pop_cohort(st, r, PROF_UNEMPLOYED, culture, 0, 0, 100, 10.0, 1000.0, 10.0, 0.4, 0.1, 0.2)
        culture += 1
        c = 3000 + 100 * r
        while int((st.pop_region_id == r).sum()) < MAX_POP_GROUPS_PER_REGION:
            _append_pop_cohort(st, r, PROF_LABORER, c, 0, 0, 0, 10.0, 1.0, 10.0, 0.5, 0.3, 0.3)  # cash 1: kept
            c += 1
        b = int(np.flatnonzero((st.bldg_region_id == r) & open_b)[0])
        st.bldg_job_slots[b, PROF_OFFICER_SOLDIER] = 20
        info["reuse"].append({"region": r, "mid_row": mid, "mid_uid": int(st.pop_uid[mid]), "src_uid": int(st.pop_uid[src])})
    for r in append_regions:
        st.pop_size[(st.pop_region_id == r) & (st.pop_profession == PROF_OFFICER_SOLDIER)] = 0
        st.bldg_employed_by_prof[st.bldg_region_id == r, PROF_OFFICER_SOLDIER] = 0
        src = _append_pop_cohort(st, r, PROF_UNEMPLOYED, culture, 0, 0, 100, 10.0, 1000.0, 10.0, 0.4, 0.1, 0.2)
        culture += 1
        b = int(np.flatnonzero((st.bldg_region_id == r) & open_b)[0])
        st.bldg_job_slots[b, PROF_OFFICER_SOLDIER] = 20
        info["append"].append({"region": r, "src_uid": int(st.pop_uid[src])})
    core = SimulationCore(st)  # re-enter: canonical layout before the tick
    return core, info


class Probe:
    """Records stage-7 start / end cash by UID through the engine's own hook points (not through layout)."""

    def __init__(self):
        self.start: dict[int, float] = {}
        self.end: dict[int, float] = {}
        self.rows_at_s7 = 0
        self._begin = IL.begin
        self._s8 = E.stage8_pops_lifecycle

    def __enter__(self):
        probe = self

        def begin(state, week):
            probe.start = {int(u): float(c) for u, c in zip(state.pop_uid.tolist(), state.pop_cash.tolist())}
            probe.rows_at_s7 = int(state.pop_id.shape[0])
            return probe._begin(state, week)

        def s8(state):
            probe.end = {int(u): float(c) for u, c in zip(state.pop_uid.tolist(), state.pop_cash.tolist())}
            return probe._s8(state)

        E._income.begin = begin
        E.stage8_pops_lifecycle = s8
        return self

    def __exit__(self, *exc):
        E._income.begin = self._begin
        E.stage8_pops_lifecycle = self._s8


def check_tick(core, probe: Probe) -> dict:
    st = core.state
    led = IL.current(st)
    a = led.arrays()
    uid_now = st.pop_uid.tolist()
    out: dict = {"rows_at_stage7": probe.rows_at_s7, "rows_after": len(uid_now),
                 "hire_rows": int((M.current(st).arrays()["kind"] == M.HIRE).sum()),
                 "hire_people": int(M.current(st).arrays()["n"][M.current(st).arrays()["kind"] == M.HIRE].sum())}
    # 1) current-row view of the start balances
    start_rows = led.start["pop"]
    bad_start = []
    for i, u in enumerate(uid_now):
        want = probe.start.get(u, 0.0)  # a UID created after stage 7 starts at 0
        got = float(start_rows[i]) if i < start_rows.shape[0] else float("nan")
        if not (got == want):
            bad_start.append((u, want, got))
    out["start_mismatch_rows"] = len(bad_start)
    out["start_mismatch_first"] = bad_start[:3]
    # 2) per-UID audit at the stage-7 time point: start + net == stage-7 end, for every stage-7 UID
    pay = a["payee_type"] == IL.ENT_POP
    paid = a["payer_type"] == IL.ENT_POP
    if "payee_uid" in a:
        rec_in, rec_out = a["payee_uid"][pay], a["payer_uid"][paid]
    else:  # pre-fix ledger: rows only, interpreted through the current layout (what a consumer sees)
        rec_in = np.array([uid_now[i] if 0 <= i < len(uid_now) else -1 for i in a["payee"][pay].tolist()], dtype=np.int64)
        rec_out = np.array([uid_now[i] if 0 <= i < len(uid_now) else -1 for i in a["payer"][paid].tolist()], dtype=np.int64)
    net: dict[int, float] = {}
    for u, x in zip(rec_in.tolist(), a["amount"][pay].tolist()):
        net[u] = net.get(u, 0.0) + x
    for u, x in zip(rec_out.tolist(), a["amount"][paid].tolist()):
        net[u] = net.get(u, 0.0) - x
    bad_audit = []
    for u, s in probe.start.items():
        want = probe.end[u]
        got = s + net.get(u, 0.0)
        if abs(got - want) > 1e-6 + 1e-9 * abs(want):
            bad_audit.append((u, want, got))
    new_uids = set(uid_now) - set(probe.start)
    out["new_uids"] = sorted(new_uids)
    out["retired_uids"] = sorted(set(probe.start) - set(uid_now))
    out["audit_mismatch_uids"] = len(bad_audit)
    out["audit_mismatch_first"] = bad_audit[:3]
    out["ledger_rows_on_new_uids"] = int(sum(1 for u in rec_in.tolist() + rec_out.tolist() if u in new_uids))
    out["IL.check"] = IL.check(st)[:3]
    out["M.check"] = M.check(st)[:3]
    out["ok"] = (not bad_start and not bad_audit and out["ledger_rows_on_new_uids"] == 0
                 and not out["IL.check"] and not out["M.check"] and out["hire_rows"] > 0
                 and len(out["new_uids"]) >= 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--extra-reuse", type=int, default=0)
    ap.add_argument("--extra-append", type=int, default=0)
    args = ap.parse_args(argv)
    core, info = build(extra_reuse=args.extra_reuse, extra_append=args.extra_append)
    with Probe() as probe:
        core.step_week()
    res = {"fixture": info, **check_tick(core, probe)}
    for k, v in res.items():
        print(f"{k}: {v}")
    if args.json:
        args.json.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("RESULT", "PASS" if res["ok"] else "FAIL")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
