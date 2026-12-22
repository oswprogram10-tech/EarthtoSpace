"""Atomic file replacement: a failed write never damages the file that was there before.

Standard library only. The new bytes go to a temporary file in the destination folder (same volume), are flushed and
checked for length, and only then replace the destination with ``os.replace``. Any failure before that point leaves the
original file exactly as it was (content, size, modification time) and removes the temporary file. A failure of the
replacement itself (for example a Windows sharing violation because another program holds the file open) also leaves the
original in place and is raised to the caller, who reports it; nothing is retried or swallowed here.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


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
        os.replace(tmp, dest)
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
