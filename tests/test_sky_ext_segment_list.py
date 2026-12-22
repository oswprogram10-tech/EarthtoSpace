"""The fast segment list of the extended-sky reader (FastDaf) against the existing DAF reader and the SPICE rule.

Bennu's pre-computed file has 172 210 segments; R1 built one Python object per segment on opening. R2 reads each
summary record with NumPy. These tests hold it to the old behaviour exactly: the same segments in the same file order
(names included), the same first error with the same message on damaged files, and the same choice of segment:
start <= t <= end with both ends included, and where segments of one target overlap, the one LAST in the file wins.
Synthetic files only (tests/sky_ext_synth.py).
"""

from __future__ import annotations

import math
import struct
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from sky_ext_synth import PER_RECORD, cheb_segment, spk_bytes  # noqa: E402

from game.sky.daf import DafError, DafFile  # noqa: E402
from game.sky.spk_ext import _READERS, FastDaf, SpkFile  # noqa: E402

DAY = 86400.0


def marked(target, a, z, mark, center=10):
    """A segment over [a, z] whose x position is ``mark`` everywhere: the answer names the segment that gave it."""
    coefs = np.zeros((3, 2))
    coefs[0, 0] = mark
    return cheb_segment(target, center, [coefs], a, z - a, bounds=(a, z))  # summary bounds exactly a and z


def random_file(rng, n, targets=(2101955, 501, 502)):
    segs, bounds = [], []
    for i in range(n):
        a = float(rng.integers(0, 400)) * DAY / 4 + float(rng.choice([0.0, 0.25, 1e-3]))
        z = a + float(rng.integers(1, 40)) * DAY / 4
        t = int(rng.choice(targets))
        segs.append(marked(t, a, z, i))
        bounds.append((t, a, z))
    return segs, bounds


def expected(bounds, target, t):
    hits = [i for i, (k, a, z) in enumerate(bounds) if k == target and a <= t <= z]
    return hits[-1] if hits else None


@pytest.mark.parametrize("seed,n", [(1, 1), (2, PER_RECORD), (3, PER_RECORD + 1), (4, 7 * PER_RECORD + 3), (5, 400)])
def test_same_segments_in_the_same_order_as_the_existing_reader(tmp_path, seed, n):
    f = tmp_path / "s.bsp"
    f.write_bytes(spk_bytes(random_file(np.random.default_rng(seed), n)[0], comment="a comment\nof two lines"))
    old, new = DafFile(f), FastDaf(f)
    assert len(new.segments) == len(old.segments) == n
    assert list(new.segments) == old.segments  # every field, names included
    assert [new.segments[i] for i in (-1, 0, n // 2)] == [old.segments[i] for i in (-1, 0, n // 2)]
    with pytest.raises(IndexError):
        new.segments[n]


@pytest.mark.parametrize("seed", range(6))
def test_last_segment_in_the_file_wins_and_both_ends_are_included(tmp_path, seed):
    rng = np.random.default_rng(100 + seed)
    segs, bounds = random_file(rng, 180)
    f = tmp_path / "o.bsp"
    f.write_bytes(spk_bytes(segs))
    k = SpkFile(f)
    for target in (2101955, 501, 502):
        mine = [(a, z) for t, a, z in bounds if t == target]
        times = {x for a, z in mine for x in (a, z, np.nextafter(a, -math.inf), np.nextafter(z, math.inf))}
        times |= set(rng.uniform(-DAY, 120 * DAY, 300).tolist())
        for t in sorted(times):
            want = expected(bounds, target, t)
            assert k.covers(target, t) == (want is not None)
            if want is None:
                with pytest.raises(DafError, match="no data"):
                    k.state(target, 10, t)
            else:
                assert k.state(target, 10, t)[0][0] == want, (target, t)


def test_identical_records_at_a_shared_boundary_belong_to_the_later_segment(tmp_path):
    """Bennu's segments meet end to start; the shared instant is answered by the segment written after."""
    f = tmp_path / "b.bsp"
    f.write_bytes(spk_bytes([marked(2101955, 0.0, DAY, 7), marked(2101955, DAY, 2 * DAY, 8),
                             marked(2101955, 2 * DAY, 3 * DAY, 9), marked(2101955, DAY, 2 * DAY, 3)]))
    k = SpkFile(f)
    assert [k.state(2101955, 10, t)[0][0] for t in (0.0, DAY, 1.5 * DAY, 2 * DAY, 3 * DAY)] == [7, 3, 3, 3, 9]
    assert k.coverage(2101955) == [(0.0, 3 * DAY)]


def r1_state(daf: DafFile, target: int, center: int, et: float):
    """The R1 lookup, rebuilt from the existing reader's segment list: last segment in the file holding et wins."""
    segs = [x for x in daf.segments if x.target == target]
    hit = [x for x in segs if x.start_et <= et <= x.end_et]
    if not hit or any(x.center != center for x in segs):
        raise DafError("no data")
    return _READERS[hit[-1].data_type](daf.words, hit[-1]).evaluate(et)


def test_answers_are_bit_identical_to_the_r1_lookup(tmp_path):
    rng = np.random.default_rng(9)
    segs = []
    for i in range(70):  # overlapping Chebyshev segments of two targets, types 2 and 3
        start, n = float(rng.integers(0, 30)) * 7e4, int(rng.integers(1, 6))
        t, ty = int(rng.choice([901, 999])), int(rng.choice([2, 3]))
        segs.append(cheb_segment(t, 9, rng.normal(size=(n, 3 if ty == 2 else 6, 9)) * 1e5, start, 7e4, data_type=ty))
    f = tmp_path / "c.bsp"
    f.write_bytes(spk_bytes(segs))
    new, old = SpkFile(f), DafFile(f)
    edges = [x for s in segs for x in (s[0], s[1])]
    for et in [*edges, *rng.uniform(0, 36 * 7e4, 300)]:
        for t in (901, 999):
            try:
                want = r1_state(old, t, 9, float(et))
            except DafError:
                assert not new.covers(t, float(et))
                continue
            got = new.state(t, 9, float(et))
            assert np.array_equal(got[0], want[0]) and np.array_equal(got[1], want[1])  # same bits


# --------------------------------------------------------------------------------- damage: same first error
def summary_word(raw: bytes, record: int, slot: int, word: int) -> int:
    """Byte offset of word ``word`` (0 = start time .. 2 = first packed int pair) of summary ``slot``."""
    return (record - 1) * 1024 + (3 + slot * 5 + word) * 8


def damaged(tmp_path, where):
    segs = [marked(501, i * DAY, (i + 1) * DAY, i) for i in range(3 * PER_RECORD)]
    raw = bytearray(spk_bytes(segs))
    first = struct.unpack("<i", raw[76:80])[0]
    second = first + 2
    edits = {
        "nan_start": (summary_word(raw, second, 4, 0), struct.pack("<d", math.nan)),
        "reversed": (summary_word(raw, first, 3, 1), struct.pack("<d", -5.0)),
        "address": (summary_word(raw, second, 2, 4) + 4, struct.pack("<i", 10**8)),
        "into_summary": (summary_word(raw, first + 4, 0, 4), struct.pack("<i", (first + 4) * 128 - 10)),
        "two_in_one": None,
        "loop": ((second - 1) * 1024, struct.pack("<d", float(first))),
        "outside": ((second - 1) * 1024, struct.pack("<d", 999.0)),
        "control": ((second - 1) * 1024 + 16, struct.pack("<d", 2.5)),
        "count": ((first - 1) * 1024 + 16, struct.pack("<d", 26.0)),
        "loop_after_bad_summary": None,
    }
    if where == "two_in_one":  # two bad summaries: the earlier one in the file is reported
        for at, val in ((summary_word(raw, second, 9, 0), struct.pack("<d", math.inf)),
                        (summary_word(raw, second, 1, 4), struct.pack("<i", 0))):
            raw[at: at + len(val)] = val
    elif where == "loop_after_bad_summary":  # a bad summary in record 1 comes before a loop found at record 2
        for at, val in ((summary_word(raw, first, 20, 1), struct.pack("<d", -1e30)),
                        ((second - 1) * 1024, struct.pack("<d", float(first)))):
            raw[at: at + len(val)] = val
    else:
        at, val = edits[where]
        raw[at: at + len(val)] = val
    f = tmp_path / f"{where}.bsp"
    f.write_bytes(bytes(raw))
    return f


@pytest.mark.parametrize("where", ["nan_start", "reversed", "address", "into_summary", "two_in_one", "loop", "outside",
                                   "control", "count", "loop_after_bad_summary"])
def test_damaged_summaries_give_the_same_first_error(tmp_path, where):
    f = damaged(tmp_path, where)
    with pytest.raises(DafError) as old:
        DafFile(f)
    with pytest.raises(DafError) as new:
        FastDaf(f)
    assert str(new.value) == str(old.value)


def test_an_empty_segment_list_is_refused_as_before(tmp_path):
    raw = bytearray(spk_bytes([marked(501, 0.0, DAY, 0)]))
    first = struct.unpack("<i", raw[76:80])[0]
    raw[(first - 1) * 1024 + 16: (first - 1) * 1024 + 24] = struct.pack("<d", 0.0)  # NSUM = 0
    f = tmp_path / "e.bsp"
    f.write_bytes(bytes(raw))
    for cls in (DafFile, FastDaf):
        with pytest.raises(DafError, match="no segments"):
            cls(f)


def test_wrong_centre_frame_or_type_is_found_in_any_segment(tmp_path):
    for i, (field, value, word) in enumerate([("center", 5, "relative to 5"), ("frame", 17, "frame 17"),
                                              ("type", 13, "type 13")]):
        segs = [marked(501, j * DAY, (j + 1) * DAY, j) for j in range(60)]
        a, z, t, c, fr, ty, data = segs[41]
        segs[41] = (a, z, t, 5 if field == "center" else c, 17 if field == "frame" else fr, 13 if field == "type" else ty,
                    data)
        f = tmp_path / f"w{i}.bsp"
        f.write_bytes(spk_bytes(segs))
        with pytest.raises(DafError, match=word):
            SpkFile(f).require(501, 10)


# ------------------------------------------------------------------------------------- Bennu-sized list
def test_bennu_sized_file_same_list_and_much_faster(tmp_path):
    n = 172_210  # segments in sb-101955-118_long.bsp (R1 report)
    f = tmp_path / "bennu_like.bsp"
    f.write_bytes(spk_bytes([marked(2101955, i * DAY / 2, (i + 1) * DAY / 2, i) for i in range(n)]))
    t0 = time.perf_counter()
    old = DafFile(f).segments
    t1 = time.perf_counter()
    k = SpkFile(f)
    t2 = time.perf_counter()
    assert list(k.daf.segments) == old
    # the ratio, not a time: about 25x here; 4x keeps the test meaningful on a slow runner
    assert (t2 - t1) * 4 < (t1 - t0), (t1 - t0, t2 - t1)
    for i in (0, 1, 86_104, n - 2, n - 1):
        assert k.state(2101955, 10, i * DAY / 2)[0][0] == i  # a shared end goes to the later segment
    assert k.state(2101955, 10, n * DAY / 2)[0][0] == n - 1
