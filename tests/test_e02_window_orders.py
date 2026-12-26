"""E02-SESSION-TAX-R1, the window's other orders: law, research, production method, trade routes, launches, launch-site leases,
bills, treaties, customs unions and answers to movements are bound to their game like the tax order.

Before, each of them went from game A into game B's week. The six a normal 2035 game can give in week 0 (law, research,
production method, trade route, launch, lease) were carried out there, a launch and a lease with B's money. Same saves and
control game as tests/test_e02_session_tax.py.
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import numpy as np
from test_e02_session_tax import USA, _control, _load, _same, _set_tax, _week, saves, win  # noqa: F401 - fixtures

from game.core import commands as C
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
