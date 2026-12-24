"""ETS-M5C-ENDGAME-2100-A: the settlement window in the real main window (Korean / English, narrow windows, screen scale).

The player's country is played by nobody here (no AI for it, as in the game); every other country is run by the AI.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import pytest

from endgame.settlement_text import T, build_view
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
from test_endgame_settlement import SCENARIOS, W01, _near
from test_m5b_arcadia_ui import game_font  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("PySide6")


def _settle(app):
    for _ in range(4):
        app.processEvents()


def _win(key: str, monkeypatch, on: bool = True, player: int = 0, preview: bool = False):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    from endgame.settlement_ui import install

    if on:
        monkeypatch.setenv("EARTHTOSPACE_ENDGAME_SETTLEMENT", "1")
    else:
        monkeypatch.delenv("EARTHTOSPACE_ENDGAME_SETTLEMENT", raising=False)
    w = MainWindow(str(ROOT / SCENARIOS[key]), player_country_id=player, start_worker=False)
    pre = None
    if preview:
        from endgame.ui import install as install_preview

        pre = install_preview(w, force=True)
    ctl = install(w)
    w.resize(1460, 900)
    w.show()
    _settle(app)
    return app, w, ctl, pre


def _week(w, app, player: int = 0):
    w.worker.state_diff_ready.emit(w.worker._execute_one_week(False, 1, player))
    _settle(app)


def _jump(w, ctl, week: int) -> None:
    """Separate test fixture: this window's in-memory copy only."""
    from endgame.settlement import attach

    core = w.worker._core
    core.state.current_week = week
    core.endgame = attach(core.state)
    ctl._take(w.worker.read_snapshot())


def _fits(app, dlg, texts=()) -> None:
    """Nothing is cut: no sideways scrolling, whole buttons and whole wrapped labels."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtWidgets import QPushButton

    _settle(app)
    g = dlg.screen().availableGeometry()
    assert dlg.width() <= g.width() and dlg.height() <= g.height()
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.text() and b.width() >= b.sizeHint().width() and b.height() >= b.sizeHint().height(), (b.text(), b.size())
            assert dlg.rect().contains(QRect(b.mapTo(dlg, b.rect().topLeft()), b.size())), b.text()
    if hasattr(dlg, "body"):
        assert dlg.body.horizontalScrollBar().maximum() == 0
        assert dlg.body.document().size().width() <= dlg.body.viewport().width() + 1
    flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
    for label in texts:
        need = label.fontMetrics().boundingRect(QRect(0, 0, label.width(), 10_000), flags, label.text())
        assert label.text() and need.width() <= label.width() and need.height() <= label.height(), (label.text(), label.size())


def test_off_the_window_does_not_exist(monkeypatch):
    app, w, ctl, _ = _win("2035", monkeypatch, on=False)
    try:
        assert ctl is None and w.worker._core.endgame is None
        assert T["ko"]["menu"] not in [a.text() for a in w.menuBar().actions()]
    finally:
        w.close()


@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_from_2099_to_2101_with_load_and_rollback(key, monkeypatch, tmp_path, game_font):  # noqa: F811
    app, w, ctl, _ = _win(key, monkeypatch)
    try:
        assert T["ko"]["menu"] in [a.text() for a in w.menuBar().actions()]
        _jump(w, ctl, W01[key] - 1)
        p0 = save_simulation(w.worker._core, tmp_path / "2099.sgs")
        dlg = ctl.open_window()
        assert dlg.view.phase == "waiting" and "아직 결산 전입니다" in dlg.body.toPlainText()
        for n in range(53):
            _week(w, app)
            assert dlg.view.phase == ("recording" if n < 52 else "confirmed")
            assert ctl.notice is None or n == 52
            if n < 52:
                assert dlg.body.toPlainText().startswith(f"2100년 기록 중: {n}/52주")
        led = w.worker._core.endgame
        assert ctl.notice.isVisible() and ctl.notice.windowTitle() == "2100년 결산 확정"
        assert "1위: " in ctl.notice.text.text() and ctl.notice.now.text() == "지금: 2101년 1주차"
        week = w.worker._core.current_week
        ctl.notice.continue_btn.click()
        _settle(app)
        assert not ctl.notice.isVisible() and w.worker._core.current_week == week
        confirmed = dlg.body.toPlainText()
        for r in led.settlement.rows:
            assert r.name in confirmed
        for _ in range(3):
            _week(w, app)
        assert dlg.body.toPlainText() == confirmed and dlg.now.text() == "지금: 2101년 4주차"  # the settled text never moves
        assert w.worker._core.endgame is led and not ctl.notice.isVisible()
        p1 = save_simulation(w.worker._core, tmp_path / "2101.sgs")
        # rollback to 2099: no settlement is shown; the year played again tells it once more, with the same result
        w.worker._try_load(str(p0), 0, 1)
        _settle(app)
        assert dlg.view.phase == "waiting" and not ctl.notice.isVisible() and w.worker._core.endgame.settlement is None
        for _ in range(53):
            _week(w, app)
        assert ctl.notice.isVisible() and dlg.body.toPlainText() == confirmed and w.worker._core.endgame == led
        # a save that already holds the settlement: shown as stored, not announced as new
        w.worker._try_load(str(p1), 0, 1)
        _settle(app)
        assert not ctl.notice.isVisible() and dlg.body.toPlainText() == confirmed and dlg.now.text() == "지금: 2101년 4주차"
        _week(w, app)
        assert not ctl.notice.isVisible() and w.worker._core.endgame == led
    finally:
        w.close()


def test_a_failed_load_changes_nothing(monkeypatch, tmp_path):
    app, w, ctl, _ = _win("2035", monkeypatch)
    from PySide6.QtWidgets import QMessageBox

    told = []  # the window's own modal warning would wait for a click
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: told.append(a[2]))
    try:
        led = w.worker._core.endgame
        (tmp_path / "x.sgs").write_bytes(b"no save")
        assert w.worker._try_load(str(tmp_path / "x.sgs"), 0, 1) is None
        assert w.worker._core.endgame is led and not ctl.loading and len(told) == 1
    finally:
        w.close()


def test_a_save_with_a_foreign_record_fails_in_the_game_as_any_failed_save(monkeypatch, tmp_path):
    app, w, ctl, _ = _win("2035", monkeypatch)
    said = []
    w.worker.status_message.connect(said.append)
    try:
        p = tmp_path / "game.sgs"
        w.worker._write_save(str(p), 0)
        data = p.read_bytes()
        own, w.worker._core.endgame = w.worker._core.endgame, _near(week=3380 + 99).endgame
        w.worker._write_save(str(p), 0)
        assert said[0].startswith("저장 완료") and "저장 실패" in said[1] and "기존 파일은 그대로" in said[1]
        assert p.read_bytes() == data and [f.name for f in tmp_path.iterdir()] == ["game.sgs"]
        w.worker._core.endgame = own
        w.worker._write_save(str(p), 0)
        assert said[2].startswith("저장 완료") and p.read_bytes() == data
    finally:
        w.close()


def _states():
    """(name, ledger, week) of the texts worth fitting: before, recording, confirmed, shared first, HOLD, past 2100."""
    a = _near()
    waiting = a.endgame
    while a.current_week < W01["2035"] + 52:
        a.step_week()
    done = a.endgame
    s = done.settlement
    two = dataclasses.replace(s, rows=tuple(dataclasses.replace(r, rank=1, total_exact=s.winners[0].total_exact)
                                            if r.uid == s.rows[-1].uid else r for r in s.rows))
    held = dataclasses.replace(s, status="HOLD", reasons=(("weeks_missing", -1, "42"),
                                                          *(("self_sufficiency_unknown", r.uid, "") for r in s.rows)))
    w = s.week
    return [("waiting", waiting, w - 53), ("recording", dataclasses.replace(done, settlement=None), w - 1),
            ("confirmed", done, w + 3), ("shared", dataclasses.replace(done, settlement=two), w),
            ("hold", dataclasses.replace(done, settlement=held), w), ("late", _near(week=w + 99).endgame, w + 99)]


def test_nothing_is_cut_in_either_language_or_a_narrow_window(monkeypatch, game_font):  # noqa: F811
    app, w, ctl, _ = _win("2035", monkeypatch)
    out = os.environ.get("ETS_SETTLEMENT_SHOTS")
    try:
        ratio = app.primaryScreen().devicePixelRatio()
        assert ratio == float(os.environ.get("ETS_EXPECT_SCALE", ratio))
        dlg = ctl.open_window()
        for name, led, week in _states():
            for _ in ("ko", "en"):
                ctl.ledger, ctl.week, ctl.player_uid = led, week, led.series[0].uid if led.series else -1
                ctl._show()
                screen = dlg.screen().availableGeometry()  # smaller than 680 at 125 % and 150 % here
                for width in (min(680, screen.width()), 420, 300):
                    dlg.resize(width, min(560, screen.height()))
                    _fits(app, dlg, [dlg.now])
                    assert dlg.width() == width  # the narrowest window really is that narrow
                    if out:
                        dlg.grab().save(str(Path(out) / f"{name}_{ctl.lang}_{width}_{ratio:g}.png"))
                if led.settlement is not None:
                    ctl._tell()
                    for width in (520, 320):
                        ctl.notice.resize(width, 100)
                        _fits(app, ctl.notice, [ctl.notice.text, ctl.notice.now])
                        assert ctl.notice.width() == width
                    if out:
                        ctl.notice.grab().save(str(Path(out) / f"notice_{name}_{ctl.lang}_{ratio:g}.png"))
                    ctl.notice.close()
                dlg.lang_btn.click()
        assert ctl.lang == "ko" and dlg.windowTitle() == T["ko"]["menu"] == ctl.action.text()
    finally:
        w.close()


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_nothing_is_cut_at_a_screen_scale(scale, game_font):  # noqa: F811
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale, ETS_EXPECT_SCALE=scale)
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__)), "-k",
                          "either_language"], env=env, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=600, cwd=ROOT)
    assert out.returncode == 0 and "1 passed" in out.stdout, out.stdout[-3000:]


def test_the_preview_says_it_is_not_the_settlement(monkeypatch):
    app, w, ctl, pre = _win("2035", monkeypatch, preview=True)
    try:
        _jump(w, ctl, W01["2035"] - 1)
        for _ in range(53):
            _week(w, app)
        text = pre.open_preview().body.toPlainText()
        assert T["ko"]["preview"] in text and "점수 미정" in text and "1위" not in text
        assert "2100년 결산은 '2100 결산(시험)' 창에 따로 저장되어 있고" in pre.notice.text.text()
        # the same moment: prestige, milestones agree; the preview shows last week's GDP, the settlement the year's mean
        s = w.worker._core.endgame.settlement
        shown = {r.tag: r for r in pre.dialog.view.rows}
        settled = {r.tag: r for r in s.rows}
        assert shown.keys() == settled.keys()
        for tag, b in settled.items():
            assert (shown[tag].prestige, shown[tag].milestones) == (b.prestige, len(b.milestones))
        me = next(r for r in shown.values() if r.is_player)
        mine = settled[me.tag]
        assert me.gdp == mine.gdp_weeks[-1] and me.space_pop == sum(x.pop for x in mine.sites)
        assert build_view(w.worker._core.endgame, s.week, mine.uid, "ko").phase == "confirmed"
    finally:
        w.close()


def test_a_country_released_and_played_becomes_the_windows_player(monkeypatch):
    app, w, ctl, _ = _win("2035", monkeypatch, player=3)
    try:
        ctl.open_window()
        w.worker.set_player_country(1)
        _week(w, app, 1)
        assert ctl.player_uid == int(SimulationCore.load_scenario(ROOT / SCENARIOS["2035"]).state.country_uid[1])
    finally:
        w.close()
