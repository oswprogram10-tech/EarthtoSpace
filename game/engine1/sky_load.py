"""One background load of the dated sky (no Qt): who owns the opened files at every moment.

A ``SourceLoad`` runs the loader once in its own thread. Its result has exactly one owner:
* the thread, until the loader returns;
* the ``SourceLoad``, until ``take()`` or ``cancel()``;
* the caller of ``take()`` afterwards.
A cancelled load never hands anything out: whoever holds the result at that moment releases it, once.
"""

from __future__ import annotations

import threading

from .adapters.dated_sky import LoadCancelled, LoadControl


class SourceLoad:
    def __init__(self, load, release, name: str = "engine1-sky-load") -> None:
        """``load(control)`` returns a source; ``release(source)`` closes one nobody took.
        ``name``: of the thread, to tell one check from another in an error."""
        self.control = LoadControl()
        self._load, self._release = load, release
        self._lock = threading.Lock()
        self._source = None
        self._finished = False
        self.error = ""
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> "SourceLoad":
        self.thread.start()
        return self

    def _run(self) -> None:
        source, error = None, ""
        try:
            source = self._load(self.control)
        except LoadCancelled:
            pass
        except BaseException as exc:  # noqa: BLE001 - reported on the page, never lost in a thread
            error = f"{type(exc).__name__}: {exc}"
        with self._lock:
            if not self.control.cancelled:
                self._source, self.error, source = source, error, None
            self._finished = True
        if source is not None:  # called off while the last step ran
            self._release(source)

    @property
    def finished(self) -> bool:
        """The loader is done and was not called off: ``take()`` or ``error`` has the answer."""
        with self._lock:
            return self._finished and not self.control.cancelled

    def take(self):
        """The source, once; None before the end, after a cancel, or when ``error`` says why there is none."""
        with self._lock:
            source, self._source = self._source, None
        return source

    def cancel(self) -> None:
        """Does not wait: the thread ends within one read. Safe to call twice and after the end."""
        with self._lock:
            self.control.cancel()
            source, self._source = self._source, None
        if source is not None:
            self._release(source)

    def join(self, timeout: float | None = None) -> bool:
        if self.thread.ident is not None:
            self.thread.join(timeout)
        return not self.thread.is_alive()
