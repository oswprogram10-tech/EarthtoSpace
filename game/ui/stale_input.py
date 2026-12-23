"""ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R3: input a player made on the screen of a game that a load has since replaced.

A successful load is announced before the loaded game's first screen arrives, and clicks made on the old screen may wait in a
queue meanwhile. They must not act on the loaded game, whatever they would hit there (the same region id, uid and row).
"""

from __future__ import annotations

from typing import Callable, Iterable

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

_INPUT = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.KeyPress, QEvent.Type.Wheel)


_QS_PRESSES = 0x0001 | 0x0004 | 0x0400 | 0x0800 | 0x1000  # QS_KEY, _MOUSEBUTTON, _RAWINPUT, _TOUCH, _POINTER (no moves)


def _on_windows() -> bool:
    return QGuiApplication.platformName() == "windows"


def _windows_holds_presses() -> bool:
    """Keys or clicks wait in this thread's Windows queue: Qt has not seen them yet."""
    import ctypes

    return bool((ctypes.windll.user32.GetQueueStatus(_QS_PRESSES) >> 16) & _QS_PRESSES)


class _Seen(QEvent):
    """The view of this load generation was drawn, and the input that waited then has been handled."""

    TYPE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, timeline: int) -> None:
        super().__init__(self.TYPE)
        self.timeline = timeline


class ReplacedViewGate(QObject):
    """Drops presses, keys and wheel turns on ``widgets`` from the announcement of a load until one of them was drawn with
    the loaded game's own screen and everything queued by then has been handled. Owned by ``owner``.

    Drawing alone does not open it: input queued before the drawing can be delivered after it (CI and the Windows review of
    R2), so a low-priority event sent at the drawing opens the gate behind everything already waiting. Any of the widgets
    will do (a table may be empty or scrolled out of sight), and ``arrived`` has them drawn even if nothing changed.

    Real Windows input made while the window was busy is not in Qt's queue at all: Qt fetches it later, and hands what it
    fetched to the widgets only after the posted events of that turn. So on Windows the event above first finds Windows'
    own queue without presses, and the gate opens a turn of the event loop later. The timer only carries that order: while
    presses wait, it starts over, however long that takes."""

    def __init__(self, owner: QWidget, widgets: Iterable[QWidget], shown: Callable[[], int | None]) -> None:
        super().__init__(owner)
        self._widgets = tuple(widgets)
        self._shown = shown  # the load generation of the game the owner shows now (None: nothing shown)
        self._timeline: int | None = None  # announced last (None: no load yet)
        self._closed = False
        self._fetched = False  # Windows held no presses any more when the event came
        self._next_turn = QTimer(self)
        self._next_turn.setSingleShot(True)
        self._next_turn.setInterval(1)  # (0 would be a posted event of the same turn)
        self._next_turn.timeout.connect(self._on_next_turn)
        for w in self._widgets:
            w.installEventFilter(self)

    @property
    def closed(self) -> bool:
        return self._closed

    def expect(self, timeline: int) -> None:
        self._timeline = int(timeline)
        self._closed = True
        self._next_turn.stop()

    def arrived(self) -> None:
        """The owner shows a screen (any week): the first one of the running game after a load is drawn for certain."""
        if self._closed and self.shows_the_running_game():
            for w in self._widgets:
                w.update()
            if not any(w.isVisible() for w in self._widgets):
                self._open_after_waiting_input()  # nothing of it is on screen: there is nothing to draw first

    def refuses(self, timeline: int) -> bool:
        """A screen of this generation is not the running game's."""
        return self._timeline is not None and int(timeline) != self._timeline

    def shows_the_running_game(self) -> bool:
        t = self._shown()
        return t is not None and not self.refuses(t)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        if self._closed:
            kind = event.type()
            if kind == QEvent.Type.Paint:
                if self.shows_the_running_game():
                    self._open_after_waiting_input()
            elif kind in _INPUT:
                return True
        return False

    def _open_after_waiting_input(self) -> None:
        QCoreApplication.postEvent(self, _Seen(self._timeline), Qt.EventPriority.LowEventPriority.value)

    def customEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._closed or not isinstance(event, _Seen) or event.timeline != self._timeline:
            return  # (after another load: its own view has still to be drawn)
        if _on_windows():
            self._fetched = not _windows_holds_presses()
            self._next_turn.start()
        else:
            self._closed = False

    def _on_next_turn(self) -> None:
        if self._fetched:
            self._closed = False
        else:
            self._open_after_waiting_input()
