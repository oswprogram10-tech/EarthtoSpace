"""ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: real passengers and returns between Earth and Mare Tranquillitatis (China) or Bennu
(Brazil), week by week, headless, in the normal 2035 game.

Starts the passenger test of one base in memory (the unchanged 2035 start plus passenger orders), plays it as the owner with
only normal ``SettlementCommand`` orders, every other country on its usual AI (``--ai others``) or none (``--ai off``):

  W0     the residents without a job go home (Mare Tranquillitatis: the same existing 26-week support rule as Arcadia admits
         nobody while more people live at the base than its full stores cover) / ten engineers go home (Bennu)
  then   a crew as large as the support rule admits (at most ``--crew``) whenever the base has room for 20 and none is on the way;
         a crew the support rule holds in low orbit is turned round (cancel)
  W5     (Bennu) one group is ordered while the asteroid is still unexplored: it must be refused ``M5B_UNEXPLORED`` and counted
         (a refusal for that reason is a result, not an error); crews follow only after the exploration flag is on

Cargo is untouched (the existing automatic reorder). Every week: the money total changes only by recorded sources and sinks, the
movement ledger and the block are sound, no leg carries more than its capacity, the base's residents change only by births,
deaths and landed or departed groups. ``--resume W ...`` saves in those weeks, reopens each file twice and plays on: both
must end with the hash of the uninterrupted run. Exit code 1 when any check fails.

    .venv\\Scripts\\python tools/m5b_eligible_sites_flow.py tranq --weeks 150 --seed 1000 --resume 5 60
    .venv\\Scripts\\python tools/m5b_eligible_sites_flow.py bennu --weeks 120 --ai others --seed 42 --resume 3 40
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
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import SettlementCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
KEYS = {"tranq": (S.TRANQUILLITATIS, "CHI", "earth_chi_wenchang"), "bennu": (S.BENNU, "BRZ", "earth_brz_alcantara")}
LEAST_CREW, TEST_WEEK = 20, 5


class Player:
    def __init__(self, key: str, crew: int) -> None:
        self.key, self.crew = key, crew
        self.attempted = False

    def orders(self, core) -> list:
        st, week = core.state, int(core.state.current_week)
        base, me = S.site_region(st), int(core.player_country_id)
        home = int(st.region_code_to_idx[KEYS[self.key][2]])

        def cmd(action, prof, n, rid):
            return SettlementCommand(country_id=me, action=action, region_id=home, profession=int(prof), count=int(n), request_id=rid)

        out = []
        if week == 0:
            if self.key == "tranq":
                for q in S.SETTLER_PROFESSIONS:
                    n = min(S.MAX_GROUP, max(0, -S._job_excess(st, base, q)))
                    if n:
                        out.append(cmd("withdraw", q, n, f"w0:home:{q}"))
            else:
                out.append(cmd("withdraw", S.PROF_ENGINEER, 10, "w0:home"))
        if self.key == "bennu" and week == TEST_WEEK and not S.site_explored(st) and not self.attempted:
            self.attempted = True
            out.append(cmd("dispatch", S.PROF_LABORER, 5, "w5:unexplored-test"))
        for v in st.m5b_settlement["voyages"]:  # a crew the support rule holds in low orbit (births used up its room) is turned round
            if v["status"] == S.WAITING and v["kind"] == S.SETTLE and v["wait"] == "SUPPORT":
                out.append(SettlementCommand(country_id=me, action="cancel", voyage_id=int(v["id"]), request_id=f"w{week}:cancel:{v['id']}"))
        room = min(self.crew, S.headroom(st)) if week > 0 and not S.inbound(st) and S.site_explored(st) else 0
        if room >= min(LEAST_CREW, self.crew) and S.dispatch_check(st, me, me, home, S.PROF_LABORER, room)[0] == S.OK:
            out.append(cmd("dispatch", S.PROF_LABORER, room, f"w{week}:crew"))
        return out


def play(core, until: int, player: Player, ai: str, rows=None, errs=None, saves=None, tmp=None, info=None) -> None:
    st = core.state
    base = S.site_region(st)
    ids = [c for c in range(int(st.country_id.shape[0])) if c != int(core.player_country_id)] if ai == "others" else []
    while int(core.state.current_week) < until:
        week = int(st.current_week)
        if saves is not None and week in saves:
            saves[week] = save_simulation(core, tmp / f"{player.key}_w{week}.sav")
        if ids:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
        core.enqueue_commands(player.orders(core))
        money, res0 = float(st.total_system_money()), S.residents(st, base)
        core.step_week()
        if info is not None and info.get("explored_week") is None and S.site_explored(st):
            info["explored_week"] = int(st.current_week)
        if errs is None:
            continue
        evs = [e for e in core.last_week_events if str(e.get("type", "")).startswith("M5B_")]
        bad = []
        for cmd, code in core.last_command_rejections:
            if not isinstance(cmd, SettlementCommand):
                continue
            if code == "M5B_UNEXPLORED" and cmd.request_id == "w5:unexplored-test":
                info["refused_unexplored"] += 1  # the expected, existing-rule refusal of a new group
            else:
                bad.append(f"W{week} 거부 {code}")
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
        if abs(natural) > max(8.0, born + died + int(at.sum())):
            bad.append(f"W{week} 주민 변화 {natural}(출생 {born:.1f} 사망 {died:.1f})로 설명되지 않음")
        for e in range(int(st.edge_id.shape[0])):
            if float(st.edge_capacity_used[e]) > float(st.edge_capacity_max[e]) + 0.5:
                bad.append(f"W{week} 구간 {e} 용량 초과")
        errs.extend(bad)
        rows.append({"week": week, "residents": S.residents(st, base), "in_transit": S.people_in_transit(st), "events": evs})


def run(key="tranq", weeks=150, seed=1000, ai="others", crew=40, resume=(5, 60), save_dir=None) -> dict:
    site, owner, _home = KEYS[key]
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_settlement=site.variant)
    st = core.state
    core.set_player_country(int(st.country_code_to_idx[owner]))
    base = S.site_region(st)
    start = S.residents(st, base)
    explored0 = S.site_explored(st)
    player, rows, errs = Player(key, crew), [], []
    info = {"explored_week": None, "refused_unexplored": 0}
    tmp = Path(save_dir) if save_dir is not None else Path(tempfile.mkdtemp(prefix=f"m5b_{key}_"))
    saves = {int(w): None for w in resume if 0 < int(w) < weeks}
    play(core, weeks, player, ai, rows, errs, saves, tmp, info)
    end = core.get_state_hash()
    resumed = {}
    for w, p in saves.items():
        for k in range(2):
            c = load_simulation(p, experiment=context_of(core))
            pl2 = Player(key, crew)
            pl2.attempted = player.attempted or w > TEST_WEEK
            play(c, weeks, pl2, ai)
            resumed[f"W{w}#{k + 1}"] = c.get_state_hash() == end
    voyages = [{k: v[k] for k in ("id", "kind", "request_id", "status", "n", "ordered_week", "boarded_week", "arrived_week", "parent_id")}
               for v in st.m5b_settlement["voyages"]]
    tot = st.m5b_settlement["totals"]
    seen = {"SETTLE": 0, "RETURN": 0}
    for r in rows:
        for e in r["events"]:
            if e["type"] in ("M5B_SETTLE_ARRIVED", "M5B_RETURN_ARRIVED"):
                seen[e["kind"]] += int(e["n"])
    if (seen["SETTLE"], seen["RETURN"]) != (tot["arrived"], tot["returned"]):
        errs.append(f"도착 사건 {seen}과 누계 {tot}가 다름")
    if key == "bennu" and not explored0:
        early = [v for v in voyages if v["kind"] == S.SETTLE and info["explored_week"] is not None
                 and int(v["ordered_week"]) < info["explored_week"] - 1]
        if early:
            errs.append(f"탐사 전에 보낸 집단 {early[:2]}")
        if player.attempted and info["refused_unexplored"] < 1:
            errs.append("미탐사 베누로의 새 집단이 거부되지 않음")
    return {"key": key, "seed": seed, "ai": ai, "weeks": weeks, "hash": end, "start_residents": start, "end_residents": S.residents(st, base),
            "min_residents": min(r["residents"] for r in rows), "totals": dict(tot), "voyages": voyages, "resumed": resumed,
            "explored_week": info["explored_week"], "refused_unexplored": info["refused_unexplored"], "errors": errs,
            "ok": not errs and all(resumed.values())}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("key", choices=sorted(KEYS))
    ap.add_argument("--weeks", type=int, default=150)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", choices=("off", "others"), default="others")
    ap.add_argument("--crew", type=int, default=40)
    ap.add_argument("--resume", type=int, nargs="*", default=[5, 60])
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = run(a.key, a.weeks, a.seed, a.ai, a.crew, a.resume)
    site = KEYS[a.key][0]
    print(f"{site.name_ko} · 시드 {r['seed']} · AI {r['ai']} · {r['weeks']}주 · 해시 {r['hash'][:16]}")
    print(f"주민 {r['start_residents']:,} → {r['end_residents']:,} (최저 {r['min_residents']:,}) · 누적 도착 {r['totals']['arrived']:,} · "
          f"누적 귀환 {r['totals']['returned']:,} · 탐사 켜진 주 {r['explored_week']} · 미탐사 거부 {r['refused_unexplored']}")
    for v in r["voyages"]:
        print(f"  #{v['id']:<3} {'정착' if v['kind'] == S.SETTLE else '귀환'} {v['n']:>4}명 주문 W{v['ordered_week']} 탑승 W{v['boarded_week']} "
              f"도착 W{v['arrived_week']} {v['status']} ({v['request_id']})")
    print("저장 재개:", r["resumed"])
    for e in r["errors"][:20]:
        print("오류:", e)
    print("결과:", "통과" if r["ok"] else "실패")
    if a.json:
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
