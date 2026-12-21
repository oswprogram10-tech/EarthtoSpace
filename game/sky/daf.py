"""Minimal reader for NAIF DAF files: SPK (types 2 and 3) and binary PCK (type 2) Chebyshev segments.

Only what the dated sky needs, in NumPy, without SPICE:

* DAF layout (NAIF "DAF Required Reading"): a 1024-byte file record (ID word, ND, NI, first summary record),
  then doubly linked summary records; addresses are 1-based 8-byte words. Only little-endian
  ``LTL-IEEE`` files are accepted (all JPL/NAIF generic kernels used here are).
* SPK type 2 (Chebyshev position) / type 3 (position and velocity) and binary PCK type 2 (Chebyshev Euler
  angles): records ``[MID, RADIUS, coefficients...]`` with the segment trailer ``INIT, INTLEN, RSIZE, N``.

Times are TDB seconds past J2000 (the SPICE "ET"). Positions are km, angles radians. The file is memory
mapped, so a 114 MB DE440 file is not read into memory.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


class DafError(ValueError):
    pass


@dataclass(frozen=True)
class Segment:
    start_et: float
    end_et: float
    target: int  # SPK: target body; PCK: frame class id
    center: int  # SPK: centre body; PCK: unused (-1)
    frame: int  # SPK/PCK: reference frame code (1 = J2000/ICRF)
    data_type: int
    start_word: int  # 1-based
    end_word: int
    name: str


class ChebyshevSegment:
    """One type-2/3 segment. ``components`` = 3 (type 2 / PCK 2) or 6 (type 3)."""

    def __init__(self, words: np.ndarray, seg: Segment):
        if seg.data_type not in (2, 3):
            raise DafError(f"unsupported data type {seg.data_type} in segment {seg.name!r}")
        self.seg = seg
        init, intlen, rsize, n = words[seg.end_word - 4: seg.end_word]
        self.init = float(init)
        self.intlen = float(intlen)
        self.rsize = int(rsize)
        self.n = int(n)
        self.components = 3 if seg.data_type == 2 else 6
        self.ncoef = (self.rsize - 2) // self.components
        if 2 + self.components * self.ncoef != self.rsize:
            raise DafError(f"segment {seg.name!r}: record size {self.rsize} does not fit {self.components} components")
        first = seg.start_word - 1
        self.records = words[first: first + self.rsize * self.n].reshape(self.n, self.rsize)

    def covers(self, et: float) -> bool:
        return self.seg.start_et <= et <= self.seg.end_et

    def evaluate(self, et: float) -> tuple[np.ndarray, np.ndarray]:
        """(value[3], rate[3] per second). Type 3 returns its own velocity coefficients."""
        idx = int((et - self.init) // self.intlen)
        idx = min(max(idx, 0), self.n - 1)
        rec = self.records[idx]
        mid, radius = float(rec[0]), float(rec[1])
        s = (et - mid) / radius
        k = self.ncoef
        t = np.empty(k)
        dt = np.empty(k)
        t[0], dt[0] = 1.0, 0.0
        if k > 1:
            t[1], dt[1] = s, 1.0
        for i in range(2, k):
            t[i] = 2.0 * s * t[i - 1] - t[i - 2]
            dt[i] = 2.0 * t[i - 1] + 2.0 * s * dt[i - 1] - dt[i - 2]
        coefs = rec[2:].reshape(self.components, k)
        val = coefs[:3] @ t
        if self.components == 6:
            rate = coefs[3:] @ t
        else:
            rate = (coefs[:3] @ dt) / radius
        return val, rate


class DafFile:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        raw = np.memmap(self.path, dtype=np.uint8, mode="r")
        if raw.size < 1024:
            raise DafError(f"{self.path.name}: too small for a DAF file")
        head = bytes(raw[:1024])
        idword = head[:8].decode("ascii", "replace")
        if not idword.startswith("DAF/"):
            raise DafError(f"{self.path.name}: not a DAF file (id word {idword!r})")
        fmt = head[88:96].decode("ascii", "replace")
        if fmt != "LTL-IEEE":
            raise DafError(f"{self.path.name}: binary format {fmt!r} is not supported (need LTL-IEEE)")
        self.kind = idword[4:].strip()  # "SPK" or "PCK"
        ints = np.frombuffer(head[8:16], dtype="<i4")
        self.nd, self.ni = int(ints[0]), int(ints[1])
        fward = int(np.frombuffer(head[76:80], dtype="<i4")[0])
        self.words = np.memmap(self.path, dtype="<f8", mode="r")
        self.segments = list(self._summaries(fward))

    def _summaries(self, record: int):
        ss = self.nd + (self.ni + 1) // 2
        while record > 0:
            base = (record - 1) * 128  # 128 words per 1024-byte record
            ctrl = self.words[base: base + 3]
            nxt, nsum = int(ctrl[0]), int(ctrl[2])
            name_base = record * 128 * 8  # names follow in the next record
            for i in range(nsum):
                sw = base + 3 + i * ss
                dc = self.words[sw: sw + self.nd]
                ic = np.frombuffer(self.words[sw + self.nd: sw + ss].tobytes(), dtype="<i4")[: self.ni]
                nm = bytes(np.memmap(self.path, dtype=np.uint8, mode="r")[name_base + i * ss * 8: name_base + (i + 1) * ss * 8])
                name = nm.decode("ascii", "replace").strip()
                if self.kind.startswith("SPK"):
                    target, center, frame, dtype, a0, a1 = (int(v) for v in ic[:6])
                else:  # binary PCK: NI = 5 (frame class id, ref frame, type, start, end)
                    target, frame, dtype, a0, a1 = (int(v) for v in ic[:5])
                    center = -1
                yield Segment(float(dc[0]), float(dc[1]), target, center, frame, dtype, a0, a1, name)
            record = nxt

    def chebyshev(self, seg: Segment) -> ChebyshevSegment:
        return ChebyshevSegment(self.words, seg)


class SpkKernel:
    """Position of ``target`` relative to ``center`` straight from one segment (no chaining here)."""

    def __init__(self, path: str | Path):
        self.daf = DafFile(path)
        if not self.daf.kind.startswith("SPK"):
            raise DafError(f"{Path(path).name}: not an SPK file ({self.daf.kind})")
        self._by_pair: dict[tuple[int, int], list[ChebyshevSegment]] = {}
        for seg in self.daf.segments:
            if seg.frame != 1:
                raise DafError(f"{seg.name!r}: reference frame {seg.frame} (only J2000/ICRF = 1 supported)")
            self._by_pair.setdefault((seg.target, seg.center), []).append(self.daf.chebyshev(seg))

    def pairs(self) -> list[tuple[int, int]]:
        return sorted(self._by_pair)

    def coverage(self, target: int, center: int) -> tuple[float, float]:
        segs = self._by_pair[(target, center)]
        return min(s.seg.start_et for s in segs), max(s.seg.end_et for s in segs)

    def state(self, target: int, center: int, et: float) -> tuple[np.ndarray, np.ndarray]:
        for s in reversed(self._by_pair[(target, center)]):  # later segments take precedence (SPICE rule)
            if s.covers(et):
                return s.evaluate(et)
        raise DafError(f"no segment for {target} wrt {center} at ET {et}")


class BinaryPck:
    """Euler angles (radians) and their rates for one frame class id (e.g. 31008 = MOON_PA_DE440)."""

    def __init__(self, path: str | Path):
        self.daf = DafFile(path)
        if not self.daf.kind.startswith("PCK"):
            raise DafError(f"{Path(path).name}: not a binary PCK file ({self.daf.kind})")
        self._by_class: dict[int, list[ChebyshevSegment]] = {}
        for seg in self.daf.segments:
            if seg.frame != 1:
                raise DafError(f"{seg.name!r}: base frame {seg.frame} (only J2000/ICRF = 1 supported)")
            self._by_class.setdefault(seg.target, []).append(self.daf.chebyshev(seg))

    def coverage(self, class_id: int) -> tuple[float, float]:
        segs = self._by_class[class_id]
        return min(s.seg.start_et for s in segs), max(s.seg.end_et for s in segs)

    def angles(self, class_id: int, et: float) -> tuple[np.ndarray, np.ndarray]:
        for s in reversed(self._by_class[class_id]):
            if s.covers(et):
                return s.evaluate(et)
        raise DafError(f"no PCK segment for frame class {class_id} at ET {et}")
