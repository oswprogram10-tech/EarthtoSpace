"""S32 cold open R1: checking the kernel files behind an explicit "checking" page (docs/m5d_s32_cold_open_r1_report.md).

No real kernel is used. The background loads are gated by events, so every race below happens in a fixed order; the
file tests use small synthetic SPK files (tests/test_sky_ext_adapter.make_files), never real positions."""

from __future__ import annotations

import dataclasses
import gc
import json
import math
import os
import subprocess
import sys
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from engine1_sky_stub import StubProvider
from test_engine1_satellites import FakeExt
from test_sky_ext_adapter import StubSpk, cat_bytes, et_of, make_files, synced

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLabel, QMainWindow, QPushButton, QStackedWidget, QWidget)

import game.engine1 as E  # noqa: E402
import game.engine1.widget as W  # noqa: E402
from game.engine1.adapters import dated_sky as D  # noqa: E402
from game.engine1.sky_load import SourceLoad  # noqa: E402
from game.sky import ext_provider as X  # noqa: E402
from game.sky import load_control as L  # noqa: E402
from game.sky.ext_provider import ExtendedSky  # noqa: E402

LIMIT = 20.0  # seconds before a test gives up; nothing below depends on how fast the machine is


def ours() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith(("engine1-sky-load", "sky-hash"))]


# ------------------------------------------------------------------------------------------- the check of the files
@pytest.fixture
def files(tmp_path):
    cat = make_files(tmp_path)
    return SimpleNamespace(dir=tmp_path, cat=cat)


def ext(f, **k) -> ExtendedSky:
    return ExtendedSky(f.dir, SimpleNamespace(spk=StubSpk(), kernel_dir=f.dir), cat_bytes(f.cat), synced(f.cat), **k)


def result(sky) -> tuple:
    snap = sky.snapshot(et_of(2464328.5))
    return ([(n, s.status, s.check, s.detail) for n, s in sorted(sky.files.items())],
            [(k, repr(snap[k])) for k in sorted(snap)])


def maps(folder) -> int:
    p = "/proc/self/maps"
    return sum(str(folder) in x for x in open(p)) if os.path.exists(p) else 0


@pytest.mark.parametrize("damage", ["none", "one byte", "short", "missing"])
def test_files_hashed_side_by_side_give_the_same_answer(files, damage):
    p = files.dir / "jup365.bsp"
    raw = p.read_bytes()
    if damage == "one byte":  # same size: only the full hash can see it
        p.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    elif damage == "short":
        p.write_bytes(raw[:-1024])
    elif damage == "missing":
        p.unlink()
    with ext(files) as one, ext(files, hash_workers=3) as three:
        assert result(one) == result(three)
        assert (three.files["jup365.bsp"].status == "ok") == (damage == "none")
    assert not ours()
    assert maps(files.dir) == 0


def test_every_accepted_file_is_read_to_its_last_byte(files):
    c = L.LoadControl()
    with ext(files, control=c, hash_workers=3) as sky:
        read = {n for phase, n, _ in c.timings if phase == "hash"}
        assert {n for n in D.SATELLITE_FILES} <= read
        assert all(sky.files[n].status == "ok" for n in D.SATELLITE_FILES)
        done = c._done
    assert done == sum((files.dir / n).stat().st_size for n in read)


@pytest.mark.parametrize("workers", [1, 3])
def test_a_file_changed_after_its_hash_is_not_used(files, monkeypatch, workers):
    target = files.dir / "sat441.bsp"
    real = X.hash_file

    def hash_then_write(path, *a, **k):
        digest = real(path, *a, **k)
        if path == target:  # same size, one other byte, written between the check and the opening
            raw = path.read_bytes()
            path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            os.utime(path, ns=(1, 1))
        return digest
    monkeypatch.setattr(X, "hash_file", hash_then_write)
    with ext(files, hash_workers=workers) as sky:
        assert sky.files["sat441.bsp"].status != "ok" and "changed" in sky.files["sat441.bsp"].detail
        assert sky.files["jup365.bsp"].status == "ok"
    assert maps(files.dir) == 0


@pytest.mark.parametrize("workers", [1, 3])
def test_a_cancelled_check_raises_and_leaves_nothing_open(files, monkeypatch, workers):
    c = L.LoadControl()
    real = X.hash_file

    def stop_at_the_third(path, *a, **k):
        if path.name == "ura184_part-3.bsp":
            c.cancel()
        return real(path, *a, **k)
    monkeypatch.setattr(X, "hash_file", stop_at_the_third)
    with pytest.raises(L.LoadCancelled):
        ext(files, control=c, hash_workers=workers)
    assert not ours()
    assert maps(files.dir) == 0


def test_a_cancelled_check_lets_the_base_files_go_at_once(files, monkeypatch):
    """No reference loop keeps the DE440 mappings of a cancelled check until some later garbage collection."""
    class Base(SimpleNamespace):
        __hash__ = object.__hash__
    c = L.LoadControl()
    real = X.hash_file

    digest = ExtendedSky._digest
    waiting = threading.Event()

    def stop(path, *a, **k):
        assert waiting.wait(LIMIT)  # the constructor already waits for this very hash
        c.cancel()
        return real(path, *a, **k)

    def ask(self, *a):
        waiting.set()
        return digest(self, *a)
    monkeypatch.setattr(X, "hash_file", stop)
    monkeypatch.setattr(ExtendedSky, "_digest", ask)
    base = Base(spk=StubSpk(), kernel_dir=files.dir)
    gone = weakref.ref(base)
    gc.collect()
    gc.disable()
    try:
        x = SourceLoad(lambda ctl, b=[base]: ExtendedSky(files.dir, b.pop(), cat_bytes(files.cat), synced(files.cat),
                                                         control=c, hash_workers=3), lambda s: s.close()).start()
        del base
        assert x.join(LIMIT) and x.take() is None and x.error == ""
        assert gone() is None
    finally:
        gc.enable()


def test_an_unexpected_error_ends_the_hash_workers(files, monkeypatch):
    started, stopped = threading.Event(), []

    def endless(path, algorithm, control, stop):
        started.set()
        end = time.monotonic() + LIMIT
        while not stop() and time.monotonic() < end:
            time.sleep(0.001)
        stopped.append(stop())
        raise L.LoadCancelled

    def boom(*_a):
        assert started.wait(LIMIT)
        raise RuntimeError("boom")
    monkeypatch.setattr(X, "hash_file", endless)
    monkeypatch.setattr(ExtendedSky, "_load_orbit", boom)
    with pytest.raises(RuntimeError, match="boom"):
        ext(files, hash_workers=3)
    assert not ours() and stopped and all(stopped)


def test_cancelling_is_never_reported_as_a_bad_file(tmp_path, monkeypatch):
    c = L.LoadControl()
    c.cancel()
    p = tmp_path / "x"
    p.write_bytes(b"x")
    with pytest.raises(L.LoadCancelled):
        L.hash_file(p, "md5", c)
    assert not issubclass(L.LoadCancelled, Exception)  # no "except Exception" on the way can turn it into a status
    monkeypatch.setattr(X, "ExtendedSky", lambda *a, **k: (_ for _ in ()).throw(L.LoadCancelled()))
    with pytest.raises(L.LoadCancelled):
        D.open_satellites(StubProvider(), True, tmp_path, c)


@pytest.fixture
def named(tmp_path, monkeypatch):
    """load_source() over placeholder files with stand-ins for the two loaders: what it does around them."""
    for n in (*D.REQUIRED_FILES, *D.SATELLITE_FILES):
        (tmp_path / n).write_bytes(b"0")
    st = SimpleNamespace(dir=tmp_path, sky=None, during=lambda: None)

    def open_satellites(provider, *_a):
        st.sky = FakeExt(provider)
        st.sky.files = {n: SimpleNamespace(status="ok") for n in D.SATELLITE_FILES}
        st.during()
        return D.SatelliteSource(st.sky, D.SAT_OPEN)
    ready = D.KernelStatus("READY", tuple(SimpleNamespace(name=n) for n in ()))
    monkeypatch.setattr(D, "open_sky", lambda *_a: (StubProvider(), ready))
    monkeypatch.setattr(D, "open_satellites", open_satellites)
    st.load = lambda: D.load_source(tmp_path, True, tmp_path)
    return st


def rewrite(path) -> None:
    path.write_bytes(b"1")  # same size
    os.utime(path, ns=(1, 1))


def test_unchanged_files_keep_the_source(named):
    src = named.load()
    assert src.provider is not None and src.satellites.sky is named.sky and D.source_unchanged(src)
    assert len(src.files) == len(D.REQUIRED_FILES) + 5


@pytest.mark.parametrize("name", ["mar099.bsp", "de440.bsp"])
def test_a_file_changed_during_the_load_is_reported_not_used(named, name):
    named.during = lambda: rewrite(named.dir / name)
    src = named.load()
    assert src.satellites.sky is None and named.sky.closed
    assert (src.provider is None) == (name == "de440.bsp")
    if src.provider is None:
        assert src.status.code == "CHANGED" and src.reason
    else:
        assert src.satellites.state == D.SAT_FAILED and src.satellites.detail


@pytest.mark.parametrize("change", ["rewrite", "remove", "same name, other file"])
def test_a_later_change_is_seen(named, change):
    src = named.load()
    p = named.dir / "nep098_part-1.bsp"
    if change == "rewrite":
        rewrite(p)
    elif change == "remove":
        p.unlink()
    else:
        ns = p.stat().st_mtime_ns
        q = p.with_suffix(".new")
        q.write_bytes(b"1")
        os.utime(q, ns=(ns, ns))
        os.replace(q, p)
    assert not D.source_unchanged(src)


# ------------------------------------------------------------------------------------------- who owns the result
class Gate:
    """A loader that waits: ``started`` says it runs, ``go`` lets it return what ``make`` gives."""

    def __init__(self, obeys: bool = True) -> None:
        self.started, self.go, self.obeys = threading.Event(), threading.Event(), obeys
        self.made: list = []
        self.released: list = []
        self.error: BaseException | None = None
        self.sat = True

    def load(self, control=None):
        self.started.set()
        end = time.monotonic() + LIMIT
        while not self.go.wait(0.001):
            if self.obeys:
                control.check()
            assert time.monotonic() < end
        if self.error is not None:
            raise self.error
        base = StubProvider()
        sat = D.SatelliteSource(FakeExt(base), D.SAT_OPEN) if self.sat else D.SatelliteSource()
        self.made.append(D.SkySource(base, satellites=sat))
        return self.made[-1]

    def release(self, source) -> None:
        self.released.append(source)


def test_the_result_is_handed_out_once():
    g = Gate()
    g.go.set()
    x = SourceLoad(g.load, g.release).start()
    assert x.join(LIMIT) and x.finished
    assert x.take() is g.made[0] and x.take() is None
    x.cancel()
    assert g.released == []


def test_cancel_before_the_end_after_the_end_and_twice():
    g = Gate()
    x = SourceLoad(g.load, g.release).start()  # the loader notices the cancel itself: it made nothing
    assert g.started.wait(LIMIT)
    x.cancel()
    x.cancel()
    assert x.join(LIMIT) and not x.finished and x.take() is None and g.made == g.released == []

    g = Gate(obeys=False)  # the cancel comes too late for the loader: its result is closed by its own thread
    x = SourceLoad(g.load, g.release).start()
    assert g.started.wait(LIMIT)
    x.cancel()
    g.go.set()
    assert x.join(LIMIT) and not x.finished and x.take() is None and x.error == ""
    assert g.released == g.made and len(g.made) == 1

    g = Gate()  # finished, not taken yet
    g.go.set()
    x = SourceLoad(g.load, g.release).start()
    assert x.join(LIMIT) and x.finished
    x.cancel()
    x.cancel()
    assert not x.finished and x.take() is None and g.released == g.made


def test_a_loader_error_is_kept_with_its_text():
    g = Gate()
    g.error = MemoryError("too much")
    g.go.set()
    x = SourceLoad(g.load, g.release).start()
    assert x.join(LIMIT) and x.finished and x.take() is None and x.error == "MemoryError: too much"


# ------------------------------------------------------------------------------------------- the window
class Page(QWidget):
    """Stands in for Engine1Page (GL): what the controller does with it, and the session it was made from."""
    exit_requested, failed, legacy_requested, view_changed = Signal(), Signal(str), Signal(str), Signal(str)

    def __init__(self, session, min_depth=0, week_fn=None, year_fn=None):
        super().__init__()
        self.session, self.min_depth, self.releases = session, min_depth, 0

    def release(self):
        self.releases += 1

    def game_changed(self):
        pass


@pytest.fixture
def game(monkeypatch, tmp_path):
    """The controller in a small window with the game's hooks, a named kernel folder and a gated loader."""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("EARTHTOSPACE_ENGINE1", "1")
    monkeypatch.setenv("EARTHTOSPACE_SKY_KERNEL_DIR", str(tmp_path))
    monkeypatch.setattr(W, "Engine1Page", Page)

    class Worker(QObject):
        load_finished = Signal(object)

        def read_snapshot(self):
            return None

    class Win(QMainWindow):
        def __init__(self):
            super().__init__()
            self._view_stack = QStackedWidget()
            self.first, self.other = QWidget(), QWidget()
            for w in (self.first, self.other):
                self._view_stack.addWidget(w)
            self.setCentralWidget(self._view_stack)
            self._lbl_status = QLabel()
            self.worker = Worker()
            self.scenario_meta = SimpleNamespace(start_year=2035)
            self.current_diff = SimpleNamespace(render_frame=SimpleNamespace(week=0))
            self.locked = False

        def layer_unlocked(self, _layer):
            return not self.locked

    g = SimpleNamespace(app=app, gates=[], win=Win(), gui=threading.get_ident(), load_threads=[])
    g.gate = Gate()
    released = D.release_source
    g.closed = []

    def load_source(*_a, control=None, **_k):
        g.load_threads.append(threading.get_ident())
        g.gates.append(g.gate)
        return g.gate.load(control) if control is not None else D.SkySource(None, "no file")

    def release_source(src):
        g.closed.append(src)
        released(src)
    monkeypatch.setattr(D, "load_source", load_source)
    monkeypatch.setattr(D, "release_source", release_source)
    g.ctl = E.install(g.win)

    def pump(cond=None):
        end = time.monotonic() + LIMIT
        n = 0
        while (n < 5) if cond is None else not cond():
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            time.sleep(0.002)
            n += 1
            assert time.monotonic() < end
    g.pump = pump
    g.idle = lambda: not ours() and not g.ctl._ending
    g.win.show()
    yield g
    for x in (g.gate, *g.gates):
        x.go.set()
    g.ctl.dispose()
    g.win.deleteLater()
    pump()
    assert not ours()


def start(g) -> None:
    g.ctl.action.trigger()
    assert g.gate.started.wait(LIMIT)


def finish(g) -> None:
    g.gate.go.set()
    g.pump(lambda: g.ctl.load is None)


def test_pending_is_explicit_and_shows_no_sky(game):
    ctl = game.ctl
    start(game)
    assert game.load_threads != [game.gui]
    page = ctl.pending
    assert game.win._view_stack.currentWidget() is page and ctl.page is None and ctl.session is None and ctl.source is None
    assert "확인하는 중" in page.title.text() and "표시하지 않습니다" in page.note.text()
    assert {type(w) for w in page.findChildren(QWidget)} == {QLabel, QPushButton, type(page.bar)}  # no view of any kind
    ctl.load.control.plan(4_000_000_000)
    ctl.load.control.advance(1_000_000_000)
    beats = []
    game.pump(lambda: beats.append(1) or "1.00 / 4.00 GB" in page.lbl.text())  # the window answers during the check
    assert page.bar.value() == 250
    ctl.action.trigger()  # the entry again: the same check
    assert ctl.pending is page and ctl.loads["started"] == 1 and len(game.gates) == 1


@pytest.mark.parametrize("width", [320, 640, 1400])
def test_the_whole_text_of_the_checking_page_fits(game, width):
    from game.engine1.pending import PendingPage
    page = PendingPage()
    page.setStyleSheet(page.styleSheet() + " QLabel { padding: 2px; font-size: 14px; }")
    page.resize(width, 500)
    page.show()
    page.show_progress(1_660_000_000, 4_370_000_000, 12.0)
    game.pump()
    for w in (page.title, page.note, page.lbl):
        assert w.height() >= w.heightForWidth(w.width()) and w.geometry().right() < width, w.text()
        if not w.wordWrap():
            assert w.width() >= w.sizeHint().width()
    page.deleteLater()


def test_the_page_is_made_from_the_game_of_the_moment_the_check_ends(game):
    ctl = game.ctl
    start(game)
    game.win.current_diff.render_frame.week = 520  # the game went on, another game was loaded, a layer got locked
    game.win.scenario_meta.start_year = 1957
    game.win.locked = True
    game.win.worker.load_finished.emit(None)
    assert ctl.session is None
    finish(game)
    assert game.win._view_stack.currentWidget() is ctl.page and ctl.pending is None
    assert ctl.session.scene.start_year == 1957 and ctl.session.week == 520 and ctl.page.min_depth == 1
    assert ctl.source is game.gate.made[0] and ctl.came_from is game.win.first and ctl.counters["opened"] == 1
    assert game.closed == [] and ctl.loads == {"started": 1, "finished": 1, "cancelled": 0}
    ctl.close()
    assert game.win._view_stack.currentWidget() is game.win.first
    ctl.action.trigger()  # warm: at once, no second check
    assert ctl.page is not None and ctl.loads["started"] == 1
    game.pump(game.idle)


@pytest.mark.parametrize("how", ["button", "esc", "other view"])
def test_cancel_goes_back_and_nothing_arrives_later(game, how):
    ctl = game.ctl
    game.gate.obeys = False  # the loader does not notice: it finishes a whole source after the cancel
    start(game)
    page = ctl.pending
    if how == "button":
        page.btn_cancel.click()
    elif how == "esc":
        game.win.activateWindow()
        page.setFocus()
        game.pump()
        QTest.keyClick(page, Qt.Key.Key_Escape)
    else:
        game.win._view_stack.setCurrentWidget(game.win.other)
    here = game.win.other if how == "other view" else game.win.first
    assert ctl.load is None and ctl.pending is None and game.win._view_stack.currentWidget() is here
    assert game.win._view_stack.count() == 2
    status = game.win._lbl_status.text()
    game.gate.go.set()
    game.pump(game.idle)
    assert ctl.page is None and ctl.source is None and ctl.session is None and ctl.counters["opened"] == 0
    assert game.win._view_stack.currentWidget() is here and game.win._lbl_status.text() == status
    assert game.closed == game.gate.made and len(game.closed) == 1 and game.closed[0].satellites.sky.closed
    assert ctl.loads == {"started": 1, "finished": 0, "cancelled": 1} and not ctl._poll.isActive()


def test_cancel_between_the_end_of_the_check_and_the_page(game):
    ctl = game.ctl
    start(game)
    load = ctl.load
    game.gate.go.set()
    assert load.join(LIMIT) and load.finished  # finished, the window has not looked yet
    ctl.cancel_load()
    game.pump(game.idle)
    assert ctl.page is None and game.closed == game.gate.made and len(game.closed) == 1


def test_open_again_while_the_cancelled_check_still_runs(game):
    ctl, first = game.ctl, game.gate
    first.obeys = False
    start(game)
    ctl.cancel_load()
    game.gate = second = Gate()
    start(game)
    first.go.set()  # the old one ends first: it must not open anything
    game.pump(lambda: len(ctl._ending) == 0)
    assert ctl.page is None and ctl.load is not None and game.closed == first.made
    finish(game)
    assert ctl.source is second.made[0] and ctl.page is not None and game.closed == first.made
    game.pump(game.idle)


@pytest.mark.parametrize("obeys", [True, False])
@pytest.mark.parametrize("end", ["window", "dispose"])
def test_ending_the_game_during_the_check(game, monkeypatch, obeys, end):
    ctl = game.ctl
    game.gate.obeys = obeys
    start(game)
    if not obeys:
        threading.Timer(0.05, game.gate.go.set).start()  # still working when the game ends: waited for
    if end == "window":
        game.win.close()
    else:
        ctl.dispose()
        ctl.dispose()
    assert ctl.disposed and ctl.dispose_errors == [] and not ours()  # in this same call: before Qt goes away
    assert game.closed == game.gate.made and ctl.page is None and ctl.pending is None and not ctl._poll.isActive()
    game.pump()
    assert ctl.request_open() is False and ctl.open() is False and ctl.loads["started"] == 1


def test_a_check_that_does_not_end_is_reported_not_waited_for_ever(game, monkeypatch):
    import game.engine1.controller as C
    monkeypatch.setattr(C, "JOIN_S", 0.05)
    game.gate.obeys = False
    start(game)
    game.ctl.dispose()
    assert [e for e in game.ctl.dispose_errors if e.startswith("load:")]
    game.gate.go.set()
    game.pump(lambda: not ours())
    assert game.closed == game.gate.made  # its thread still closes what it opened


class Clock:
    """Stands in for the controller's ``time``: it only moves when a check is waited for."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.perf_counter = time.perf_counter

    def monotonic(self) -> float:
        return self.now


class Slow:
    """A called-off check whose thread ends ``ends`` seconds after the game began to end."""

    def __init__(self, clock: Clock, name: str, ends: float) -> None:
        self.clock, self.ends, self.waits = clock, clock.now + ends, []
        self.thread = SimpleNamespace(name=name)

    def join(self, timeout=None) -> bool:
        assert timeout is not None and timeout >= 0.0  # never without a limit
        self.waits.append(timeout)
        self.clock.now = max(self.clock.now, min(self.ends, self.clock.now + timeout))
        return self.clock.now >= self.ends


@pytest.mark.parametrize("ends, total, unfinished", [
    ((7.0, 14.0), 10.0, ["b"]),  # R1 waited 14 s and said nothing: 10 s for each
    ((14.0, 7.0), 10.0, ["a"]),  # the second one ended in time: not blamed for the first one's wait
    ((11.0, 12.0, 13.0), 10.0, ["a", "b", "c"]),
    ((3.0, 5.0, 9.5), 9.5, []),
    ((7.0,), 7.0, []),
    ((14.0,), 10.0, ["a"]),
    ((), 0.0, []),
])
def test_all_called_off_checks_share_one_deadline(game, monkeypatch, ends, total, unfinished):
    import game.engine1.controller as C
    assert C.JOIN_S == 10.0
    clock = Clock()
    monkeypatch.setattr(C, "time", clock)
    loads = [Slow(clock, n, e) for n, e in zip("abc", ends)]
    game.ctl._ending = list(loads)
    game.ctl.dispose()
    assert clock.now - 1000.0 == total
    assert [len(x.waits) for x in loads] == [1] * len(loads)  # each one looked at, also after the deadline
    spent = 0.0
    for x, e in zip(loads, ends):
        assert x.waits == [C.JOIN_S - spent]  # only what is left
        spent = max(spent, min(e, C.JOIN_S))
    errors = game.ctl.dispose_errors
    assert len(errors) == bool(unfinished)
    if unfinished:
        assert errors[0].startswith("load:") and errors[0].endswith(": " + ", ".join(unfinished))
        assert f"{len(ends)}개 중 {len(unfinished)}개" in errors[0]


def test_two_checks_that_outlive_the_game_keep_their_files_to_themselves(game, monkeypatch):
    """Real threads: one cancelled earlier, one running when the game ends, neither notices. The game goes on ending;
    each thread later closes what it opened, once, and nothing of either reaches the window."""
    import game.engine1.controller as C
    import game.engine1.sky_load as SL
    monkeypatch.setattr(C, "JOIN_S", 0.05)
    waits: list = []
    join = SL.SourceLoad.join
    monkeypatch.setattr(SL.SourceLoad, "join", lambda self, t=None: (waits.append(t), join(self, t))[1])
    ctl, first = game.ctl, game.gate
    first.obeys = False
    start(game)
    ctl.cancel_load()
    game.gate = second = Gate(obeys=False)
    start(game)
    names = [t.name for t in threading.enumerate() if t.name.startswith("engine1-sky-load")]
    assert len(set(names)) == 2
    status = game.win._lbl_status.text()
    waits.clear()
    released: list = []
    ctl.source = object()  # a source of the controller's own: still released, after the wait gave up
    monkeypatch.setattr(D, "release_source", released.append)
    kept = ctl.source
    ctl.dispose()
    ctl.dispose()
    assert len(waits) == 2 and 0.0 < waits[0] <= 0.05 and 0.0 <= waits[1] < 0.05  # not 0.05 twice
    assert len(ctl.dispose_errors) == 1 and all(n in ctl.dispose_errors[0] for n in names)
    assert sorted(ours()) == sorted(names)  # left alone, not killed
    assert ctl.disposed and ctl.page is None and ctl.pending is None and released == [kept]
    assert game.closed == []
    second.go.set()
    first.go.set()
    game.pump(lambda: not ours())
    assert sorted(map(id, game.closed)) == sorted(map(id, first.made + second.made)) and len(game.closed) == 2
    assert all(x.satellites.sky.closed for x in game.closed)
    assert ctl.page is None and ctl.counters["opened"] == 0 and game.win._lbl_status.text() == status
    assert len(ctl.dispose_errors) == 1


def overshooting(limit: float) -> list[float]:
    """Ten clock readings of a machine that has been up for days, for which (t + limit) - t is MORE than ``limit``: a
    monotonic clock counts from the start of the machine, and so large a number has no room for every digit."""
    out = []
    for k in range(18, 28):  # 3 days and up; the sum passes 2**k, where the steps between two numbers double
        t = 2.0 ** k - limit / 2
        while (t + limit) - t <= limit:
            t = math.nextafter(t, math.inf)
        out.append(t)
    return out


@pytest.mark.parametrize("limit", [0.05, 10.0])
@pytest.mark.parametrize("i", range(10))
def test_no_wait_is_longer_than_the_limit_whatever_the_clock_says(game, monkeypatch, limit, i):
    import game.engine1.controller as C
    monkeypatch.setattr(C, "JOIN_S", limit)
    clock = Clock()
    clock.now = start_s = overshooting(limit)[i]
    assert (start_s + limit) - start_s > limit
    monkeypatch.setattr(C, "time", clock)
    loads = [Slow(clock, n, e * limit) for n, e in zip("abc", (1.4, 0.7, 1.3))]
    game.ctl._ending = list(loads)
    game.ctl.dispose()
    assert loads[0].waits == [limit]  # exactly the limit, not a rounding error more
    assert loads[1].waits == loads[2].waits == [0.0]  # then nothing is left to wait for
    assert len(game.ctl.dispose_errors) == 1
    assert game.ctl.dispose_errors[0].endswith(": a, c") and "3개 중 2개" in game.ctl.dispose_errors[0]


def test_nothing_is_waited_for_once_the_deadline_has_passed(game, monkeypatch):
    import game.engine1.controller as C
    clock = Clock()
    clock.now = 600_000.0
    monkeypatch.setattr(C, "time", clock)
    loads = [Slow(clock, n, e) for n, e in zip("abc", (40.0, 20.0, 50.0))]
    monkeypatch.setattr(game.ctl, "cancel_load", lambda quiet=False: setattr(clock, "now", clock.now + 30.0))
    game.ctl._ending = list(loads)
    game.ctl.dispose()
    assert [x.waits for x in loads] == [[0.0]] * 3 and clock.now == 600_030.0  # looked at, never waited for
    assert len(game.ctl.dispose_errors) == 1 and game.ctl.dispose_errors[0].endswith(": a, c")  # b had ended


@pytest.mark.parametrize("origin", [2.0 ** 19 + 1e5 * i for i in range(10)])
def test_three_real_checks_on_a_machine_that_has_been_up_for_days(game, monkeypatch, origin):
    """The clock of the Windows report: about 6 to 17 days after the start of the machine, moving in 1/64 s steps."""
    import game.engine1.controller as C
    import game.engine1.sky_load as SL
    t0 = time.monotonic()
    clock = SimpleNamespace(perf_counter=time.perf_counter,
                            monotonic=lambda: origin + math.floor((time.monotonic() - t0) * 64.0) / 64.0)
    assert (origin + 0.05) - origin > 0.05
    monkeypatch.setattr(C, "time", clock)
    monkeypatch.setattr(C, "JOIN_S", 0.05)
    waits: list = []
    join = SL.SourceLoad.join
    monkeypatch.setattr(SL.SourceLoad, "join", lambda self, t=None: (waits.append(t), join(self, t))[1])
    gates = []
    for i in range(3):
        game.gate = Gate(obeys=False)
        gates.append(game.gate)
        start(game)
        if i < 2:
            game.ctl.cancel_load()
    names = sorted(ours())
    assert len(set(names)) == 3
    waits.clear()
    game.ctl.dispose()
    assert len(waits) == 3 and 0.0 < waits[0] <= 0.05 and all(0.0 <= w < 0.05 for w in waits[1:])
    assert len(game.ctl.dispose_errors) == 1 and all(n in game.ctl.dispose_errors[0] for n in names)
    assert sorted(ours()) == names and game.closed == []  # left alone, still the owners of their files
    for g in reversed(gates):
        g.go.set()
    game.pump(lambda: not ours())
    assert sorted(map(id, game.closed)) == sorted(id(g.made[0]) for g in gates)
    assert game.ctl.page is None and game.ctl.counters["opened"] == 0


def test_an_unexpected_error_is_shown_and_can_be_tried_again(game):
    ctl = game.ctl
    game.gate.error = RuntimeError("disk gone")
    start(game)
    finish(game)
    assert ctl.page is None and ctl.counters["failed"] == 1 and "disk gone" in game.win._lbl_status.text()
    assert game.win._view_stack.currentWidget() is game.win.first
    game.gate = Gate()
    start(game)
    finish(game)
    assert ctl.page is not None
    game.pump(game.idle)


def test_failed_files_open_the_same_labelled_schematic(game):
    ctl = game.ctl
    bad = D.SkySource(None, "why", files=())
    game.gate.load = lambda control=None: (game.gate.started.set(), bad)[1]
    start(game)
    game.pump(lambda: ctl.page is not None)
    from game.engine1.session import ExploreSession
    old = ExploreSession(None, 0, source=bad, start_year=2035)  # as #55 made it, in the window's thread
    assert ctl.session.dated is old.dated is False and ctl.session.sky_report() == old.sky_report()
    game.pump(game.idle)


def test_a_changed_file_makes_the_next_opening_check_again(game, monkeypatch, tmp_path):
    ctl = game.ctl
    start(game)
    finish(game)
    ctl.close()
    old, session = ctl.source, ctl.session
    monkeypatch.setattr(D, "source_unchanged", lambda s: s is not old)
    game.gate = Gate()
    start(game)
    assert game.closed == [old] and old.satellites.sky.closed and ctl.source is None and ctl.page is None
    assert ctl.pending is not None
    finish(game)
    assert ctl.source is game.gate.made[0] and ctl.session is not session and ctl.page is not None
    game.pump(game.idle)


def test_without_a_kernel_folder_everything_happens_in_the_call(game, monkeypatch):
    monkeypatch.delenv("EARTHTOSPACE_SKY_KERNEL_DIR")
    game.ctl.action.trigger()
    assert game.ctl.page is not None and game.load_threads == [game.gui] and game.ctl.loads["started"] == 0


def test_a_detail_view_keeps_the_entry_closed(game):
    game.win._detail_view = object()
    game.ctl.action.trigger()
    assert game.ctl.page is None and game.ctl.load is None and "상세 지도" in game.win._lbl_status.text()


def test_the_same_positions_from_both_ways_of_loading(files):
    """One thread as before, three hash workers in a background thread as now: bit-identical states."""
    x = SourceLoad(lambda c: ext(files, control=c, hash_workers=3), lambda s: s.close()).start()
    assert x.join(LIMIT) and x.error == ""
    new = x.take()
    with ext(files) as old, new:
        for jd in (2391644.5, 2435839.5, 2464328.5):
            a, b = old.snapshot(et_of(jd)), new.snapshot(et_of(jd))
            assert sorted(a) == sorted(b) and len(a) == 32
            for k in a:
                for f in dataclasses.fields(a[k]):
                    u, v = getattr(a[k], f.name), getattr(b[k], f.name)
                    assert (u.tobytes() == v.tobytes()) if isinstance(u, np.ndarray) else u == v, (k, f.name)


# ------------------------------------------------------------------ the real window, with the common shutdown fix
@pytest.fixture(scope="module")
def ended_while_checking(tmp_path_factory):
    """tests/app_shutdown_probe.py: the real MainWindow and exec(), one process per case, SYNTHETIC file check."""
    folder = tmp_path_factory.mktemp("no_files_here")
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARTHTOSPACE_")}
    env |= {"QT_QPA_PLATFORM": "offscreen", "EARTHTOSPACE_ENGINE1": "1", "EARTHTOSPACE_SKY_KERNEL_DIR": str(folder)}

    def run(case):
        r = subprocess.run([sys.executable, str(ROOT / "tests" / "app_shutdown_probe.py"), case[0], "--check", case[1]],
                           cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=400)
        line = next((x for x in r.stdout.splitlines() if x.startswith("REPORT")), "REPORT{}")
        return {"code": r.returncode, "err": r.stderr[-1500:], **json.loads(line[6:])}
    with ThreadPoolExecutor(3) as pool:
        return dict(zip(ENDS, pool.map(run, ENDS)))


ROOT = Path(__file__).resolve().parents[1]
ENDS = [(end, check) for end in ("close", "quit_hidden", "exit3") for check in ("pending", "late", "cancelled")]


@pytest.mark.parametrize("case", ENDS, ids="-".join)
def test_the_real_game_ends_cleanly_while_the_files_are_checked(ended_while_checking, case):
    got = ended_while_checking[case]
    assert got["code"] == (3 if case[0] == "exit3" else 0) and "QThread" not in got["err"], got
    assert got["thread_running_after_exec"] is False and got["engine1_disposed"] is True, got
    assert got["check"] == {"opened": 1, "closed": 1, "errors": [], "threads": []}, got
    assert got["close_events"] == (1 if case[0] == "close" else 0) and got["notes"] == [], got
