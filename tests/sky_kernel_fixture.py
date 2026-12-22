"""SYNTHETIC kernel files for tests. NOT an ephemeris: every body stands still at an invented place.

The four files get the real names in a temp folder together with a temporary manifest (sizes and SHA-256 of these
synthetic files), so ``SkyProvider`` accepts them only while a test points ``MANIFEST_PATH`` at it. Nothing of JPL or
NAIF is in here, and against the real manifest these files are refused (test_sky_kernel_status.py checks that).
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import numpy as np

from game.sky import provider as P
from game.sky.timescale import et_from_tdb_calendar

LO, HI = et_from_tdb_calendar(1800, 1, 1.0), et_from_tdb_calendar(2200, 1, 1.0)
PLACE_KM = {1: 6e7, 2: 1.1e8, 3: 1.5e8, 4: 2.3e8, 5: 7.8e8, 6: 1.4e9, 7: 2.9e9, 8: 4.5e9, 10: 1e5, 199: 0.0, 299: 0.0,
            301: 3.8e5, 399: -4.7e3}


def _daf(kind: bytes, segments, lo: float, hi: float) -> bytes:
    """One summary record, one Chebyshev record per segment. segments: (integers of the summary, x, y, z)."""
    data, summaries = [], []
    word = 3 * 128 + 1
    for ints, xyz in segments:
        coefs = np.zeros((3, 2))
        coefs[:, 0] = xyz
        block = np.concatenate([[(lo + hi) / 2, (hi - lo) / 2], coefs.ravel(), [lo, hi - lo, 8, 1]])
        summaries.append(struct.pack("<dd", lo, hi) + struct.pack(f"<{len(ints) + 2}i", *ints, word, word + block.size - 1)
                         .ljust(24, b"\0"))
        data.append(block)
        word += block.size
    ni = len(segments[0][0]) + 2
    rec1 = bytearray(1024)
    rec1[0:8] = kind
    rec1[8:16] = struct.pack("<ii", 2, ni)
    rec1[16:76] = b"SYNTHETIC TEST DATA - NOT AN EPHEMERIS".ljust(60)
    rec1[76:88] = struct.pack("<iii", 2, 2, word)
    rec1[88:96] = b"LTL-IEEE"
    rec2 = (struct.pack("<ddd", 0.0, 0.0, float(len(segments))) + b"".join(summaries)).ljust(1024, b"\0")
    rec3 = b"".join(b"SYNTHETIC".ljust(40) for _ in segments).ljust(1024)
    payload = np.concatenate(data).astype("<f8").tobytes()
    return bytes(rec1) + rec2 + rec3 + payload + b"\0" * (-len(payload) % 1024)


def spk(lo: float = LO, hi: float = HI) -> bytes:
    return _daf(b"DAF/SPK ", [((t, c, 1, 2), (PLACE_KM[t], 0.0, 0.0)) for t, c in P.REQUIRED_SPK_PAIRS], lo, hi)


def moon_pck(lo: float = LO, hi: float = HI) -> bytes:
    return _daf(b"DAF/PCK ", [((P.MOON_PA_CLASS, 1, 2), (0.1, 0.2, 0.3))], lo, hi)


def text_pck() -> bytes:
    rows = [f"BODY{b.naif_id}_RADII = ( 1000. 1000. 990. )\nBODY{b.naif_id}_POLE_RA = ( 0. 0. )\n"
            f"BODY{b.naif_id}_POLE_DEC = ( 90. 0. )\nBODY{b.naif_id}_PM = ( 0. 10. )\n" for b in P.BODIES.values()]
    return ("KPL/PCK\nSYNTHETIC TEST DATA\n\\begindata\n" + "".join(rows) + "\\begintext\n").encode()


FK = (b"KPL/FK\nSYNTHETIC TEST DATA\n\\begindata\nTKFRAME_31009_UNITS = 'ARCSECONDS'\n"
      b"TKFRAME_31009_RELATIVE = 'MOON_PA_DE440'\nTKFRAME_31009_AXES = ( 3 2 1 )\n"
      b"TKFRAME_31009_ANGLES = ( 1. 2. 3. )\n\\begintext\n")


def write(folder: Path, monkeypatch, **replace: bytes) -> Path:
    """The four files in ``folder/kernels``; ``replace`` = spk/moon/pck/fk bytes. MANIFEST_PATH then lists exactly
    these files, so only their content is under test. Damage them afterwards to test sizes and hashes."""
    d = folder / "kernels"
    d.mkdir()
    files = {"de440.bsp": replace.get("spk", spk()), "pck00011.tpc": replace.get("pck", text_pck()),
             "moon_pa_de440_200625.bpc": replace.get("moon", moon_pck()),
             "moon_de440_250416.tf": replace.get("fk", FK)}
    for name, data in files.items():
        (d / name).write_bytes(data)
    man = folder / "synthetic_manifest.json"
    man.write_text(json.dumps({"files": [{"file": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                                         for n, b in files.items()]}), encoding="utf-8")
    monkeypatch.setattr(P, "MANIFEST_PATH", man)
    return d
