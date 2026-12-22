"""External SPK files are released when the adapter is done with them (Windows: WinError 32 / Errno 22 otherwise).

Every test ends by renaming, replacing, rewriting and deleting the files it opened: on Windows that fails while any
mapping or handle is left. On Linux the same tests also look in /proc/self/maps and /proc/self/fd, so they prove the
release here too. No test forces the garbage collector, and none is skipped on either system; the "last reference"
test even switches the collector off. Synthetic files only.
"""

from __future__ import annotations

import gc
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import sky_ext_subset_check as T  # noqa: E402
import test_sky_ext_adapter as A  # noqa: E402
from sky_ext_synth import cheb_segment, spk_bytes  # noqa: E402

from game.sky.daf import DafError  # noqa: E402
from game.sky.spk_ext import FastDaf, SpkFile  # noqa: E402

DAY = 86400.0


def held(path: Path) -> bool | None:
    """True if this process maps or has open ``path``; None where the system cannot tell (not Linux)."""
    maps, fds = Path("/proc/self/maps"), Path("/proc/self/fd")
    if not maps.exists():
        return None
    p = str(Path(path).resolve())
    if p in maps.read_text():
        return True
    for fd in os.listdir(fds):
        try:
            if os.readlink(fds / fd) == p:
                return True
        except OSError:
            pass
    return False


def churn(path: Path) -> None:
    """What Windows refuses on a file still mapped or open: rename, replace, rewrite in place, delete."""
    moved = path.with_name(path.name + ".moved")
    os.rename(path, moved)
    path.write_bytes(b"x" * 1024)
    os.replace(path, moved)
    moved.write_bytes(b"rewritten")
    moved.unlink()
    assert not moved.exists() and not path.exists()


def sample(path: Path, n: int = 3) -> Path:
    c = np.arange(n * 3 * 4, dtype=float).reshape(n, 3, 4) + 1.0
    path.write_bytes(spk_bytes([cheb_segment(901, 9, c, 0.0, DAY), cheb_segment(999, 9, -c, 0.0, DAY)]))
    return path


def test_close_releases_the_file(tmp_path):
    f = sample(tmp_path / "a.bsp")
    k = SpkFile(f)
    k.state(901, 9, DAY / 2)
    assert held(f) in (True, None) and not k.closed  # the check above really sees an open file here
    k.close()
    k.close()  # twice is harmless
    assert k.closed and held(f) in (False, None)
    with pytest.raises(DafError, match="closed"):
        k.state(901, 9, DAY / 2)
    churn(f)


def test_with_block_releases_even_when_the_body_raises(tmp_path):
    f = sample(tmp_path / "b.bsp")
    with pytest.raises(ZeroDivisionError):
        with SpkFile(f) as k:
            k.state(999, 9, DAY)
            1 / 0
    assert held(f) in (False, None)
    churn(f)
    g = sample(tmp_path / "c.bsp")
    with FastDaf(g) as d:
        assert len(d.segments) == 2
    assert d.closed and held(g) in (False, None)
    churn(g)


def test_dropping_the_last_reference_releases_without_the_garbage_collector(tmp_path):
    f = sample(tmp_path / "d.bsp")
    was = gc.isenabled()
    gc.disable()  # nothing may depend on a collection: no reference cycle holds the mapping
    try:
        k = SpkFile(f)
        k.state(901, 9, 2.5 * DAY)
        k.daf.segments[0]  # names are read through the segment list, which must not point back at its file
        del k
        assert held(f) in (False, None)
        churn(f)
    finally:
        if was:
            gc.enable()


@pytest.mark.parametrize("damage", ["id_word", "summary", "not_spk", "too_short"])
def test_a_file_refused_while_opening_is_released(tmp_path, damage):
    f = sample(tmp_path / f"{damage}.bsp")
    raw = bytearray(f.read_bytes())
    if damage == "id_word":
        raw[:8] = b"NAIF/DAF"
    elif damage == "summary":
        first = int(np.frombuffer(bytes(raw[76:80]), "<i4")[0])
        raw[(first - 1) * 1024 + 24: (first - 1) * 1024 + 32] = np.array([np.nan]).tobytes()  # start time
    elif damage == "not_spk":
        raw[:8] = b"DAF/PCK "
        raw[8:16] = np.array([2, 5], "<i4").tobytes()
    else:
        raw = raw[:1000]
    f.write_bytes(bytes(raw))
    with pytest.raises(DafError) as err:
        SpkFile(f)
    assert held(f) in (False, None)  # released although the error (and its traceback) is still alive here
    churn(f)
    assert err.value


def test_damage_found_while_reading_can_be_closed_with_the_error_alive(tmp_path):
    f = sample(tmp_path / "e.bsp")
    raw = bytearray(f.read_bytes())
    first = int(np.frombuffer(bytes(raw[76:80]), "<i4")[0])
    data = (first + 1) * 1024  # first record of the first segment: its middle time
    raw[data: data + 8] = np.array([np.nan]).tobytes()
    f.write_bytes(bytes(raw))
    k = SpkFile(f)
    with pytest.raises(DafError, match="damaged") as err:
        k.state(901, 9, DAY / 2)
    k.close()  # must not raise BufferError: no frame of the error keeps a view of the mapping
    assert err.value and held(f) in (False, None)
    churn(f)


# ------------------------------------------------------------------------------------------------ ExtendedSky
def files_of(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix == ".bsp")


def test_closing_the_sky_releases_every_file(tmp_path):
    cat = A.make_files(tmp_path)
    with A.open_sky(tmp_path, cat) as sky:
        sky.snapshot(A.et_of(2464328.5))
        assert any(held(f) for f in files_of(tmp_path)) or held(tmp_path) is None
    assert not any(held(f) for f in files_of(tmp_path))
    for f in files_of(tmp_path):
        churn(f)


def test_a_sky_dropped_without_close_releases_at_once(tmp_path):
    cat = A.make_files(tmp_path)
    was = gc.isenabled()
    gc.disable()
    try:
        sky = A.open_sky(tmp_path, cat)
        sky.snapshot(A.et_of(2464328.5))
        del sky
        assert not any(held(f) for f in files_of(tmp_path))
        for f in files_of(tmp_path):
            churn(f)
    finally:
        if was:
            gc.enable()


def test_rejected_files_are_released_while_the_sky_stays_open(tmp_path):
    cat = A.make_files(tmp_path)
    # jup365: a pair outside its published header (rejected after opening); Bennu: damage found only when read
    et, p, v = A.rows("io", "wrt_center")[3]
    extra = spk_bytes([A.line_segment(501, 5, et, p, v), A.line_segment(601, 5, et, p, v)])
    (tmp_path / "jup365.bsp").write_bytes(extra)
    cat["sources"]["spk_jup365"]["kernel"].update(bytes=len(extra), md5=__import__("hashlib").md5(extra).hexdigest())
    bennu = tmp_path / "sb-101955-118_long.bsp"
    raw = bytearray(bennu.read_bytes())
    raw[3 * 1024: 3 * 1024 + 8] = np.array([np.nan]).tobytes()
    bennu.write_bytes(bytes(raw))
    with A.open_sky(tmp_path, cat) as sky:
        assert sky.files["jup365.bsp"].status == "rejected"
        assert sky.body_state("bennu", A.rows("bennu", "wrt_center")[0][0]).position_reason == "file_rejected"
        for f in (tmp_path / "jup365.bsp", bennu):
            assert held(f) in (False, None)
            churn(f)
        assert held(tmp_path / "plu060.bsp") in (True, None)  # the others stay open until the sky is closed
        assert sky.body_state("io", A.et_of(2464328.5)).position_reason == "file_rejected"


def test_a_constructor_that_fails_releases_what_it_had_opened(tmp_path, monkeypatch):
    cat = A.make_files(tmp_path)

    def boom(self, b):
        raise RuntimeError("rotation loader failed")
    monkeypatch.setattr(A.ExtendedSky, "_load_rotation", boom)
    with pytest.raises(RuntimeError, match="rotation loader failed"):
        A.open_sky(tmp_path, cat)
    assert not any(held(f) for f in files_of(tmp_path))
    for f in files_of(tmp_path):
        churn(f)


def test_the_subset_tool_releases_both_files_also_on_error(tmp_path):
    src, der = sample(tmp_path / "plu060.bsp"), sample(tmp_path / "copy.bsp")
    assert T.compare(src, der, {(901, 9), (999, 9)}, 5)["epochs"] == 5
    assert held(src) in (False, None) and held(der) in (False, None)
    der.write_bytes(b"not a DAF file at all" * 100)
    with pytest.raises(DafError):
        T.compare(src, der, {(901, 9), (999, 9)}, 5)
    assert held(src) in (False, None)
    churn(src)
    churn(der)
