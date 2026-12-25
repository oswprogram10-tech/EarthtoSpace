"""A module's step can change only what its module declared.

While the guard is on, every array of the state that was not declared is read-only, so a wrong write fails at the very line that
tries it. What NumPy cannot lock (numbers, lists, dicts, a field that is replaced as a whole) is compared when the guard ends: a
change that was not declared is put back and reported (inside a list or dict only where it holds plain data). Declared arrays keep
their type and size.
"""

from __future__ import annotations

import marshal
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import numpy as np

from game.kernel.errors import WriteDenied

_CONTAINERS = (list, dict, set)


def _print_of(value: Any) -> bytes:
    try:
        return marshal.dumps(value)
    except ValueError:  # something inside that marshal does not know (a NumPy number, an object)
        return repr(value).encode("utf-8", "backslashreplace")


def _put_back(value: Any, was: bytes) -> None:
    """The content a list, dict or set had, in the same object."""
    try:
        old = marshal.loads(was)
    except (ValueError, EOFError, TypeError):  # it held an object: nothing to rebuild it from
        return
    value.clear()
    (value.extend if isinstance(value, list) else value.update)(old)


class WriteGuard:
    def __init__(self, state: Any, allowed: frozenset[str], who: str) -> None:
        self._state, self._allowed, self._who = state, allowed, who
        self._locked: dict[str, np.ndarray] = {}
        self._before: dict[str, tuple[Any, bytes | None]] = {}
        self._shapes: dict[str, tuple] = {}

    def __enter__(self) -> "WriteGuard":
        for name, value in vars(self._state).items():
            self._before[name] = (value, _print_of(value) if isinstance(value, _CONTAINERS) else None)
            if isinstance(value, np.ndarray):
                if name in self._allowed:
                    self._shapes[name] = (value.dtype, value.shape)
                elif value.flags.writeable:
                    value.flags.writeable = False
                    self._locked[name] = value
        return self

    @contextmanager
    def unlocked(self, name: str) -> Iterator[None]:
        """For the host's own ledger services: the one array ``name`` may be written inside this block."""
        arr = self._locked.get(name)
        if arr is None:
            yield
            return
        arr.flags.writeable = True
        try:
            yield
        finally:
            arr.flags.writeable = False

    def __exit__(self, kind, exc, tb) -> None:
        bad: list[str] = []
        for name, arr in self._locked.items():
            if arr.flags.writeable:
                bad.append(name)  # somebody lifted the lock itself
            arr.flags.writeable = True
        now = vars(self._state)
        for name in [n for n in now if n not in self._before]:
            bad.append(name)
            delattr(self._state, name)
        for name, (value, was) in self._before.items():
            cur = now.get(name)
            if name in self._allowed:
                if name in self._shapes and (not isinstance(cur, np.ndarray) or (cur.dtype, cur.shape) != self._shapes[name]):
                    bad.append(name)
                    setattr(self._state, name, value)
                continue
            if cur is not value and not (was is None and not isinstance(value, np.ndarray) and type(cur) is type(value)
                                         and cur == value):
                bad.append(name)
                setattr(self._state, name, value)
            if was is not None and _print_of(value) != was:
                bad.append(name)
                _put_back(value, was)
        if bad:
            raise WriteDenied(f"{self._who}: 선언하지 않은 상태를 바꾸려 했습니다: {', '.join(sorted(set(bad)))}") from exc
        if kind is ValueError and "read-only" in str(exc):
            raise WriteDenied(f"{self._who}: 선언하지 않은 배열에 쓰려 했습니다 ({exc})") from exc
