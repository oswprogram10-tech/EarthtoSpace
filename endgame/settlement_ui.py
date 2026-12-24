"""The window of the 2100 settlement (ETS-M5C-ENDGAME-2100-A, default OFF, display only).

``EARTHTOSPACE_ENDGAME_SETTLEMENT=1`` makes the game keep the record (game.core.engine) and adds the menu entry
"2100 결산(시험)" (build/m2_app.py). The window shows the stored record of a read-only StateSnapshot, in Korean or English.
When the settlement is made while playing, a notice says so once; it does not pause or end the game. Loading a save that
already holds a settlement shows no notice: nothing new happened, the window shows what is stored. It sends no command
and stores nothing (the language is remembered only while the window lives).
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from endgame.settlement import EndgameLedger
from endgame.settlement_text import T, build_view, date_text, settled_notice, view_html
from endgame.ui import NoticeDialog, _fit

MENU_TEXT = T["ko"]["menu"]


class SettlementDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.now = QLabel("")
        self.now.setWordWrap(True)
        self.lang_btn = QPushButton("")
        top = QHBoxLayout()
        top.addWidget(self.now, 1)
        top.addWidget(self.lang_btn)
        self.body = QTextBrowser()
        self.body.setOpenLinks(False)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.close_btn = QPushButton("")
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.close_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.body, 1)
        lay.addLayout(row)
        self.close_btn.clicked.connect(self.close)
        self.setMinimumSize(300, 260)
        self.view = None
        _fit(self, 680, 640)


class SettledNotice(NoticeDialog):
    """The notice, always tall enough for its wrapped text at the width it has."""

    def fit_height(self) -> None:
        self.layout().activate()
        self.setMinimumHeight(self.layout().totalHeightForWidth(self.width()))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt name)
        super().resizeEvent(event)
        self.fit_height()


class SettlementUi(QObject):
    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self.lang = "ko"
        self.dialog: SettlementDialog | None = None
        self.notice: SettledNotice | None = None
        self.action = win.menuBar().addAction(MENU_TEXT)
        self.action.triggered.connect(self.open_window)
        self.loading = False
        self._take(win.worker.read_snapshot())
        # A load sends timeline_changed, then the loaded game's first week, then load_finished (game.ui.worker).
        win.worker.timeline_changed.connect(self.on_new_game)
        win.worker.state_diff_ready.connect(self.on_week)
        win.worker.load_finished.connect(self.on_load)

    def _take(self, snap) -> None:
        self.ledger: EndgameLedger | None = snap.endgame
        self.week = int(snap.current_week)
        p = int(self.win.worker.player_country_id)
        self.player_uid = int(snap.country_uids[p]) if 0 <= p < int(snap.country_uids.shape[0]) else -1

    # ---------------------------------------------------------------- the window
    def open_window(self) -> SettlementDialog:
        if self.dialog is None:
            self.dialog = SettlementDialog(self.win)
            self.dialog.lang_btn.clicked.connect(self.switch_language)
        self._take(self.win.worker.read_snapshot())
        self._show()
        self.dialog.show()
        self.dialog.raise_()
        return self.dialog

    def switch_language(self) -> None:
        self.lang = "en" if self.lang == "ko" else "ko"
        self.action.setText(T[self.lang]["menu"])
        self._show()
        self._show_notice_text()

    def _show(self) -> None:
        d = self.dialog
        if d is None or self.ledger is None:
            return
        t = T[self.lang]
        d.setWindowTitle(t["menu"])
        d.lang_btn.setText(t["other"])
        d.close_btn.setText(t["close"])
        v = build_view(self.ledger, self.week, self.player_uid, self.lang)
        d.now.setText(v.now)
        if v != d.view:  # the text changes only with the record, the week or the language; keep the reading place
            bar = d.body.verticalScrollBar()
            keep = bar.value()
            d.view = v
            d.body.setHtml(view_html(v))
            bar.setValue(min(keep, bar.maximum()))

    # ---------------------------------------------------------------- game progress (display only)
    def on_week(self, diff) -> None:
        week = int(diff.tick.week)
        settling = self.ledger is not None and self.ledger.settlement is None and week >= self.ledger.first_week + 52
        if settling or (self.dialog is not None and self.dialog.isVisible()):
            self._take(self.win.worker.read_snapshot())
            self._show()
        self.week = week
        if settling and not self.loading and self.ledger is not None and self.ledger.settlement is not None:
            self._tell()
        self._show_notice_now()

    def _tell(self) -> None:
        if self.notice is None:
            self.notice = SettledNotice(self.win)
            self.notice.open_btn.clicked.connect(self._open_from_notice)
        self._show_notice_text()
        self.notice.show()
        self._show_notice_now()
        self.notice.raise_()

    def _show_notice_text(self) -> None:
        if self.notice is None or self.ledger is None or self.ledger.settlement is None:
            return
        title, text = settled_notice(self.ledger, self.lang)
        self.notice.setWindowTitle(title)
        self.notice.text.setText(text)
        self.notice.open_btn.setText(T[self.lang]["open"])
        self.notice.continue_btn.setText(T[self.lang]["go_on"])
        self._show_notice_now()
        self.notice.fit_height()

    def _show_notice_now(self) -> None:
        if self.notice is not None and self.ledger is not None:
            self.notice.now.setText(T[self.lang]["now"].format(d=date_text(self.lang, self.ledger.start_year, self.week)))

    def _open_from_notice(self) -> None:
        self.notice.close()
        self.open_window()

    def on_new_game(self, _timeline=None) -> None:
        """A save was loaded: the notice of the game before is closed; the loaded game's record replaces the old one."""
        if self.notice is not None:
            self.notice.close()
        self.loading = True
        self._take(self.win.worker.read_snapshot())

    def on_load(self, _diff) -> None:
        self.loading = False
        self._take(self.win.worker.read_snapshot())
        self._show()


def install(win):
    """Attach the window to a MainWindow whose game keeps the record; None (and nothing added) otherwise."""
    existing = getattr(win, "endgame_settlement", None)
    if existing is not None:
        return existing
    if win.worker.read_snapshot().endgame is None:
        return None
    win.endgame_settlement = SettlementUi(win)
    return win.endgame_settlement
