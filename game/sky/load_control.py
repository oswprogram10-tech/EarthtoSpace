"""Progress, timings and cancellation of one kernel load, and the file hashing every check uses.

It never decides whether a file is good and it keeps no digest: a hash is computed from the file's bytes every time it
is asked for, and belongs to the ``file_id`` read just before. Nothing here is written to disk.

``LoadCancelled`` is a BaseException on purpose: the loaders turn every ``Exception`` into "this file is unusable", and
a cancelled check must never be reported as a bad file.
"""

from __future__ import annotations

import hashlib
import threading
import time
from contextlib import contextmanager
from pathlib import Path

CHUNK = 1 << 22  # bytes per read: a cancel is seen after at most one of them


class LoadCancelled(BaseException):
    """The load was called off. Whoever raises or passes it on has released what it had opened."""


def file_id(path: str | Path) -> tuple[int, int, int, int] | None:
    """(device, file number, size, mtime ns); None when there is no such file. Equal ids do NOT prove equal bytes: an id
    only ever serves to throw a result away, never to accept one."""
    try:
        s = Path(path).stat()
    except OSError:
        return None
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


class LoadControl:
    """Shared by the thread that waits (``cancel``, ``progress``) and the threads that load. ``timings``: (phase, file or
    "", ms) in the order the steps ended; phases of files checked side by side overlap, so they do not add up."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._total = self._done = 0
        self.timings: list[tuple[str, str, float]] = []

    def cancel(self) -> None:
        self._stop.set()

    @property
    def cancelled(self) -> bool:
        return self._stop.is_set()

    def check(self) -> None:
        if self._stop.is_set():
            raise LoadCancelled

    def plan(self, n_bytes: int) -> None:
        with self._lock:
            self._total += int(n_bytes)

    def advance(self, n_bytes: int) -> None:
        with self._lock:
            self._done += int(n_bytes)

    def progress(self) -> tuple[int, int]:
        """(bytes hashed, bytes expected); 0 expected: not known yet."""
        with self._lock:
            return min(self._done, self._total), self._total

    @contextmanager
    def timed(self, phase: str, name: str = ""):
        t = time.perf_counter()
        try:
            yield
        finally:
            with self._lock:
                self.timings.append((phase, name, (time.perf_counter() - t) * 1000.0))


def hash_file(path: str | Path, algorithm: str, control: LoadControl | None = None, stop=None) -> str:
    """Hex digest of the whole file. ``stop()`` true, or a cancelled ``control``, ends it with LoadCancelled."""
    path, control = Path(path), control or LoadControl()
    h = hashlib.new(algorithm, usedforsecurity=False)  # MD5: the only hash NAIF publishes; not a security claim
    buf = bytearray(CHUNK)
    view = memoryview(buf)
    with control.timed("hash", path.name), path.open("rb", buffering=0) as f:
        while True:
            control.check()
            if stop is not None and stop():
                raise LoadCancelled
            n = f.readinto(buf)
            if not n:
                return h.hexdigest()
            h.update(view[:n])  # hashing and reading leave the interpreter free for the window's thread
            control.advance(n)
