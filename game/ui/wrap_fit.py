"""ETS-M46-R2-23 (#1): keep word-wrapped labels inside a QScrollArea at their full height when their text changes.

A word-wrapped QLabel's height depends on its width (height-for-width). When only the text changes, Qt sizes it
again through a posted layout request; on Windows that request can leave the label at the previous text's height
(seen: 144 px kept while 224 px were needed, the last deposit cut off until the window was maximised). ``fit`` does
the whole update synchronously and without relying on that request: it pins each label's minimum height to the height
its text needs at the width the scroll area gives it, re-runs the inner layout and asks the scroll area to size its
inner widget and scroll bar now. A small window therefore gets a scroll bar that reaches the last line. The viewport's
own resizes (window or splitter, a scroll bar appearing) fit it again.

Used by the region window's scrolled text tabs: overview (vertical scroll only), resources (M4-6), relief procurement
(M4-5, two labels: the current order above the controls and the history below them) and supply (M5B). Each label sits directly in the inner widget's
vertical layout, so it gets the viewport's width less that layout's side margins.
Display only: nothing about the game state is read or changed.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QLabel, QScrollArea


class WrappedLabelFit(QObject):
    def __init__(self, scroll: QScrollArea, label: QLabel, *more: QLabel) -> None:
        super().__init__(scroll)
        self._scroll = scroll
        self._labels = (label, *more)
        self._label = label  # the first (or only) label: the default of needed_height_now
        self._busy = False
        self._viewport = scroll.viewport()
        self._viewport.installEventFilter(self)

    @property
    def labels(self) -> tuple[QLabel, ...]:
        return self._labels

    def _alive(self) -> bool:
        return shiboken6.isValid(self._scroll) and all(shiboken6.isValid(lb) for lb in self._labels)

    def available_width(self) -> int:
        """The width a label gets: the viewport's, less the inner layout's side margins."""
        inner = self._scroll.widget()
        lay = inner.layout() if inner is not None else None
        w = self._scroll.viewport().width()
        if lay is not None:
            m = lay.contentsMargins()
            w -= m.left() + m.right()
        return max(1, w)

    def needed_height(self, label: QLabel | None = None) -> int:
        """The height a label's current text needs at ``available_width`` (call with its pin lifted)."""
        lb = label if label is not None else self._label
        return max(0, int(lb.heightForWidth(self.available_width())))

    def needed_height_now(self, label: QLabel | None = None) -> int:
        """For the checks: the height a label's text needs at its own width (pin lifted, then restored)."""
        lb = label if label is not None else self._label
        old = lb.minimumHeight()
        lb.setMinimumHeight(0)
        try:
            return max(0, int(lb.heightForWidth(lb.width())))
        finally:
            lb.setMinimumHeight(old)

    def fit(self) -> None:
        if self._busy or not self._alive():
            return
        self._busy = True
        try:
            # A scroll bar that appears or goes away changes the width the labels get, and so their height: measure
            # again at the new width (twice at most; the second pass settles it, a third guards against a loop).
            for _ in range(3):
                width = self.available_width()
                self._fit_once()
                if self.available_width() == width:
                    break
        finally:
            self._busy = False

    def _fit_once(self) -> None:
        # QLabel's height-for-width never answers below its minimum height, so the pin set for the previous,
        # longer text is lifted before measuring (a 2 -> 1 deposit change must shrink back as well). An empty
        # label needs no room.
        for lb in self._labels:
            lb.setMinimumHeight(0)
            lb.setMinimumHeight(self.needed_height(lb) if lb.text() else 0)
        inner = self._scroll.widget()
        if inner is not None and inner.layout() is not None:
            inner.layout().invalidate()
            inner.layout().activate()
        # QScrollArea sizes a resizable inner widget (and its scroll bar) on a layout request; send it now
        QCoreApplication.sendEvent(self._scroll, QEvent(QEvent.Type.LayoutRequest))
        if inner is not None and inner.layout() is not None:
            inner.layout().activate()

    def eventFilter(self, obj, event):  # noqa: N802 (Qt API)
        if obj is self._viewport and event.type() == QEvent.Type.Resize \
                and event.size().width() != event.oldSize().width() and self._alive():
            self.fit()
        return False
