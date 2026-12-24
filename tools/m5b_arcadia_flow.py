"""ETS-M5B-ARCADIA-R1: headless check of the read-only Arcadia resupply recorder (2035, European Union).

  contrast  SYNTHETIC: the same nuclear-fuel cargo sent three times over the original Kourou -> LEO -> Arcadia route -
            into an open window, into a closed one, and behind a full ship. Only the cargo (paid and taken from stock)
            and the base's stocks (kept full, so no other cargo competes) are set by hand; route, window, capacity and
            price are the scenario's own.
  long      the normal game over two launch windows: every mode and seed twice (recorder OFF and ON), state hashes
            compared, and the recorder's ledger checked against numbers the engine keeps by itself.
            Modes: ai_off, ai_all (all countries), ai_others (Europe is the player), off_on (AI starts at --switch).

    .venv\\Scripts\\python tools/m5b_arcadia_flow.py contrast
    .venv\\Scripts\\python tools/m5b_arcadia_flow.py long --weeks 280 --seeds 42 777 1000
    .venv\\Scripts\\python tools/m5b_arcadia_flow.py long --modes off_on --seeds 42 --json out.json

Exit code 0 = every check passed. The base's condition (people, shortages) is printed and checked per run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __name__ != "m5b_arcadia_flow":  # run as a program: several processes at once, so one numba thread each
    os.environ.setdefault("NUMBA_NUM_THREADS", "1")

import numpy as np  # noqa: E402

from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import (  # noqa: E402
    GOOD_ID_BY_CODE,
    LOCAL_ELECTRICITY,
    LOCAL_OXYGEN,
    LOCAL_THERMAL,
    LOCAL_WATER,
    OWNER_COUNTRY,
    STOCKPILE_OFFSET,
)
from game.core.engine import SimulationCore  # noqa: E402
from game.economy.escrow import dispatch_escrow_cargo  # noqa: E402
from game.space import arcadia_flow as af  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"])
ICE = int(GOOD_ID_BY_CODE["goods.water_ice"])
MODES = ("ai_off", "ai_all", "ai_others", "off_on")
# "window": a cargo that waits for the window only. From week 38 on (42 before COLONY-R1) older cargo fills the first open week.
ORDER_WEEK = {"on_time": 20, "window": 37, "capacity": 20}
TEST_QTY = 100.0


def new_core(seed: int, on: bool) -> SimulationCore:
    old = os.environ.get(af.ENV_FLAG)
    os.environ[af.ENV_FLAG] = "1" if on else "0"
    try:
        core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    finally:
        if old is None:
            del os.environ[af.ENV_FLAG]
        else:
            os.environ[af.ENV_FLAG] = old
    if core.arcadia_flow is not None:
        core.arcadia_flow.landed = deque()  # keep every finished cargo here (the game keeps the last 12)
    return core


# ------------------------------------------------------------------------------------------------ contrast
def _send(core, good: int, qty: float) -> int:
    """One paid cargo over the original route: stock leaves Kourou, money leaves the European treasury."""
    st = core.state
    base = af.base_region(st)
    path = af._supply_path(st, base)
    e0 = path[0]
    port = int(st.edge_from_region[e0])
    owner = int(st.region_owner_country_id[base])
    entity = (OWNER_COUNTRY << 56) | owner
    money = qty * float(st.market_current_price[int(st.region_market_id[port]), good])
    st.country_treasury[owner] -= money
    st.region_stockpile[port, good - STOCKPILE_OFFSET] -= qty
    slot = dispatch_escrow_cargo(st, e0, port, base, entity, entity, money, good, qty,
                                 int(st.current_week) + int(st.edge_transit_weeks[e0]), path_edges=path)
    return int(st.escrow_cargo_id[slot])


def _quiet(core, leave_room: float) -> None:
    """Keep the base's stores full, so the game sends nothing else there; the test good keeps room for its cargo."""
    st = core.state
    r = af.base_region(st)
    st.region_stockpile[r] = st.region_stockpile_max[r]
    st.region_stockpile[r, FUEL - STOCKPILE_OFFSET] -= leave_room


def contrast_core(case: str, on: bool = True, seed: int = 42) -> tuple[SimulationCore, int]:
    """The synthetic start of one case, with its cargo just sent: (core, cargo id)."""
    core = new_core(seed, on)
    while int(core.state.current_week) < ORDER_WEEK[case]:
        _quiet(core, TEST_QTY)
        core.step_week()
    _quiet(core, TEST_QTY)
    st = core.state
    if case == "capacity":  # ice sent first fills the same leg in the same week: less than TEST_QTY of room is left
        cap = float(st.edge_capacity_max[af._supply_path(st, af.base_region(st))[-1]])
        for _ in range(int(cap // TEST_QTY)):
            _send(core, ICE, TEST_QTY)
    cid = _send(core, FUEL, TEST_QTY)
    if core.arcadia_flow is not None:
        core.arcadia_flow = af.ArcadiaRecorder(st)  # the hand-made cargo is in the ledger now: take it over
        core.arcadia_flow.landed = deque()
    return core, cid


def finish_contrast(core, cid: int, weeks: int = 130) -> af.Cargo:
    for _ in range(weeks):
        _quiet(core, TEST_QTY)
        core.step_week()
        for c in core.arcadia_flow.landed:
            if c.cargo_id == cid:
                return c
    raise RuntimeError(f"cargo {cid} did not land in {weeks} weeks: {core.arcadia_flow.error}")


def contrast(seed: int = 42) -> dict:
    out = {}
    for case in ORDER_WEEK:
        core, cid = contrast_core(case, seed=seed)
        c = finish_contrast(core, cid)
        out[case] = {"class": c.departure_class(), "ordered": c.ordered_week, "hub": c.hub_week,
                     "wait_window": c.wait_window, "wait_capacity": c.wait_capacity, "left": c.left_week,
                     "transit": c.transit_weeks, "landed": c.landed_week, "manifest": c.qty, "stored": c.stored,
                     "overflow": c.overflow, "door_to_door": c.landed_week - c.ordered_week}
    return out


# ------------------------------------------------------------------------------------------------ long runs
def ai_week(core, mode: str, week: int, switch: int) -> None:
    st = core.state
    n = int(st.country_id.shape[0])
    if mode == "ai_off" or (mode == "off_on" and week < switch):
        return
    skip = {int(st.region_owner_country_id[af.base_region(st)])} if mode == "ai_others" else set()
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c not in skip]))


def play(seed: int, mode: str, weeks: int, on: bool, switch: int = 130) -> dict:
    core = new_core(seed, on)
    st = core.state
    r = af.base_region(st)
    pop = lambda: int(np.asarray(st.pop_size)[np.asarray(st.pop_region_id) == r].sum())
    d = {"hashes": [], "pop0": pop(), "pop_min": pop(), "short_weeks": 0, "visible": set(), "stock_errors": 0,
         "power_short": []}
    rec = core.arcadia_flow
    seen = 0
    for w in range(weeks):
        ai_week(core, mode, w, switch)
        core.step_week()
        lg = st.region_local_goods[r]
        d["short_weeks"] += any(float(lg[k, 3]) > 1e-6 for k in (LOCAL_THERMAL, LOCAL_OXYGEN, LOCAL_WATER))
        d["pop_min"] = min(d["pop_min"], pop())
        if w % 20 == 19:
            d["hashes"].append(core.get_state_hash())
        # the engine's own ledger, read once a week from outside (it can miss a delivery whose slot was reused)
        here = np.flatnonzero((np.asarray(st.escrow_status) == 1) & (np.asarray(st.escrow_dest_region) == r))
        d["visible"] |= {int(st.escrow_cargo_id[i]) for i in here}
        if rec is not None and not rec.error:
            row = rec.rows[-1]
            if row.systems[0][2] > 1e-6:  # power, as stage 2 left it (see arcadia_flow)
                d["power_short"].append((row.week, round(row.systems[0][2], 3)))
            landed = {}
            for c in list(rec.landed)[seen:]:
                if c.to_store:
                    landed[c.good_id] = landed.get(c.good_id, 0.0) + c.stored
            seen = len(rec.landed)
            for g, f in row.stock.items():
                ok = abs(f[1] - landed.get(g, 0.0)) < 1e-5 and abs(sum(f[:3]) - f[3] - f[4] + f[5] - f[6]) < 1e-5
                ok = ok and abs(f[6] - float(st.region_stockpile[r, g - STOCKPILE_OFFSET])) < 1e-9
                d["stock_errors"] += not ok
    d["hashes"].append(core.get_state_hash())
    d["pop"] = pop()
    d["settled_engine"] = int(st.escrow_settled_count_by_region[r])  # the engine's own cumulative count of arrivals
    d["power"] = tuple(float(x) for x in st.region_local_goods[r, LOCAL_ELECTRICITY, :2])
    return d if rec is None else {**d, "judged": judge(core, d, seed, mode, weeks)}


def judge(core, on: dict, seed: int, mode: str, weeks: int) -> tuple[dict, list[tuple[str, bool]]]:
    st, rec = core.state, core.arcadia_flow
    landed = list(rec.landed)
    ids = [c.cargo_id for c in landed]
    view = af.flow_view(core)
    earth = af._supply_path(st, af.base_region(st))[-1]
    seen = {w.index: dict(w.classes) for w in view.windows if w.edge == earth}
    waited = [c for c in landed if len(c.path) > 1]
    full = [k for k in seen if af.window_range(st, earth, k)[1] + 9 <= weeks and af.window_range(st, earth, k)[0] > 0]
    checks = [
        ("기록기 오류 없음", rec.error == "" and view.error == ""),
        ("도착 건수 = 엔진 자체 집계", len(landed) == on["settled_engine"] == rec.totals.landed),
        ("같은 화물 두 번 도착 없음", len(ids) == len(set(ids))),
        ("주말에 보이는 도착 화물을 모두 기록", on["visible"] <= set(ids)),
        ("출발 = 도착 + 운송 중", all(t.landed <= t.count for t in rec.windows.values())
         and sum(t.count for t in rec.windows.values())
         == len(landed) + sum(c.stage == af.LAST_LEG for c in rec.open.values()) + sum(c.left_week >= 0 for c in rec.lost)),
        ("매주 비축 원장 닫힘", on["stock_errors"] == 0),
        ("마지막 구간 운송 = 원래 경로 주수", all(c.transit_weeks == int(st.edge_transit_weeks[c.last_edge]) for c in landed)),
        ("출발은 모두 열린 창에서", all(af.window_open(st, c.last_edge, c.left_week) for c in landed)),
        ("중계지 도착 + 대기 = 출발", all(c.hub_week + c.wait_window + c.wait_capacity == c.left_week for c in waited)),
        ("기지 주민 5% 넘게 줄지 않음", on["pop_min"] >= 0.95 * on["pop0"]),
        ("산소·물·폐열 부족 주 0", on["short_weeks"] == 0),
    ]
    # A sudden fuel price can starve the reactor for a week although the store is full (existing rule, see the report):
    # with the AI on from about W195, with it off first at W436. Always printed ("power_short"); a check only before that.
    if mode == "ai_off" and weeks <= 400:
        checks.append(("AI 끔: 전력 부족 주 0", on["power_short"] == []))
    if weeks >= 260 - 1:
        checks.append(("두 창(반복 1·2) 모두 출발 기록", 1 in seen and 2 in seen))
        checks.append(("다시 열린 창 하나 이상 끝까지 도착", len(full) >= 1))
    info = {"seed": seed, "mode": mode, "weeks": weeks, "hash": on["hashes"][-1][:12], "pop0": on["pop0"],
            "pop": on["pop"], "pop_min": on["pop_min"], "landed": len(landed),
            "missed_by_week_end_reading": len(set(ids) - on["visible"]),
            "stored": sum(c.stored for c in landed if c.to_store),
            "overflow": sum(c.overflow for c in landed if c.to_store),
            "windows": {k: {cls: {"departed": t.count, "landed": t.landed,
                                  "wait_window_avg": round(t.wait_window / max(1, t.count), 1),
                                  "wait_capacity_avg": round(t.wait_capacity / max(1, t.count), 1),
                                  "stored": round(t.stored, 1), "overflow": round(t.overflow, 1)}
                            for cls, t in v.items()} for k, v in sorted(seen.items())},
            "power_short": on["power_short"],
            "wages_paid": round(rec.totals.wages_paid, 1),
            "wages_unpaid": round(rec.totals.wages_unpaid, 1)}
    return info, checks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("contrast").add_argument("--seed", type=int, default=42)
    p = sub.add_parser("long")
    p.add_argument("--weeks", type=int, default=280)
    p.add_argument("--seeds", type=int, nargs="+", default=[42, 777, 1000])
    p.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    p.add_argument("--switch", type=int, default=130, help="off_on: the week the AI starts")
    p.add_argument("--jobs", type=int, default=max(1, min(4, os.cpu_count() or 1)))
    p.add_argument("--json")
    a = ap.parse_args()
    if a.cmd == "contrast":
        res = contrast(a.seed)
        for case, row in res.items():
            print(case, json.dumps(row, ensure_ascii=False))
        ok = (res["on_time"]["door_to_door"] < res["capacity"]["door_to_door"] < res["window"]["door_to_door"]
              and all(x["class"] == c and x["transit"] == 8 for c, x in res.items()))
        print("PASS" if ok else "FAIL")
        return 0 if ok else 1
    rows, bad = [], 0
    todo = [(seed, mode, a.weeks, on, a.switch) for mode in a.modes for seed in a.seeds for on in (False, True)]
    with ProcessPoolExecutor(max_workers=a.jobs, mp_context=get_context("spawn")) as pool:
        runs = list(pool.map(play, *zip(*todo)))
        for off, on in zip(runs[::2], runs[1::2]):
            info, checks = on["judged"]
            checks.insert(0, ("OFF/ON 상태 해시 같음", off["hashes"] == on["hashes"]))
            failed = [name for name, ok in checks if not ok]
            bad += bool(failed)
            rows.append({**info, "checks": len(checks), "failed": failed})
            print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("PASS" if not bad else f"FAIL ({bad})")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
