"""ETS-POL-2.1A-STATIC-START: read / compile / store boundary of the static politics data (A group r6 only).

Minimal self smoke for the implementation; the independent review and benchmarks are separate (Codex).
Expected counts are the design 8.3.42 text: 1,656 cells, NO_STANCE 579, valid 1,077 of which 190 are a valid 0.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: core before politics)
from game.politics import static_bundle
from game.politics.ideology_compiler import dplus_matrix
from game.politics.ideology_registry import DPLUS_DIR, ideology_registry
from game.politics.static_bundle import (
    APPROVED_R6_FILE_SHA256,
    StaticBundleError,
    build_static_bundle,
    compare_with_live,
    decode_bundle,
    encode_bundle,
    read_static_bundle,
    verify_r6_sources,
    write_static_bundle,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def content() -> dict:
    return build_static_bundle()


@pytest.fixture()
def r6_copy(tmp_path: Path) -> Path:
    d = tmp_path / "r6"
    shutil.copytree(DPLUS_DIR, d)
    return d


def _reseal(c: dict) -> bytes:
    """A forged bundle with a correct content hash (tests the invariant checks behind the hash check)."""
    return encode_bundle(c)


# --- read ------------------------------------------------------------------------------------------------------

def test_vendored_sources_match_the_pinned_r6_hashes():
    assert sorted(verify_r6_sources()) == sorted(APPROVED_R6_FILE_SHA256)


def test_changed_extra_or_missing_source_file_is_refused(r6_copy: Path):
    p = r6_copy / "alaw_dplus_source.json"
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(StaticBundleError, match="해시 불일치"):
        verify_r6_sources(r6_copy)
    shutil.copy2(DPLUS_DIR / "alaw_dplus_source.json", p)
    (r6_copy / "extra.json").write_text("{}", encoding="utf-8")
    with pytest.raises(StaticBundleError, match="없는 파일"):
        verify_r6_sources(r6_copy)
    (r6_copy / "extra.json").unlink()
    (r6_copy / "ranking_constraints.json").unlink()
    with pytest.raises(StaticBundleError, match="파일 없음"):
        verify_r6_sources(r6_copy)


def test_sums_list_that_differs_from_the_pinned_hashes_is_refused(r6_copy: Path):
    s = r6_copy / "SHA256SUMS.txt"
    s.write_bytes(s.read_bytes().replace(b"6b88924b", b"00000000", 1))
    with pytest.raises(StaticBundleError, match="목록"):
        verify_r6_sources(r6_copy)


# --- compile ---------------------------------------------------------------------------------------------------

def test_bundle_arrays_equal_the_existing_registry_and_compiler(content: dict):
    b = decode_bundle(encode_bundle(content))
    reg, m = ideology_registry(), dplus_matrix()
    for x, y in ((b.vectors_x2, reg.vectors_x2), (b.vector_valid, reg.vector_valid), (b.ig_affinity, reg.ig_affinity),
                 (b.prof_affinity, reg.prof_affinity), (b.dplus_score, m.score), (b.dplus_tier, m.tier),
                 (b.dplus_valid, m.valid)):
        assert x.dtype == y.dtype and x.shape == y.shape and np.array_equal(x, y)
    assert b.ideology_ids == m.ideology_ids and b.law_ids == m.law_ids and b.law_category == m.law_category


def test_explicit_zero_and_no_stance_stay_apart(content: dict):
    b = decode_bundle(encode_bundle(content))
    assert b.dplus_valid.size == 1656
    assert int((~b.dplus_valid).sum()) == 579
    assert int(b.dplus_valid.sum()) == 1077
    assert int((b.dplus_valid & (b.dplus_score == 0)).sum()) == 190
    # axis null and axis explicit 0 have the same code 0 and differ only by the mask, both kinds are present
    zero_code = b.vectors_x2 == 0
    assert (zero_code & ~b.vector_valid).any() and (zero_code & b.vector_valid).any()
    reg = ideology_registry()
    for r, i in enumerate(reg.ideologies):
        for a, v in enumerate(i.vector):
            assert bool(b.vector_valid[r, a]) == (v is not None)


# --- store -----------------------------------------------------------------------------------------------------

def test_write_read_round_trip_is_byte_stable(tmp_path: Path, content: dict):
    p1, p2 = tmp_path / "a.etspol", tmp_path / "b.etspol"
    sha1 = write_static_bundle(p1, content)
    sha2 = write_static_bundle(p2)
    assert sha1 == sha2 and p1.read_bytes() == p2.read_bytes()
    b = read_static_bundle(p1)
    assert b.content_sha256 == sha1
    assert compare_with_live(b) == []
    assert not b.dplus_score.flags.writeable
    assert [x.name for x in tmp_path.iterdir() if x.suffix == ".tmp"] == []


def test_corrupt_or_tampered_bytes_are_refused(tmp_path: Path, content: dict):
    data = encode_bundle(content)
    with pytest.raises(StaticBundleError, match="손상"):
        decode_bundle(data[:-7])
    outer = msgpack.unpackb(zstd.ZstdDecompressor().decompress(data), raw=False)
    body = bytearray(outer["content"])
    body[-3] ^= 0x01
    outer["content"] = bytes(body)
    forged = zstd.ZstdCompressor().compress(msgpack.packb(outer, use_bin_type=True))
    with pytest.raises(StaticBundleError, match="SHA-256"):
        decode_bundle(forged)


def _mutated(content: dict, name: str, fn) -> dict:
    c = msgpack.unpackb(msgpack.packb(content, use_bin_type=True), raw=False)
    rec = c["arrays"][name]
    a = np.frombuffer(rec["data"], dtype=np.dtype(rec["dtype"])).reshape(rec["shape"]).copy()
    fn(a)
    rec["data"] = a.tobytes()
    return c


def test_no_stance_with_a_score_is_refused_even_with_a_valid_hash(content: dict):
    m = dplus_matrix()
    r, l = map(int, np.argwhere(~m.valid)[0])

    def put(a):
        a[r, l] = 0.5
    with pytest.raises(StaticBundleError, match="NO_STANCE"):
        decode_bundle(_reseal(_mutated(content, "dplus_score", put)))


def test_valid_zero_turned_into_no_stance_is_a_reported_difference(content: dict):
    m = dplus_matrix()
    r, l = map(int, np.argwhere(m.valid & (m.score == 0))[0])
    c = _mutated(content, "dplus_valid", lambda a: a.__setitem__((r, l), False))
    c = _mutated(c, "dplus_tier", lambda a: a.__setitem__((r, l), 0))
    b = decode_bundle(_reseal(c))  # internally consistent, but not the approved data
    assert compare_with_live(b) == ["배열 dplus_tier 다름", "배열 dplus_valid 다름"]


def test_axis_null_with_a_code_is_refused(content: dict):
    reg = ideology_registry()
    r, a = map(int, np.argwhere(~reg.vector_valid)[0])
    with pytest.raises(StaticBundleError, match="축"):
        decode_bundle(_reseal(_mutated(content, "vectors_x2", lambda x: x.__setitem__((r, a), 2))))


@pytest.mark.parametrize("key,value,msg", [
    ("politics_model_version", 2, "정치 모델"),
    ("bundle_format", 2, "묶음 형식"),
    ("approved_release", {"zip_sha256": "0" * 64, "files": dict(APPROVED_R6_FILE_SHA256)}, "승인 r6"),
])
def test_other_versions_or_releases_are_refused(content: dict, key, value, msg):
    c = dict(content)
    c[key] = value
    with pytest.raises(StaticBundleError, match=msg):
        decode_bundle(_reseal(c))


def test_failed_write_leaves_the_target_untouched(tmp_path: Path, content: dict):
    p = tmp_path / "keep.etspol"
    p.write_bytes(b"old")
    bad = dict(content)
    bad["politics_model_version"] = 99
    with pytest.raises(StaticBundleError):
        write_static_bundle(p, bad)
    assert p.read_bytes() == b"old"
    assert [x.name for x in tmp_path.iterdir()] == ["keep.etspol"]


def test_not_wired_into_engine_saves_or_state_hash():
    for f in ("game/core/engine.py", "game/core/persistence.py", "game/core/state.py", "game/core/snapshot.py",
              *(p.relative_to(ROOT) for p in (ROOT / "game" / "content").rglob("*.py"))):
        assert "static_bundle" not in (ROOT / f).read_text(encoding="utf-8"), f


def test_tool_write_and_check(tmp_path: Path, capsys):
    from tools.politics_static_bundle import main
    p = tmp_path / "x.etspol"
    assert main(["--verify-sources"]) == 0
    assert main(["--write", str(p)]) == 0
    assert main(["--check", str(p)]) == 0
    out = capsys.readouterr().out
    assert "valid_zero=190 no_stance=579" in out and "OK same as a fresh compile" in out


@pytest.mark.parametrize("name", ["notes.txt", "saves/output.etspol", "occupied.etspol"])
def test_write_protects_non_targets(tmp_path, name):
    from tools.politics_static_bundle import main

    p = tmp_path / name
    if p.suffix != ".etspol" or "saves" in p.parts:
        with pytest.raises(StaticBundleError, match="saves"):
            write_static_bundle(p)
        assert main(["--write", str(p)]) == 1
        assert not p.exists()
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(b"ordinary document")
    with pytest.raises(StaticBundleError):
        write_static_bundle(p)
    assert main(["--write", str(p)]) == 1
    assert p.read_bytes() == b"ordinary document"
    assert not list(p.parent.glob("*.tmp"))


def test_write_reuses_identical_bundle_without_replacing_it(tmp_path):
    from tools.politics_static_bundle import main

    p = tmp_path / "offline" / "r6.etspol"
    digest = write_static_bundle(p)
    before = p.stat()
    assert main(["--write", str(p)]) == 0
    assert write_static_bundle(p) == digest == read_static_bundle(p).content_sha256
    assert p.stat().st_ino == before.st_ino and p.stat().st_mtime_ns == before.st_mtime_ns
    assert list(p.parent.iterdir()) == [p]


def test_write_validates_temp_readback_before_publication(tmp_path, monkeypatch):
    p = tmp_path / "r6.etspol"
    read_bytes = Path.read_bytes
    seen = []

    def observe(path):
        data = read_bytes(path)
        if path.parent == tmp_path and path.suffix == ".tmp":
            seen.append(data)
        return data

    def validation_failure(data):
        assert not p.exists() and len(seen) == 1 and data is seen[0]
        raise StaticBundleError("readback validation failed")

    monkeypatch.setattr(Path, "read_bytes", observe)
    monkeypatch.setattr(static_bundle, "decode_bundle", validation_failure)
    with pytest.raises(StaticBundleError, match="readback validation failed"):
        write_static_bundle(p)
    assert not list(tmp_path.iterdir())


def test_write_io_failure_keeps_existing_bundle(tmp_path, monkeypatch):
    from tools.politics_static_bundle import main

    p = tmp_path / "r6.etspol"
    digest = write_static_bundle(p)
    original = p.read_bytes()

    def sync_failure(fd):
        raise OSError("simulated write failure")

    monkeypatch.setattr(static_bundle.os, "fsync", sync_failure)
    assert main(["--write", str(p)]) == 1
    assert p.read_bytes() == original and read_static_bundle(p).content_sha256 == digest
    assert list(tmp_path.iterdir()) == [p]
