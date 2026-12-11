"""B2-FIX-02 A-PKG01 / B2-FIX-03 B202-03: the B-group compile preparation (tools/prepare_dplus_b.py).

Stand-in ZIPs with the approved ZIPs' layout (B: r3/r2b_dplus_final.py whose ROOT is its own folder, the A files
in r3/ref/r6 without the manifest) check the procedure: hash gate, isolated extraction, ROOT contract read from
the compiler, manifest copy to ROOT/ref/r6, isolated A and B compiler runs and the comparison with the approved
copies. B202-03: the old stand-in read ref/r6 from its working folder one level above its own folder, like the
old tool, so the tool passed on it and failed on the real compiler; the stand-in now follows the real ROOT
contract.

The real approved ZIPs are not in the repository; set E2S_APPROVED_A_ZIP and E2S_APPROVED_B_ZIP to run
test_real_approved_zips (the B2-FIX-03 run is logged in docs/b2_audit/fix03).
"""

from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path

import pytest

from tools.prepare_dplus_b import (
    APPROVED_A_SHA256,
    APPROVED_AB_CSV_SHA256,
    APPROVED_B_SHA256,
    PrepareError,
    prepare,
    run_compiler,
    run_compilers,
    sha256,
    text_difference,
)

# Same ROOT / R6DIR lines as the approved r3/r2b_dplus_final.py; reads the manifest, writes out_final
FAKE_B = '''import hashlib, os, sys
ROOT = os.path.dirname(os.path.abspath(__file__))
R6DIR = os.path.join(ROOT, "ref", "r6")
OUT = os.path.join(ROOT, "out_final")
m = os.path.join(R6DIR, "SHA256SUMS.txt")
if not os.path.isfile(m):
    sys.exit("missing " + m)
os.makedirs(os.path.join(OUT, "V4R2"), exist_ok=True)
d = hashlib.sha256(open(m, "rb").read()).hexdigest().encode()
open(os.path.join(OUT, "V4R2", "bmatrix_long.csv"), "wb").write(b"a,b\\r\\n" + d)
open(os.path.join(OUT, "validation.log"), "w", encoding="utf-8").write("RESULT\\nENV python " + sys.version.split()[0] + "\\nok\\n")
print("compiled")
'''
FAKE_A = '''import os
os.makedirs("out", exist_ok=True)
open(os.path.join("out", "m.csv"), "wb").write(b"x,y\\r\\n1,2\\r\\n")
'''


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


def _a_files() -> dict[str, bytes]:
    x = b"{}"
    a_py = FAKE_A.encode()
    man = (f"{hashlib.sha256(x).hexdigest()}  x.json\n{hashlib.sha256(a_py).hexdigest()}  r2a_dplus_release.py\n").encode()
    return {"r2a_dplus_final_release/SHA256SUMS.txt": man, "r2a_dplus_final_release/x.json": x,
            "r2a_dplus_final_release/r2a_dplus_release.py": a_py,
            "r2a_dplus_final_release/out/m.csv": b"x,y\r\n1,2\r\n"}


@pytest.fixture()
def zips(tmp_path):
    af = _a_files()
    a = _zip(tmp_path / "a.zip", af)
    expected = b"a,b\r\n" + hashlib.sha256(af["r2a_dplus_final_release/SHA256SUMS.txt"]).hexdigest().encode()
    b = _zip(tmp_path / "b.zip", {"r3/r2b_dplus_final.py": FAKE_B.encode(),
                                  "r3/ref/r6/x.json": b"{}",
                                  "r3/out_final/V4R2/bmatrix_long.csv": expected,
                                  "r3/out_final/validation.log": b"RESULT\nENV python 3.13.5\nok\n"})
    return a, b


def test_approved_hashes_are_the_audited_ones():
    assert APPROVED_A_SHA256.startswith("a8b2ff8975") and APPROVED_B_SHA256.startswith("3da8d19fe1")
    assert APPROVED_AB_CSV_SHA256.startswith("d4aed497e7")


def test_prepare_puts_the_a_manifest_under_the_compiler_root(zips, tmp_path):
    a, b = zips
    info = prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))
    assert info["b_root"] == info["compiler"].parent  # ROOT = the compiler's own folder (r3)
    assert info["manifest"] == info["compiler"].parent / "ref" / "r6" / "SHA256SUMS.txt"
    assert info["manifest"].read_bytes() == _a_files()["r2a_dplus_final_release/SHA256SUMS.txt"]
    assert info["r6_files_checked"] == 1
    assert not (info["b_dir"] / "ref").exists(), "nothing written outside the compiler's ROOT"
    log: list[str] = []
    rc = run_compilers(info, None, log)
    assert any("SAME r2a_dplus_final_release/out/m.csv" in x for x in log), log
    assert any("ENV r3/out_final/validation.log" in x for x in log), log
    assert any("SAME r3/out_final/V4R2/bmatrix_long.csv" in x for x in log), log
    # the stand-in has no approved 2,880-cell file: the A+B hash check must fail
    assert rc == 1 and any("2880" in x and "!= approved" in x for x in log)


def test_without_preparation_the_compiler_fails(zips, tmp_path):
    a, b = zips
    info = prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))
    info["manifest"].unlink()
    assert run_compiler(info, []) != 0


def test_a_compiler_without_the_root_contract_is_refused(tmp_path):
    a = _zip(tmp_path / "a.zip", _a_files())
    b = _zip(tmp_path / "b.zip", {"r3/r2b_dplus_final.py": b"ROOT = '.'\n"})
    with pytest.raises(PrepareError, match="ROOT contract"):
        prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))


def test_r6_copy_that_is_not_the_a_release_is_refused(tmp_path):
    a = _zip(tmp_path / "a.zip", _a_files())
    b = _zip(tmp_path / "b.zip", {"r3/r2b_dplus_final.py": FAKE_B.encode(), "r3/ref/r6/x.json": b"{ }"})
    with pytest.raises(PrepareError, match="ref/r6/x.json"):
        prepare(a, b, tmp_path / "scratch", a_sha=sha256(a), b_sha=sha256(b))


def test_text_reports_may_differ_only_in_line_ends_and_the_env_line():
    assert text_difference(b"a\nb\n", b"a\nb\n") == "SAME"
    assert text_difference(b"a\r\nb\r\n", b"a\nb\n") == "NEWLINE"
    assert text_difference(b"a\r\nENV python 3.12 on Windows\r\n", b"a\nENV python 3.13 on Linux\n") == "ENV"
    assert text_difference(b"a\nENV python 3.12\nc\n", b"a\nENV python 3.13\nd\n") == "DIFF"
    assert text_difference(b"a\nb\n", b"a\nb\nc\n") == "DIFF"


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


@pytest.mark.slow
@pytest.mark.skipif(not (os.environ.get("E2S_APPROVED_A_ZIP") and os.environ.get("E2S_APPROVED_B_ZIP")),
                    reason="set E2S_APPROVED_A_ZIP / E2S_APPROVED_B_ZIP to the approved ZIPs")
def test_real_approved_zips(tmp_path):
    a, b = Path(os.environ["E2S_APPROVED_A_ZIP"]), Path(os.environ["E2S_APPROVED_B_ZIP"])
    info = prepare(a, b, tmp_path / "scratch")  # default path: no --ref-dir
    assert info["manifest"] == info["compiler"].parent / "ref" / "r6" / "SHA256SUMS.txt"
    log: list[str] = []
    assert run_compilers(info, None, log) == 0, "\n".join(log[-30:])
    assert any(APPROVED_AB_CSV_SHA256 in x and "== approved" in x for x in log)
    assert sha256(a) == APPROVED_A_SHA256 and sha256(b) == APPROVED_B_SHA256
