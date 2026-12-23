"""ETS-M5B-P1-INBOUND-AWARE-COMPARISON-R1: the same 2035 game twice, with today's trade rule and with P1 (game/economy/inbound.py).

The normal game without a new base, led by the AI except for ``--player`` (``--no-ai``: nobody is led). Written down for every
arm: the cargo table; every cargo under its permanent id (sent, taken in, thrown away for want of room, lost, what it cost,
how much of that was freight); per country the treasury, weeks without money, bankruptcies and people; per space base its people,
the weeks its facilities went short and of what, and its stores; prices; whether money and goods add up every week. ``--save-at``
saves, reopens and plays to the end: same hash, same cargo ended, each once. The game is only watched, never changed.

    .venv\\Scripts\\python tools/m5b_inbound_compare.py --seed 777 --player 3 --weeks 3000 --modes control,P1 --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_supply_compare as cmp  # noqa: E402  (sets the thread count before numpy loads)

import numpy as np  # noqa: E402

from game.core.constants import ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, STOCKPILE_OFFSET  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from tools.m5b_cargo_receipts import Receipts  # noqa: E402

BROKE = 1000.0  # a treasury below this buys next to nothing


def name(g: int) -> str:
    return GOOD_CODE_BY_ID[g].split(".", 1)[1]


def step(core, ai: bool) -> None:
    core.enqueue_commands(cmp.others(core) if ai else [])
    core.step_week()


class Log:
    def __init__(self, core) -> None:
        st = core.state
        self.st, self.last = st, int(st.escrow_next_cargo_id)
        self.space = [r for r in range(int(st.region_id.shape[0])) if int(st.region_has_atmosphere[r]) == 0]
        self.began = {r: (int(st.region_owner_country_id[r]), self.people(r)) for r in self.space}
        self.least, self.least_week = {r: self.began[r][1] for r in self.space}, {r: 0 for r in self.space}
        self.rows, self.sent, self.errors, self.ms = [], {}, [], []
        self.short, self.empty, self.fill, self.broke, self.fails = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter), Counter(), Counter()
        self.least_cash, self.price, self.was_bankrupt = {}, np.zeros(60), st.bldg_is_bankrupt.copy()
        self.half, self.moved, self.weeks = {}, {}, 0

    def people(self, r: int) -> int:
        return int(self.st.pop_size[self.st.pop_region_id == r].sum())

    def after(self, money: float) -> None:
        st, week = self.st, int(self.st.current_week) - 1
        self.weeks += 1
        dm = float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned)
        if abs(dm) > 1e-9 * abs(money) + 1e-2:
            self.errors.append(f"W{week} money {dm}")
        if bool(np.any(st.edge_capacity_used > st.edge_capacity_max + 0.5)):
            self.errors.append(f"W{week} leg over capacity")
        if float(st.region_stockpile.min()) < -1e-9 or float(st.country_treasury.min()) < -1e-6:
            self.errors.append(f"W{week} negative store or treasury")
        cap = st.region_stockpile_max
        if bool(np.any((cap > 0.0) & (st.region_stockpile > cap + 1e-6))):
            self.errors.append(f"W{week} store over capacity")
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        if np.unique(st.escrow_cargo_id[live]).size != live.size:
            self.errors.append(f"W{week} one cargo id twice")
        coming: Counter = Counter()
        fresh = []
        for i in live.tolist():
            k = int(st.escrow_dest_region[i]), int(st.escrow_good_id[i])
            if int(st.escrow_cargo_id[i]) < self.last:
                coming[k] += float(st.escrow_qty[i])
            else:
                fresh.append(i)
        for i in fresh:
            o, r, g, q = int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]), int(st.escrow_good_id[i]), float(st.escrow_qty[i])
            size = float(cap[r, g - STOCKPILE_OFFSET]) if g >= STOCKPILE_OFFSET else 0.0
            kind = "civil" if g < STOCKPILE_OFFSET else "refill" if st.region_market_id[o] == st.region_market_id[r] else "trade"
            paid = float(st.escrow_amount_money[i])
            self.sent[int(st.escrow_cargo_id[i])] = (week, r, g, q, kind, int(st.escrow_buyer_entity_id[i]) & 0xFFFFFFFF, paid,
                                                     paid - q * float(st.market_current_price[int(st.region_market_id[o]), g]),
                                                     size > 0.0 and coming[r, g] + float(st.region_stockpile[r, g - STOCKPILE_OFFSET]) >= size)
        self.last = int(st.escrow_next_cargo_id)
        self.rows.append(live.size)
        for c in range(int(st.country_id.shape[0])):
            cash = float(st.country_treasury[c])
            self.broke[c] += cash < BROKE
            self.least_cash[c] = min(cash, self.least_cash.get(c, cash))
        now = st.bldg_is_bankrupt[: self.was_bankrupt.shape[0]]
        for b in np.flatnonzero((now != 0) & (self.was_bankrupt == 0)).tolist():
            self.fails["space" if int(st.bldg_region_id[b]) in self.began else "earth"] += 1
        self.was_bankrupt = st.bldg_is_bankrupt.copy()
        self.price += st.market_current_price[:, :60].mean(axis=0)
        lacks = (st.bldg_in_good_ids >= STOCKPILE_OFFSET) & (st.bldg_submitted_in_qty > 1e-6) & (st.bldg_alloc_in_qty < 0.999 * st.bldg_submitted_in_qty)
        for b, k in zip(*np.nonzero(lacks)):
            self.short[int(st.bldg_region_id[b])][int(st.bldg_in_good_ids[b, k])] += 1
        for r in self.space:
            for sp in np.flatnonzero(cap[r, :10] > 0.0).tolist():
                self.fill[r][sp] += float(st.region_stockpile[r, sp] / cap[r, sp])
                self.empty[r][sp] += float(st.region_stockpile[r, sp]) < 1e-3
            n = self.people(r)
            if n < self.least[r]:
                self.least[r], self.least_week[r] = n, week
            if self.began[r][1] > 0 and n < 0.5 * self.began[r][1]:
                self.half.setdefault(r, week)
            if int(st.region_owner_country_id[r]) != self.began[r][0]:
                self.moved.setdefault(r, week)

    def table(self, rec: Receipts) -> dict:
        st, n = self.st, np.array(self.rows)
        code, land = st.region_idx_to_code, [st.country_idx_to_code[c] for c in range(int(st.country_id.shape[0]))]
        kinds: dict = {k: Counter() for k in ("trade", "refill", "civil")}
        good, spent, waste = defaultdict(Counter), defaultdict(Counter), Counter()
        lasted = Counter()
        for k, (w, r, g, q, kind, buyer, paid, freight, beyond) in self.sent.items():
            x, c = rec.ended.get(k), kinds[kind]
            row_weeks = (x.week if x else self.weeks) - w
            c.update(cargos=1, qty=q, paid=paid, freight=freight, row_weeks=row_weeks, sent_beyond_store=int(beyond), row_weeks_beyond_store=row_weeks * beyond)
            spent[buyer].update({kind: paid, "freight": freight})
            lasted[kind] = max(lasted[kind], row_weeks)
            if g >= STOCKPILE_OFFSET and r in self.began:
                good[f"{code[r]}:{name(g)}"].update(cargos=1, sent=q)
            if x is None:
                c.update(flying=1, flying_qty=q)
                continue
            c.update(landed=int(x.status != "LOST"), lost=int(x.status == "LOST"), refund=x.refund)
            if g >= STOCKPILE_OFFSET:
                c.update(accepted=x.accepted, overflow=x.overflow, overflow_paid=paid * x.overflow / q, nothing_fitted=int(x.status != "LOST" and x.accepted <= 0.0))
                waste[buyer] += paid * x.overflow / q
                if r in self.began:
                    good[f"{code[r]}:{name(g)}"].update(accepted=x.accepted, overflow=x.overflow)
        full = np.flatnonzero(n >= st.escrow_status.shape[0])

        def r1(c) -> dict:
            return {k: round(float(v), 1) for k, v in c.items()}

        bases = {code[r]: {"people": [self.began[r][1], self.people(r)], "least": self.least[r], "least_week": self.least_week[r], "half_empty_since": self.half.get(r),
                           "other_owner_since": self.moved.get(r), "short_facility_weeks": {name(g): v for g, v in sorted(self.short[r].items())},
                           "store_empty_weeks": {name(sp + STOCKPILE_OFFSET): v for sp, v in self.empty[r].items() if v},
                           "store_fill": {name(sp + STOCKPILE_OFFSET): round(v / self.weeks, 3) for sp, v in self.fill[r].items()}} for r in self.space}
        return {
            "peak": int(n.max()), "full_weeks": int(full.size), "first_full_week": int(full[0]) if full.size else None, "rows_mean": round(float(n.mean()), 1),
            "peaks_250": [int(n[i:i + 250].max()) for i in range(0, len(n), 250)], "cargo": {k: r1(c) for k, c in kinds.items()}, "longest_row_weeks": dict(lasted),
            "countries": {land[c]: {"treasury": round(float(st.country_treasury[c])), "least": round(self.least_cash[c]), "broke_weeks": self.broke[c],
                                    "people": int(st.pop_size[st.region_owner_country_id[st.pop_region_id] == c].sum()), **r1(spent[c]), "overflow_paid": round(waste[c])}
                          for c in range(len(land))},
            "bankruptcies": dict(self.fails), "bankrupt_at_end": int(np.count_nonzero(st.bldg_is_bankrupt)), "people": int(st.pop_size.sum()),
            "earth_short_facility_weeks": sum(sum(v.values()) for r, v in self.short.items() if r not in self.began), "bases": bases,
            "to_bases": {k: r1(v) for k, v in sorted(good.items())}, "prices": {name(g): round(float(self.price[g] / self.weeks), 3) for g in range(STOCKPILE_OFFSET, 57)}}


def play(seed: int, player: int, weeks: int, mode: str, ai: bool, save_at: int) -> dict:
    core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=seed, m5b_frontier=True, m5b_supply_trial="off" if mode == "control" else mode)
    core.set_player_country(player)
    st, rec, log, saved, ms = core.state, Receipts(core.state), Log(core), None, []
    tmp = Path(tempfile.mkdtemp(prefix="m5b_in_"))
    for week in range(weeks):
        if save_at and week == save_at:
            saved = save_simulation(core, tmp / "x.sav")
        core.enqueue_commands(cmp.others(core) if ai else [])
        money, t0 = float(st.total_system_money()), time.perf_counter()
        with rec:
            core.step_week()
        ms.append((time.perf_counter() - t0) * 1e3 - rec.ms)
        log.after(money)
    same = cargo = None
    if saved:
        c = load_simulation(saved, experiment=context_of(core))
        again = Receipts(c.state)
        with again:
            while int(c.state.current_week) < weeks:
                step(c, ai)
        same = c.get_state_hash() == core.get_state_hash()
        cargo = not again.errors and again.ended == {k: x for k, x in rec.ended.items() if x.week >= save_at}
    errs = log.errors + rec.errors
    flying = {int(i) for i in st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]}
    lost = [k for k in log.sent if (k in rec.ended) == (k in flying)]
    if lost:
        errs.append(f"{len(lost)} cargo ids neither or both in flight and ended")
    return {"seed": seed, "player": st.country_idx_to_code[player], "ai": ai, "weeks": weeks, "mode": mode, "hash": core.get_state_hash(), "plain_hash": cmp.plain_hash(core),
            **log.table(rec), "ms_median": round(float(np.median(ms)), 3), "ms_p95": round(float(np.percentile(ms, 95)), 3),
            "save_at": save_at, "reopened": same, "reopened_same_cargo": cargo, "n_errors": len(errs), "errors": errs[:8]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--player", type=int, default=3, help="index of the country the AI does not lead")
    ap.add_argument("--weeks", type=int, default=3000)
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--save-at", type=int, default=0)
    ap.add_argument("--modes", default="control,P1")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    rows = [play(a.seed, a.player, a.weeks, m, not a.no_ai, a.save_at) for m in a.modes.split(",")]
    for x in rows:
        t = x["cargo"]["trade"]
        print(f"{x['mode']:<8}{x['player']} seed {x['seed']} rows {x['peak']} full {x['full_weeks']} trade {t.get('cargos')} overflow {t.get('overflow')} paid {t.get('paid')} "
              f"treasury {({k: v['treasury'] for k, v in x['countries'].items()})} bankrupt {x['bankruptcies']} "
              f"short {({k: sum(v['short_facility_weeks'].values()) for k, v in x['bases'].items()})} reopened {x['reopened']}/{x['reopened_same_cargo']} ms {x['ms_median']} errors {x['n_errors']} {x['errors'][:2]}")
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return 0 if all(x["n_errors"] == 0 and x["reopened"] is not False and x["reopened_same_cargo"] is not False for x in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
