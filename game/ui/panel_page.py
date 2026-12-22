"""ETS-M5B-1957-PROCUREMENT-GUARD-R3: one side panel of the main window inside a scrolled page.

The window's smallest size used to be the largest minimum of ANY panel in the stack (the politics panel asks for 672 px
once its lists are filled, the region window for 512), so a saved game opened on a 150 % desktop (1280 x 680 free) made
the window 1305 x 781: its bottom, with the order button, lay below the screen and the window could not be made
smaller. A panel in a ``PanelPage`` keeps its own minimum size, but the window no longer takes it over: where the free
height or width is smaller than that minimum the page scrolls (wheel, scroll bar, Tab key, which scrolls the focused
control into view), where it is larger the panel fills the page exactly as before. Nothing is cut and no font changes.

The panel is sized by this page, not by ``QScrollArea.setWidgetResizable``: that gives a panel with word-wrapped text its
PREFERRED height for the width (the region window: 693 px) even where its minimum (512) fits, and so scrolls for nothing.
Here the panel gets the page's height, or its minimum for that width if the page is smaller. Display only.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea, QWidget


class PanelPage(QScrollArea):
    MIN_W, MIN_H = 160, 120  # what the window must give a panel page; the panel scrolls inside when it needs more

    def __init__(self, panel: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PanelPage")
        self.setWidgetResizable(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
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
        """Size the panel: the page's size, or its own minimum (for that width) where the page is smaller."""
        if self._busy or not shiboken6.isValid(self._panel):
            return
        self._busy = True
        try:
            for _ in range(3):  # a scroll bar that appears or goes away changes the width: measure again (3rd: loop guard)
                vw, vh = self.viewport().width(), self.viewport().height()
                m = self._panel.minimumSizeHint()
                w = max(vw, m.width())
                h = max(vh, m.height())
                lay = self._panel.layout()
                if lay is not None and lay.hasHeightForWidth():
                    h = max(h, lay.minimumHeightForWidth(w))
                self._panel.resize(w, h)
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
