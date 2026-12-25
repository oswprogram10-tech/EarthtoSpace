"""ETS-M5B-BENNU-CASH-STAFFING-COMPARE-R1: the two experimental rules (game.economy.staffing_cash), OFF by default.

OFF must be main 7f7f2ba bit for bit; "staffing" must be candidate 0669c2a's hiring; "cash" may only hold back a wage raise and a
dividend; and the traced comparison (tools/m5b_staffing_cash_compare.py) must not change the game it watches."""

from __future__ import annotations

import hashlib
import logging
import os
import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.ai import evaluate_all_ai_countries
from game.core.constants import OWNER_POP, PROF_ENGINEER, PROF_UNEMPLOYED
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state import SimState
from game.core.state_diff import build_state_diff
from game.economy import accounting, staffing_cash as sc
from game.population.qualifications import stage8_qualifications_and_hiring

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import m5b_staffing_cash_compare as cmp  # noqa: E402
import m5b_staffing_cash_summary as summary  # noqa: E402

S2035 = ROOT / "data" / "scenario_2035.json"
MODES = ("staffing", "cash", "both")


def _core(mode: str | None = "", seed: int = 42, scenario: str = "scenario_2035") -> SimulationCore:
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, m5b_staffing_cash=mode)
    core.set_player_country(0)
    return core


def _run(core, weeks: int, ai: bool = True) -> SimulationCore:
    for _ in range(weeks):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()
    return core


def _bare_hash(core) -> str:
    """The hash of the economy alone, without the block that says which rules are on."""
    keep, core.state.m5b_staffing_cash = core.state.m5b_staffing_cash, {}
    try:
        return core.get_state_hash()[:16]
    finally:
        core.state.m5b_staffing_cash = keep


# ------------------------------------------------------------------------------------------------ OFF = main
# (scenario, AI, weeks) -> state hash, save sha256, save bytes; seed 1000, measured on an untouched checkout of main 7f7f2ba (Linux).
# Long runs of main itself differ between Linux and Windows in the last bits, so other systems use the frozen kernels below.
LINUX = pytest.mark.skipif(sys.platform != "linux", reason="measured on Linux; test_off_is_main_with_its_own_kernels covers this system")
MAIN = {("scenario_2035", True, 60): ("dae429d4ce5a55d5", "390e387dc7837be9", 58719),
        ("scenario_2035", False, 60): ("2e17ee50f50c0dd6", "53656515a737bb99", 57275),
        ("scenario_1957", True, 60): ("d823323247e53301", "16ef9778a116dbff", 30051),
        ("scenario_1836", True, 26): ("54705c8e558caf2a", "ea1889f44d07970c", 294309),
        ("m1_scenario", False, 60): ("8c1462758a9e62b8", "c872520c71b5a737", 10168)}


@LINUX
@pytest.mark.parametrize("case", MAIN, ids=lambda c: f"{c[0]}-{'ai' if c[1] else 'noai'}")
def test_off_is_the_default_and_is_main_bit_for_bit(case, monkeypatch, tmp_path):
    monkeypatch.delenv(sc.ENV_FLAG, raising=False)
    scenario, ai, weeks = case
    core = _run(_core(None, 1000, scenario), weeks, ai)
    assert core.state.m5b_staffing_cash == {} and not sc.is_on(core.state) and sc.status_text(core.state) == ""
    data = save_simulation(core, tmp_path / "s.sav").read_bytes()
    assert b"m5b_staffing_cash" not in zstd.ZstdDecompressor().decompress(data)
    assert (core.get_state_hash()[:16], hashlib.sha256(data).hexdigest()[:16], len(data)) == MAIN[case]


@pytest.mark.parametrize("case", MAIN, ids=lambda c: f"{c[0]}-{'ai' if c[1] else 'noai'}")
def test_off_is_main_with_its_own_kernels(case, monkeypatch):
    """On any system: the same game with main's two kernels put back ends in the same state."""
    from game.population import qualifications as Q
    from tests import old_kernels_7f7f2ba as old

    scenario, ai, weeks = case
    now = _run(_core("", 1000, scenario), weeks, ai).get_state_hash()
    used = []
    monkeypatch.setattr(accounting, "_stage7_compute_pnl_parallel", lambda *a: used.append(a[-1]) or old._stage7_compute_pnl_parallel(*a[:-1]))
    monkeypatch.setattr(Q, "stage8_qualifications_and_hiring_kernel",
                        lambda *a: used.append(a[-1]) or old.stage8_qualifications_and_hiring_kernel(*a[:-1]))
    assert _run(_core("", 1000, scenario), weeks, ai).get_state_hash() == now
    assert used == [0] * (2 * weeks)  # both were really used, and the game asked for the experiment OFF every week


# week 260, all AI, seed 42: made by separate copies of the code during the first study. "staffing" is candidate 0669c2a itself.
ARMS_W260 = {"": "a2f277598b34d27b", "staffing": "c0aeccde8d9a435f", "cash": "ae8747039b7793ba", "both": "8bdee43d1e36c897"}


@LINUX
@pytest.mark.parametrize("mode", ARMS_W260)
def test_each_arm_is_the_separately_built_version_of_its_rule(mode):
    assert _bare_hash(_run(_core(mode), 260)) == ARMS_W260[mode]


# ------------------------------------------------------------------------------------------------ the switch
@pytest.mark.parametrize("value", [*MODES, "", "1", "BOTH"])
def test_the_environment_is_read_once_when_the_game_starts(monkeypatch, value, caplog):
    monkeypatch.setenv(sc.ENV_FLAG, value)
    with caplog.at_level(logging.WARNING):
        core = _core(None)
    assert sc.mode_of(core.state) == (value if value in MODES else "")
    assert bool(caplog.records) == (value in ("1", "BOTH"))  # an unknown word is said, never guessed
    monkeypatch.setenv(sc.ENV_FLAG, "staffing" if value != "staffing" else "cash")
    before = dict(core.state.m5b_staffing_cash)
    core.step_week()
    assert core.state.m5b_staffing_cash == before


def test_refused_where_it_does_not_belong(monkeypatch):
    with pytest.raises(sc.StaffingCashError):
        _core("yes")
    with pytest.raises(sc.StaffingCashError):
        _core("both", scenario="m1_scenario")
    with pytest.raises(sc.StaffingCashError):
        SimulationCore.load_scenario(S2035, m5b_staffing_cash="both", m5b_power=True)
    monkeypatch.setenv(sc.ENV_FLAG, "both")  # the environment never overrides another test: it is ignored with a warning
    assert not sc.is_on(SimulationCore.load_scenario(S2035, m5b_power=True).state)
    assert not sc.is_on(_core(None, scenario="m1_scenario").state)


# ------------------------------------------------------------------------------------------------ the cash rule alone
def _facility(cash: float, sales: float, cost: float = 0.0, mode: str = "", staffed: int = 50) -> SimState:
    """One household-owned facility with 100 jobs, largest reserve 100,000, wage 10."""
    st = SimState.allocate(1, 0, 1, 1, 1, 2, 0)
    st.country_tax_level[0] = 2
    st.pop_profession[:] = [PROF_ENGINEER, PROF_UNEMPLOYED]
    st.pop_size[:] = 100
    st.bldg_owner_entity_id[0] = np.int64((OWNER_POP << 56) | 0)
    st.bldg_level[0] = 1
    st.bldg_job_slots[0, PROF_ENGINEER], st.bldg_employed_by_prof[0, PROF_ENGINEER] = 100, staffed
    st.bldg_employment_ratio[0], st.bldg_wage_rate[0] = staffed / 100, 10.0
    st.bldg_cash_reserve[0], st.bldg_max_reserve[0] = cash, 100_000.0
    st.bldg_revenue[0], st.bldg_input_cost[0] = sales, cost
    if mode:
        st.m5b_staffing_cash = {"version": 1, "scenario_id": "scenario_2035", "staffing": mode != "cash", "cash_hold": mode != "staffing"}
    return st


def _close(st) -> tuple[float, ...]:
    """(cash, wage, wages paid, tax, treasury, households, investment pool) after stage 7, with the money checked."""
    m = st.total_system_money() + float(st.bldg_revenue.sum())  # the buyers paid the sales before stage 7
    accounting.stage7_accounting_and_dividends(st)
    assert st.total_system_money() == pytest.approx(m, abs=1e-9)
    return tuple(float(x) for x in (st.bldg_cash_reserve[0], st.bldg_wage_rate[0], st.bldg_wages_paid[0], st.bldg_taxes_paid[0],
                                    st.country_treasury[0], st.pop_cash.sum(), st.country_investment_pool[0]))


def test_below_a_quarter_of_the_reserve_only_the_raise_and_the_dividend_wait():
    off, on = _close(_facility(10_000, 1_500)), _close(_facility(10_000, 1_500, mode="cash"))
    # 1,500 sales - 500 wages = 1,000 profit, 100 tax, 900 net: half would have been paid out and the wage raised by 2 %
    assert off == pytest.approx((10_450.0, 10.2, 500.0, 100.0, 100.0, 500.0 + 0.7 * 450, 0.3 * 450))
    assert on == pytest.approx((10_900.0, 10.0, 500.0, 100.0, 100.0, 500.0, 0.0))  # the wage bill and the tax are the same
    assert _close(_facility(10_000, 1_500, mode="staffing")) == off


@pytest.mark.parametrize("cash,held", [(24_099.99, True), (24_100.0, False), (24_100.01, False), (90_000.0, False)])
def test_the_line_is_the_existing_quarter_after_wages_and_tax(cash, held):
    off, on = _close(_facility(cash, 1_500)), _close(_facility(cash, 1_500, mode="cash"))  # +900 this week: 25,000 is the line
    assert (on != off) == held


@pytest.mark.parametrize("cash,sales,cost,staffed", [(10_000, 100, 100, 50), (0, 100, 100, 50), (10_000, 600, 600, 50), (200, 100, 100, 50)])
def test_loss_weeks_wage_cuts_and_layoffs_are_untouched(cash, sales, cost, staffed):
    a, b = _facility(cash, sales, cost, staffed=staffed), _facility(cash, sales, cost, "cash", staffed)
    rates = []
    for _ in range(14):  # inputs cost all the sales, so every week is a loss; through the 2-, 4-, 8- and 12-week lines of the existing rules
        for st in (a, b):
            st.bldg_revenue[0], st.bldg_input_cost[0] = sales, cost
        assert _close(a) == _close(b)
        assert a.bldg_employed_by_prof.tolist() == b.bldg_employed_by_prof.tolist() and a.bldg_is_bankrupt[0] == b.bldg_is_bankrupt[0]
        rates.append(float(a.bldg_wage_rate[0]))
    assert rates[-1] < rates[0]  # the wage cuts did happen


# ------------------------------------------------------------------------------------------------ the staffing rule alone
def _bennu_engineers(mode: str) -> tuple[np.ndarray, np.ndarray]:
    st = _core(mode).state
    r = int(st.region_code_to_idx["neo_bennu"])
    b = np.flatnonzero(st.bldg_region_id == r)
    cohort = int(np.flatnonzero((st.pop_region_id == r) & (st.pop_profession == PROF_ENGINEER))[0])
    stage8_qualifications_and_hiring(st)
    before = st.bldg_employed_by_prof[b, PROF_ENGINEER].copy()
    for _ in range(150):  # one more engineer a week
        st.pop_size[cohort] += 1
        stage8_qualifications_and_hiring(st)
    now = st.bldg_employed_by_prof[b, PROF_ENGINEER]
    return now - before, now / st.bldg_job_slots[b, PROF_ENGINEER]


def test_the_defect_is_still_there_when_off_and_gone_with_the_staffing_rule():
    for mode in ("", "cash"):
        got, _ = _bennu_engineers(mode)
        assert got.sum() == 150 and got[0] >= 0.95 * 150  # nearly every one of them to the first building
    for mode in ("staffing", "both"):
        got, filled = _bennu_engineers(mode)
        assert got.sum() == 150 and np.count_nonzero(got) > 1 and filled.max() - filled.min() < 0.05


# ------------------------------------------------------------------------------------------------ saves
@pytest.mark.parametrize("scenario,mode", [("scenario_2035", m) for m in MODES] + [("scenario_1957", "both"), ("scenario_1836", "both")])
def test_a_saved_game_goes_on_exactly_as_if_it_was_never_saved(scenario, mode, tmp_path, monkeypatch):
    core = _run(_core(mode, 777, scenario), 12)
    p = save_simulation(core, tmp_path / "s.sav")
    monkeypatch.setenv(sc.ENV_FLAG, "cash" if mode != "cash" else "both")  # the environment has no say in a running game
    back = load_simulation(p, experiment=context_of(core))
    assert back.state.m5b_staffing_cash == core.state.m5b_staffing_cash and back.get_state_hash() == core.get_state_hash()
    assert back.player_country_id == 0
    assert save_simulation(back, tmp_path / "t.sav").read_bytes() == p.read_bytes()
    assert _run(back, 12).get_state_hash() == _run(core, 12).get_state_hash()


def test_only_a_game_with_the_same_rules_opens_the_save(tmp_path):
    core = _core("both")
    p = save_simulation(core, tmp_path / "s.sav")
    before = p.read_bytes()
    normal = save_simulation(_core(""), tmp_path / "n.sav")
    for ctx in (None, NO_CONTEXT, *(context_of(_core(m)) for m in ("", "staffing", "cash")), context_of(_core("both", scenario="scenario_1957")),
                context_of(SimulationCore.load_scenario(S2035, m5b_power=True))):
        with pytest.raises(SaveLoadError, match="시험"):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before
    assert not sc.is_on(load_simulation(normal, experiment=context_of(core)).state)  # a normal save never gets the rules


def _damaged(p: Path, change) -> Path:
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    out = change(env)
    raw = out if isinstance(out, bytes) else msgpack.packb(env if out is None else out, use_bin_type=True)
    q = p.with_name("bad.sav")
    q.write_bytes(zstd.ZstdCompressor().compress(raw))
    return q


@pytest.mark.parametrize("change", [
    lambda e: e["state"],  # the bare block in a normal format-6 file
    lambda e: e.update(__save_format__=5202), lambda e: e.update(__save_format__=6), lambda e: e.update(__experiment__="x"),
    lambda e: e.update(__experiment_version__=2), lambda e: e.update(base_format=5), lambda e: e.update(scenario_id="scenario_1957"),
    lambda e: e.update(geo_map_id="other"), lambda e: e.update(player={"uid": 99, "code": "USA"}), lambda e: e.pop("player") and None,
    lambda e: e["state"]["m5b_staffing_cash"].update(version=2), lambda e: e["state"]["m5b_staffing_cash"].update(cash_hold=1),
    lambda e: e["state"]["m5b_staffing_cash"].update(staffing=False, cash_hold=False), lambda e: e["state"]["m5b_staffing_cash"].update(extra=1),
    lambda e: e["state"].update(m5b_power={"version": 1, "scenario_id": "scenario_2035"}),
    lambda e: bytes([0x80 | (len(e) + 1)]) + msgpack.packb("__save_format__") + msgpack.packb(5207) + msgpack.packb(e, use_bin_type=True)[1:],
], ids=["bare", "power_number", "normal_number", "tag", "version", "base", "scenario", "map", "player", "no_player", "block_version",
        "not_bool", "no_rule", "extra_key", "two_tests", "repeated_key"])
def test_a_damaged_save_is_refused(change, tmp_path):
    core = _core("both")
    with pytest.raises(SaveLoadError):
        load_simulation(_damaged(save_simulation(core, tmp_path / "s.sav"), change), experiment=context_of(core))


def test_the_game_window_restores_the_player_and_shows_the_notice(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel
    from game.ui.worker import SimWorker

    app = QApplication.instance() or QApplication([])
    core = _run(_core("both"), 2)
    core.set_player_country(3)
    p = str(save_simulation(core, tmp_path / "s.sav"))
    monkeypatch.delenv(sc.ENV_FLAG, raising=False)
    normal, said = SimWorker(str(S2035), 0), []
    normal.load_failed.connect(said.append)
    running = normal._core
    assert normal._try_load(p, 0, 1) is None and normal._core is running and sc.NAME in said[0]
    monkeypatch.setenv(sc.ENV_FLAG, "both")  # the way a player starts it
    on = SimWorker(str(S2035), 0)
    assert on._try_load(p, 0, 1) == 3 and on._core.get_state_hash() == core.get_state_hash()
    panel = RegionInspectorPanel()
    for c, text in ((core, "[시험] 기술자 고르게 배분 + 현금 부족 시설 임금 인상·배당 보류"), (running, "")):
        diff = build_state_diff(c, player_country_id=3)
        assert diff.power_rules == text
        panel.update_state(diff)
        panel.set_selected_region(diff.regions[0].region_id)
        assert ("[시험]" in panel._overview_lbl.text()) is bool(text)
    assert app is not None


# ------------------------------------------------------------------------------------------------ the comparison tool
@pytest.mark.parametrize("scenario,weeks", [("2035", 80), ("1957", 60), ("1836", 15)])
def test_watching_a_run_does_not_change_it_and_its_books_balance(scenario, weeks):
    meta, data = cmp.run(scenario, "both", 42, True, weeks, 5, scenario == "2035")
    assert meta["hash"][str(weeks)] == cmp.untraced_hash(scenario, "both", 42, True, weeks)
    err = meta["errors"]
    assert err["money"] < 1e-4 and err["goods"] < 1e-9 and err["facility_books"] < 1e-6 and err["household"] < 1e-9
    assert err["negative_stock"] == 0.0 and err["negative_cash"] == 0.0
    reg = data["reg"]
    assert reg.shape == (weeks // 5, len(meta["regions"]), len(cmp.REG)) and np.isfinite(reg).all()
    for name in ("f_sales", "f_wages_paid", "f_dividend", "hh_spent", "hh_wages"):  # the zero errors are not zeros of nothing
        assert reg[:, :, cmp.REG.index(name)].sum() > 0.0


def test_no_money_and_no_goods_are_told_apart():
    """Bennu's life support plant: once without cash beside a full ice store, once with cash beside an empty one."""
    seen = {}
    for case in ("cash", "stock"):
        core = _run(_core(""), 3, ai=False)
        st = core.state
        r = int(st.region_code_to_idx["neo_bennu"])
        b = int(next(i for i in np.flatnonzero(st.bldg_region_id == r) if st.bldg_in_good_ids[i, 0] == 49))
        for i in np.flatnonzero(st.bldg_region_id == r):
            if (st.bldg_out_good_ids[i] == 49).any():
                st.bldg_throttle[i] = 0.0  # no ice from the drill this week
        if case == "cash":
            st.bldg_cash_reserve[b] = 0.0
        else:
            st.region_stockpile[r, 2] = 0.0
        tr = cmp.Tracer(core, 1, True)
        restore = tr.wrap()
        try:
            tr.step()
        finally:
            restore()
        f = tr.fac_rows[0]
        row = f[f[:, cmp.FAC.index("uid")] == st.bldg_uid[b]][0]
        seen[case] = [float(row[cmp.FAC.index(n)]) for n in ("need", "units_no_cash", "units_no_stock")]
    need, cash, stock = seen["cash"]
    assert need > 0 and cash == pytest.approx(need) and stock == 0.0
    need, cash, stock = seen["stock"]
    assert need > 0 and cash == 0.0 and stock == pytest.approx(need)


def test_the_summary_tells_poverty_a_price_jump_and_an_empty_store_apart():
    fx = {n: i for i, n in enumerate(cmp.FAC)}

    def week(**k):
        return np.array([[k.get(n, 0.0) for n in cmp.FAC]])

    assert summary.split(week(need=8, ordered=2, received=2, units_no_cash=6), fx) == (6.0, 0.0, 0.0)
    assert summary.split(week(need=8, ordered=8, received=3, units_no_cash=5), fx) == (0.0, 5.0, 0.0)
    assert summary.split(week(need=8, ordered=8, received=3, units_no_stock=5), fx) == (0.0, 0.0, 5.0)


def test_the_fall_is_measured_from_the_settlements_own_peak():
    assert summary.fall(np.array([110.0, 200.0, 50.0, 300.0]), 100.0, 4) == (0.75, 3)
    assert summary.fall(np.array([110.0, 200.0, 50.0, 300.0]), 100.0, 2) == (0.0, 0)
    assert summary.fall(np.array([90.0]), 100.0, 1) == (pytest.approx(0.1), 1)  # the start counts as a peak


# ------------------------------------------------------------------------------------------------ the long runs
def _drop(mode: str, seed: int, ai: bool, weeks: int) -> dict[str, float]:
    """Each settlement's largest fall from its own earlier peak."""
    core = _core(mode, seed)
    s, peak, drop = core.state, 0.0, 0.0
    for _ in range(weeks):
        _run(core, 1, ai)
        pop = np.bincount(s.pop_region_id, weights=s.pop_size, minlength=len(s.region_id))
        peak = np.maximum(peak, pop)
        drop = np.maximum(drop, 1.0 - pop / np.maximum(peak, 1.0))
    space = [i for i in range(len(s.region_id)) if s.region_has_atmosphere[i] == 0]
    assert len(space) == 8
    return {str(s.region_idx_to_code[i]): float(drop[i]) for i in space}


def test_1300_weeks_without_ai_the_check_sees_the_defect_and_its_repair():
    base = _drop("", 42, False, 1300)
    assert base["neo_bennu"] == pytest.approx(0.237, abs=0.001) and max(v for k, v in base.items() if k != "neo_bennu") < 0.01
    for mode in ("staffing", "both"):
        assert max(_drop(mode, 42, False, 1300).values()) < 0.01, mode


@pytest.mark.slow
@pytest.mark.parametrize("mode,seed", [("staffing", 42), ("staffing", 777), ("staffing", 1000), ("both", 42), ("both", 777), ("both", 1000),
                                       ("both", 2), ("both", 7)])
def test_1300_weeks_with_ai_every_settlement_stays(mode, seed):
    assert max(_drop(mode, seed, True, 1300).values()) < 0.10


@pytest.mark.slow
@pytest.mark.parametrize("seed", [2, 7])
def test_1300_weeks_staffing_alone_loses_bennu_on_other_seeds(seed):
    """Seeds 42 / 777 / 1000 do not show it: candidate 0669c2a loses Bennu at week 1,088 (seed 2) and 1,238 (seed 7)."""
    assert _drop("staffing", seed, True, 1300)["neo_bennu"] == 1.0


@pytest.mark.slow
def test_1600_weeks_without_ai_staffing_alone_loses_bennu_and_both_rules_keep_it():
    """The known side effect of the staffing rule alone (week 1,515; main loses Bennu at 1,869), kept visible here."""
    assert _drop("staffing", 42, False, 1600)["neo_bennu"] == 1.0
    assert max(_drop("both", 42, False, 1600).values()) < 0.01


@pytest.mark.slow
def test_the_same_seed_gives_the_same_long_run():
    a, b = (_run(_core("both", 777), 1300).get_state_hash() for _ in range(2))
    assert a == b
