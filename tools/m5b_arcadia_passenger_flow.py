"""ETS-M5B-ARCADIA-SETTLEMENT-FLOW-R1: real cargo and real passengers between Earth and Arcadia, week by week, headless.

Starts the Arcadia passenger test in memory (the unchanged 2035 start plus passenger orders), plays it as the base's
owner and issues only normal ``SettlementCommand`` orders:

  W0    residents without a job go home (the existing 26-week support rule admits nobody while more people live at the
        base than its full stores cover, so a return comes first)
  then  a crew as large as the support rule admits (at most ``--crew``) from Kourou, whenever the base has room for
        20 and no crew is on the way; ``--stop-send`` ends it. None is sent in W30..W89 (window closed) but the two below
  W28   residents without a job go home again (it makes room for the next crews); the same in W104, W216, W328, ...
  W45   one crew leaves although the window is closed and is turned round in low orbit five weeks later
  W55   one crew leaves although the window is closed and waits in low orbit for the second window (W102)
  W100  a group waits at the base for the second window and goes home
  any   a crew held in low orbit by the support rule (births used up its room) is turned round

Cargo is untouched: the existing automatic reorder keeps supplying the base (counted by the read-only #28 recorder).

Every week: the money total changes only by recorded sources and sinks, the movement ledger is sound, the base's
residents change only by births, deaths and landed or departed groups, no leg carries more than its capacity, and the
block is sound. ``--resume W ...`` saves in those weeks, reopens the file twice and plays on: both must end with the
hash of the uninterrupted run and every group must land once. Exit code 1 when any check fails.

    .venv\\Scripts\\python tools/m5b_arcadia_passenger_flow.py [--weeks 170] [--seed 1000] [--ai off|others]
        [--crew 40] [--resume 5 60 106] [--json OUT.json]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import SettlementCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import arcadia_flow as AF  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
TURN_WEEK, PARK_WEEK, HOME_WEEK = 45, 55, 100
LEAST_CREW = 20


class Player:
    """The orders of the owner; reads the state only through the rules the engine and the screen use."""

    def __init__(self, crew: int, stop_send: int) -> None:
        self.crew, self.stop_send = crew, stop_send

    def orders(self, core) -> list:
        st, week = core.state, int(core.state.current_week)
        base, me = S.site_region(st), int(core.player_country_id)
        home = S._owner_earth_regions(st, me)[0]

        def cmd(action, prof, n, rid):
            return SettlementCommand(country_id=me, action=action, region_id=home, profession=int(prof), count=int(n),
                                     request_id=rid)

        out = []
        if week in (0, 28) or week % 112 == 104:
            for q in S.SETTLER_PROFESSIONS:
                n = min(S.MAX_GROUP, max(0, -S._job_excess(st, base, q)))
                if n:
                    out.append(cmd("withdraw", q, n, f"w{week}:home:{q}"))
        elif week == HOME_WEEK:
            out.append(cmd("withdraw", S.PROF_LABORER, 10, "w100:home"))
        turn = next((v for v in st.m5b_settlement["voyages"] if v["request_id"] == f"w{TURN_WEEK}:turn"), None)
        held = [v for v in st.m5b_settlement["voyages"] if v["status"] == S.WAITING and v["kind"] == S.SETTLE
                and v["wait"] == "SUPPORT"]
        if turn is not None and turn["status"] == S.WAITING and week >= TURN_WEEK + 5:
            held.append(turn)
        for v in held:
            out.append(SettlementCommand(country_id=me, action="cancel", voyage_id=int(v["id"]),
                                         request_id=f"w{week}:cancel:{v['id']}"))
        room = min(self.crew, S.headroom(st)) if 0 < week < self.stop_send and not S.inbound(st) else 0
        if room >= min(LEAST_CREW, self.crew) and (week in (TURN_WEEK, PARK_WEEK) or not 28 <= week < 90):
            out.append(cmd("dispatch", S.PROF_LABORER, room, f"w{TURN_WEEK}:turn" if week == TURN_WEEK
                           else f"w{week}:crew"))
        return out


def play(core, until: int, player: Player, ai: str, rows=None, errs=None, saves=None, tmp=None) -> None:
    st = core.state
    base = S.site_region(st)
    ids = [c for c in range(int(st.country_id.shape[0])) if c != int(core.player_country_id)] if ai == "others" else []
    while int(core.state.current_week) < until:
        week = int(st.current_week)
        if saves is not None and week in saves:
            saves[week] = save_simulation(core, tmp / f"arcadia_w{week}.sav")
        if ids:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
        core.enqueue_commands(player.orders(core))
        money, res0 = float(st.total_system_money()), S.residents(st, base)
        core.step_week()
        if errs is None:
            continue
        evs = [e for e in core.last_week_events if str(e.get("type", "")).startswith("M5B_")]
        bad = [f"W{week} 거부 {code}" for cmd, code in core.last_command_rejections if isinstance(cmd, SettlementCommand)]
        dm = float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned)
        if abs(dm) > 1e-9 * abs(money) + 1e-2:
            bad.append(f"W{week} 돈 장부 {dm}")
        bad += [f"W{week} 이동 장부 {x}" for x in moves.check(st)] + [f"W{week} 블록 {x}" for x in S.errors(st)]
        landed = sum(int(e["n"]) for e in evs if e["type"] == "M5B_SETTLE_ARRIVED")
        vs = st.m5b_settlement["voyages"]
        gone = sum(int(v["n"]) for v in vs if int(v["boarded_week"]) == week and int(v["from_uid"]) == int(st.region_uid[base])
                   and int(v["parent_id"]) < 0)
        at = st.pop_region_id == base
        natural = S.residents(st, base) - res0 - landed + gone
        born, died = float(st.pop_weekly_births[at].sum()), float(st.pop_weekly_deaths[at].sum())
        if abs(natural) > max(8.0, born + died + int(at.sum())):  # rounding: at most one per cohort
            bad.append(f"W{week} 주민 변화 {natural}(출생 {born:.1f} 사망 {died:.1f})로 설명되지 않음")
        for e in range(int(st.edge_id.shape[0])):
            if float(st.edge_capacity_used[e]) > float(st.edge_capacity_max[e]) + 0.5:
                bad.append(f"W{week} 구간 {e} 용량 초과")
        errs.extend(bad)
        rows.append({"week": week, "residents": S.residents(st, base), "in_transit": S.people_in_transit(st),
                     "employed": int(st.bldg_employed_by_prof[st.bldg_region_id == base].sum()),
                     # the recorder keeps the shortage of the infrastructure stage; the market step later overwrites
                     # the electricity row of the state (docs/m5b_arcadia_resupply_r1_report.md 4.2)
                     "short": [x[2] > 0.01 for x in core.arcadia_flow.rows[-1].systems], "events": evs})


def run(weeks=170, seed=1000, ai="off", crew=40, stop_send=10**9, resume=(5, 60, 106), save_dir=None) -> dict:
    flag = os.environ.get(AF.ENV_FLAG)
    os.environ[AF.ENV_FLAG] = "1"  # the read-only #28 cargo recorder, for this game only (never part of the state)
    try:
        core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_settlement=S.ARCADIA_VARIANT)
    finally:
        if flag is None:
            os.environ.pop(AF.ENV_FLAG)
        else:
            os.environ[AF.ENV_FLAG] = flag
    st = core.state
    base = S.site_region(st)
    core.set_player_country(int(st.region_owner_country_id[base]))
    start = S.residents(st, base)
    player, rows, errs = Player(crew, stop_send), [], []
    tmp = Path(save_dir) if save_dir is not None else Path(tempfile.mkdtemp(prefix="m5b_arcadia_"))
    saves = {int(w): None for w in resume if 0 < int(w) < weeks}
    play(core, weeks, player, ai, rows, errs, saves, tmp)
    end = core.get_state_hash()
    resumed = {}
    for w, p in saves.items():
        for k in range(2):
            c = load_simulation(p, experiment=context_of(core))
            play(c, weeks, player, ai)
            resumed[f"W{w}#{k + 1}"] = c.get_state_hash() == end
    rec = core.arcadia_flow
    voyages = [{k: v[k] for k in ("id", "kind", "request_id", "status", "n", "ordered_week", "boarded_week",
                                  "arrived_week", "parent_id")} for v in st.m5b_settlement["voyages"]]
    tot = st.m5b_settlement["totals"]
    seen = {"SETTLE": 0, "RETURN": 0}
    for r in rows:
        for e in r["events"]:
            if e["type"] in ("M5B_SETTLE_ARRIVED", "M5B_RETURN_ARRIVED"):
                seen[e["kind"]] += int(e["n"])
    if (seen["SETTLE"], seen["RETURN"]) != (tot["arrived"], tot["returned"]):
        errs.append(f"도착 사건 {seen}과 누계 {tot}가 다름")
    if getattr(rec, "error", ""):
        errs.append(f"보급 기록 오류 {rec.error}")
    cargo: dict[str, list] = {}
    last_leg = S.route(st, S._owner_earth_regions(st, int(core.player_country_id))[0], base, -1)[1][-1]
    for (e, k, _cls), t in rec.windows.items():  # landed cargo per window of the crews' own last leg
        if e != last_leg:
            continue
        c = cargo.setdefault(f"창 {k}", [0, 0.0])
        c[0] += int(t.landed)
        c[1] += float(t.stored)
    return {"seed": seed, "ai": ai, "weeks": weeks, "hash": end, "start_residents": start,
            "end_residents": S.residents(st, base), "min_residents": min(r["residents"] for r in rows),
            "totals": dict(tot), "short_weeks": np.sum([r["short"] for r in rows], axis=0).tolist(),
            "voyages": voyages, "resumed": resumed, "errors": errs, "cargo": cargo,
            "ok": not errs and all(resumed.values()), "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--weeks", type=int, default=170)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", choices=("off", "others"), default="off")
    ap.add_argument("--crew", type=int, default=40)
    ap.add_argument("--stop-send", type=int, default=10**9)
    ap.add_argument("--resume", type=int, nargs="*", default=[5, 60, 106])
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = run(a.weeks, a.seed, a.ai, a.crew, a.stop_send, a.resume)
    print(f"시드 {r['seed']} · AI {r['ai']} · {r['weeks']}주 · 해시 {r['hash'][:16]}")
    print(f"아르카디아 주민 {r['start_residents']:,} → {r['end_residents']:,} (최저 {r['min_residents']:,}) · "
          f"누적 도착 {r['totals']['arrived']:,} · 누적 귀환 {r['totals']['returned']:,}")
    print("부족 주 수(전력/방열/산소/물/거주/차폐):", r["short_weeks"])
    for v in r["voyages"]:
        print(f"  #{v['id']:<3} {'정착' if v['kind'] == S.SETTLE else '귀환'} {v['n']:>4}명 주문 W{v['ordered_week']} "
              f"탑승 W{v['boarded_week']} 도착 W{v['arrived_week']} {v['status']} ({v['request_id']})")
    print("도착한 화물(창별 건수, 비축량):", {k: (n, round(q)) for k, (n, q) in sorted(r["cargo"].items())})
    print("저장 재개:", r["resumed"])
    for e in r["errors"][:20]:
        print("오류:", e)
    print("결과:", "통과" if r["ok"] else "실패")
    if a.json:
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
