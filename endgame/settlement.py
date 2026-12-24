"""ETS-M5C-ENDGAME-2100-A: the 2100 settlement itself, recorded once (candidate, default OFF).

Approved by the user on 2026-12-24 (score "A"; canon: master design v4.4 §8.5.7). A game that runs with it carries one
``EndgameLedger`` beside its state (``SimulationCore.endgame``; None = OFF). The ledger is not part of SimState: it is not in
the state hash, no rule of the game reads it and it never changes the state, so the game with it is the same game.

What it does:
1. during 2100, after each weekly tick, it writes down every country's GDP of that week (the HUD's GDP, ``raw_metrics``);
2. when the tick of 2100 W52 is done it settles, once: prestige, the mean of the 52 recorded weeks, the self-sufficient
   space population and the milestones of that moment, their 0..1000 points, exact totals and shared ranks (``score_a``);
3. from then on ``observe`` returns the same ledger: nothing is added, computed again or replaced. Play goes on without end.

Unknown is never turned into 0. If a week was not recorded, a number is missing or not finite, or a crewed base has no
stored self-sufficiency, the settlement is stored as HOLD with its reasons, without totals, ranks or a winner. The only
0 that is filled in is the GDP of the weeks before a country existed, and only when the record proves it: the week was
recorded, the country was not in it and its permanent UID had not been issued yet.

Who takes part: every country that governs at least one region at the end of 2100, subjects included, each with its own
values only. A country without any region is listed as excluded.

The SOL early victory is not judged: the game has no legal formation, membership/authority or Earth-to-outer-zone rule to
check, so the settlement stores it as HOLD with what is missing.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import astuple, dataclass, replace
from fractions import Fraction

import numpy as np

from endgame.calendar import SETTLEMENT_YEAR, WEEKS_PER_YEAR, first_week_of_year
from endgame.raw_metrics import MILESTONE_IDS, collect_raw_metrics, gdp_by_country
from endgame.score import COMPONENTS
from endgame.score_a import RULE_ID, exact_total, milestone_points, relative_to_largest, shared_ranks

CONFIRMED, HOLD = "CONFIRMED", "HOLD"

# Reasons of a HOLD (code -> meaning; the player's texts are in endgame.settlement_text).
REASONS = (
    "weeks_missing",  # not all 52 weeks of 2100 were recorded
    "year_passed",  # the record was switched on after 2100: nothing of 2100 is known
    "gdp_unknown",  # a country's GDP of a recorded week is missing or not a finite number
    "creation_unproven",  # a country appeared during 2100 without proof that it did not exist before
    "prestige_unknown",
    "self_sufficiency_unknown",  # a crewed base without a stored (or a valid) self-sufficiency
    "population_duplicate",  # two population rows share a permanent UID
    "no_country",
)

# What would have to exist before a SOL victory could be judged. Facts of this game version, not a rule.
SOL_MISSING = ("legal_formation", "membership_and_authority", "earth_to_outer_zones", "victory_condition")


class EndgameRecordError(ValueError):
    """A stored settlement record that is damaged or does not belong to the game beside it."""


@dataclass(frozen=True, slots=True)
class CountrySeries:
    """One country's GDP, one value per recorded week from ``start`` on (index into ``EndgameLedger.weeks``)."""

    uid: int
    start: int
    proven_new: bool  # start > 0 and the UID was issued after the week before
    gdp: tuple[float | None, ...]  # None = no finite value for that week


@dataclass(frozen=True, slots=True)
class SpaceSite:
    region_uid: int
    code: str
    name: str
    pop: int
    self_sufficiency: float | None  # the stored value of the independence model, 0..100; None = never evaluated


@dataclass(frozen=True, slots=True)
class CountryResult:
    uid: int
    tag: str
    name: str
    subject_type: int
    subject_of_uid: int  # -1 = not a subject
    # evidence
    prestige: float | None
    gdp_weeks: tuple[float | None, ...]  # the 52 weeks; () when the year was not recorded
    gdp_weeks_before_creation: int  # leading weeks whose 0 is the proven absence of the country
    sites: tuple[SpaceSite, ...]
    milestones: tuple[str, ...]  # unique catalogue ids of the country's own record
    records_not_counted: tuple[str, ...]  # "kind:id" of records that are not an own, unique, known achievement
    # result; None while unknown
    points: tuple[float | None, ...]  # COMPONENTS order, 0..1000
    total: float | None
    total_exact: tuple[str, str] | None  # numerator, denominator
    rank: int | None


@dataclass(frozen=True, slots=True)
class Settlement:
    rule_id: str
    status: str  # CONFIRMED | HOLD
    week: int  # absolute game week at which it was made (2101 W01 = right after the tick of 2100 W52)
    reasons: tuple[tuple[str, int, str], ...]  # (code, country uid or -1, detail)
    rows: tuple[CountryResult, ...]  # ascending uid
    excluded: tuple[tuple[int, str, str], ...]  # (uid, tag, name) of countries without a region
    unattributed: tuple[tuple[int, str, int], ...]  # (region uid, code, pop) of crewed non-Earth places without a country
    sol_status: str  # always HOLD
    sol_missing: tuple[str, ...]

    @property
    def winners(self) -> tuple[CountryResult, ...]:
        return tuple(r for r in self.rows if r.rank == 1)


@dataclass(frozen=True, slots=True)
class EndgameLedger:
    start_year: int
    attached_week: int  # game week at which this record was switched on
    next_country_uid: int  # as of the last recorded week
    weeks: tuple[int, ...] = ()  # recorded weeks of 2100 (absolute, ascending)
    series: tuple[CountrySeries, ...] = ()  # ascending uid
    settlement: Settlement | None = None

    @property
    def first_week(self) -> int:
        return first_week_of_year(self.start_year, SETTLEMENT_YEAR)

    @property
    def digest(self) -> str:
        return digest(self)


def attach(st) -> EndgameLedger | None:
    """Switch the record on for a game that has none. A game already past 2100 gets its HOLD at once: its 2100 is unknown."""
    if int(st.start_year) > SETTLEMENT_YEAR:
        return None
    led = EndgameLedger(int(st.start_year), int(st.current_week), int(st.next_country_uid))
    if int(st.current_week) >= led.first_week + WEEKS_PER_YEAR:
        led = replace(led, settlement=_settle(led, st))
    return pair_with(led, st)


def observe(led: EndgameLedger, st) -> EndgameLedger:
    """Called by the engine after every weekly tick. Reads the state and changes none of its values (see ``pair_with``)."""
    new = _observe(led, st)
    if new is not led:
        # the longer record belongs to this game only if the shorter one did: a foreign record never becomes its own
        mine = is_pair(led, st)
        pair_with(new, st)
        if not mine:
            setattr(st, _PAIR, "")
    return new


# ---------------------------------------------------------------------------------- the game and its record are one pair
# SHA-256 of the record made from this very game, kept as a plain attribute of the state object. It is no SimState field:
# not hashed, not in any save, read by no rule. A deep copy of the state is the same game and carries it along.
_PAIR = "_endgame_record_sha256"


def pair_with(led: EndgameLedger, st) -> EndgameLedger:
    """Note on the running game which record is its own (made from it, or restored beside it and checked)."""
    setattr(st, _PAIR, digest(led))
    return led


def is_pair(led: EndgameLedger, st) -> bool:
    return getattr(st, _PAIR, None) == digest(led)


def evidence_error(led: EndgameLedger, st) -> str | None:
    """What of the record contradicts the game ``st``; None if nothing does. Only facts the state still holds are used:
    - always: the weeks recorded are exactly those from the switching-on to this week, and the settlement has its week;
    - from the first recorded week to the end of 2100: the last recorded GDP is the state's last week, country by country;
    - at the moment of the settlement: prestige, places, residents, self-sufficiency, milestones and participants;
    - in the sandbox after it: every settled country is still there and still has the milestones it was settled with.
    The sandbox's own numbers are never compared with, or written over, the settled ones."""
    now, first = int(st.current_week), led.first_week
    end = first + WEEKS_PER_YEAR
    if led.start_year != int(st.start_year):
        return "시작 연도가 게임과 다름"
    if not 0 <= led.attached_week <= now:
        return "기록을 켠 주가 게임의 주와 맞지 않음"
    if led.weeks != tuple(range(max(first, led.attached_week), min(now, end))):
        return "기록한 주가 게임의 주와 맞지 않음"
    if (led.settlement is None) != (now < end) or \
            (led.settlement is not None and led.settlement.week != max(end, led.attached_week)):
        return "결산 시점이 게임의 주와 맞지 않음"
    uids = [int(u) for u in st.country_uid.tolist()]
    if led.weeks and now <= end:
        gdp = {u: (float(g) if math.isfinite(g) else None) for u, g in zip(uids, gdp_by_country(st))}
        if led.next_country_uid != int(st.next_country_uid) or {s.uid: s.gdp[-1] for s in led.series} != gdp:
            return "마지막으로 기록한 주의 GDP가 게임과 다름"
    s = led.settlement
    if s is None:
        return None
    if now == end:
        if _facts(_settle(led, st)) != _facts(s):
            return "결산 근거가 게임과 다름"
        return None
    own = {u: set(map(str, st.country_milestones.get(tag, ()))) for u, tag in zip(uids, st.country_idx_to_code)}
    if any(r.uid not in own or not set(r.milestones) <= own[r.uid] for r in s.rows) or \
            any(x.uid not in own for x in led.series):
        return "결산한 국가나 마일스톤이 게임에 없음"
    return None


def _facts(s: Settlement) -> tuple:
    """The numbers a settlement took from the state (names and texts left out: a later version may word them anew)."""
    return ([(r.uid, r.prestige, [(p.region_uid, p.pop, p.self_sufficiency) for p in r.sites], r.milestones) for r in s.rows],
            [x[0] for x in s.excluded], [(x[0], x[2]) for x in s.unattributed])


def _observe(led: EndgameLedger, st) -> EndgameLedger:
    if led.settlement is not None:
        return led
    first, done = led.first_week, int(st.current_week) - 1  # ``done`` = the week whose tick has just ended
    if done < first:
        return led
    if done < first + WEEKS_PER_YEAR and (not led.weeks or done > led.weeks[-1]):
        led = _record(led, st, done)
    return replace(led, settlement=_settle(led, st)) if done >= first + WEEKS_PER_YEAR - 1 else led


def _record(led: EndgameLedger, st, week: int) -> EndgameLedger:
    n = len(led.weeks)
    gdp = {int(u): (float(g) if math.isfinite(g) else None) for u, g in zip(st.country_uid.tolist(), gdp_by_country(st))}
    known = {s.uid: s for s in led.series}
    out = []
    for uid in sorted(set(gdp) | set(known)):
        s = known.get(uid) or CountrySeries(uid, n, n > 0 and uid >= led.next_country_uid, ())
        out.append(replace(s, gdp=(*s.gdp, gdp.get(uid))))
    return replace(led, weeks=(*led.weeks, week), series=tuple(out), next_country_uid=int(st.next_country_uid))


def _settle(led: EndgameLedger, st) -> Settlement:
    first, now = led.first_week, int(st.current_week)
    if now != first + WEEKS_PER_YEAR:  # later than the end of 2100: today's values are not those of 2100
        return Settlement(RULE_ID, HOLD, now, (("year_passed", -1, ""),), (), (), (), HOLD, SOL_MISSING)
    raw = collect_raw_metrics(st)
    reasons: list[tuple[str, int, str]] = []
    if led.weeks != tuple(range(first, first + WEEKS_PER_YEAR)):
        reasons.append(("weeks_missing", -1, str(len(led.weeks))))
    pop_uids = st.pop_uid[st.pop_size > 0]
    if np.unique(pop_uids).shape[0] != pop_uids.shape[0]:
        reasons.append(("population_duplicate", -1, ""))

    governs = {int(c) for c in st.region_owner_country_id.tolist()}
    series = {s.uid: s for s in led.series}
    uid_of = {c.tag: c.uid for c in raw.countries}
    rows, excluded = [], []
    for c in sorted(raw.countries, key=lambda c: c.uid):
        if c.index not in governs:
            excluded.append((c.uid, c.tag, c.name))
            continue
        s = series.get(c.uid)
        lead = s.start if s is not None and s.proven_new else 0
        weeks = () if s is None else (*([0.0 if s.proven_new else None] * s.start), *s.gdp)
        sites = tuple(SpaceSite(int(st.region_uid[r.index]), r.code, _site_name(st, r.index), r.pop,
                                r.self_sufficiency_stored) for r in raw.space_regions if r.owner == c.tag)
        rows.append(CountryResult(
            c.uid, c.tag, c.name, c.subject_type, uid_of.get(c.subject_of, -1),
            c.prestige if math.isfinite(c.prestige) else None, weeks, lead, sites, c.milestones,
            _records_not_counted(st, c.tag, raw), (), None, None, None))
    unattributed = tuple((int(st.region_uid[r.index]), r.code, r.pop) for r in raw.space_regions
                         if r.owner is None and r.pop > 0)
    scored, status, reasons = evaluate(tuple(rows), tuple(reasons), {s.uid for s in led.series if s.start and not s.proven_new})
    return Settlement(RULE_ID, status, now, reasons, scored, tuple(excluded), unattributed, HOLD, SOL_MISSING)


def _site_name(st, r: int) -> str:
    from game.core.display_names import region_display_name

    return region_display_name(st, r)


def _records_not_counted(st, tag: str, raw) -> tuple[str, ...]:
    """Records that look like an achievement but are not counted: a repeated id, an id outside the 11, and a place in the
    reward list without the country's own achievement. Listed so the player can see them; none adds a point."""
    own = [str(m) for m in st.country_milestones.get(tag, ())]
    out = [f"repeated:{m}" for m in sorted(set(own)) if own.count(m) > 1]
    out += [f"unknown_id:{m}" for m in sorted(set(own) - set(MILESTONE_IDS))]
    out += [f"no_own_record:{m.milestone_id}" for m in raw.milestones if tag in m.recorded_order and tag not in m.achievers]
    return tuple(out)


def self_sufficient_population(sites: tuple[SpaceSite, ...]) -> Fraction | None:
    """Sum over the country's own non-Earth places of residents x stored self-sufficiency; None if a crewed one is unknown."""
    total = Fraction(0)
    for s in sites:
        if s.pop > 0:
            if s.self_sufficiency is None or not 0.0 <= s.self_sufficiency <= 100.0:
                return None
            total += s.pop * Fraction(s.self_sufficiency) / 100
    return total


def gdp_mean(weeks: tuple[float | None, ...]) -> Fraction | None:
    """The 52 weeks added up exactly, divided by 52; None unless all 52 are there."""
    if len(weeks) != WEEKS_PER_YEAR or any(g is None for g in weeks):
        return None
    return sum((Fraction(g) for g in weeks), Fraction(0)) / WEEKS_PER_YEAR


def evaluate(rows: tuple[CountryResult, ...], reasons: tuple, unproven: set[int] = frozenset()):
    """(rows with points, totals and ranks; status; all reasons) of the evidence in ``rows``. Points of a component are given
    only when it is known for every country (the largest value could be the unknown one); totals and ranks only when
    nothing at all is unknown."""
    reasons = list(reasons)
    whole = not any(code == "weeks_missing" for code, _u, _d in reasons)
    values: dict[str, list[Fraction | None]] = {
        "prestige": [None if r.prestige is None else Fraction(r.prestige) for r in rows],
        "gdp": [gdp_mean(r.gdp_weeks) if whole else None for r in rows],
        "space": [self_sufficient_population(r.sites) for r in rows],
    }
    for i, r in enumerate(rows):
        if values["prestige"][i] is None:
            reasons.append(("prestige_unknown", r.uid, ""))
        if whole and values["gdp"][i] is None:
            reasons.append(("creation_unproven" if r.uid in unproven else "gdp_unknown", r.uid, ""))
        if values["space"][i] is None:
            reasons.append(("self_sufficiency_unknown", r.uid, ""))
    if not rows:
        reasons.append(("no_country", -1, ""))
    if any(code == "population_duplicate" for code, _u, _d in reasons):
        values["space"] = [None] * len(rows)
    points = {k: relative_to_largest(v) if None not in v else [None] * len(rows) for k, v in values.items()}
    points["milestone"] = [milestone_points(len(r.milestones)) for r in rows]
    confirmed = not reasons
    totals = [exact_total({k: points[k][i] for k in COMPONENTS}) for i in range(len(rows))] if confirmed else None
    ranks = shared_ranks(totals) if confirmed else None
    out = tuple(replace(
        r, points=tuple(None if points[k][i] is None else float(points[k][i]) for k in COMPONENTS),
        total=float(totals[i]) if confirmed else None,
        total_exact=(str(totals[i].numerator), str(totals[i].denominator)) if confirmed else None,
        rank=ranks[i] if confirmed else None) for i, r in enumerate(rows))
    return out, CONFIRMED if confirmed else HOLD, tuple(reasons)


# ---------------------------------------------------------------------------------------------- the stored form
def to_payload(led: EndgameLedger) -> list:
    """Plain nested lists (msgpack-ready); field order is the dataclasses'."""
    return _plain(astuple(led))


def _plain(v):
    return [_plain(x) for x in v] if isinstance(v, (tuple, list)) else v


def digest(led: EndgameLedger) -> str:
    import msgpack

    return hashlib.sha256(msgpack.packb(to_payload(led), use_bin_type=True)).hexdigest()


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise EndgameRecordError(what)


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v) -> bool:
    return isinstance(v, float) and math.isfinite(v)


def _record_of(cls, v, what: str):
    _need(isinstance(v, (list, tuple)) and len(v) == len(cls.__dataclass_fields__), what)
    return cls(*[tuple(x) if isinstance(x, list) else x for x in v])


def from_payload(raw, st) -> EndgameLedger:
    """Read a stored record back and refuse anything that is damaged, was edited or does not fit the game ``st``. The stored
    result is kept as it is; it is only checked against its own evidence, never replaced by a new computation."""
    try:
        return _from_payload(raw, st)
    except EndgameRecordError:
        raise
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, ZeroDivisionError, OverflowError) as exc:
        raise EndgameRecordError(f"형식 오류 ({type(exc).__name__})") from exc


def _from_payload(raw, st) -> EndgameLedger:
    led = _record_of(EndgameLedger, raw, "기록 형식")
    _need(all(_int(x) for x in (led.start_year, led.attached_week, led.next_country_uid)), "기록 머리 값")
    _need(led.start_year == int(st.start_year) and led.start_year <= SETTLEMENT_YEAR, "시작 연도가 게임과 다름")
    now, first = int(st.current_week), led.first_week
    _need(0 <= led.attached_week <= now, "기록을 켠 주")
    _need(all(_int(w) and first <= w < first + WEEKS_PER_YEAR for w in led.weeks)
          and all(a < b for a, b in zip(led.weeks, led.weeks[1:])) and (not led.weeks or led.weeks[-1] < now), "기록한 주")
    series = tuple(_record_of(CountrySeries, s, "GDP 기록") for s in led.series)
    uids = [s.uid for s in series]
    _need(all(_int(u) and 0 < u < led.next_country_uid for u in uids) and uids == sorted(set(uids)), "GDP 기록의 국가")
    for s in series:
        _need(_int(s.start) and 0 <= s.start < len(led.weeks) and len(s.gdp) == len(led.weeks) - s.start
              and isinstance(s.proven_new, bool) and not (s.proven_new and s.start == 0)
              and all(g is None or _num(g) for g in s.gdp), "GDP 기록 값")
    _need(led.next_country_uid <= int(st.next_country_uid), "국가 번호가 게임과 다름")
    led = replace(led, series=series)
    if led.settlement is None:
        _need(now < first + WEEKS_PER_YEAR, "2100년이 끝났는데 결산이 없음")
        return led
    s = _record_of(Settlement, led.settlement, "결산 형식")
    rows = []
    for v in s.rows:
        r = _record_of(CountryResult, v, "결산 국가")
        rows.append(replace(r, sites=tuple(_record_of(SpaceSite, x, "거점") for x in r.sites)))
    s = replace(s, rows=tuple(rows), reasons=tuple(map(tuple, s.reasons)), excluded=tuple(map(tuple, s.excluded)),
                unattributed=tuple(map(tuple, s.unattributed)))
    _check_settlement(led, s, now)
    return replace(led, settlement=s)


def _check_settlement(led: EndgameLedger, s: Settlement, now: int) -> None:
    end = led.first_week + WEEKS_PER_YEAR
    _need(s.rule_id == RULE_ID, f"알 수 없는 결산 규칙 {s.rule_id!r}")
    _need(_int(s.week) and end <= s.week <= now and s.status in (CONFIRMED, HOLD), "결산 시점")
    _need(s.sol_status == HOLD and s.sol_missing == SOL_MISSING, "태양계 통합 연방 항목")
    _need(all(code in REASONS and _int(u) and isinstance(d, str) for code, u, d in s.reasons), "보류 사유")
    if s.week != end:
        _need(s.status == HOLD and s.reasons == (("year_passed", -1, ""),) and not s.rows, "2100년 뒤의 결산")
        return
    uids = [r.uid for r in s.rows]
    _need(uids == sorted(set(uids)), "결산 국가가 겹침")
    series = {x.uid: x for x in led.series}
    for r in s.rows:
        _need(all(_int(v) for v in (r.uid, r.subject_type, r.subject_of_uid, r.gdp_weeks_before_creation))
              and (r.prestige is None or _num(r.prestige)) and all(_int(p.region_uid) for p in r.sites)
              and all(p.self_sufficiency is None or _num(p.self_sufficiency) for p in r.sites), "결산 값의 종류")
        x = series.get(r.uid)
        want = () if x is None else (*([0.0 if x.proven_new else None] * x.start), *x.gdp)
        _need(r.gdp_weeks == want and r.gdp_weeks_before_creation == (x.start if x and x.proven_new else 0), "GDP 근거")
        _need(set(r.milestones) <= set(MILESTONE_IDS) and len(set(r.milestones)) == len(r.milestones), "마일스톤 근거")
        _need(all(_int(p.pop) and p.pop >= 0 for p in r.sites)
              and len({p.region_uid for p in r.sites}) == len(r.sites), "거점 근거")
    _need((led.weeks == tuple(range(led.first_week, end))) == all(c != "weeks_missing" for c, _u, _d in s.reasons), "주 수")
    first_reasons = tuple(x for x in s.reasons if x[0] in ("weeks_missing", "population_duplicate"))
    again = evaluate(s.rows, first_reasons, {x.uid for x in led.series if x.start and not x.proven_new})
    _need(again == (s.rows, s.status, s.reasons), "점수가 근거와 다름")
    # == alone would let True pass for rank 1 and 850 for 850.0: the kinds of the values must be the written ones too
    _need(_kinds([(r.points, r.total, r.rank) for r in s.rows]) == _kinds([(r.points, r.total, r.rank) for r in again[0]]),
          "결산 값의 종류")
    _need(all(type(g) in (float, type(None)) for r in s.rows for g in r.gdp_weeks), "결산 값의 종류")


def _kinds(v):
    return [_kinds(x) for x in v] if isinstance(v, (tuple, list)) else type(v)
