"""Opt-in product entry of the 2100 settlement preview (ETS-ENDGAME-UI-RAW-R1, default OFF, display only).

``EARTHTOSPACE_ENDGAME_PREVIEW=1`` adds the menu entry "2100 결산 미리보기(시험)" to the main window. Unset, the app
never imports this package (build/m2_app.py). What it does, and nothing more:
- the window reads one read-only StateSnapshot through ``worker.read_snapshot()`` when it is opened or refreshed, and
  shows ``endgame.player_view``: raw values of that week only, labelled with that week ("기준 시점 ... (지금 값)").
  While it stays open and the game goes on, it says the game has moved on, until "새로 고침" reads again;
- when the game is in 2100, or past it, a notice says so once per phase in this window ("미리보기 열기" /
  "계속 플레이"). It names the week it appeared and shows the current week on its own line while it stays open. A
  load closes the notice of the game before; the loaded game's phase is told once again. It does not pause or end
  the game and remembers nothing outside this window;
- it sends no command, writes no state or file and keeps no 2100 copy: a past 2100 that the save does not hold is
  never rebuilt.
"""

from __future__ import annotations

import html
import os

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from endgame.calendar import year_and_week
from endgame.player_view import arrival_notice, build_player_view, phase_of

ENV = "EARTHTOSPACE_ENDGAME_PREVIEW"
MENU_TEXT = "2100 결산 미리보기(시험)"


def enabled(environ=None) -> bool:
    v = (os.environ if environ is None else environ).get(ENV, "").strip().lower()
    return v in ("1", "on", "true", "yes")


def _date(start_year: int, week: int) -> str:
    y, w = year_and_week(start_year, week)
    return f"{y}년 {w}주차"


def view_html(v, settlement: bool = False) -> str:
    """The player view as simple, wrapping rich text (nothing is cut; long text scrolls down)."""
    e = html.escape
    out = [f"<p><b>기준 시점: {e(v.reference_date)} (지금 값)</b></p>"]
    if settlement:  # ETS-M5C-ENDGAME-2100-A is on as well: this window is not the settlement
        from endgame.settlement_text import T

        out.append(f"<p><b>{e(T['ko']['preview'])}</b></p>")
    out += [f"<p>{e(x)}</p>" for x in v.when]
    out.append("<p><b>아직 정하지 않은 것</b></p><ul>" + "".join(f"<li>{e(x)}</li>" for x in v.limits) + "</ul>")
    out.append("<p><b>나라별 원자료</b> (결산 비중 위신 30% · GDP 30% · 우주 인구·자급 25% · 마일스톤 15%, "
               "각 항목 점수와 합계는 미정)</p><ul>")
    for r in v.rows:
        same = f" (동일 위신: {e(', '.join(r.equal_prestige_with))})" if r.equal_prestige_with else ""
        scope = f" [{e(r.scope)}]" if r.scope else ""
        mm = f" (기록이 서로 맞지 않는 마일스톤 {r.milestone_mismatch}개: 개수에 넣지 않음)" if r.milestone_mismatch else ""
        me = " (나)" if r.is_player else ""
        out.append(f"<li><b>{e(r.name)}{me}</b>: 위신 {e(r.prestige_label)}{same}, 지난주 GDP {r.gdp:,.0f}{scope}, "
                   f"우주 인구 {r.space_pop:,}명{scope}, 마일스톤 {r.milestones}/11{mm}, 점수 미정</li>")
    out.append("</ul>")
    out += [f"<p>{e(x)}</p>" for x in v.equal_prestige]
    if v.own_bases:
        out.append("<p><b>내 우주 거점</b></p><ul>")
        for b in v.own_bases:
            kept = "아직 계산 전" if b.self_sufficiency_stored is None else f"{b.self_sufficiency_stored:.1f}"
            out.append(f"<li>{e(b.name)}: 인구 {b.pop:,}명, 자급률(누적) {kept}, 이번 주 {b.self_sufficiency_now:.1f}</li>")
        out.append("</ul>")
    out.append(f"<p>{e(v.sol)}</p>")
    return "".join(out)


def _fit(dlg: QDialog, w: int, h: int) -> None:
    screen = dlg.screen() or (dlg.parentWidget().screen() if dlg.parentWidget() else None)
    if screen is not None:
        g = screen.availableGeometry()
        w, h = min(w, int(g.width() * 0.9)), min(h, int(g.height() * 0.85))
    dlg.resize(w, h)


class PreviewDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(MENU_TEXT)
        self.setModal(False)
        lay = QVBoxLayout(self)
        self.stale = QLabel("")
        self.stale.setWordWrap(True)
        self.stale.setVisible(False)
        self.body = QTextBrowser()
        self.body.setOpenLinks(False)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        row = QHBoxLayout()
        self.refresh_btn = QPushButton("새로 고침")
        self.close_btn = QPushButton("닫기")
        row.addStretch(1)
        row.addWidget(self.refresh_btn)
        row.addWidget(self.close_btn)
        lay.addWidget(self.stale)
        lay.addWidget(self.body, 1)
        lay.addLayout(row)
        self.close_btn.clicked.connect(self.close)
        self.view = None
        self.week = -1
        _fit(self, 680, 620)


class NoticeDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setModal(False)
        lay = QVBoxLayout(self)
        self.text = QLabel("")
        self.text.setWordWrap(True)
        self.now = QLabel("")  # the current week, kept up to date while the notice stays open
        self.now.setWordWrap(True)
        row = QHBoxLayout()
        self.open_btn = QPushButton("결산 미리보기 열기")
        self.continue_btn = QPushButton("계속 플레이")
        row.addStretch(1)
        row.addWidget(self.open_btn)
        row.addWidget(self.continue_btn)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.now)
        lay.addLayout(row)
        self.continue_btn.clicked.connect(self.close)
        self.phase = ""
        self.week = -1  # the week it appeared
        _fit(self, 520, 220)


class EndgamePreview(QObject):
    """The menu entry, the preview window and the once-per-phase notice of one MainWindow (UI memory only)."""

    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self.action = win.menuBar().addAction(MENU_TEXT)
        self.action.triggered.connect(self.open_preview)
        self.dialog: PreviewDialog | None = None
        self.notice: NoticeDialog | None = None
        self.noticed: set[str] = set()
        self.start_year = int(win.worker.read_snapshot().start_year)
        self.week = -1
        self.loading = False
        # A load sends timeline_changed, then the loaded game's first week, then load_finished (game.ui.worker).
        win.worker.timeline_changed.connect(self.on_new_game)
        win.worker.state_diff_ready.connect(self.on_week)
        win.worker.load_finished.connect(self.on_load)
        # the game may already be in or past 2100 (a loaded save): tell it once the window is up
        week = int(win.worker.read_snapshot().current_week)
        QTimer.singleShot(0, lambda: self.on_week_number(week))

    # ---------------------------------------------------------------- reading
    def _read(self):
        snap = self.win.worker.read_snapshot()
        return snap, build_player_view(snap, int(self.win.worker.player_country_id))

    def open_preview(self) -> PreviewDialog:
        if self.dialog is None:
            self.dialog = PreviewDialog(self.win)
            self.dialog.refresh_btn.clicked.connect(self.refresh)
        self.refresh()
        self.dialog.show()
        self.dialog.raise_()
        return self.dialog

    def refresh(self) -> None:
        if self.dialog is None:
            return
        snap, view = self._read()
        self.dialog.view, self.dialog.week = view, int(snap.current_week)
        self.week = int(snap.current_week)
        bar = self.dialog.body.verticalScrollBar()
        keep = bar.value()
        self.dialog.body.setHtml(view_html(view, snap.endgame is not None))
        bar.setValue(min(keep, bar.maximum()))
        self._mark_stale()

    def _mark_stale(self) -> None:
        d = self.dialog
        if d is None or d.view is None:
            return
        moved = self.week != d.week
        d.stale.setVisible(moved)
        d.stale.setText(f"이 내용은 {d.view.reference_date} 기준입니다. 게임은 그 뒤로 계속되어 지금은 "
                        f"{_date(self.start_year, self.week)}입니다. '새로 고침'을 누르면 지금 값으로 다시 읽습니다."
                        if moved else "")

    # ---------------------------------------------------------------- game progress (display only)
    def on_week(self, diff) -> None:
        loaded, self.loading = self.loading, False
        self.on_week_number(int(diff.tick.week), loaded=loaded)

    def on_week_number(self, week: int, loaded: bool = False) -> None:
        self.week = week
        self._mark_stale()
        self._show_now()
        phase = phase_of(self.start_year, week)
        if phase in self.noticed:
            return
        msg = arrival_notice(phase, _date(self.start_year, week), loaded,
                             getattr(self.win, "endgame_settlement", None) is not None)
        if msg is None:
            return
        self.noticed.add(phase)
        if self.notice is None:
            self.notice = NoticeDialog(self.win)
            self.notice.open_btn.clicked.connect(self._open_from_notice)
        self.notice.phase, self.notice.week = phase, week
        self.notice.setWindowTitle(msg[0])
        self.notice.text.setText(msg[1])
        self.notice.show()
        self._show_now()
        self.notice.raise_()

    def _show_now(self) -> None:
        n = self.notice
        if n is not None and n.isVisible():
            n.now.setText(f"지금: {_date(self.start_year, self.week)}")

    def _open_from_notice(self) -> None:
        if self.notice is not None:
            self.notice.close()
        self.open_preview()

    def on_new_game(self, _timeline=None) -> None:
        """A save was loaded (another game, an earlier save of this one, or the same save again), before its first
        week is shown: the notice of the game before is closed and cleared, the loaded game's start year is read
        and its phase will be told once again if it is 2100 or later."""
        if self.notice is not None:
            self.notice.close()
            self.notice.phase, self.notice.week = "", -1
            self.notice.text.setText("")
            self.notice.now.setText("")
        self.start_year = int(self.win.worker.read_snapshot().start_year)
        self.noticed.clear()
        self.loading = True

    def on_load(self, diff) -> None:
        """The load is complete: an open window shows the loaded game's own values."""
        if self.loading:  # no week was shown for it yet
            self.on_week(diff)
        if self.dialog is not None and self.dialog.isVisible():
            self.refresh()


def install(win, force: bool = False):
    """Attach the preview to a MainWindow. Returns the controller, or None when the switch is off or the window lacks
    what it needs (the game then runs exactly as before)."""
    if not (force or enabled()):
        return None
    existing = getattr(win, "endgame_preview", None)
    if existing is not None:
        return existing
    try:
        ctl = EndgamePreview(win)
    except Exception as exc:  # noqa: BLE001 - a broken optional view must never stop the game
        status = getattr(win, "_lbl_status", None)
        if status is not None:
            status.setText(f"2100 결산 미리보기를 켤 수 없습니다 · {type(exc).__name__}: {exc}")
        return None
    win.endgame_preview = ctl
    return ctl
