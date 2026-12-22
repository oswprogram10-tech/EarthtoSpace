r"""Local-good fee split probe (TELECOM-REVENUE-REAL-SUPPLY-R1). Reads the state only; the game is unchanged.

Residents pay each week for local transport, services, comms, electricity, thermal, habitation and shielding
(game.economy.market stage 4, part 3a). This probe watches that payment and its split between the facilities:

    paid      what the residents of a region actually paid for one local good (sum of filled qty x price)
    supply    each facility's real contribution to that good, as stage 2 counts it
              (game.economy.infrastructure: qty x level x employment x efficiency, same buildings skipped)
    old/new   the split by the old weights (qty x level x efficiency) and by the real contribution
    actual    the facility's whole stage-4 revenue this week (market sales and contracts included)

    .venv\Scripts\python tools/local_fee_split_probe.py run --scenario data/scenario_2035.json --seed 42 --weeks 104 \
        --build EUR:earth_geo_station:building.hydroponic_farm@0 --report-weeks 104 --region earth_geo_station \
        [--all-ai] [--save-at 103 D:\ets_tmp\fee\w103.ets] [--json out.json]
    .venv\Scripts\python tools/local_fee_split_probe.py replay --save D:\ets_tmp\fee\w103.ets --region earth_geo_station \
        [--json out.json]

``replay`` loads a saved game and plays one week: run it with the old code and with the new code from the same file,
and the difference of ``actual`` per facility is exactly the change of the fee split (nothing else in stage 4 differs).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.core.constants import GOOD_CODE_BY_ID, LOCAL_GOOD_OFFSET  # noqa: E402

LOCAL_FEE_GOODS = range(2, 9)  # stage 4 part 3a: local.electricity .. local.shielding


class _Probe:
    """Duck-typed stand-in for the engine's optional weekly flow hook; chains to the real one when it exists."""

    _HOOKS = ("before_arrivals", "after_arrivals", "after_infrastructure", "after_market", "after_production",
              "after_life_support", "end_week")

    def __init__(self, inner, weeks: set[int], regions: list[int]):
        self.inner, self.weeks, self.regions = inner, weeks, regions
        self.records: list[dict] = []
        for name in self._HOOKS:
            if not hasattr(self, name):
                setattr(self, name, self._chain(name))

    def _chain(self, name):
        def call(st, *a, **k):
            if self.inner is not None:
                return getattr(self.inner, name)(st, *a, **k)
            return None
        return call

    def after_market(self, st, *a, **k):
        week = int(st.current_week)
        for r in self.regions:
            if self.weeks is None:  # scan: keep only weeks where a facility is paid for supply it did not deliver
                rec = split_record(st, r, week)
                if any(f["old"] > 0.0 and f["w_new"] <= 0.0 for g in rec["goods"].values()
                       for f in g["facilities"].values()):
                    self.records.append(rec)
            elif week in self.weeks:
                self.records.append(split_record(st, r, week))
        if self.inner is not None:
            return self.inner.after_market(st, *a, **k)
        return None

    def __getattr__(self, name):  # anything else the engine may ask the hook for
        if self.__dict__.get("inner") is not None:
            return getattr(self.inner, name)
        raise AttributeError(name)


def _weights(st, r: int, gid: int) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for b in np.flatnonzero(st.bldg_region_id == r):
        b = int(b)
        if st.bldg_is_bankrupt[b] != 0:
            continue
        lvl, emp, eff = float(st.bldg_level[b]), float(st.bldg_employment_ratio[b]), float(st.bldg_efficiency[b])
        old = new = 0.0
        for slot in range(4):
            if int(st.bldg_out_good_ids[b, slot]) == gid:
                q = float(st.bldg_out_qty_per_lvl[b, slot])
                old += q * lvl * eff
                new += q * lvl * emp * eff
        if old > 0.0 or new > 0.0:
            out[b] = {"def_id": int(st.bldg_def_id[b]), "level": int(st.bldg_level[b]), "employment": emp,
                      "efficiency": eff, "w_old": old, "w_new": new}
    return out


def split_record(st, r: int, week: int) -> dict:
    """One region, one week, right after stage 4: the residents' payment per local good and its two splits."""
    rec = {"week": week, "region": int(r), "goods": {}, "actual_revenue": {}}
    pops = np.flatnonzero((st.pop_region_id == r) & (st.pop_size > 0))
    for lg in LOCAL_FEE_GOODS:
        gid = LOCAL_GOOD_OFFSET + lg
        price = float(st.region_local_goods[r, lg, 2])
        paid = float(sum(float(st.pop_alloc_good_qty[p, gid]) * price for p in pops))
        ws = _weights(st, r, gid)
        if paid <= 0.0 and not ws:
            continue
        s_old = sum(v["w_old"] for v in ws.values())
        s_new = sum(v["w_new"] for v in ws.values())
        rows = {}
        for b, v in ws.items():
            rows[str(b)] = dict(v, old=paid * v["w_old"] / s_old if s_old > 0.0 else 0.0,
                                new=paid * v["w_new"] / s_new if s_new > 0.0 else 0.0)
        rec["goods"][GOOD_CODE_BY_ID[gid]] = {
            "price": price, "paid": paid, "supply_stage2": float(st.region_local_goods[r, lg, 0]),
            "sum_w_new": s_new, "to_treasury_old": paid if s_old <= 0.0 else 0.0,
            "to_treasury_new": paid if s_new <= 0.0 else 0.0, "facilities": rows}
    for b in np.flatnonzero(st.bldg_region_id == r):
        rec["actual_revenue"][str(int(b))] = float(st.bldg_revenue[int(b)])
    return rec


def _parse_build(spec: str, st) -> tuple[int, int, str, int]:
    who, rest = spec.split(":", 1)
    site, rest = rest.split(":", 1)
    key, week = rest.rsplit("@", 1)
    cid = st.country_code_to_idx[who] if who in st.country_code_to_idx else int(who)
    return cid, int(st.region_code_to_idx[site]), key, int(week)


def _find_building(st, spec: str) -> int:
    """REGION_CODE:DEF_ID -> the one building of that definition in that region."""
    site, def_id = spec.split(":")
    r = int(st.region_code_to_idx[site])
    hits = np.flatnonzero((st.bldg_region_id == r) & (st.bldg_def_id == int(def_id)))
    if hits.shape[0] != 1:
        raise SystemExit(f"{spec}: {hits.shape[0]} buildings")
    return int(hits[0])


def run(args) -> dict:
    from game.ai import evaluate_all_ai_countries
    from game.core.commands import BuildModuleCommand
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation

    core = SimulationCore.load_scenario(args.scenario, seed=args.seed)
    st = core.state
    regions = [int(st.region_code_to_idx[c]) for c in args.region]
    probe = _Probe(core.arcadia_flow, None if args.scan else set(args.report_weeks), regions)
    core.arcadia_flow = probe
    skip_ai = {st.country_code_to_idx[c] if c in st.country_code_to_idx else int(c) for c in args.ai_except}
    builds = [_parse_build(s, st) for s in args.build]
    money0 = float(core.get_total_system_money())
    money_log = []
    for _ in range(args.weeks):
        w = int(st.current_week)
        if args.save_at is not None and w == int(args.save_at[0]):
            core.arcadia_flow = probe.inner
            save_simulation(core, args.save_at[1])
            core.arcadia_flow = probe
        cmds = []
        if args.all_ai:
            cids = [c for c in range(int(st.country_id.shape[0])) if c not in skip_ai]
            cmds.extend(evaluate_all_ai_countries(core.create_snapshot(), cids))
        cmds.extend(BuildModuleCommand(country_id=c, site_id=s, module_type_id=k) for c, s, k, wk in builds if wk == w)
        if cmds:
            core.enqueue_commands(cmds)
        core.step_week()
        money_log.append(float(core.get_total_system_money()))
    return {"scenario": args.scenario, "seed": args.seed, "all_ai": bool(args.all_ai), "weeks": args.weeks,
            "builds": args.build, "ai_except": args.ai_except, "scan": bool(args.scan), "state_hash": st.compute_state_hash(), "money_start": money0, "money_end": money_log[-1] if money_log else money0,
            "records": probe.records}


def replay(args) -> dict:
    from game.core.persistence import load_simulation

    core = load_simulation(args.save)
    st = core.state
    regions = [int(st.region_code_to_idx[c]) for c in args.region]
    probe = _Probe(core.arcadia_flow, {int(st.current_week)}, regions)
    core.arcadia_flow = probe
    forced = []
    for spec in args.zero_employment:  # forced condition for the defect case: this facility has no staff this week
        b = _find_building(st, spec)
        st.bldg_employment_ratio[b] = np.float32(0.0)
        forced.append(b)
    money0 = float(core.get_total_system_money())
    core.step_week()
    return {"save": str(args.save), "zero_employment": forced, "money_start": money0, "money_end": float(core.get_total_system_money()),
            "state_hash": st.compute_state_hash(), "records": probe.records}


def summary(res: dict) -> list[str]:
    lines = []
    for rec in res["records"]:
        for good, g in rec["goods"].items():
            if g["paid"] <= 0.0:
                continue
            lines.append(f"week {rec['week']} region {rec['region']} {good}: paid {g['paid']:.6f} "
                         f"(stage-2 supply {g['supply_stage2']:.3f})")
            for b, f in g["facilities"].items():
                lines.append(f"  bldg {b} def {f['def_id']} lvl {f['level']} emp {f['employment']:.4f} "
                             f"eff {f['efficiency']:.4f}: old {f['old']:.6f} new {f['new']:.6f} "
                             f"actual revenue {rec['actual_revenue'].get(b, 0.0):.6f}")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--scenario", default="data/scenario_2035.json")
    r.add_argument("--seed", type=int, default=42)
    r.add_argument("--weeks", type=int, default=104)
    r.add_argument("--all-ai", action="store_true")
    r.add_argument("--build", action="append", default=[], help="COUNTRY:REGION_CODE:building.key@WEEK")
    r.add_argument("--report-weeks", type=int, nargs="*", default=[104])
    r.add_argument("--region", action="append", default=[])
    r.add_argument("--ai-except", action="append", default=[], help="with --all-ai: countries the AI does not run")
    r.add_argument("--scan", action="store_true", help="report every week a facility is paid for supply it lacks")
    r.add_argument("--save-at", nargs=2, metavar=("WEEK", "PATH"))
    r.add_argument("--json")
    p = sub.add_parser("replay")
    p.add_argument("--save", required=True)
    p.add_argument("--region", action="append", default=[])
    p.add_argument("--zero-employment", action="append", default=[], metavar="REGION_CODE:DEF_ID",
                   help="forced test condition: this facility has no staff in the replayed week")
    p.add_argument("--json")
    a = ap.parse_args(argv)
    res = run(a) if a.cmd == "run" else replay(a)
    for line in summary(res):
        print(line)
    print(f"money {res['money_start']:.6f} -> {res['money_end']:.6f}  hash {res['state_hash'][:12]}")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
