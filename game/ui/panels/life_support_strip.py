"""The six life-support bars above the tabs of a space base's region window: layout only.

One line per item, the text on the left and its bar on the right. Every height and gap comes from the height of the
letters, so the strip follows the font (and with it the screen scale); the gaps also close up when the region window is
low. A text wider than its column wraps and its row grows: nothing is cut. What the texts and bars say is set by
region_inspector._set_bar from the StateDiff; no number is computed here.
"""

from __future__ import annotations

from math import ceil

from PySide6.QtCore import QEvent, QSize
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar

BAR_SHARE = 0.25  # of the strip's inner width; the text takes the rest
# Region window height, in lines of text, at which the gaps are smallest / full
LOW_WINDOW_LINES = 40.0
HIGH_WINDOW_LINES = 50.0


class LifeSupportStrip(QFrame):
    def __init__(self, specs: list[tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PanelHost")
        self.bars: list[tuple[QLabel, QProgressBar, str, str]] = []
        for title, unit in specs:
            label = QLabel(f"{title}: -", self)
            label.setWordWrap(True)
            bar = QProgressBar(self)
            bar.setRange(0, 100)
            self.bars.append((label, bar, title, unit))
        self._watched = None

    # ------------------------------------------------------------------------------------------------ measuring
    def _room(self) -> float:
        """0.0 (low region window: tight) .. 1.0 (enough height: full gaps)."""
        window = self.parentWidget()
        if window is None:
            return 1.0
        lines = window.height() / max(1, self.bars[0][0].fontMetrics().height())
        return min(1.0, max(0.0, (lines - LOW_WINDOW_LINES) / (HIGH_WINDOW_LINES - LOW_WINDOW_LINES)))

    def _measure(self, width: int, room: float) -> tuple[int, int, int, int, int, list[int], int]:
        """(margin, row gap, column gap, bar width, bar height, the six row heights, total height)."""
        label, bar = self.bars[0][:2]
        line = max(label.fontMetrics().height(), bar.fontMetrics().height())
        margin = ceil(line * (0.25 + 0.20 * room))
        gap = ceil(line * (0.05 + 0.20 * room))
        between = ceil(line * 0.5)
        inner = max(1, width - 2 * margin)
        # the frame of the bar is drawn inside it: 2 px, more only as padding
        bar_h = max(bar.minimumHeight(), line + 2 + ceil(line * 0.25 * room))
        bar_w = max(bar.fontMetrics().horizontalAdvance("100%") + line, int(inner * BAR_SHARE))
        text_w = max(1, inner - between - bar_w)
        rows = [max(bar_h, lab.heightForWidth(text_w)) for lab, *_ in self.bars]
        return margin, gap, between, bar_w, bar_h, rows, 2 * margin + sum(rows) + gap * (len(rows) - 1)

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self._measure(self.width(), self._room())[-1])

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    # ------------------------------------------------------------------------------------------------ placing
    def _place(self) -> None:
        margin, gap, between, bar_w, bar_h, rows, _total = self._measure(self.width(), self._room())
        text_w = max(1, self.width() - 2 * margin - between - bar_w)
        y = margin
        for (label, bar, *_), row in zip(self.bars, rows):
            label.setGeometry(margin, y, text_w, row)
            bar.setGeometry(margin + text_w + between, y + (row - bar_h) // 2, bar_w, bar_h)
            y += row + gap

    def refit(self) -> None:
        self.updateGeometry()
        self._place()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._watched is not self.parentWidget():
            if self._watched is not None:
                self._watched.removeEventFilter(self)
            self._watched = self.parentWidget()
            if self._watched is not None:
                self._watched.installEventFilter(self)  # the height of the region window decides the gaps
        self.refit()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._watched and event.type() == QEvent.Type.Resize:
            self.refit()
        return super().eventFilter(watched, event)

    def event(self, event) -> bool:
        done = super().event(event)
        # LayoutRequest: a label or bar changed its text, font or style; the rest: this strip's own font, style, screen
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange, QEvent.Type.StyleChange,
                            QEvent.Type.ScreenChangeInternal, QEvent.Type.DevicePixelRatioChange):
            self.refit()
        return done
