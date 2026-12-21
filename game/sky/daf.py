"""Minimal, fail-closed reader for NAIF DAF files: SPK (types 2 and 3) and binary PCK (type 2) Chebyshev segments.

Only what the dated sky needs, in NumPy, without SPICE:

* DAF layout (NAIF "DAF Required Reading"): a 1024-byte file record (ID word, ND, NI, first summary record),
  then doubly linked summary records; addresses are 1-based 8-byte words. Only little-endian ``LTL-IEEE`` files
  are accepted (all JPL/NAIF generic kernels used here are).
* SPK type 2 (Chebyshev position) / type 3 (position and velocity) and binary PCK type 2 (Chebyshev Euler
  angles): records ``[MID, RADIUS, coefficients...]`` with the segment trailer ``INIT, INTLEN, RSIZE, N``.

Every structural fact is checked before use (file size, ND/NI, record links and loops, summary counts, segment
address ranges, trailer consistency, finite coefficients, record coverage); any violation raises ``DafError``.
Nothing here raises IndexError/KeyError/ValueError for a malformed file.

Times are TDB seconds past J2000 (the SPICE "ET"). Positions are km, angles radians. The file is memory
mapped, so a 114 MB DE440 file is not read into memory.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RECORD_BYTES = 1024
WORDS_PER_RECORD = 128
EXPECTED_ND_NI = {"SPK": (2, 6), "PCK": (2, 5)}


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
    start_word: int  # 1-based, inclusive
    end_word: int  # 1-based, inclusive
    name: str


class ChebyshevSegment:
    """One type-2/3 segment. ``components`` = 3 (type 2 / PCK 2) or 6 (type 3)."""

    def __init__(self, words: np.ndarray, seg: Segment):
        if seg.data_type not in (2, 3):
            raise DafError(f"unsupported data type {seg.data_type} in segment {seg.name!r}")
        self.seg = seg
        length = seg.end_word - seg.start_word + 1
        if length < 4 + 5:
            raise DafError(f"segment {seg.name!r}: only {length} words")
        trailer = np.asarray(words[seg.end_word - 4: seg.end_word], dtype=np.float64)
        if not np.all(np.isfinite(trailer)):
            raise DafError(f"segment {seg.name!r}: non-finite trailer")
        init, intlen, rsize_f, n_f = (float(x) for x in trailer)
        if rsize_f != math.floor(rsize_f) or n_f != math.floor(n_f) or intlen <= 0.0:
            raise DafError(f"segment {seg.name!r}: bad trailer INTLEN={intlen} RSIZE={rsize_f} N={n_f}")
        self.components = 3 if seg.data_type == 2 else 6
        self.rsize, self.n = int(rsize_f), int(n_f)
        if self.n < 1 or self.rsize < 2 + self.components or (self.rsize - 2) % self.components:
            raise DafError(f"segment {seg.name!r}: record size {self.rsize} / count {self.n} invalid")
        if self.rsize * self.n + 4 != length:
            raise DafError(f"segment {seg.name!r}: {self.n} records of {self.rsize} words + 4 != {length} words")
        self.init, self.intlen = init, intlen
        self.ncoef = (self.rsize - 2) // self.components
        first = seg.start_word - 1
        self.records = words[first: first + self.rsize * self.n].reshape(self.n, self.rsize)
        mids, radii = np.asarray(self.records[:, 0]), np.asarray(self.records[:, 1])
        if not (np.all(np.isfinite(self.records)) and np.all(radii > 0.0)):
            raise DafError(f"segment {seg.name!r}: non-finite coefficients or non-positive radius")
        # the records must tile [INIT, INIT + N*INTLEN] and that span must hold the summary's time range
        expect_mid = init + intlen * (np.arange(self.n) + 0.5)
        tol = 1e-9 * max(1.0, abs(init) + intlen * self.n)
        if np.max(np.abs(mids - expect_mid)) > tol or np.max(np.abs(radii - intlen / 2.0)) > tol:
            raise DafError(f"segment {seg.name!r}: records do not tile the segment interval")
        if seg.start_et < init - tol or seg.end_et > init + intlen * self.n + tol:
            raise DafError(f"segment {seg.name!r}: summary times exceed the record coverage")

    def covers(self, et: float) -> bool:
        return self.seg.start_et <= et <= self.seg.end_et

    def evaluate(self, et: float) -> tuple[np.ndarray, np.ndarray]:
        """(value[3], rate[3] per second). Type 3 returns its own velocity coefficients."""
        if not (math.isfinite(et) and self.covers(et)):
            raise DafError(f"ET {et} outside segment {self.seg.name!r}")
        idx = min(max(int((et - self.init) // self.intlen), 0), self.n - 1)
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
        rate = coefs[3:] @ t if self.components == 6 else (coefs[:3] @ dt) / radius
        return val, rate


class DafFile:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        try:
            size = self.path.stat().st_size
        except OSError as e:
            raise DafError(f"{self.path.name}: cannot read ({e})") from e
        if size < 2 * RECORD_BYTES or size % 8:
            raise DafError(f"{self.path.name}: size {size} is not a DAF file")
        raw = np.memmap(self.path, dtype=np.uint8, mode="r")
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
        self.words = np.memmap(self.path, dtype="<f8", mode="r")
        self.n_records = size // RECORD_BYTES
        self._raw = raw
        self.segments = self._summaries(fward)
        if not self.segments:
            raise DafError(f"{self.path.name}: no segments")

    def _summaries(self, record: int) -> list[Segment]:
        ss = self.nd + (self.ni + 1) // 2  # summary size in words
        max_sum = (WORDS_PER_RECORD - 3) // ss
        n_words = self.words.size
        seen: set[int] = set()
        out: list[Segment] = []
        while record > 0:
            if record in seen:
                raise DafError(f"{self.path.name}: summary record loop at {record}")
            if record < 2 or record + 1 > self.n_records:  # summary record and its name record must exist
                raise DafError(f"{self.path.name}: summary record {record} outside the file")
            seen.add(record)
            base = (record - 1) * WORDS_PER_RECORD
            ctrl = np.asarray(self.words[base: base + 3], dtype=np.float64)
            if not np.all(np.isfinite(ctrl)) or np.any(ctrl != np.floor(ctrl)):
                raise DafError(f"{self.path.name}: bad control words in record {record}")
            nxt, nsum = int(ctrl[0]), int(ctrl[2])
            if not 0 <= nsum <= max_sum or nxt < 0:
                raise DafError(f"{self.path.name}: record {record} claims {nsum} summaries / next {nxt}")
            name_base = record * RECORD_BYTES
            for i in range(nsum):
                sw = base + 3 + i * ss
                dc = np.asarray(self.words[sw: sw + self.nd], dtype=np.float64)
                ic = np.frombuffer(np.asarray(self.words[sw + self.nd: sw + ss]).tobytes(), dtype="<i4")[: self.ni]
                name = bytes(self._raw[name_base + i * ss * 8: name_base + (i + 1) * ss * 8]).decode("ascii", "replace").strip()
                if self.kind == "SPK":
                    target, center, frame, dtype, a0, a1 = (int(v) for v in ic)
                else:  # binary PCK: (frame class id, base frame, type, start, end)
                    target, frame, dtype, a0, a1 = (int(v) for v in ic)
                    center = -1
                if not (np.all(np.isfinite(dc)) and dc[0] <= dc[1]):
                    raise DafError(f"{self.path.name}: segment {name!r} has bad time bounds")
                # data must lie after the file record and must not overlap this summary/name record pair
                overlaps_summary = a0 <= (record + 1) * WORDS_PER_RECORD and a1 >= base + 1
                if not (WORDS_PER_RECORD < a0 <= a1 <= n_words) or overlaps_summary:
                    raise DafError(f"{self.path.name}: segment {name!r} addresses {a0}..{a1} outside the data")
                out.append(Segment(float(dc[0]), float(dc[1]), target, center, frame, dtype, a0, a1, name))
            record = nxt
        return out

    def chebyshev(self, seg: Segment) -> ChebyshevSegment:
        return ChebyshevSegment(self.words, seg)


def _covers(segs: list[ChebyshevSegment], lo: float, hi: float) -> bool:
    """True if the union of segment time ranges covers [lo, hi] without a gap."""
    reach = lo
    for s in sorted(segs, key=lambda c: c.seg.start_et):
        if s.seg.start_et > reach:
            return False
        reach = max(reach, s.seg.end_et)
        if reach >= hi:
            return True
    return reach >= hi


class SpkKernel:
    """Position of ``target`` relative to ``center`` straight from one segment (no chaining here)."""

    def __init__(self, path: str | Path):
        self.daf = DafFile(path)
        if self.daf.kind != "SPK":
            raise DafError(f"{Path(path).name}: not an SPK file ({self.daf.kind})")
        self._by_pair: dict[tuple[int, int], list[ChebyshevSegment]] = {}
        for seg in self.daf.segments:
            if seg.frame != 1:
                raise DafError(f"{seg.name!r}: reference frame {seg.frame} (only J2000/ICRF = 1 supported)")
            self._by_pair.setdefault((seg.target, seg.center), []).append(self.daf.chebyshev(seg))

    def pairs(self) -> list[tuple[int, int]]:
        return sorted(self._by_pair)

    def coverage(self, target: int, center: int) -> tuple[float, float]:
        segs = self._segs(target, center)
        return min(s.seg.start_et for s in segs), max(s.seg.end_et for s in segs)

    def covers(self, target: int, center: int, lo: float, hi: float) -> bool:
        return (target, center) in self._by_pair and _covers(self._by_pair[(target, center)], lo, hi)

    def _segs(self, target: int, center: int) -> list[ChebyshevSegment]:
        try:
            return self._by_pair[(target, center)]
        except KeyError:
            raise DafError(f"no SPK data for {target} wrt {center}") from None

    def state(self, target: int, center: int, et: float) -> tuple[np.ndarray, np.ndarray]:
        for s in reversed(self._segs(target, center)):  # later segments take precedence (SPICE rule)
            if s.covers(et):
                return s.evaluate(et)
        raise DafError(f"no segment for {target} wrt {center} at ET {et}")


class BinaryPck:
    """Euler angles (radians) and their rates for one frame class id (e.g. 31008 = MOON_PA_DE440)."""

    def __init__(self, path: str | Path):
        self.daf = DafFile(path)
        if self.daf.kind != "PCK":
            raise DafError(f"{Path(path).name}: not a binary PCK file ({self.daf.kind})")
        self._by_class: dict[int, list[ChebyshevSegment]] = {}
        for seg in self.daf.segments:
            if seg.frame != 1:
                raise DafError(f"{seg.name!r}: base frame {seg.frame} (only J2000/ICRF = 1 supported)")
            if seg.data_type != 2:
                raise DafError(f"{seg.name!r}: binary PCK type {seg.data_type} (only type 2 supported)")
            self._by_class.setdefault(seg.target, []).append(self.daf.chebyshev(seg))

    def _segs(self, class_id: int) -> list[ChebyshevSegment]:
        try:
            return self._by_class[class_id]
        except KeyError:
            raise DafError(f"no binary PCK data for frame class {class_id}") from None

    def coverage(self, class_id: int) -> tuple[float, float]:
        segs = self._segs(class_id)
        return min(s.seg.start_et for s in segs), max(s.seg.end_et for s in segs)

    def covers(self, class_id: int, lo: float, hi: float) -> bool:
        return class_id in self._by_class and _covers(self._by_class[class_id], lo, hi)

    def angles(self, class_id: int, et: float) -> tuple[np.ndarray, np.ndarray]:
        for s in reversed(self._segs(class_id)):
            if s.covers(et):
                return s.evaluate(et)
        raise DafError(f"no PCK segment for frame class {class_id} at ET {et}")
