"""Engine 1.0: reopening the explore page with "자전 표시" (spin guides) left ON (independent Windows check, since #76).

Reproduction on main ea4b917: open the page, turn "자전 표시" on, close the page, open it again. The session is kept
between pages (cameras, loaded assets and ``show_spin``), so the new page's ``_make_bar`` restored the button with
``setChecked(True)`` AFTER connecting ``toggled`` to ``_set_spin``; ``_set_spin`` then called ``self.gl.update()``
before ``self.gl`` existed (widget.py:372 ``_set_spin``): AttributeError "'Engine1Page' object has no attribute 'gl'".
It is raised inside a Qt slot, so PySide6 hands it to ``sys.excepthook`` (printed traceback; in a frozen build the
excepthook of the app) instead of to the constructor: the checks below record every slot exception and fail on any.

Fix (widget.py ``_make_bar`` only): the spin button takes its initial checked state from the session BEFORE its
signal is connected; clicks after that work as before. Default OFF, the spin numbers, other buttons and saves are
untouched. Qt offscreen (no GL draw), as tests/test_engine1_app.py.
"""

from __future__ import annotations

import sys

import pytest
from test_engine1_app import fake_win  # noqa: F401 - the same window stand-in as the controller tests


@pytest.fixture(autouse=True)
def slot_errors(monkeypatch):
    """Every exception raised in a Qt slot (PySide6 reports them through sys.excepthook): none may happen."""
    seen: list[str] = []
    monkeypatch.setattr(sys, "excepthook", lambda t, v, tb: seen.append(f"{t.__name__}: {v}"))
    yield seen
    assert seen == [], seen


def _install(w):
    from game.engine1 import install

    ctl = install(w, force=True)
    w._view_stack.setCurrentWidget(w.viewport)
    return ctl


def _status(w) -> str:
    return w._lbl_status.text()


def test_reopen_with_spin_on_opens_the_page_with_the_button_still_on(fake_win):  # noqa: F811
    app, w = fake_win
    ctl = _install(w)
    assert ctl.open()
    assert ctl.session.show_spin is False and not ctl.page.btn_spin.isChecked()  # default OFF
    ctl.page.btn_spin.setChecked(True)  # the player turns the spin guides on
    assert ctl.session.show_spin is True
    ctl.page.exit_requested.emit()  # close
    assert ctl.page is None
    assert ctl.open(), _status(w)  # reopen: failed before the fix (AttributeError on self.gl)
    assert "AttributeError" not in _status(w)
    page = ctl.page
    assert page is not None and w._view_stack.currentWidget() is page and hasattr(page, "gl")
    assert page.btn_spin.isChecked() and ctl.session.show_spin is True  # the choice is kept, not reset
    page.btn_spin.setChecked(False)  # and the button still drives the session after the reopen
    assert ctl.session.show_spin is False
    page.btn_spin.setChecked(True)
    assert ctl.session.show_spin is True
    assert ctl.counters["opened"] == 2


@pytest.mark.parametrize("cycles", [1, 3])
def test_several_close_and_reopen_cycles_in_both_states(fake_win, cycles):  # noqa: F811
    app, w = fake_win
    ctl = _install(w)
    want = False
    for i in range(cycles * 2):
        assert ctl.open(), _status(w)
        assert ctl.page.btn_spin.isChecked() is want and ctl.session.show_spin is want
        want = not want
        ctl.page.btn_spin.setChecked(want)
        ctl.page.exit_requested.emit()
        assert ctl.page is None
    assert ctl.counters["opened"] == cycles * 2 == ctl.counters["closed"]


def test_a_new_page_on_a_session_with_spin_on_builds_without_touching_gl_early(fake_win):  # noqa: F811
    """The page itself (no controller): the constructor must not reach ``self.gl`` before making it."""
    from game.engine1.session import ExploreSession
    from game.engine1.widget import Engine1Page

    ses = ExploreSession()
    ses.show_spin = True
    page = Engine1Page(ses)
    try:
        assert page.btn_spin.isChecked() and ses.show_spin is True
        calls = []
        page.gl.update = lambda: calls.append(1)  # the slot still asks for a redraw after a click
        page.btn_spin.setChecked(False)
        assert ses.show_spin is False and calls == [1]
    finally:
        page.release()
        page.deleteLater()


def test_the_default_is_still_off_and_a_new_session_starts_off(fake_win):  # noqa: F811
    from game.engine1.session import ExploreSession
    from game.engine1.widget import Engine1Page

    ses = ExploreSession()
    assert ses.show_spin is False
    page = Engine1Page(ses)
    try:
        assert not page.btn_spin.isChecked() and ses.show_spin is False
    finally:
        page.release()
        page.deleteLater()
