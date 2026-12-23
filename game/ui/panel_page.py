"""One side panel of the main window inside a page that scrolls up and down: the ONE place where a panel that is higher
than its room gives way (ETS-UI-SHARED-WINDOW-R1).

The window's smallest height used to be the largest minimum of ANY panel in the stack (the politics panel asks for
676 px once its lists are filled), so on a 150 % desktop (1280 x 680 free) the window's bottom, with the order button, lay
below the screen. A panel in a ``PanelPage`` keeps its minimum height; where the page is lower it scrolls (wheel, scroll
bar, Tab key, which brings the focused control into view), where it is higher the panel fills it as before.

The width is always the page's: a panel's minimum width comes from its longest drop-down entry (up to 569 px in the
420 px panel column). The game has always given it the column's width, where the drop-down gives way; scrolling
sideways instead put "적용", "법률 제정 착수" and the launch button partly out of sight in every window size.

The panel is sized here, not by ``QScrollArea.setWidgetResizable``: that gives a panel with word-wrapped text its
PREFERRED height for the width (the region window: 693 px) even where its minimum (512) fits, and so scrolls for nothing.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea, QWidget


class PanelPage(QScrollArea):
    MIN_W, MIN_H = 160, 120  # what the window must give a panel page

    def __init__(self, panel: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PanelPage")
        self.setWidgetResizable(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet("QScrollArea#PanelPage { background: transparent; }")
        self.viewport().setAutoFillBackground(False)
        self._panel = panel
        self._busy = False
        self.setWidget(panel)
        panel.setAutoFillBackground(False)
        self.viewport().installEventFilter(self)
        panel.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus_changed)
        self.fit()

    @property
    def panel(self) -> QWidget:
        return self._panel

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        return QSize(self.MIN_W, self.MIN_H)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        h = self._panel.sizeHint()
        return QSize(max(self.MIN_W, h.width()), max(self.MIN_H, h.height()))

    def fit(self) -> None:
        """Size the panel: the page's width, and its height or the panel's minimum for that width where the page is lower."""
        if self._busy or not shiboken6.isValid(self._panel):
            return
        self._busy = True
        try:
            for _ in range(3):  # a scroll bar that appears or goes away changes the width: measure again (3rd: loop guard)
                vw, vh = self.viewport().width(), self.viewport().height()
                h = max(vh, self._panel.minimumSizeHint().height())
                lay = self._panel.layout()
                if lay is not None and lay.hasHeightForWidth():
                    h = max(h, lay.minimumHeightForWidth(vw))
                self._panel.resize(vw, h)
                if self.viewport().width() == vw and self.viewport().height() == vh:
                    break
        finally:
            self._busy = False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt API)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest) and (
            obj is self.viewport() or obj is self._panel
        ):
            if obj is self.viewport() or event.type() == QEvent.Type.LayoutRequest:
                self.fit()
        return False

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self.fit()

    def _on_focus_changed(self, _old, new) -> None:
        """Tab (or a click) into a control of this panel scrolls it into view."""
        if new is None or not shiboken6.isValid(self) or not shiboken6.isValid(self._panel):
            return
        if new is not self._panel and self._panel.isAncestorOf(new):
            self.ensureWidgetVisible(new, 8, 8)
