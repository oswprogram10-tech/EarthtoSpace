"""B2-DET-03 (B2-U10): save-safety fixes of the B_cos candidate.

D01 (B2-A06-D01) atomic no-clobber publication of a converted save: nothing at the target is ever replaced, also
    when it appears after the conversion started; two converters racing for one target: exactly one succeeds.
    Races use real separate processes stopped at a barrier just before / after publication
    (tools/b2_det03/conv_child.py).
D02 (B2-A06-D02) a damaged current_week is refused with SaveLoadError (never OverflowError), formats 6 and 7,
    also through the real UI controller, which keeps the running game.
D03 (B2-A06-D03) I/O failures become ConversionError / CLI exit 1 with a reason; the run's temporary file is
    removed; temporary files of killed runs can be listed and removed safely.
B2-DET-04 changed the tests that encoded DET-03's automatic clean-up and path-based temporary file (see the
    B2-DET-04 test commit for each one); every other test is unchanged.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core import numeric_contract_migration as mig
from game.core.engine import SimulationCore
from game.core.numeric_contract import NUMERIC_CONTRACT_DET_B_COS, phase_domain_errors
from game.core.numeric_contract_migration import (
    ConversionError,
    convert_save_numeric_contract,
    stale_conversion_temps,
)
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, serialize_simulation

ROOT = Path(__file__).resolve().parents[1]
M1 = str(ROOT / "data" / "m1_scenario.json")
S2035 = str(ROOT / "data" / "scenario_2035.json")
CHILD = ROOT / "tools" / "b2_det03" / "conv_child.py"
B = "DETERMINISTIC_B_COS"
UTC = "2026-12-11T00:00:00+00:00"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _a0_save(tmp: Path, name: str = "a0.sav", weeks: int = 0) -> Path:
    core = SimulationCore.load_scenario(M1, seed=42)
    for _ in range(weeks):
        core.step_week()
    return save_simulation(core, tmp / name)


def _temps(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir() if mig.TEMP_TAG in p.name)


def _can_symlink(d: Path) -> bool:
    try:
        (d / ".probe_link").symlink_to(d / ".probe_absent")
    except (OSError, NotImplementedError):
        return False
    (d / ".probe_link").unlink()
    return True


# --- D01: existing targets ------------------------------------------------------------------------------------------

def test_existing_target_file_is_kept(tmp_path):
    src = _a0_save(tmp_path)
    (tmp_path / "t.sav").write_bytes(b"keep")
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, tmp_path / "t.sav", B)
    assert (tmp_path / "t.sav").read_bytes() == b"keep" and _temps(tmp_path) == []


def test_existing_target_directory_is_kept(tmp_path):
    src = _a0_save(tmp_path)
    (tmp_path / "d.sav").mkdir()
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, tmp_path / "d.sav", B)
    assert (tmp_path / "d.sav").is_dir() and _temps(tmp_path) == []


def test_same_file_and_hardlink_alias_refused(tmp_path):
    src = _a0_save(tmp_path)
    sha = _sha(src)
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, src, B)
    os.link(src, tmp_path / "hard.sav")
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, tmp_path / "hard.sav", B)
    assert _sha(src) == sha == _sha(tmp_path / "hard.sav") and _temps(tmp_path) == []


def test_symlink_targets_kept(tmp_path):
    if not _can_symlink(tmp_path):
        pytest.skip("symbolic links cannot be created here (Windows without the privilege)")
    src = _a0_save(tmp_path)
    (tmp_path / "link.sav").symlink_to(src)
    (tmp_path / "dangling.sav").symlink_to(tmp_path / "absent.sav")
    for name in ("link.sav", "dangling.sav"):
        with pytest.raises(ConversionError):
            convert_save_numeric_contract(src, tmp_path / name, B)
    assert os.readlink(tmp_path / "dangling.sav").endswith("absent.sav") and not (tmp_path / "absent.sav").exists()
    assert _temps(tmp_path) == []


# --- D01: races in separate processes -------------------------------------------------------------------------------

def _child(tag, src, dst, ctrl, *extra):
    return subprocess.Popen([sys.executable, "-I", str(CHILD), str(ROOT), tag, str(src), str(dst), str(ctrl), *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")


def _wait_file(p: Path, procs, timeout=240):
    end = time.monotonic() + timeout
    while not p.exists():
        for pr in procs:
            if pr.poll() is not None:
                raise AssertionError(f"child ended early: {pr.communicate()}")
        if time.monotonic() > end:
            raise TimeoutError(p)
        time.sleep(0.02)


def _finish(procs):
    outs = []
    for pr in procs:
        o, e = pr.communicate(timeout=240)
        outs.append((pr.returncode, json.loads(o.strip().splitlines()[-1]) if o.strip() else None, e))
    return outs


@pytest.mark.parametrize("different_sources", [False, True])
def test_two_processes_same_target_exactly_one_wins(tmp_path, different_sources):
    s1 = _a0_save(tmp_path, "s1.sav")
    s2 = _a0_save(tmp_path, "s2.sav", weeks=2) if different_sources else s1
    shas = {p: _sha(p) for p in {s1, s2}}
    dst, ctrl = tmp_path / "race.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    ps = [_child("a", s1, dst, ctrl, "--stop", "before"), _child("b", s2, dst, ctrl, "--stop", "before")]
    _wait_file(ctrl / "ready-a", ps)
    _wait_file(ctrl / "ready-b", ps)  # both passed every check and hold a complete temporary file
    assert not dst.exists()
    (ctrl / "go").touch()
    outs = _finish(ps)
    wins = [o for o in outs if o[0] == 0]
    assert len(wins) == 1, outs
    assert [o[0] for o in outs].count(1) == 1
    assert wins[0][1]["target_sha256"] == _sha(dst)
    out = load_simulation(dst)  # complete and valid
    assert out.state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS
    assert _temps(tmp_path) == []
    assert all(_sha(p) == h for p, h in shas.items())


def test_target_created_by_another_program_after_the_check(tmp_path):
    src = _a0_save(tmp_path)
    dst, ctrl = tmp_path / "late.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    p = _child("a", src, dst, ctrl, "--stop", "before")
    _wait_file(ctrl / "ready-a", [p])
    dst.write_bytes(b"written by another program")  # after the early check, before publication
    (ctrl / "go").touch()
    (rc, out, _), = _finish([p])
    assert rc == 1 and not out["ok"]
    assert dst.read_bytes() == b"written by another program" and _temps(tmp_path) == []


def test_dangling_symlink_created_after_the_check(tmp_path):
    if not _can_symlink(tmp_path):
        pytest.skip("symbolic links cannot be created here (Windows without the privilege)")
    src = _a0_save(tmp_path)
    dst, ctrl = tmp_path / "late_link.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    p = _child("a", src, dst, ctrl, "--stop", "before")
    _wait_file(ctrl / "ready-a", [p])
    dst.symlink_to(tmp_path / "absent.sav")
    (ctrl / "go").touch()
    (rc, out, _), = _finish([p])
    assert rc == 1 and dst.is_symlink() and not (tmp_path / "absent.sav").exists() and _temps(tmp_path) == []


def test_killed_before_publication_leaves_no_target_and_no_temp(tmp_path):
    # B2-DET-04 (B2-U16/U17): the temporary file is deleted with its handle (Windows DELETE_ON_CLOSE) or never had a
    # name (Linux O_TMPFILE), so a kill leaves nothing to clean up. DET-03 expected a named leftover and removed it.
    src = _a0_save(tmp_path)
    sha = _sha(src)
    dst, ctrl = tmp_path / "k.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    p = _child("a", src, dst, ctrl, "--stop", "before")
    _wait_file(ctrl / "ready-a", [p])
    p.kill()
    p.communicate(timeout=60)
    assert not dst.exists()
    time.sleep(0.5)  # the system closes the killed process's handles
    assert stale_conversion_temps(tmp_path) == [] and _temps(tmp_path) == [] and _sha(src) == sha
    convert_save_numeric_contract(src, dst, B)  # a normal rerun works
    assert load_simulation(dst).state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS


def test_killed_right_after_publication_target_is_complete(tmp_path):
    src = _a0_save(tmp_path)
    dst, ctrl = tmp_path / "k2.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    p = _child("a", src, dst, ctrl, "--stop", "after")
    _wait_file(ctrl / "published-a", [p])
    p.kill()
    p.communicate(timeout=60)
    assert load_simulation(dst).state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS
    assert _temps(tmp_path) == []
    assert stale_conversion_temps(tmp_path) == [] and dst.exists()  # B2-DET-04: listing only (B2-U17)


def test_running_converter_temp_cannot_be_touched(tmp_path):
    # B2-DET-04: DET-03 checked that its clean-up kept a running converter's file. There is no clean-up now; what
    # protects the running conversion is that nobody else can write, rename or delete its file (Windows share mode)
    # or reach it at all (Linux: it has no name).
    src = _a0_save(tmp_path)
    dst, ctrl = tmp_path / "r.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    p = _child("a", src, dst, ctrl, "--stop", "before")
    _wait_file(ctrl / "ready-a", [p])
    rows = stale_conversion_temps(tmp_path)
    if sys.platform == "win32":
        assert len(rows) == 1 and rows[0]["pid_running_now"] is True and rows[0]["target"] == "r.sav"
        t = tmp_path / rows[0]["name"]
        for attempt in (lambda: os.unlink(t), lambda: os.rename(t, tmp_path / "moved"), lambda: open(t, "r+b")):
            with pytest.raises(PermissionError):
                attempt()
    else:
        assert rows == []
    (ctrl / "go").touch()
    (rc, out, _), = _finish([p])
    assert rc == 0 and load_simulation(dst).state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS


def test_publish_failure_after_complete_temp(tmp_path):
    src = _a0_save(tmp_path)
    dst, ctrl = tmp_path / "f.sav", tmp_path / "ctrl"
    ctrl.mkdir()
    (rc, out, _), = _finish([_child("a", src, dst, ctrl, "--fail", str(errno.EIO))])
    assert rc == 1 and "게시하지 못했습니다" in out["reason"]
    assert not dst.exists() and _temps(tmp_path) == []
    convert_save_numeric_contract(src, dst, B)
    assert dst.exists()


# --- D03: I/O errors in process (monkeypatched OS calls) ------------------------------------------------------------

def test_missing_target_directory(tmp_path):
    src = _a0_save(tmp_path)
    with pytest.raises(ConversionError, match="대상 폴더"):
        convert_save_numeric_contract(src, tmp_path / "nope" / "x.sav", B)


def test_unreadable_source(tmp_path, monkeypatch):
    src = _a0_save(tmp_path)
    real = Path.read_bytes

    def deny(self):
        if self == src:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", deny)
    with pytest.raises(ConversionError, match="읽을 수 없습니다"):
        convert_save_numeric_contract(src, tmp_path / "x.sav", B)
    assert not (tmp_path / "x.sav").exists()


@pytest.mark.parametrize("where,err", [("open", errno.EACCES), ("write", errno.ENOSPC), ("fsync", errno.EIO)])
def test_temp_create_write_fsync_failures(tmp_path, monkeypatch, where, err):
    src = _a0_save(tmp_path)
    sha = _sha(src)
    target = getattr(os, where)

    def fail(*a, **k):
        raise OSError(err, os.strerror(err))

    # B2-DET-04: the temporary file is created by _open_owned_temp (CreateFileW / O_TMPFILE), not os.open by name
    monkeypatch.setattr(*((mig, "_open_owned_temp") if where == "open" else (mig.os, where)), fail)
    with pytest.raises(ConversionError, match="임시 파일") as ei:
        convert_save_numeric_contract(src, tmp_path / "x.sav", B)
    assert isinstance(ei.value.__cause__, OSError) and ei.value.__cause__.errno == err
    monkeypatch.undo()
    assert not (tmp_path / "x.sav").exists() and _temps(tmp_path) == [] and _sha(src) == sha


def test_publish_failure_discards_by_handle_and_reports_a_discard_problem(tmp_path, monkeypatch):
    # B2-DET-04: DET-03 forced os.unlink of the temporary path to fail and then removed the leftover with its
    # clean-up. The temporary file is now discarded through its own handle only (never os.unlink of a path), and a
    # problem while discarding is still added to the reason.
    src = _a0_save(tmp_path)
    monkeypatch.setattr(mig, "_publish_no_clobber", lambda t, d: (_ for _ in ()).throw(OSError(errno.EIO, "io")))
    unlinked = []
    real_unlink = os.unlink
    monkeypatch.setattr(mig.os, "unlink", lambda p, *a, **k: (unlinked.append(str(p)), real_unlink(p, *a, **k))[1])
    with pytest.raises(ConversionError) as ei:
        convert_save_numeric_contract(src, tmp_path / "x.sav", B)
    assert "게시하지 못했습니다" in str(ei.value) and ei.value.published is False
    assert unlinked == [] and not (tmp_path / "x.sav").exists() and _temps(tmp_path) == []
    real_open = mig._open_owned_temp

    def opener(dst):
        t = real_open(dst)
        real_discard = t.discard
        t.discard = lambda: (real_discard(), "임시 파일 정리 문제(주입)")[1]
        return t

    monkeypatch.setattr(mig, "_open_owned_temp", opener)
    with pytest.raises(ConversionError) as ei:
        convert_save_numeric_contract(src, tmp_path / "x.sav", B)
    assert "게시하지 못했습니다" in str(ei.value) and "임시 파일 정리 문제(주입)" in str(ei.value)
    assert not (tmp_path / "x.sav").exists() and _temps(tmp_path) == []


def test_cli_exit_codes_and_json(tmp_path):
    src = _a0_save(tmp_path)
    cli = [sys.executable, "-I", str(ROOT / "tools" / "b2_det02" / "convert_numeric_contract.py")]
    ok = subprocess.run(cli + [str(src), str(tmp_path / "ok.sav")], capture_output=True, text=True, encoding="utf-8")
    assert ok.returncode == 0 and json.loads(ok.stdout)["ok"] is True
    again = subprocess.run(cli + [str(src), str(tmp_path / "ok.sav")], capture_output=True, text=True, encoding="utf-8")
    assert again.returncode == 1 and json.loads(again.stdout)["ok"] is False and again.stderr == ""
    nodir = subprocess.run(cli + [str(src), str(tmp_path / "no" / "x.sav")], capture_output=True, text=True, encoding="utf-8")
    assert nodir.returncode == 1 and json.loads(nodir.stdout)["ok"] is False and "Traceback" not in nodir.stderr
    lst = subprocess.run(cli + ["--list-temps", str(tmp_path)], capture_output=True, text=True, encoding="utf-8")
    assert lst.returncode == 0 and json.loads(lst.stdout)["temps"] == []
    rm = subprocess.run(cli + ["--remove-stale-temps", str(tmp_path)], capture_output=True, text=True, encoding="utf-8")
    assert rm.returncode == 1 and json.loads(rm.stdout)["ok"] is False  # B2-U17: deletes nothing any more


def test_serialize_matches_save(tmp_path):
    core = SimulationCore.load_scenario(M1, seed=42)
    assert serialize_simulation(core) == save_simulation(core, tmp_path / "s.sav").read_bytes()


# --- D02: week range ------------------------------------------------------------------------------------------------

def _payload(p: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)


def _write(p: Path, pl: dict) -> Path:
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(pl, use_bin_type=True)))
    return p


def _with_week(base: Path, week, out: Path) -> Path:
    pl = _payload(base)
    pl["current_week"] = week
    return _write(out, pl)


def _b_cos_max_week(core) -> int:
    st = core.state
    lo, hi = int(st.current_week), 1 << 40
    while lo + 1 < hi:  # largest week with no domain error
        mid = (lo + hi) // 2
        if phase_domain_errors(mid, st.edge_window_offset, st.edge_synodic_weeks, NUMERIC_CONTRACT_DET_B_COS):
            hi = mid
        else:
            lo = mid
    return lo


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    d = tmp_path_factory.mktemp("weeks")
    a0 = SimulationCore.load_scenario(S2035, seed=42)
    bc = SimulationCore.load_scenario(S2035, seed=42, numeric_contract=B)
    return d, save_simulation(a0, d / "a0.sav"), save_simulation(bc, d / "bc.sav"), _b_cos_max_week(bc)


BAD_WEEKS = [-1, -(2 ** 63), 2 ** 63, 2 ** 64 - 1, 1.0, float("nan"), float("inf"), True, False, "12", None]


@pytest.mark.parametrize("fmt", ["a0", "bc"])
@pytest.mark.parametrize("week", BAD_WEEKS, ids=repr)
def test_damaged_week_is_save_load_error(saves, fmt, week):
    d, a0, bc, _ = saves
    p = _with_week(a0 if fmt == "a0" else bc, week, d / f"bad_{fmt}.sav")
    with pytest.raises(SaveLoadError):
        load_simulation(p)


def test_b_cos_week_boundary(saves):
    d, _, bc, wmax = saves
    assert wmax >= 491519  # the documented safe range of the contract (int16 offsets)
    ok = load_simulation(_with_week(bc, wmax, d / "max.sav"))
    assert int(ok.state.current_week) == wmax
    load_simulation(_with_week(bc, wmax - 1, d / "max_m1.sav"))
    for w in (wmax + 1, 2 ** 62, 2 ** 63 - 1):
        with pytest.raises(SaveLoadError, match="정의역|범위"):
            load_simulation(_with_week(bc, w, d / "over.sav"))


def test_a0_large_weeks_keep_their_old_verdict(saves):
    """A0 has no domain limit: 2**30 loads as before; beyond int64 it was refused and still is (new reason)."""
    d, a0, _, _ = saves
    assert int(load_simulation(_with_week(a0, 2 ** 30, d / "a0_big.sav")).state.current_week) == 2 ** 30
    with pytest.raises(SaveLoadError, match="64비트"):
        load_simulation(_with_week(a0, 2 ** 63, d / "a0_over.sav"))


def test_phase_domain_errors_never_raises_on_bad_inputs():
    off = np.zeros(3, dtype=np.int16)
    syn = np.array([2, 4, 0], dtype=np.int16)
    for w in (2 ** 63, 2 ** 64 - 1, -(2 ** 63) - 1, 1.5, True, "x", None):
        assert phase_domain_errors(w, off, syn, NUMERIC_CONTRACT_DET_B_COS)
    assert phase_domain_errors(10, np.zeros(3, dtype=np.float64), syn, NUMERIC_CONTRACT_DET_B_COS)
    big = np.array([2 ** 63 + 5, 4, 0], dtype=np.uint64)
    assert phase_domain_errors(10, off, big, NUMERIC_CONTRACT_DET_B_COS)
    neg = np.array([-(2 ** 63), 0, 0], dtype=np.int64)
    assert phase_domain_errors(2 ** 63 - 1, neg, syn, NUMERIC_CONTRACT_DET_B_COS)
    assert phase_domain_errors(100, off, syn, NUMERIC_CONTRACT_DET_B_COS) == []
    assert phase_domain_errors(2 ** 63, off, syn, 0) == []  # A0: no domain check here (unchanged)


def test_ui_controller_refuses_damaged_week_and_keeps_the_game(saves, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    _app = QApplication.instance() or QApplication([])
    d, a0, bc, _ = saves
    bad = [_with_week(bc, 2 ** 63, tmp_path / "w63.sav"), _with_week(bc, 2 ** 64 - 1, tmp_path / "w64.sav"),
           _with_week(a0, 2 ** 63, tmp_path / "a63.sav")]
    worker = SimWorker(S2035, player_country_id=0)
    worker.set_speed(2)
    for _ in range(3):
        worker._core.step_week()
    core_before = worker._core
    h, w = core_before.state.compute_state_hash(), int(core_before.state.current_week)
    fails: list[str] = []
    worker.load_failed.connect(fails.append)
    for p in bad:
        assert worker._try_load(str(p), 0, 2) is None, p.name
        assert worker._core is core_before and worker._core.state.compute_state_hash() == h
        assert int(worker._core.state.current_week) == w and worker._paused is False
    assert len(fails) == len(bad) and all("OverflowError" not in f for f in fails)
