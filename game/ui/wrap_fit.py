"""ETS-M46-R2-23 (#1): keep a word-wrapped label inside a QScrollArea at its full height when its text changes.

A word-wrapped QLabel's height depends on its width (height-for-width). When only the text changes, Qt sizes it
again through a posted layout request; on Windows that request can leave the label at the previous text's height
(seen: 144 px kept while 224 px were needed, the last deposit cut off until the window was maximised). ``fit`` does
the whole update synchronously and without relying on that request: it pins the label's minimum height to the height
its text needs at the width the scroll area gives it, re-runs the inner layout and asks the scroll area to size its
inner widget and scroll bar now. A small window therefore gets a scroll bar that reaches the last line. The viewport's
own resizes (window or splitter, a scroll bar appearing) fit it again.
Display only: nothing about the game state is read or changed.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QLabel, QScrollArea


class WrappedLabelFit(QObject):
    def __init__(self, scroll: QScrollArea, label: QLabel) -> None:
        super().__init__(scroll)
        self._scroll = scroll
        self._label = label
        self._busy = False
        self.last_change = (0, 0)  # (minimum height before, after) of the last fit, for the checks
        self._viewport = scroll.viewport()
        self._viewport.installEventFilter(self)

    def available_width(self) -> int:
        """The width the label gets: the viewport's, less the inner layout's side margins."""
        inner = self._scroll.widget()
        lay = inner.layout() if inner is not None else None
        w = self._scroll.viewport().width()
        if lay is not None:
            m = lay.contentsMargins()
            w -= m.left() + m.right()
        return max(1, w)

    def needed_height(self) -> int:
        """The height the label's current text needs at ``available_width`` (call with the pin lifted)."""
        return max(0, int(self._label.heightForWidth(self.available_width())))

    def needed_height_now(self) -> int:
        """For the checks: the height the current text needs at the label's own width (pin lifted, then restored)."""
        old = self._label.minimumHeight()
        self._label.setMinimumHeight(0)
        try:
            return max(0, int(self._label.heightForWidth(self._label.width())))
        finally:
            self._label.setMinimumHeight(old)

    def fit(self) -> None:
        if self._busy or not (shiboken6.isValid(self._scroll) and shiboken6.isValid(self._label)):
            return
        self._busy = True
        try:
            # QLabel's height-for-width never answers below its minimum height, so the pin set for the previous,
            # longer text is lifted before measuring (a 2 -> 1 deposit change must shrink back as well)
            old = self._label.minimumHeight()
            self._label.setMinimumHeight(0)
            h = self.needed_height()
            self._label.setMinimumHeight(h)
            self.last_change = (old, h)
            inner = self._scroll.widget()
            if inner is not None and inner.layout() is not None:
                inner.layout().invalidate()
                inner.layout().activate()
            # QScrollArea sizes a resizable inner widget (and its scroll bar) on a layout request; send it now
            QCoreApplication.sendEvent(self._scroll, QEvent(QEvent.Type.LayoutRequest))
            if inner is not None and inner.layout() is not None:
                inner.layout().activate()
        finally:
            self._busy = False

    def eventFilter(self, obj, event):  # noqa: N802 (Qt API)
        if obj is self._viewport and event.type() == QEvent.Type.Resize \
                and event.size().width() != event.oldSize().width() and shiboken6.isValid(self._scroll) \
                and shiboken6.isValid(self._label):
            self.fit()
        return False
