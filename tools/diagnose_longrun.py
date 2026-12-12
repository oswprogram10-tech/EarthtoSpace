"""Run independent read-only weekly diagnostics. Findings do not set release gates."""
import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from game.core.engine import SimulationCore
from game.core import constants as C
from game.core.semantic_hash import compute_semantic_hash
from game.ai import evaluate_all_ai_countries
from game.population import movement_ledger as moves, income_ledger
from game.population.income_ledger import rows_of_uids
from tools.bench_scale import _stats
from tools.reference_hashes import environment
from tools.longrun_rules import Monitor, Rules

ICE = C.GOOD_ID_BY_CODE["goods.water_ice"] - C.STOCKPILE_OFFSET
LOCAL = [C.LOCAL_OXYGEN, C.LOCAL_WATER, C.LOCAL_THERMAL, C.LOCAL_ELECTRICITY]
LOCAL_DETAIL = (
    ("oxygen", C.LOCAL_OXYGEN),
    ("water", C.LOCAL_WATER),
    ("thermal", C.LOCAL_THERMAL),
    ("electricity", C.LOCAL_ELECTRICITY),
    ("habitation", C.LOCAL_HABITATION),
    ("shielding", C.LOCAL_SHIELDING),
)


def populations(st):
    return np.bincount(st.pop_region_id, weights=st.pop_size, minlength=len(st.region_id))


def routes(st):
    return {(int(st.route_exporter_market[i]), int(st.route_importer_market[i]),
             C.GOOD_CODE_BY_ID[int(st.route_good_id[i])]) for i in np.flatnonzero(st.route_active)}


def weekly_flows(st):
    """Weekly regional migration only when both UID endpoints still resolve in current pop_uid."""
    ledger = moves.current(st)
    if ledger is None:
        return {}, None
    totals = ledger.totals()
    delta = np.zeros(len(st.region_id), dtype=np.int64)
    if totals.get("MIGRATION"):
        a = ledger.recorded()
        mask = a["kind"] == moves.MIGRATION
        now_uid = np.asarray(st.pop_uid, dtype=np.int64)
        for name, sign in (("src", -1), ("dst", 1)):
            uids = a[name + "_uid"][mask]
            if (uids < 0).any():
                return totals, None
            rows = rows_of_uids(now_uid, uids)
            if (rows < 0).any():
                return totals, None
            np.add.at(delta, st.pop_region_id[rows], sign*a["n"][mask])
    return totals, delta


class Observer:
    def __init__(self, st, monitor):
        self.m = monitor
        self.initial_money = self.money = float(st.total_system_money())
        self.old = {code: (int(n), float(st.region_stockpile[i, ICE]), 0)
                    for i, (code, n) in enumerate(zip(st.region_idx_to_code, populations(st)))}
        self.treasury = dict(zip(st.country_idx_to_code, map(float, st.country_treasury)))
        self.stock = st.region_stockpile.copy()
        self.codes = list(st.region_idx_to_code)
        self.declines = np.zeros_like(self.stock, dtype=np.int64)
        self.routes = routes(st)
        self.changed = {}
        self.energy = {}
        self.next_queue = int(st.construction_next_queue_id)

    def logistics(self, st):
        m, r = self.m, self.m.rules
        # A split/reorder breaks row continuity. Reset only the stock trend baseline.
        if self.codes != list(st.region_idx_to_code):
            self.codes = list(st.region_idx_to_code)
            self.stock = st.region_stockpile.copy()
            self.declines = np.zeros_like(self.stock, dtype=np.int64)
        self.declines = np.where(st.region_stockpile < self.stock, self.declines + 1, 0)
        for i, j in zip(*np.nonzero(self.declines >= r.trend)):
            if j == ICE and st.region_layer[i] != C.LAYER_EARTH:
                continue  # covered by the outpost ice rule
            good = C.GOOD_CODE_BY_ID[C.STOCKPILE_OFFSET + j]
            m.emit("logistics", ("region", self.codes[i]), "stock_decline:"+good,
                   int(self.declines[i, j]), 0, r.trend,
                   dict(previous=float(self.stock[i, j]), stock=float(st.region_stockpile[i, j])), "INFO")
        self.stock = st.region_stockpile.copy()
        current = routes(st)
        for key in sorted(self.routes ^ current):
            self.changed[key] = m.week
        for key, last in list(self.changed.items()):
            count = m.frequent(("route", key), int(last == m.week))
            if count >= r.repeat:
                m.emit("logistics", ("market_pair_good", str(key)), "route_toggles", count,
                       r.window, r.repeat, dict(active=key in current))
            if m.week-last >= r.window:
                del self.changed[key]
                m.history.pop(("route", key), None)
        self.routes = current
        for i in np.flatnonzero((st.escrow_status == C.ESCROW_IN_TRANSIT) &
                                (st.escrow_waiting_window == 0)):
            delay = int(st.current_week)-int(st.escrow_eta_week[i])
            if delay > r.overdue:
                m.emit("logistics", ("cargo", str(st.escrow_cargo_id[i])), "overdue",
                       delay, int(st.escrow_eta_week[i]), r.overdue, dict(hop=int(st.escrow_current_hop[i])))

    def sample(self, core, proposed, applied):
        st, m = core.state, self.m
        r = m.rules
        totals, migration = weekly_flows(st)
        pop = populations(st)
        births = np.bincount(st.pop_region_id, weights=st.pop_weekly_births, minlength=len(pop))
        deficits = st.region_local_goods[:, LOCAL, 3].max(axis=1)
        lethal_deficits = st.region_local_goods[:, [C.LOCAL_OXYGEN, C.LOCAL_WATER], 3].max(axis=1)
        outposts = {}
        for i, code in enumerate(st.region_idx_to_code):
            n, ice, deaths = int(pop[i]), float(st.region_stockpile[i, ICE]), int(st.region_weekly_deaths[i])
            old, prev_ice, prev_deaths = self.old.get(code, (n, ice, deaths))
            space = bool(st.region_layer[i] != C.LAYER_EARTH)
            no_atmo = not st.region_has_atmosphere[i]
            deficit = float(deficits[i]) if no_atmo else 0.
            lethal = float(lethal_deficits[i]) if no_atmo else 0.
            detail = ({name: float(st.region_local_goods[i, idx, 3]) for name, idx in LOCAL_DETAIL}
                      if no_atmo else None)
            flow = dict(births=int(births[i]), deaths=deaths,
                        migration=None if migration is None else int(migration[i]))
            m.region(code, old, n, space, flow, deficit, ice, prev_ice, prev_deaths,
                     lethal_shortage=lethal, local_deficits=detail)
            self.old[code] = n, ice, deaths
            if space:
                supply, demand = map(float, st.region_local_goods[i, C.LOCAL_ELECTRICITY, :2])
                previous = self.energy.get(code, (supply, demand))
                lag = m.consecutive(("power", code), demand > previous[1] and supply <= previous[0])
                if lag >= r.trend:
                    m.emit("logistics", ("region", code), "power_lag_weeks", lag, 0, r.trend,
                           dict(supply=supply, demand=demand))
                self.energy[code] = (supply, demand)
                outposts[code] = dict(population=n, ice=ice, deficit=deficit,
                                      local_deficits=detail, **flow)

        self.logistics(st)
        money = float(st.total_system_money())
        expected = float(self.money + st.tick_money_minted - st.tick_money_burned)
        tolerance = max(r.money_abs, r.money_rel*abs(expected))
        if abs(money-expected) > tolerance:
            m.emit("economy", ("world", "all"), "money_mismatch", money, expected, tolerance,
                   dict(previous=self.money, minted=float(st.tick_money_minted),
                        burned=float(st.tick_money_burned)), "CRITICAL")
        self.money = money
        checks = [("population", moves.check(st))]
        if st.pop_model_version == 2:
            checks.append(("economy", income_ledger.check(st)))
        for category, errors in checks:
            if errors:
                m.emit(category, ("world", "all"), "ledger_mismatch", len(errors), 0, 0,
                       dict(examples=list(map(str, errors[:3]))), "CRITICAL")

        grouped = defaultdict(lambda: [[], [], []])
        for j, commands in enumerate((proposed, applied)):
            for cmd in commands:
                grouped[cmd.country_id][j].append(cmd.to_log_key())
        for cmd, reason in core.last_command_rejections:
            grouped[cmd.country_id][2].append(cmd.to_log_key()+"|"+str(reason))
        owner = st.region_owner_country_id
        count = len(st.country_id)
        cash = np.bincount(owner[st.pop_region_id], weights=st.pop_cash, minlength=count)
        revenue = np.bincount(owner[st.bldg_region_id], weights=st.bldg_revenue, minlength=count)
        people = np.bincount(owner, weights=pop, minlength=count)
        funding = Counter()
        for order in st.construction_queue:
            if order["queue_id"] >= self.next_queue:
                funding[order["country_id"]] += float(order["funded_treasury"])
        self.next_queue = int(st.construction_next_queue_id)
        countries = {}
        for i, code in enumerate(st.country_idx_to_code):
            value = float(st.country_treasury[i])
            row = dict(treasury=value, new_build_deposits=funding[i], balance_avg=float(st.country_fiscal_balance_avg[i]),
                       population=int(people[i]), pop_cash=float(cash[i]), revenue=float(revenue[i]),
                       investment=float(st.country_investment_pool[i]))
            m.country(code, self.treasury.get(code, value), row)
            self.treasury[code] = value
            if m.context["ai_enabled"]:
                m.commands(code, *grouped[i])
                row["commands"] = dict(zip(("proposed", "applied", "rejected"), grouped[i]))
            countries[code] = row
        return dict(week=m.week, money=money, population=int(pop.sum()), movements=totals,
                    countries=countries, outposts=outposts)


def run(scenario, weeks, seed, ai, rules=Rules()):
    if type(weeks) is not int or weeks < 1 or type(seed) is not int or type(ai) is not bool:
        raise ValueError("positive integer weeks, integer seed and boolean ai required")
    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    m = Monitor(str(scenario), seed, ai, rules)
    observer = Observer(st, m)
    samples = []
    for week in range(1, weeks+1):
        proposed, ai_ms = [], 0.
        if ai:
            start = perf_counter()
            proposed = evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id))))
            ai_ms = (perf_counter()-start)*1000
            core.enqueue_commands(proposed)
        prior = len(core.executed_commands_history)
        start = perf_counter()
        core.step_week()
        end = perf_counter()
        tick_ms = (end-start)*1000
        m.begin(week)
        applied = [c for _, cmds in core.executed_commands_history[prior:] for c in cmds]
        sample = observer.sample(core, proposed, applied)
        scale = dict(regions=len(st.region_id), countries=len(st.country_id),
                     buildings=len(st.bldg_id), pops=len(st.pop_id))
        m.performance("tick_ms", tick_ms, scale)
        if ai:
            m.performance("ai_ms", ai_ms, scale)
        m.end()
        sample.update(scale=scale, tick_ms=tick_ms, ai_ms=ai_ms, observer_ms=(perf_counter()-end)*1000)
        samples.append(sample)
    log = [[w, [c.to_log_key() for c in cmds]] for w, cmds in core.executed_commands_history]
    hashes = dict(state=st.compute_state_hash(), semantic=compute_semantic_hash(st),
                  order=hashlib.sha256(json.dumps(log).encode()).hexdigest())
    measured = samples[rules.warmup:] or samples
    timing = {key: _stats([s[key] for s in measured]) for key in ("tick_ms", "ai_ms", "observer_ms")}
    summary = dict(weeks=weeks, event_count=len(m.events), severity=Counter(e["severity"] for e in m.events),
                   initial_money=observer.initial_money, final_money=observer.money,
                   final_population=samples[-1]["population"], timing=timing)
    return dict(**m.context, environment=environment(), rules=asdict(rules), provisional=True,
                summary=summary, hashes=hashes, events=m.events, weekly=samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--weeks", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--ai", choices=("on", "off"), required=True)
    parser.add_argument("--out-json", required=True, type=Path)
    parser.add_argument("--out-csv", type=Path)
    args = parser.parse_args()
    csv_path = args.out_csv or args.out_json.with_suffix(".csv")
    paths = [p.resolve() for p in (args.out_json, csv_path)]
    if len(set(paths)) != 2 or any(p.exists() for p in paths):
        parser.error("choose two distinct new output paths")
    result = run(args.scenario, args.weeks, args.seed, args.ai == "on")
    for p in paths:
        p.parent.mkdir(parents=True, exist_ok=True)
    with paths[0].open("x", encoding="utf-8") as f:
        json.dump(result, f, allow_nan=False, ensure_ascii=False)
    with paths[1].open("x", newline="", encoding="utf-8") as f:
        fields = "event_id scenario seed ai_enabled week last_week recovery_week category severity entity_type entity_code metric observed_value reference_value threshold suspected_cause confidence status".split()
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(result["events"])
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
