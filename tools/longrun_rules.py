"""State-free inputs, per-run trend memory. Thresholds are diagnostic, never release gates."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from math import isfinite
from statistics import median


SEVERITIES = ("CRITICAL", "WARNING", "INFO")


@dataclass(frozen=True)
class Rules:
    drop: float = .20  # verify_longrun tracks remaining population below 0.8
    trend: int = 8
    concentration: float = .85
    deficit: float = .05  # run_headless local goods deficit
    empty: float = 1e-6
    window: int = 13
    repeat: int = 4
    diversity_ratio: float = .5
    idle: int = 26
    warmup: int = 5
    spike: float = 4
    slowdown: float = 1.5
    overdue: int = 2
    money_abs: float = 1e-3  # verify_b2
    money_rel: float = 1e-9


class Monitor:
    def __init__(self, scenario, seed, ai_enabled, rules=Rules()):
        self.context = dict(scenario=scenario, seed=seed, ai_enabled=ai_enabled)
        self.rules = rules
        self.events = []
        self.active = {}
        self.streak = Counter()
        self.history = defaultdict(lambda: deque(maxlen=2 * rules.window))
        self.week = 0

    def begin(self, week):
        if type(week) is not int or week != self.week + 1:
            raise ValueError("expected consecutive weeks from 1")
        self.week = week

    def end(self):
        for key, event in list(self.active.items()):
            if event["last_week"] != self.week:
                event.update(status="RECOVERED", recovery_week=self.week)
                del self.active[key]

    def emit(self, category, entity, metric, value, ref, threshold, evidence,
             severity="WARNING", cause="UNKNOWN"):
        if severity not in SEVERITIES:  # BE03-N01: a cause passed positionally became a severity
            raise ValueError(f"unknown severity {severity!r}")
        key = (category, entity, metric)
        if key in self.active:
            self.active[key].update(last_week=self.week, latest_value=value)
            return
        event = dict(self.context, event_id=f"E{len(self.events)+1:06}", week=self.week,
                     last_week=self.week, category=category, severity=severity,
                     entity_type=entity[0], entity_code=entity[1], metric=metric,
                     observed_value=value, reference_value=ref, threshold=threshold,
                     evidence=evidence, suspected_cause=cause, confidence=None, status="ACTIVE")
        self.events.append(event)
        self.active[key] = event

    def consecutive(self, key, condition):
        self.streak[key] = self.streak[key] + 1 if condition else 0
        return self.streak[key]

    def frequent(self, key, hits):
        history = self.history[key]
        history.append((self.week, hits))
        return sum(n for w, n in history if w > self.week - self.rules.window)

    def region(self, code, old, new, space, flow, shortage, ice, previous_ice, prior_deaths,
               *, lethal_shortage=None, local_deficits=None):
        if any(type(x) not in (float, int) or not isfinite(x) or x < 0 for x in (old, new)):
            raise ValueError("population must be finite and nonnegative")
        lethal = shortage if lethal_shortage is None else lethal_shortage
        if any(type(x) not in (float, int) or not isfinite(x) or x < 0 for x in (shortage, lethal, ice, previous_ice)):
            raise ValueError("shortage and ice metrics must be finite and nonnegative")
        r = self.rules
        entity = ("region", code)
        deaths = flow["deaths"]
        migration = flow["migration"]
        evidence = dict(flow, deficit=shortage, space=space)
        if local_deficits is not None:
            evidence["local_deficits"] = dict(local_deficits)
        cause = ("NET_OUTFLOW"
                 if migration is not None and migration < 0 and deaths == 0 and new - old == migration
                 else "UNKNOWN")
        if old and new <= old * (1-r.drop):
            self.emit("population", entity, "weekly_drop", new, old, r.drop, evidence,
                      "INFO" if cause == "NET_OUTFLOW" else "WARNING", cause)
        if space and (old or ("occupied", code) in self.streak):
            self.streak["occupied", code] = 1
            if not new:
                self.emit("population", entity, "extinction", new, old, 0, evidence, "CRITICAL", cause)
        n = self.consecutive(("population", code), new < old)
        outflow_n = self.consecutive(("population_outflow", code), new < old and cause == "NET_OUTFLOW")
        if n >= r.trend:
            trend_cause = "NET_OUTFLOW" if outflow_n >= n else "UNKNOWN"
            self.emit("population", entity, "declining_weeks", n, old, r.trend, evidence, cause=trend_cause)
        if lethal > r.deficit and deaths > prior_deaths:
            self.emit("population", entity, "deaths_with_deficit", deaths, prior_deaths,
                      r.deficit, evidence, "CRITICAL")
        if not space:
            return
        n = self.consecutive(("ice", code), ice < previous_ice)
        if n >= r.trend:
            self.emit("logistics", entity, "ice_decline_weeks", n, previous_ice, r.trend,
                      dict(ice=ice), "INFO")
        low = new > 0 and shortage > r.deficit
        if new and ice <= r.empty:
            self.emit("logistics", entity, "ice_empty", ice, previous_ice, r.empty,
                      evidence, "WARNING" if low else "INFO")
        if low:
            self.emit("logistics", entity, "life_support_deficit", shortage, 0, r.deficit, evidence)
        starts = self.frequent(("risk", code), int(low and not self.streak["low", code]))
        self.streak["low", code] = int(low)
        if starts >= r.repeat:
            self.emit("logistics", entity, "shortage_episodes", starts, r.window, r.repeat, evidence)

    def country(self, code, old, row):
        r = self.rules
        entity = ("country", code)
        for key in ("treasury", "balance_avg", "population", "pop_cash", "revenue", "investment"):
            val = row[key]
            if type(val) not in (int, float) or not isfinite(val):
                raise ValueError(f"country {key} must be finite")
        if type(old) not in (int, float) or not isfinite(old):
            raise ValueError("country previous treasury must be finite")
        dep = row.get("new_build_deposits", 0)
        if type(dep) not in (int, float) or not isfinite(dep):
            raise ValueError("country new_build_deposits must be finite")
        cash = row["treasury"]
        spending = self.history["funding", code]
        spending.append((old, row.get("new_build_deposits", 0)))
        period = list(spending)[-r.window:]
        deposits = sum(v for _, v in period)
        base = period[0][0]
        if base > 0 and deposits >= base*r.drop and cash < base and row["balance_avg"] < 0:
            self.emit("economy", entity, "build_pressure", deposits, base, r.drop,
                      dict(window=len(period), **row))
        if cash <= 0:
            self.emit("economy", entity, "depleted", cash, old, 0, row, "CRITICAL")
        if old > 0 and cash <= old * (1-r.drop):
            self.emit("economy", entity, "treasury_drop", cash, old, r.drop, row)
        for name, flag in [("net_outflow", cash < old), ("operating_deficit", row["balance_avg"] < 0),
                           ("no_revenue", row["revenue"] == 0 and row["population"] > 0)]:
            n = self.consecutive((name, code), flag)
            if n >= r.trend:
                self.emit("economy", entity, name, n, 0, r.trend, row)
        total = sum(max(0, row[k]) for k in ("treasury", "pop_cash", "investment"))
        for k in ("pop_cash", "investment"):
            if total and row[k] / total >= r.concentration:
                self.emit("economy", entity, k+"_share", row[k]/total, total, r.concentration, row, "INFO")

    def commands(self, code, proposals, applied, rejected):
        r = self.rules
        entity = ("country", code)
        evidence = dict(proposed=proposals, applied=applied, rejected=rejected, window=r.window)
        idle = self.consecutive(("idle", code), not applied)
        if idle >= r.idle:
            self.emit("ai", entity, "idle_weeks", idle, 0, r.idle, evidence, cause="UNKNOWN")
        history = self.history["commands", code]
        history.append((applied, rejected))
        recent = list(history)[-r.window:]
        for idx, label in enumerate(("applied", "rejected")):
            counts = Counter(cmd for pair in recent for cmd in pair[idx])
            for cmd, count in counts.items():
                if count >= r.repeat:
                    self.emit("ai", entity, label+":"+cmd, count, r.window, r.repeat, evidence)
        if len(history) == 2*r.window:
            def diversity(period):
                return len({cmd.split(":")[0] for cmds, _ in period for cmd in cmds})
            before, now = diversity(list(history)[:r.window]), diversity(recent)
            if before >= r.repeat and now <= before * r.diversity_ratio:
                self.emit("ai", entity, "diversity", now, before, before*r.diversity_ratio, evidence)

    def performance(self, metric, ms, scale):
        if type(ms) not in (int, float) or not isfinite(ms) or ms < 0:
            raise ValueError("invalid duration")
        r = self.rules
        if self.week <= r.warmup:
            return
        h = self.history["time", metric]
        if len(h) >= r.window:
            typical = median(list(h)[-r.window:])
            if typical and ms > typical*r.spike:
                self.emit("performance", ("run", "all"), metric+"_spike", ms, typical, r.spike, scale)
        h.append(ms)
        if len(h) == 2*r.window:
            early, late = median(list(h)[:r.window]), median(list(h)[r.window:])
            if early and late > early*r.slowdown:
                self.emit("performance", ("run", "all"), metric+"_slowdown", late, early, r.slowdown, scale)
