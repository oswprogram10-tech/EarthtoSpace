"""The six life-support bars above the tabs of a space base's region window: layout only.

One line per item, the text on the left and its bar on the right. Every height and gap comes from the size of the
letters, so the strip follows the font (and with it the screen scale); the gaps also close up when the region window is
low. The room inside a bar depends on the game window alone, never on the font: in the same window a larger letter
always gives a higher bar. A text wider than its column wraps and its row grows: nothing is cut. What the texts and bars say is set by
region_inspector._set_bar from the StateDiff; no number is computed here.
"""

from __future__ import annotations

from math import ceil

from PySide6.QtCore import QEvent, QSize
from PySide6.QtGui import QFontInfo
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar

BAR_SHARE = 0.25  # of the strip's inner width; the text takes the rest
# Region window height, in lines of text, at which the gaps are smallest / full
LOW_WINDOW_LINES = 40.0
HIGH_WINDOW_LINES = 50.0
# Height of a bar, px: letters' size * BAR_PER_LETTER + BAR_BASE (at least the line and the frame) + the room. More than 1
# per px of letter, so no rounding hides a larger letter; the base keeps 10 px letters above the theme's least bar (18 px).
BAR_PER_LETTER = 1.25
BAR_BASE = 5
# The room, px: none in a game window of the first height, all of it from the second
BAR_ROOM = 2
BAR_ROOM_FROM, BAR_ROOM_FULL = 700, 1000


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
        self._watched: list = []

    # ------------------------------------------------------------------------------------------------ measuring
    def _room(self) -> float:
        """0.0 (low region window: tight) .. 1.0 (enough height: full gaps)."""
        window = self.parentWidget()
        if window is None:
            return 1.0
        # In a page that scrolls (game/ui/panel_page.py) the region window may be higher than what is seen of it: the gaps
        # follow the seen height, so a longer text below the strip (a building's note) never changes the strip.
        seen = window.parentWidget()
        height = window.height() if seen is None else min(window.height(), seen.height())
        lines = height / max(1, self.bars[0][0].fontMetrics().height())
        return min(1.0, max(0.0, (lines - LOW_WINDOW_LINES) / (HIGH_WINDOW_LINES - LOW_WINDOW_LINES)))

    def _bar_height(self, line: int) -> int:
        bar = self.bars[0][1]
        room = min(1.0, max(0.0, (self.window().height() - BAR_ROOM_FROM) / (BAR_ROOM_FULL - BAR_ROOM_FROM)))
        # the frame of the bar is drawn inside it: 2 px
        letters = max(line + 2, ceil(QFontInfo(bar.font()).pixelSize() * BAR_PER_LETTER) + BAR_BASE)
        return max(bar.minimumHeight(), letters + ceil(BAR_ROOM * room))

    def _measure(self, width: int, room: float) -> tuple[int, int, int, int, int, list[int], int]:
        """(margin, row gap, column gap, bar width, bar height, the six row heights, total height)."""
        label, bar = self.bars[0][:2]
        line = max(label.fontMetrics().height(), bar.fontMetrics().height())
        margin = ceil(line * (0.25 + 0.20 * room))
        gap = ceil(line * (0.05 + 0.20 * room))
        between = ceil(line * 0.5)
        inner = max(1, width - 2 * margin)
        bar_h = self._bar_height(line)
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
        for old in self._watched:
            old.removeEventFilter(self)
        # the (seen) height of the region window decides the gaps, that of the game window the room inside the bars
        parent = self.parentWidget()
        seen = parent.parentWidget() if parent is not None else None
        self._watched = [x for x in {parent, seen, self.window()} if x is not None and x is not self]
        for new in self._watched:
            new.installEventFilter(self)
        self.refit()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.refit()
        return super().eventFilter(watched, event)

    def event(self, event) -> bool:
        done = super().event(event)
        # LayoutRequest: a label or bar changed its text, font or style; the rest: this strip's own font, style, screen
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange, QEvent.Type.StyleChange,
                            QEvent.Type.ScreenChangeInternal, QEvent.Type.DevicePixelRatioChange):
            self.refit()
        return done
