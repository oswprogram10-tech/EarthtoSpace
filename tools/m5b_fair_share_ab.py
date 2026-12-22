"""ETS-M5B-FAIR-EXPORT-SHARE-ALL-R1: one scenario, week by week, with the books that show what sharing a contested export by
requested volume (design 7.4) changes, and what it must not change. Read only; it runs on any checkout, so the same file
is run on main and on the candidate and ``--compare`` puts the two results side by side.

Every week (exit code 1 when one fails):
  money      the total changes only by minted and burned money; stage 4 (sales, orders, trade) moves money, makes none
  goods      stock + cargo in transit of every strategic good changes only by produced - consumed - lost
  reserved   what buildings set aside for orders is never negative and is all spent or given back by the end of the week
  escrow     money taken for cargo = paid to sellers + refunded + still in transit, cargo by cargo, for every good
  reserve    a trade route or a home order never takes a region below what the export rule keeps for itself
Recorded: hash at the marks, people and shortage weeks by region, ice and other strategic stocks, treasuries, shares due
and shipped by route, weeks in which a full first leg cut the shares.

    .venv\\Scripts\\python tools/m5b_fair_share_ab.py --scenario 2035 --ai off --seed 777 --weeks 400 --json new.json
        [--save-at W FILE] [--load FILE]
    .venv\\Scripts\\python tools/m5b_fair_share_ab.py --compare old.json new.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine as engine  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    LOCAL_OXYGEN,
    LOCAL_WATER,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
)
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.economy.logistics import build_region_supply_lead_weeks  # noqa: E402
from game.economy.market import _strategic_export_reserve_table  # noqa: E402

SCENARIOS = {"m1": "m1_scenario.json", "1836": "scenario_1836.json", "1957": "scenario_1957.json", "2035": "scenario_2035.json"}
GOODS = range(STRATEGIC_MARKET_START, STRATEGIC_MARKET_END)
COLS = slice(STRATEGIC_MARKET_START - STOCKPILE_OFFSET, STRATEGIC_MARKET_END - STOCKPILE_OFFSET)
MARKS = (120, 260, 400, 1000)


def _near(a: float, b: float, rel: float = 1e-9, tol: float = 1e-2) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b)) + tol


class Books:
    def __init__(self, st) -> None:
        self.st, self.errs = st, []
        self.cargo: dict[int, float] = {int(st.escrow_cargo_id[i]): float(st.escrow_amount_money[i])
                                        for i in np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)}
        self.opened = sum(self.cargo.values())
        self.taken = self.paid = self.refunded = 0.0
        self.set_aside = self.spent = self.given_back = 0.0
        n = int(st.region_id.shape[0])
        self.short, self.empty = np.zeros(n), np.zeros(n)
        self.share = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0])  # (good, exporter, importer): weeks, asked, due, shipped, nil
        self.leg_full = self.contests = self.under_reserve = 0
        self.shipped = defaultdict(float)

    def __enter__(self):
        self._o = (engine.stage1_clear_escrows, engine.stage4_clear_markets_and_trade, engine.stage6_release_reserved_cash)
        s1, s4, s6 = self._o

        def stage1(st, *a, **k):
            if st is not self.st:
                return s1(st, *a, **k)
            was, money = st.escrow_status.copy(), float(st.total_system_money())
            out = s1(st, *a, **k)
            for i in np.flatnonzero((was == ESCROW_IN_TRANSIT) & (st.escrow_status != ESCROW_IN_TRANSIT)).tolist():
                m = self.cargo.pop(int(st.escrow_cargo_id[i]), None)
                if m is None or m != float(st.escrow_amount_money[i]):
                    self.fail("정산된 화물의 대금이 발송 때와 다름")
                elif int(st.escrow_status[i]) == ESCROW_LOST:
                    self.refunded += m
                else:
                    self.paid += m
            if not _near(money, float(st.total_system_money())):
                self.fail("화물 정산에서 돈이 생기거나 사라짐")
            return out

        def stage4(st, *a, **k):
            if st is not self.st:
                return s4(st, *a, **k)
            before, cash = self.before4(), (a[4] if len(a) > 4 else None)
            had = 0.0 if cash is None else float(cash.sum())
            out = s4(st, *a, **k)
            # building sites pay for materials from this array; stage 6 copies it back to the queue
            self.after4(*before, 0.0 if cash is None else had - float(cash.sum()))
            return out

        def stage6(st, *a, **k):
            if st is self.st:
                self.given_back += float(st.bldg_reserved_cash.sum())
            out = s6(st, *a, **k)
            if st is self.st and float(np.abs(st.bldg_reserved_cash).max(initial=0.0)) > 1e-9:
                self.fail("쓰지 않은 예약금이 남음")
            return out

        engine.stage1_clear_escrows, engine.stage4_clear_markets_and_trade, engine.stage6_release_reserved_cash = stage1, stage4, stage6
        return self

    def __exit__(self, *_a) -> None:
        engine.stage1_clear_escrows, engine.stage4_clear_markets_and_trade, engine.stage6_release_reserved_cash = self._o

    def fail(self, text: str) -> None:
        self.errs.append(f"W{int(self.st.current_week)} {text}")

    def before4(self):
        st = self.st
        keep = _strategic_export_reserve_table(
            int(st.region_id.shape[0]), int(st.bldg_id.shape[0]), st.region_has_atmosphere, st.region_stockpile_max,
            build_region_supply_lead_weeks(st), st.bldg_region_id, st.bldg_level, st.bldg_employment_ratio, st.bldg_efficiency,
            st.bldg_is_bankrupt, st.bldg_in_good_ids, st.bldg_submitted_in_qty, st.bldg_out_good_ids, st.bldg_out_qty_per_lvl)
        res = float(st.bldg_reserved_cash.sum())
        self.set_aside += res
        return int(st.escrow_next_cargo_id), float(st.total_system_money()), res, keep

    def after4(self, first: int, money: float, reserved: float, keep: np.ndarray, sites: float) -> None:
        st = self.st
        # stage 4 clears last week's revenue; this week's sales wait there, outside the money total, until stage 7
        if not _near(money, float(st.total_system_money()) + float(st.bldg_revenue.sum()) - sites):
            self.fail("시장 단계에서 돈이 생기거나 사라짐")
        if float(st.bldg_reserved_cash.min(initial=0.0)) < -1e-6:
            self.fail("예약금이 음수")
        self.spent += reserved - float(st.bldg_reserved_cash.sum())
        new = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= first))
        for i in new.tolist():
            self.cargo[int(st.escrow_cargo_id[i])] = float(st.escrow_amount_money[i])
        self.taken += float(st.escrow_amount_money[new].sum())
        g = st.escrow_good_id[new].astype(np.int64)
        sel = (g >= STRATEGIC_MARKET_START) & (g < STRATEGIC_MARKET_END)
        new, g = new[sel], g[sel]
        a, b, q = st.escrow_origin_region[new].astype(np.int64), st.escrow_dest_region[new].astype(np.int64), st.escrow_qty[new]
        col = g - STOCKPILE_OFFSET
        under = st.region_stockpile[a, col] < keep[a, col] - 1e-3 - 1e-6 * keep[a, col]
        if np.any(under):
            self.under_reserve += int(under.sum())
            self.fail("발송한 지역의 재고가 수출 유보 아래로 내려감")
        ma, mb = st.region_market_id[a].astype(np.int64), st.region_market_id[b].astype(np.int64)
        got: dict[tuple[int, int, int], float] = defaultdict(float)
        for good, x, y, v in zip(g.tolist(), ma.tolist(), mb.tolist(), q.tolist()):
            if x != y:
                got[good, x, y] += v
        groups: dict[tuple[int, int], list[int]] = defaultdict(list)
        for t in np.flatnonzero((st.route_active == 1) & (st.route_good_id >= STRATEGIC_MARKET_START)
                                & (st.route_good_id < STRATEGIC_MARKET_END)).tolist():
            groups[int(st.route_good_id[t]), int(st.route_exporter_market[t])].append(t)
        for (good, x), ts in groups.items():
            asked = sum(float(st.route_volume[t]) for t in ts)
            left = sum(got.get((good, x, int(st.route_importer_market[t])), 0.0) for t in ts)
            self.shipped[good] += left
            if len(ts) < 2 or left <= 1.0:
                continue
            self.contests += 1
            legs = {int(st.route_hop_edges[t, 0]) for t in ts if int(st.route_hop_edges[t, 0]) >= 0}
            self.leg_full += any(float(st.edge_capacity_used[e]) >= float(st.edge_capacity_max[e]) - 1.0 for e in legs)
            for t in ts:
                y, v = int(st.route_importer_market[t]), float(st.route_volume[t])
                row, ship = self.share[good, x, y], got.get((good, x, int(st.route_importer_market[t])), 0.0)
                row[0] += 1
                row[1] += v
                row[2] += left * v / asked
                row[3] += ship
                row[4] += ship <= 1e-6
        # inputs a region could not buy because the good was gone (not for lack of cash)
        want = st.bldg_submitted_in_qty - st.bldg_alloc_in_qty
        ig = st.bldg_in_good_ids.astype(np.int64)
        s = (ig >= STRATEGIC_MARKET_START) & (ig < STRATEGIC_MARKET_END) & (st.bldg_submitted_in_qty > 1e-6)
        rr = np.broadcast_to(st.bldg_region_id[:, None], ig.shape)[s].astype(np.int64)
        gone = (st.region_stockpile[rr, ig[s] - STOCKPILE_OFFSET] < 1e-3) & (want[s] > 1e-6 * st.bldg_submitted_in_qty[s])
        self.empty[np.unique(rr[gone])] += 1


def run(scenario: str, weeks: int, seed: int, ai: str, save_at=None, load=None) -> dict:
    core = load_simulation(load) if load else engine.SimulationCore.load_scenario(ROOT / "data" / SCENARIOS[scenario], seed=seed)
    if ai == "others":
        core.set_player_country(0)
    st = core.state
    n_r = int(st.region_id.shape[0])
    codes = [str(st.region_idx_to_code[r]) for r in range(n_r)]
    actors = [c for c in range(int(st.country_id.shape[0])) if ai == "all" or c != 0]
    people = lambda: np.bincount(st.pop_region_id, weights=st.pop_size, minlength=n_r)  # noqa: E731
    p0, m0, t0 = people(), float(st.total_system_money()), st.country_treasury.copy()
    low, stock_low, ls_short, hashes = p0.copy(), st.region_stockpile[:, COLS].copy(), np.zeros(n_r), {}
    first = int(st.current_week)
    with Books(st) as bk:
        while int(st.current_week) < weeks:
            week = int(st.current_week)
            if save_at and week == int(save_at[0]):
                save_simulation(core, save_at[1])
            if ai != "off":
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), actors))
            moving = (st.escrow_status == ESCROW_IN_TRANSIT)
            had = st.region_stockpile[:, COLS].sum(axis=0) + np.bincount(
                st.escrow_good_id[moving], weights=st.escrow_qty[moving], minlength=200)[STRATEGIC_MARKET_START:STRATEGIC_MARKET_END]
            money = float(st.total_system_money())
            core.step_week()
            if not _near(money + float(st.tick_money_minted) - float(st.tick_money_burned), float(st.total_system_money())):
                bk.errs.append(f"W{week} 돈 총량")
            moving = (st.escrow_status == ESCROW_IN_TRANSIT)
            has = st.region_stockpile[:, COLS].sum(axis=0) + np.bincount(
                st.escrow_good_id[moving], weights=st.escrow_qty[moving], minlength=200)[STRATEGIC_MARKET_START:STRATEGIC_MARKET_END]
            for k, g in enumerate(GOODS):
                flow = float(st.tick_goods_produced[g] - st.tick_goods_consumed[g] - st.tick_goods_lost[g])
                if abs(has[k] - had[k] - flow) > 1e-6 * max(1.0, float(has[k])) + 1e-2:
                    bk.errs.append(f"W{week} 재화 {g} 총량 차이 {has[k] - had[k] - flow:.4f}")
            low = np.minimum(low, people())
            stock_low = np.minimum(stock_low, st.region_stockpile[:, COLS])
            ls_short += np.maximum(st.region_local_goods[:, LOCAL_OXYGEN, 3], st.region_local_goods[:, LOCAL_WATER, 3]) > 0.01
            if week + 1 in MARKS or week + 1 == weeks:
                hashes[week + 1] = core.get_state_hash()
    transit = sum(bk.cargo.values())
    if not _near(bk.opened + bk.taken, bk.paid + bk.refunded + transit):
        bk.errs.append("대금: 예치 ≠ 지급 + 환불 + 운송 중")
    if not _near(bk.set_aside, bk.spent + bk.given_back, tol=1.0):
        bk.errs.append("예약금: 예약 ≠ 사용 + 반환")
    p1 = people()
    alive = st.pop_size > 0
    c = [str(st.country_idx_to_code[i]) for i in range(int(st.country_id.shape[0]))]
    mk = [c[int(o)] for o in st.market_owner_country_id]
    due = sum(abs(v[3] - v[2]) for v in bk.share.values()) / 2.0
    return {
        "case": {"scenario": scenario, "weeks": weeks, "from": first, "seed": seed, "ai": ai, "loaded": bool(load)},
        "hashes": hashes, "errors": bk.errs, "money": [m0, float(st.total_system_money())],
        "reserved": [bk.set_aside, bk.spent, bk.given_back],
        "escrow": [bk.opened + bk.taken, bk.paid, bk.refunded, transit],
        "contests": bk.contests, "leg_full": bk.leg_full, "misplaced": due, "under_reserve": bk.under_reserve,
        "nil": int(sum(v[4] for v in bk.share.values())), "route_weeks": int(sum(v[0] for v in bk.share.values())),
        "traded": {str(g): bk.shipped[g] for g in GOODS if bk.shipped[g] > 0},
        "sol": float(np.average(st.pop_sol[alive], weights=st.pop_size[alive])),
        "treasury": {c[i]: [float(t0[i]), float(st.country_treasury[i])] for i in range(len(c))},
        "routes": {f"{g}:{mk[x]}>{mk[y]}": v for (g, x, y), v in bk.share.items()},
        "regions": {codes[r]: [float(p0[r]), float(low[r]), float(p1[r]), int(ls_short[r]), int(bk.empty[r])] for r in range(n_r)},
        "space_low": {codes[r]: [float(x) for x in stock_low[r]] for r in range(n_r) if not st.region_has_atmosphere[r]},
    }


def compare(a: dict, b: dict) -> dict:
    """What the second run (candidate) changed against the first (main)."""
    ra, rb = a["regions"], b["regions"]
    ratio = {k: rb[k][2] / ra[k][2] for k in ra if ra[k][2] > 0}
    worst = sorted(ratio, key=ratio.get)[:5]
    return {
        "case": a["case"], "same_hash": {w: a["hashes"][w] == b["hashes"].get(w) for w in a["hashes"]},
        "hash": {w: [a["hashes"][w][:12], b["hashes"].get(w, "")[:12]] for w in a["hashes"]},
        "errors": [len(a["errors"]), len(b["errors"])], "money_end": [a["money"][1], b["money"][1]],
        "people": [sum(v[2] for v in ra.values()), sum(v[2] for v in rb.values())],
        "sol": [a["sol"], b["sol"]], "misplaced": [a["misplaced"], b["misplaced"]],
        "nil": [a["nil"], b["nil"]], "route_weeks": [a["route_weeks"], b["route_weeks"]],
        "contests": [a["contests"], b["contests"]], "leg_full": [a["leg_full"], b["leg_full"]],
        "ls_short": [sum(v[3] for v in ra.values()), sum(v[3] for v in rb.values())],
        "empty": [sum(v[4] for v in ra.values()), sum(v[4] for v in rb.values())],
        "below_90": [[k for k, v in r.items() if v[1] < 0.9 * v[0]] for r in (ra, rb)],
        "worst": {k: [ra[k][1:], rb[k][1:], round(ratio[k], 3)] for k in worst},
        "best": round(max(ratio.values()), 3) if ratio else None,
        "treasury_worst": min(((b["treasury"][k][1] - v[1]) / max(1.0, abs(v[1])), k) for k, v in a["treasury"].items()),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=tuple(SCENARIOS), default="2035")
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--ai", choices=("off", "others", "all"), default="off")
    ap.add_argument("--save-at", nargs=2, metavar=("WEEK", "FILE"))
    ap.add_argument("--load", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("OLD", "NEW"))
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.compare:
        old, new = (json.loads(p.read_text(encoding="utf-8")) for p in a.compare)
        print(json.dumps(compare(old, new), ensure_ascii=False, indent=1))
        return 1 if old["errors"] or new["errors"] else 0
    r = run(a.scenario, a.weeks, a.seed, a.ai, a.save_at, a.load)
    if a.json:
        a.json.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    print(r["case"], {w: h[:12] for w, h in r["hashes"].items()}, "오류", len(r["errors"]), r["errors"][:5])
    return 1 if r["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
