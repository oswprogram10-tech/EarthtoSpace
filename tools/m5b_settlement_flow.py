"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: the whole Shackleton first-settlement flow, week by week, headless.

The test start is built in memory (``SimulationCore.load_scenario(..., m5b_settlement=True)``), written as a save to an
isolated temporary folder (never to data/ or saves/), opened again through the normal load path, and played as USA:

  habitation module order (existing BuildModuleCommand, materials by real cargo) -> support gates -> dispatch
  (``--group PROF=N`` from KSC over the real route) -> landing -> existing hiring/wages -> save + reopen mid-trip
  (``--save-at``) -> withdrawal of ``--withdraw PROF=N`` at ``--withdraw-week`` -> end.

Each row: week, residents, people in transit, employed, wages, habitation supply/demand, SoL, money check, ledger check.

    .venv\\Scripts\\python tools/m5b_settlement_flow.py [--weeks 60] [--group 4=200 --group 6=20] [--save-at 12]
        [--withdraw 6=5 --withdraw-week 40] [--json OUT.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.constants import LOCAL_HABITATION, LOCAL_OXYGEN  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
KSC = "earth_usa_ksc"


def _pairs(xs: list[str]) -> list[tuple[int, int]]:
    return [(int(k), int(v)) for k, v in (x.split("=") for x in xs)]


def run(weeks: int = 60, groups=((4, 200), (6, 20)), save_at: int | None = 12, withdraw=((6, 5),),
        withdraw_week: int = 40, seed: int = 1000, save_dir: Path | None = None) -> dict:
    tmp = Path(save_dir) if save_dir is not None else Path(tempfile.mkdtemp(prefix="m5b_settle_"))
    start = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_settlement=True)
    start.set_player_country(int(start.state.region_owner_country_id[S.site_region(start.state)]))
    path = save_simulation(start, tmp / "m5b_settlement_start.sav")
    core = load_simulation(path, experiment=context_of(start))
    st = core.state
    site = S.site_region(st)
    owner = int(core.player_country_id)
    ksc = int(st.region_code_to_idx[KSC])
    hab = next(int(b) for b in np.flatnonzero(st.bldg_region_id == site) if st.bldg_idx_to_key[int(b)] == S.HAB_KEY)
    core.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=site, module_type_id=S.HAB_KEY)])
    rows: list[dict] = []
    sent = False
    out = {"save_dir": str(tmp), "rejections": [], "events": []}
    for _ in range(weeks):
        w = int(st.current_week)
        if not sent and int(st.bldg_level[hab]) > 0:
            sent = True
            out["dispatch_week"] = w
            out["dispatch_gates"] = [(g.key, g.ok, g.text) for g in S.support_gates(st, sum(n for _, n in groups))]
            core.enqueue_commands([SettlementCommand(country_id=owner, action="dispatch", region_id=ksc, profession=q,
                                                     count=n, request_id=f"flow:{q}") for q, n in groups])
        if withdraw and w == withdraw_week:
            core.enqueue_commands([SettlementCommand(country_id=owner, action="withdraw", region_id=ksc, profession=q,
                                                     count=n, request_id=f"back:{q}") for q, n in withdraw])
        if save_at is not None and w == save_at:
            p = save_simulation(core, tmp / f"m5b_settlement_w{w}.sav")
            h0 = core.get_state_hash()
            core = load_simulation(p, experiment=context_of(core))
            st = core.state
            out["reopened"] = {"week": w, "hash_equal": core.get_state_hash() == h0, "file": p.name,
                               "in_transit": S.people_in_transit(st)}
        m0 = float(st.total_system_money())
        core.step_week()
        bs = np.flatnonzero(st.bldg_region_id == site)
        pops = np.flatnonzero((st.pop_region_id == site) & (st.pop_size > 0))
        dm = float(st.total_system_money()) - m0
        out["rejections"] += [(int(st.current_week), str(c)) for _cmd, c in core.last_command_rejections]
        out["events"] += [(int(st.current_week), e["type"], e.get("voyage_id"), e.get("reason"))
                          for e in core.last_week_events if str(e.get("type", "")).startswith("M5B")]
        rows.append({
            "week": int(st.current_week),
            "hab_level": int(st.bldg_level[hab]),
            "residents": S.residents(st, site),
            "in_transit": S.people_in_transit(st),
            "employed": int(st.bldg_employed_by_prof[bs].sum()),
            "wages": round(float(st.bldg_wages_paid[bs].sum()), 3),
            "hab_supply_demand": [round(float(x), 1) for x in st.region_local_goods[site, LOCAL_HABITATION, :2]],
            "o2_deficit": round(float(st.region_local_goods[site, LOCAL_OXYGEN, 3]), 4),
            "sol": [round(float(st.pop_sol[p]), 2) for p in pops],
            "money_check": round(dm - (float(st.tick_money_minted) - float(st.tick_money_burned)), 6),
            "ledger_check": moves.check(st)[:1],
            "hash": core.get_state_hash()[:16],
        })
    out["rows"] = rows
    out["totals"] = dict(st.m5b_settlement["totals"])
    out["voyages"] = [{k: v[k] for k in ("id", "kind", "status", "profession", "n", "boarded_week", "arrived_week")}
                      for v in st.m5b_settlement["voyages"]]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--group", action="append", default=[], metavar="PROF=N")
    ap.add_argument("--save-at", type=int, default=12)
    ap.add_argument("--withdraw", action="append", default=[], metavar="PROF=N")
    ap.add_argument("--withdraw-week", type=int, default=40)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    groups = _pairs(a.group) or [(4, 200), (6, 20)]
    withdraw = _pairs(a.withdraw) if a.withdraw else [(6, 5)]
    out = run(a.weeks, groups, a.save_at, withdraw, a.withdraw_week, a.seed)
    for r in out["rows"]:
        print(r)
    print({k: v for k, v in out.items() if k not in ("rows",)})
    if a.json:
        a.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [r for r in out["rows"] if abs(r["money_check"]) > 1e-3 or r["ledger_check"]]
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
