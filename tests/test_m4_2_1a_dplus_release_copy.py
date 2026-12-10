"""M4-2.1A: the vendored copy of the approved R2A D+ release (design 8.3.42) is byte-identical to the release.

The release zip (SHA-256 a8b2ff897525f5481004d83d43234c16f752decefd994775d2ce988fe35e7b6c) lists one SHA-256 per
file in its SHA256SUMS.txt. The hashes below are copied from that list; data/politics/r2a_dplus/SHA256SUMS.txt
must carry the same values, and every copied file must still hash to them.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DPLUS = ROOT / "data" / "politics" / "r2a_dplus"
TEST_DATA = ROOT / "tests" / "data" / "m4_2_1a"

# From the approved release's SHA256SUMS.txt (path in the release in the comment).
RELEASE_SHA256 = {
    "alaw_dplus_source.json": "6b88924b2ac26dc05878a3bd8314815a314fbeb0df292aa62b404a8c6e1f0ddb",
    "vector_fallback_exceptions.json": "0a59e325b5bd09a2ccf0a3918c0b10b12d4535781c74d4b93c70c76a3680b240",
    "ranking_constraints.json": "0e428feebe5622c4e7e2f411d57fd1c9d6f07398f7de3d6735a3400570613efe",
    "release_changes.json": "c9f997b9a54a8e4fca79bd62174ca66bb683493d1806900f926ae2a687819483",
    "alaw_dplus_matrix_long.csv": "c7e4d95a1f828d01f8a611c5bd36c342ad9cca6d2035848561e84bb9a2fd9afd",  # out/
}
R5_SHA256 = "7ce5bfb2df4a0421713780ce37a5e97e26a8dae23cfa0a66ef341a75411ebe53"  # prev/r5_release_matrix.csv


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sha256sums_file_lists_the_release_hashes():
    listed = {}
    for line in (DPLUS / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        digest, name = line.split("  ", 1)
        listed[name] = digest
    assert listed == RELEASE_SHA256


def test_every_copy_matches_its_release_hash():
    for name, digest in RELEASE_SHA256.items():
        assert _sha(DPLUS / name) == digest, name


def test_r5_baseline_test_data_matches_release_hash():
    assert _sha(TEST_DATA / "r5_release_matrix.csv") == R5_SHA256


def test_no_design_documents_or_extra_files_in_the_copy():
    assert sorted(p.name for p in DPLUS.iterdir()) == sorted([*RELEASE_SHA256, "SHA256SUMS.txt"])
