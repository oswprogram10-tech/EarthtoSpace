"""E02-SESSION-TAX-R1, the window's other orders: law, research, production method, trade routes, launches, launch-site leases,
bills, treaties, customs unions and answers to movements are bound to their game like the tax order.

Before, each of them went from game A into game B's week. The six a normal 2035 game can give in week 0 (law, research,
production method, trade route, launch, lease) were carried out there, a launch and a lease with B's money. Same saves and
control game as tests/test_e02_session_tax.py.

The other eight are accepted only later in a game or with the opt-in 1836 test settings (all OFF by default). The last
part plays them where they ARE accepted: 2035 with an open trade route, 1836 with the existing settings and a SYNTHETIC
profile. No approved source file is needed: the bill is on the religion law, whose preferences are in the repository.
"""

from __future__ import annotations

import ast
import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest
from test_e02_session_tax import SCENARIO, USA, _control, _load, _same, _set_tax, _week, saves, win  # noqa: F401 - fixtures

from game.ai import evaluate_all_ai_countries
from game.core import commands as C
from game.core.constants import PROF_NAME_BY_ID
from game.core.experiment_save import session_context
from game.core.persistence import load_simulation, save_simulation
from game.diplomacy import customs_union as CU
from game.politics import civil_transition as CT
from game.ui.worker import GAME_ORDER_KO


def _by_hand(w) -> None:
    """The orders of a normal 2035 game, given with the panels' own controls."""
    pol, space, market, insp = w.politics_panel, w.space_agency_panel, w.market_panel, w.region_inspector
    pol._on_start_law()
    t = space._tech_table
    t.selectRow(next(i for i in range(t.rowCount()) if t.item(i, 0).data(257)))
    space._on_select_tech()
    space._on_launch()
    space._on_sign_lease()
    market._import_combo.setCurrentIndex(next(i for i in range(market._import_combo.count())
                                              if market._import_combo.itemData(i) != market._export_combo.currentData()))
    market._on_open_route()
    insp.set_selected_region(int(np.flatnonzero(w.worker._core.state.region_owner_country_id == USA)[0]))
    insp._bldg_table.selectRow(0)
    insp._on_toggle_pm()


# no route is open in week 0, and the opt-in 1836 systems are off: these are refused, but must not even get there after a load
REFUSED = [C.CloseTradeRouteCommand(USA, 0), C.ProposeBillCommand(USA, "law.a11_freedom"), C.WithdrawBillCommand(USA, 1),
           C.ProposeTreatyCommand(USA, 1, "nap", 4, 52), C.TreatyActionCommand(USA, 1, "sign"),
           C.ProposeCustomsUnionCommand(USA, (1,), 0.05), C.CustomsUnionActionCommand(USA, 1, "cu_sign"),
           C.RespondMovementCommand(USA, 1, "MAINTAIN")]


def _every_order(w) -> list:
    _set_tax(w, 3)
    _by_hand(w)
    for cmd in REFUSED:
        w.politics_panel.command_emitted.emit(cmd)
    out = list(w.worker._cmd_queue.queue)
    assert {type(c) for c in out} == set(GAME_ORDER_KO) and len(out) == len(GAME_ORDER_KO)
    assert {c.timeline for c in out} == {w.current_diff.timeline} == {w.worker.timeline}
    return out


def test_no_order_of_game_a_reaches_game_b(win, saves):  # noqa: F811
    w = win
    assert _load(w, saves / "a.sgs")
    n = len(_every_order(w))
    assert _load(w, saves / "b.sgs")
    _week(w)
    _same(w.worker._core, _control(saves / "b.sgs"))  # also the refusals are the control's
    said = [m for m in w.said if m.startswith("불러오기 전 게임에서 낸 명령 ")]
    assert len(said) == 1 and f"{n}건(" in said[0] and all(name in said[0] for name in GAME_ORDER_KO.values())


def test_every_order_of_the_running_game_goes_ahead_after_a_failed_load(win, saves):  # noqa: F811
    w = win
    assert _load(w, saves / "a.sgs")
    orders = [dataclasses.replace(c, timeline=-1) for c in _every_order(w)]
    assert not _load(w, saves / "bad.sgs")
    _week(w)
    _same(w.worker._core, _control(saves / "a.sgs", 1, orders))
    assert not any("적용하지 않았습니다" in m for m in w.said)


def test_every_order_the_window_can_give_is_bound_to_its_game():
    """A command class used by a screen has a filter: one of its own in the worker, or GAME_ORDER_KO."""
    own_filter = {"BuildModuleCommand", "ReleaseRegionCommand", "ResolveIndependenceCommand", "SettlementCommand",
                  "AckJournalCommand", "PlaceReliefOrderCommand", "CancelReliefOrderCommand", "RenameRegionCommand",
                  "SplitRegionCommand", "DeliveryContractCommand"}
    used = set()
    for path in (Path(__file__).resolve().parents[1] / "game" / "ui").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name.endswith("Command") and hasattr(C, name):
                    used.add(name)
    assert used == own_filter | {t.__name__ for t in GAME_ORDER_KO}
    assert all("timeline" in getattr(C, name).__dataclass_fields__ for name in used)


# ------------------------------------------------------------------ the eight orders where they are accepted
PRU, GBR, LIBERAL = 4, 3, "ideo.classical_liberalism"
TREATIES = {"ETS_M44A_TREATY_PILOT": "1"}
BILLS = {"ETS_POL21_EXPERIMENT": "1"}
CIVIL = {**BILLS, "ETS_M44_CIVIL_TRANSITION": "1"}


def _button(panel, text):
    from PySide6.QtWidgets import QPushButton

    return next(b for b in panel.findChildren(QPushButton) if b.text() == text)


def _pick(combo, data) -> None:
    combo.setCurrentIndex(combo.findData(data))


def _row(table, key) -> None:
    table.selectRow(next(r for r in range(table.rowCount()) if table.item(r, 0).data(256) == key))


def _open_route(w):
    m = w.market_panel
    _pick(m._import_combo, next(m._import_combo.itemData(i) for i in range(m._import_combo.count())
                                if m._import_combo.itemData(i) != m._export_combo.currentData()))
    m._on_open_route()


def _close_route(w):
    w.market_panel._route_table.selectRow(0)
    return _button(w.market_panel, "선택 무역로 폐쇄")


def _bill(w):
    _pick(w.politics_panel._bill_combo, "law.a11_freedom")
    return w.politics_panel._bill_propose_btn


def _treaty(w):
    _pick(w.politics_panel._treaty_partner_combo, GBR)
    return w.politics_panel._treaty_propose_btn


def _treaty_withdraw(w):
    _row(w.politics_panel._treaty_table, 1)
    return w.politics_panel._treaty_buttons["withdraw"]


def _union(w):
    for q, box in w.politics_panel._cu_invitees.items():
        box.setChecked(q == GBR)
    return w.politics_panel._cu_propose_btn


def _union_withdraw(w):
    _row(w.politics_panel._cu_table, 1)
    return w.politics_panel._cu_buttons["cu_withdraw"]


def _movement_waits(core) -> bool:
    return any(m["awaiting"] for m in core.state.pol21["civil"]["movements"])


def _routes_of(core):
    """What each open route carries: the market's own rule may use a closed route's place again in the same week."""
    st = core.state
    return [(int(i), int(st.route_exporter_market[i]), int(st.route_importer_market[i]), int(st.route_good_id[i]),
             float(st.route_volume[i])) for i in np.flatnonzero(st.route_active)]


def _treaty_of(core):
    return [(t["id"], t["status"]) for t in core.state.m44_treaty["treaties"]]


def _unions_of(core):
    return [(u["id"], u["status"]) for u in core.state.m44_treaty.get(CU.KEY, {"unions": []})["unions"]]


def _bills_of(core):
    return [(b["bill_id"], b["law_id"], b["stage"]) for b in core.state.pol21["bills"]["bills"]]


def _answers_of(core):
    return [(e["event"], e["week"]) for e in core.state.pol21["civil"]["ledger"]]


def _frozen(v):
    """A value with every array in it, also inside the test settings' blocks, as comparable bytes."""
    if isinstance(v, np.ndarray):
        return v.dtype.str, v.shape, v.tobytes()
    if isinstance(v, dict):
        return {k: _frozen(x) for k, x in v.items()}
    return [_frozen(x) for x in v] if isinstance(v, (list, tuple)) else v


def _same_game(core, control) -> None:
    for f in dataclasses.fields(core.state):
        assert _frozen(getattr(core.state, f.name)) == _frozen(getattr(control.state, f.name)), f.name
    assert core.get_state_hash() == control.get_state_hash()
    assert [(w, [c.to_log_key() for c in cs]) for w, cs in core.executed_commands_history] == \
        [(w, [c.to_log_key() for c in cs]) for w, cs in control.executed_commands_history]
    assert [(c.to_log_key(), r) for c, r in core.last_command_rejections] == \
        [(c.to_log_key(), r) for c, r in control.last_command_rejections]


def _orders_of(core, me: int) -> list[str]:
    """The player's orders applied since the game was opened."""
    return [c.to_log_key() for _w, cs in core.executed_commands_history for c in cs if int(c.country_id) == me]


# order: (settings, the way to a game that accepts it, the panel's button, the part of the game that it changes)
ACCEPTED = {
    C.CloseTradeRouteCommand: ({}, [_open_route], _close_route, _routes_of),
    C.ProposeBillCommand: (BILLS, [], _bill, _bills_of),
    C.WithdrawBillCommand: (BILLS, [_bill], lambda w: w.politics_panel._bill_withdraw_btn, _bills_of),
    C.ProposeTreatyCommand: (TREATIES, [], _treaty, _treaty_of),
    C.TreatyActionCommand: (TREATIES, [_treaty], _treaty_withdraw, _treaty_of),
    C.ProposeCustomsUnionCommand: (TREATIES, [], _union, _unions_of),
    C.CustomsUnionActionCommand: (TREATIES, [_union], _union_withdraw, _unions_of),
    C.RespondMovementCommand: (CIVIL, [_movement_waits], lambda w: w.politics_panel._civil_btns[CT.MAINTAIN], _answers_of),
}


def test_the_eight_accepted_later_are_the_refused_ones_above():
    assert set(ACCEPTED) == {type(c) for c in REFUSED}


@pytest.mark.parametrize("kind", ACCEPTED, ids=lambda k: k.__name__)
def test_an_accepted_order_stays_with_its_game_and_keeps_its_rule(monkeypatch, tmp_path, kind):
    """The panel's own button, in a game that accepts the order. Loaded over: nothing of it in game B, although B would
    accept it too. Not loaded over (also after a failed load): exactly what the engine does with the order, once."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    from game.ui.main_window import MainWindow

    settings, way, button, part = ACCEPTED[kind]
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    for k, v in settings.items():
        monkeypatch.setenv(k, v)
    if "ETS_POL21_EXPERIMENT" in settings:
        profile = tmp_path / "profile.json"
        profile.write_text(json.dumps({
            "pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data", "available": {"PRU": [LIBERAL]},
            "initial_share": [{"country": "PRU", "profession": p, "shares": {LIBERAL: 0.45}} for p in PROF_NAME_BY_ID],
        }), encoding="utf-8")
        monkeypatch.setenv("ETS_POL21_PROFILE", str(profile))
    me = PRU if settings else USA
    scenario = SCENARIO.with_name("scenario_1836.json") if settings else SCENARIO
    w = MainWindow(str(scenario), player_country_id=me, start_worker=False)
    try:
        said: list[str] = []
        w.worker.status_message.connect(said.append)

        def alone(path, weeks=1, orders=()):
            core = load_simulation(path, experiment=session_context(w.worker._started, w.worker._core))
            core.set_player_country(me)
            for k in range(weeks):
                core.enqueue_commands(list(orders) if k == 0 else [])
                core.enqueue_commands(evaluate_all_ai_countries(
                    core.create_snapshot(), [c for c in range(int(core.state.country_id.shape[0])) if c != me]))
                core.step_week()
            return core

        def give():
            b = button(w)
            assert b.isEnabled()
            b.click()
            order, = w.worker._cmd_queue.queue
            assert type(order) is kind and order.timeline == w.worker.timeline
            return dataclasses.replace(order, timeline=-1)

        _week(w)
        for step in way:
            if step is _movement_waits:
                for _ in range(80):
                    if _movement_waits(w.worker._core):
                        break
                    _week(w)
                assert _movement_waits(w.worker._core)
            else:
                b = step(w)
                if b is not None:
                    b.click()
                _week(w)
        core = w.worker._core
        save_simulation(core, tmp_path / "a.sgs")
        core.enqueue_commands([C.SetTaxRateCommand(me, 1, False)])
        core.apply_pending_commands()
        save_simulation(core, tmp_path / "b.sgs")  # the same week, another tax: it accepts the same order
        (tmp_path / "bad.sgs").write_bytes(b"not a save")

        # given in A, then B is loaded
        assert _load(w, tmp_path / "a.sgs")
        order = give()
        assert _load(w, tmp_path / "b.sgs")
        _week(w)
        plain, with_order = alone(tmp_path / "b.sgs"), alone(tmp_path / "b.sgs", 1, [order])
        assert part(with_order) != part(plain) and _orders_of(with_order, me) == [order.to_log_key()]  # B would accept it
        _same_game(w.worker._core, plain)
        assert sum(GAME_ORDER_KO[kind] in m and "적용하지 않았습니다" in m for m in said) == 1

        # given in A, a load fails: the order is A's and does what the engine always did with it, once
        assert _load(w, tmp_path / "a.sgs")
        assert give() == order
        assert not _load(w, tmp_path / "bad.sgs")
        _week(w)
        assert _orders_of(w.worker._core, me) == [order.to_log_key()]
        _same_game(w.worker._core, alone(tmp_path / "a.sgs", 1, [order]))
        _week(w)
        assert _orders_of(w.worker._core, me) == [order.to_log_key()]
        _same_game(w.worker._core, alone(tmp_path / "a.sgs", 2, [order]))

        # given on B itself
        assert _load(w, tmp_path / "b.sgs")
        give()
        _week(w)
        _same_game(w.worker._core, with_order)
    finally:
        w.worker.stop()
        w.close()
        app.processEvents()
