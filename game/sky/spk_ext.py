"""Lazy, fail-closed SPK reader for the 32 bodies outside DE440: types 2 and 3 (Chebyshev) and 21 (Horizons).

``daf.SpkKernel`` checks every coefficient when it opens a file. That suits DE440 (114 MB) but not satellite kernels
of up to 1.2 GB or files with very many segments, so this reader opens only the segment list and checks each segment
and record when it is first used. The caller must verify the whole file (size, MD5) where a published value exists.

* Only frame 1 (ICRF) is accepted. Several targets, centres and segments per file are allowed; where segments of one
  target overlap in time the later one wins (SPICE rule).
* Type 21 "extended modified difference arrays" follow the NAIF SPK Required Reading and SPKE21: N records of
  ``4 MAXDIM + 11`` words, N final epochs, one directory epoch per 100 records, then ``MAXDIM, N``. A record holds
  ``TL, G[MAXDIM], x, vx, y, vy, z, vz, DT[3][MAXDIM], KQMAX1, KQ[3]`` and serves times up to its final epoch.

Nothing outside the stated coverage is ever returned. Times are TDB seconds past J2000, km and km/s.

The segment list is read by ``FastDaf``: the same checks, in the same order and with the same messages, as
``daf.DafFile`` (which stays as it is for the ten DE440 bodies), but each summary record is checked with NumPy instead
of one Python step per segment, and a ``Segment`` is only built when it is used. The Bennu file has 172 210 segments.
Overlap rule and boundaries are unchanged: a time belongs to a segment when start <= t <= end (both ends included);
where several segments of one target hold it, the one that comes last in the file wins.

File lifetime is explicit (Windows cannot delete, rename or rewrite a file while it is mapped). ``FastDaf`` maps the
file itself with one ``mmap`` and no handle stays open; ``close()`` (or ``with``) drops every view and unmaps it, and a
constructor that fails releases the file before the error leaves. Nothing refers back to its owner, so dropping the
last reference also unmaps at once, without the garbage collector.
"""

from __future__ import annotations

import math
import mmap
import traceback
from pathlib import Path

import numpy as np
from numpy.polynomial import chebyshev as _cheb

from .daf import EXPECTED_ND_NI, RECORD_BYTES, WORDS_PER_RECORD, DafError, DafFile, Segment

MAX_DIFFERENCE_DIM = 25  # SPK Required Reading limit for type 21


def comment_area(daf: DafFile) -> str:
    """The DAF comment text (records between the file record and the first summary record)."""
    first_summary = int(np.frombuffer(bytes(daf._raw[76:80]), dtype="<i4")[0])
    raw = b"".join(bytes(daf._raw[r * RECORD_BYTES: r * RECORD_BYTES + 1000]) for r in range(1, first_summary - 1))
    return raw.split(b"\x04")[0].replace(b"\0", b"\n").decode("latin-1")


class _SegmentList:
    """The segments of a file in file order, as arrays; ``Segment`` objects (with their names) are built on demand.
    It keeps the file's bytes for the names, never the file object itself (no reference cycle)."""

    def __init__(self, raw: np.ndarray, summary_words: int, cols: dict[str, np.ndarray]):
        self._raw, self._ss, self.cols = raw, summary_words, cols

    def __len__(self) -> int:
        return int(self.cols["start"].size)

    def __getitem__(self, i: int) -> Segment:
        c = self.cols
        if not -len(self) <= i < len(self):
            raise IndexError(i)
        i %= len(self)
        return Segment(float(c["start"][i]), float(c["end"][i]), int(c["target"][i]), int(c["center"][i]),
                       int(c["frame"][i]), int(c["type"][i]), int(c["first"][i]), int(c["last"][i]), self.name(i))

    def __iter__(self):
        return (self[i] for i in range(len(self)))

    def name(self, i: int) -> str:
        if self._raw is None:
            raise DafError("the file is closed")
        c, ss = self.cols, self._ss
        at = int(c["record"][i]) * RECORD_BYTES + int(c["slot"][i]) * ss * 8
        return bytes(self._raw[at: at + ss * 8]).decode("ascii", "replace").strip()

    def release(self) -> None:
        self._raw = None


class FastDaf(DafFile):
    """``DafFile`` with the summary records read record by record in NumPy. Same checks, order and messages.
    The file is mapped once with ``mmap`` (no open handle is kept) and unmapped by ``close()``."""

    def __init__(self, path: str | Path):  # noqa: D107 - the checks of DafFile.__init__, in its order and words
        self.path = Path(path)
        self._mm: mmap.mmap | None = None
        self._raw = self.words = self.segments = None  # type: ignore[assignment]
        try:
            size = self.path.stat().st_size
        except OSError as e:
            raise DafError(f"{self.path.name}: cannot read ({e})") from e
        if size < 2 * RECORD_BYTES or size % 8:
            raise DafError(f"{self.path.name}: size {size} is not a DAF file")
        try:
            with self.path.open("rb") as f:  # the handle is closed here; the mapping keeps what it needs
                self._mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (OSError, ValueError) as e:
            raise DafError(f"{self.path.name}: cannot read ({e})") from e
        try:
            self._read_header(size)
        except BaseException as e:
            traceback.clear_frames(e.__traceback__)  # the error's frames would keep views of the mapping alive
            self.close()
            raise

    def _read_header(self, size: int) -> None:
        raw = np.frombuffer(self._mm, dtype=np.uint8)
        head = bytes(raw[:RECORD_BYTES])
        idword = head[:8].decode("ascii", "replace")
        if not idword.startswith("DAF/"):
            raise DafError(f"{self.path.name}: not a DAF file (id word {idword!r})")
        fmt = head[88:96].decode("ascii", "replace")
        if fmt != "LTL-IEEE":
            raise DafError(f"{self.path.name}: binary format {fmt!r} is not supported (need LTL-IEEE)")
        self.kind = idword[4:].strip()
        if self.kind not in EXPECTED_ND_NI:
            raise DafError(f"{self.path.name}: DAF kind {self.kind!r} is not SPK or PCK")
        self.nd, self.ni = (int(v) for v in np.frombuffer(head[8:16], dtype="<i4"))
        if (self.nd, self.ni) != EXPECTED_ND_NI[self.kind]:
            raise DafError(f"{self.path.name}: ND/NI {self.nd}/{self.ni} invalid for {self.kind}")
        fward = int(np.frombuffer(head[76:80], dtype="<i4")[0])
        self.words = np.frombuffer(self._mm, dtype="<f8")
        self.n_records = size // RECORD_BYTES
        self._raw = raw
        self.segments = self._summaries(fward)
        if not self.segments:
            raise DafError(f"{self.path.name}: no segments")

    @property
    def closed(self) -> bool:
        return self._mm is None

    def close(self) -> None:
        """Drop every view of the file and unmap it. Safe to call twice."""
        if self.segments is not None:
            self.segments.release()
        self._raw = self.words = None  # type: ignore[assignment]
        mm, self._mm = self._mm, None
        if mm is not None:
            mm.close()  # BufferError here would mean a view escaped: a bug, not something to hide

    def __enter__(self) -> FastDaf:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _summaries(self, record: int) -> _SegmentList:  # type: ignore[override]
        ss = self.nd + (self.ni + 1) // 2
        max_sum = (WORDS_PER_RECORD - 3) // ss
        seen: set[int] = set()
        recs: list[int] = []
        counts: list[int] = []
        chain_error: DafError | None = None
        while record > 0:  # the record chain itself: few thousand steps at most
            if record in seen:
                chain_error = DafError(f"{self.path.name}: summary record loop at {record}")
                break
            if record < 2 or record + 1 > self.n_records:
                chain_error = DafError(f"{self.path.name}: summary record {record} outside the file")
                break
            seen.add(record)
            base = (record - 1) * WORDS_PER_RECORD
            ctrl = np.asarray(self.words[base: base + 3], dtype=np.float64)
            if not np.all(np.isfinite(ctrl)) or np.any(ctrl != np.floor(ctrl)):
                chain_error = DafError(f"{self.path.name}: bad control words in record {record}")
                break
            nxt, nsum = int(ctrl[0]), int(ctrl[2])
            if not 0 <= nsum <= max_sum or nxt < 0:
                chain_error = DafError(f"{self.path.name}: record {record} claims {nsum} summaries / next {nxt}")
                break
            recs.append(record)
            counts.append(nsum)
            record = nxt
        cnt = np.array(counts, dtype=np.int64)
        n = int(cnt.sum())
        rec = np.repeat(np.array(recs, dtype=np.int64), cnt)
        slot = np.arange(n, dtype=np.int64) - np.repeat(np.cumsum(cnt) - cnt, cnt)  # place inside its record
        word0 = (rec - 1) * WORDS_PER_RECORD + 3 + slot * ss  # 0-based word index of each summary
        words = np.asarray(self.words)
        dc = words[word0[:, None] + np.arange(self.nd)].astype(np.float64).reshape(n, self.nd)
        packed = np.ascontiguousarray(words[word0[:, None] + np.arange(self.nd, ss)], dtype="<f8").reshape(n, ss - self.nd)
        ic = packed.view("<i4").reshape(n, 2 * (ss - self.nd))[:, : self.ni].astype(np.int64)
        if self.kind == "SPK":
            target, center, frame, dtype, a0, a1 = (ic[:, j] for j in range(6))
        else:  # binary PCK: (frame class id, base frame, type, start, end)
            target, frame, dtype, a0, a1 = (ic[:, j] for j in range(5))
            center = np.full(n, -1, dtype=np.int64)
        cols = dict(start=dc[:, 0], end=dc[:, 1], target=target, center=center, frame=frame, type=dtype, first=a0,
                    last=a1, record=rec, slot=slot)
        out = _SegmentList(self._raw, ss, cols)
        with np.errstate(invalid="ignore"):
            bad_time = ~(np.all(np.isfinite(dc), axis=1) & (dc[:, 0] <= dc[:, 1]))
        base = (rec - 1) * WORDS_PER_RECORD
        overlaps_summary = (a0 <= (rec + 1) * WORDS_PER_RECORD) & (a1 >= base + 1)
        bad_addr = ~((WORDS_PER_RECORD < a0) & (a0 <= a1) & (a1 <= words.size)) | overlaps_summary
        bad = np.flatnonzero(bad_time | bad_addr)
        if bad.size:  # the first bad summary in file order, reported as DafFile reports it
            i = int(bad[0])
            if bad_time[i]:
                raise DafError(f"{self.path.name}: segment {out.name(i)!r} has bad time bounds")
            raise DafError(f"{self.path.name}: segment {out.name(i)!r} addresses {int(a0[i])}..{int(a1[i])} outside the data")
        if chain_error is not None:  # every summary before the bad record was sound, as DafFile would have found
            raise chain_error
        return out


class _Chebyshev:
    def __init__(self, words: np.ndarray, seg: Segment):
        length = seg.end_word - seg.start_word + 1
        if length < 9:
            raise DafError(f"segment {seg.name!r}: only {length} words")
        init, intlen, rsize, n = (float(x) for x in words[seg.end_word - 4: seg.end_word])
        self.comp = 3 if seg.data_type == 2 else 6
        if not (all(map(math.isfinite, (init, intlen, rsize, n))) and intlen > 0 and rsize == int(rsize) and n == int(n)
                and n >= 1 and rsize >= 2 + self.comp and (rsize - 2) % self.comp == 0 and rsize * n + 4 == length):
            raise DafError(f"segment {seg.name!r}: bad trailer {init}, {intlen}, {rsize}, {n}")
        self.init, self.intlen, self.rsize, self.n = init, intlen, int(rsize), int(n)
        self.tol = 1e-9 * max(1.0, abs(init) + intlen * n)
        if seg.start_et < init - self.tol or seg.end_et > init + intlen * n + self.tol:
            raise DafError(f"segment {seg.name!r}: summary times exceed the record coverage")
        self.words, self.seg = words, seg

    def evaluate(self, et: float) -> tuple[np.ndarray, np.ndarray]:
        i = min(max(int((et - self.init) // self.intlen), 0), self.n - 1)
        a = self.seg.start_word - 1 + i * self.rsize
        rec = np.array(self.words[a: a + self.rsize], dtype=np.float64)
        mid, radius = float(rec[0]), float(rec[1])
        if not (np.all(np.isfinite(rec)) and abs(mid - (self.init + self.intlen * (i + 0.5))) <= self.tol
                and abs(radius - self.intlen / 2) <= self.tol):
            raise DafError(f"segment {self.seg.name!r}: record {i} is damaged or out of place")
        c = rec[2:].reshape(self.comp, -1).T
        s = (et - mid) / radius
        pos = _cheb.chebval(s, c[:, :3])
        vel = _cheb.chebval(s, c[:, 3:]) if self.comp == 6 else _cheb.chebval(s, _cheb.chebder(c)) / radius
        return pos, vel


class _DifferenceArray:
    def __init__(self, words: np.ndarray, seg: Segment):
        length = seg.end_word - seg.start_word + 1
        dim, n = (float(x) for x in words[seg.end_word - 2: seg.end_word])
        if not (1 <= dim <= MAX_DIFFERENCE_DIM and dim == int(dim) and 1 <= n <= length and n == int(n)):
            raise DafError(f"segment {seg.name!r}: bad type 21 trailer {dim}, {n}")
        self.dim, self.n, self.size = int(dim), int(n), 4 * int(dim) + 11
        if self.n * (self.size + 1) + self.n // 100 + 2 != length:
            raise DafError(f"segment {seg.name!r}: {self.n} difference records do not fit {length} words")
        a = seg.start_word - 1
        self.records = np.array(words[a: a + self.n * self.size], dtype=np.float64).reshape(self.n, self.size)
        self.epochs = np.array(words[a + self.n * self.size: a + self.n * (self.size + 1)], dtype=np.float64)
        directory = words[a + self.n * (self.size + 1): seg.end_word - 2]
        kqmax1, kq = self.records[:, -4], self.records[:, -3:]
        if not (np.all(np.isfinite(self.records)) and np.all(np.isfinite(self.epochs))):
            raise DafError(f"segment {seg.name!r}: non-finite difference data")
        if np.any(np.diff(self.epochs) <= 0) or not np.array_equal(directory, self.epochs[99::100]):
            raise DafError(f"segment {seg.name!r}: epochs are not increasing or their directory differs")
        if seg.end_et > self.epochs[-1]:
            raise DafError(f"segment {seg.name!r}: summary times exceed the last epoch")
        if (np.any(kqmax1 != np.floor(kqmax1)) or np.any(kq != np.floor(kq)) or np.any(kq < 0) or np.any(kq > self.dim)
                or np.any(kqmax1 < 2) or np.any(kq.max(axis=1) > kqmax1 - 1) or np.any(kqmax1 > self.dim + 1)):
            raise DafError(f"segment {seg.name!r}: bad integration orders")
        used = np.arange(self.dim) < (kqmax1 - 2)[:, None]
        if np.any(self.records[:, 1: self.dim + 1][used] == 0.0):
            raise DafError(f"segment {seg.name!r}: zero step in a difference record")

    def evaluate(self, et: float) -> tuple[np.ndarray, np.ndarray]:
        rec = self.records[min(int(np.searchsorted(self.epochs, et)), self.n - 1)]  # first final epoch >= et
        dim = self.dim
        g, ref = rec[1: dim + 1], rec[dim + 1: dim + 7]
        dt = rec[dim + 7: 4 * dim + 7].reshape(3, dim)
        kqmax1, kq = int(rec[-4]), rec[-3:].astype(int)
        delta = et - float(rec[0])
        fc, wc, tp = [1.0], [], delta
        for j in range(kqmax1 - 2):
            fc.append(tp / g[j])
            wc.append(delta / g[j])
            tp = delta + g[j]
        w = [1.0 / j for j in range(1, kqmax1 + 1)] + [0.0] * dim
        ks, jx = kqmax1 - 1, 0
        while ks >= 2:
            jx += 1
            for j in range(1, jx + 1):
                w[j + ks - 1] = fc[j] * w[j + ks - 2] - wc[j - 1] * w[j + ks - 1]
            ks -= 1
        acc = np.array([sum(dt[i, j] * w[j + ks] for j in range(kq[i])) for i in range(3)])
        pos = ref[0::2] + delta * (ref[1::2] + delta * acc)
        for j in range(1, jx + 1):
            w[j + ks - 1] = fc[j] * w[j + ks - 2] - wc[j - 1] * w[j + ks - 1]
        ks -= 1
        acc = np.array([sum(dt[i, j] * w[j + ks] for j in range(kq[i])) for i in range(3)])
        return pos, ref[1::2] + delta * acc


_READERS = {2: _Chebyshev, 3: _Chebyshev, 21: _DifferenceArray}


class SpkFile:
    """One SPK file. Opening it reads the segment list only."""

    def __init__(self, path: str | Path):
        self.daf = FastDaf(path)
        self.name = Path(path).name
        self._open: dict[int, _Chebyshev | _DifferenceArray] = {}
        if self.daf.kind != "SPK":
            self.daf.close()
            raise DafError(f"{self.name}: not an SPK file ({self.daf.kind})")
        segs: _SegmentList = self.daf.segments  # type: ignore[assignment]
        c = segs.cols
        order = np.argsort(c["target"], kind="stable")  # file order kept inside each target
        cut = np.flatnonzero(np.diff(c["target"][order])) + 1
        # target -> (starts, ends, positions in the file), each in file order
        self._index: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {
            int(c["target"][g[0]]): (c["start"][g], c["end"][g], g) for g in np.split(order, cut) if g.size}
        self._segments = segs
        self._required: set[tuple[int, int]] = set()

    @property
    def closed(self) -> bool:
        return self.daf.closed

    def close(self) -> None:
        """Release the file (Windows can then delete, rename or rewrite it). Reading afterwards is a DafError."""
        self._open.clear()  # readers hold views of the mapping
        self.daf.close()

    def __enter__(self) -> SpkFile:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def targets(self) -> list[int]:
        return sorted(self._index)

    def pairs(self) -> set[tuple[int, int]]:
        """Every (target, centre) the file holds."""
        c = self._segments.cols
        return {(int(t), int(z)) for t, z in set(zip(c["target"].tolist(), c["center"].tolist()))}

    def segment_types(self) -> set[int]:
        return {int(v) for v in np.unique(self._segments.cols["type"])}

    def segment_frames(self) -> set[int]:
        return {int(v) for v in np.unique(self._segments.cols["frame"])}

    def require(self, target: int, center: int) -> None:
        """Every segment of ``target`` must be relative to ``center``, in ICRF, in a type this reader knows."""
        if (target, center) in self._required:
            return
        if target not in self._index:
            raise DafError(f"{self.name}: no data for {target}")
        g, c = self._index[target][2], self._segments.cols
        bad = np.flatnonzero((c["center"][g] != center) | (c["frame"][g] != 1) | ~np.isin(c["type"][g], list(_READERS)))
        if bad.size:  # the first bad segment in file order, its first failing check
            s = self._segments[int(g[bad[0]])]
            if s.center != center:
                raise DafError(f"{self.name}: {target} is given relative to {s.center}, expected {center}")
            if s.frame != 1:
                raise DafError(f"{self.name}: {target} is in frame {s.frame}, only ICRF (1) is supported")
            raise DafError(f"{self.name}: {target} uses SPK type {s.data_type}, supported: 2, 3, 21")
        self._required.add((target, center))

    def covers(self, target: int, et: float) -> bool:
        a, z, _ = self._index[target]
        return bool(np.any((a <= et) & (et <= z)))

    def coverage(self, target: int) -> list[tuple[float, float]]:
        """Joined time ranges (TDB seconds past J2000), so that a hole in the file shows."""
        out: list[tuple[float, float]] = []
        for a, z in sorted(zip(self._index[target][0].tolist(), self._index[target][1].tolist())):
            if out and a <= out[-1][1]:
                out[-1] = (out[-1][0], max(out[-1][1], z))
            else:
                out.append((a, z))
        return out

    def state(self, target: int, center: int, et: float) -> tuple[np.ndarray, np.ndarray]:
        self.require(target, center)
        a, z, g = self._index[target]
        hit = np.flatnonzero((a <= et) & (et <= z))
        if not math.isfinite(et) or not hit.size:
            raise DafError(f"{self.name}: no data for {target} at ET {et}")
        if self.daf.closed:
            raise DafError(f"{self.name}: the file is closed")
        seg = self._segments[int(g[hit[-1]])]  # the last segment in the file that holds et wins
        reader = None
        try:
            reader = self._open.get(seg.start_word)
            if reader is None:
                reader = self._open[seg.start_word] = _READERS[seg.data_type](self.daf.words, seg)
            return reader.evaluate(et)
        except Exception as e:  # damage found now: the caller may close the file, so no frame may keep a view
            reader = None  # noqa: F841 - this frame stays in the traceback
            traceback.clear_frames(e.__traceback__)
            raise
