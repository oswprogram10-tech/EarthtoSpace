"""ETS-M5B-PAID-PRESTOCK-ARRIVAL-COVERAGE-R1: the same base, seed and start played four times and compared.

  control   the game as it is           A   paid pre-stock from several legal stores
  B         crews only on supplies that really arrive in time          AB  both      (game/space/supply_trial.py)

The player's orders are those of tools/m5b_solid_worlds_flow.py. In every mode, control included, both questions are asked and
written down every week a crew could be sent: does the present 26-week rule say yes, does the arrival check say yes.

Written down per run: every cargo for the base under its own id (week, origin, quantity, price paid, landing week worked out on
the day it left, week it really ended, what the store took in, what did not fit, what was lost and refunded; measured around the
stage that settles it, tools/m5b_cargo_receipts.py), the base's stores, cash and cargo table every 26 weeks, weeks
in which something was missing, crews refused, what the other countries traded meanwhile, tick time; and once with cargo in
flight a save, reopened and played on, must end with the same hash and with the same cargo ended, each once.

    .venv\\Scripts\\python tools/m5b_supply_compare.py umbriel --owner BRZ --design --weeks 6000 --json out.json
    .venv\\Scripts\\python tools/m5b_supply_compare.py all --weeks-factor 0.2162 --weeks 3000 --jobs 2 --json all.json
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_solid_worlds_flow as flow  # noqa: E402  (sets the thread count before numpy loads)
from tools.m5b_cargo_receipts import DELIVERED, LOST, Receipts, totals  # noqa: E402
from tools.m5b_supply_trace import policy_file  # noqa: E402

import numpy as np  # noqa: E402

from game.core.commands import FrontierCommand  # noqa: E402
from game.core.constants import ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, LOCAL_OXYGEN, LOCAL_WATER, PROF_ENGINEER, STOCKPILE_COUNT, STOCKPILE_OFFSET  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.space import frontier as F, settlement as S, supply_trial as T  # noqa: E402

MODES = ("control", "A", "B", "AB")
SHORT = {g: GOOD_CODE_BY_ID[g].split(".")[1] for g in range(STOCKPILE_OFFSET, STOCKPILE_OFFSET + STOCKPILE_COUNT)}
FLYING = "IN_TRANSIT"
REPLAY = 300  # weeks played on after reopening a save


def others(core) -> list:
    """What the AI of every other country orders this week (--ai), the way tools/run_headless.py asks it."""
    from game.ai import evaluate_all_ai_countries

    me = int(core.player_country_id)
    return evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(int(core.state.country_id.shape[0])) if c != me])


def plain_hash(core) -> str:
    """The state hash without the experiment's own setting, so that two modes in which nothing differed compare equal."""
    d = core.state.m5b_frontier
    keep = d.pop(T.KEY, None)
    try:
        return core.get_state_hash()
    finally:
        if keep is not None:
            d[T.KEY] = keep


class Player:
    """The orders of one base. A game reopened from a save plays on the same way: they are read from the state alone."""

    def __init__(self, body: str, stay: int, design: bool, late: int = 0) -> None:
        self.body, self.stay, self.design, self.late, self.wished = body, stay, design, late, None

    def orders(self, core) -> list:
        st, out = core.state, flow.orders(core, self.body, self.stay)
        send = [c for c in out if isinstance(c, FrontierCommand) and c.action == "dispatch"]
        if not send:
            return out
        if self.wished is None:
            self.wished = int(st.current_week)
        if self.design or int(st.current_week) < self.wished + self.late:
            return [c for c in out if c not in send]
        if T.covers(st):
            with F.site_view(st, self.body):
                ok = T.coverage(st, flow.CREW_SIZE, int(send[0].region_id)).ok
            if not ok:  # the whole crew as one order: the game itself refuses it (asked once in half a year)
                if int(st.current_week) % 26:
                    return []
                return [FrontierCommand(country_id=send[0].country_id, action="dispatch", body_id=self.body, region_id=send[0].region_id,
                                        profession=PROF_ENGINEER, count=flow.CREW_SIZE, request_id=f"ask:{int(st.current_week)}")]
        return out


class World:
    """What the rest of the world did meanwhile: cargo bought and sold per country, and the existing space bases' supply."""

    def __init__(self, st) -> None:
        n = int(st.country_id.shape[0]) + 8  # a base may become a country of its own on the way (existing independence rule)
        self.bought, self.sold, self.cargos = np.zeros((n, 60)), np.zeros((n, 60)), np.zeros(n, dtype=int)
        self.price, self.weeks, self.slots_max, self.full, self.last_id = np.zeros(60), 0, 0, 0, int(st.escrow_next_cargo_id)
        self.old = [r for r in range(int(st.region_id.shape[0])) if int(st.region_has_atmosphere[r]) == 0]
        self.sent, self.short = np.zeros((int(st.region_id.shape[0]) + 64, 60)), Counter()
        self.began = {r: (int(st.region_owner_country_id[r]), int(st.pop_size[st.pop_region_id == r].sum())) for r in self.old}
        self.fate: dict = {}
        self.took: Counter = Counter()

    def after(self, st, bases: frozenset, ended: list) -> None:
        for x in ended:
            if x.dest in self.old and x.good >= STOCKPILE_OFFSET:
                self.took[x.dest] += x.accepted
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        new = live[st.escrow_cargo_id[live] >= self.last_id]
        self.last_id = int(st.escrow_next_cargo_id)
        others = new[~np.isin(st.escrow_dest_region[new], list(bases))]
        goods, buyers = st.escrow_good_id[others].astype(int), (st.escrow_buyer_entity_id[others] & 0xFFFFFFFF).astype(int)
        sellers, q = (st.escrow_seller_entity_id[others] & 0xFFFFFFFF).astype(int), st.escrow_qty[others]
        np.add.at(self.bought, (buyers, goods), q)
        np.add.at(self.sold, (sellers, goods), q)
        np.add.at(self.cargos, buyers, 1)
        np.add.at(self.sent, (st.escrow_dest_region[others].astype(int), goods), q)
        self.price += st.market_current_price[:, :60].mean(axis=0)
        self.weeks += 1
        self.slots_max = max(self.slots_max, len(live))
        self.full += len(live) >= st.escrow_status.shape[0]
        if self.weeks % 26 == 0:  # an existing base that leaves its country, or keeps less than half of its people
            for r, (owner, people) in self.began.items():
                own = self.fate.setdefault(st.region_idx_to_code[r], {})
                if int(st.region_owner_country_id[r]) != owner:
                    own.setdefault("other_owner_since", int(st.current_week))
                if people > 0 and int(st.pop_size[st.pop_region_id == r].sum()) < 0.5 * people:
                    own.setdefault("half_empty_since", int(st.current_week))
        strat = (st.bldg_in_good_ids >= STOCKPILE_OFFSET) & (st.bldg_submitted_in_qty > 1e-6) & (st.bldg_alloc_in_qty < 0.999 * st.bldg_submitted_in_qty)
        for b in np.flatnonzero(strat.any(axis=1)):
            r = int(st.bldg_region_id[b])
            if r in self.old:
                self.short[st.region_idx_to_code[r]] += 1

    def table(self, st) -> dict:
        names = [st.country_idx_to_code[c] for c in range(int(st.country_id.shape[0]))]
        ice = next(g for g, n in SHORT.items() if n == "water_ice")

        def per(x) -> dict:
            return {n: round(float(x[c])) for c, n in enumerate(names)}

        return {"treasury": per(st.country_treasury), "cargos": per(self.cargos), "ice_bought": per(self.bought[:, ice]), "ice_sold": per(self.sold[:, ice]),
                "all_bought": per(self.bought.sum(axis=1)), "all_sold": per(self.sold.sum(axis=1)), "ice_price": round(float(self.price[ice] / max(1, self.weeks)), 3),
                "old_bases_supplied": {st.region_idx_to_code[r]: round(float(self.sent[r, STOCKPILE_OFFSET:].sum())) for r in self.old},
                "old_bases_took_in": {st.region_idx_to_code[r]: round(self.took[r]) for r in self.old},
                "old_bases_short_facility_weeks": dict(self.short), "people": int(st.pop_size.sum()),
                "old_bases_lost": {k: v for k, v in self.fate.items() if v},
                "people_old_bases": {st.region_idx_to_code[r]: int(st.pop_size[st.pop_region_id == r].sum()) for r in self.old}}


class Book:
    def __init__(self, core, body: str, receipts: Receipts) -> None:
        self.receipts, self.errs = receipts, []
        self.body, self.cargo, self.rows, self.why, self.world = body, {}, [], {}, World(core.state)
        self.ask, self.refused, self.waits, self.short, self.short_first, self.fed = Counter(), [], [], Counter(), {}, Counter()

    def before(self, st) -> None:
        self.r = flow._site(st, self.body)

    def after(self, core) -> None:
        st, week = core.state, int(core.state.current_week) - 1
        r = flow._site(st, self.body)
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        self.world.after(st, frozenset({r}), self.receipts.week)
        for e in core.last_week_events:
            if e["type"] == "M5B_PRESTOCK":
                self.why.setdefault(e["good"][6:], Counter())[e["why"] or "asked"] += 1
            if e.get("body_id") == self.body and e["type"] == "M5B_VOYAGE_WAITING" and e.get("reason") in ("SUPPORT", "COVERAGE"):
                self.waits.append((week, e["reason"], int(e["n"])))
        for cmd, code in core.last_command_rejections:
            if isinstance(cmd, FrontierCommand):
                self.refused.append((week, cmd.action, int(cmd.count or 0), code))
        if r < 0:
            return
        mine = live[st.escrow_dest_region[live] == r]
        fresh = [int(i) for i in mine if int(st.escrow_cargo_id[i]) not in self.cargo]
        if fresh:
            at = {x.slot: x for x in T.landings(st, week + 1) if x.dest == r}
            for i in fresh:
                self.cargo[int(st.escrow_cargo_id[i])] = {
                    "id": int(st.escrow_cargo_id[i]), "good": SHORT[int(st.escrow_good_id[i])], "sent": week,
                    "from": st.region_idx_to_code[int(st.escrow_origin_region[i])], "qty": round(float(st.escrow_qty[i]), 6),
                    "paid": round(float(st.escrow_amount_money[i]), 2), "leg_eta": int(st.escrow_eta_week[i]), "expected": at[i].week, "latest": at[i].latest,
                    "slot": i, "status": FLYING, "ended": None, "landed": None, "accepted": 0.0, "overflow": 0.0, "lost": False, "refund": 0.0}
        for e in self.receipts.week:
            if e.dest != r:
                continue
            x = self.cargo.get(e.id)
            if x is None or x["status"] != FLYING or x["slot"] != e.slot:
                self.errs.append(f"W{week} cargo {e.id} ended without having been seen leaving, or twice")
                continue
            x.update(status=e.status, ended=week, landed=week if e.status == DELIVERED else None, accepted=round(e.accepted, 6),
                     overflow=round(e.overflow, 6), lost=e.status == LOST, refund=round(e.refund, 2))
        flying = {int(c) for c in st.escrow_cargo_id[mine]}
        if flying != {k for k, x in self.cargo.items() if x["status"] == FLYING}:
            self.errs.append(f"W{week} the records of cargo in flight differ from the table")
        fs = S._site_buildings(st, r)
        people = S.residents(st, r)
        for b in fs:  # each facility from the week it stands, whether or not the others are finished
            if int(st.bldg_level[b]) <= 0:
                continue
            name = st.bldg_idx_to_key[b].split(".")[1]
            for k in range(4):
                g = int(st.bldg_in_good_ids[b, k])
                if g in SHORT and float(st.bldg_submitted_in_qty[b, k]) > 0.0:
                    if float(st.bldg_alloc_in_qty[b, k]) <= 0.0:
                        self.miss(f"{name}:{SHORT[g]}", week, people)
                    else:
                        self.fed[f"{name}:{SHORT[g]}"] += 1
            if int(st.bldg_is_bankrupt[b]):
                self.miss(f"{name}:bankrupt", week, people)
        if people > 0:
            for name, lg in (("oxygen", LOCAL_OXYGEN), ("water", LOCAL_WATER)):
                if float(st.region_local_goods[r, lg, 3]) > 0.0:
                    self.miss(f"people:{name}", week, people)
        used = [x for x in self.cargo.values() if x["status"] == FLYING]
        if week % 26 == 0:
            self.rows.append([week, [round(float(x), 1) for x in st.region_stockpile[r, [g - STOCKPILE_OFFSET for g in SHORT]]],
                              round(float(st.country_treasury[int(core.player_country_id)]), 1), round(sum(x["paid"] for x in used), 1),
                              len(used), len(live), people, F.people_in_transit(st)])

    def miss(self, what: str, week: int, people: int) -> None:
        runs = self.short_first.setdefault(what, [])
        self.short[what] += 1
        if runs and runs[-1][1] == week - 1:
            runs[-1][1] = week
        else:
            runs.append([week, week, people])

    def questions(self, core) -> None:
        """At the start of a week in which the base is built and nobody was ever sent: both rules, asked for the whole crew."""
        st = core.state
        r = flow._site(st, self.body)
        if r < 0 or not all(int(st.bldg_level[b]) > 0 for b in S._site_buildings(st, r)):
            return
        home = S._owner_earth_regions(st, int(core.player_country_id))
        with F.site_view(st, self.body):
            if not home or S._voyages(st):
                return
            old = not S.support_failures(S.support_gates(st, flow.CREW_SIZE))
            c = T.coverage(st, flow.CREW_SIZE, home[0])
        self.ask["both" if old and c.ok else "only 26w" if old else "only coverage" if c.ok else "neither"] += 1
        for x in c.items:
            if x.first_short >= 0:
                self.ask[f"short:{x.key}:{x.basis}"] += 1
        if not c.items:
            self.ask["no trip"] += 1


def run(body: str, owner: str, seed: int, mode: str, weeks: int, design: bool = False, factor: float = 1.0, stay: int = 60,
        part: float = T.PART_SHARE, slots: float = T.FREE_SLOT_SHARE, ai: bool = False) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"m5b_cmp_{body}_"))
    trial = "off" if mode == "control" else {"mode": mode, "part_share": part, "free_slot_share": slots}
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=seed, m5b_frontier=str(policy_file(design, factor, tmp)), m5b_supply_trial=trial)
    st = core.state
    core.set_player_country(int(st.country_code_to_idx[owner]))
    start, player, watch = plain_hash(core), Player(body, stay, design), flow.Watch(core, body)
    book = Book(core, body, watch.receipts)
    ms, saved, mid = [], None, None
    while int(st.current_week) < weeks and not flow.finished(st, body):
        week = int(st.current_week)
        if week % 4 == 0:
            book.questions(core)
        if saved is None and book.cargo and week > min(x["sent"] for x in book.cargo.values()) + 20:
            saved = (save_simulation(core, tmp / "x.sav"), week)
        if saved and week == saved[1] + REPLAY:
            mid = core.get_state_hash()
        core.enqueue_commands((others(core) if ai else []) + player.orders(core))
        watch.before(st)
        book.before(st)
        t0 = time.perf_counter()
        core.step_week()
        ms.append((time.perf_counter() - t0) * 1e3 - watch.receipts.ms)
        watch.after(core, True)
        book.after(core)
    reopened = same_cargo = None
    if saved and mid:
        c = load_simulation(saved[0], experiment=context_of(core))
        again = Receipts(c.state)
        with again:
            while int(c.state.current_week) < saved[1] + REPLAY:
                c.enqueue_commands((others(c) if ai else []) + player.orders(c))
                c.step_week()
        reopened = c.get_state_hash() == mid
        same_cargo = not again.errors and again.ended == {
            k: x for k, x in watch.receipts.ended.items() if saved[1] <= x.week < saved[1] + REPLAY}
    cargo = list(book.cargo.values())
    landed = [x for x in cargo if x["landed"] is not None]
    d = st.m5b_frontier["sites"].get(body, {"voyages": [], "totals": {}})
    errs = [e for e in watch.errs + book.errs if "시설 파산" not in e and "M5B_COVERAGE" not in e
            and not (ai and "기존 지역의 소유·탐사 표시가 바뀜" in e)]  # the other countries' own missions explore and claim
    return {
        "body": body, "owner": owner, "seed": seed, "mode": mode, "design": design, "weeks_factor": factor, "part_share": part, "free_slot_share": slots, "stay": stay, "ai": ai,
        "start_hash": start, "hash": core.get_state_hash(), "plain_hash": plain_hash(core), "until": int(st.current_week), "trip": F.leg_of(st, body)["transit_weeks"],
        "marks": watch.seen, "people": {"moved": dict(d["totals"]), "least_full": watch.least_full, "worst_air": round(watch.max_dry, 4), "deaths": round(watch.died, 2)},
        "asked_crew": dict(book.ask), "refused": Counter(f"{a}:{c}" for _w, a, _n, c in book.refused), "refused_first": book.refused[:3], "waits": book.waits[:20],
        "missing": {k: {"weeks": n, "runs": len(book.short_first[k]), "first": book.short_first[k][:6]} for k, n in book.short.items()},
        "fed_weeks": dict(book.fed), "prestock": {k: dict(v) for k, v in book.why.items()},
        "cargo": {"n": len(cargo), "landed": len(landed), "positive": sum(x["accepted"] > 0.0 for x in landed),
                  "landed_full_store": sum(x["accepted"] <= 0.0 for x in landed), "flying": sum(x["status"] == FLYING for x in cargo),
                  "nominal": round(sum(x["qty"] for x in cargo), 3), "accepted": round(sum(x["accepted"] for x in landed), 3),
                  "lost_qty": round(sum(x["qty"] for x in cargo if x["lost"]), 3), "refund": round(sum(x["refund"] for x in cargo), 2),
                  "flying_qty": round(sum(x["qty"] for x in cargo if x["status"] == FLYING), 3), "lost": sum(x["lost"] for x in cargo), "paid": round(sum(x["paid"] for x in cargo), 2),
                  "qty": {n: round(sum(x["qty"] for x in cargo if x["good"] == n), 1) for n in sorted({x["good"] for x in cargo})},
                  "overflow": round(sum(x["overflow"] for x in landed), 3), "smallest": min((x["qty"] for x in cargo), default=0),
                  "late": sum(x["landed"] != x["expected"] for x in landed), "worst_late": max((abs(x["landed"] - x["expected"]) for x in landed), default=0),
                  "later_than_a_missed_window": sum(x["landed"] > x["latest"] for x in landed)},
        "slots_max": book.world.slots_max, "weeks_table_full": book.world.full,
        "world": book.world.table(st),
        "ms_median": round(float(np.median(ms)), 3), "ms_p95": round(float(np.percentile(ms, 95)), 3), "reopened": reopened, "reopened_same_cargo": same_cargo,
        "all_cargo": totals(watch.receipts.ended.values()), "errors": errs[:10], "n_errors": len(errs), "cargo_list": cargo, "timeline": book.rows}


def together(owner: str, seed: int, mode: str, weeks: int, design: bool, factor: float, stay: int, part: float, slots: float,
             ai: bool = False, late: int = 0, save_at: int = 0) -> dict:
    """Every world of the catalog at once, by one country, in one game: the shared cargo table, legs, stores and treasury.
    ``save_at``: a save of that week is reopened and played to the end as well: same hash, same cargo ended, each once.
    ``late``: every first crew is ordered that many weeks later, to see how much of a difference is only a shifted date."""
    tmp = Path(tempfile.mkdtemp(prefix="m5b_all_"))
    trial = "off" if mode == "control" else {"mode": mode, "part_share": part, "free_slot_share": slots}
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=seed, m5b_frontier=str(policy_file(design, factor, tmp)), m5b_supply_trial=trial)
    st, bodies = core.state, list(F.worlds())
    core.set_player_country(int(st.country_code_to_idx[owner]))
    players, world = {b: Player(b, stay, design, late) for b in bodies}, World(st)
    out = {b: {"founded": None, "built": None, "crew_landed": None, "missing": Counter(), "air_weeks": 0, "refused": 0} for b in bodies}
    ice = next(g for g, n in SHORT.items() if n == "water_ice")
    why, errs, ms, rows, seen, paid, denied = {}, [], [], [], set(), 0.0, Counter()
    log, saved = Receipts(st), None
    while int(st.current_week) < weeks:
        week = int(st.current_week)
        if save_at and week == save_at:
            saved = save_simulation(core, tmp / "all.sav"), {b: p.wished for b, p in players.items()}
        core.enqueue_commands((others(core) if ai else []) + [c for p in players.values() for c in p.orders(core)])
        money = float(st.total_system_money())
        t0 = time.perf_counter()
        with log:
            core.step_week()
        ms.append((time.perf_counter() - t0) * 1e3 - log.ms)
        errs, log.errors = errs + log.errors, []
        dm = float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned)
        if abs(dm) > 1e-9 * abs(money) + 1e-2:
            errs.append(f"W{week} money {dm}")
        if bool(np.any(st.edge_capacity_used > st.edge_capacity_max + 0.5)):
            errs.append(f"W{week} leg over capacity")
        if week % 26 == 0:
            errs += [f"W{week} {e}" for e in F.errors(st)]
        for cmd, code in core.last_command_rejections:
            if isinstance(cmd, FrontierCommand) and cmd.action == "dispatch":
                denied[code] += 1
                out[cmd.body_id]["refused"] += 1
        for e in core.last_week_events:
            if e["type"] == "M5B_PRESTOCK":
                why.setdefault(e["good"][6:], Counter())[e["why"] or "asked"] += 1
        at = {b: F.site_region(st, b) for b in F.site_bodies(st)}
        world.after(st, frozenset(at.values()), log.week)
        live = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & np.isin(st.escrow_dest_region, list(at.values())))
        for i in live:
            if int(st.escrow_cargo_id[i]) not in seen:
                seen.add(int(st.escrow_cargo_id[i]))
                paid += float(st.escrow_amount_money[i])
        for b, r in at.items():
            o = out[b]
            o["founded"] = week if o["founded"] is None else o["founded"]
            fs = np.flatnonzero(st.bldg_region_id == r)
            if o["built"] is None and bool(np.all(st.bldg_level[fs] > 0)):
                o["built"] = week
            dry = (st.bldg_level[fs] > 0)[:, None] & (st.bldg_in_good_ids[fs] >= STOCKPILE_OFFSET) & (st.bldg_submitted_in_qty[fs] > 0.0) & (st.bldg_alloc_in_qty[fs] <= 0.0)
            for k, c in zip(*np.nonzero(dry)):
                o["missing"][SHORT[int(st.bldg_in_good_ids[fs[k], c])]] += 1
            o["air_weeks"] += int(any(float(st.bldg_alloc_in_qty[b][st.bldg_in_good_ids[b] == ice].sum()) > 0.0 for b in fs))
            o["missing"]["bankrupt"] += int(np.any(st.bldg_is_bankrupt[fs]))
            if o["crew_landed"] is None and bool(np.any((st.pop_region_id == r) & (st.pop_size > 0))):
                o["crew_landed"] = week
        if week % 52 == 0:
            rows.append([week, len(at), sum(o["built"] is not None for o in out.values()), len(live), int(np.count_nonzero(st.escrow_status == ESCROW_IN_TRANSIT)),
                         round(float(st.country_treasury[int(core.player_country_id)]))])
    reopened = same_cargo = None
    mine = [x for x in log.ended.values() if x.id in seen]
    if saved:
        c = load_simulation(saved[0], experiment=context_of(core))
        for b, p in players.items():
            p.wished = saved[1][b]
        again = Receipts(c.state)
        with again:
            while int(c.state.current_week) < weeks:
                c.enqueue_commands((others(c) if ai else []) + [o for p in players.values() for o in p.orders(c)])
                c.step_week()
        reopened = c.get_state_hash() == core.get_state_hash()
        same_cargo = not again.errors and again.ended == {k: x for k, x in log.ended.items() if x.week >= save_at}
    for o in out.values():
        o["missing"] = {k: v for k, v in o["missing"].items() if v}
    return {"all": True, "owner": owner, "seed": seed, "mode": mode, "design": design, "weeks_factor": factor, "part_share": part, "free_slot_share": slots, "ai": ai, "late": late, "until": int(st.current_week),
            "founded": sum(o["founded"] is not None for o in out.values()), "built": sum(o["built"] is not None for o in out.values()),
            "crewed": sum(o["crew_landed"] is not None for o in out.values()), "air_weeks": sum(o["air_weeks"] for o in out.values()), "missing_weeks": sum(sum(v for k, v in o["missing"].items() if k != "bankrupt") for o in out.values()),
            "bases": out, "cargos_to_bases": len(seen), "paid": round(paid), "prestock": {k: dict(v) for k, v in why.items()}, "denied": dict(denied),
            "slots_max": world.slots_max, "weeks_table_full": world.full, "world": world.table(st), "ms_median": round(float(np.median(ms)), 3),
            "ms_p95": round(float(np.percentile(ms, 95)), 3), "hash": core.get_state_hash(), "errors": errs[:10], "n_errors": len(errs), "reopened": reopened, "reopened_same_cargo": same_cargo,
            "save_at": save_at, "base_cargo": totals(mine), "all_cargo": totals(log.ended.values()), "timeline": rows}


def line(x: dict) -> str:
    if x.get("all"):
        return " ".join(f"{k}={x[k]}" for k in ("mode", "until", "founded", "built", "crewed", "missing_weeks", "air_weeks", "cargos_to_bases", "paid", "slots_max", "weeks_table_full",
                                                "ms_median", "ms_p95", "reopened", "reopened_same_cargo", "base_cargo", "denied", "prestock", "n_errors", "errors"))
    c, m = x["cargo"], x["marks"]
    return (f"{x['mode']:<8}W{x['until']} marks {({k: m[k] for k in ('founded', 'first_delivery', 'built', 'crew_landed', 'crew_home') if k in m})} cargo {c['n']} (landed {c['landed']}, taken in {c['positive']}, flying {c['flying']}, lost {c['lost']}, "
            f"paid {c['paid']:.0f}, overflow {c['overflow']}, not as expected {c['late']}, smallest {c['smallest']}) missing {({k: (v['weeks'], v['first'][:3]) for k, v in x['missing'].items()})} "
            f"fed {x['fed_weeks']} asked {x['asked_crew']} refused {dict(x['refused'])} waits {x['waits'][:3]} people {x['people']} slots {x['slots_max']} ms {x['ms_median']}/{x['ms_p95']} reopened {x['reopened']}/{x['reopened_same_cargo']} errors {x['n_errors']} {x['errors'][:2]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("body", help="a body id, or 'all' for every world at once in one game")
    ap.add_argument("--owner", default="")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--weeks", type=int, default=6000)
    ap.add_argument("--stay", type=int, default=60)
    ap.add_argument("--design", action="store_true", help="unmanned worlds stay unmanned, Apophis' gravity stays unanswered")
    ap.add_argument("--weeks-factor", type=float, default=1.0)
    ap.add_argument("--part", type=float, default=T.PART_SHARE)
    ap.add_argument("--slots", type=float, default=T.FREE_SLOT_SHARE)
    ap.add_argument("--ai", action="store_true", help="the other countries are led by the game's AI")
    ap.add_argument("--late", type=int, default=0, help="'all' only: first crews this many weeks later (how sensitive is the result?)")
    ap.add_argument("--save-at", type=int, default=0, help="'all' only: save in that week, reopen and play to the end")
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    a.owner = a.owner or ("USA" if a.body == "all" else flow.owner_for(a.body))
    args = [(a.body, a.owner, a.seed, m, a.weeks, a.design, a.weeks_factor, a.stay, a.part, a.slots, a.ai) for m in a.modes.split(",")]
    play = run
    if a.body == "all":
        play, args = together, [(a.owner, a.seed, m, a.weeks, a.design, a.weeks_factor, a.stay, a.part, a.slots, a.ai, a.late, a.save_at) for m in a.modes.split(",")]
    if a.jobs > 1:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(a.jobs) as ex:
            rows = list(ex.map(play, *zip(*args)))
    else:
        rows = [play(*x) for x in args]
    print(f"{a.body} {args[0][0] if a.body == "all" else args[0][1]} seed {a.seed} design {a.design} factor {a.weeks_factor} part {a.part} stay {a.stay}; same start in all modes: {len({x.get('start_hash') for x in rows}) == 1}")
    for x in rows:
        print(line(x))
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return 0 if all(x["n_errors"] == 0 and x["reopened"] is not False and x["reopened_same_cargo"] is not False for x in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
