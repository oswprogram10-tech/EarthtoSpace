"""Synthetic weekly traces plus a real on/off observer neutrality check."""
import json
import hashlib

import pytest

from game.core.engine import SimulationCore
from game.core.semantic_hash import compute_semantic_hash
from game.ai import evaluate_all_ai_countries
from tools.longrun_rules import Monitor, Rules
from tools.diagnose_longrun import run


def trace(values, **options):
    m = Monitor("fixture", 42, True, Rules(**options))
    for week, value in enumerate(values, 1):
        m.begin(week)
        value(m)
        m.end()
    return m.events


def region(new=99, migration=0, deaths=0, shortage=0, ice=11):
    def step(m):
        m.region("L", 100, new, True, dict(migration=migration, deaths=deaths, births=0),
                 shortage, ice, 10, 0)
    return step


def test_normal_variation():
    assert trace([region(), region(101, ice=9)]*15) == []


def test_migration_is_not_a_death():
    event, = trace([region(60, migration=-40)])
    assert event["suspected_cause"] == "NET_OUTFLOW"
    assert event["severity"] == "INFO"


def test_simultaneous_shortage_and_deaths():
    events = trace([region(50, deaths=50, shortage=.6, ice=0)])
    assert {e["metric"] for e in events} == {
        "weekly_drop", "deaths_with_deficit", "ice_empty", "life_support_deficit"}
    assert all(e["suspected_cause"] == "UNKNOWN" for e in events)


def test_extinction_and_decline():
    assert "extinction" in {e["metric"] for e in trace([region(0)])}
    assert trace([region()]*8)[0]["metric"] == "declining_weeks"


def test_persistent_supply_and_recovery():
    event, = trace([region(100, shortage=.3)]*10 + [region(100)])
    assert (event["week"], event["last_week"], event["recovery_week"]) == (1, 10, 11)
    assert event["status"] == "RECOVERED"


def test_stock_depletion_alone():
    event, = trace([region(ice=0)])
    assert event["severity"] == "INFO"


def test_treasury_decline():
    def step(m):
        m.country("A", 101-m.week, dict(treasury=100-m.week, population=100, balance_avg=0,
                                       revenue=10, pop_cash=10, investment=1))
    event, = trace([step]*12)
    assert (event["metric"], event["week"]) == ("net_outflow", 8)


@pytest.mark.parametrize("index,metric", [(0, None), (1, "applied"), (2, "rejected")])
def test_command_repetition(index, metric):
    args = [[], [], []]
    args[index] = ["BUILD:0:X"]
    events = trace([lambda m: m.commands("A", *args)]*6)
    assert [e["metric"] for e in events] == ([metric+":BUILD:0:X"] if metric else [])


def test_spike():
    event, = trace([lambda m: m.performance("tick", 2, {})]*20 +
                   [lambda m: m.performance("tick", 20, {})])
    assert event["severity"] == "WARNING" and event["reference_value"] == 2


@pytest.mark.parametrize("bad", [None, "99", -2, True, float("nan")])
def test_invalid_input(bad):
    with pytest.raises(ValueError):
        trace([region(bad)])


def test_missing_flow():
    with pytest.raises(KeyError):
        trace([lambda m: m.region("X", 1, 1, True, {}, 0, 0, 0, 0)])


@pytest.mark.parametrize("ai", [True, False])
def test_unobserved_matches(ai):
    path = "data/scenario_2035.json"
    core = SimulationCore.load_scenario(path, seed=7)
    for _ in range(4):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(),
                                                            list(range(len(core.state.country_id)))))
        core.step_week()
    log = [[w, [c.to_log_key() for c in commands]] for w, commands in core.executed_commands_history]
    result = run(path, 4, 7, ai)
    assert result["hashes"] == dict(state=core.state.compute_state_hash(),
                                    semantic=compute_semantic_hash(core.state),
                                    order=hashlib.sha256(json.dumps(log).encode()).hexdigest())
    json.dumps(result, allow_nan=False)


def test_comparison():
    from tools.compare_longrun import compare
    a = run("data/scenario_1957.json", 1, 42, False)
    b = run("data/scenario_1957.json", 1, 42, True)
    result = compare(a, b)
    assert result["changed_inputs"] == ["ai_enabled"]
    assert result["delta"]["population"] == b["summary"]["final_population"] - a["summary"]["final_population"]
    assert all(compare(a, a)["equal_hashes"].values())


def test_route_frequency_and_construction_pressure():
    def step(m):
        m.country("X", 100, dict(treasury=95, balance_avg=-1, population=10, revenue=1,
                                 pop_cash=10, investment=10, new_build_deposits=10))
    assert trace([step]*2)[0]["metric"] == "build_pressure"
    m = Monitor("X", 42, True)
    for w in range(1, 6):
        m.begin(w)
        assert m.frequent("route", 1) == w
