"""ETS-M5C-POST76 R2: a save never destroys what it did not see. A name that was free stays "create only" up to the write itself, also
when another Worker takes it meanwhile; a file that cannot be read or judged is never taken for "no file". Real saves, real Workers."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import msgpack
import pytest
import zstandard as zstd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import game.core.engine  # noqa: F401
from game import atomic_io as A
from game.core import save_kind as K
from game.core.persistence import load_simulation, save_simulation
from game.economy import delivery_settlement as D
from test_m5c_save_reentry import FORMATS, SETS, Win, app, flags, formats, saves, scen, sha, window  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
BOTH = ("2035", True, True)


def later(w, weeks: int):
    """The Worker's game some weeks on (its file differs from every other one here)."""
    for _ in range(weeks):
        w._core.step_week()
    return w


def no_temp(folder) -> bool:
    return not [p for p in Path(folder).iterdir() if p.suffix == ".tmp"]


# ----------------------------------------------------------------------------------------- P1-1: the name is taken meanwhile
@pytest.mark.parametrize("answer", ("새 파일로 저장", "다른 이름 고르기", "취소"))
@pytest.mark.parametrize("d,e", [(True, True), (False, False)])
def test_another_worker_takes_the_offered_name_before_the_click(d, e, answer, app, saves, monkeypatch, tmp_path):  # noqa: F811
    other = later(window(monkeypatch, "2035", d, e), 14)
    g = Win("2035", monkeypatch, True, True)
    later(g.w.worker, 11)
    old, own_name = tmp_path / "old.sgs", tmp_path / "mine.sgs"
    old.write_bytes(saves["2035", False, False].read_bytes())
    first, picks, boxes, taken = sha(old), [old, own_name], [], {}
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_a: (str(picks.pop(0)), "")))

    def click(box):
        boxes.append(box.text())
        by = {b.text(): b for b in box.buttons()}
        assert set(by) == {"새 파일로 저장", "다른 이름 고르기", "취소"}
        if len(boxes) == 1:  # the reported moment: the offer is on the screen, the other Worker saves W14 there, then the click
            name = tmp_path / box.text().split("새 파일: ")[1].strip()
            other._write_save(str(name), 0)
            taken[name] = sha(name)
            by["새 파일로 저장"].click()
        else:
            by[answer].click()

    monkeypatch.setattr(QMessageBox, "exec", click)
    try:
        w = g.w.worker
        g.w._on_save_clicked()
        for _ in range(4):
            todo, w._pending_save_paths = w._pending_save_paths, []
            for p in todo:
                w._write_save(p, 0)
            QApplication.processEvents()
        (name, digest), = taken.items()
        assert sha(name) == digest and sha(old) == first and no_temp(tmp_path)
        assert len(boxes) == 2 and "방금 다른 곳에서" in boxes[1] and "그대로" in boxes[1]
        new = [p for p in tmp_path.iterdir() if p not in (old, name)]
        if answer == "취소":
            assert new == []
        else:
            assert len(new) == 1 and formats(new[0]) == FORMATS[True, True]
            assert (new[0] == own_name) == (answer == "다른 이름 고르기")
    finally:
        g.w.close()


def test_a_free_name_from_the_file_dialog_is_only_created(app, saves, monkeypatch, tmp_path):  # noqa: F811
    """No box at all: the picked name was free, and another Worker's save of the SAME kind is there before the write."""
    g = Win("2035", monkeypatch, True, True)
    other, p, boxes = later(window(monkeypatch, "2035", True, True), 3), tmp_path / "a.sgs", []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_a: (str(p), "")))
    monkeypatch.setattr(QMessageBox, "exec", lambda box: (boxes.append(box.text()), box.buttons()[-1].click()))
    try:
        w = g.w.worker
        g.w._on_save_clicked()
        assert w._pending_save_paths == [str(p)] and not boxes
        other._write_save(str(p), 0)
        digest = sha(p)
        w.request_save(p)  # the same request once more, now that a file is there: what was seen the first time stays
        todo, w._pending_save_paths = w._pending_save_paths, []
        w._write_save(todo[0], 0)
        QApplication.processEvents()
        assert sha(p) == digest and len(boxes) == 1 and os.listdir(tmp_path) == ["a.sgs"]
        g.w._on_save_clicked()  # chosen again: the file dialog has asked, the kind is the same, so it is replaced as always
        w._write_save(w._pending_save_paths.pop(), 0)
        assert sha(p) != digest and len(boxes) == 1
    finally:
        g.w.close()


@pytest.mark.parametrize("a,b", [((False, False), (True, True)), ((False, True), (True, False)), ((True, True), (True, True))])
def test_two_workers_and_one_empty_name(a, b, app, monkeypatch, tmp_path):  # noqa: F811
    ws = [window(monkeypatch, "2035", *a), later(window(monkeypatch, "2035", *b), 2)]
    real = A.create_new
    for i in range(6):
        p, gate = tmp_path / f"{i}.sgs", threading.Barrier(2)

        def together(tmp, dest, gate=gate):
            gate.wait(30)  # both have looked, encoded and written their temporary file: only the last step is left
            real(tmp, dest)

        monkeypatch.setattr(A, "create_new", together)
        ts = [threading.Thread(target=w._write_save, args=(str(p), 0)) for w in ws]
        [t.start() for t in ts]
        [t.join() for t in ts]
        monkeypatch.setattr(A, "create_new", real)
        QApplication.processEvents()
        ok = [w for w in ws if w.said[-1].startswith("저장 완료")]
        assert len(ok) == 1 and sum(w.said[-1].startswith("저장 실패: 그 이름의 저장이 방금") for w in ws) == 1
        q = save_simulation(ok[0]._core, tmp_path / "want.sgs")
        assert p.read_bytes() == q.read_bytes()  # whole, and the winner's
    assert no_temp(tmp_path)


RACE = """
import sys, time
from pathlib import Path
sys.path.insert(0, {root!r})
from game.atomic_io import atomic_write_bytes, create_new, placed_by
me, folder, start = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3])
time.sleep(max(0.0, start - time.time()))
won = []
for i in range(150):
    try:
        with placed_by(create_new):
            atomic_write_bytes(folder / f"{{i}}.sgs", (me * 5000).encode(), fsync=False)
        won.append(i)
    except FileExistsError:
        pass
print(*won)
"""


def test_programs_racing_for_the_same_new_names(tmp_path):
    """Separate processes, on this operating system: every name has exactly one winner and holds its whole bytes."""
    start = str(time.time() + 1.5)
    ps = [subprocess.Popen([sys.executable, "-c", RACE.format(root=str(ROOT)), me, str(tmp_path), start], stdout=subprocess.PIPE, text=True)
          for me in "ABCD"]
    won = {me: [int(x) for x in p.communicate(timeout=90)[0].split()] for me, p in zip("ABCD", ps)}
    assert all(p.returncode == 0 for p in ps)
    assert sorted(x for v in won.values() for x in v) == list(range(150))
    for me, names in won.items():
        for i in names:
            assert (tmp_path / f"{i}.sgs").read_text() == me * 5000
    assert no_temp(tmp_path)


# ----------------------------------------------------------------------------------------- P1-2: not readable is not "not there"
def fail_reading(monkeypatch, name: str, exc) -> None:
    real = Path.read_bytes

    def read(self):
        if self.name == name:
            raise exc
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read)


@pytest.mark.parametrize("exc", [PermissionError(errno.EACCES, "Permission denied"), OSError(errno.EIO, "Input/output error"),
                                 OSError(errno.EBUSY, "busy"), MemoryError()], ids=("access", "io", "busy", "memory"))
@pytest.mark.parametrize("d,e", SETS)
def test_a_file_that_cannot_be_read_is_kept(d, e, exc, app, saves, monkeypatch, tmp_path):  # noqa: F811
    p = tmp_path / "x.sgs"
    p.write_bytes(saves[BOTH].read_bytes())
    digest, w = sha(p), window(monkeypatch, "2035", d, e)
    refused = []
    w.save_refused.connect(lambda *a: refused.append(a))
    with monkeypatch.context() as m:
        fail_reading(m, "x.sgs", exc)
        assert K.look(p).state == K.UNREADABLE and not K.is_absent(p)
        w._write_save(str(p), 0)
    assert sha(p) == digest and no_temp(tmp_path) and "지금 읽을 수 없어" in w.said[-1] and refused == [(str(p), w.said[-1][7:])]
    w._write_save(str(p), 0)  # readable again: judged by its kind as always
    assert (sha(p) != digest) == (d and e)


def test_the_window_says_so_and_nothing_is_written(app, saves, monkeypatch, tmp_path):  # noqa: F811
    g = Win("2035", monkeypatch, False, False)
    try:
        p = tmp_path / "x.sgs"
        p.write_bytes(saves[BOTH].read_bytes())
        digest = sha(p)
        with monkeypatch.context() as m:
            fail_reading(m, "x.sgs", PermissionError(errno.EACCES, "Permission denied"))
            assert g.save(monkeypatch, p, new=False) == []
            (new,) = g.save(monkeypatch, p, new=True)
        assert all("지금 읽을 수 없어(Permission denied)" in t and "잠시 뒤 다시" in t for t in g.asked) and len(g.asked) == 2
        assert sha(p) == digest and formats(new) == (6,)
    finally:
        g.w.close()


def test_what_is_there_is_told_apart(app, saves, tmp_path):  # noqa: F811
    raw = zstd.ZstdDecompressor().decompress(saves[BOTH].read_bytes())
    oldest = msgpack.unpackb(zstd.ZstdDecompressor().decompress(saves["2035", False, False].read_bytes()), raw=False)
    del oldest["__save_format__"]
    power = {"__save_format__": 5202, "__experiment__": "ets.other"}

    def pack(o):
        return zstd.compress(msgpack.packb(o, use_bin_type=True))

    v6 = K.SaveKind(False, False, 2035)
    p = tmp_path / "x.sgs"
    assert K.look(p) == K.Found(K.ABSENT) and K.refusal_of(K.look(p), v6) == ""
    for data, state in ((b"", K.DAMAGED), (b"no save", K.DAMAGED), (saves[BOTH].read_bytes()[:-40], K.DAMAGED),
                        (zstd.compress(raw[: len(raw) // 2]), K.DAMAGED), (pack({"__save_format__": 7, "current_week": 1}), K.DAMAGED),
                        (pack({"__save_format__": 6, "__experiment__": "x"}), K.DAMAGED), (pack({"__save_format__": 5301}), K.DAMAGED),
                        (pack({"__save_format__": 9, "__experiment__": D.EXPERIMENT_TAG}), K.DAMAGED), (pack([1]), K.DAMAGED),
                        (pack({"a": 1}), K.DAMAGED), (pack(oldest), K.SAVE), (pack(power), K.OTHER)):
        p.write_bytes(data)
        found = K.look(p)
        assert found.state == state, data[:40]
        assert bool(K.refusal_of(found, v6)) == (state == K.DAMAGED) and K.refusal_of(found, None) == ""
    p.write_bytes(pack({"__save_format__": 5302, "__experiment__": K.ENDGAME_TAG, "inner": msgpack.packb(power)}))
    assert K.look(p).endgame and "2100 결산이 든" in K.refusal_of(K.look(p), v6)
    folder = tmp_path / "folder.sgs"
    folder.mkdir()  # a real failure to read, on every system
    assert K.look(folder).state == K.UNREADABLE and K.look(folder).why


def test_a_damaged_file_is_kept_and_a_new_name_works(app, saves, monkeypatch, tmp_path):  # noqa: F811
    p = tmp_path / "x.sgs"
    p.write_bytes(saves[BOTH].read_bytes()[:-40])
    digest = sha(p)
    for d, e in SETS:
        w = window(monkeypatch, "2035", d, e)
        w._write_save(str(p), 0)
        assert sha(p) == digest and "게임 저장으로 읽을 수 없습니다" in w.said[-1]
        new = K.free_name(p, w.game_save_kind())
        w._write_save(str(new), 0)
        assert formats(new) == FORMATS[d, e]


def test_opened_but_not_readable_a_second_time_is_said_carefully(app, saves, monkeypatch):  # noqa: F811
    w = window(monkeypatch, "2035", True, True)
    with monkeypatch.context() as m:
        m.setattr(K, "read_kind", lambda _p: None)
        assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
    assert "종류를 다시 읽지 못함" in w.told[-1] and "꺼져 있습니다" in w.told[-1] and "지금 주부터" not in w.told[-1]


@pytest.mark.skipif(sys.platform != "win32", reason="a real Windows sharing lock")
def test_a_real_windows_lock_keeps_the_file(app, saves, monkeypatch, tmp_path):  # noqa: F811
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    p = tmp_path / "x.sgs"
    p.write_bytes(saves[BOTH].read_bytes())
    digest, w = sha(p), window(monkeypatch, "2035", False, False)
    h = k.CreateFileW(str(p), 0x80000000, 0, None, 3, 0x80, None)  # GENERIC_READ, shared with nobody, OPEN_EXISTING
    assert h not in (None, wintypes.HANDLE(-1).value)
    real_look, seen = K.look, []

    def look_then_unlock(path):
        """The reported moment: the lock ends right after the read failed, so only the judgement protects the file."""
        found = real_look(path)
        if not seen:
            k.CloseHandle(h)
        seen.append(found.state)
        return found

    monkeypatch.setattr(K, "look", look_then_unlock)
    w._write_save(str(p), 0)
    print("RESULT", seen, w.said[-1])
    assert seen == [K.UNREADABLE] and sha(p) == digest and no_temp(tmp_path)


# ----------------------------------------------------------------------------------------- failing writes and cleanups
@pytest.mark.parametrize("step", ("fsync", "place"))
@pytest.mark.parametrize("cleanup", (True, False), ids=("cleanup-ok", "cleanup-fails"))
@pytest.mark.parametrize("there", (True, False), ids=("replace", "create"))
def test_a_failed_write_keeps_the_file_and_names_its_reason(there, cleanup, step, app, saves, monkeypatch, tmp_path):  # noqa: F811
    w, p = window(monkeypatch, "2035", True, True), tmp_path / "x.sgs"
    if there:
        p.write_bytes(saves[BOTH].read_bytes())
    digest = sha(p) if there else None

    def broken(why):
        def f(*_a, **_k):
            raise OSError(errno.ENOSPC, why)
        return f

    with monkeypatch.context() as m:
        for name in ("fsync",) if step == "fsync" else ("replace", "link", "rename"):
            m.setattr(A.os, name, broken("no space"))
        if not cleanup:
            m.setattr(A.os, "unlink", broken("cleanup"))
        w._write_save(str(p), 0)
    assert "no space" in w.said[-1] and w.said[-1].startswith("저장 실패")
    assert (sha(p) if p.exists() else None) == digest and no_temp(tmp_path) == cleanup
    w._write_save(str(p), 0)
    assert w.said[-1].startswith("저장 완료") and formats(p) == FORMATS[True, True]


@pytest.mark.skipif(os.name == "nt", reason="Windows renames in one step: no second name is left")
def test_a_finished_new_file_is_a_success_even_if_its_temporary_name_stays(app, monkeypatch, tmp_path):  # noqa: F811
    w, p = window(monkeypatch, "2035", False, False), tmp_path / "x.sgs"
    with monkeypatch.context() as m:
        m.setattr(A.os, "unlink", lambda *_a: (_ for _ in ()).throw(OSError("cleanup")))
        w._write_save(str(p), 0)
    assert w.said[-1] == "저장 완료: x.sgs" and formats(p) == (6,) and not no_temp(tmp_path)
    w._core.step_week()
    w._write_save(str(p), 0)
    assert w.said[-1] == "저장 완료: x.sgs" and load_simulation(p).current_week == w._core.current_week


@pytest.mark.skipif(os.name == "nt", reason="POSIX file systems without hard links")
def test_a_folder_without_the_safe_step_is_refused_openly(app, monkeypatch, tmp_path):  # noqa: F811
    w = window(monkeypatch, "2035", False, False)
    monkeypatch.setattr(A.os, "link", lambda *_a: (_ for _ in ()).throw(OSError(errno.EPERM, "Operation not permitted")))
    w._write_save(str(tmp_path / "x.sgs"), 0)
    assert "다른 폴더를 고르세요" in w.said[-1] and os.listdir(tmp_path) == []


def test_the_rule_is_only_for_its_own_write(tmp_path):
    p = tmp_path / "x"
    with A.placed_by(A.create_new):
        A.atomic_write_bytes(p, b"1")
        with pytest.raises(FileExistsError):
            A.atomic_write_bytes(p, b"2")
        t = threading.Thread(target=A.atomic_write_bytes, args=(tmp_path / "y", b"1"))  # another thread: not under this rule
        t.start()
        t.join()
    A.atomic_write_bytes(p, b"3")
    assert p.read_bytes() == b"3" and no_temp(tmp_path)


# ----------------------------------------------------------------------------------------- the last save before the window closes
def test_a_retry_keeps_what_was_seen(app, monkeypatch, tmp_path):  # noqa: F811
    w, other, p = window(monkeypatch, "2035", True, True), later(window(monkeypatch, "2035", True, True), 4), tmp_path / "x.sgs"
    assert w.request_save(p)  # a free name; the disk fails; another Worker saves there; "다시 저장"
    w.request_stop()
    with monkeypatch.context() as m:
        m.setattr(A.os, "fsync", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
        w.start()
        assert w.wait(30000)
    (failed, why), = w.take_final_save_errors()
    assert why == "disk" and w.take_refused_saves() == []
    other._write_save(str(p), 0)
    digest = sha(p)
    w.retry_saves([failed])
    assert w.wait(30000)
    (_, why), = w.take_final_save_errors()
    assert why == K.MSG_TAKEN and sha(p) == digest and w.take_refused_saves() == [(str(p), K.MSG_TAKEN)]


@pytest.mark.parametrize("before_the_stop", (False, True), ids=("while-closing", "just-before"))
@pytest.mark.parametrize("answer", ("retry", "close"))
def test_closing_offers_a_new_file_for_a_taken_name(answer, before_the_stop, app, monkeypatch, tmp_path):  # noqa: F811
    from game.ui.main_window import MainWindow

    other, p, asked = later(window(monkeypatch, "2035", False, False), 4), tmp_path / "x.sgs", []
    flags(monkeypatch, True, True)
    win = MainWindow(scen("2035"), player_country_id=0, start_worker=False)
    win.show()
    monkeypatch.setattr(win, "_ask_close_after_failed_save", lambda text: (asked.append(text), answer)[1])
    monkeypatch.setattr(win, "_ask_new_save_name", lambda *a: pytest.fail("a closing window asks its own question"))
    other._write_save(str(p), 0)
    digest, w = sha(p), win.worker
    end = time.time() + 60
    with w._core_lock:  # the thread runs but cannot write yet
        w.start()
        assert w.request_save(p, new_only=True)
        if not before_the_stop:
            win.close()  # the save is not written yet: the window waits for it
    if before_the_stop:  # refused while playing; the window closes before it has got round to the question
        while not w._refused and time.time() < end:
            time.sleep(0.005)
        assert w.save_outstanding()
        win.close()
    while win.isVisible() and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not win.isVisible() and sha(p) == digest and no_temp(tmp_path)
    new = tmp_path / "x_2100결산_실인도정산.sgs"
    assert len(asked) == 1 and K.MSG_TAKEN in asked[0] and f"새 파일로 저장합니다: {new.name}" in asked[0]
    assert (formats(new) == FORMATS[True, True]) if answer == "retry" else not new.exists()


# ----------------------------------------------------------------------------------------- names
def test_an_offered_name_is_free_and_does_not_grow(tmp_path):
    both = K.SaveKind(True, True, 2035)
    p = tmp_path / "a.sgs"
    names = []
    for _ in range(3):
        n = K.free_name(names[-1] if names else p, both)
        n.write_bytes(b"x")
        names.append(n)
    assert [n.name for n in names] == ["a_2100결산_실인도정산.sgs", "a_2100결산_실인도정산_2.sgs", "a_2100결산_실인도정산_3.sgs"]
    assert K.free_name(p, K.SaveKind()).name == "a_일반.sgs" == K.free_name(p, None).name
