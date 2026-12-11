"""B2-DET-04 (B2-U16..U18): file identity, ownership and publication of a converted save (B2-AUDIT-07 D01..D04).

Ownership = the open handle the operating system gave this conversion when it CREATED the temporary file
(Windows CREATE_NEW + DELETE_ON_CLOSE, share READ only; Linux O_TMPFILE, no name). Every test checks the
SHA-256 / existence of the source, of any foreign file and of the destination after the run.
Platform-specific tests are skipped elsewhere (they are listed as NOT RUN for the platform in the report).
"""

from __future__ import annotations

import errno
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from game.core import numeric_contract_migration as mig
from game.core.engine import SimulationCore
from game.core.numeric_contract import NUMERIC_CONTRACT_DET_B_COS
from game.core.numeric_contract_migration import (
    STATUS_PUBLISHED,
    STATUS_PUBLISHED_WITH_WARNINGS,
    ConversionError,
    PublicationUncertainError,
    convert_save_numeric_contract,
    stale_conversion_temps,
)
from game.core.persistence import load_simulation, load_simulation_bytes, save_simulation

ROOT = Path(__file__).resolve().parents[1]
M1 = str(ROOT / "data" / "m1_scenario.json")
B = "DETERMINISTIC_B_COS"
UTC = "2026-12-12T00:00:00+00:00"
WIN = sys.platform == "win32"
LINUX = sys.platform.startswith("linux")
FOREIGN = b"belongs to another writer"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "absent"


@pytest.fixture(scope="module")
def a0_bytes(tmp_path_factory):
    core = SimulationCore.load_scenario(M1, seed=42)
    return save_simulation(core, tmp_path_factory.mktemp("a0") / "a0.sav").read_bytes()


@pytest.fixture
def src(tmp_path, a0_bytes):
    p = tmp_path / "a0.sav"
    p.write_bytes(a0_bytes)
    return p


def _entries(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir())


def _temps(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir() if mig.TEMP_TAG in p.name)


def _published_ok(rec: dict, dst: Path) -> None:
    assert rec["published"] is True and rec["target_sha256"] == _sha(dst)
    assert load_simulation(dst).state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS


def test_load_simulation_bytes_is_load_simulation(src):
    a = load_simulation(src).state.compute_state_hash()
    b = load_simulation_bytes(src.read_bytes()).state.compute_state_hash()
    assert a == b


# --- normal path ------------------------------------------------------------------------------------------------------

def test_normal_conversion_publishes_the_validated_bytes(src, tmp_path):
    sha = _sha(src)
    dst = tmp_path / "out.sav"
    rec = convert_save_numeric_contract(src, dst, B, utc=UTC)
    assert rec["status"] == STATUS_PUBLISHED and rec["post_publication_problems"] == []
    _published_ok(rec, dst)
    assert _sha(src) == sha == rec["source_sha256"] == rec["source_sha256_after"]
    assert _temps(tmp_path) == [] and _entries(tmp_path) == ["a0.sav", "out.sav"]
    with pytest.raises(ConversionError) as ei:  # same destination again: refused, kept
        convert_save_numeric_contract(src, dst, B, utc=UTC)
    assert ei.value.published is False and rec["target_sha256"] == _sha(dst)


def test_owned_temp_has_no_name_on_linux_and_a_locked_name_on_windows(tmp_path):
    t = mig._open_owned_temp(tmp_path / "x.sav")
    try:
        if LINUX:
            assert t.name is None and _entries(tmp_path) == []
        else:
            assert t.name and t.name.endswith(".tmp") and _temps(tmp_path) == [t.name]
            p = tmp_path / t.name
            for attempt in (lambda: os.unlink(p), lambda: os.rename(p, tmp_path / "m"), lambda: open(p, "r+b")):
                with pytest.raises(PermissionError):
                    attempt()
    finally:
        t.discard()
    assert _temps(tmp_path) == []


# --- D01: entries this conversion did not create ----------------------------------------------------------------------

@pytest.mark.skipif(LINUX, reason="Linux uses no temporary name (O_TMPFILE)")
@pytest.mark.parametrize("kind", ["regular", "hardlink", "other_pid"])
def test_existing_entry_at_temp_name_is_never_touched(src, tmp_path, monkeypatch, kind):
    dst = tmp_path / "out.sav"
    keep = tmp_path / "keep"
    keep.write_bytes(FOREIGN)
    tmp = mig.temp_name_for(dst, pid=(os.getppid() if kind == "other_pid" else os.getpid()), token="1234567890abcdef")
    if kind == "hardlink":
        os.link(keep, tmp)
    else:
        tmp.write_bytes(FOREIGN)
    monkeypatch.setattr(mig, "temp_name_for", lambda *a, **k: tmp)
    with pytest.raises(ConversionError, match="임시 파일"):
        convert_save_numeric_contract(src, dst, B, utc=UTC)
    assert tmp.read_bytes() == FOREIGN and keep.read_bytes() == FOREIGN and not dst.exists()
    monkeypatch.undo()
    real = mig.temp_name_for
    seq = [tmp]  # the first name collides, the next random one is free: conversion succeeds, the entry is kept
    monkeypatch.setattr(mig, "temp_name_for", lambda d, pid=None, token=None: seq.pop() if seq else real(d))
    rec = convert_save_numeric_contract(src, dst, B, utc=UTC)
    _published_ok(rec, dst)
    assert tmp.read_bytes() == FOREIGN and keep.read_bytes() == FOREIGN


@pytest.mark.skipif(LINUX, reason="Linux uses no temporary name (O_TMPFILE)")
def test_existing_symlink_at_temp_name_is_never_touched(src, tmp_path, monkeypatch):
    dst = tmp_path / "out.sav"
    keep = tmp_path / "keep"
    keep.write_bytes(FOREIGN)
    tmp = mig.temp_name_for(dst, token="1234567890abcdef")
    try:
        tmp.symlink_to(keep)
    except OSError:
        pytest.skip("symbolic links cannot be created here (Windows without the privilege)")
    monkeypatch.setattr(mig, "temp_name_for", lambda *a, **k: tmp)
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, dst, B, utc=UTC)
    assert tmp.is_symlink() and keep.read_bytes() == FOREIGN and not dst.exists()


def test_creation_failure_creates_and_removes_nothing(src, tmp_path, monkeypatch):
    before = _entries(tmp_path)
    monkeypatch.setattr(mig, "_open_owned_temp", lambda d: (_ for _ in ()).throw(OSError(errno.EACCES, "denied")))
    with pytest.raises(ConversionError, match="임시 파일을 만들 수 없습니다") as ei:
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert ei.value.published is False and isinstance(ei.value.__cause__, OSError)
    assert _entries(tmp_path) == before


def test_partial_write_failure(src, tmp_path, monkeypatch):
    sha = _sha(src)
    real_write = os.write
    calls = []

    def write(fd, b):
        calls.append(len(b))
        if len(calls) == 1:
            return real_write(fd, bytes(b[: len(b) // 2]))  # half written, then the disk "fills up"
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(mig.os, "write", write)
    with pytest.raises(ConversionError, match="쓸 수 없습니다"):
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    monkeypatch.undo()
    assert not (tmp_path / "out.sav").exists() and _temps(tmp_path) == [] and _sha(src) == sha


# --- D02: what is validated is what is published ----------------------------------------------------------------------

@pytest.mark.parametrize("when", ["after_create", "before_publish"])
@pytest.mark.parametrize("how", ["replace", "overwrite_same_size"])
def test_temp_cannot_be_replaced_or_changed(src, tmp_path, monkeypatch, when, how):
    dst = tmp_path / "out.sav"
    outcomes = []

    def attack(t):
        if t.name is None:
            outcomes.append("no name")
            return
        p = dst.with_name(t.name)
        try:
            if how == "replace":
                p.rename(tmp_path / "displaced")
                p.write_bytes(FOREIGN)
            else:
                with open(p, "r+b") as f:
                    n = f.seek(0, 2)
                    f.seek(0)
                    f.write(b"\0" * n)
            outcomes.append("done")
        except OSError:
            outcomes.append("refused")

    real_open, real_pub = mig._open_owned_temp, mig._publish_no_clobber

    def opener(d):
        t = real_open(d)
        if when == "after_create":
            attack(t)
        return t

    def pub(t, d):
        if when == "before_publish":
            attack(t)
        return real_pub(t, d)

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    monkeypatch.setattr(mig, "_publish_no_clobber", pub)
    rec = convert_save_numeric_contract(src, dst, B, utc=UTC)
    assert outcomes == (["no name"] if LINUX else ["refused"])
    _published_ok(rec, dst)
    assert not (tmp_path / "displaced").exists() and _temps(tmp_path) == []


def test_read_back_mismatch_publishes_nothing(src, tmp_path, monkeypatch):
    real_open = mig._open_owned_temp

    def opener(d):
        t = real_open(d)
        real_read = t.read_all
        t.read_all = lambda: real_read()[:-1] + b"\0"
        return t

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    with pytest.raises(ConversionError, match="다릅니다"):
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert not (tmp_path / "out.sav").exists() and _temps(tmp_path) == []


def test_validation_of_the_held_bytes_failing_publishes_nothing(src, tmp_path, monkeypatch):
    calls = []
    real = mig.load_simulation_bytes

    def lsb(b):
        calls.append(1)
        if len(calls) == 2:  # the re-validation of the written file
            raise mig.SaveLoadError("주입된 검증 실패")
        return real(b)

    monkeypatch.setattr(mig, "load_simulation_bytes", lsb)
    with pytest.raises(ConversionError, match="변환 저장 검증 실패"):
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert not (tmp_path / "out.sav").exists() and _temps(tmp_path) == []


@pytest.mark.parametrize("what", ["file", "directory"])
def test_destination_created_late_is_kept(src, tmp_path, monkeypatch, what):
    dst = tmp_path / "out.sav"
    real_pub = mig._publish_no_clobber

    def pub(t, d):
        if what == "file":
            d.write_bytes(FOREIGN)
        else:
            d.mkdir()
        return real_pub(t, d)

    monkeypatch.setattr(mig, "_publish_no_clobber", pub)
    with pytest.raises(ConversionError, match="이미 무언가") as ei:
        convert_save_numeric_contract(src, dst, B, utc=UTC)
    assert ei.value.published is False
    assert (dst.read_bytes() == FOREIGN) if what == "file" else dst.is_dir()
    assert _temps(tmp_path) == []


def test_source_changed_after_reading_converts_the_bytes_read(src, tmp_path, monkeypatch, a0_bytes):
    other = SimulationCore.load_scenario(M1, seed=7)
    other_bytes = save_simulation(other, tmp_path / "other.sav").read_bytes()
    expected = load_simulation_bytes(a0_bytes)
    real_pub = mig._publish_no_clobber

    def pub(t, d):
        src.write_bytes(other_bytes)  # another program rewrites the source before publication
        return real_pub(t, d)

    monkeypatch.setattr(mig, "_publish_no_clobber", pub)
    rec = convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    _published_ok(rec, tmp_path / "out.sav")
    assert rec["status"] == STATUS_PUBLISHED_WITH_WARNINGS and "원본 저장 파일이 바뀌었습니다" in rec["post_publication_problems"][0]
    assert rec["state_hash_untagged_before"] == expected.state.compute_state_hash(include_numeric_contract=False)
    assert rec["source_sha256"] == hashlib.sha256(a0_bytes).hexdigest() != rec["source_sha256_after"]


# --- D03: no automatic deletion; listing changes nothing ---------------------------------------------------------------

def test_listing_never_changes_files(tmp_path):
    p = mig.temp_name_for(tmp_path / "out.sav", pid=999999, token="1234567890abcdef")
    p.write_bytes(b"left over")
    os.utime(p, (0, 0))
    rows = stale_conversion_temps(tmp_path)
    assert [r["name"] for r in rows] == [p.name] and rows[0]["size_bytes"] == 9
    assert p.read_bytes() == b"left over"
    assert not hasattr(mig, "remove_stale_conversion_temps")


# --- D04: return contract ----------------------------------------------------------------------------------------------

def test_publish_error_but_destination_is_ours_is_published_with_warning(src, tmp_path, monkeypatch):
    real_pub = mig._publish_no_clobber

    def pub(t, d):
        real_pub(t, d)
        raise OSError(errno.EIO, "reported after the work was done")

    monkeypatch.setattr(mig, "_publish_no_clobber", pub)
    rec = convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert rec["status"] == STATUS_PUBLISHED_WITH_WARNINGS and "검증한 파일입니다" in rec["post_publication_problems"][0]
    _published_ok(rec, tmp_path / "out.sav")


def test_publication_state_unknown(src, tmp_path, monkeypatch):
    real_open = mig._open_owned_temp

    def opener(d):
        t = real_open(d)
        t.dst_identity = lambda dst: (_ for _ in ()).throw(OSError(errno.EIO, "cannot stat"))
        return t

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    monkeypatch.setattr(mig, "_publish_no_clobber", lambda t, d: (_ for _ in ()).throw(OSError(errno.EIO, "io")))
    with pytest.raises(PublicationUncertainError, match="직접 확인") as ei:
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert ei.value.published is None and isinstance(ei.value, ConversionError)


def test_destination_replaced_right_after_publication_is_a_warning(src, tmp_path, monkeypatch):
    # Simulated: after publication the entry named dst reports another file identity (another program replaced it).
    real_open = mig._open_owned_temp

    def opener(d):
        t = real_open(d)
        t.dst_identity = lambda dst, _r=t.dst_identity: (0, 0) if t.published else _r(dst)
        return t

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    rec = convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert rec["status"] == STATUS_PUBLISHED_WITH_WARNINGS
    assert any("다른 파일로 바뀌었습니다" in p for p in rec["post_publication_problems"])


def test_close_failure_after_publication_is_a_warning(src, tmp_path, monkeypatch):
    real_open = mig._open_owned_temp

    def opener(d):
        t = real_open(d)
        real_close = t.close
        t.close = lambda: (real_close(), "파일 핸들을 닫지 못했습니다 (주입)")[1]
        return t

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    rec = convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert rec["status"] == STATUS_PUBLISHED_WITH_WARNINGS and "(주입)" in rec["post_publication_problems"][0]
    _published_ok(rec, tmp_path / "out.sav")


def test_unsupported_environment_fails_explicitly(src, tmp_path, monkeypatch):
    monkeypatch.setattr(mig, "_open_owned_temp",
                        lambda d: (_ for _ in ()).throw(mig._UnsafePublication(errno.EOPNOTSUPP, "주입: 미지원")))
    with pytest.raises(ConversionError, match="보장할 수 없어") as ei:
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert ei.value.published is False and _entries(tmp_path) == ["a0.sav"]


def test_unsafe_publication_step_fails_explicitly_and_discards(src, tmp_path, monkeypatch):
    monkeypatch.setattr(mig, "_publish_no_clobber",
                        lambda t, d: (_ for _ in ()).throw(mig._UnsafePublication(errno.EOPNOTSUPP, "주입")))
    with pytest.raises(ConversionError, match="안전한 게시를 할 수 없어"):
        convert_save_numeric_contract(src, tmp_path / "out.sav", B, utc=UTC)
    assert _entries(tmp_path) == ["a0.sav"]


@pytest.mark.skipif(not WIN, reason="Windows network-drive / UNC refusal")
def test_windows_unc_path_is_refused(tmp_path):
    with pytest.raises(mig._UnsafePublication):
        mig._WinOwnedTemp(Path("\\\\localhost\\nonexistent-share\\x.sav"))


def _cli():
    spec = importlib.util.spec_from_file_location("e2s_conv_cli", ROOT / "tools" / "b2_det02" / "convert_numeric_contract.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cli_exit_codes_tell_the_states_apart(src, tmp_path, monkeypatch, capsys):
    cli = _cli()
    assert cli.main([str(src), str(tmp_path / "a.sav")]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == STATUS_PUBLISHED
    assert cli.main([str(src), str(tmp_path / "a.sav")]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["published"] is False and out["status"] == "not_published"
    real_pub = cli.convert_save_numeric_contract.__globals__["_publish_no_clobber"]

    def pub_then_move(t, d):
        r = real_pub(t, d)
        src.rename(tmp_path / "moved.sav")
        return r

    monkeypatch.setattr(mig, "_publish_no_clobber", pub_then_move)
    assert cli.main([str(src), str(tmp_path / "b.sav")]) == 4
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["published"] is True and out["status"] == STATUS_PUBLISHED_WITH_WARNINGS
    monkeypatch.undo()
    (tmp_path / "moved.sav").rename(src)
    real_open = mig._open_owned_temp

    def opener(d):
        t = real_open(d)
        t.dst_identity = lambda dst: (_ for _ in ()).throw(OSError(errno.EIO, "x"))
        return t

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    monkeypatch.setattr(mig, "_publish_no_clobber", lambda t, d: (_ for _ in ()).throw(OSError(errno.EIO, "io")))
    assert cli.main([str(src), str(tmp_path / "c.sav")]) == 5
    assert json.loads(capsys.readouterr().out)["published"] is None
