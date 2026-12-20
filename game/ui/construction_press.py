"""ETS-M5B-LOAD-CONSTRUCTION-R6: the load generation of one construction button's physical press, kept until release.

Used by exactly two buttons: the settlement tab's "거주 모듈 건설 주문" and the region inspector's "증설 (+1 레벨)".
No other button is changed.

Why (Windows review of R5 7280e12, real Qt 125%):
1. The player asks for save B, then presses the button while A is still shown.
2. B lands; R5 cancels the held press (``setDown(False)``).
3. Still holding, the mouse moves 2 px and back. Qt sets the button down again and re-emits ``pressed``, now while B
   is shown. R5 took that re-sent ``pressed`` as a new press of B's generation.
4. The release clicked and ordered on B (4/4 for both buttons).

What this does:
- The generation is taken from the physical mouse press event (seen by an event filter before the button handles it)
  and kept until that press is released. A ``pressed`` that Qt re-emits during the same physical press (moving out of
  and back onto the button) never replaces it.
- A press cancelled by a load stays cancelled until release: mouse moves of that press are not passed to the button,
  so it does not go down again and its release clicks nothing.
- A ``pressed`` with no mouse press behind it (Space key, ``click()``, accessibility actions) takes the generation of
  the moment it is emitted, as in R5. A new Space key press or a new mouse press starts a new gesture.

The button's click handler compares :meth:`take` with the current generation and orders nothing if they differ.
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
