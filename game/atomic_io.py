"""Atomic file replacement: a failed write never damages the file that was there before.

Standard library only. The new bytes go to a temporary file in the destination folder (same volume), are flushed and
checked for length, and only then replace the destination with ``os.replace``. Any failure before that point leaves the
original file exactly as it was (content, size, modification time) and removes the temporary file. A failure of the
replacement itself (for example a Windows sharing violation because another program holds the file open) also leaves the
original in place and is raised to the caller, who reports it; nothing is retried or swallowed here.

ETS-M5C-POST76 R2: a caller may decide at that last moment how the finished temporary file takes its place (``placed_by``),
for example with ``create_new``, which never replaces anything. Without it everything is as described above.
"""

from __future__ import annotations

import errno
import logging
import os
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

log = logging.getLogger(__name__)
_PLACE: ContextVar[Callable[[str, Path], None] | None] = ContextVar("atomic_write_place", default=None)


@contextmanager
def placed_by(place: Callable[[str, Path], None]) -> Iterator[None]:
    """Writes of this thread inside the block end with ``place(tmp, dest)`` instead of ``os.replace(tmp, dest)``. If it raises,
    the write failed: the temporary file is removed and the destination is whatever it was."""
    token = _PLACE.set(place)
    try:
        yield
    finally:
        _PLACE.reset(token)


def create_new(tmp: str | Path, dest: str | Path) -> None:
    """Give ``tmp`` the name ``dest`` in one step of the operating system; FileExistsError if any file has it, also one that
    another program made a moment ago. Checking first and replacing afterwards would leave a gap; this has none."""
    if os.name == "nt":
        os.rename(tmp, dest)  # Windows: a rename never replaces an existing file
        return
    try:
        os.link(tmp, dest)  # POSIX: a rename would replace it, a new link never does
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):  # e.g. exFAT outside Windows
            raise OSError(exc.errno, "이 폴더에서는 기존 파일을 지키며 새 파일을 만들 수 없습니다. 다른 폴더를 고르세요") from exc
        raise
    try:
        os.unlink(tmp)
    except OSError as exc:  # the file is complete under its name; only the second name of it is left over
        log.warning("임시 이름을 지우지 못했습니다(저장은 끝났음) %s: %s", tmp, exc)


def atomic_write_bytes(path: str | Path, data: bytes, *, fsync: bool = True) -> Path:
    """Write ``data`` to ``path`` so the destination holds either the complete old bytes or the complete new bytes."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        if os.path.getsize(tmp) != len(data):
            raise OSError(f"short write to {tmp}: {os.path.getsize(tmp)} of {len(data)} bytes")
        try:  # keep the permission bits of a file that is being replaced (best effort)
            os.chmod(tmp, stat.S_IMODE(os.stat(dest).st_mode))
        except OSError:
            pass
        (_PLACE.get() or os.replace)(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if fsync and hasattr(os, "O_DIRECTORY"):  # make the rename itself durable on POSIX; Windows has no directory handles
        try:
            dfd = os.open(str(dest.parent), os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    return dest
