"""ETS-M45-CIVIL-SLICE: isolated 1836 relief grain procurement pilot (one country, one good, one civil service).

Everything runs on the real 1836 scenario through the real command path (SimulationCore commands, or the game
window's worker and region panel). The disaster, its timing and every coefficient are synthetic candidates
(relief_pilot.CANDIDATE_COEFF, TODO(balance)); nothing here is historical data.
"""

from __future__ import annotations

import copy
import time

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core.commands import CancelReliefOrderCommand, PlaceReliefOrderCommand
from game.core.constants import ESCROW_DELIVERED, ESCROW_LOST
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, ExperimentContext, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import relief_pilot as R

PRU = 4  # Prussia's row in the 1836 scenario (checked below by code)
QTY, CAP = 3000.0, 1000.0
FLOOD = int(R.CANDIDATE_COEFF["disaster_week_offset"])
# ETS-M45-CIVIL-LONGWAIT: relief is bought only from real surplus. Before the flood Prussia's grain is in structural
# deficit and its sources hold about 305~337 grain of real surplus at weeks 0~2 (measured), so an order of this
# size is bought in full at week 0: the positive control of order, transport and one settlement.
FIT = 300.0


def _no_protect(monkeypatch):
    """Switch the supply protection off (buy everything the sources can spare, as before ETS-M45-CIVIL-SUPPLY-PROTECT):
    for checks of other mechanics (display, release) and to show that the protection checks are not empty."""
    def allow_all(state, o, c, dst, week, remaining, possible):
        plan, _whys = R._plan(state, o, c, dst, remaining)
        return plan, possible, {"possible": possible, "surplus": possible, "allowed": possible,
                                "horizon": R.PROTECT_HORIZON_WEEKS, "projections": 0}
    monkeypatch.setattr(R, "protect_allowance", allow_all)


def _core(**kw) -> SimulationCore:
    core = SimulationCore.load_scenario("data/scenario_1836.json", relief_pilot=True, **kw)
    assert core.state.country_idx_to_code[PRU] == "PRU" and R.pilot_country(core.state) == PRU
    core.set_player_country(PRU)
    return core


def _posen(st) -> int:
    return list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)


def _step(core: SimulationCore) -> None:
    """One week through the engine; grain and money are conserved in every week (closed books)."""
    st = core.state
    g = R._good()
    gb, mb = float(st.snapshot_all_goods()[g]), st.total_system_money()
    prod, cons, lost = core.step_week_with_metrics()
    ga, ma = float(st.snapshot_all_goods()[g]), st.total_system_money()
    assert abs(ga - (gb + prod[R.GOOD_CODE] - cons[R.GOOD_CODE] - lost[R.GOOD_CODE])) < 1e-5
    assert abs(ma - mb - (st.tick_money_minted - st.tick_money_burned)) < 1e-4
    assert R.errors(st) == []


def _order(st) -> dict:
    return st.m45_relief["orders"][0]


def _fill_by_week(core, weeks, order_week=-1, qty=QTY, cap=CAP, monkeypatch=None):
    """Per week and per Prussian region: (pop grain allocated incl. relief, pop grain ordered), after the service."""
    st = core.state
    g = R._good()
    regs = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == PRU]
    rec: list[dict] = []
    orig = R.after_market

    def spy(state):
        if R._projecting(state):  # the supply-protection projection's own weeks are not the game's
            return orig(state)
        out = orig(state)
        row = {}
        for r in regs:
            p = np.nonzero(state.pop_region_id == r)[0]
            row[r] = (float(state.pop_alloc_good_qty[p, g].sum()), float(state.pop_order_good_qty[p, g].sum()))
        rec.append(row)
        return out

    monkeypatch.setattr(R, "after_market", spy)
    for w in range(weeks):
        if w == order_week:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), qty, cap)])
        _step(core)
    monkeypatch.setattr(R, "after_market", orig)
    return rec, regs


# ------------------------------------------------------------------------------------------------- default OFF
def test_off_by_default_nothing_added_and_command_refused(tmp_path):
    core = SimulationCore.load_scenario("data/scenario_1836.json")
    st = core.state
    assert st.m45_relief == {} and R.view(st) is None and context_of(core) == NO_CONTEXT
    ref = SimulationCore.load_scenario("data/scenario_1836.json")
    core.set_player_country(PRU)
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP), CancelReliefOrderCommand(PRU, 1)])
    core.step_week()
    ref.step_week()
    assert {r for _c, r in core.last_command_rejections} == {"M45_OFF"}
    assert st.compute_state_hash() == ref.state.compute_state_hash()
    p = save_simulation(core, tmp_path / "off.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert "m45_relief" not in payload and payload["__save_format__"] == 6


def test_switch_only_for_1836_and_never_with_other_experiments(monkeypatch):
    monkeypatch.setenv(R.ENV_FLAG, "1")
    for path in ("data/scenario_1957.json", "data/scenario_2035.json"):
        assert SimulationCore.load_scenario(path).state.m45_relief == {}  # the environment switch is ignored there
    with pytest.raises(R.ReliefPilotError):
        SimulationCore.load_scenario("data/scenario_2035.json", relief_pilot=True)
    monkeypatch.delenv(R.ENV_FLAG)
    with pytest.raises(R.ReliefPilotError, match="함께"):
        SimulationCore.load_scenario("data/scenario_1836.json", relief_pilot=True, farm_pilot=True)
    with pytest.raises(R.ReliefPilotError, match="함께"):
        SimulationCore.load_scenario("data/scenario_1836.json", relief_pilot=True, treaty_pilot=True)


# --------------------------------------------------------------------------------------- the success path
def test_prepositioned_order_delivers_settles_once_and_feeds_the_flood(monkeypatch):
    core = _core()
    st = core.state
    posen, sp = _posen(st), R._sp()
    code, det = R.place_block(st, PRU, PRU, posen, FIT, CAP)
    assert code == R.OK and det["budget"] <= det["available"]
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, FIT, CAP)])
    seen: list[float] = []
    orig = R.after_market

    def spy(state):
        if R._projecting(state):  # the supply-protection projection's own weeks are not the game's
            return orig(state)
        t0 = float(state.country_treasury[PRU])
        out = orig(state)
        seen.append(t0 - float(state.country_treasury[PRU]))
        return out

    monkeypatch.setattr(R, "after_market", spy)
    _step(core)  # week 0: order accepted, shipped from real surplus over leftover capacity
    monkeypatch.setattr(R, "after_market", orig)
    o = _order(st)
    assert o["dispatched"] == FIT and o["cargo"] and o["spent"] > 0.0 and o["settled"] == 0.0
    assert o["last_dispatch"]["protect"]["surplus"] >= FIT  # bought from real surplus, no check held it back
    assert seen == [pytest.approx(o["spent"])]  # the shipment took exactly the escrowed money from the treasury
    slots = [(cg["slot"], cg["cargo_id"], cg["money"]) for cg in o["cargo"]]
    stock_before_flood = None
    for w in range(1, 16):
        if w == FLOOD:
            stock_before_flood = float(st.region_stockpile[posen, sp])
        _step(core)
        if w == FLOOD:
            dis = st.m45_relief["disaster"]
            assert dis["struck"] and dis["week"] == FLOOD
            assert dis["destroyed"] == pytest.approx(0.75 * stock_before_flood)
            ls = o["last_service"]
            assert ls["week"] == FLOOD and ls["need"] > 500.0 and ls["served"] == pytest.approx(FIT)
    # settled exactly once per cargo, by the escrow, to the recorded private seller
    assert sorted(o["done_cargo"]) == sorted(cid for _s, cid, _m in slots)
    for s, cid, money in slots:
        assert int(st.escrow_cargo_id[s]) == cid and int(st.escrow_status[s]) == ESCROW_DELIVERED
    assert o["settled"] == pytest.approx(o["spent"]) and o["refunded"] == 0.0
    assert o["delivered"] == FIT and o["lost"] == 0.0
    assert o["served"] == pytest.approx(FIT) and o["returned"] == o["overflow"] == 0.0
    assert o["status"] == "closed" and o["released"] == pytest.approx(o["budget"] - o["spent"])
    kinds = [e["type"] for e in st.m45_relief["log"]]
    assert kinds.count("M45_DELIVERED") == len(slots) and "M45_LOST" not in kinds


def test_original_essential_supply_is_not_reduced(monkeypatch):
    """Relief is bought only from real surplus after the market, never while the normal resupply is on the way or
    another Prussian region is short: no Prussian region's pops get less grain than in the same run without it."""
    base, regs = _fill_by_week(_core(), 16, monkeypatch=monkeypatch)
    for order_week in (0, FLOOD):
        run, _ = _fill_by_week(_core(), 16, order_week=order_week, monkeypatch=monkeypatch)
        for w in range(16):
            for r in regs:
                fb = base[w][r][0] / base[w][r][1]
                fr = run[w][r][0] / run[w][r][1]
                assert fr >= fb - 1e-3, (order_week, w, r, fb, fr)
        posen = _posen(_core().state)
        if order_week == 0:  # pre-positioned relief covers the flood week the network cannot
            # (LONGWAIT: only the real surplus, 305 of the 3,000, is bought before the flood; measured +263)
            assert sum(run[w][posen][0] for w in range(16)) > sum(base[w][posen][0] for w in range(16)) + 250.0


def test_late_order_gives_nothing_until_grain_arrives_with_reason():
    core = _core()
    st = core.state
    for _ in range(FLOOD):
        _step(core)
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP)])
    _step(core)  # the flood week: unmet need, but nothing has arrived
    o = _order(st)
    assert o["last_service"]["need"] > 500.0 and o["last_service"]["served"] == 0.0
    # ETS-M45-CIVIL-FINALFIX: nothing was bought yet (the ordinary refill is on its way), so the reason is "nothing
    # bought and sent yet", not "not arrived" (that is kept for relief cargo really on its way)
    assert o["last_service"]["why"] == "NOT_BOUGHT" and o["stock"] == 0.0 and o["served"] == 0.0
    assert o["last_dispatch"]["why"] == "NORMAL_EN_ROUTE" and o["dispatched"] == 0.0 and o["spent"] == 0.0
    assert "사서 보낸 구호 곡물 없음" in R.why_text(o["last_service"]["why"])


def test_short_capacity_serves_only_the_reserved_capacity():
    core = _core()
    st = core.state
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, 300.0)])
    for _ in range(FLOOD + 1):
        _step(core)
    ls = _order(st)["last_service"]
    assert ls["need"] > 500.0 and ls["served"] == pytest.approx(300.0) and ls["why"] == "CAPACITY"
    assert ls["short"] == pytest.approx(ls["need"] - 300.0)


# ---------------------------------------------------------------------------------- refusals change nothing
def _refused_week(cmds, player=PRU):
    core, ref = _core(), _core()
    core.set_player_country(player)
    core.enqueue_commands(cmds)
    core.step_week()
    ref.step_week()
    assert core.state.compute_state_hash() == ref.state.compute_state_hash()
    return [r for _c, r in core.last_command_rejections]


def test_no_authority_no_jurisdiction_no_disaster_refused_unchanged():
    st = _core().state
    posen = _posen(st)
    foreign = next(r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) != PRU)
    brandenburg = list(st.region_idx_to_code).index("hist1836.PRU_BRANDENBURG")
    fra = list(st.country_idx_to_code).index("FRA")
    assert _refused_week([PlaceReliefOrderCommand(PRU, foreign, QTY, CAP)]) == ["M45_NOT_JURISDICTION"]
    assert _refused_week([PlaceReliefOrderCommand(PRU, brandenburg, QTY, CAP)]) == ["M45_NO_DISASTER"]
    # the player governs France: Prussia's order is not the player's, France has no pilot
    assert _refused_week([PlaceReliefOrderCommand(PRU, posen, QTY, CAP)], player=fra) == ["M45_NOT_PLAYER"]
    assert _refused_week([PlaceReliefOrderCommand(fra, posen, QTY, CAP)], player=fra) == ["M45_OTHER_COUNTRY"]
    assert _refused_week([PlaceReliefOrderCommand(PRU, posen, 0.0, CAP),
                          PlaceReliefOrderCommand(PRU, posen, QTY, 5000.0),
                          CancelReliefOrderCommand(PRU, 1)]) == ["M45_BAD_QTY", "M45_BAD_CAPACITY",
                                                                 "M45_NOT_CANCELLABLE"]
    assert "무권한" in R.REASON_KO["M45_NOT_PLAYER"] and "무권한" in R.REASON_KO["M45_NOT_JURISDICTION"]


def test_no_funds_with_the_real_treasury_refused_unchanged():
    st = _core().state
    code, det = R.place_block(st, PRU, PRU, _posen(st), 80000.0, CAP)
    assert code == "M45_NO_FUNDS" and det["budget"] > float(st.country_treasury[PRU]) == det["available"]
    assert _refused_week([PlaceReliefOrderCommand(PRU, _posen(st), 80000.0, CAP)]) == ["M45_NO_FUNDS"]
    assert "무재원" in R.REASON_KO["M45_NO_FUNDS"]


def test_second_order_while_one_is_open_is_refused_and_budget_stays_earmarked():
    core, ref = _core(), _core()
    posen = _posen(core.state)
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, QTY, CAP), PlaceReliefOrderCommand(PRU, posen, QTY, CAP)])
    ref.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, QTY, CAP)])
    core.step_week()
    ref.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M45_ORDER_OPEN"]
    assert core.state.compute_state_hash() == ref.state.compute_state_hash()
    assert len(core.state.m45_relief["orders"]) == 1


# ------------------------------------------------------------------------------- non-delivery and cancel
def test_blockade_loses_the_cargo_refunds_the_buyer_and_pays_no_seller():
    core = _core()
    st = core.state
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), FIT, CAP)])
    _step(core)
    o = _order(st)
    cargo = [dict(cg) for cg in o["cargo"]]
    loss0 = float(st.country_loss_account[PRU])
    # synthetic test blockade (not a game event): every edge on the relief cargo's paths closes
    for cg in cargo:
        for e in st.escrow_path_edges[cg["slot"]]:
            if e >= 0:
                st.edge_capacity_max[int(e)] = 0.0
    for _ in range(FLOOD):
        _step(core)
    assert o["lost"] == FIT and o["delivered"] == 0.0 and o["settled"] == 0.0
    assert o["refunded"] == pytest.approx(o["spent"]) and o["stock"] == 0.0 and o["served"] == 0.0
    assert all(int(st.escrow_status[cg["slot"]]) == ESCROW_LOST for cg in cargo)
    assert float(st.country_loss_account[PRU]) - loss0 == pytest.approx(o["spent"])  # recorded loss of the origin
    assert o["status"] == "closed"
    assert any(e["type"] == "M45_LOST" and "봉쇄" in R.why_text(e["why"]) for e in st.m45_relief["log"])


def test_cancel_before_any_shipment_releases_everything_without_settlement():
    core, ref = _core(), _core()
    posen = _posen(core.state)
    for c in (core, ref):
        for _ in range(FLOOD):
            c.step_week()
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, QTY, CAP)])
    core.step_week()  # flood week: the order waits (normal resupply on the way)
    ref.step_week()
    o = _order(core.state)
    assert o["dispatched"] == 0.0 and o["dispatch_open"]
    core.enqueue_commands([CancelReliefOrderCommand(PRU, int(o["id"]))])
    ref.step_week()
    core.step_week()
    assert o["status"] == "closed" and o["close_reason"] == "CANCELLED"
    assert o["released"] == pytest.approx(o["budget"]) and o["spent"] == o["settled"] == o["refunded"] == 0.0
    assert float(core.state.country_treasury[PRU]) == float(ref.state.country_treasury[PRU])
    assert R.available_budget(core.state, PRU) == float(core.state.country_treasury[PRU])
    core.enqueue_commands([CancelReliefOrderCommand(PRU, int(o["id"]))])  # re-entry: nothing to cancel twice
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M45_NOT_CANCELLABLE"]


# --------------------------------------------------------------------------------------------- save / load
@pytest.mark.parametrize("save_week", [1, FLOOD + 2])
def test_save_and_resume_continues_identically_without_double_payment(tmp_path, save_week):
    """(LONGWAIT: the 300 bought in full, given out 100 a week, so relief stock is still held after the flood.)"""
    a, b = _core(), _core()
    for c in (a, b):
        c.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(c.state), FIT, 100.0)])
    for _ in range(save_week):
        _step(a)
        _step(b)
    if save_week == 1:
        assert _order(a.state)["cargo"]  # cargo still on the way when saved
    else:
        assert _order(a.state)["stock"] > 0.0  # relief stock held when saved
    p = save_simulation(a, tmp_path / "mid.sav")
    c = load_simulation(p, experiment=context_of(b))
    assert c.player_country_id == PRU and c.state.compute_state_hash() == a.state.compute_state_hash()
    for _ in range(16 - save_week):
        _step(a)
        _step(c)
        assert c.state.compute_state_hash() == a.state.compute_state_hash()
    o = _order(c.state)
    assert len(set(o["done_cargo"])) == len(o["done_cargo"]) and o["settled"] == pytest.approx(o["spent"])
    assert o["status"] == "closed"


def _env(path):
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path, env):
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return path


def test_damaged_or_foreign_saves_are_refused(tmp_path):
    a = _core()
    a.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(a.state), QTY, CAP)])
    _step(a)
    p = save_simulation(a, tmp_path / "on.sav")
    ctx = context_of(a)
    env = _env(p)
    assert env["__save_format__"] == R.EXPERIMENT_SAVE_FORMAT and env["__experiment__"] == R.EXPERIMENT_TAG
    # an OFF session and another experiment's session never open it
    with pytest.raises(SaveLoadError, match="구호 조달 시험판 저장"):
        load_simulation(p)
    with pytest.raises(SaveLoadError, match="구호 조달 시험판 저장"):
        load_simulation(p, experiment=ExperimentContext(True, "scenario_1836", ctx.geo_map_id, "m43c_farm"))
    # a cargo already marked settled while still on the way: refused (it would be paid twice)
    bad = _env(p)
    o = bad["state"]["m45_relief"]["orders"][0]
    o["done_cargo"].append(o["cargo"][0]["cargo_id"])
    with pytest.raises(SaveLoadError, match="이중 정산"):
        load_simulation(_write(tmp_path / "dup.sav", bad), experiment=ctx)
    # cargo money changed against the escrow ledger: refused
    bad = _env(p)
    bad["state"]["m45_relief"]["orders"][0]["cargo"][0]["money"] += 1.0
    with pytest.raises(SaveLoadError, match="운송 장부"):
        load_simulation(_write(tmp_path / "money.sav", bad), experiment=ctx)
    # the relief block inside a plain format-6 save: never opened
    plain = _env(p)["state"]
    with pytest.raises(SaveLoadError, match="다른 저장 형식"):
        load_simulation(_write(tmp_path / "plain.sav", plain), experiment=ctx)
    assert load_simulation(p, experiment=ctx).state.compute_state_hash() == a.state.compute_state_hash()


# ------------------------------------------------------------------------------------- game window entry point
def _window(monkeypatch, on: bool, player: int = PRU):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if on:
        monkeypatch.setenv(R.ENV_FLAG, "1")
    else:
        monkeypatch.delenv(R.ENV_FLAG, raising=False)
    from game.ui.main_window import MainWindow

    return MainWindow("data/scenario_1836.json", player_country_id=player, start_worker=False)


def _wait(app, cond, secs=60.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


def test_real_window_order_refusals_save_resume_and_service(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    try:
        worker = w.worker
        st = worker._core.state
        posen = _posen(st)
        msgs: list[str] = []
        worker.status_message.connect(msgs.append)
        w._on_state_diff(worker.request_initial_snapshot())  # the opening screen, week 0 (grain price 20)
        ri = w.region_inspector
        ri.set_selected_region(posen)
        assert ri.relief_tab_visible() and "홍수 예보" in ri.relief_text()
        # no funds: the player asks for more than the treasury can earmark at this week's price
        ri._relief_qty.setValue(80000.0)
        ri._btn_relief_order.click()
        # no authority: a region Prussia does not govern
        foreign = next(r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) != PRU)
        ri.set_selected_region(foreign)
        ri._relief_qty.setValue(QTY)
        ri._btn_relief_order.click()
        w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        assert any("구호 조달 명령 거부" in m and "무재원" in m for m in msgs)
        assert any("구호 조달 명령 거부" in m and "무권한" in m for m in msgs)
        assert st.m45_relief["orders"] == []
        # the real order for Posen
        ri.set_selected_region(posen)
        ri._relief_qty.setValue(FIT)  # LONGWAIT: an order the real surplus covers
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        assert "발주 1" in ri.relief_text() and f"출고 {FIT:,.0f}" in ri.relief_text()
        # save through the worker's own thread loop (cargo on the way), play on through the flood
        path = tmp_path / "relief_mid.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        worker.stop()
        _wait(app, lambda: worker.isFinished())
        h_saved = worker._core.state.compute_state_hash()
        weeks = FLOOD + 3 - int(worker._core.state.current_week)

        def play():
            diff = None
            for _ in range(weeks):
                diff = worker._execute_one_week(True, 1, PRU)
            w._on_state_diff(diff)
            return diff, worker._core.state.compute_state_hash()

        diff, h_straight = play()
        st = worker._core.state
        o = _order(st)
        assert o["delivered"] == FIT and o["settled"] == pytest.approx(o["spent"])
        assert int(st.m45_relief["disaster"]["week"]) == FLOOD and o["served"] == pytest.approx(FIT)
        ri.set_selected_region(posen)
        assert "급식 제공" in ri.relief_text() and "홍수 발생" in ri.relief_text()
        served = o["served"]
        # load the mid-game save in the same window (the worker's load path) and play the same weeks again
        worker._stop_requested = False
        worker.start()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        _wait(app, lambda: worker.isFinished())
        assert worker._core.state.compute_state_hash() == h_saved and worker.player_country_id == PRU
        diff, h_resumed = play()
        assert h_resumed == h_straight  # same progress after save / restore
        o = _order(worker._core.state)
        assert o["served"] == served and len(set(o["done_cargo"])) == len(o["done_cargo"])
        assert o["settled"] == pytest.approx(o["spent"])  # each cargo paid once, never again after the reload
    finally:
        w.close()


def test_real_window_without_switch_has_no_relief_tab(monkeypatch):
    w = _window(monkeypatch, on=False)
    try:
        w._on_state_diff(w.worker._execute_one_week(True, 1, PRU))
        assert not w.region_inspector.relief_tab_visible()
        assert w.worker._core.state.m45_relief == {}
    finally:
        w.close()


# ------------------------------------------------------------------------- ETS-M45-CIVIL-SLICE-FIX (Codex Windows)
def _posen_received(weeks, order=None):
    """Per week: grain the flooded people received (market + relief) after the service and what they asked for,
    and the region's ordinary reorder after stage 3."""
    core = _core()
    st = core.state
    g, posen = R._good(), _posen(st)
    rec: list[float] = []
    reorder: list[float] = []
    orig_m, orig_o = R.after_market, R.after_orders

    def spy_o(state):
        if R._projecting(state):  # the supply-protection projection's own weeks are not the game's
            return orig_o(state)
        out = orig_o(state)
        reorder.append(float(state.region_reorder_req[posen, R._sp()]))
        return out

    def spy_m(state):
        if R._projecting(state):  # the supply-protection projection's own weeks are not the game's
            return orig_m(state)
        out = orig_m(state)
        p = np.nonzero(state.pop_region_id == posen)[0]
        rec.append((float(state.pop_alloc_good_qty[p, g].sum()), float(state.pop_order_good_qty[p, g].sum())))
        return out

    R.after_market, R.after_orders = spy_m, spy_o
    try:
        for w in range(weeks):
            if order is not None and w == order[2]:
                core.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, order[0], order[1])])
            _step(core)
    finally:
        R.after_market, R.after_orders = orig_m, orig_o
    return rec, reorder, core


def test_fix_p1_undistributable_relief_stock_does_not_stop_the_ordinary_resupply():
    """Codex Windows P1: 10,000 relief grain ordered at week 0 with 300 a week of distribution used to count as
    available supply, so the ordinary auto-reorder asked for nothing after the flood and the flooded people got
    300 in week 5 instead of the 840.49 they get without any order. Relief that cannot be given out now must not
    stand in for the ordinary resupply: every week the people get at least what they get without the order."""
    base, base_req, _ = _posen_received(16)
    run, run_req, core = _posen_received(16, (10000.0, 300.0, 0))
    assert base[FLOOD + 1][0] == pytest.approx(840.49, abs=0.01)  # the no-order figure Codex measured
    assert run[FLOOD + 1][0] >= base[FLOOD + 1][0] - 1e-3
    for w in range(16):  # the share of their grain demand filled (the same measure as the essential-supply test)
        assert run[w][0] / run[w][1] >= base[w][0] / base[w][1] - 1e-3, (w, base[w], run[w])
    # ETS-M45-CIVIL-SUPPLY-PROTECT: of the 10,000 only what leaves every region's people as well off is bought
    # (2,812 at week 0, then wait); that is less than the 300 a week can give out while the reorder point lasts,
    # so nothing is held back from the people and the ordinary reorder of the flooded region runs as without the
    # order (the stoppage Codex found cannot come back). The release of undistributable held relief is checked
    # with an order that is bought in full (test_supply_protect_held_relief_beyond_the_capacity_is_released).
    st = core.state
    o = _order(st)
    need = run[FLOOD][1]
    cover = 300.0 * 0.25 * float(st.region_stockpile_max[_posen(st), R._sp()]) / need
    assert 1.0 <= o["dispatched"] < 10000.0 and o["delivered"] == o["dispatched"] < cover
    assert not [e for e in st.m45_relief["log"] if e["type"] == "M45_STOCK_RETURNED" and e["why"] == "RELEASED"]
    assert base[FLOOD][0] == 0.0 and run[FLOOD][0] >= 300.0 - 1e-6  # the flood week: relief feeds 300
    assert base_req[FLOOD] > 0.0 and run_req[FLOOD] > 0.0  # the ordinary resupply is asked for, as without it
    assert o["delivered"] == pytest.approx(o["served"] + o["returned"] + o["overflow"] + o["stock"])
    assert o["settled"] == pytest.approx(o["spent"]) and R.errors(core.state) == []
    assert "배급 용량으로 다 나눠 줄 수 없는 구호 재고" in R.why_text("RELEASED")


@pytest.mark.parametrize("qty", [3000.0, 30000.0, 60000.0])
def test_fix_p1_short_capacity_never_leaves_the_flooded_people_worse_off(qty):
    """The same at any order size with a weekly distribution (300) below the people's weekly need."""
    base, _, _ = _posen_received(16)
    run, _, core = _posen_received(16, (qty, 300.0, 0))
    for w in range(16):
        assert run[w][0] / run[w][1] >= base[w][0] / base[w][1] - 1e-3, (qty, w, base[w], run[w])
    assert R.errors(core.state) == []


def test_fix_p1_relief_cover_counts_only_what_can_really_be_given_out():
    """The rule itself: held relief covers the people only at min(reserved capacity, real weekly need) a week for
    the weeks the reorder point stands for; with enough capacity it covers fully, as before."""
    point, need = 15686.0, 840.0
    o = {"stock": 9700.0, "capacity": 300.0}
    assert R.relief_cover(o, need, point) == pytest.approx(300.0 * point / need)  # 5,602: not 9,700
    o = {"stock": 3000.0, "capacity": 1000.0}
    assert R.relief_cover(o, need, point) == 3000.0  # capacity covers the need: all of it, as before the fix
    o = {"stock": 30000.0, "capacity": 2000.0}
    assert R.relief_cover(o, need, point) == pytest.approx(point)
    o = {"stock": 500.0, "capacity": 300.0}
    assert R.relief_cover(o, 0.0, point) == 300.0  # no need this week: one week's capacity


def test_fix_p2_storage_overflow_is_shown_in_the_tab_and_the_alert(monkeypatch):
    """Codex Windows P2: 60,000 arriving at Posen leaves 25,430.89 over the storage limit in the ledger; the relief
    tab and the arrival alert show the same figure. (Since SUPPLY-PROTECT / LONGWAIT 60,000 is not bought at week 0;
    the display is checked with the protection switched off, the same ledger and display code.)"""
    _no_protect(monkeypatch)
    w = _window(monkeypatch, on=True)
    try:
        worker = w.worker
        st = worker._core.state
        posen = _posen(st)
        w._on_state_diff(worker.request_initial_snapshot())  # week 0, as Codex ordered it
        ri = w.region_inspector
        ri.set_selected_region(posen)
        ri._relief_qty.setValue(60000.0)
        ri._relief_cap.setValue(2000.0)
        ri._btn_relief_order.click()
        alerts: list[str] = []
        for _ in range(4):
            d = worker._execute_one_week(True, 1, PRU)
            alerts.extend(a.message for a in d.alerts)
            w._on_state_diff(d)
        o = _order(worker._core.state)
        assert o["delivered"] == 60000.0 and o["overflow"] == pytest.approx(25430.89, abs=0.01)
        ri.set_selected_region(posen)
        shown = f"창고 한도 초과 소실 {o['overflow']:,.2f}"
        assert shown == "창고 한도 초과 소실 25,430.89" and shown in ri.relief_text()
        # each arrival alert carries that cargo's part of the ledger figure; together they make the ledger's total
        arrivals = [e for e in worker._core.state.m45_relief["log"] if e["type"] == "M45_DELIVERED"]
        parts = [e["qty"] - e["stored"] for e in arrivals]
        assert sum(parts) == pytest.approx(o["overflow"])
        for part in parts:
            if part > 0.0:
                assert any(f"창고 한도 초과 소실 {part:,.2f}" in a and R.EVENT_KO["M45_DELIVERED"] in a for a in alerts)
    finally:
        w.close()


_LAYOUT_SCRIPT = r'''
import sys
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
from game.ui.main_window import MainWindow
from game.economy import relief_pilot as R
w = MainWindow("data/scenario_1836.json", player_country_id=4, start_worker=False)
w.showMaximized() if sys.argv[1] == "max" else w.show()
wk = w.worker
st = wk._core.state
posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
for _ in range(4):
    d = wk._execute_one_week(True, 1, 4)
w._on_state_diff(d)
ri = w.region_inspector
ri.set_selected_region(posen)
ri._relief_qty.setValue(3000.0)
for i in range(4):  # order, then cancel it the next week, three times; the fourth order stays
    ri._btn_relief_order.click()
    w._on_state_diff(wk._execute_one_week(True, 1, 4))
    ri.set_selected_region(posen)
    if i < 3:
        ri._btn_relief_cancel.click()
        w._on_state_diff(wk._execute_one_week(True, 1, 4))
        ri.set_selected_region(posen)
ri._tabs.setCurrentIndex(ri._relief_tab_index)
for _ in range(5):
    app.processEvents()
orders = [(o["id"], o["status"], o["last_service"]["why"]) for o in st.m45_relief["orders"]]
lbl = ri._relief_lbl
area = getattr(ri, "_relief_scroll", None)
port = area.viewport() if area is not None else ri._tabs.currentWidget()
top = lbl.mapTo(port, QPoint(0, 0)).y()
hist = getattr(ri, "_relief_hist_lbl", None)
print(repr((w.devicePixelRatioF(), orders, top, top + lbl.height(), port.height(), lbl.text(),
            hist.text() if hist is not None else "", hist.mapTo(port, QPoint(0, 0)).y() if hist is not None else -1)))
w.close()
'''


@pytest.mark.parametrize("scale_factor,mode", [("1.25", "normal"), ("1", "normal"), ("1.25", "max")])
def test_fix_p2_current_order_and_reason_come_first_and_are_not_cut(scale_factor, mode):
    """Codex Windows P2: in the default window at 125 %, after three cancelled orders the fourth order's state and
    its reason were cut off below the earlier orders. The current order and its reasons now come first, wholly
    inside the visible area without scrolling; the past orders are a separate history below. (ETS-M45-CIVIL-FINALFIX:
    the fourth order has bought nothing yet, so its reason is "nothing bought and sent yet", not "not arrived".)"""
    import ast
    import os
    import subprocess
    import sys

    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale_factor, **{R.ENV_FLAG: "1"})
    r = subprocess.run([sys.executable, "-c", _LAYOUT_SCRIPT, mode], capture_output=True, text=True, env=env,
                       timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    dpr, orders, top, bottom, port_h, cur, hist, hist_top = ast.literal_eval(r.stdout.strip().splitlines()[-1])
    assert dpr == float(scale_factor)
    assert [(i, s) for i, s, _ in orders] == [(1, "closed"), (2, "closed"), (3, "closed"), (4, "open")]
    assert orders[3][2] == "NOT_BOUGHT"
    assert "<b>현재 발주</b>" in cur and "발주 4</b> [진행 중" in cur and R.why_text("NOT_BOUGHT") in cur
    assert "발주 1</b>" not in cur and "발주 3</b>" not in cur  # the past is not in front of the current order
    assert 0 <= top and bottom <= port_h, (top, bottom, port_h)  # wholly visible without scrolling
    assert "지난 발주 기록" in hist and hist.index("발주 3</b>") < hist.index("발주 2</b>") < hist.index("발주 1</b>")
    assert hist_top >= bottom


# ------------------------------------------------------------- ETS-M45-CIVIL-SUPPLY-PROTECT (user decision, 08:38 KST)
def _prussia_fills(order=None, weeks=30, core=None):
    """Per week and per Prussian region: (grain the people received incl. relief, grain they asked for), at the end
    of the week (the same figures the relief service leaves; checked equal)."""
    core = core or _core()
    st = core.state
    g = R._good()
    regs = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == PRU]
    rec: list[dict] = []
    for w in range(weeks):
        if order is not None and w == order[2]:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), order[0], order[1])])
        _step(core)
        row = {}
        for r in regs:
            p = np.nonzero((st.pop_region_id == r) & (st.pop_size > 0))[0]
            row[r] = (float(st.pop_alloc_good_qty[p, g].sum()), float(st.pop_order_good_qty[p, g].sum()))
        rec.append(row)
    return rec, regs, core


_BASE_FILLS: list = []


def _base_fills():
    if not _BASE_FILLS:
        _BASE_FILLS.append(_prussia_fills()[0])
    return _BASE_FILLS[0]


def _falls(base, run, skip=-1):
    """[(fall of the weekly fill ratio, week, region)] where the run is worse than no order by more than 0.1 %p."""
    out = []
    for w in range(len(base)):
        for r, (a, n) in run[w].items():
            if r == skip:
                continue
            ba, bn = base[w][r]
            f = (ba / bn if bn > 0 else 1.0) - (a / n if n > 0 else 1.0)
            if f > 1e-3:
                out.append((f, w, r))
    return out


@pytest.mark.parametrize("cap", [300.0, 1000.0, 2000.0])
@pytest.mark.parametrize("order_week", [0, 1, 2])
def test_supply_protect_large_orders_leave_no_prussian_region_worse_off(order_week, cap):
    """The independent review: 10,000 ordered at week 0~2 cut other Prussian regions' grain by up to 25.49 %p in
    33 region-weeks of 30. Other regions' essential supply and the existing commitments now come first: over the
    30 weeks no Prussian region's people get a smaller share of their grain need than without the order, and the
    flooded people get more. (LONGWAIT: only the real surplus is bought, 305~337; measured +263~+296.)"""
    base = _base_fills()
    run, regs, core = _prussia_fills((10000.0, cap, order_week))
    posen = _posen(core.state)
    assert _falls(base, run) == []  # every Prussian region, Posen included, every week
    got = sum(run[w][posen][0] for w in range(30))
    assert got > sum(base[w][posen][0] for w in range(30)) + 250.0  # relief really fed the flooded people
    assert run[FLOOD][posen][0] >= 300.0 - 1e-6 and base[FLOOD][posen][0] == 0.0
    o = _order(core.state)
    assert 1.0 <= o["dispatched"] < 10000.0  # only part of the order could be bought without taking from others
    held = [e for e in core.state.m45_relief["log"] if e["type"] == "M45_DISPATCH_HELD"]
    assert held and {e["why"] for e in held} <= {"PROTECT_PARTIAL", "PROTECT_WAIT"}
    assert o["settled"] + o["refunded"] == pytest.approx(o["spent"]) and R.errors(core.state) == []


def test_supply_protect_without_the_rule_the_same_order_takes_from_other_regions(monkeypatch):
    """The check above is not empty: buying as before (everything the sources can spare) with the same order
    leaves other regions' people worse off, as the independent review measured (33 region-weeks, 25.49 %p)."""
    _no_protect(monkeypatch)
    run, regs, core = _prussia_fills((10000.0, 300.0, 0))
    falls = _falls(_base_fills(), run, skip=_posen(core.state))
    assert len(falls) == 33 and max(falls)[0] == pytest.approx(0.2549, abs=1e-4)
    assert _order(core.state)["dispatched"] == 10000.0


def test_supply_protect_held_relief_beyond_the_capacity_is_released(monkeypatch):
    """An order bought in full (30,000 at week 0) still keeps FIX P1: at the flood what the 300 a week cannot give
    out goes back to the regional stockpile, so the people are fed and no reorder is needed. (Since LONGWAIT the
    protection buys only the real surplus at week 0; the release is checked with it switched off.)"""
    _no_protect(monkeypatch)
    base, _, _ = _posen_received(16)
    run, run_req, core = _posen_received(16, (30000.0, 300.0, 0))
    for w in range(16):
        assert run[w][0] / run[w][1] >= base[w][0] / base[w][1] - 1e-3, (w, base[w], run[w])
    st = core.state
    o = _order(st)
    assert o["dispatched"] == 30000.0 and o["last_dispatch"]["protect"]["allowed"] == 30000.0
    released = [e for e in st.m45_relief["log"] if e["type"] == "M45_STOCK_RETURNED" and e["why"] == "RELEASED"]
    kept = 300.0 * 0.25 * float(st.region_stockpile_max[_posen(st), R._sp()]) / run[FLOOD][1]
    assert [e["week"] for e in released] == [FLOOD]
    assert released[0]["returned"] == pytest.approx(30000.0 - kept, rel=1e-6)  # 24,389.29 back to the stockpile
    assert run[FLOOD][0] == pytest.approx(run[FLOOD][1]) and sum(run_req) == 0.0
    assert R.errors(st) == []


def test_supply_protect_partial_and_wait_reasons_with_the_engine_numbers():
    """The purchase decision is recorded and shown: part bought (with what was possible, what was allowed, and what
    a larger purchase would have done to whom), then waiting; one alert per change of reason, not every week."""
    core = _core()
    st = core.state
    posen = _posen(st)
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, 10000.0, 300.0)])
    _step(core)
    o = _order(st)
    ld = o["last_dispatch"]
    pr = ld["protect"]
    assert ld["why"] == "PROTECT_PARTIAL" and pr["possible"] == 10000.0 and 1.0 <= pr["allowed"] < 10000.0
    assert ld["shipped"] == pr["allowed"] == o["dispatched"] and pr["horizon"] == R.PROTECT_HORIZON_WEEKS
    assert pr["blocked_qty"] > pr["allowed"] and pr["fall"] > R.PROTECT_TOLERANCE
    assert int(st.region_owner_country_id[R.region_row(st, pr["fall_region_uid"])]) == PRU
    for _ in range(3):
        _step(core)
        assert o["last_dispatch"]["why"] == "PROTECT_WAIT" and o["last_dispatch"]["shipped"] == 0.0
    held = [(e["week"], e["why"]) for e in st.m45_relief["log"] if e["type"] == "M45_DISPATCH_HELD"]
    assert held == [(0, "PROTECT_PARTIAL"), (1, "PROTECT_WAIT")]
    v = R.view(st)
    ov = v.orders[0]
    now = o["last_dispatch"]["protect"]  # the latest decision (waiting): what is left of the order, none allowed
    assert ov.last_possible == now["possible"] == 10000.0 - o["dispatched"] and ov.last_allowed == 0.0
    assert ov.protect_region_name
    from game.ui.panels.region_inspector import relief_status_text

    text = relief_status_text(v, posen, int(st.current_week))
    # ETS-M45-CIVIL-FINALFIX: the last week kept the wait of an earlier full check: its numbers carry that week
    assert ov.protect_reused_weeks >= 1 and 0 <= ov.protect_checked_week < ov.last_dispatch_week
    assert R.why_text("PROTECT_WAIT") in text
    assert f"공급 보호 판정({R.PROTECT_HORIZON_WEEKS}주 앞 계산, {ov.protect_checked_week}주 계산값)" in text
    assert f"(실제 잉여·부족분은 {ov.protect_checked_week}주 계산값)" in text
    assert f"{ov.protect_region_name} {ov.protect_week}주 주민 곡물 충족률 −{ov.protect_fall * 100:.2f}%p" in text


def test_supply_protect_projection_never_touches_the_game():
    """The projection runs on copies: two identical games stay identical, no copy is kept after the week, and
    without this week's copy nothing is bought (fail closed)."""
    a, b = _core(), _core()
    for c in (a, b):
        c.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(c.state), 10000.0, 300.0)])
    for _ in range(3):
        _step(a)
        _step(b)
        assert a.state.compute_state_hash() == b.state.compute_state_hash()
        assert id(a.state) not in R._WEEK_COPY and id(b.state) not in R._WEEK_COPY
    h = a.state.compute_state_hash()
    o = _order(a.state)
    plan, allowed, info = R.protect_allowance(a.state, o, PRU, _posen(a.state), int(a.state.current_week),
                                              10000.0 - o["dispatched"], 500.0)
    assert plan == [] and allowed == 0.0 and info["unchecked"] and a.state.compute_state_hash() == h
    assert "공급 보호 계산을 할 수 없어" in R.why_text("PROTECT_UNCHECKED")


def test_supply_protect_worst_fall_measure():
    need = np.array([[100.0, 50.0, 0.0], [100.0, 50.0, 10.0]])
    base = (need, np.array([[100.0, 50.0, 0.0], [90.0, 50.0, 10.0]]))
    run = (need, np.array([[100.0, 40.0, 0.0], [90.0, 50.0, 9.0]]))
    assert R._worst_fall(base, run) == (pytest.approx(0.2), 0, 1)  # 50/50 -> 40/50; no need counts as fed
    assert R._worst_fall(base, base)[0] == 0.0


@pytest.mark.parametrize("save_week", [2, FLOOD + 2])
def test_supply_protect_save_and_resume_while_waiting(tmp_path, save_week):
    """Saved while the order waits for other regions' supply, the resumed game decides and continues identically."""
    a, b = _core(), _core()
    for c in (a, b):
        c.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(c.state), 10000.0, 300.0)])
    for _ in range(save_week):
        _step(a)
        _step(b)
    assert _order(a.state)["dispatch_open"] and 0.0 < _order(a.state)["dispatched"] < 10000.0
    p = save_simulation(a, tmp_path / "wait.sav")
    c = load_simulation(p, experiment=context_of(b))
    assert c.state.compute_state_hash() == a.state.compute_state_hash()
    for _ in range(12 - save_week):
        _step(a)
        _step(c)
        assert c.state.compute_state_hash() == a.state.compute_state_hash()
    o = _order(c.state)
    assert len(set(o["done_cargo"])) == len(o["done_cargo"]) and o["settled"] == pytest.approx(o["spent"])


def test_supply_protect_real_window_shows_the_partial_and_waiting_order(monkeypatch):
    """Through the real game window (worker thread path, panel buttons): 10,000 at 300 ordered at week 0 is bought
    only in part, the tab shows why and with which numbers, the alert says the same, and the order is kept open."""
    w = _window(monkeypatch, on=True)
    try:
        worker = w.worker
        st = worker._core.state
        posen = _posen(st)
        w._on_state_diff(worker.request_initial_snapshot())
        ri = w.region_inspector
        ri.set_selected_region(posen)
        ri._relief_qty.setValue(10000.0)
        ri._relief_cap.setValue(300.0)
        ri._btn_relief_order.click()
        alerts: list[str] = []
        for _ in range(2):
            d = worker._execute_one_week(True, 1, PRU)
            alerts.extend(a.message for a in d.alerts)
            w._on_state_diff(d)
        o = _order(worker._core.state)
        assert o["status"] == "open" and o["dispatch_open"] and 0.0 < o["dispatched"] < 10000.0
        ri.set_selected_region(posen)
        cur = ri.relief_current_text()
        assert "발주 1" in cur and R.why_text("PROTECT_WAIT") in cur
        pr = o["last_dispatch"]["protect"]
        assert (f"이번 주 살 수 있던 {pr['possible']:,.0f} 중 실제 잉여 {pr['surplus']:,.0f} · "
                f"구호로 채울 주민 부족분 {pr['need']:,.0f} · 0 허용") in cur
        assert any(R.EVENT_KO["M45_DISPATCH_HELD"] in a and R.why_text("PROTECT_PARTIAL") in a for a in alerts)
        assert any(R.EVENT_KO["M45_DISPATCH_HELD"] in a and R.why_text("PROTECT_WAIT") in a for a in alerts)
    finally:
        w.close()


# ------------------------------------------------------------------ ETS-M45-CIVIL-LONGWAIT (user decision, 10:31 KST)
LONG = 70  # weeks: past the control's first ordinary shortage after the flood refill (week 52)
_LONG_BASE: list = []


def _long_base():
    if not _LONG_BASE:
        _LONG_BASE.append(_prussia_fills(None, LONG)[0])
    return _LONG_BASE[0]


def _first_shortage(rec, posen, start=13, share=0.9):
    """First week after the flood refill (week 13 on) that any other Prussian region's people get less than 90 % of
    their grain demand: the country's next ordinary grain shortage."""
    for w in range(start, len(rec)):
        for r, (a, n) in rec[w].items():
            if r != posen and n > 0.0 and a / n < share:
                return w
    return len(rec)


def _emulate_thirty_week_rule(monkeypatch):
    """The SUPPLY-PROTECT rule alone (135b0ee): only the 30-week fill check, no real-surplus limit, no next-reorder
    check — to show the long checks below are not empty."""
    import math

    monkeypatch.setattr(R, "_real_surplus",
                        lambda start, week, base, t, dst: {r: 1e18 for r in R._sources(start, PRU, dst)})
    monkeypatch.setattr(R, "_next_reorder", lambda start, week, run: (math.inf, -1))
    # nor the stricken people's projected need, nor that the purchase reaches them (ETS-M45-CIVIL-FINALFIX)
    monkeypatch.setattr(R, "_relief_need", lambda state, o, base, dst, first: 1e18)
    monkeypatch.setattr(R, "PROTECT_USE_TOLERANCE", 1e18)


def test_longwait_control_shortage_week_and_the_thirty_week_rule_brings_it_forward(monkeypatch):
    """The Windows finding reproduced on the same engine: without an order the next ordinary shortage after the
    flood refill comes at week 52; with the 30-week check alone, 3,000 at 1,000 bought at week 0 brings it to week 37
    and leaves other regions up to 25 %p short in between (the window measured W36, 25.22 %p with the AI on)."""
    base = _long_base()
    posen = _posen(_core().state)
    assert _first_shortage(base, posen) == 52
    _emulate_thirty_week_rule(monkeypatch)
    run, _regs, core = _prussia_fills((QTY, CAP, 0), LONG)
    assert _order(core.state)["dispatched"] == QTY
    assert _first_shortage(run, posen) <= 40
    falls = _falls(base[:52], run[:52])
    assert len(falls) > 30 and max(falls)[0] > 0.2


@pytest.mark.parametrize("order", [(QTY, CAP, 0), (10000.0, 300.0, 0), (10000.0, 2000.0, 2), (QTY, CAP, 8)])
def test_longwait_relief_never_brings_the_ordinary_shortage_forward(order):
    """Relief buys only real surplus and never moves the network's next reorder earlier: over 70 weeks the first
    ordinary shortage comes no earlier than without the order (week 52), no Prussian region's people (Posen
    included) get a smaller share of their grain need in any week before it, and the flooded people get more.
    After week 52 the country's own shortage (the original balance, not changed here) is reported, not asserted."""
    base = _long_base()
    run, _regs, core = _prussia_fills(order, LONG)
    st = core.state
    posen = _posen(st)
    assert _first_shortage(run, posen) >= _first_shortage(base, posen) == 52
    assert _falls(base[:52], run[:52]) == []
    o = _order(st)
    assert len(set(o["done_cargo"])) == len(o["done_cargo"]) and R.errors(st) == []
    if order[2] <= FLOOD:  # pre-positioned: the flooded people got more before the shortage
        assert o["dispatched"] >= 1.0 and o["settled"] + o["refunded"] == pytest.approx(o["spent"])
        assert o["served"] == pytest.approx(o["delivered"]) and o["returned"] == 0.0  # all of it fed the flooded
        assert sum(run[w][posen][0] for w in range(52)) > sum(base[w][posen][0] for w in range(52)) + 250.0
    else:
        # ETS-M45-CIVIL-FINALFIX: after the refill no shortage is projected for relief to cover: nothing is bought
        # (before, 3,000 were bought, stored and returned), so every region gets what it gets without the order
        assert o["dispatched"] == 0.0 and o["spent"] == 0.0 and o["close_reason"] == "EXPIRED"
        assert any(e["type"] == "M45_DISPATCH_HELD" and e["why"] == "NO_RELIEF_NEED" for e in st.m45_relief["log"])
        assert _falls(base, run) == [] and run == base


def test_finalfix_order_after_the_refill_waits_for_need_and_moves_nothing():
    """ETS-M45-CIVIL-FINALFIX: 3,000 ordered at week 8 (after the ordinary refill) used to be bought in full at week 11,
    stored, given to nobody and returned to Posen's stockpile — moving 3,000 of Saxony's grain that the week-51
    ordinary shortage then distributed differently (34 region-weeks worse after week 52, up to 13 %p). The existing
    rules project no unmet need in Posen for relief to cover, so the order waits with that reason, buys nothing,
    moves no money and closes at its deadline with the whole earmark released."""
    core, ref = _core(), _core()
    st = core.state
    for w in range(18):
        if w == 8:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP)])
        _step(core)
        _step(ref)
        if w >= 8 and _order(st)["dispatch_open"]:
            assert _order(st)["last_dispatch"]["shipped"] == 0.0
    o = _order(st)
    pr = o["last_dispatch"]["protect"]
    assert o["last_dispatch"]["why"] == "NO_RELIEF_NEED" and pr["need"] == 0.0 and pr["no_need"]
    assert o["dispatched"] == 0.0 and o["spent"] == 0.0 and o["status"] == "closed" and o["close_reason"] == "EXPIRED"
    assert o["released"] == pytest.approx(o["budget"])
    assert st.region_stockpile.tobytes() == ref.state.region_stockpile.tobytes()
    assert float(st.country_treasury[PRU]) == float(ref.state.country_treasury[PRU])
    assert any(e["type"] == "M45_DISPATCH_HELD" and e["why"] == "NO_RELIEF_NEED" for e in st.m45_relief["log"])


@pytest.mark.parametrize("qty,cap", [(QTY, CAP), (FIT, FIT), (FIT, CAP)])
def test_finalfix_standard_and_small_orders_really_proceed(qty, cap):
    """Positive controls on the real 1836 state (ETS-M45-CIVIL-FINALFIX): the standard order (3,000 at 1,000) and the
    small one (300) placed at the flood warning are really bought, shipped, delivered, paid once and given to the
    flooded people (all of it: nothing stored and returned), within the stricken people's projected need."""
    core = _core()
    st = core.state
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), qty, cap)])
    for _ in range(12):
        _step(core)
    o = _order(st)
    log = st.m45_relief["log"]
    shipped = [e for e in log if e["type"] == "M45_DISPATCHED"]
    assert o["dispatched"] >= min(qty, 250.0) and shipped and shipped[0]["week"] == 0
    pr = o["last_dispatch"].get("protect") or {}
    assert o["dispatched"] <= max(pr.get("need", qty), FIT) + 1.0 or o["dispatched"] == qty
    assert o["delivered"] == pytest.approx(o["dispatched"]) and o["lost"] == 0.0
    assert o["settled"] == pytest.approx(o["spent"]) and o["refunded"] == 0.0
    assert sorted(o["done_cargo"]) == sorted(e["cargo_id"] for e in shipped)
    assert len([e for e in log if e["type"] == "M45_DELIVERED"]) == len(shipped)  # each cargo settled once
    assert o["served"] == pytest.approx(o["delivered"]) and o["returned"] == 0.0 and o["overflow"] == 0.0
    if qty == FIT:
        assert o["dispatched"] == FIT


def _project_counter(monkeypatch):
    calls: list[int] = []
    orig = R._project

    def counted(start, week, qty, limits=None, abort=None):
        calls.append(int(week))
        return orig(start, week, qty, limits, abort)

    monkeypatch.setattr(R, "_project", counted)
    return calls


def test_longwait_wait_is_kept_without_projecting_while_nothing_relevant_changes(monkeypatch):
    """Waiting (no real surplus) and nothing the decision rests on changes: the full 30-week projection is not run
    again every week; the wait is kept, nothing ships, and the counters say so."""
    calls = _project_counter(monkeypatch)
    core = _core()
    st = core.state
    for w in range(47):
        if w == 40:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP)])
        n0 = len(calls)
        _step(core)
        if w == 40:
            o = _order(st)
            assert o["last_dispatch"]["why"] == "PROTECT_WAIT" and len(calls) > n0  # the full check decided
        elif w > 40:
            ld = o["last_dispatch"]
            assert ld["why"] == "PROTECT_WAIT" and ld["shipped"] == 0.0 and o["dispatched"] == 0.0
            assert len(calls) == n0, w  # kept without a new projection
            assert ld["protect"]["reused_weeks"] == w - 40
    assert o["last_dispatch"]["checks"] == {"full": 1, "reused": 6, "projections": len(calls)}
    assert "wait_inputs" in o["last_dispatch"]
    from game.ui.panels.region_inspector import relief_status_text

    text = relief_status_text(R.view(st), _posen(st), int(st.current_week))
    assert "재계산 생략 6주" in text and "실제 잉여 0" in text


def _economy_key(st) -> tuple:
    """Everything a purchase decision can change (stocks, money, cargo, the order's ledger), not the decision record."""
    o = st.m45_relief["orders"][0] if st.m45_relief["orders"] else {}
    ledger = tuple((k, json_dumps(v)) for k, v in sorted(o.items()) if k != "last_dispatch")
    return (st.region_stockpile.tobytes(), st.country_treasury.tobytes(), st.escrow_qty.tobytes(),
            st.escrow_status.tobytes(), st.pop_alloc_good_qty.tobytes(), ledger)


def json_dumps(v) -> str:
    import json

    return json.dumps(v, sort_keys=True)


@pytest.mark.parametrize("order,weeks,change_week", [((50000.0, 2000.0, 16), 25, 23), ((QTY, CAP, 40), 48, 43),
                                                      ((10000.0, 300.0, 0), 8, 5)])
def test_longwait_kept_waits_decide_exactly_as_checking_every_week(monkeypatch, order, weeks, change_week):
    """Integrity of the saved computation: the same game played twice — keeping waits, and running the full check
    every week — stays identical in every stock, payment, cargo and ledger entry, week by week, also through a
    change of the inputs (a synthetic test change, not a game event: the stricken store loses 2,000, a source
    gains 5,000), which brings the full check back that same week; only the number of projections differs."""
    calls = _project_counter(monkeypatch)
    a, b = _core(), _core()
    sp = R._sp()
    saxony = list(a.state.region_idx_to_code).index("hist1836.PRU_SAXONY")
    seen = {"a": 0, "b": 0}
    for w in range(weeks):
        for name, core in (("a", a), ("b", b)):
            st = core.state
            if w == order[2]:
                core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), order[0], order[1])])
            if w == change_week:
                st.region_stockpile[_posen(st), sp] -= min(2000.0, float(st.region_stockpile[_posen(st), sp]))
                st.region_stockpile[saxony, sp] = min(float(st.region_stockpile_max[saxony, sp]),
                                                      float(st.region_stockpile[saxony, sp]) + 5000.0)
            n0 = len(calls)
            if name == "a":
                _step(core)
            else:
                with monkeypatch.context() as m:
                    m.setattr(R, "_inputs_unchanged", lambda old, new: False)
                    _step(core)
            seen[name] += len(calls) - n0
            if name == "a" and w == change_week and w >= order[2]:
                ld = _order(st)["last_dispatch"]
                assert ld.get("protect", {}).get("reused_weeks", 0) == 0  # decided afresh after the change
        assert _economy_key(a.state) == _economy_key(b.state), w
    ca, cb = _order(a.state)["last_dispatch"]["checks"], _order(b.state)["last_dispatch"]["checks"]
    assert ca["reused"] >= 1 and cb["reused"] == 0 and ca["full"] + ca["reused"] == cb["full"]
    assert seen["a"] == ca["projections"] < seen["b"] == cb["projections"]


def test_longwait_recheck_rule_each_input():
    """The rule itself: changes that could open a purchase bring the full check back; changes that only take grain
    away keep the wait; a damaged record never keeps a wait."""
    old = {"uids": [1, 2], "stock": [100.0, 200.0], "transit": [0.0, 50.0], "need": [10.0, 20.0],
           "routes": [["", [7, 8], [3000.0, 2500.0]], ["NO_SURPLUS", [9], [1000.0]]], "struck": True,
           "remaining": 3000.0, "possible": 500.0, "room": 0.0, "room_bound": True, "dst_uid": 1}

    def new(**kw):
        d = copy.deepcopy(old)
        d.update(kw)
        return d

    assert R._inputs_unchanged(old, new())
    assert R._inputs_unchanged(old, new(stock=[90.0, 180.0]))  # people ate: less grain
    assert R._inputs_unchanged(old, new(stock=[100.0, 250.0], transit=[0.0, 0.0]))  # an ordinary delivery arrived
    assert R._inputs_unchanged(old, new(possible=400.0))  # less could be bought
    assert not R._inputs_unchanged(old, new(stock=[102.0, 200.0]))  # more grain
    assert not R._inputs_unchanged(old, new(stock=[60.0, 200.0], transit=[50.0, 50.0]))  # a new ordinary shipment
    assert not R._inputs_unchanged(old, new(need=[10.0, 19.0]))  # demand changed (5 %)
    assert not R._inputs_unchanged(old, new(need=[10.0, 21.0]))
    assert not R._inputs_unchanged(old, new(routes=[["", [7, 8], [3000.0, 2500.0]], ["BLOCKED", [9], [0.0]]]))
    # ETS-M45-CIVIL-FINALFIX: an active route's transport capacity alone (either way), or its edges, bring it back
    assert not R._inputs_unchanged(old, new(routes=[["", [7, 8], [3000.0, 2600.0]], ["NO_SURPLUS", [9], [1000.0]]]))
    assert not R._inputs_unchanged(old, new(routes=[["", [7, 8], [2000.0, 2500.0]], ["NO_SURPLUS", [9], [1000.0]]]))
    assert not R._inputs_unchanged(old, new(routes=[["", [7, 10], [3000.0, 2500.0]], ["NO_SURPLUS", [9], [1000.0]]]))
    # the stricken region (uid 1) follows the same rule: its people eating as foreseen keeps the wait, a new ordinary
    # shipment towards it (its own reorder after an unforeseen fall) brings the check back
    assert R._inputs_unchanged(old, new(stock=[90.0, 200.0]))
    assert not R._inputs_unchanged(old, new(stock=[60.0, 200.0], transit=[40.0, 50.0]))
    assert not R._inputs_unchanged(old, new(struck=False))
    assert not R._inputs_unchanged(old, new(remaining=2000.0))
    assert not R._inputs_unchanged(old, new(possible=502.0))  # more could be bought (budget, price, transport)
    assert not R._inputs_unchanged(old, new(room=2.0))  # the stricken store, which limited it, can take more
    assert R._inputs_unchanged(dict(old, room_bound=False), new(room=2.0, room_bound=False))  # store did not limit
    assert not R._inputs_unchanged(old, new(uids=[1, 3]))
    assert not R._inputs_unchanged(None, new())
    assert not R._inputs_unchanged(dict(old, stock=[100.0]), new())  # damaged: decide afresh
    assert not R._inputs_unchanged(dict(old, need="x"), new())
    assert not R._inputs_unchanged({k: v for k, v in old.items() if k != "room"}, new())
    assert not R._inputs_unchanged(dict(old, room_bound=1), new())
    assert not R._inputs_unchanged({k: v for k, v in old.items() if k != "dst_uid"}, new())  # LONGWAIT's record
    assert not R._inputs_unchanged(dict(old, routes=["", "NO_SURPLUS"]), new())  # LONGWAIT's route record
    assert not R._inputs_unchanged(dict(old, dst_uid=2), new())


def test_longwait_save_while_a_kept_wait_and_resume_identically(tmp_path):
    """Saved in a kept wait: the record it rests on is in the save, so the resumed game keeps or rechecks exactly as
    the continuous one (same hash every week, same counters), and nothing is paid twice."""
    a, b = _core(), _core()
    for w in range(43):
        for c in (a, b):
            if w == 40:
                c.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(c.state), QTY, CAP)])
            _step(c)
    assert _order(a.state)["last_dispatch"]["checks"]["reused"] == 2
    p = save_simulation(a, tmp_path / "kept_wait.sav")
    c = load_simulation(p, experiment=context_of(b))
    assert c.state.compute_state_hash() == a.state.compute_state_hash()
    for _ in range(6):
        _step(a)
        _step(c)
        assert c.state.compute_state_hash() == a.state.compute_state_hash()
    assert _order(c.state)["last_dispatch"]["checks"] == _order(a.state)["last_dispatch"]["checks"]
    assert _order(c.state)["last_dispatch"]["checks"]["reused"] >= 4


def test_longwait_cancel_while_waiting_releases_the_budget_and_stops(monkeypatch):
    calls = _project_counter(monkeypatch)
    core, ref = _core(), _core()
    for w in range(42):
        if w == 40:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(core.state), QTY, CAP)])
        core.step_week()
        ref.step_week()
    o = _order(core.state)
    assert o["last_dispatch"]["why"] == "PROTECT_WAIT" and o["dispatched"] == 0.0
    core.enqueue_commands([CancelReliefOrderCommand(PRU, int(o["id"]))])
    n0 = len(calls)
    for _ in range(3):
        core.step_week()
        ref.step_week()
    assert len(calls) == n0  # nothing more is checked or bought
    assert o["status"] == "closed" and o["close_reason"] == "CANCELLED" and o["dispatched"] == 0.0
    assert o["released"] == pytest.approx(o["budget"]) and o["spent"] == o["settled"] == 0.0
    assert float(core.state.country_treasury[PRU]) == float(ref.state.country_treasury[PRU])


@pytest.mark.parametrize("order", [(QTY, CAP, 0), (10000.0, 300.0, 0)])
def test_longwait_with_the_ai_on_the_first_shortage_is_not_brought_forward(order):
    """The window's comparison (all other countries driven by the AI, as the game worker does) over 70 weeks."""
    from game.ai import evaluate_all_ai_countries

    def play(o):
        core = _core()
        st = core.state
        rec = []
        others = [c for c in range(int(st.country_id.shape[0])) if c != PRU]
        g = R._good()
        regs = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == PRU]
        for w in range(LONG):
            if o is not None and w == o[2]:
                core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), o[0], o[1])])
            cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
            if cmds:
                core.enqueue_commands(cmds)
            _step(core)
            row = {}
            for r in regs:
                p = np.nonzero((st.pop_region_id == r) & (st.pop_size > 0))[0]
                row[r] = (float(st.pop_alloc_good_qty[p, g].sum()), float(st.pop_order_good_qty[p, g].sum()))
            rec.append(row)
        return rec, core

    base, _ = play(None)
    run, core = play(order)
    posen = _posen(core.state)
    assert _first_shortage(base, posen) == 52 and _first_shortage(run, posen) >= 52
    assert _falls(base[:52], run[:52]) == []


# ------------------------------------------------------------------ ETS-M45-CIVIL-FINALFIX (user approval, narrow fix)
def _active_route_edge(o) -> int:
    """An edge of an active route (state "") the waiting decision rests on."""
    for why, edges, _caps in o["last_dispatch"]["wait_inputs"]["routes"]:
        if why == "" and edges:
            return int(edges[0])
    raise AssertionError("no active route in the waiting record")


def test_finalfix_route_capacity_change_alone_brings_the_full_check_back(monkeypatch):
    """A kept wait is re-decided when only the transport capacity of an active route changes (a synthetic test
    change of one edge, nothing else), and is kept again afterwards while nothing changes."""
    calls = _project_counter(monkeypatch)
    core = _core()
    st = core.state
    for w in range(43):
        if w == 40:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP)])
        _step(core)
    o = _order(st)
    assert o["last_dispatch"]["why"] == "PROTECT_WAIT" and o["last_dispatch"]["protect"]["reused_weeks"] == 2
    e = _active_route_edge(o)
    st.edge_capacity_max[e] = np.float32(float(st.edge_capacity_max[e]) * 1.5)
    n0 = len(calls)
    _step(core)
    ld = o["last_dispatch"]
    assert len(calls) > n0 and ld["protect"].get("reused_weeks", 0) == 0 and ld["checks"]["full"] == 2
    caps = {tuple(r[1]): r[2] for r in ld["wait_inputs"]["routes"] if r[1]}
    assert any(e in k and float(st.edge_capacity_max[e]) in c for k, c in caps.items())
    n1 = len(calls)
    _step(core)
    assert len(calls) == n1 and o["last_dispatch"]["protect"]["reused_weeks"] == 1  # kept again: nothing changed


def test_finalfix_capacity_change_kept_and_checked_games_stay_identical(monkeypatch):
    """Integrity: the same game twice — keeping waits, and checking every week — through a capacity-only change of
    an active route stays identical in every stock, payment, cargo and ledger entry."""
    calls = _project_counter(monkeypatch)
    a, b = _core(), _core()
    edge = None
    for w in range(48):
        for name, core in (("a", a), ("b", b)):
            st = core.state
            if w == 40:
                core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP)])
            if w == 44:
                edge = _active_route_edge(_order(a.state)) if edge is None else edge
                st.edge_capacity_max[edge] = np.float32(float(st.edge_capacity_max[edge]) * 0.5)
            if name == "a":
                _step(core)
            else:
                with monkeypatch.context() as m:
                    m.setattr(R, "_inputs_unchanged", lambda old, new: False)
                    _step(core)
        assert _economy_key(a.state) == _economy_key(b.state), w
    ca, cb = _order(a.state)["last_dispatch"]["checks"], _order(b.state)["last_dispatch"]["checks"]
    assert ca["reused"] >= 3 and cb["reused"] == 0 and ca["full"] >= 2 and ca["full"] + ca["reused"] == cb["full"]
    assert len(calls) > 0


@pytest.mark.parametrize("cap", [FIT, CAP])
def test_finalfix_fully_given_out_order_says_so_not_not_arrived_through_save(tmp_path, cap):
    """Codex: after 300 were bought, delivered and all given out, the order said "goods not arrived". It now says the
    relief stock is used up (nothing more coming), in the engine record and on the panel, and the same after a save
    and reload; the books are unchanged (delivered = served, nothing returned)."""
    from game.ui.panels.region_inspector import relief_history_text, relief_status_text

    a, b = _core(), _core()
    for c in (a, b):
        c.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(c.state), FIT, cap)])
    for _ in range(FLOOD + 2):
        _step(a)
        _step(b)
    o = _order(a.state)
    assert o["status"] == "closed" and o["delivered"] == FIT == o["served"] and o["returned"] == 0.0
    assert o["last_service"]["why"] == "EXHAUSTED" and o["last_service"]["short"] > 0.0
    hist = relief_history_text(R.view(a.state))
    assert R.why_text("EXHAUSTED") in hist and "재화 미도착" not in hist
    p = save_simulation(a, tmp_path / "given_out.sav")
    c = load_simulation(p, experiment=context_of(b))
    assert c.state.compute_state_hash() == a.state.compute_state_hash()
    assert _order(c.state)["last_service"]["why"] == "EXHAUSTED"
    assert relief_history_text(R.view(c.state)) == hist
    assert R.why_text("EXHAUSTED") not in relief_status_text(R.view(c.state), _posen(c.state), 0)  # history only
    for _ in range(3):
        _step(a)
        _step(c)
        assert c.state.compute_state_hash() == a.state.compute_state_hash()


def test_finalfix_service_reason_each_case():
    """The service reason (the books are not touched): on its way, capacity, used up, nothing bought, none delivered."""
    o = {"cargo": [{"cargo_id": 1}], "dispatch_open": True, "delivered": 0.0}
    assert R._stock_short_why(o, 0.0, 300.0) == "NOT_ARRIVED"
    o = {"cargo": [], "dispatch_open": True, "delivered": 900.0}
    assert R._stock_short_why(o, 300.0, 300.0) == "CAPACITY"  # more can still be bought; the capacity is full
    assert R._stock_short_why(o, 100.0, 300.0) == "EXHAUSTED"
    assert R._stock_short_why(dict(o, dispatch_open=False), 300.0, 300.0) == "EXHAUSTED"
    assert R._stock_short_why({"cargo": [], "dispatch_open": True, "delivered": 0.0}, 0.0, 300.0) == "NOT_BOUGHT"
    assert R._stock_short_why({"cargo": [], "dispatch_open": False, "delivered": 0.0}, 0.0, 300.0) == "NONE_DELIVERED"
    for code in ("NOT_ARRIVED", "EXHAUSTED", "NOT_BOUGHT", "NONE_DELIVERED", "NO_RELIEF_NEED"):
        assert R.why_text(code) != code


def test_finalfix_failing_trial_stops_early_with_the_same_decision(monkeypatch):
    """The speed-up: a purchase under test that has certainly failed stops its projection; the decisions, stocks,
    payments and ledgers are the same as running every projection to the end."""
    a, b = _core(), _core()
    for c in (a, b):
        c.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(c.state), 10000.0, 300.0)])
    orig = R._project
    stops: list[int] = []

    def spy(start, week, qty, limits=None, abort=None):
        out = orig(start, week, qty, limits, abort)
        stops.append(int(out[6]))
        return out

    for w in range(4):
        monkeypatch.setattr(R, "_project", spy)
        _step(a)
        monkeypatch.setattr(R, "_project", lambda start, week, qty, limits=None, abort=None:
                            orig(start, week, qty, limits, None))
        _step(b)
        oa, ob = _order(a.state), _order(b.state)
        assert _economy_key(a.state) == _economy_key(b.state), w
        assert oa["last_dispatch"]["why"] == ob["last_dispatch"]["why"]
        assert oa["last_dispatch"]["protect"]["allowed"] == ob["last_dispatch"]["protect"]["allowed"]
    assert any(k >= 0 for k in stops)  # some trials stopped early


# ------------------------------------------------------------- ETS-M45-CIVIL-CLOSEOUT (supply ledger, wait display)
def _until_wait_after_partial(core, order):
    """Step through the engine until the order, after a partial purchase, waits on a full check (not a kept one)."""
    st = core.state
    for w in range(12):
        if w == order[2]:
            core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), order[0], order[1])])
        _step(core)
        o = st.m45_relief["orders"][0] if st.m45_relief["orders"] else None
        if o is not None and o["dispatched"] > 0.0 and o["last_dispatch"]["why"] == "PROTECT_WAIT" \
                and int(o["last_dispatch"]["protect"].get("reused_weeks", 0)) == 0:
            return o
    raise AssertionError("no wait after a partial purchase")


@pytest.mark.parametrize("order", [(QTY, CAP, 2), (QTY, CAP, 0), (10000.0, 300.0, 0)])
def test_closeout_wait_beyond_the_used_fill_tolerance_names_its_cause(order):
    """After the first (partial) purchase has used most of the order's one fill-ratio tolerance (0.1 %p), the next
    weeks wait because a further purchase would exceed what is left of it, although that fall is smaller than 0.1 %p
    (3,000 at 1,000 at week 2: 0.0014 %p, which the tab used to show no number for at all). The engine decision is
    unchanged; the tab now names the fall that blocked it and how much of the tolerance the order already used."""
    from game.ui.panels.region_inspector import relief_status_text

    core = _core()
    st = core.state
    o = _until_wait_after_partial(core, order)
    pr = o["last_dispatch"]["protect"]
    used = float(pr["fall_used"])
    # the engine's own reason: no other cause recorded, the fall exceeds what is left of the tolerance
    assert "reorder_week_run" not in pr and "overflow_run" not in pr and "unused_run" not in pr
    assert R.PROTECT_TOLERANCE - used < float(pr["fall"]) < R.PROTECT_TOLERANCE and used > 0.0
    h = st.compute_state_hash()
    v = R.view(st)
    ov = v.orders[0]
    assert ov.protect_fall_used == pytest.approx(used) and st.compute_state_hash() == h  # read only
    text = relief_status_text(v, _posen(st), int(st.current_week))
    pct = float(pr["fall"]) * 100.0
    shown = f"−{pct:.2f}%p" if pct >= 0.005 else f"−{pct:.4f}%p"
    assert f"{ov.protect_blocked_qty:,.0f}을 사면 {ov.protect_region_name} {ov.protect_week}주 주민 곡물 충족률 {shown}" \
        in text
    left = max(0.0, R.PROTECT_TOLERANCE - used) * 100.0
    assert (f"발주당 충족률 하락 허용 {R.PROTECT_TOLERANCE * 100:.2f}%p 중 이 발주가 앞서 산 구호가 "
            f"{used * 100:.3f}%p 사용, 남은 {left:.3f}%p를 넘음") in text


def test_closeout_partial_purchase_line_does_not_claim_the_rest_was_exceeded():
    """In the week of a partial purchase the recorded use already includes the share just bought: the tab says the
    tolerance was exceeded and how much the purchase used, never a 'rest' computed after the purchase."""
    from game.ui.panels.region_inspector import relief_status_text

    core = _core()
    st = core.state
    core.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(st), QTY, CAP)])
    _step(core)
    o = _order(st)
    pr = o["last_dispatch"]["protect"]
    assert o["last_dispatch"]["why"] == "PROTECT_PARTIAL" and pr["fall"] > R.PROTECT_TOLERANCE
    text = relief_status_text(R.view(st), _posen(st), int(st.current_week))
    assert (f"발주당 충족률 하락 허용 {R.PROTECT_TOLERANCE * 100:.2f}%p를 넘음 — 이번에 허용한 양까지 "
            f"{float(pr['fall_used']) * 100:.3f}%p 사용") in text
    assert "남은" not in text


def test_closeout_real_window_wait_cause_survives_save_and_resume(tmp_path, monkeypatch):
    """Through the real window and worker: 3,000 at 1,000 ordered at week 2 is bought in part, then waits; the tab
    names the blocking fall and the used tolerance, and shows the same text after a save and load through the
    worker's own thread, with the game continuing identically and every cargo settled once."""
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    try:
        worker = w.worker
        posen = _posen(worker._core.state)
        w._on_state_diff(worker.request_initial_snapshot())
        ri = w.region_inspector
        for _ in range(2):
            w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        ri.set_selected_region(posen)
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        for _ in range(2):  # week 2: partial purchase; week 3: wait on a full check
            w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        o = _order(worker._core.state)
        assert o["last_dispatch"]["why"] == "PROTECT_WAIT" and o["dispatched"] > 0.0
        ri.set_selected_region(posen)
        before = ri.relief_current_text()
        assert "남은" in before and "를 넘음" in before and R.why_text("PROTECT_WAIT") in before
        path = tmp_path / "closeout_wait.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        worker.stop()
        _wait(app, lambda: worker.isFinished())
        h_saved = worker._core.state.compute_state_hash()
        straight = [worker._core.state.compute_state_hash() for _ in range(6) if worker._execute_one_week(True, 1, PRU)]
        worker._stop_requested = False
        worker.start()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        _wait(app, lambda: worker.isFinished())
        assert worker._core.state.compute_state_hash() == h_saved
        w._on_state_diff(worker.request_initial_snapshot())
        ri.set_selected_region(posen)
        assert ri.relief_current_text() == before
        resumed = [worker._core.state.compute_state_hash() for _ in range(6) if worker._execute_one_week(True, 1, PRU)]
        assert resumed == straight
        o = _order(worker._core.state)
        assert len(set(o["done_cargo"])) == len(o["done_cargo"]) and R.errors(worker._core.state) == []
        assert o["settled"] + o["refunded"] == pytest.approx(o["spent"] - sum(cg["money"] for cg in o["cargo"]))
    finally:
        w.close()


def test_closeout_supply_ledger_separates_encroachment_from_indirect_variance():
    """The supply and transport ledger (tools/m45_supply_ledger.py) over 104 weeks with the AI on, 3,000 at 1,000
    pre-positioned at week 0, against the game without the order:
    - protected supply: relief draws only above each source's keep, never while a Prussian region is below the
      existing reorder point, never on a saturated edge or one where ordinary cargo waited, the flooded people never
      get less while relief is counted for them, and nothing is lost, spilled or returned unused;
    - real support: the flooded people get more before the country's own week-51 shortage, all of it relief fed;
    - no region-week before that shortage is worse, and after it the other regions' net extra unmet grain is no more
      than the grain relief fed (no amplification);
    - the later worse region-weeks are indirect: moving the same amount between two other regions at week 0, with
      no relief and nobody eating more, also gives them (the shortage's ordinary reorder order is that sensitive).
    The ledger is not empty: with the supply protection switched off it finds the harm before week 52."""
    from tools.m45_supply_ledger import analyse, play

    weeks = 104
    base = play(None, weeks)
    run = play((QTY, CAP, 0), weeks)
    res = analyse(base, run)
    assert res["errors"] == [] and res["draws"] >= 1 and res["drawn"] >= 1.0
    assert res["A1_below_keep"] == 0 and res["A2_while_short"] == 0 and res["A3_saturated_edge"] == 0
    assert res["A4_stricken_short"] == [] and res["A5_waste"] == {"lost": 0.0, "overflow": 0.0, "returned": 0.0}
    o = res["order"]
    assert o["served"] == pytest.approx(o["delivered"]) == pytest.approx(o["dispatched"]) and o["open_cargo"] == 0
    assert len(set(o["cargo_ids"])) == len(o["cargo_ids"]) and o["settled"] == pytest.approx(o["spent"])
    posen = base["posen"]
    fed_base = sum(base["weeks"][w]["reg"][posen]["got"] for w in range(52))
    fed_run = sum(run["weeks"][w]["reg"][posen]["got"] for w in range(52))
    assert fed_run > fed_base + 250.0
    assert res["C_worse_early"] == 0
    assert res["B_late_net_other_extra_unmet"] <= res["B_fed"]
    plac = analyse(base, play("move:312:hist1836.PRU_SAXONY:hist1836.PRU_SILESIA", weeks))
    assert plac["drawn"] == 0.0 and plac["C_worse_cells"] > 0 and plac["C_first_worse_week"] >= 52
    mut = analyse(base, play((QTY, CAP, 0), weeks, mutate="no_protect"))
    assert mut["C_worse_early"] > 0 and mut["B_late_net_other_extra_unmet"] > mut["B_fed"]


# ------------------------------------------------------- ETS-M45-CIVIL-CLOSEOUT-R2 (Windows review: read-only cancel)
def _map_detail(uid=999_999):
    import types

    return types.SimpleNamespace(region_uid=uid, kind="area", title="지도 상세(시험)", lines=["지도 전용"])


def _readonly_state():
    import types

    st = types.SimpleNamespace(region_uid=999_998, name="읽기 전용 주(시험)", pieces=1, area_km2=1.0)
    return st, types.SimpleNamespace(tag="RO", name="읽기 전용 나라(시험)")


def _ai_step(core) -> None:
    """One week as the game worker plays it: the AI orders for every other country, then the engine week."""
    from game.ai import evaluate_all_ai_countries

    st = core.state
    others = [c for c in range(int(st.country_id.shape[0])) if c != PRU]
    cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
    if cmds:
        core.enqueue_commands(cmds)
    _step(core)


def test_r2_read_only_view_neither_orders_nor_cancels_playing_screen_cancels(monkeypatch):
    """Windows review (reproduced on the code before this fix): a read-only view (map-only detail or read-only state)
    already sent no new relief order, but its cancel button stayed enabled and cancelled the open order. The existing
    read-only rule of the region panel now covers both: both buttons disabled with the reason, a late click (the
    handler called after the view turned read-only) sends nothing, the weekly updates keep it so, and the game runs
    exactly as one where nothing was clicked. Back on the playing screen cancel works as before."""
    w = _window(monkeypatch, on=True)
    ref = _core()
    try:
        worker = w.worker
        st = worker._core.state
        posen = _posen(st)
        w._on_state_diff(worker.request_initial_snapshot())
        ri = w.region_inspector
        ri.set_selected_region(posen)
        assert ri.relief_actions_enabled == (True, False)  # playing screen, nothing to cancel yet
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        ref.enqueue_commands([PlaceReliefOrderCommand(PRU, _posen(ref.state), QTY, CAP)])
        w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        _ai_step(ref)
        ri.set_selected_region(posen)
        assert ri.relief_actions_enabled == (True, True)
        sent: list = []
        ri.command_emitted.connect(sent.append)
        for show in (lambda: ri.show_map_detail(_map_detail()), lambda: ri.show_readonly_state(*_readonly_state())):
            show()
            assert ri._readonly is not None and ri.relief_actions_enabled == (False, False)
            assert "읽기 전용" in ri._btn_relief_cancel.toolTip() and "읽기 전용" in ri._btn_relief_order.toolTip()
            ri._btn_relief_cancel.click()
            ri._btn_relief_order.click()
            ri._on_relief_cancel()  # a late click delivered after the switch
            ri._on_relief_order()
            assert sent == []
            for _ in range(2):  # weekly updates keep the read-only view and its disabled buttons
                w._on_state_diff(worker._execute_one_week(True, 1, PRU))
                _ai_step(ref)
                assert ri._readonly is not None and ri.relief_actions_enabled == (False, False)
            assert worker._core.state.compute_state_hash() == ref.state.compute_state_hash()
        o = _order(worker._core.state)
        assert o["status"] == "open" and o["dispatch_open"] and o["close_reason"] == ""
        # back on the playing screen: cancel is possible and works through the engine
        ri.set_selected_region(posen)
        assert ri._readonly is None and ri.relief_actions_enabled == (True, True)
        ri._btn_relief_cancel.click()
        assert len(sent) == 1 and isinstance(sent[0], CancelReliefOrderCommand)
        w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        o = _order(worker._core.state)
        assert not o["dispatch_open"] and o["close_reason"] == "CANCELLED"
        ri.set_selected_region(posen)
        assert ri.relief_actions_enabled == (True, False)
    finally:
        w.close()


def test_r2_read_only_view_through_save_and_load_keeps_the_rule(tmp_path, monkeypatch):
    """Saved while a read-only view is shown and an order is open, loaded through the worker's own thread and the
    window's signals: whatever the window then shows follows the rule (read-only: nothing can be sent; playing
    screen: cancel enabled while the order is open), the resumed game continues exactly as the uninterrupted one,
    and every relief cargo is settled once."""
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    try:
        worker = w.worker
        posen = _posen(worker._core.state)
        w._on_state_diff(worker.request_initial_snapshot())
        ri = w.region_inspector
        ri.set_selected_region(posen)
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        for _ in range(2):
            w._on_state_diff(worker._execute_one_week(True, 1, PRU))
        ri.show_map_detail(_map_detail())
        sent: list = []
        ri.command_emitted.connect(sent.append)
        path = tmp_path / "r2_readonly.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        worker.stop()
        _wait(app, lambda: worker.isFinished())
        h_saved = worker._core.state.compute_state_hash()
        straight = [worker._core.state.compute_state_hash() for _ in range(9) if worker._execute_one_week(True, 1, PRU)]
        worker._stop_requested = False
        worker.start()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        _wait(app, lambda: worker.isFinished())
        app.processEvents()
        assert worker._core.state.compute_state_hash() == h_saved
        o = _order(worker._core.state)
        assert o["status"] == "open" and o["dispatch_open"]
        ri._on_relief_cancel()  # a click still queued from before the load
        if ri._readonly is not None:
            assert ri.relief_actions_enabled == (False, False) and sent == []
        else:
            assert ri.relief_actions_enabled[1] and len(sent) == 1
            sent.clear()
            worker._cmd_queue.queue.clear()  # this check's click is not part of the compared game
        resumed = [worker._core.state.compute_state_hash() for _ in range(9) if worker._execute_one_week(True, 1, PRU)]
        assert resumed == straight
        o = _order(worker._core.state)
        assert len(set(o["done_cargo"])) == len(o["done_cargo"]) and R.errors(worker._core.state) == []
        assert o["settled"] + o["refunded"] == pytest.approx(o["spent"] - sum(cg["money"] for cg in o["cargo"]))
    finally:
        w.close()


# ---------------------------------------------------------------- ETS-M45-CIVIL-CLOSEOUT-R3 (stale clicks across loads)
@pytest.fixture(scope="module")
def r3_saves(tmp_path_factory):
    """Three saves made by the engine itself: A (order 1 = 3,000 / 1,000 open), B (a different order 1 =
    10,000 / 2,000 open, its own commitment) and E (no order)."""
    d = tmp_path_factory.mktemp("r3")

    def make(name, order, weeks):
        core = _core()
        posen = _posen(core.state)
        for w in range(weeks):
            if order is not None and w == order[2]:
                core.enqueue_commands([PlaceReliefOrderCommand(PRU, posen, order[0], order[1])])
            core.step_week()
        path = d / name
        save_simulation(core, path)
        return path

    a = make("A.sav", (QTY, CAP, 0), 2)
    b = make("B.sav", (10000.0, 2000.0, 1), 3)
    e = make("E.sav", None, 3)
    bad = d / "broken.sav"
    bad.write_bytes(b"not a save")
    return {"A": a, "B": b, "E": e, "bad": bad}


def _dispose_window(w) -> None:
    """Free a test window and its game right away (each holds a whole 1836 game; many of them in one run would
    otherwise stay in memory until the end of the run)."""
    import gc

    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    wk = w.worker
    if wk.isRunning():
        wk.stop()
    w.close()
    wk._core = None
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()
    gc.collect()


def _r3_session(monkeypatch, first):
    """The game window with its own worker thread; the save `first` is loaded through it (paused)."""
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    wk = w.worker
    ev = {"loaded": [], "failed": [], "msgs": []}
    wk.load_finished.connect(ev["loaded"].append)
    wk.load_failed.connect(ev["failed"].append)
    wk.status_message.connect(ev["msgs"].append)
    wk.start()
    wk.request_load(first)
    _wait(app, lambda: len(ev["loaded"]) == 1)
    app.processEvents()
    ri = w.region_inspector
    ri.set_selected_region(_posen(wk._core.state))
    return w, app, wk, ri, ev


def _r3_load(app, wk, ev, path, ok=True):
    n_ok, n_bad = len(ev["loaded"]), len(ev["failed"])
    wk.request_load(path)
    _wait(app, lambda: len(ev["loaded"]) > n_ok or len(ev["failed"]) > n_bad)
    app.processEvents()
    assert (len(ev["loaded"]) > n_ok) is ok


def _r3_end(app, w, wk):
    wk.stop()
    _wait(app, lambda: wk.isFinished())


def _r3_control(path, weeks=1):
    """The same save loaded and played with nothing clicked (the AI plays the other countries, as in the worker)."""
    core = load_simulation(path, experiment=context_of(_core()))
    core.set_player_country(PRU)
    for _ in range(weeks):
        _ai_step(core)
    return core


def _r3_week(w, wk):
    w._on_state_diff(wk._execute_one_week(True, 1, wk.player_country_id))


def test_r3_cancel_clicked_on_save_a_is_not_applied_to_save_b_with_the_same_order_number(monkeypatch, r3_saves):
    """Codex Windows review (reproduced on ac123780 and d5b66d5): paused in save A, "cancel" clicked on A's open
    order 1, save B loaded before the next tick: B's own order 1 was cancelled and its commitment released. Now the
    click carries A's load generation and the worker drops it after the successful load: B runs exactly as with no
    click (state hash, commitment), the drop is reported, and a cancel clicked on B's own screen then works."""
    w, app, wk, ri, ev = _r3_session(monkeypatch, r3_saves["A"])
    try:
        assert ri.relief_actions_enabled == (True, True)
        ri._btn_relief_cancel.click()
        (cmd,) = list(wk._cmd_queue.queue)
        assert isinstance(cmd, CancelReliefOrderCommand) and cmd.order_id == 1 and cmd.timeline == wk.timeline == 1
        _r3_load(app, wk, ev, r3_saves["B"])
        _r3_end(app, w, wk)
        st = wk._core.state
        b_outstanding = R.outstanding(st)
        assert b_outstanding > 0.0 and _order(st)["qty"] == 10000.0
        _r3_week(w, wk)
        ref = _r3_control(r3_saves["B"])
        assert st.compute_state_hash() == ref.state.compute_state_hash()
        assert _order(st)["dispatch_open"] and R.outstanding(st) == pytest.approx(R.outstanding(ref.state))
        assert any("구호 발주·취소 1건은 적용하지 않았습니다" in m for m in ev["msgs"])
        # B's own screen: its timeline, and its cancel is applied
        assert ri._diff.relief.timeline == wk.timeline == 2
        ri.set_selected_region(_posen(st))
        ri._btn_relief_cancel.click()
        _r3_week(w, wk)
        assert not _order(st)["dispatch_open"] and _order(st)["close_reason"] == "CANCELLED"
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


def test_r3_order_clicked_on_save_a_is_not_placed_in_the_loaded_empty_save(monkeypatch, r3_saves):
    """The start side of the same review: a new order clicked on save E's screen, then a save without an order loaded
    before the next tick, used to be placed (and shipped) there. Now nothing is ordered in the loaded game, which runs
    exactly as with no click; an order clicked on the loaded game's own screen is placed as before."""
    w, app, wk, ri, ev = _r3_session(monkeypatch, r3_saves["E"])
    try:
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        assert [type(c) for c in wk._cmd_queue.queue] == [PlaceReliefOrderCommand]
        _r3_load(app, wk, ev, r3_saves["E"])  # another successful load (here: the same file again, a fresh game)
        _r3_end(app, w, wk)
        st = wk._core.state
        _r3_week(w, wk)
        assert st.m45_relief["orders"] == [] and R.outstanding(st) == 0.0
        assert st.compute_state_hash() == _r3_control(r3_saves["E"]).state.compute_state_hash()
        ri.set_selected_region(_posen(st))
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        _r3_week(w, wk)
        assert len(st.m45_relief["orders"]) == 1 and _order(st)["qty"] == QTY and R.outstanding(st) > 0.0
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


@pytest.mark.parametrize("click", ["cancel", "order"])
def test_r3_failed_load_keeps_the_running_games_clicks(monkeypatch, r3_saves, click):
    """A load that fails replaces nothing: the click made on the running game's screen is still applied to it, exactly
    as in a game where no load was tried."""
    import game.ui.main_window as mw

    warned: list = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))  # the real dialog is modal
    first = r3_saves["A"] if click == "cancel" else r3_saves["E"]
    w, app, wk, ri, ev = _r3_session(monkeypatch, first)
    try:
        if click == "cancel":
            ri._btn_relief_cancel.click()
        else:
            ri._relief_qty.setValue(QTY)
            ri._relief_cap.setValue(CAP)
            ri._btn_relief_order.click()
        (cmd,) = list(wk._cmd_queue.queue)
        _r3_load(app, wk, ev, r3_saves["bad"], ok=False)
        _r3_end(app, w, wk)
        assert wk.timeline == 1 and len(warned) == 1 and "현재 게임은 그대로" in warned[0]
        _r3_week(w, wk)
        st = wk._core.state
        ref = load_simulation(first, experiment=context_of(_core()))
        ref.set_player_country(PRU)
        ref.enqueue_commands([cmd])
        _ai_step(ref)
        assert st.compute_state_hash() == ref.state.compute_state_hash()
        if click == "cancel":
            assert not _order(st)["dispatch_open"] and _order(st)["close_reason"] == "CANCELLED"
        else:
            assert len(st.m45_relief["orders"]) == 1 and _order(st)["status"] == "open"
        assert not any("적용하지 않았습니다" in m for m in ev["msgs"])
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


def test_r3_no_click_control_and_same_save_clicks_are_unchanged(monkeypatch, r3_saves):
    """Control: with no click, loading A then B gives B exactly as loaded and played alone; and in one save, an order
    then a cancel on its own screen are applied as before (no load in between)."""
    w, app, wk, ri, ev = _r3_session(monkeypatch, r3_saves["A"])
    try:
        _r3_load(app, wk, ev, r3_saves["B"])
        _r3_end(app, w, wk)
        st = wk._core.state
        _r3_week(w, wk)
        assert st.compute_state_hash() == _r3_control(r3_saves["B"]).state.compute_state_hash()
        assert not any("적용하지 않았습니다" in m for m in ev["msgs"])
    finally:
        _dispose_window(w)
    w, app, wk, ri, ev = _r3_session(monkeypatch, r3_saves["E"])
    try:
        _r3_end(app, w, wk)
        st = wk._core.state
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)
        ri._btn_relief_order.click()
        _r3_week(w, wk)
        assert len(st.m45_relief["orders"]) == 1 and _order(st)["status"] == "open"
        ri.set_selected_region(_posen(st))
        ri._btn_relief_cancel.click()
        _r3_week(w, wk)
        assert not _order(st)["dispatch_open"] and _order(st)["close_reason"] == "CANCELLED"
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


def test_r3_worker_filter_drops_only_stale_relief_commands_and_keeps_order(monkeypatch):
    """The worker's filter itself: only relief orders and cancels stamped with an older load generation are dropped;
    the current generation's relief clicks, relief commands without a generation (-1: not from the window), journal
    and every other queued command stay, in their queue order."""
    from game.core.commands import AckJournalCommand, SelectTechCommand

    w = _window(monkeypatch, on=True)
    try:
        wk = w.worker
        wk._timeline = 3
        msgs: list = []
        wk.status_message.connect(msgs.append)
        old_cancel = CancelReliefOrderCommand(PRU, 1, timeline=2)
        old_order = PlaceReliefOrderCommand(PRU, 8, QTY, CAP, timeline=0)
        cur_cancel = CancelReliefOrderCommand(PRU, 1, timeline=3)
        cur_order = PlaceReliefOrderCommand(PRU, 8, QTY, CAP, timeline=3)
        plain = CancelReliefOrderCommand(PRU, 1)
        tech = SelectTechCommand(PRU, "tech.x")
        ack = AckJournalCommand(PRU, "e", timeline=3)
        cmds = [old_cancel, cur_order, plain, tech, old_order, ack, cur_cancel]
        kept = wk._drop_stale_relief_commands(cmds)
        assert kept == [cur_order, plain, tech, ack, cur_cancel]
        assert msgs == ["불러오기 전 화면에서 누른 구호 발주·취소 2건은 적용하지 않았습니다 — 불러온 게임에서 다시 확인하세요"]
        msgs.clear()
        assert wk._drop_stale_relief_commands([cur_order, plain]) == [cur_order, plain] and msgs == []
        # the log key (command log, order of execution) does not include the generation
        assert old_cancel.to_log_key() == cur_cancel.to_log_key() == plain.to_log_key()
    finally:
        _dispose_window(w)


# ------------------------------------------------- ETS-M45-CIVIL-CLOSEOUT-R4 (a button press that spans a save switch)
def _r4_ready(w, app, ri):
    """The window shown with the relief tab in front, as the player sees it (real Qt mouse and key events)."""
    w.show()
    ri._tabs.setCurrentIndex(ri._relief_tab_index)
    app.processEvents()


def _r4_button(ri, which):
    return ri._btn_relief_cancel if which == "cancel" else ri._btn_relief_order


def _r4_prepare(ri, which):
    if which == "order":
        ri._relief_qty.setValue(QTY)
        ri._relief_cap.setValue(CAP)


def _r4_first(which, r3_saves):
    return r3_saves["A"] if which == "cancel" else r3_saves["E"]


def _r4_second(which, r3_saves):
    return r3_saves["B"] if which == "cancel" else r3_saves["E"]


@pytest.mark.parametrize("which", ["cancel", "order"])
@pytest.mark.parametrize("move_back", [False, True])
def test_r4_press_on_save_a_release_on_save_b_sends_nothing(monkeypatch, r3_saves, which, move_back):
    """Windows 125% review of 65cef73 (reproduced here before this fix): the button pressed while save A was still
    shown (B's load already requested) and released at the same spot right after B's screen appeared was handled as a
    click on B's screen: B's separate 10,000 order was cancelled, or an order was placed (312 shipped) in the empty
    save. Now the press keeps its screen: the button is let go when B's screen appears and the release sends nothing,
    also when the pointer leaves and comes back first (the button goes down again). B runs exactly as with no input,
    and a new click on B's screen then works."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    w, app, wk, ri, ev = _r3_session(monkeypatch, _r4_first(which, r3_saves))
    try:
        _r4_ready(w, app, ri)
        _r4_prepare(ri, which)
        btn = _r4_button(ri, which)
        sent: list = []
        ri.command_emitted.connect(sent.append)
        pos = btn.rect().center()
        QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        assert btn.isDown() and ri._diff.relief.timeline == 1
        _r3_load(app, wk, ev, _r4_second(which, r3_saves))
        assert ri._diff.relief.timeline == 2 and not btn.isDown()  # B shown: the stale press is let go
        if move_back:
            QTest.mouseMove(btn, QPoint(-20, -20))
            QTest.mouseMove(btn, pos)
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        app.processEvents()
        assert sent == [] and list(wk._cmd_queue.queue) == []
        _r3_end(app, w, wk)
        _r3_week(w, wk)
        st = wk._core.state
        assert st.compute_state_hash() == _r3_control(_r4_second(which, r3_saves)).state.compute_state_hash()
        if which == "cancel":
            assert _order(st)["dispatch_open"] and _order(st)["qty"] == 10000.0
        else:
            assert st.m45_relief["orders"] == []
        # a new, ordinary click on B's own screen is applied
        ri.set_selected_region(_posen(st))
        _r4_prepare(ri, which)
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, btn.rect().center())
        assert len(sent) == 1 and sent[0].timeline == 2
        _r3_week(w, wk)
        if which == "cancel":
            assert not _order(st)["dispatch_open"] and _order(st)["close_reason"] == "CANCELLED"
        else:
            assert len(st.m45_relief["orders"]) == 1 and _order(st)["qty"] == QTY
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


@pytest.mark.parametrize("which", ["cancel", "order"])
def test_r4_keyboard_and_accessibility_follow_the_same_rule(monkeypatch, r3_saves, which):
    """Space held on save A's screen and released after B's screen appeared sends nothing; on the screen shown, Space
    and the accessibility "Press" action send one command each (with that screen's load generation)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAccessible, QAccessibleActionInterface
    from PySide6.QtTest import QTest

    w, app, wk, ri, ev = _r3_session(monkeypatch, _r4_first(which, r3_saves))
    try:
        _r4_ready(w, app, ri)
        _r4_prepare(ri, which)
        btn = _r4_button(ri, which)
        sent: list = []
        ri.command_emitted.connect(sent.append)
        btn.setFocus()
        QTest.keyPress(btn, Qt.Key.Key_Space)
        assert btn.isDown()
        _r3_load(app, wk, ev, _r4_second(which, r3_saves))
        QTest.keyRelease(btn, Qt.Key.Key_Space)
        app.processEvents()
        assert sent == []
        ri.set_selected_region(_posen(wk._core.state))
        _r4_prepare(ri, which)
        btn.setFocus()
        QTest.keyClick(btn, Qt.Key.Key_Space)
        assert len(sent) == 1 and sent[0].timeline == 2
        if which == "cancel":  # one cancel is enough; the accessible press is checked on the order button too
            iface = QAccessible.queryAccessibleInterface(ri._btn_relief_order)
        else:
            iface = QAccessible.queryAccessibleInterface(btn)
        _r4_prepare(ri, "order")
        iface.actionInterface().doAction(QAccessibleActionInterface.pressAction())
        _wait(app, lambda: len(sent) >= 2, secs=5.0)  # the accessible press animates the click (Qt timer)
        assert len(sent) == 2 and isinstance(sent[1], PlaceReliefOrderCommand) and sent[1].timeline == 2
    finally:
        _r3_end(app, w, wk)
        _dispose_window(w)


@pytest.mark.parametrize("which", ["cancel", "order"])
def test_r4_failed_load_and_same_screen_presses_still_act(monkeypatch, r3_saves, which):
    """A load that fails changes no screen: the press held across it acts on release (the running game). Pressed and
    dragged off the button: nothing (Qt), and the next ordinary click acts."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    import game.ui.main_window as mw

    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: None)  # the real dialog is modal
    w, app, wk, ri, ev = _r3_session(monkeypatch, _r4_first(which, r3_saves))
    try:
        _r4_ready(w, app, ri)
        _r4_prepare(ri, which)
        btn = _r4_button(ri, which)
        sent: list = []
        ri.command_emitted.connect(sent.append)
        pos = btn.rect().center()
        # dragged off: no click
        QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        QTest.mouseMove(btn, QPoint(-30, -30))
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(-30, -30))
        assert sent == []
        # held across a failed load: acts
        QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        _r3_load(app, wk, ev, r3_saves["bad"], ok=False)
        assert btn.isDown()
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        assert len(sent) == 1 and sent[0].timeline == 1
        _r3_end(app, w, wk)
        _r3_week(w, wk)
        st = wk._core.state
        if which == "cancel":
            assert not _order(st)["dispatch_open"] and _order(st)["close_reason"] == "CANCELLED"
        else:
            assert len(st.m45_relief["orders"]) == 1
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


def test_r4_read_only_switch_while_held_and_a_new_press_afterwards(monkeypatch, r3_saves):
    """Held on the playing screen while the view turns read-only: let go, nothing sent; back on the playing screen
    the old press does not act, a new press does."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    w, app, wk, ri, ev = _r3_session(monkeypatch, r3_saves["A"])
    try:
        _r3_end(app, w, wk)
        _r4_ready(w, app, ri)
        btn = ri._btn_relief_cancel
        sent: list = []
        ri.command_emitted.connect(sent.append)
        pos = btn.rect().center()
        QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        ri.show_map_detail(_map_detail())
        assert not btn.isDown() and ri.relief_actions_enabled == (False, False)
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        ri.set_selected_region(_posen(wk._core.state))
        ri._tabs.setCurrentIndex(ri._relief_tab_index)
        ri._on_relief_cancel()  # a late click of the old press: judged against the screen it was pressed on
        assert sent == []
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        assert len(sent) == 1 and isinstance(sent[0], CancelReliefOrderCommand) and sent[0].timeline == 1
    finally:
        _dispose_window(w)


@pytest.mark.parametrize("which", ["cancel", "order"])
def test_r4_click_while_the_load_is_prepared_and_consecutive_loads(monkeypatch, r3_saves, which):
    """A click completed on save A's screen while B is being loaded (not shown yet) carries A's generation and is
    dropped by the worker (R3) once B is in; a press held across two loads in a row (B, then E/A) sends nothing.
    The loaded game runs exactly as with no input."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    w, app, wk, ri, ev = _r3_session(monkeypatch, _r4_first(which, r3_saves))
    try:
        _r4_ready(w, app, ri)
        _r4_prepare(ri, which)
        btn = _r4_button(ri, which)
        sent: list = []
        ri.command_emitted.connect(sent.append)
        pos = btn.rect().center()
        n_ok = len(ev["loaded"])
        wk.request_load(_r4_second(which, r3_saves))
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)  # A still shown
        assert len(sent) == 1 and sent[0].timeline == 1
        _wait(app, lambda: len(ev["loaded"]) > n_ok)
        app.processEvents()
        QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        third = r3_saves["E"] if which == "cancel" else r3_saves["A"]
        _r3_load(app, wk, ev, _r4_second(which, r3_saves))
        _r3_load(app, wk, ev, third)
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        assert len(sent) == 1 and wk.timeline == 4
        _r3_end(app, w, wk)
        _r3_week(w, wk)  # the A-screen click from before is dropped here (older generation)
        st = wk._core.state
        assert st.compute_state_hash() == _r3_control(third).state.compute_state_hash()
        assert any("구호 발주·취소 1건은 적용하지 않았습니다" in m for m in ev["msgs"])
    finally:
        _dispose_window(w)


# ---------------------------------------------------------------- ETS-M45-R7-LOAD-BOUNDARY (region edits across loads)
def _r7_split_pick(st_a, st_b):
    """A Prussian land region (not Posen) with the same provinces in saves A and B, and a province whose split the
    engine allows in both: the edit a player could make on either screen."""
    from game.core.commands import SplitRegionCommand
    from game.geo.region_edit import check_split

    for r in range(int(st_a.region_id.shape[0])):
        if r == _posen(st_a) or int(st_a.region_owner_country_id[r]) != PRU or int(st_a.region_node_type[r]) != 0:
            continue
        provs = tuple(int(st_a.province_uid[i]) for i in np.flatnonzero(st_a.province_region_id == r))
        provs_b = tuple(int(st_b.province_uid[i]) for i in np.flatnonzero(st_b.province_region_id == r))
        if len(provs) < 2 or provs != provs_b or int(st_a.region_uid[r]) != int(st_b.region_uid[r]):
            continue
        for u in provs:
            cmd = SplitRegionCommand(PRU, int(st_a.region_uid[r]), (u,), provs)
            if check_split(st_a, cmd, PRU).ok and check_split(st_b, cmd, PRU).ok:
                return r, u
    raise AssertionError("no Prussian region both saves allow to split")


def _r7_send(ri, kind, split_pick, name="R7 시험 이름"):
    """Open the edit window on the shown screen (Posen for a rename, the picked region for a split)."""
    if kind == "rename":
        dlg = ri.open_rename_dialog()
        dlg.set_name(name)
    else:
        ri.set_selected_region(split_pick[0])
        dlg = ri.open_split_dialog()
        dlg.toggle_province(split_pick[1])
    assert dlg is not None
    return dlg


def _r7_session(monkeypatch, r3_saves):
    w, app, wk, ri, ev = _r3_session(monkeypatch, r3_saves["A"])
    a = load_simulation(r3_saves["A"], experiment=context_of(_core())).state
    b = load_simulation(r3_saves["B"], experiment=context_of(_core())).state
    p = _posen(a)
    # the boundary under test: two different games whose Posen has the same uid, name and provinces
    assert a.compute_state_hash() != b.compute_state_hash()
    assert int(a.region_uid[p]) == int(b.region_uid[p]) and a.region_display_names[p] == b.region_display_names[p]
    assert np.array_equal(a.province_region_id == p, b.province_region_id == p)
    return w, app, wk, ri, ev, _r7_split_pick(a, b)


@pytest.mark.parametrize("kind", ["rename", "split"])
@pytest.mark.parametrize("when", ["window_open", "queued"])
def test_r7_edit_from_save_a_is_not_applied_to_save_b_with_the_same_region(monkeypatch, r3_saves, kind, when):
    """Codex Windows review of R5/R6: a rename / split window opened on save A's screen and sent after save B was
    loaded (B's region has the same permanent uid, name and provinces, so the engine's own checks pass) was applied
    to B; likewise a request sent on A and still queued when B was loaded. Now the request carries A's load generation
    and the worker drops it after the successful load: B runs exactly as with no edit, the drop is reported, and an
    edit made on B's own screen is applied."""
    w, app, wk, ri, ev, pick = _r7_session(monkeypatch, r3_saves)
    try:
        sent: list = []
        ri.command_emitted.connect(sent.append)
        dlg = _r7_send(ri, kind, pick)
        if when == "queued":
            dlg._on_run()
        _r3_load(app, wk, ev, r3_saves["B"])
        if when == "window_open":
            dlg._on_run()  # the window from A's screen is still open after B is shown
        (cmd,) = sent
        _r3_end(app, w, wk)
        st = wk._core.state
        n_r = int(st.region_id.shape[0])
        _r3_week(w, wk)
        # the outcome first (what R5/R6 got wrong), then how: A's generation in the request
        assert int(st.region_id.shape[0]) == n_r and "R7 시험 이름" not in st.region_display_names
        assert st.compute_state_hash() == _r3_control(r3_saves["B"]).state.compute_state_hash()
        assert getattr(cmd, "timeline", None) == 1 and wk.timeline == 2
        assert any("주 편집(이름 변경·분할) 요청 1건은 적용하지 않았습니다" in m for m in ev["msgs"])
        # B's own screen: its generation, and the same edit is applied
        assert ri._diff.edit_facts.timeline == 2
        ri.set_selected_region(_posen(st))
        _r7_send(ri, kind, pick)._on_run()
        assert sent[-1].timeline == 2
        _r3_week(w, wk)
        if kind == "rename":
            assert st.region_display_names[_posen(st)] == "R7 시험 이름"
        else:
            assert int(st.region_id.shape[0]) == n_r + 1
        assert R.errors(st) == []
    finally:
        _dispose_window(w)


def test_r7_without_the_guard_the_edit_from_save_a_hits_save_b(monkeypatch, r3_saves):
    """The defect itself (what R5/R6 did): with the worker's new drop switched off, the rename sent from save A's
    window after save B was loaded renames B's region. This proves the save pair reaches the boundary."""
    from game.ui.worker import SimWorker

    monkeypatch.setattr(SimWorker, "_drop_stale_edit_commands", lambda self, cmds: cmds)
    w, app, wk, ri, ev, pick = _r7_session(monkeypatch, r3_saves)
    try:
        dlg = _r7_send(ri, "rename", pick)
        _r3_load(app, wk, ev, r3_saves["B"])
        dlg._on_run()
        _r3_end(app, w, wk)
        _r3_week(w, wk)
        st = wk._core.state
        assert st.region_display_names[_posen(st)] == "R7 시험 이름"
    finally:
        _dispose_window(w)


@pytest.mark.parametrize("kind", ["rename", "split"])
@pytest.mark.parametrize("when", ["window_open", "queued"])
def test_r7_failed_load_keeps_edit_windows_and_queued_requests(monkeypatch, r3_saves, kind, when):
    """A load that fails replaces nothing: the window opened on the running game and a request already queued are
    still applied to it, exactly as in a game where no load was tried."""
    import game.ui.main_window as mw

    warned: list = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))  # the real dialog is modal
    w, app, wk, ri, ev, pick = _r7_session(monkeypatch, r3_saves)
    try:
        sent: list = []
        ri.command_emitted.connect(sent.append)
        dlg = _r7_send(ri, kind, pick)
        if when == "queued":
            dlg._on_run()
        _r3_load(app, wk, ev, r3_saves["bad"], ok=False)
        if when == "window_open":
            dlg._on_run()
        (cmd,) = sent
        assert wk.timeline == 1 and len(warned) == 1
        _r3_end(app, w, wk)
        st = wk._core.state
        n_r = int(st.region_id.shape[0])
        _r3_week(w, wk)
        ref = load_simulation(r3_saves["A"], experiment=context_of(_core()))
        ref.set_player_country(PRU)
        ref.enqueue_commands([cmd])
        _ai_step(ref)
        assert st.compute_state_hash() == ref.state.compute_state_hash()
        if kind == "rename":
            assert st.region_display_names[_posen(st)] == "R7 시험 이름"
        else:
            assert int(st.region_id.shape[0]) == n_r + 1
        assert not any("주 편집" in m and "적용하지 않았습니다" in m for m in ev["msgs"])
        assert getattr(cmd, "timeline", None) == 1  # the running game's generation, unchanged by the failed load
    finally:
        _dispose_window(w)


def test_r7_edit_commands_keep_their_log_key_and_a_missing_generation_is_kept():
    """The generation is the window's, not the game's: the engine's command log key is unchanged, and requests
    without one (-1, not from a window) are kept by the worker as before."""
    from game.core.commands import RenameRegionCommand, SplitRegionCommand
    from game.ui.worker import SimWorker

    a = RenameRegionCommand(PRU, 7, "x", expected_name="y", timeline=3)
    b = RenameRegionCommand(PRU, 7, "x", expected_name="y")
    assert a.to_log_key() == b.to_log_key() and b.timeline == -1
    s = SplitRegionCommand(PRU, 7, (1,), (1, 2), timeline=3)
    assert s.to_log_key() == SplitRegionCommand(PRU, 7, (1,), (1, 2)).to_log_key()
    fake = type("W", (), {"_timeline": 3, "status_message": type("S", (), {"emit": lambda self, m: None})()})()
    kept = SimWorker._drop_stale_edit_commands(fake, [a, b, s, RenameRegionCommand(PRU, 7, "x", timeline=2)])
    assert kept == [a, b, s]
