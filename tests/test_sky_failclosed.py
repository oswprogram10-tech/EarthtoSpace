"""ETS-M5D-DATED-SKY-R2 regressions: the dated sky must fail closed.

Review findings at ff10392 reproduced and fixed here:
1. A same-length PCK with Earth's equatorial radius 6378.1366 -> 7378.1366 passed the old default size-only
   check. Now every load checks size AND SHA-256 (there is no cheaper mode).
2. Malformed DAF summaries / segment boundaries leaked IndexError/ValueError/KeyError. Now DafError inside the
   reader and SkyDataUnavailable at the provider.
3. The text-kernel parser read assignment-looking documentation. Now only proper data blocks count, strictly.
4. 2100-02-29 silently became 1 March. Now invalid Gregorian dates raise CalendarError; 2000-02-29 is valid.

These run without the real kernels (synthetic files + a temporary manifest). The real-kernel tamper check is at
the end and skips without EARTHTOSPACE_SKY_KERNEL_DIR.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import shutil
import socket
import struct
from pathlib import Path

import numpy as np
import pytest

from game.sky import provider as P
from game.sky.daf import BinaryPck, DafError, SpkKernel
from game.sky.naif_text import TextKernelError, parse_text_kernel, parse_text_kernel_checked
from game.sky.timescale import (CalendarError, instant_from_tdb_calendar, instant_from_tt_calendar,
                                jd_from_calendar)

KDIR = os.environ.get(P.ENV_KERNEL_DIR)


# ---------------------------------------------------------------------------------------------- synthetic DAF
def _spk_bytes(coefs: np.ndarray, mid: float, radius: float, *, nd_ni=(2, 6), fward=2, nsum=1.0, nxt=0.0,
               addr=None, trailer=None, kind=b"DAF/SPK ", ids=(499, 4, 1, 2)) -> bytes:
    """One-record SPK type 2 file (NAIF DAF Required Reading layout); keyword arguments corrupt one field."""
    ncoef = coefs.shape[1]
    rsize = 2 + 3 * ncoef
    tr = trailer if trailer is not None else [mid - radius, 2 * radius, rsize, 1]
    data = np.concatenate([[mid, radius], coefs.ravel(), tr])
    start_word = 3 * 128 + 1
    end_word = start_word + data.size - 1
    a0, a1 = addr if addr is not None else (start_word, end_word)
    rec1 = bytearray(1024)
    rec1[0:8] = kind
    rec1[8:16] = struct.pack("<ii", *nd_ni)
    rec1[16:76] = b"synthetic".ljust(60)
    rec1[76:88] = struct.pack("<iii", fward, fward, end_word + 1)
    rec1[88:96] = b"LTL-IEEE"
    rec2 = bytearray(1024)
    rec2[0:24] = struct.pack("<ddd", nxt, 0.0, nsum)
    rec2[24:40] = struct.pack("<dd", mid - radius, mid + radius)
    rec2[40:64] = struct.pack("<6i", *ids, a0, a1)
    rec3 = bytearray(b" " * 1024)
    rec3[0:40] = b"SYNTHETIC SEGMENT".ljust(40)
    payload = data.astype("<f8").tobytes()
    payload += b"\0" * (-len(payload) % 1024)
    return bytes(rec1 + rec2 + rec3) + payload


COEFS = np.random.default_rng(7).normal(size=(3, 9)) * 1000.0
MID, RAD = 1.0e8, 4.0e5


def _good(tmp_path: Path, name: str = "good.bsp") -> Path:
    """A well-formed file. Give every file that is opened its own name: a kernel keeps its file memory-mapped, and
    Windows refuses to rewrite a mapped file (OSError 22)."""
    f = tmp_path / name
    f.write_bytes(_spk_bytes(COEFS, MID, RAD))
    return f


def test_synthetic_spk_reads(tmp_path):
    k = SpkKernel(_good(tmp_path))
    p, _ = k.state(499, 4, MID)
    assert np.allclose(p, np.polynomial.chebyshev.chebval(0.0, COEFS.T))


BAD_DAF = {
    "address zero": dict(addr=(0, 420)),
    "address past end of file": dict(addr=(385, 10_000_000)),
    "end before start": dict(addr=(420, 385)),
    "address inside file record": dict(addr=(5, 60)),
    "address overlaps summary record": dict(addr=(130, 420)),
    "too many summaries": dict(nsum=200.0),
    "negative summary count": dict(nsum=-1.0),
    "fractional summary count": dict(nsum=1.5),
    "first summary record past end": dict(fward=999),
    "first summary record is the file record": dict(fward=1),
    "summary record loop": dict(nxt=2.0),
    "next record past end": dict(nxt=77.0),
    "wrong ND/NI": dict(nd_ni=(3, 6)),
    "negative ND": dict(nd_ni=(-2, 6)),
    "trailer record size": dict(trailer=[MID - RAD, 2 * RAD, 30, 1]),
    "trailer record count": dict(trailer=[MID - RAD, 2 * RAD, 29, 2]),
    "trailer zero interval": dict(trailer=[MID - RAD, 0.0, 29, 1]),
    "trailer NaN": dict(trailer=[float("nan"), 2 * RAD, 29, 1]),
    "trailer fractional count": dict(trailer=[MID - RAD, 2 * RAD, 29, 1.5]),
    "records do not tile": dict(trailer=[MID, 2 * RAD, 29, 1]),
    "unsupported data type": dict(ids=(499, 4, 1, 9)),
    "not SPK or PCK": dict(kind=b"DAF/CK  "),
}


@pytest.mark.parametrize("case", sorted(BAD_DAF))
def test_malformed_daf_raises_daferror_only(tmp_path, case):
    f = tmp_path / "bad.bsp"
    f.write_bytes(_spk_bytes(COEFS, MID, RAD, **BAD_DAF[case]))
    with pytest.raises(DafError):
        SpkKernel(f)


def test_nonfinite_coefficient_and_truncation(tmp_path):
    c = COEFS.copy()
    c[1, 3] = np.inf
    f = tmp_path / "inf.bsp"
    f.write_bytes(_spk_bytes(c, MID, RAD))
    with pytest.raises(DafError):
        SpkKernel(f)
    g = tmp_path / "short.bsp"
    g.write_bytes(_good(tmp_path).read_bytes()[:3000])
    with pytest.raises(DafError):
        SpkKernel(g)
    h = tmp_path / "tiny.bsp"
    h.write_bytes(b"DAF/SPK ")
    with pytest.raises(DafError):
        SpkKernel(h)


def test_missing_pair_and_out_of_range_are_daferror(tmp_path):
    k = SpkKernel(_good(tmp_path))
    with pytest.raises(DafError):
        k.state(399, 3, MID)  # pair not in the file: not KeyError
    with pytest.raises(DafError):
        k.coverage(399, 3)
    with pytest.raises(DafError):
        k.state(499, 4, MID + 2 * RAD)
    with pytest.raises(DafError):
        k.state(499, 4, float("nan"))
    with pytest.raises(DafError):
        BinaryPck(_good(tmp_path, "spk_not_pck.bsp"))  # k still maps the first file


def test_random_corruption_never_leaks_other_exceptions(tmp_path):
    """Byte flips anywhere in the structural part: either a clean read or DafError, nothing else."""
    good = bytearray(_good(tmp_path).read_bytes())
    rng = np.random.default_rng(20261221)
    outcomes = {"ok": 0, "DafError": 0}
    for i in range(400):
        f = tmp_path / f"fuzz_{i}.bsp"  # never the file the kernel of the last round still maps
        b = bytearray(good)
        for _ in range(int(rng.integers(1, 4))):
            pos = int(rng.choice([rng.integers(0, 96), rng.integers(1024, 1088), rng.integers(3072, 3072 + 8 * 33)]))
            b[pos] = int(rng.integers(0, 256))
        f.write_bytes(bytes(b))
        assert f.read_bytes() == bytes(b)  # this round reads this round's damage
        try:
            k = SpkKernel(f)
            for (t, c) in k.pairs():
                lo, hi = k.coverage(t, c)
                k.state(t, c, (lo + hi) / 2)
            outcomes["ok"] += 1
        except DafError:
            outcomes["DafError"] += 1
    assert outcomes["DafError"] > 50  # the corruption really hit structure


# ---------------------------------------------------------------------------------------------- provider: hashes
def _fake_kernel_dir(tmp_path: Path, monkeypatch) -> Path:
    """Required file names with synthetic content and a temporary manifest that matches them."""
    d = tmp_path / "kernels"
    d.mkdir()
    (d / "de440.bsp").write_bytes(_spk_bytes(COEFS, MID, RAD))
    (d / "moon_pa_de440_200625.bpc").write_bytes(_spk_bytes(COEFS, MID, RAD))
    (d / "pck00011.tpc").write_text("KPL/PCK\n\\begindata\nBODY399_RADII = ( 6378.1366 6378.1366 6356.7519 )\n"
                                    "\\begintext\n", encoding="latin-1")
    (d / "moon_de440_250416.tf").write_text("KPL/FK\n\\begindata\nX = 1\n\\begintext\n", encoding="latin-1")
    files = [{"file": f.name, "required": True, "bytes": f.stat().st_size,
              "sha256": hashlib.sha256(f.read_bytes()).hexdigest(), "url": "https://example.invalid/"}
             for f in sorted(d.iterdir())]
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"files": files}), encoding="utf-8")
    monkeypatch.setattr(P, "MANIFEST_PATH", man)
    return d


def test_loader_has_no_size_only_mode():
    assert "verify" not in inspect.signature(P.SkyProvider.__init__).parameters


def test_same_length_tampered_pck_is_rejected_by_sha(tmp_path, monkeypatch):
    d = _fake_kernel_dir(tmp_path, monkeypatch)
    pck = d / "pck00011.tpc"
    before = pck.read_bytes()
    after = before.replace(b"6378.1366 6378.1366", b"7378.1366 7378.1366")
    assert len(after) == len(before) and after != before
    pck.write_bytes(after)
    with pytest.raises(P.SkyDataUnavailable, match="SHA-256"):
        P.SkyProvider(d)


def test_untampered_synthetic_dir_gets_past_hashing(tmp_path, monkeypatch):
    """Control for the test above: the same directory without tampering passes the hash check and only fails
    later on its synthetic content - so the tamper test is really testing the hash."""
    d = _fake_kernel_dir(tmp_path, monkeypatch)
    with pytest.raises(P.SkyDataUnavailable) as e:
        P.SkyProvider(d)
    assert "SHA-256" not in str(e.value) and "size" not in str(e.value)
    assert "not a binary PCK" in str(e.value)  # the synthetic Moon file is an SPK: rejected after hashing


@pytest.mark.parametrize("damage", ["size", "missing_entry", "bad_json", "bad_digest"])
def test_manifest_defects_are_unavailable(tmp_path, monkeypatch, damage):
    d = _fake_kernel_dir(tmp_path, monkeypatch)
    man = Path(P.MANIFEST_PATH)
    doc = json.loads(man.read_text(encoding="utf-8"))
    if damage == "size":
        (d / "pck00011.tpc").write_bytes((d / "pck00011.tpc").read_bytes() + b"\n")
    elif damage == "missing_entry":
        doc["files"] = [e for e in doc["files"] if e["file"] != "de440.bsp"]
        man.write_text(json.dumps(doc), encoding="utf-8")
    elif damage == "bad_json":
        man.write_text("{not json", encoding="utf-8")
    else:
        doc["files"][0]["sha256"] = "XYZ"
        man.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(P.SkyDataUnavailable):
        P.SkyProvider(d)


def test_malformed_de440_is_unavailable_not_daferror(tmp_path, monkeypatch):
    d = tmp_path / "kernels"
    _fake_kernel_dir(tmp_path, monkeypatch)
    (d / "de440.bsp").write_bytes(_spk_bytes(COEFS, MID, RAD, addr=(385, 10_000_000)))
    man = Path(P.MANIFEST_PATH)
    doc = json.loads(man.read_text(encoding="utf-8"))
    for e in doc["files"]:
        f = d / e["file"]
        e["bytes"], e["sha256"] = f.stat().st_size, hashlib.sha256(f.read_bytes()).hexdigest()
    man.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(P.SkyDataUnavailable) as e:
        P.SkyProvider(d)
    assert type(e.value) is P.SkyDataUnavailable and "DafError" in str(e.value)


def test_malformed_text_kernel_is_unavailable(tmp_path, monkeypatch):
    d = tmp_path / "kernels"
    _fake_kernel_dir(tmp_path, monkeypatch)
    (d / "de440.bsp").unlink()
    shutil.copy(tmp_path / "kernels" / "moon_pa_de440_200625.bpc", d / "de440.bsp")
    (d / "moon_de440_250416.tf").write_text("KPL/FK\n\\begindata\nX = ( 1 2\n", encoding="latin-1")
    man = Path(P.MANIFEST_PATH)
    doc = json.loads(man.read_text(encoding="utf-8"))
    for e in doc["files"]:
        f = d / e["file"]
        e["bytes"], e["sha256"] = f.stat().st_size, hashlib.sha256(f.read_bytes()).hexdigest()
    man.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(P.SkyDataUnavailable):
        P.SkyProvider(d)


def test_failclosed_paths_never_touch_the_network(tmp_path, monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    d = _fake_kernel_dir(tmp_path, monkeypatch)
    (d / "pck00011.tpc").write_bytes((d / "pck00011.tpc").read_bytes().replace(b"6378", b"7378"))
    with pytest.raises(P.SkyDataUnavailable):
        P.SkyProvider(d)


# ---------------------------------------------------------------------------------------------- text kernels
DOC_WITH_FAKE_MARKERS = r"""KPL/PCK
   This documentation mentions the \begindata token. In order to be recognized, each
   of these tokens must be alone on its line, so the next line is still text:
   BODY399_RADII = ( 7378.1366 7378.1366 7356.7519 )
   J1 = 125.045
   \begindata token here too
   W = 190.147
\begindata
   BODY399_RADII = ( 6378.1366 6378.1366 6356.7519 )
\begintext
   alpha = 0
   \begintext
   BODY399_PM = ( 0 0 0 )
"""


def test_documentation_assignments_are_ignored():
    d = parse_text_kernel(DOC_WITH_FAKE_MARKERS)
    assert d == {"BODY399_RADII": [6378.1366, 6378.1366, 6356.7519]}


@pytest.mark.parametrize("block", [
    "X = abc",  # unquoted string
    "X = ( 1 2",  # unclosed list
    "X 1",  # no operator
    "= 3",  # no name
    "X = ( )",  # empty list
    "X = ( 1 'a' )",  # mixed numbers and strings
    "X = 1 junk",  # trailing token that is not an assignment
    "1X = 2",  # name must start with a letter
    "X = 1\nX += 'a'",  # += changes the type
])
def test_malformed_data_block_raises(block):
    with pytest.raises(TextKernelError):
        parse_text_kernel("KPL/PCK\n\\begindata\n" + block + "\n\\begintext\n")


def test_valid_data_forms():
    d = parse_text_kernel("\\begindata\nA = ( 1.5D3, -2E-1 , .5 )\nB = 'O''BRIEN'\nC = ( 10, @1972-JAN-1 )\n"
                          "A += 4\nL = ( 1\n 2 )\n\\begintext\n")
    assert d == {"A": [1500.0, -0.2, 0.5, 4.0], "B": ["O'BRIEN"], "C": [10.0, "@1972-JAN-1"], "L": [1.0, 2.0]}


def test_id_word_is_required_for_provider_kernels():
    with pytest.raises(TextKernelError):
        parse_text_kernel_checked("\\begindata\nX = 1\n\\begintext\n", "PCK")
    with pytest.raises(TextKernelError):
        parse_text_kernel_checked("KPL/FK\n\\begindata\nX = 1\n", "PCK")
    assert parse_text_kernel_checked("KPL/PCK\n\\begindata\nX = 1\n", "PCK") == {"X": [1.0]}


# ---------------------------------------------------------------------------------------------- calendar
@pytest.mark.parametrize("date", [(2100, 2, 29.0), (1900, 2, 29.0), (2035, 2, 29.0), (2035, 4, 31.0),
                                  (2035, 13, 1.0), (2035, 0, 1.0), (2035, 1, 0.5), (2035, 1, 32.0),
                                  (2035, 1, float("nan")), (2035, 1, float("inf")), (True, 1, 1.0), (2035.0, 1, 1.0)])
def test_invalid_gregorian_dates_are_rejected(date):
    with pytest.raises(CalendarError):
        jd_from_calendar(*date)


def test_2100_02_29_is_not_normalised_to_march():
    with pytest.raises(CalendarError):
        instant_from_tdb_calendar(2100, 2, 29.0)
    with pytest.raises(CalendarError):
        instant_from_tt_calendar(2100, 2, 29.0)
    assert instant_from_tdb_calendar(2100, 3, 1.0).calendar_tdb == (2100, 3, 1.0)


def test_valid_leap_days():
    assert jd_from_calendar(2000, 2, 29.0) == 2451603.5  # 2000 is a leap year (divisible by 400)
    assert instant_from_tdb_calendar(2000, 2, 29.0).calendar_tdb == (2000, 2, 29.0)
    assert instant_from_tdb_calendar(2096, 2, 29.5).calendar_tdb == (2096, 2, 29.5)
    assert jd_from_calendar(2000, 3, 1.0) - jd_from_calendar(2000, 2, 28.0) == 2.0
    assert jd_from_calendar(2100, 3, 1.0) - jd_from_calendar(2100, 2, 28.0) == 1.0


# ---------------------------------------------------------------------------------------------- real kernels
@pytest.mark.skipif(not KDIR or not Path(KDIR, "de440.bsp").is_file(), reason=f"{P.ENV_KERNEL_DIR} not set")
def test_real_pck_same_length_radius_tamper_is_rejected(tmp_path):
    """The exact review reproduction: Earth's equatorial radius 6378.1366 -> 7378.1366 in pck00011.tpc."""
    d = tmp_path / "k"
    d.mkdir()
    for name in P.REQUIRED_FILES:
        src = Path(KDIR, name)
        if name == "pck00011.tpc":
            raw = src.read_bytes()
            assert raw.count(b"6378.1366") >= 1
            (d / name).write_bytes(raw.replace(b"6378.1366", b"7378.1366"))
            assert (d / name).stat().st_size == src.stat().st_size
        else:
            (d / name).symlink_to(src)
    with pytest.raises(P.SkyDataUnavailable, match="pck00011.tpc: SHA-256"):
        P.SkyProvider(d)
    assert P.SkyProvider(KDIR).models["earth"].radii_km[0] == 6378.1366
