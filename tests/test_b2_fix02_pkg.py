"""B2-FIX-02 A-PKG01: the B-group compile preparation (tools/prepare_dplus_b.py) on synthetic ZIPs.

The real approved ZIPs are not in the repository; their hashes are fixed in the tool. These tests use stand-in
ZIPs with the same layout and pass their own hashes, to check the procedure: hash gate, isolated extraction,
manifest copy to ref/r6, isolated compiler run and byte comparison.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from tools.prepare_dplus_b import (
    APPROVED_A_SHA256,
    APPROVED_B_SHA256,
    PrepareError,
    prepare,
    run_compiler,
    sha256,
)

FAKE_COMPILER = '''import hashlib, pathlib, sys
m = pathlib.Path("ref/r6/SHA256SUMS.txt")
if not m.is_file():
    sys.exit("missing ref/r6/SHA256SUMS.txt")
pathlib.Path("out").mkdir(exist_ok=True)
pathlib.Path("out/bmatrix_long.csv").write_bytes(b"a,b\\r\\n" + hashlib.sha256(m.read_bytes()).hexdigest().encode())
print("compiled")
'''


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


@pytest.fixture()
def zips(tmp_path):
    a = _zip(tmp_path / "a.zip", {"r2a_dplus_final_release/SHA256SUMS.txt": b"abc  x.json\n",
                                  "r2a_dplus_final_release/x.json": b"{}"})
    import hashlib
    expected = b"a,b\r\n" + hashlib.sha256(b"abc  x.json\n").hexdigest().encode()
    b = _zip(tmp_path / "b.zip", {"canonical/B/r3/r2b_dplus_final.py": FAKE_COMPILER.encode(),
                                  "canonical/B/approved/bmatrix_long.csv": expected})
    return a, b


def test_approved_hashes_are_the_audited_ones():
    assert APPROVED_A_SHA256.startswith("a8b2ff8975") and APPROVED_B_SHA256.startswith("3da8d19fe1")


def test_prepare_copies_the_a_manifest_and_the_compiler_runs(zips, tmp_path):
    a, b = zips
    info = prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))
    assert info["manifest"] == info["b_root"] / "ref" / "r6" / "SHA256SUMS.txt"
    assert info["manifest"].read_bytes() == b"abc  x.json\n"
    assert run_compiler(info, [("out/bmatrix_long.csv", "approved/bmatrix_long.csv")]) == 0


def test_without_preparation_the_compiler_fails(zips, tmp_path):
    a, b = zips
    info = prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))
    info["manifest"].unlink()
    assert run_compiler(info, []) != 0


def test_unapproved_zip_is_refused(zips, tmp_path):
    a, b = zips
    with pytest.raises(PrepareError, match="SHA-256"):
        prepare(a, b, tmp_path / "scratch")  # the real approved hashes do not match the stand-ins
    assert not (tmp_path / "scratch").exists()


def test_zip_entry_leaving_its_folder_is_refused(tmp_path):
    a = _zip(tmp_path / "a.zip", {"r2a_dplus_final_release/SHA256SUMS.txt": b"x"})
    b = _zip(tmp_path / "b.zip", {"../evil.py": b"x"})
    with pytest.raises(PrepareError, match="leaves its folder"):
        prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))
    assert not (tmp_path / "evil.py").exists()


def test_scratch_inside_the_repository_is_refused(zips):
    a, b = zips
    repo = Path(__file__).resolve().parents[1]
    with pytest.raises(PrepareError, match="outside the repository"):
        prepare(a, b, repo / "build" / "scratch_dplus_b", a_sha=sha256(a), b_sha=sha256(b))
