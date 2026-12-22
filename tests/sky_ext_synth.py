"""Synthetic SPK files for the extended-sky tests (NAIF DAF / SPK Required Reading layouts). Never real kernels."""

from __future__ import annotations

import struct

import numpy as np

PER_RECORD = 25  # summaries of 5 words in one summary record


def cheb_segment(target, center, records, start, step, *, frame=1, data_type=2, bounds=None):
    """``records``: (n, components, ncoef) Chebyshev coefficients; each record covers ``step`` seconds."""
    records = np.asarray(records, dtype=float)
    n = len(records)
    rows = [np.concatenate([[start + (i + 0.5) * step, step / 2], r.ravel()]) for i, r in enumerate(records)]
    data = np.concatenate([*rows, [start, step, rows[0].size, n]])
    return (*(bounds or (start, start + n * step)), target, center, frame, data_type, data)


def line_segment(target, center, et, pos, vel, half=43200.0, **kw):
    """Type 2 segment of one straight-line record: exactly ``pos`` and ``vel`` at ``et``."""
    coefs = np.stack([np.asarray(pos, float), np.asarray(vel, float) * half], axis=1)
    return cheb_segment(target, center, [coefs], et - half, 2 * half, **kw)


def mda_segment(target, center, records, epochs, start, *, dim, frame=1):
    data = np.concatenate([np.ravel(records), epochs, epochs[99::100], [dim, len(epochs)]])
    return (start, epochs[-1], target, center, frame, 21, data)


def random_mda(rng, n, dim, start=0.0, step=8.0e5):
    """Difference records with every order from 1 up to ``dim``: numbers without physical meaning, valid layout."""
    recs, epochs = [], start + step * np.arange(1, n + 1)
    for i in range(n):
        kq = rng.integers(1, dim + 1, 3)
        g = np.cumsum(rng.uniform(0.3, 1.0, dim)) * step
        ref = np.stack([rng.normal(size=3) * 1e8, rng.normal(size=3) * 20], axis=1).ravel()
        dt = rng.normal(size=(3, dim)) * 1e-7 / (1 + np.arange(dim)) ** 2
        recs.append(np.concatenate([[epochs[i] - 0.7 * step], g, ref, dt.ravel(), [kq.max() + 1], kq]))
    return np.array(recs), epochs


def spk_bytes(segments, comment: str = "", words_per_record: int = 128) -> bytes:
    """A little-endian DAF/SPK holding ``segments`` = (start, end, target, center, frame, type, data words)."""
    text = comment.replace("\n", "\0").encode("latin-1") + b"\x04" if comment else b""
    ncom = -(-len(text) // 1000)
    nsum = -(-len(segments) // PER_RECORD)
    first = 2 + ncom
    word = (first + 2 * nsum - 1) * words_per_record + 1
    com = b"".join(text[i * 1000: (i + 1) * 1000].ljust(1024, b"\0") for i in range(ncom))
    head, body = [], []
    for r in range(nsum):
        part = segments[r * PER_RECORD: (r + 1) * PER_RECORD]
        rec = struct.pack("<3d", first + 2 * (r + 1) if r + 1 < nsum else 0, first + 2 * (r - 1) if r else 0, len(part))
        for a, z, target, center, frame, dtype, data in part:
            rec += struct.pack("<2d6i", a, z, target, center, frame, dtype, word, word + len(data) - 1)
            word += len(data)
            body.append(np.asarray(data, dtype="<f8").tobytes())
        head += [rec.ljust(1024, b"\0"), b"SYNTHETIC".ljust(40).ljust(1024)]
    file_record = (b"DAF/SPK " + struct.pack("<2i", 2, 6) + b"SYNTHETIC TEST FILE".ljust(60)
                   + struct.pack("<3i", first, first + 2 * (nsum - 1), word) + b"LTL-IEEE").ljust(1024, b"\0")
    # the FTP check string that SPICE writes; its absence is allowed
    data = b"".join(body)
    return file_record + com + b"".join(head) + data.ljust(-(-len(data) // 1024) * 1024, b"\0")


def horizons_comment(number: int, solution: str, name: str = "Synthetic") -> str:
    return (f"SPK file contents:\n\nOBJECT #01\n==========\nTarget body     : {number} {name} (0000 XX)"
            f"             {{source: Horizons_SPK:{solution}}}\nTarget SPK ID   : {20_000_000 + number}\n")
