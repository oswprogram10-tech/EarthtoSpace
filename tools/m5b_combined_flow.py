"""ETS-M5B-COMBINED-SETTLEMENT-ENVELOPE-R1: a settlement / passenger test with the power rules on, week by week, headless.

``--mode both`` plays the two existing test settings in one game; ``settle``, ``power`` and ``off`` play the same start and
the same orders with only one of them or none, so the numbers can be put side by side. No rule or number is added here:
the owner of the base issues normal commands only (Arcadia: the orders of tools/m5b_arcadia_passenger_flow.py; Shackleton:
the habitation module at W0, 200 machinists and 20 engineers once it is built, 20 machinists home at W60).

``--cut W N SHARE`` is a test lever, not a rule: before each of N weeks from week W the base's reactor fuel store is cut
to SHARE of what the reactor ordered last week. That empties the base's reserve, so the reactor stops until the next
cargo lands (about 12 weeks inside a Mars window; between two windows none comes in time, whatever the settings).

Every week: the money total changes only by recorded sources and sinks; the settlement of cargo (stage 1) moves exactly the
money and the goods of the cargo that landed, for every region; the movement ledger and both test blocks are sound; the
base's residents change only by births, deaths and landed or departed groups; no leg carries more than its capacity.
``--resume W ...`` saves in those weeks, reopens the file twice and plays on to the same end. Exit code 1 when a check
fails.

    .venv\\Scripts\\python tools/m5b_combined_flow.py --start arcadia --mode both --weeks 400 --seed 777 --ai others
        [--resume 5 60 106] [--cut 40 6 0.3] [--json OUT.json]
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

import game.core.engine as engine  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    LOCAL_ELECTRICITY,
    LOCAL_HABITATION,
    LOCAL_INFRA_START,
    LOCAL_OXYGEN,
    LOCAL_WATER,
    PROF_ENGINEER,
    PROF_MACHINIST,
    STOCKPILE_OFFSET,
)
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import settlement as S  # noqa: E402
from tools.m5b_arcadia_passenger_flow import Player as ArcadiaPlayer  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
STARTS = {"arcadia": S.ARCADIA, "shackleton": S.SHACKLETON}
MODES = ("off", "settle", "power", "both")


class ShackletonPlayer:
    """The orders of the owner; what was already ordered is read from the state, so a reopened game goes on the same."""

    def orders(self, core) -> list:
        st, me, week = core.state, int(core.player_country_id), int(core.state.current_week)
        base, home = S.site_region(st), int(st.region_code_to_idx["earth_usa_ksc"])
        if week == 0:
            return [BuildModuleCommand(country_id=me, site_id=base, module_type_id=S.HAB_KEY)]

        def cmd(action, prof, n, rid):
            return SettlementCommand(country_id=me, action=action, region_id=home, profession=int(prof), count=n,
                                     request_id=rid)

        hab = S._row_of_uid(st.bldg_uid, int(st.m5b_settlement["start"]["hab_bldg_uid"]))
        if int(st.bldg_level[hab]) > 0 and not st.m5b_settlement["voyages"]:
            return [cmd("dispatch", PROF_MACHINIST, 200, "first:machinist"), cmd("dispatch", PROF_ENGINEER, 20, "first:engineer")]
        return [cmd("withdraw", PROF_MACHINIST, 20, "w60:home")] if week == 60 else []


class Watch:
    """Reads the state right after stage 1 (cargo) and stage 2 (power) of the running step; changes nothing."""

    def __init__(self) -> None:
        self.errs: list[str] = []
        self.landed = 0
        self.power = None

    def __enter__(self):
        self._s1, self._s2 = engine.stage1_clear_escrows, engine.stage2_tiered_infrastructure

        def stage1(st):
            was = st.escrow_status.copy()
            store, money = st.region_stockpile.copy(), float(st.total_system_money())
            flags = self._s1(st)
            for i in np.flatnonzero((was == ESCROW_IN_TRANSIT) & (st.escrow_status == ESCROW_DELIVERED)).tolist():
                r, g = int(st.escrow_dest_region[i]), int(st.escrow_good_id[i])
                self.landed += 1
                if STOCKPILE_OFFSET <= g < LOCAL_INFRA_START:
                    k = g - STOCKPILE_OFFSET
                    cap = float(st.region_stockpile_max[r, k])
                    room = max(0.0, cap - store[r, k]) if cap > 0.0 else np.inf
                    store[r, k] += min(float(st.escrow_qty[i]), room)
            if not np.allclose(store, st.region_stockpile, rtol=1e-9, atol=1e-6):
                self.errs.append(f"W{int(st.current_week)} 도착 화물과 비축량이 다름")
            if abs(float(st.total_system_money()) - money) > 1e-9 * abs(money) + 1e-2:
                self.errs.append(f"W{int(st.current_week)} 화물 정산에서 돈이 변함")
            return flags

        def stage2(st, *a, **k):
            out = self._s2(st, *a, **k)
            self.power = st.region_local_goods[:, LOCAL_ELECTRICITY].copy()
            return out

        engine.stage1_clear_escrows, engine.stage2_tiered_infrastructure = stage1, stage2
        return self

    def __exit__(self, *_a) -> None:
        engine.stage1_clear_escrows, engine.stage2_tiered_infrastructure = self._s1, self._s2


def start(site: str, mode: str, seed: int):
    kw = {}
    if mode in ("settle", "both"):
        kw["m5b_settlement"] = STARTS[site].variant
    kw["m5b_power"] = mode in ("power", "both")
    if mode == "both":
        kw["m5b_combined"] = True
    core = engine.SimulationCore.load_scenario(SCENARIO, seed=seed, **kw)
    st = core.state
    core.set_player_country(int(st.region_owner_country_id[st.region_code_to_idx[STARTS[site].code]]))
    return core


def _cut_fuel(st, base: int, share: float) -> None:
    for b in np.flatnonzero((st.bldg_region_id == base) & (st.bldg_power_cap_per_lvl > 0.0)).tolist():
        for k in range(st.bldg_in_good_ids.shape[1]):
            g = int(st.bldg_in_good_ids[b, k])
            if STOCKPILE_OFFSET <= g < LOCAL_INFRA_START:
                keep = share * float(st.bldg_submitted_in_qty[b, k])
                st.region_stockpile[base, g - STOCKPILE_OFFSET] = min(keep, float(st.region_stockpile[base, g - STOCKPILE_OFFSET]))


def play(core, until: int, site: str, ai: str, cut, watch: Watch, rows=None, saves=None, tmp=None) -> None:
    st = core.state
    base, me = int(st.region_code_to_idx[STARTS[site].code]), int(core.player_country_id)
    player = ArcadiaPlayer(40, 10**9) if site == "arcadia" else ShackletonPlayer()
    space = [r for r in range(int(st.region_id.shape[0])) if not st.region_has_atmosphere[r]]
    while int(st.current_week) < until:
        week = int(st.current_week)
        if cut and cut[0] <= week < cut[0] + cut[1]:
            _cut_fuel(st, base, float(cut[2]))
        if saves is not None and week in saves:
            saves[week] = (save_simulation(core, tmp / f"m5b_{site}_w{week}.sav"), S.people_in_transit(st))
        if ai == "others":
            core.enqueue_commands(evaluate_all_ai_countries(
                core.create_snapshot(), [c for c in range(int(st.country_id.shape[0])) if c != me]))
        if S.is_on(st):
            core.enqueue_commands(player.orders(core))
        money, res0 = float(st.total_system_money()), S.residents(st, base)
        core.step_week()
        if rows is None:
            continue
        evs = [e for e in core.last_week_events if str(e.get("type", "")).startswith("M5B_")]
        refused = [str(code) for cmd, code in core.last_command_rejections if isinstance(cmd, SettlementCommand)]
        bad = [] if cut else [f"W{week} 거부 {x}" for x in refused]  # after a forced shortage a refusal is the right answer
        dm = float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned)
        if abs(dm) > 1e-9 * abs(money) + 1e-2:
            bad.append(f"W{week} 돈 장부 {dm}")
        bad += [f"W{week} 이동 장부 {x}" for x in moves.check(st)] + [f"W{week} 블록 {x}" for x in S.errors(st)]
        if np.any(st.edge_capacity_used > st.edge_capacity_max + 0.5):
            bad.append(f"W{week} 수송 용량 초과")
        if S.is_on(st):
            landed = sum(int(e["n"]) for e in evs if e["type"] == "M5B_SETTLE_ARRIVED")
            gone = sum(int(v["n"]) for v in st.m5b_settlement["voyages"] if int(v["boarded_week"]) == week
                       and int(v["from_uid"]) == int(st.region_uid[base]) and int(v["parent_id"]) < 0)
            at = st.pop_region_id == base
            natural = S.residents(st, base) - res0 - landed + gone
            born, died = float(st.pop_weekly_births[at].sum()), float(st.pop_weekly_deaths[at].sum())
            if abs(natural) > max(8.0, born + died + int(at.sum())):  # rounding: at most one per cohort
                bad.append(f"W{week} 주민 변화 {natural}(출생 {born:.1f} 사망 {died:.1f})로 설명되지 않음")
        watch.errs += bad
        loc = st.region_local_goods
        rows.append({
            "week": week, "in_transit": S.people_in_transit(st), "events": evs, "refused": refused,
            "res": {st.region_idx_to_code[r]: S.residents(st, r) for r in space},
            "power": {st.region_idx_to_code[r]: float(watch.power[r, 3]) for r in space},
            "shown": float(loc[base, LOCAL_ELECTRICITY, 3]),
            "o2": float(loc[base, LOCAL_OXYGEN, 3]), "h2o": float(loc[base, LOCAL_WATER, 3]),
            "hab": float(loc[base, LOCAL_HABITATION, 3])})


def run(site="arcadia", mode="both", weeks=170, seed=1000, ai="off", resume=(), cut=None, save_dir=None) -> dict:
    core = start(site, mode, seed)
    st = core.state
    tmp = Path(save_dir) if save_dir is not None else Path(tempfile.mkdtemp(prefix="m5b_combined_"))
    rows: list[dict] = []
    saves = {int(w): None for w in resume if 0 < int(w) < weeks}
    base = STARTS[site].code
    res0 = {st.region_idx_to_code[r]: S.residents(st, r) for r in range(int(st.region_id.shape[0]))
            if not st.region_has_atmosphere[r]}
    with Watch() as watch:
        play(core, weeks, site, ai, cut, watch, rows, saves, tmp)
        landed = watch.landed
        end = core.get_state_hash()
        resumed = {}
        for w, (p, moving) in saves.items():
            before = p.read_bytes()
            for k in range(2):
                c = load_simulation(p, experiment=context_of(core))
                play(c, weeks, site, ai, cut, watch)
                resumed[f"W{w}#{k + 1}(이동 중 {moving}명)"] = c.get_state_hash() == end
            if p.read_bytes() != before:
                watch.errs.append(f"W{w} 저장 파일이 바뀜")
    out = {"start": site, "mode": mode, "seed": seed, "ai": ai, "weeks": weeks, "cut": cut, "hash": end,
           "money": float(st.total_system_money()), "landed_cargo": landed, "resumed": resumed, "bases": {}}
    for code, n0 in res0.items():
        out["bases"][code] = {"start": n0, "min": min(r["res"][code] for r in rows), "end": rows[-1]["res"][code],
                              "power_short": sum(r["power"][code] > 0.01 for r in rows),
                              "power_worst": max(r["power"][code] for r in rows)}
    # the other bases take no part in the test: one that loses people is named (the exit code is about the ledgers only)
    out["fallen"] = [c for c, b in out["bases"].items() if c != base and b["min"] < 0.9 * b["start"]]
    # a base with nobody in it orders and uses nothing: its weeks do not count as shortages
    lived = [r for r in rows if r["res"][base] > 0]
    out["base"] = {k: sum(r[k] > 0.01 for r in lived) for k in ("o2", "h2o", "hab")}
    out["base"]["power_hidden"] = sum(r["power"][base] > 0.01 and r["shown"] <= 0.01 for r in lived)
    if S.is_on(st):
        tot, seen = st.m5b_settlement["totals"], {"SETTLE": 0, "RETURN": 0}
        for r in rows:
            for e in r["events"]:
                if e["type"] in ("M5B_SETTLE_ARRIVED", "M5B_RETURN_ARRIVED"):
                    seen[e["kind"]] += int(e["n"])
        if (seen["SETTLE"], seen["RETURN"]) != (tot["arrived"], tot["returned"]):
            watch.errs.append(f"도착 사건 {seen}과 누계 {tot}가 다름")
        out["totals"] = dict(tot)
        out["voyages"] = [{k: v[k] for k in ("id", "kind", "request_id", "status", "n", "ordered_week", "boarded_week",
                                             "arrived_week")} for v in st.m5b_settlement["voyages"]]
    out["refused"] = [f"W{r['week']} {x}" for r in rows for x in r["refused"]]
    out["errors"] = watch.errs
    out["ok"] = not watch.errs and all(resumed.values())
    out["rows"] = rows
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", choices=tuple(STARTS), default="arcadia")
    ap.add_argument("--mode", choices=MODES, default="both")
    ap.add_argument("--weeks", type=int, default=170)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", choices=("off", "others"), default="off")
    ap.add_argument("--resume", type=int, nargs="*", default=[])
    ap.add_argument("--cut", type=float, nargs=3, metavar=("WEEK", "WEEKS", "SHARE"))
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = run(a.start, a.mode, a.weeks, a.seed, a.ai, a.resume, a.cut)
    print(f"{r['start']} · {r['mode']} · 시드 {r['seed']} · AI {r['ai']} · {r['weeks']}주 · 해시 {r['hash'][:16]}")
    for code, b in r["bases"].items():
        print(f"  {code:<20} 주민 {b['start']:>6,} → {b['end']:>6,} (최저 {b['min']:>6,}) · 전력 부족 {b['power_short']:>3}주"
              f"(최악 {b['power_worst']:.0%})")
    print("시험 기지의 부족 주 수:", r["base"], "· 도착 화물", r["landed_cargo"], "건 · 여객", r.get("totals"))
    print("저장 재개:", r["resumed"], "· 거부된 명령", r["refused"])
    for code in r["fallen"]:
        print(f"주의: 시험과 상관없는 거점 {code}의 주민이 시작보다 크게 줄었습니다")
    for e in r["errors"][:20]:
        print("오류:", e)
    print("결과:", "통과" if r["ok"] else "실패")
    if a.json:
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
