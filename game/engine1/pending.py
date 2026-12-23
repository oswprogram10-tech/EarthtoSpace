"""What the explore entry shows while the ephemeris files are being checked: progress and a way out, no sky at all.

No body, date or schematic is drawn here, so nothing can be mistaken for a checked position."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

STEPS = 1000
NOTE_W, BAR_W = 620, 320  # logical px


class PendingPage(QWidget):
    cancel_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Engine1Pending")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#Engine1Pending { background: #0C101A; } QLabel { color: #E2E8F0; }")
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addStretch(1)
        self.title = QLabel("천체력 파일을 확인하는 중")
        self.title.setObjectName("Engine1PendingTitle")
        self.note = QLabel("공식 파일의 크기와 내용을 끝까지 확인한 뒤 실제 날짜의 하늘을 엽니다.\n"
                           "확인이 끝날 때까지 천체는 표시하지 않습니다. 게임은 계속할 수 있습니다.")
        self.note.setWordWrap(True)
        self.note.setMaximumWidth(NOTE_W)
        self.bar = QProgressBar()
        self.bar.setObjectName("Engine1PendingBar")
        self.bar.setMaximumWidth(BAR_W)
        self.bar.setTextVisible(False)
        self.lbl = QLabel("")
        self.lbl.setObjectName("Engine1PendingProgress")
        self.btn_cancel = QPushButton("취소  Esc")
        self.btn_cancel.setObjectName("Engine1PendingCancel")
        self.btn_cancel.clicked.connect(lambda _=False: self.cancel_requested.emit())
        for w in (self.title, self.note, self.lbl):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for w in (self.title, self.note, self.bar, self.lbl, self.btn_cancel):
            if w in (self.note, self.bar):  # as wide as allowed (a wrapped text only then gets the height it needs)
                row = QHBoxLayout()
                row.addStretch(1)
                row.addWidget(w, 1000)
                row.addStretch(1)
                lay.addLayout(row)
            else:
                lay.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(1)
        sc = QShortcut(QKeySequence("Esc"), self)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(self.cancel_requested.emit)
        self.show_progress(0, 0, 0.0)

    def show_progress(self, done: int, total: int, seconds: float) -> None:
        if total <= 0:
            self.bar.setRange(0, 0)  # busy: the amount is not known yet
            self.lbl.setText(f"파일을 찾는 중 · {seconds:.0f}초")
            return
        self.bar.setRange(0, STEPS)
        self.bar.setValue(min(STEPS, done * STEPS // total))
        self.lbl.setText(f"{done / 1e9:.2f} / {total / 1e9:.2f} GB 확인 · {seconds:.0f}초" if done < total
                         else f"{total / 1e9:.2f} GB 확인 · 화면을 준비하는 중")
