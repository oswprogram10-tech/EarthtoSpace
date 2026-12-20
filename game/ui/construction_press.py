"""Keep the load generation of an upgrade press until its physical release.

Qt can emit pressed again as the mouse moves back into a held button.
That signal alone must never re-arm an upgrade cancelled by a load.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractButton

_PRESS = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)


class ConstructionPressGuard(QObject):
    """Keeps the load generation one button's press began on. Owned by (and filtering events of) that button."""

    def __init__(self, button: QAbstractButton, current_generation: Callable[[], int | None]) -> None:
        super().__init__(button)
        self._button = button
        self._current = current_generation
        self._press_generation: int | None = None
        self._mouse_held = False  # a left mouse press of this button is not released yet
        self._cancelled = False  # that press was cancelled by a successful load
        button.installEventFilter(self)

    @property
    def mouse_held(self) -> bool:
        return self._mouse_held

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def on_pressed(self) -> None:
        """The button's ``pressed`` slot."""
        if self._mouse_held:
            return  # Qt re-sent pressed during the same physical press: the press event's generation stays
        self._press_generation = self._current()

    def take(self) -> int | None:
        """The generation of the press this click ends (None if no press was seen); forgets it."""
        g = self._press_generation
        self._press_generation = None
        return g

    def cancel_held_press(self) -> None:
        """A successful load replaced the game on screen: a press held from the old game clicks nothing."""
        if self._mouse_held:
            self._cancelled = True
        if self._button.isDown():
            self._button.setDown(False)

    def _forget(self) -> None:
        self._mouse_held = False
        self._cancelled = False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt API)
        if obj is not self._button:
            return False
        t = event.type()
        if t in _PRESS:
            if event.button() == Qt.MouseButton.LeftButton:
                self._mouse_held = True
                self._cancelled = False
                self._press_generation = self._current()
        elif t == QEvent.Type.MouseMove:
            if self._cancelled:
                return True  # the cancelled press does not go down again when the mouse moves back onto the button
        elif t == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                self._forget()  # (the button handles the release next; its click still sees the press generation)
        elif t == QEvent.Type.KeyPress:
            if not event.isAutoRepeat() and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select):
                self._forget()  # a new keyboard press: its pressed signal takes the generation shown now
        elif t == QEvent.Type.Hide:
            if self._mouse_held:
                self._cancelled = True  # a press held while the button is hidden never clicks
        return False
