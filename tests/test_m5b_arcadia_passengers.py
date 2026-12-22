"""ETS-M5B-ARCADIA-SETTLEMENT-FLOW-R1: the settlement block's passenger rules on the crewed 2035 Arcadia base (OFF by
default). Real people only, real route and windows, cargo untouched, own save envelope, Shackleton's test unchanged."""

from __future__ import annotations

import copy
import dataclasses
import os

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (import order: engine before game.space, see HANDOFF)
from game.core.commands import SettlementCommand
from game.core.constants import PROF_ENGINEER, PROF_LABORER, PROF_MACHINIST
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import power_rules as P
from game.population import movement_ledger as moves
from game.space import settlement as S

SCEN = "data/scenario_2035.json"
TO_LEO, TO_MARS = 2, 13  # Kourou <-> low orbit, low orbit <-> Arcadia


def _core(on=True, seed=1000, **kw) -> SimulationCore:
    core = SimulationCore.load_scenario(SCEN, seed=seed, m5b_settlement=S.ARCADIA_VARIANT if on else None, **kw)
    core.set_player_country(int(core.state.country_code_to_idx["EUR"]))
    return core


def _base(st) -> int:
    return int(st.region_code_to_idx["mars_arcadia"])


def _home(st) -> int:
    return int(st.region_code_to_idx["earth_eur_kourou"])


def _order(core, action, n=0, prof=PROF_LABORER, rid="r1", **kw):
    core.enqueue_commands([SettlementCommand(country_id=core.player_country_id, action=action,
                                             region_id=_home(core.state), profession=prof, count=n, request_id=rid, **kw)])


def _week(core, n=1) -> list[dict]:
    evs = []
    for _ in range(n):
        st = core.state
        m0 = float(st.total_system_money())
        core.step_week()
        dm = float(st.total_system_money()) - m0
        assert dm == pytest.approx(float(st.tick_money_minted) - float(st.tick_money_burned), abs=1e-4 * abs(m0))
        assert moves.check(st) == [] and S.errors(st) == []
        evs += [e for e in core.last_week_events if str(e.get("type", "")).startswith("M5B_")]
    return evs


def _refused(core) -> list[str]:
    return [str(code) for cmd, code in core.last_command_rejections if isinstance(cmd, SettlementCommand)]


def _copy(core) -> SimulationCore:
    c = SimulationCore(copy.deepcopy(core.state))
    c.set_player_country(core.player_country_id)
    return c


@pytest.fixture(scope="module")
def roomy() -> SimulationCore:
    """W12: 550 residents without a job went home at W0 and the stores filled up, so the support rule admits a crew."""
    core = _core()
    for q, n in ((2, 170), (3, 200), (4, 120), (6, 60)):
        _order(core, "withdraw", n, q, f"home{q}")
    _week(core, 12)
    assert S.headroom(core.state) >= 20
    return core


# ------------------------------------------------------------------------------------------------ OFF / start
def test_off_by_default_and_the_start_is_the_official_2035_start(monkeypatch):
    monkeypatch.setenv(S.ENV_FLAG, "1")  # the flag only offers the start
    off, on = _core(False), _core()
    assert off.state.m5b_settlement == {} and on.state.m5b_settlement["site_code"] == "mars_arcadia"
    assert on.state.m5b_settlement["start"]["residents"] == S.residents(off.state, _base(off.state)) == 1950
    on.state.m5b_settlement = {}
    assert on.get_state_hash() == off.get_state_hash()
    for f in dataclasses.fields(on.state):
        a, b = getattr(on.state, f.name), getattr(off.state, f.name)
        if isinstance(a, np.ndarray):
            assert np.array_equal(a, b, equal_nan=a.dtype.kind == "f"), f.name


def test_wrong_scenario_variant_or_week_is_refused():
    with pytest.raises(S.SettlementError, match="아르카디아 여객 시험은 2035"):
        SimulationCore.load_scenario("data/scenario_1957.json", m5b_settlement=S.ARCADIA_VARIANT)
    with pytest.raises(S.SettlementError, match="알 수 없는 시작 방식"):
        SimulationCore.load_scenario(SCEN, m5b_settlement="other")
    late = _core(False)
    late.step_week()
    with pytest.raises(S.SettlementError, match="시작 시점"):
        S.enable_crewed(late.state, S.ARCADIA)


def test_only_arcadia_skips_the_routeless_migration():
    on, off = _core(), _core(False)
    for _ in range(5):
        on.step_week()
        off.step_week()
    n_on = [int(on.state.pop_size[on.state.pop_region_id == r].sum()) for r in range(on.state.region_id.shape[0])]
    n_off = [int(off.state.pop_size[off.state.pop_region_id == r].sum()) for r in range(on.state.region_id.shape[0])]
    diff = [r for r in range(len(n_on)) if n_on[r] != n_off[r]]
    assert set(diff) == {_base(on.state), _home(on.state)}  # the group that is not moved stays in Kourou
    assert n_off[_base(on.state)] > n_on[_base(on.state)] >= 1950


def test_shackleton_hiring_priority_stays_shackleton_only():
    assert S.life_support_plan(_core().state) is None and S.habitation_plan(_core().state) is None


# ------------------------------------------------------------------------------------------------ gates
def test_the_existing_support_rule_refuses_a_full_base_with_its_reason():
    core = _core()
    code, why = S.dispatch_check(core.state, core.player_country_id, core.player_country_id, _home(core.state),
                                 PROF_LABORER, 1)
    assert code == "M5B_SUPPORT" and any("생명유지 부족" in t for t in why)
    _order(core, "dispatch", 1)
    _week(core)
    assert _refused(core) == ["M5B_SUPPORT"] and core.state.m5b_settlement["voyages"] == []
    assert S.full_store_limit(core.state) == 1538  # 40,000 oxygen / 26 weeks
    notes = S.view(core.state, core.player_country_id).warnings
    assert any("1,538명까지만" in t for t in notes) and any("일자리가 없는 주민" in t for t in notes)


def test_orders_only_from_the_player_who_owns_the_base():
    core = _core()
    core.set_player_country(int(core.state.country_code_to_idx["USA"]))
    _order(core, "withdraw", 1)
    _week(core)
    assert _refused(core) == ["M5B_NOT_OWNER"]
    assert S.reason_text("M5B_NOT_OWNER", "아르카디아").startswith("아르카디아 소유국만")


# ------------------------------------------------------------------------------------------------ the trips
def test_crew_flies_the_cargo_route_with_real_people_and_cash(roomy):
    core = _copy(roomy)
    st = core.state
    base, home = _base(st), _home(st)
    hops, edges = S.route(st, home, base, core.player_country_id)
    assert edges == (TO_LEO, TO_MARS) and [int(st.edge_transit_weeks[e]) for e in edges] == [1, 8]
    twin = _copy(core)  # the same game without the order
    plan = S.trip_plan(st, edges)
    _order(core, "dispatch", 20)
    evs = _week(core)
    _week(twin)
    v = st.m5b_settlement["voyages"][-1]
    assert v["status"] == S.EN_ROUTE and v["boarded_week"] == plan[0][0] and v["cash"] > 0.0
    assert [e["type"] for e in evs] == ["M5B_SETTLE_ORDERED", "M5B_VOYAGE_DEPARTED"]
    n = lambda c, r: int(c.state.pop_size[c.state.pop_region_id == r].sum())  # noqa: E731
    assert n(twin, home) - n(core, home) == 20 and n(core, base) == n(twin, base)
    assert float(core.state.total_system_money()) == pytest.approx(float(twin.state.total_system_money()), rel=1e-12)
    # cargo and passengers are apart: this week's cargo ledger is the same; the group only uses what cargo left
    for f in (f.name for f in dataclasses.fields(st) if f.name.startswith("escrow_")):
        a, b = getattr(st, f), getattr(twin.state, f)
        assert np.array_equal(a, b) if isinstance(a, np.ndarray) else a == b, f
    assert float(st.edge_capacity_used[TO_LEO]) - float(twin.state.edge_capacity_used[TO_LEO]) == pytest.approx(20, abs=0.01)
    mars_used = []
    for _ in range(40):
        used0 = v["leg"], v["status"]
        _week(core)
        assert float(st.edge_capacity_used[TO_MARS]) <= float(st.edge_capacity_max[TO_MARS]) + 0.01
        if used0 != (v["leg"], v["status"]):
            mars_used.append((int(st.current_week) - 1, v["leg"], v["status"]))
        if v["status"] == S.ARRIVED:
            break
    assert v["status"] == S.ARRIVED and v["arrived_week"] >= plan[1][1] and v["cash"] == 0.0
    assert mars_used[-1][0] - mars_used[-2][0] == 8  # the last leg is eight weeks
    assert int(st.pop_region_id[S._row_of_uid(st.pop_uid, v["dst_pop_uid"])]) == base
    assert st.m5b_settlement["totals"]["arrived"] == 20


def test_closed_window_holds_the_group_in_orbit_and_it_can_turn_back(roomy):
    core = _copy(roomy)
    st = core.state
    while int(st.current_week) < 40:
        _week(core)
    assert S.headroom(st) >= 5
    _order(core, "dispatch", 5, rid="late")
    _week(core, 3)
    v = next(x for x in st.m5b_settlement["voyages"] if x["request_id"] == "late")
    assert v["status"] == S.WAITING and v["wait"] == "WINDOW" and v["leg"] == 1
    text = next(x for x in S.view(st, core.player_country_id).voyages if x.voyage_id == v["id"])
    assert text.cancellable and "발사 창이 닫혀 있음 — 다음 발사 창" in text.where_text
    _order(core, "cancel", rid="turn", voyage_id=v["id"])
    evs = _week(core, 3)
    back = next(x for x in st.m5b_settlement["voyages"] if x["parent_id"] == v["id"])
    assert v["status"] == S.CANCELLED and back["status"] == S.ARRIVED and v["cash"] == back["cash"] == 0.0
    landed = [e for e in evs if e["type"] == "M5B_RETURN_ARRIVED"]
    assert [(e["n"], e["region_uid"]) for e in landed] == [(5, int(st.region_uid[_home(st)]))]
    assert not [e for e in _week(core, 20) if e["type"].endswith("_ARRIVED")]  # and never a second time


def test_withdrawal_gives_up_industry_jobs_first_and_waits_for_the_window():
    core = _core()
    st = core.state
    base = _base(st)
    ls = [b for b in S._site_buildings(st, base) if S._is_ls_plant(st, b)]
    staff = int(st.bldg_employed_by_prof[ls].sum())
    _order(core, "withdraw", 100, PROF_MACHINIST)
    _order(core, "withdraw", 100, PROF_ENGINEER, "r2")
    _week(core, 2)
    assert all(v["boarded_week"] >= 0 for v in st.m5b_settlement["voyages"])
    for q in (PROF_MACHINIST, PROF_ENGINEER):
        assert S._job_excess(st, base, q) <= 0  # nobody is paid for a job whose worker left
    assert int(st.bldg_employed_by_prof[ls].sum()) == staff
    while int(st.current_week) < 40:
        _week(core)
    _order(core, "withdraw", 10, rid="late")
    _week(core, 2)
    v = st.m5b_settlement["voyages"][-1]
    assert v["status"] == S.PLANNED and v["wait"] == "WINDOW"  # still residents until the window opens


def test_a_repeated_request_counts_once():
    core = _core()
    _order(core, "withdraw", 10)
    _order(core, "withdraw", 10)
    _week(core)
    assert len(core.state.m5b_settlement["voyages"]) == 1 and _refused(core) == ["M5B_DUPLICATE_REQUEST"]


@pytest.mark.parametrize("ai", ["off", "others"])
def test_supply_crew_return_and_resume_over_two_windows(ai, tmp_path):
    """The tool's whole flow: two returns, crews in both windows, a turned group, saves in orbit and under way."""
    from tools.m5b_arcadia_passenger_flow import run

    r = run(weeks=145, seed=777, ai=ai, resume=(5, 48, 60, 106), save_dir=tmp_path)
    assert r["errors"] == [] and all(r["resumed"].values()) and len(r["resumed"]) == 8 and r["ok"]
    settled = [v for v in r["voyages"] if v["kind"] == S.SETTLE and v["status"] == S.ARRIVED]
    assert min(v["arrived_week"] for v in settled) < 34 and max(v["arrived_week"] for v in settled) > 102
    assert r["totals"]["returned"] >= 550 and r["min_residents"] >= 1300 and r["short_weeks"][2:5] == [0, 0, 0]


# ------------------------------------------------------------------------------------------------ saves
def _pack(path, env):
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return path


def _unpack(path):
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def test_each_start_opens_only_its_own_saves(tmp_path):
    arc, luna = _core(), SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=True)
    luna.set_player_country(0)
    pa, pl = save_simulation(arc, tmp_path / "arc.sav"), save_simulation(luna, tmp_path / "luna.sav")
    before = pa.read_bytes()
    for ctx in (None, context_of(luna), context_of(_core(False)), context_of(_core(False, m5b_power=True))):
        with pytest.raises(SaveLoadError, match="아르카디아 여객 시험 저장"):
            load_simulation(pa, experiment=ctx)
    with pytest.raises(SaveLoadError, match="섀클턴 정착 시험 저장"):
        load_simulation(pl, experiment=context_of(arc))
    again = load_simulation(pa, experiment=context_of(arc))
    assert again.get_state_hash() == arc.get_state_hash() and again.player_country_id == arc.player_country_id
    assert save_simulation(again, tmp_path / "again.sav").read_bytes() == before == pa.read_bytes()
    env = _unpack(pa)
    with pytest.raises(SaveLoadError, match="아르카디아 여객 시험 블록이 다른 저장 형식"):
        load_simulation(_pack(tmp_path / "plain.sav", env["state"]), experiment=context_of(arc))
    # the other start's block inside an envelope, mixed markers and a damaged block are refused
    swapped = dict(env, state=dict(env["state"], m5b_settlement=_unpack(pl)["state"]["m5b_settlement"]))
    with pytest.raises(SaveLoadError, match="다른 시험의 블록"):
        load_simulation(_pack(tmp_path / "swap.sav", swapped), experiment=context_of(arc))
    for ctx in (arc, luna):
        with pytest.raises(SaveLoadError):
            load_simulation(_pack(tmp_path / "mix.sav", dict(env, __save_format__=5201)), experiment=context_of(ctx))
    env["state"]["m5b_settlement"]["totals"]["arrived"] = 9
    with pytest.raises(SaveLoadError, match="아르카디아 여객 시험"):
        load_simulation(_pack(tmp_path / "bad.sav", env), experiment=context_of(arc))


# ------------------------------------------------------------------------------------------------ window
def test_dialog_worker_and_tab_name_arcadia(roomy, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel

    from game.core.state_diff import build_state_diff
    from game.ui.country_select import CountrySelectDialog
    from game.ui.panels.space_agency_panel import SpaceAgencyPanel
    from game.ui.worker import SimWorker

    app = QApplication.instance() or QApplication([])
    labels = lambda d: [d._scen_combo.itemText(i) for i in range(d._scen_combo.count())]  # noqa: E731
    monkeypatch.delenv(S.ENV_FLAG, raising=False)
    assert S.ARCADIA_LABEL not in labels(CountrySelectDialog(scenario_path=SCEN))
    monkeypatch.setenv(S.ENV_FLAG, "1")
    d = CountrySelectDialog(scenario_path=SCEN)
    d._scen_combo.setCurrentIndex(labels(d).index(S.ARCADIA_LABEL))
    assert d.selected_start_variant == S.ARCADIA_VARIANT
    assert d._list.count() == 1 and d._list.item(0).text().startswith("[EUR]")
    d._accept_selected()
    wk = SimWorker(SCEN, d.selected_country_id, start_variant=S.ARCADIA_VARIANT)
    assert wk._core.state.m5b_settlement["site_code"] == "mars_arcadia"

    core = _copy(roomy)
    pnl, got = SpaceAgencyPanel(), []
    pnl.command_emitted.connect(got.append)
    pnl.update_state(build_state_diff(core, player_country_id=core.player_country_id))
    tab = pnl.settlement_tab
    i = pnl._settlement_tab_index
    assert pnl._tabs.isTabVisible(i) and pnl._tabs.tabText(i) == "아르카디아 여객 (시험)"
    tab.count_spin.setValue(20)
    assert tab.send_btn.isEnabled() and "빨라도" in tab.route_lbl.text() and "빨라도" in tab.back_lbl.text()
    tab.send_btn.click()
    assert got[-1].action == "dispatch" and got[-1].region_id == _home(core.state) and not tab.send_btn.isEnabled()
    core.enqueue_commands(got)
    _week(core)
    pnl.update_state(build_state_diff(core, player_country_id=core.player_country_id))
    assert "이동 중" in tab.voy_table.item(0, 5).text()
    tab.count_spin.setValue(500)
    assert not tab.send_btn.isEnabled() and "지원 조건 부족" in tab.preview_lbl.text()
    texts = [w.text() for w in tab.findChildren(QLabel)] + [tab.gate_box.title(), tab.back_box.title(), tab.gate_hint.text()]
    assert not any("섀클턴" in t for t in texts) and app is not None
    # a Shackleton game shown afterwards gets its own names back
    luna = SimulationCore.load_scenario(SCEN, m5b_settlement=True)
    pnl.update_state(build_state_diff(luna, player_country_id=0))
    assert pnl._tabs.tabText(i) == "섀클턴 정착 (시험)" and "섀클턴" in tab.gate_hint.text()  # the base name moved from the group title into wrapping text (R5)


# ------------------------------------------------------------------------------------------------ other settings
def test_never_together_with_the_power_rules(monkeypatch):
    with pytest.raises(P.PowerRulesError, match="다른 시험 설정"):
        _core(m5b_power=True)
    monkeypatch.setenv(P.ENV_FLAG, "1")
    st = _core().state
    assert S.is_on(st) and not P.is_on(st)


def test_works_with_the_regional_colony_law(roomy, tmp_path):
    from game.core.constants import LAW_SLOT_COLONY
    from game.politics.registry import effective_law, set_region_law

    core = _copy(roomy)
    st = core.state
    base = _base(st)
    set_region_law(st, base, LAW_SLOT_COLONY, 2, "regional_autonomy", "charter")
    _order(core, "dispatch", 10)
    _week(core, 4)
    again = load_simulation(save_simulation(core, tmp_path / "both.sav"), experiment=context_of(core))
    assert effective_law(again.state, base, LAW_SLOT_COLONY) == 2
    _week(core, 16)
    _week(again, 16)
    assert again.get_state_hash() == core.get_state_hash() and st.m5b_settlement["totals"]["arrived"] == 10
