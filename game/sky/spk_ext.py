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
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from numpy.polynomial import chebyshev as _cheb

from .daf import RECORD_BYTES, DafError, DafFile, Segment

MAX_DIFFERENCE_DIM = 25  # SPK Required Reading limit for type 21


def comment_area(daf: DafFile) -> str:
    """The DAF comment text (records between the file record and the first summary record)."""
    first_summary = int(np.frombuffer(bytes(daf._raw[76:80]), dtype="<i4")[0])
    raw = b"".join(bytes(daf._raw[r * RECORD_BYTES: r * RECORD_BYTES + 1000]) for r in range(1, first_summary - 1))
    return raw.split(b"\x04")[0].replace(b"\0", b"\n").decode("latin-1")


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
        self.daf = DafFile(path)
        self.name = Path(path).name
        if self.daf.kind != "SPK":
            raise DafError(f"{self.name}: not an SPK file ({self.daf.kind})")
        self._index: dict[int, tuple[np.ndarray, np.ndarray, list[Segment]]] = {}
        by_target: dict[int, list[Segment]] = {}
        for s in self.daf.segments:
            by_target.setdefault(s.target, []).append(s)
        for t, segs in by_target.items():
            self._index[t] = (np.array([s.start_et for s in segs]), np.array([s.end_et for s in segs]), segs)
        self._open: dict[int, _Chebyshev | _DifferenceArray] = {}
        self._required: set[tuple[int, int]] = set()

    def targets(self) -> list[int]:
        return sorted(self._index)

    def require(self, target: int, center: int) -> None:
        """Every segment of ``target`` must be relative to ``center``, in ICRF, in a type this reader knows."""
        if (target, center) in self._required:
            return
        if target not in self._index:
            raise DafError(f"{self.name}: no data for {target}")
        for s in self._index[target][2]:
            if s.center != center:
                raise DafError(f"{self.name}: {target} is given relative to {s.center}, expected {center}")
            if s.frame != 1:
                raise DafError(f"{self.name}: {target} is in frame {s.frame}, only ICRF (1) is supported")
            if s.data_type not in _READERS:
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
        a, z, segs = self._index[target]
        hit = np.flatnonzero((a <= et) & (et <= z))
        if not math.isfinite(et) or not hit.size:
            raise DafError(f"{self.name}: no data for {target} at ET {et}")
        seg = segs[int(hit[-1])]
        reader = self._open.get(seg.start_word)
        if reader is None:
            reader = self._open[seg.start_word] = _READERS[seg.data_type](self.daf.words, seg)
        return reader.evaluate(et)
