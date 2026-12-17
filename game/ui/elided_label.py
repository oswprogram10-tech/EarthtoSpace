"""A one-line label that may shrink: the text is cut with "…" and the full text goes in the tooltip.

M42-011: the top bar used plain QLabels, which never shrink below their text, so a long country name
plus the treasury line made the window wider than a 1364 px screen and pushed the right-hand controls
off it.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", min_width: int = 60, parent=None) -> None:
        super().__init__(parent)
        self._full = ""
        self._tip = ""
        self._min_width = int(min_width)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str, tooltip: str | None = None) -> None:  # noqa: N802 (Qt name)
        """Show ``text`` (cut to fit). The tooltip is ``tooltip`` when given, and the full text when the
        shown one is cut and no tooltip is set. A new text always drops the previous caller tooltip
        (WORLD-APPLY-01: a hover/country tooltip must not outlive its message); setToolTip after setText
        attaches one to the new text."""
        self._full = str(text)
        self._tip = "" if tooltip is None else str(tooltip)
        self._apply()
        self.updateGeometry()

    def setToolTip(self, tip: str) -> None:  # noqa: N802 - a tooltip set by the caller is kept
        self._tip = str(tip)
        self._apply()

    def text(self) -> str:  # noqa: D102 - the full text, as callers set it (the shown one may be cut)
        return self._full

    def full_text(self) -> str:
        return self._full

    def is_elided(self) -> bool:
        return QLabel.text(self) != self._full

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        fm = self.fontMetrics()
        extra = base.width() - fm.horizontalAdvance(QLabel.text(self))
        return QSize(fm.horizontalAdvance(self._full) + max(0, extra), base.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(min(self._min_width, self.sizeHint().width()), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply()

    def _apply(self) -> None:
        w = self.contentsRect().width()
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, w) if w > 0 else self._full
        if shown != QLabel.text(self):
            QLabel.setText(self, shown)
        QLabel.setToolTip(self, self._tip or (self._full if shown != self._full else ""))
