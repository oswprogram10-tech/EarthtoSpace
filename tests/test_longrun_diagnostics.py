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


def test_weekly_flows_returns_none_on_unsynced_uid_reuse():
    from game.population import movement_ledger as moves
    from tools.diagnose_longrun import weekly_flows

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st = core.state
    r0 = int(st.pop_region_id[0])
    p1 = next(i for i in range(len(st.pop_region_id)) if int(st.pop_region_id[i]) != r0)
    r1 = int(st.pop_region_id[p1])
    moves.begin(st, 1)
    moves.record(st, moves.MIGRATION, 0, p1, 25)
    # Simulate row 0 reused for a new UID in another region without ledger.sync() (pop model 1).
    st.pop_uid[0] = int(st.pop_uid.max()) + 1
    st.pop_region_id[0] = r1
    totals, delta = weekly_flows(st)
    assert totals.get("MIGRATION") == 25
    assert delta is None


def test_declining_weeks_and_net_outflow_do_not_mask_deaths():
    m = Monitor("fixture", 42, True)
    for w in range(1, 8):
        m.begin(w)
        m.region("R", 100 - (w - 1) * 5, 100 - w * 5, True,
                 {"births": 0, "deaths": 5, "migration": 0}, 0.0, 10.0, 10.0, 0)
        m.end()
    m.begin(8)
    m.region("R", 65, 64, True, {"births": 0, "deaths": 0, "migration": -1}, 0.0, 10.0, 10.0, 5)
    m.end()
    decl = [e for e in m.events if e["metric"] == "declining_weeks"]
    assert decl and decl[0]["suspected_cause"] == "UNKNOWN"

    # Equal births and deaths during large outflow must not downgrade weekly_drop to NET_OUTFLOW/INFO.
    ev, = trace([lambda mon: mon.region("R", 100, 70, True,
                                        {"births": 10, "deaths": 10, "migration": -30}, 0.0, 10.0, 10.0, 0)])
    assert ev["suspected_cause"] == "UNKNOWN"
    assert ev["severity"] == "WARNING"


def test_non_lethal_thermal_deficit_warns_without_false_critical_deaths():
    events = trace([lambda m: m.region(
        "neo_bennu", 1000, 999, True, {"births": 0, "deaths": 1, "migration": 0},
        0.18, 1500.0, 1500.0, 0, lethal_shortage=0.0,
        local_deficits={"oxygen": 0.0, "water": 0.0, "thermal": 0.18, "electricity": 0.0},
    )])
    metrics = {e["metric"] for e in events}
    assert "life_support_deficit" in metrics
    assert "deaths_with_deficit" not in metrics
    ls = next(e for e in events if e["metric"] == "life_support_deficit")
    assert ls["evidence"]["local_deficits"]["thermal"] == 0.18

    # Lethal O2/H2O deficit (>5%) with deaths still emits CRITICAL deaths_with_deficit.
    events2 = trace([lambda m: m.region(
        "neo_bennu", 2271, 2188, True, {"births": 0, "deaths": 83, "migration": 0},
        0.1815, 1162.16, 1163.9, 1, lethal_shortage=0.1815,
        local_deficits={"oxygen": 0.1815, "water": 0.1815, "thermal": 0.0113, "electricity": 0.0},
    )])
    crit = [e for e in events2 if e["metric"] == "deaths_with_deficit"]
    assert crit and crit[0]["severity"] == "CRITICAL"


def test_country_rejects_non_finite_and_compare_normalizes_paths():
    from tools.compare_longrun import compare

    with pytest.raises(ValueError):
        trace([lambda m: m.country("USA", 100.0, {
            "treasury": float("nan"), "balance_avg": 0.0, "population": 100,
            "pop_cash": 10.0, "revenue": 10.0, "investment": 10.0, "new_build_deposits": 0.0,
        })])

    a = run("data/scenario_1957.json", 1, 42, False)
    b = json.loads(json.dumps(a))
    b["scenario"] = "data\\scenario_1957.json"
    res = compare(a, b)
    assert res["delta"]["population"] == 0
    assert all(res["equal_hashes"].values())


# CLAUDE ASTRA-AUDIT-02 BE03-N01: idle AI weeks were emitted with severity "UNKNOWN" (cause passed
# positionally), so WARNING/CRITICAL filters never saw them.
def test_idle_ai_weeks_is_a_warning_with_unknown_cause():
    from tools.longrun_rules import Monitor, Rules
    m = Monitor("s", 42, True)
    for w in range(1, Rules().idle + 1):
        m.begin(w)
        m.commands("USA", [], [], [])
        m.end()
    ev = [e for e in m.events if e["metric"] == "idle_weeks"]
    assert len(ev) == 1 and ev[0]["severity"] == "WARNING" and ev[0]["suspected_cause"] == "UNKNOWN"


def test_emit_rejects_unknown_severity():
    from tools.longrun_rules import Monitor
    m = Monitor("s", 42, True)
    m.begin(1)
    with pytest.raises(ValueError):
        m.emit("ai", ("country", "USA"), "x", 1, 0, 0, {}, "UNKNOWN")
