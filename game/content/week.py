"""The week of the game: which step runs when (ETS-20-E01).

``STAGES`` is the whole week in one table, in the order it runs. The eight economy stages (``stage1`` ... ``stage8``) and the frame
around them are functions of ``game.core.engine``; everything else is here: rules that run every week and the optional settings
that hang a step before or after a stage while they are on. A step belongs to one owner (the part before the dot).

A step gets the running game (``core``) and ``Week``, the values that one step hands to a later one of the same week. It writes the
state directly, as these functions always did; what each step really changes is measured by ``tools/writer_ledger.py``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import numpy as np

from game.core import eras as _eras
from game.diplomacy import customs_union as _customs
from game.diplomacy import peace_civil as _peace
from game.diplomacy import treaties as _treaties
from game.economy import delivery_settlement as _delivery
from game.economy import farm_pilot as _farm
from game.economy import relief_pilot as _relief
from game.history import civil_journal as _journal
from game.history import resource_discovery as _resources
from game.kernel.week import WeekPlan, WeekStep
from game.politics.independence import update_independence_week
from game.politics.interest_groups import update_interest_groups_week
from game.politics.laws import advance_laws_week
from game.population import income_ledger as _income
from game.space import settlement as _settle
from game.space.leases import advance_leases_week
from game.space.missions import advance_missions_week
from game.space.tech import advance_research_week, advance_research_week_legacy, clear_invalid_active_research

if TYPE_CHECKING:
    from game.core.engine import SimulationCore

# (name the time is booked on, steps in order). A stage in which nothing ran has no entry in ``last_stage_ms``.
STAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("commands_capacity", (
        "frame.open", "frame.orders", "farm.owners_after_orders", "treaty.open", "peace.open", "customs.open",
        "relief.open", "delivery.open", "frame.capacity")),
    ("s1_escrow", ("flow.before_arrivals", "stage1.arrivals", "flow.after_arrivals", "customs.arrivals", "relief.arrivals")),
    ("s2_infrastructure", ("stage2.infrastructure", "flow.after_infrastructure")),
    ("s3_orders", ("stage3.orders", "relief.after_orders")),
    ("s4_market_trade", ("stage4.market", "treaty.record", "customs.record", "relief.after_market", "flow.after_market")),
    ("s5_production_capacity", (
        "delivery.before_production", "stage5.production", "delivery.after_production", "flow.after_production",
        "stage5.capacity")),
    ("s6_life_support_construction", (
        "stage6.life_support", "delivery.settle", "stage6.construction", "flow.after_life_support")),
    ("s7_accounting", (
        "income.open", "stage7.accounting", "stage7.public_payroll", "stage7.recirculation", "stage7.public_spending",
        "income.close")),
    ("s8_pops", ("stage8.pops", "settlement.week")),
    ("pol21", ("pol21.week", "bills.week", "movements.week")),
    ("research_space_politics", (
        "research.check", "country.balance", "research.m1", "research.week", "missions.week", "leases.week", "farm.research",
        "journal.week", "politics.week", "independence.week", "farm.owners_after_independence", "frame.layout",
        "flow.end", "frame.next_week", "era.calendar", "resources.week", "endgame.record")),
)


class Week:
    """What one step leaves for a later one of the same week. Thrown away when the week ends; never saved or hashed."""

    __slots__ = ("treasury_start", "treasury_after_orders", "construction_paid", "lost_and_landed", "projects", "waiver",
                 "duty_waived", "duty_charged", "customs", "relief")

    def __init__(self) -> None:
        self.treasury_start: Any = None  # before the orders of the week
        self.treasury_after_orders: Any = None  # after them: where the operating balance of the week starts
        self.construction_paid: Any = None  # change of the treasuries by the building projects, not part of that balance
        self.lost_and_landed: Any = None  # stage 1: what happened to each cargo
        self.projects: tuple = ()  # stage 3: material orders of the building projects, for stages 4 and 6
        self.waiver = self.duty_waived = self.duty_charged = None  # ETS-M44-A, None = OFF
        self.customs: Any = None  # ETS-M44 customs unions, None = none this week
        self.relief: Any = None  # ETS-M45: relief cargo before the arrivals, None = OFF


def _is_on(field: str):
    return lambda core, week: bool(getattr(core.state, field))


def _space_rules(core: "SimulationCore", week: Week) -> bool:
    return bool(core.state.m2_space_enabled or core.state.m3_space_race_enabled)


# --- optional settings (OFF: the step does not run) --------------------------------------------------------------------

def _farm_owners(core, week):
    """ETS-M43-C owner check: after the orders (before stage 3 orders and stage 5 production), and again after the weekly
    independence step (the release itself already restores)."""
    core.last_week_events.extend(_farm.reconcile_owners(core.state))


def _farm_research(core, week):
    """ETS-M43-C pilot research: same weekly innovation gain as a runtime tech."""
    core.last_week_events.extend(_farm.advance_week(core.state))


def _treaty_open(core, week):
    """ETS-M44-A calendar after this week's treaty orders, before any market: scheduled entry into force and end. The duty waiver
    of the treaties in force this week goes to stage 4."""
    st = core.state
    core.last_week_events.extend(_treaties.advance_week_start(st))
    week.waiver = _treaties.export_waiver_matrix(st)
    week.duty_waived = np.zeros(week.waiver.shape, dtype=np.float64)
    week.duty_charged = np.zeros(week.waiver.shape, dtype=np.float64)


def _treaty_record(core, week):
    """ETS-M44-A: one source, the cargo that actually departed in this week's settlement. The implementation ledger books the
    waived duty once per treaty and week; the same week's charged/waived duty by country pair is kept as the measured record the
    treaty screen and the AI read (never the planned volumes)."""
    core.last_week_events.extend(_treaties.record_week(core.state, week.duty_charged, week.duty_waived))


def _peace_open(core, week):
    """ETS-M44 peace agreements (only once one has been proposed): this week's civil contracts, once."""
    core.last_week_events.extend(_peace.advance_week(core.state))


def _customs_open(core, week):
    """ETS-M44 customs unions (only once one has been proposed): calendar, then this week's union markets."""
    core.last_week_events.extend(_customs.advance_week_start(core.state))
    week.customs = _customs.market_arrays(core.state)


def _customs_arrivals(core, week):
    """Customs composition of the cargo that arrived (or was lost): free-circulation arrivals by market and good."""
    _customs.take_arrivals(core.state, week.lost_and_landed, week.customs)


def _customs_record(core, week):
    core.last_week_events.extend(_customs.record_week(core.state, week.customs))


def _customs_on(core, week):
    return week.customs is not None


def _relief_open(core, week):
    """ETS-M45 relief pilot: the scheduled disaster and the jurisdiction check, after this week's orders."""
    core.last_week_events.extend(_relief.week_start(core.state))
    week.relief = _relief.pre_arrivals(core.state)


def _relief_arrivals(core, week):
    """Relief cargo the escrow delivered (seller paid once) or lost (buyer refunded) this week."""
    core.last_week_events.extend(_relief.take_arrivals(core.state, week.lost_and_landed, week.relief))


def _relief_after_orders(core, week):
    """Relief cargo is not part of the stricken region's normal inventory position (existing rule)."""
    core.last_week_events.extend(_relief.after_orders(core.state))


def _relief_after_market(core, week):
    """After the normal market used its share (essential demand, shared transport capacity), ship the relief order from real
    surplus over leftover capacity, then give the relief stock to unmet need."""
    core.last_week_events.extend(_relief.after_market(core.state))


def _delivery_open(core, week):
    """ETS-M5C-D04-SETTLEMENT-A: reservations (a ceiling; no money moves)."""
    _delivery.week_start(core.state)


def _delivery_before_production(core, week):
    _delivery.before_production(core.state)


def _delivery_after_production(core, week):
    _delivery.after_production(core.state)


def _delivery_settle(core, week):
    """What the residents just received, by contract, once, before stage 7 closes the books."""
    core.last_week_events.extend(_delivery.settle(core.state))


def _settlement_week(core, week):
    """ETS-M5B settlement test: the oxygen/water plant gets the fewest qualified residents it needs (R2), then the habitation
    modules, never at the cost of oxygen/water (R3); then passenger groups land and take their next leg over capacity this week's
    market left on that leg (after stage 8, so no row appears or shrinks mid-tick)."""
    st = core.state
    core.last_week_events.extend(_settle.prioritize_life_support(st))
    core.last_week_events.extend(_settle.prioritize_habitation(st))
    core.last_week_events.extend(_settle.advance_week(st))


def _pol21_week(core, week):
    """M4-2.1B (experimental): this tick's movement ledger -> region x profession ideology buckets -> frozen inputs -> 4-week
    staggered spread -> interest-group aggregates (design 8.3.31 order), after the real stage 8."""
    from game.politics import pol21

    core.last_week_events.extend(pol21.step_week(core.state))


def _bills_week(core, week):
    """M4-2.1C bills: deliberation / vote / implementation on this week's interest groups."""
    from game.politics import bills

    core.last_week_events.extend(bills.advance_week(core.state))


def _movements_week(core, week):
    """ETS-M44-CIVIL-TRANSITION: amendments, then movements, on this week's interest groups."""
    from game.politics import civil_transition

    core.last_week_events.extend(civil_transition.advance_week(core.state))


def _journal_week(core, week):
    """ETS-M5A civilian journal: reads the persisted research ownership after this week's research step; a pending entry whose
    condition is now met is recorded once with this week."""
    core.last_week_events.extend(_journal.advance_week(core.state))


def _resources_week(core, week):
    """ETS-M46 resource discovery: after the week counter moved, each eligible hidden deposit is checked once per game year entered;
    reads no RNG stream and changes nothing but its own block."""
    core.last_week_events.extend(_resources.advance_week(core.state))


def _flow(moment: str):
    """ETS-M5B-ARCADIA-R1: the read-only recorder of the Arcadia resupply looks at the state at this moment (None = OFF)."""
    def look(core, week):
        getattr(core.arcadia_flow, moment)(core.state)

    return look


def _flow_on(core, week):
    return core.arcadia_flow is not None


# --- rules of every week -----------------------------------------------------------------------------------------------

def _pop_model_2(core, week):
    return int(core.state.pop_model_version) == 2


def _income_open(core, week):
    _income.begin(core.state, int(core.state.current_week))  # B2 income ledger (pop model 2 only)


def _income_close(core, week):
    """B2-FIX-03: the income ledger audits stage 7 only; its end balances are taken here, before stage 8 moves people, cash and
    rows (that span is the movement ledger's)."""
    _income.close(core.state)


def _research_check(core, week):
    """D01: research that breaks the rule (e.g. restored from an old save) stops before it can progress."""
    for c_id, t_idx, reason in clear_invalid_active_research(core.state):
        core.last_week_events.append(
            {"type": "TECH_RESEARCH_CANCELLED", "country_id": c_id, "tech_idx": t_idx, "reason": reason}
        )


def _country_balance(core, week):
    """The week's change of every treasury, as the country screen shows it."""
    st, before = core.state, week.treasury_start
    for c in range(st.country_id.shape[0]):
        t_prev = float(before[c]) if c < before.shape[0] else float(st.country_treasury[c])
        net_d = float(st.country_treasury[c] - t_prev)
        st.country_net_balance[c] = net_d
        st.country_weekly_expense[c] = max(0.0, -net_d)


def _research_m1(core, week):
    advance_research_week_legacy(core.state)  # M1 path, kept apart from the M2/M3 rules


def _research_week(core, week):
    for c_id, t_id in advance_research_week(core.state):
        core.last_week_events.append({"type": "TECH", "country_id": c_id, "tech_id": t_id})


def _missions_week(core, week):
    for out in advance_missions_week(core.state):
        core.last_week_events.append({"type": "MISSION", **out})


def _leases_week(core, week):
    core.last_week_events.extend(advance_leases_week(core.state))


def _politics_week(core, week):
    update_interest_groups_week(core.state)
    for c_id, l_id in advance_laws_week(core.state):
        core.last_week_events.append({"type": "LAW", "country_id": c_id, "law_id": l_id})


def _independence_week(core, week):
    for ev in update_independence_week(core.state):
        core.record_owner_change(ev)


def _era_calendar(core, week):
    core.last_week_events.extend(_eras.advance_era(core.state))


STEPS: tuple[WeekStep, ...] = (
    WeekStep("farm.owners_after_orders", _farm_owners, _is_on("m43_farm")),
    WeekStep("farm.research", _farm_research, _is_on("m43_farm")),
    WeekStep("farm.owners_after_independence", _farm_owners, _is_on("m43_farm")),
    WeekStep("treaty.open", _treaty_open, _is_on("m44_treaty")),
    WeekStep("treaty.record", _treaty_record, lambda core, week: week.duty_waived is not None),
    WeekStep("peace.open", _peace_open, _is_on("m44_treaty")),
    WeekStep("customs.open", _customs_open, _is_on("m44_treaty")),
    WeekStep("customs.arrivals", _customs_arrivals, _customs_on),
    WeekStep("customs.record", _customs_record, _customs_on),
    WeekStep("relief.open", _relief_open, _is_on("m45_relief")),
    WeekStep("relief.arrivals", _relief_arrivals, lambda core, week: week.relief is not None),
    WeekStep("relief.after_orders", _relief_after_orders, _is_on("m45_relief")),
    WeekStep("relief.after_market", _relief_after_market, _is_on("m45_relief")),
    WeekStep("delivery.open", _delivery_open, _is_on("m5c_delivery")),
    WeekStep("delivery.before_production", _delivery_before_production, _is_on("m5c_delivery")),
    WeekStep("delivery.after_production", _delivery_after_production, _is_on("m5c_delivery")),
    WeekStep("delivery.settle", _delivery_settle, _is_on("m5c_delivery")),
    WeekStep("settlement.week", _settlement_week, _is_on("m5b_settlement")),
    WeekStep("pol21.week", _pol21_week, _is_on("pol21")),
    WeekStep("bills.week", _bills_week, lambda core, week: "bills" in core.state.pol21),
    WeekStep("movements.week", _movements_week, lambda core, week: "civil" in core.state.pol21),
    WeekStep("journal.week", _journal_week, _is_on("m5a_journal")),
    WeekStep("resources.week", _resources_week, _is_on("m46_resources")),
    *(WeekStep(f"flow.{name}", _flow(moment), _flow_on) for name, moment in (
        ("before_arrivals", "before_arrivals"), ("after_arrivals", "after_arrivals"),
        ("after_infrastructure", "after_infrastructure"), ("after_market", "after_market"),
        ("after_production", "after_production"), ("after_life_support", "after_life_support"), ("end", "end_week"))),
    WeekStep("income.open", _income_open, _pop_model_2),
    WeekStep("income.close", _income_close, _pop_model_2),
    WeekStep("research.check", _research_check),
    WeekStep("country.balance", _country_balance),
    WeekStep("research.m1", _research_m1, lambda core, week: not _space_rules(core, week)),
    WeekStep("research.week", _research_week, _space_rules),
    WeekStep("missions.week", _missions_week, _space_rules),
    WeekStep("leases.week", _leases_week, _space_rules),
    WeekStep("politics.week", _politics_week,
             lambda core, week: bool(core.state.m2_politics_enabled or core.state.m3_politics_enabled)),
    WeekStep("independence.week", _independence_week, _is_on("m3_independence_enabled")),
    WeekStep("era.calendar", _era_calendar, lambda core, week: core.era_calendar),
)


def week_plan(engine_steps: Iterable[WeekStep], extra: Iterable[tuple[str, WeekStep]] = ()) -> WeekPlan:
    """The whole week. ``engine_steps``: the frame and the eight stages, from ``game.core.engine``; ``extra``: (after which step,
    step) of modules added to the game. A step without a place or a place without a step is refused when the game starts."""
    return WeekPlan.build(STAGES, (*engine_steps, *STEPS), extra)
