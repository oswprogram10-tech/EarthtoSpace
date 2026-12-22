"""ETS-M5B-LEO-ICE-R1: the water-ice ledger of the low-orbit hub, normal 2035 start against the uncrewed Shackleton start.

Same seed, same weeks, both starts played by the engine as they are; nothing is changed or added by this tool (it only
reads the state after stages 1, 3, 4 and 5 of each week). For every week and region it books the ice that was made,
landed, spilled over a full store, used and sent away; the orders placed, the part filled the same week and the part left
open; the money escrowed and paid for ice cargo; and, for the hub, oxygen, water, births and deaths. For every trade
route it books the importer's share of the ice that really left the exporter that week, by requested volume (design 7.4:
"importers competing for the same export surplus share it in proportion to the volume they ask for"), and what it got.

Checks (exit code 1 when one fails): each region's ice store closes every week; the money total changes only by recorded
sources and sinks; ice cargo is never paid twice or left unpaid; the hub's residents change only by births, deaths and
moves in the movement ledger.

    .venv\\Scripts\\python tools/m5b_leo_ice_ledger.py [--weeks 160] [--seed 777] [--ai off|others] [--every 10] [--json OUT.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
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
    GOOD_ID_BY_CODE,
    PROF_ENGINEER,
    PROF_MACHINIST,
    STOCKPILE_OFFSET,
)
from game.economy.logistics import build_region_supply_lead_weeks  # noqa: E402
from game.economy.market import _strategic_export_reserve_table  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
HUB, BASE, PORT = "earth_leo_hub", S.SITE_CODE, "earth_usa_ksc"
ICE = int(GOOD_ID_BY_CODE["goods.water_ice"])
K = ICE - STOCKPILE_OFFSET
STARTS = ("normal", "uncrewed")
FLOWS = ("made", "landed", "spilled", "used", "sent")


def export_reserve(st) -> np.ndarray:
    """[region] ice the engine's own rule keeps before a region may export."""
    return _strategic_export_reserve_table(
        int(st.region_id.shape[0]), int(st.bldg_id.shape[0]), st.region_has_atmosphere, st.region_stockpile_max,
        build_region_supply_lead_weeks(st), st.bldg_region_id, st.bldg_level, st.bldg_employment_ratio, st.bldg_efficiency,
        st.bldg_is_bankrupt, st.bldg_in_good_ids, st.bldg_submitted_in_qty, st.bldg_out_good_ids, st.bldg_out_qty_per_lvl,
    )[:, K]


class Ledger:
    """Wraps the engine's stage functions of the running process, reads after each, changes nothing."""

    STAGES = ("stage1_clear_escrows", "stage3_aggregate_orders", "stage4_clear_markets_and_trade", "stage5_finalize_production")

    def __init__(self, st) -> None:
        self.st, self.rows, self.errs = st, [], []
        self.open_cargo: dict[int, tuple[float, float]] = {}
        self.paid = self.escrowed = self.refunded = 0.0

    def __enter__(self):
        self._orig = {n: getattr(engine, n) for n in self.STAGES}
        for n, f in self._orig.items():
            setattr(engine, n, self._wrap(n[5], f))
        return self

    def __exit__(self, *_a) -> None:
        for n, f in self._orig.items():
            setattr(engine, n, f)

    def _wrap(self, stage: str, f):
        def run(st, *a, **k):
            if st is not self.st:
                return f(st, *a, **k)
            before = getattr(self, "_before" + stage)()
            out = f(st, *a, **k)
            getattr(self, "_after" + stage)(before)
            return out
        return run

    def _ice(self) -> np.ndarray:
        return self.st.region_stockpile[:, K].astype(np.float64).copy()

    # stage 1: cargo lands, the seller is paid out of escrow
    def _before1(self):
        st = self.st
        n = int(st.region_id.shape[0])
        self.row = {f: np.zeros(n) for f in FLOWS} | {"start": self._ice()}
        return st.escrow_status.copy(), self._ice()

    def _after1(self, before) -> None:
        st, (was, ice) = self.st, before
        for i in np.flatnonzero((was == ESCROW_IN_TRANSIT) & (st.escrow_status != ESCROW_IN_TRANSIT) & (st.escrow_good_id == ICE)).tolist():
            qty, money = self.open_cargo.pop(int(st.escrow_cargo_id[i]), (None, None))
            if qty is None or abs(qty - float(st.escrow_qty[i])) > 1e-6 or abs(money - float(st.escrow_amount_money[i])) > 1e-3:
                self.errs.append(f"W{int(st.current_week)} 정산된 얼음 화물이 발송 기록과 다름")
                continue
            if int(st.escrow_status[i]) == ESCROW_DELIVERED:
                self.paid += money
                self.row["landed"][int(st.escrow_dest_region[i])] += qty
            else:
                self.refunded += money
        self.row["spilled"] += self.row["landed"] - (self._ice() - ice)

    # stage 3: orders
    def _before3(self):
        return None

    def _after3(self, _b) -> None:
        st = self.st
        self.row["ordered"] = st.region_reorder_req[:, K].astype(np.float64).copy()
        want = np.zeros(self.row["start"].shape[0])
        np.add.at(want, st.bldg_region_id, np.where(st.bldg_in_good_ids == ICE, st.bldg_submitted_in_qty, 0.0).sum(axis=1))
        self.row["wanted"] = want

    # stage 4: local use, automatic orders, trade routes
    def _before4(self):
        return int(self.st.escrow_next_cargo_id), self._ice()

    def _after4(self, before) -> None:
        st, (first, ice), row = self.st, before, self.row
        n, mkt = row["start"].shape[0], st.region_market_id
        np.add.at(row["used"], st.bldg_region_id, np.where(st.bldg_in_good_ids == ICE, st.bldg_alloc_in_qty, 0.0).sum(axis=1))
        row["cargo"], traded = [], Counter()
        exported = np.zeros(n)
        for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id == ICE) & (st.escrow_cargo_id >= first)).tolist():
            a, b, q = int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]), float(st.escrow_qty[i])
            money = float(st.escrow_amount_money[i])
            row["sent"][a] += q
            row["cargo"].append((a, b, q, money))
            self.open_cargo[int(st.escrow_cargo_id[i])] = (q, money)
            self.escrowed += money
            if mkt[a] != mkt[b] and st.region_owner_country_id[a] != st.region_owner_country_id[b]:
                exported[a] += q
                traded[int(mkt[a]), int(mkt[b])] += q
        row["unfilled"] = st.region_reorder_req[:, K].astype(np.float64).copy()
        row["reserve"] = export_reserve(st)
        free = np.maximum(0.0, self._ice() - row["reserve"]) + exported  # what routes could take after home orders
        row["exportable"] = free
        row["shares"] = {}
        act = np.flatnonzero((st.route_active == 1) & (st.route_good_id == ICE))
        for m in sorted({int(st.route_exporter_market[t]) for t in act}):
            ts = [int(t) for t in act if int(st.route_exporter_market[t]) == m]
            asked = sum(float(st.route_volume[t]) for t in ts)
            left = sum(traded[m, int(st.route_importer_market[t])] for t in ts)  # what the routes really carried away
            for t in ts:
                imp, vol = int(st.route_importer_market[t]), float(st.route_volume[t])
                row["shares"][m, imp] = (t, vol, left * vol / asked, traded[m, imp])
        self._ice_4 = self._ice()
        if np.abs(ice - row["used"] - row["sent"] - self._ice_4).max() > 0.05:
            self.errs.append(f"W{int(st.current_week)} 4단계 얼음 비축이 사용·발송과 맞지 않음")

    # stage 5: production
    def _before5(self):
        return self._ice()

    def _after5(self, before) -> None:
        st, row = self.st, self.row
        # the stage's own formula; its total is checked against the engine's produced-goods counter
        scale = st.bldg_level.astype(np.float64) * st.bldg_employment_ratio * st.bldg_efficiency * st.bldg_min_input_ratio
        out = np.where(st.bldg_is_bankrupt == 0, scale, 0.0)[:, None] * st.bldg_out_qty_per_lvl
        np.add.at(row["made"], st.bldg_region_id, np.where(st.bldg_out_good_ids == ICE, out, 0.0).sum(axis=1))
        row["o2_made"] = np.zeros(row["start"].shape[0])
        np.add.at(row["o2_made"], st.bldg_region_id, np.where(st.bldg_out_good_ids == S.GID_O2, out, 0.0).sum(axis=1))
        for good, mine in ((ICE, row["made"]), (S.GID_O2, row["o2_made"])):
            if abs(float(st.tick_goods_produced[good]) - float(mine.sum())) > 1e-3 * max(1.0, float(mine.sum())):
                self.errs.append(f"W{int(st.current_week)} 생산량이 엔진 집계와 다름(재화 {good})")
        row["spilled"] += row["made"] - (self._ice() - before)

    def close(self) -> dict:
        """End of the week: the store must equal start + made + landed - spilled - used - sent."""
        st, row = self.st, self.row
        row["end"] = self._ice()
        gap = row["start"] + row["made"] + row["landed"] - row["spilled"] - row["used"] - row["sent"] - row["end"]
        week = int(st.current_week) - 1
        if np.abs(gap).max() > 0.05 or row["spilled"].min() < -0.05:
            self.errs.append(f"W{week} 얼음 장부 차이 {np.abs(gap).max():.3f}")
        self.rows.append(row)
        return row


def hub_people(st, hub: int, was: dict[int, int]) -> dict[str, int]:
    """The hub's births, deaths and people in / out this week, from the engine's movement ledger. ``was``: region of every
    cohort UID before the week (a cohort that emptied has no row afterwards)."""
    where = was | dict(zip(st.pop_uid.tolist(), st.pop_region_id.tolist()))
    a, out = moves.current(st).recorded(), dict.fromkeys(("born", "died", "came", "left"), 0)
    for kind, src, dst, n in zip(a["kind"].tolist(), a["src_uid"].tolist(), a["dst_uid"].tolist(), a["n"].tolist()):
        if kind == moves.HOLD:
            continue
        at_src, at_dst = src >= 0 and where.get(src) == hub, dst >= 0 and where.get(dst) == hub
        if kind == moves.BIRTH:
            out["born"] += n * at_dst
        elif kind == moves.DEATH:
            out["died"] += n * at_src
        elif at_src != at_dst:
            out["came" if at_dst else "left"] += n
    return out


def start(kind: str, seed: int):
    kw = {"m5b_settlement": S.START_VARIANT} if kind == "uncrewed" else {}
    core = engine.SimulationCore.load_scenario(SCENARIO, seed=seed, **kw)
    core.set_player_country(int(core.state.region_owner_country_id[core.state.region_code_to_idx[HUB]]))
    return core


def orders(core) -> list:
    """The owner's orders of the uncrewed test: the habitation module, then 200 machinists and 20 engineers, then 20
    machinists home at W60 (the orders of the combined candidate's 400-week runs)."""
    st, me = core.state, int(core.player_country_id)
    port = int(st.region_code_to_idx[PORT])
    if int(st.current_week) == 60:
        return [SettlementCommand(country_id=me, action="withdraw", region_id=port, profession=int(PROF_MACHINIST), count=20,
                                  request_id="w60:home")]
    if int(st.current_week) == 0:
        return [BuildModuleCommand(country_id=me, site_id=S.site_region(st), module_type_id=S.HAB_KEY)]
    hab = S._row_of_uid(st.bldg_uid, int(st.m5b_settlement["start"]["hab_bldg_uid"]))
    if int(st.bldg_level[hab]) <= 0 or st.m5b_settlement["voyages"]:
        return []
    return [SettlementCommand(country_id=me, action="dispatch", region_id=port, profession=int(p), count=n,
                              request_id=f"first:{int(p)}") for p, n in ((PROF_MACHINIST, 200), (PROF_ENGINEER, 20))]


def run(kind: str, weeks: int = 160, seed: int = 777, ai: str = "off") -> dict:
    core = start(kind, seed)
    st = core.state
    codes = [st.region_idx_to_code[r] for r in range(int(st.region_id.shape[0]))]
    hub, me = codes.index(HUB), int(core.player_country_id)
    others = [c for c in range(int(st.country_id.shape[0])) if c != me]
    hubrows = []
    with Ledger(st) as led:
        for week in range(weeks):
            if ai == "others":
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), others))
            if S.is_on(st):
                core.enqueue_commands(orders(core))
            money, people = float(st.total_system_money()), S.residents(st, hub)
            was = dict(zip(st.pop_uid.tolist(), st.pop_region_id.tolist()))
            core.step_week()
            row = led.close()
            dm = float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned)
            if abs(dm) > 1e-9 * abs(money) + 1e-2:
                led.errs.append(f"W{week} 돈 장부 {dm}")
            led.errs += [f"W{week} 이동 장부 {x}" for x in moves.check(st)]
            ppl = hub_people(st, hub, was)
            if people + ppl["born"] - ppl["died"] + ppl["came"] - ppl["left"] != S.residents(st, hub):
                led.errs.append(f"W{week} 허브 주민 변화가 출생·사망·이동 기록과 다름")
            hubrows.append({
                "week": week, "ice": float(row["end"][hub]), "wanted": float(row["wanted"][hub]), "used": float(row["used"][hub]),
                "ordered": float(row["ordered"][hub]), "unfilled": float(row["unfilled"][hub]), "landed": float(row["landed"][hub]),
                "o2": S._stock(st, hub, S.GID_O2), "h2o": S._stock(st, hub, S.GID_H2O),
                "o2_short": float(st.region_local_goods[hub, S.GID_O2 - S.LOCAL_GOOD_OFFSET, 3]),
                "o2_made": float(row["o2_made"][hub]),
                **ppl, "people": S.residents(st, hub), "treasury": float(st.country_treasury[me])})
    transit = sum(m for _q, m in led.open_cargo.values())
    if abs(led.escrowed - led.paid - led.refunded - transit) > 1e-6 * max(1.0, led.escrowed):
        led.errs.append("얼음 화물 대금: 예치 ≠ 지급 + 환불 + 운송 중")
    flow, share = Counter(), {}
    for r in led.rows:
        for a, b, q, _m in r["cargo"]:
            flow[codes[a], codes[b]] += q
        for (m, i), (_t, vol, due, got) in r["shares"].items():
            s = share.setdefault((m, i), [0, 0.0, 0.0, 0.0])
            s[0], s[1], s[2], s[3] = s[0] + 1, s[1] + vol, s[2] + due, s[3] + got
    c = [st.country_idx_to_code[int(o)] for o in st.market_owner_country_id]
    return {
        "start": kind, "seed": seed, "ai": ai, "weeks": weeks, "hash": core.get_state_hash(),
        "regions": {code: {f: float(sum(r[f][i] for r in led.rows)) for f in FLOWS}
                    | {"start": float(led.rows[0]["start"][i]), "end": float(led.rows[-1]["end"][i]),
                       "ordered_weeks": int(sum(r["ordered"][i] > 0 for r in led.rows)),
                       "open_weeks": int(sum(r["unfilled"][i] > 0 for r in led.rows)),
                       "exportable": float(sum(r["exportable"][i] for r in led.rows) / weeks)}
                    for i, code in enumerate(codes)},
        "cargo": {f"{a}>{b}": q for (a, b), q in flow.most_common()},
        "routes": {f"{c[m]}>{c[i]}": {"weeks": s[0], "volume": s[1] / s[0], "due": s[2], "shipped": s[3]}
                   for (m, i), s in sorted(share.items())},
        "money": {"escrowed": led.escrowed, "paid": led.paid, "refunded": led.refunded, "in_transit": transit},
        "hub": hubrows, "errors": led.errs,
    }


def show(a: dict, b: dict, every: int) -> None:
    print(f"시드 {a['seed']} · AI {a['ai']} · {a['weeks']}주 · 정상 {a['hash'][:12]} · 무인 {b['hash'][:12]}")
    print("\n얼음 장부(합계)          만듦(정상/무인)      사용             받음             보냄           넘침     주문이 남은 주")
    for code in a["regions"]:
        x, y = a["regions"][code], b["regions"][code]
        if x["used"] + x["made"] + x["landed"] + y["landed"] > 0:
            print(f"  {code:<22}" + "".join(f"{x[f]:>8,.0f}/{y[f]:<8,.0f}" for f in ("made", "used", "landed", "sent", "spilled"))
                  + f"{x['open_weeks']:>5}/{y['open_weeks']}")
    print("\n미국 시장으로 가는 얼음 교역로(그 주 실제 수출량을 계약량 비율로 나눈 몫 대 실제)")
    for r in (a, b):
        for k, v in r["routes"].items():
            if k.endswith(">USA"):
                print(f"  {r['start']:<9}{k:<9} {v['weeks']:>4}주 · 계약량 평균 {v['volume']:>7,.0f} · 비율 몫 {v['due']:>7,.0f} · 실제 {v['shipped']:>7,.0f}")
    print("\n저궤도 허브(사용·산소 생산·사망은 기간 합계)")
    print("  마지막 주   얼음            얼음 사용       산소 생산         산소 재고         사망         주민")
    for w in range(every, a["weeks"] + 1, every):
        x, y = a["hub"][w - every:w], b["hub"][w - every:w]
        print(f"  W{w - 1:<6}" + "  ".join(f"{p:>7,.0f}/{q:<7,.0f}" for p, q in (
            (x[-1]["ice"], y[-1]["ice"]), *((sum(h[k] for h in x), sum(h[k] for h in y)) for k in ("used", "o2_made")),
            (x[-1]["o2"], y[-1]["o2"]), (sum(h["died"] for h in x), sum(h["died"] for h in y)), (x[-1]["people"], y[-1]["people"]))))
    for r in (a, b):
        m = r["money"]
        print(f"대금({r['start']}): 예치 {m['escrowed']:,.0f} = 지급 {m['paid']:,.0f} + 환불 {m['refunded']:,.0f} + 운송 중 {m['in_transit']:,.0f}"
              f" · 장부 오류 {len(r['errors'])}건")
        for e in r["errors"][:10]:
            print("  오류:", e)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--weeks", type=int, default=160)
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--ai", choices=("off", "others"), default="off")
    ap.add_argument("--every", type=int, default=10)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    normal, uncrewed = (run(k, a.weeks, a.seed, a.ai) for k in STARTS)
    show(normal, uncrewed, a.every)
    if a.json:
        a.json.write_text(json.dumps({"normal": normal, "uncrewed": uncrewed}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if normal["errors"] or uncrewed["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
