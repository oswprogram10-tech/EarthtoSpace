"""ETS-20-E01: the order of the week, and who writes the ledgers."""

from __future__ import annotations

import ast
import random
from pathlib import Path

import pytest

from game.content.week import STAGES, STEPS, week_plan
from game.core import engine
from game.core.engine import ENGINE_STEPS, WEEK_PLAN, SimulationCore
from game.kernel.errors import RegistrationError
from game.kernel.week import WeekStep
from tools.e01_compare import play, some_orders, start
from tools.writer_ledger import LEDGERS, STEP_ORDER, Spy, fields_of

ROOT = Path(__file__).resolve().parents[1]

# The order of the week in 1.0 (game/core/engine.py step_week_with_metrics at 7f7f2ba), written out once more by hand: moving a
# step moves money, goods and people, and has to be decided, not to happen.
WEEK_1_0 = """
frame.open frame.orders farm.owners_after_orders treaty.open peace.open customs.open relief.open delivery.open frame.capacity
flow.before_arrivals stage1.arrivals flow.after_arrivals customs.arrivals relief.arrivals
stage2.infrastructure flow.after_infrastructure
stage3.orders relief.after_orders
stage4.market treaty.record customs.record relief.after_market flow.after_market
delivery.before_production stage5.production delivery.after_production flow.after_production stage5.capacity
stage6.life_support delivery.settle stage6.construction flow.after_life_support
income.open stage7.accounting stage7.public_payroll stage7.recirculation stage7.public_spending income.close
stage8.pops settlement.week
pol21.week bills.week movements.week
research.check country.balance research.m1 research.week missions.week leases.week farm.research journal.week politics.week
independence.week farm.owners_after_independence frame.layout flow.end frame.next_week era.calendar resources.week endgame.record
""".split()


def _ran(core, weeks: int = 1) -> list[str]:
    seen: list[str] = []
    core.step_spy = lambda step, done: None if done else seen.append(step)
    for _ in range(weeks):
        core.step_week()
    core.step_spy = None
    return seen


def test_the_week_keeps_the_order_of_1_0():
    assert list(WEEK_PLAN.ids) == WEEK_1_0


@pytest.mark.parametrize("scenario, off", [
    ("scenario_1836", {"research.m1", "independence.week"}), ("scenario_2035", {"research.m1"}),
    ("m1_scenario", {"research.week", "missions.week", "leases.week", "politics.week", "independence.week", "stage7.public_payroll",
                     "income.open", "income.close"})])
def test_a_normal_game_runs_no_step_of_a_test_setting(scenario, off):
    settings = {"farm", "treaty", "peace", "customs", "relief", "delivery", "flow", "settlement", "pol21", "bills", "movements",
                "journal", "resources", "endgame", "era"}
    core = SimulationCore.load_scenario(ROOT / f"data/{scenario}.json", seed=42)
    v2 = int(core.state.pop_model_version) == 2
    want = [s for s in WEEK_1_0 if s.split(".")[0] not in settings and s not in off]
    if not v2:
        want = [s for s in want if s not in ("stage7.public_payroll", "income.open", "income.close")]
    assert _ran(core) == want


def test_a_step_can_neither_get_lost_nor_run_twice():
    with pytest.raises(RegistrationError, match="no function"):
        week_plan([s for s in ENGINE_STEPS if s.id != "stage5.production"])
    with pytest.raises(RegistrationError, match="no place"):
        week_plan([*ENGINE_STEPS, WeekStep("stage9.extra", print)])
    with pytest.raises(RegistrationError, match="registered twice"):
        week_plan([*ENGINE_STEPS, STEPS[0]])


def test_the_time_of_every_stage_is_booked_and_adds_up():
    core = SimulationCore.load_scenario(ROOT / "data/scenario_2035.json", seed=42)
    core.step_week()
    assert list(core.last_stage_ms) == [name for name, _steps in STAGES if name != "pol21"]
    assert sum(core.last_stage_ms.values()) == pytest.approx(core.last_tick_ms)


def test_a_refused_order_leaves_the_state_as_it_was():
    """Random orders of every kind, one at a time, against the real state: only an applied order may change it."""
    core, player, _ai, _weeks = start("1957_ai_s42")
    rnd, refused, applied = random.Random("refused"), set(), 0
    fields = fields_of(core.state)
    for _ in range(260):
        for cmd in some_orders(core, rnd, player):
            spy = Spy(core, fields)
            spy("order", False)
            core.enqueue_commands([cmd])
            done = core.apply_pending_commands()
            spy("order", True)
            if done:
                applied += 1
                continue
            kind = type(cmd).__name__
            refused.add(kind)
            assert not spy.wrote or (kind == "OpenTradeRouteCommand" and set(spy.wrote) == {"country_emergency_supply_flag"}), \
                (cmd, core.last_command_rejections, set(spy.wrote))
    assert len(refused) >= 18 and applied > 20


# Who may write what (measured on all scenarios and test settings by tools/writer_ledger.py). One more writer of money, goods,
# people, land, laws or research is a decision about the game, not a detail.
WRITERS = {
    "country_treasury": "frame.orders peace.open stage1.arrivals stage4.market relief.after_market delivery.settle "
                        "stage6.construction stage7.accounting stage7.public_payroll stage7.recirculation stage7.public_spending "
                        "missions.week leases.week independence.week",
    "country_investment_pool": "frame.orders stage6.construction stage7.accounting stage7.recirculation independence.week",
    "corp_capital": "stage7.accounting",
    "bldg_cash_reserve": "stage3.orders stage4.market delivery.settle stage6.life_support stage6.construction stage7.accounting",
    "bldg_reserved_cash": "stage3.orders stage4.market stage6.life_support",
    "pop_cash": "frame.orders peace.open stage4.market stage7.accounting stage7.public_payroll stage7.recirculation "
                "stage7.public_spending stage8.pops settlement.week independence.week frame.layout",
    "escrow_amount_money": "stage1.arrivals stage4.market relief.after_market",
    "tick_money_minted": "frame.open", "tick_money_burned": "frame.open frame.orders",
    "region_stockpile": "frame.orders relief.open stage1.arrivals stage4.market relief.after_market stage5.production "
                        "stage6.life_support stage6.construction",
    "region_local_goods": "frame.orders stage2.infrastructure stage4.market stage5.production stage6.life_support",
    "escrow_qty": "stage1.arrivals stage4.market relief.after_market",
    "tick_goods_produced": "frame.open stage5.production",
    "tick_goods_consumed": "frame.open frame.orders stage1.arrivals stage4.market relief.after_market stage5.production "
                           "stage6.life_support stage6.construction",
    "tick_goods_lost": "frame.open relief.open stage1.arrivals stage4.market",
    "construction_queue": "frame.orders stage3.orders stage6.construction independence.week",
    "pop_size": "frame.orders stage8.pops settlement.week frame.layout",
    "pop_region_id": "frame.orders stage8.pops settlement.week frame.layout",
    "pop_profession": "frame.orders stage8.pops settlement.week frame.layout",
    "bldg_employed_by_prof": "stage6.construction stage7.accounting stage8.pops settlement.week",
    "region_owner_country_id": "frame.orders independence.week", "country_subject_of": "frame.orders independence.week",
    "market_owner_country_id": "frame.orders independence.week",
    "country_laws": "frame.orders bills.week movements.week politics.week",
    "country_enacting_law_id": "frame.orders politics.week", "country_law_progress": "frame.orders politics.week",
    "country_tech_owned": "frame.orders research.m1 research.week farm.research",
    "country_tech_progress": "frame.orders research.m1 research.week",
    "country_active_tech_id": "frame.orders research.check research.m1 research.week",
    "current_week": "frame.next_week", "rng_state": "missions.week frame.next_week", "era": "era.calendar",
}


@pytest.mark.parametrize("cases", [("1836_ai_s42", "x_relief"), ("1957_ai_s777", "m1_noai_s42", "x_farm"),
                                   ("2035_ai_s1000", "x_settlement", "x_delivery")])
def test_the_ledgers_have_no_writer_but_the_known_ones(cases):
    fields = tuple(f for fs in LEDGERS.values() for f in fs)
    assert set(WRITERS) == set(fields) and all(s in STEP_ORDER for v in WRITERS.values() for s in v.split())
    for case in cases:
        core, player, ai, _weeks = start(case)
        spy = Spy(core, fields)
        play(core, player, ai, 12, random.Random(f"ledger:{case}"), None)
        assert spy.wrote["current_week"] == {"frame.next_week"} and "country_treasury" in spy.wrote
        for f, steps in spy.wrote.items():
            assert steps <= set(WRITERS[f].split()), (case, f, steps)


def test_no_window_or_ai_module_writes_the_running_state():
    """``x.state.<field> = ...``, ``st.<field>[...] = ...`` and friends in the windows, the drawing code and the AI."""
    fields = set(fields_of(SimulationCore.load_scenario(ROOT / "data/scenario_2035.json").state))
    bad = []
    for folder in ("ai", "ui", "renderer", "engine1"):
        for p in (ROOT / "game" / folder).rglob("*.py"):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else ()
                for t in targets:
                    while isinstance(t, ast.Subscript):
                        t = t.value
                    if isinstance(t, ast.Attribute) and t.attr in fields and ast.unparse(t.value).split(".")[-1] in ("state", "st", "_state"):
                        bad.append((p.relative_to(ROOT).as_posix(), n.lineno, ast.unparse(t)))
    assert bad == []


def test_the_stage_functions_are_looked_up_where_the_tools_wrap_them(monkeypatch):
    seen = []
    for name in ("stage1_clear_escrows", "stage4_clear_markets_and_trade", "stage8_pops_lifecycle"):
        real = getattr(engine, name)
        monkeypatch.setattr(engine, name, lambda *a, _r=real, _n=name, **k: (seen.append(_n), _r(*a, **k))[1])
    SimulationCore.load_scenario(ROOT / "data/scenario_2035.json").step_week()
    assert seen == ["stage1_clear_escrows", "stage4_clear_markets_and_trade", "stage8_pops_lifecycle"]
