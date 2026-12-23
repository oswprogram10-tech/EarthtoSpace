"""Wires the engine 1.0 explore page into a running MainWindow without changing the window's own code.

Hooks used (read-only towards the game): win.menuBar() (one action), win._view_stack (one extra page while
exploring), win.layer_unlocked(), win.current_diff.render_frame.week, win.scenario_meta.start_year,
win.worker.read_snapshot() (labels and built structures of site regions), win.worker.load_finished (another game was
loaded: read all of it again) and win._lbl_status. It never sends a Command and never writes the
simulation, a save or a setting.

First opening (S32 cold open R1): the menu entry checks the kernel files (gigabytes with the satellites) in one
background thread (sky_load.SourceLoad) behind a page that draws no sky at all (pending.PendingPage). The window
only polls it; when the check is over, the explore page is made in the window's thread from the game's week, start
year and view of that moment. Cancel, another view, or the end of the game calls the check off: nothing of it
arrives later. A file that differs from the one checked (its id: size, time, file number) makes the next opening
check everything again.

Lifetime: ``dispose()`` runs once, before the Qt event loop returns, whichever way the game ends: the application's
aboutToQuit (emitted inside exec() before it returns: window closed, menu quit, QApplication.exit(code) after an
error) and the window's own accepted close (its Close event followed by its hide). It closes the page (the GPU
resources are released exactly once, by the page) and the satellite kernels (through the dated sky adapter: no mapping
stays, so Windows can rename or replace the files). It is idempotent and re-entrant; a step that fails is recorded
in ``dispose_errors`` and the next steps still run. No code of the window or of build/m2_app.py is changed.

Entry respects the existing navigation: opened from the globe page the path starts at Earth; with the solar
view still locked (early eras) the overview is skipped and "뒤로" from Earth leaves the page. Closing returns to
the page it was opened from. Where an asset is missing the existing view takes over (globe / 천체 지표 /
the solar view, where the giant-planet observation is entered).
"""

from __future__ import annotations

import time

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer

from game.renderer.picking import VIEW_LAYER_SOLAR

from .nav import BODY, View

POLL_MS = 30  # how often the window looks at a background check
JOIN_S = 10.0  # longest wait for ALL cancelled checks together when the game ends (normally one file read)
VIEW_LAYER_GLOBE = 100  # game.ui.main_window.VIEW_LAYER_GLOBE (not imported: the window module is heavy)


class Engine1Controller(QObject):
    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self.stack = getattr(win, "_view_stack", None)
        if self.stack is None:
            raise RuntimeError("창에 화면 페이지 묶음이 없습니다")
        self.page = None
        self.session = None
        self.came_from = None
        self.counters = {"opened": 0, "closed": 0, "failed": 0, "legacy": 0}
        self.last_error = ""
        self.last_legacy = ""
        act = win.menuBar().addAction("엔진 1.0 탐색(시험)")
        act.setObjectName("engine1_explore")
        act.setShortcut("F9")
        act.setToolTip("태양계 → 지구 → 달 → 섀클턴 상세 (표시 전용) · F9")
        act.triggered.connect(self.request_open)
        self.action = act
        self.stack.currentChanged.connect(self._on_page_changed)
        self.source = None  # dated sky, verified at the first opening and again when a file has changed
        self.pending = None  # PendingPage while the files are checked in the background
        self.load = None  # the SourceLoad behind it
        self._ending: list = []  # cancelled loads whose thread has not ended yet
        self._load_t0 = 0.0
        self.loads = {"started": 0, "finished": 0, "cancelled": 0}
        self.open_report: dict = {}  # times of the last opening, ms (tools and reports only)
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._poll_load)
        self._loads = getattr(getattr(win, "worker", None), "load_finished", None)
        if self._loads is not None:
            self._loads.connect(self._on_game_loaded)
        self.disposed = False
        self.dispose_errors: list[str] = []
        self._closing = False  # between the window's Close event and its hide (an ignored close never hides)
        self._app = QCoreApplication.instance()
        if self._app is not None:
            self._app.aboutToQuit.connect(self.dispose)
        win.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt name
        """The window's accepted close: Close, then (same call) a non-spontaneous Hide. Never consumes an event."""
        if obj is self.win and not self.disposed:
            kind = event.type()
            if kind == QEvent.Type.Close:
                self._closing = True
                QTimer.singleShot(0, self._close_settled)
            elif kind == QEvent.Type.Hide and self._closing and not event.spontaneous():
                self._closing = False
                self.dispose()
        return False

    def _close_settled(self) -> None:
        self._closing = False  # the close was ignored (no hide followed): keep everything

    # ------------------------------------------------------------------ game reads
    def _week(self) -> int:
        d = getattr(self.win, "current_diff", None)
        return int(d.render_frame.week) if d is not None else 0

    def _start_year(self) -> int:
        """0 = unknown (the explore page then shows the schematic)."""
        return int(getattr(getattr(self.win, "scenario_meta", None), "start_year", 0) or 0)

    def _on_game_loaded(self, _diff=None) -> None:
        if self.session is None:
            return
        self.session.refresh(self._snapshot(), self._week(), self._start_year())
        if self.page is None:
            return
        if self.page.min_depth == 0 and not self.solar_unlocked():
            self.close(quiet=True)
            self._status("불러온 게임은 태양계 화면이 아직 잠겨 있어 엔진 1.0 탐색을 닫았습니다")
            return
        self.page.game_changed()

    def _snapshot(self):
        try:
            return self.win.worker.read_snapshot()
        except Exception:  # noqa: BLE001 - labels and structures are optional
            return None

    def _status(self, text: str) -> None:
        lbl = getattr(self.win, "_lbl_status", None)
        if lbl is not None:
            lbl.setText(text)

    def solar_unlocked(self) -> bool:
        try:
            return bool(self.win.layer_unlocked(VIEW_LAYER_SOLAR))
        except Exception:  # noqa: BLE001
            return True

    # ------------------------------------------------------------------ checking the files in the background
    def request_open(self) -> bool:
        """The menu entry (F9). When kernel files have to be checked first, that runs in a thread behind a "checking"
        page and the explore page opens once it is over; in every other case this is ``open()``."""
        if self.disposed:
            return False
        if self.load is not None:
            self.stack.setCurrentWidget(self.pending)
            return True
        if self.page is not None or getattr(self.win, "_detail_view", None) is not None:
            return self.open()
        try:
            from .adapters import dated_sky as D

            self._drop_changed_source()
            if self.source is not None or not D.kernels_named():
                return self.open()
            from .pending import PendingPage
            from .sky_load import SourceLoad

            load = SourceLoad(lambda control: D.load_source(control=control), D.release_source,
                              f"engine1-sky-load-{self.loads['started'] + 1}").start()
        except Exception as exc:  # noqa: BLE001 - stay where we are
            self._fail(f"{type(exc).__name__}: {exc}")
            return False
        self.load, self._load_t0 = load, time.monotonic()
        self.loads["started"] += 1
        self.came_from = self.stack.currentWidget()
        self.pending = page = PendingPage()
        page.cancel_requested.connect(self.cancel_load)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        page.setFocus(Qt.FocusReason.OtherFocusReason)
        self._status("엔진 1.0 탐색(시험) — 천체력 파일을 확인하는 중 · Esc 취소")
        self._poll.start()
        return True

    def _poll_load(self) -> None:
        self._ending = [x for x in self._ending if not x.join(0)]
        load = self.load
        if load is None:
            if not self._ending:
                self._poll.stop()
            return
        if not load.finished:
            self.pending.show_progress(*load.control.progress(), time.monotonic() - self._load_t0)
            return
        source, error = load.take(), load.error
        self.load = None
        self._ending.append(load)
        self.loads["finished"] += 1
        report = {"check_ms": (time.monotonic() - self._load_t0) * 1000.0, "files": list(load.control.timings)}
        self.open_report = {}
        self._leave_pending()  # back to where the player came from: _show() starts from there, in this same call
        if source is None:
            self._fail(error or "천체력 자료를 확인하지 못했습니다")
            return
        self.source = source
        self._show()
        self.open_report = {**report, **self.open_report}

    def cancel_load(self, quiet: bool = False) -> None:
        """Call the check off: its files are closed by its own thread, and nothing of it reaches the window later."""
        load, self.load = self.load, None
        if load is None:
            return
        load.cancel()
        self._ending.append(load)
        self.loads["cancelled"] += 1
        self._leave_pending()
        if not quiet:
            self._status("천체력 확인을 취소하고 이전 화면으로 돌아왔습니다 · 다시 열면 처음부터 확인합니다")

    def _leave_pending(self) -> None:
        page, self.pending = self.pending, None
        if page is None:
            return
        self._leave(page)

    def _drop_changed_source(self) -> None:
        """A checked file was changed, replaced or removed (or a missing one appeared): nothing read from it is used
        again. The next opening checks every file from its first byte."""
        if self.page is None and self.source is not None:
            from .adapters.dated_sky import release_source, source_unchanged

            if not source_unchanged(self.source):
                old, self.source, self.session = self.source, None, None
                release_source(old)

    def _leave(self, page) -> None:
        """Take ``page`` out of the window; when it is the one shown, go back to where it was opened from."""
        if self.stack.currentWidget() is page:
            back = self.came_from if (self.came_from is not None and self.stack.indexOf(self.came_from) >= 0) else None
            if back is not None:
                self.stack.setCurrentWidget(back)
            elif self.stack.count() > 1:
                self.stack.setCurrentIndex(0)
        self.stack.removeWidget(page)
        page.deleteLater()

    # ------------------------------------------------------------------ page
    def open(self) -> bool:
        """Open the page in this call. Files not checked yet are checked here, and the window waits for it: the menu
        entry goes through ``request_open`` instead."""
        if self.disposed:
            return False
        if self.load is not None:
            return self.request_open()
        self._drop_changed_source()
        return self._show()

    def _show(self) -> bool:
        if self.page is not None:
            self.stack.setCurrentWidget(self.page)
            return True
        if getattr(self.win, "_detail_view", None) is not None:
            self._status("엔진 1.0 탐색은 상세 지도를 닫은 뒤 열 수 있습니다")
            return False
        try:
            t0 = time.perf_counter()
            from .session import ExploreSession
            from .widget import Engine1Page

            if self.session is None:
                from .adapters.dated_sky import load_source

                self.source = self.source or load_source()
                self.session = ExploreSession(self._snapshot(), self._week(), source=self.source,
                                              start_year=self._start_year())
            else:  # cameras and loaded assets stay; game labels/structures and week are read again
                self.session.refresh(self._snapshot(), self._week(), self._start_year())
            t1 = time.perf_counter()
            self.came_from = self.stack.currentWidget()
            from_globe = self.came_from is not None and self.came_from is getattr(self.win, "globe", None)
            solar = self.solar_unlocked()
            earth = View(BODY, self.session.spec.get("home_body", "earth"))
            self.session.reset_path((earth,) if (from_globe or not solar) else ())
            page = Engine1Page(self.session, min_depth=0 if solar else 1, week_fn=self._week, year_fn=self._start_year)
        except Exception as exc:  # noqa: BLE001 - loading failed: stay where we are
            self._fail(f"{type(exc).__name__}: {exc}")
            return False
        page.exit_requested.connect(self.close)
        page.failed.connect(lambda m, p=page: p is self.page and self._fail(m))
        page.legacy_requested.connect(self._on_legacy)
        page.view_changed.connect(lambda text, p=page: p is self.page and self._status(f"엔진 1.0 탐색(시험) · {text}"))
        self.page = page
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        page.setFocus(Qt.FocusReason.OtherFocusReason)
        self.counters["opened"] += 1
        self.open_report = {"session_ms": (t1 - t0) * 1000.0, "page_ms": (time.perf_counter() - t1) * 1000.0}
        self._status("엔진 1.0 탐색(시험) — 표시 전용, 게임 데이터 변화 없음 · 눌러서 이동, Esc 뒤로")
        return True

    def close(self, quiet: bool = False) -> None:
        page = self.page
        if page is None:
            return
        self.page = None
        page.release()
        self._leave(page)
        self.counters["closed"] += 1
        if not quiet:
            self._status("엔진 1.0 탐색을 닫고 이전 화면으로 돌아왔습니다")

    def _on_page_changed(self, _index: int) -> None:
        if self.page is not None and self.stack.currentWidget() is not self.page:
            self.close(quiet=True)
        if self.load is not None and self.stack.currentWidget() is not self.pending:
            self.cancel_load(quiet=True)  # another view was opened: its own status text stays

    def _fail(self, message: str) -> None:
        self.counters["failed"] += 1
        self.last_error = message
        self.close(quiet=True)
        self._status(f"엔진 1.0 탐색 실패 · 이전 화면으로 돌아옴 · {message[:160]}")

    # ------------------------------------------------------------------ hand-back to the existing views
    def _on_legacy(self, key: str) -> None:
        sc = self.session.scene if self.session is not None else None
        target = ""
        if sc is not None:
            if key in sc.bodies:
                target = sc.bodies[key].legacy or ""
            elif key in sc.sites:
                target = sc.sites[key].legacy if hasattr(sc.sites[key], "legacy") else ""
        self.counters["legacy"] += 1
        self.last_legacy = target or key
        if sc is not None and key in sc.sites and self.page is not None:  # a site detail: step back, stay here
            self.page.go_back()
            self._status(f"{self.session.label(View('site', key))} 상세 자료가 없어 한 단계 돌아왔습니다")
            return
        self.close(quiet=True)
        win = self.win
        if target == "globe" and hasattr(win, "switch_layer"):
            win.switch_layer(VIEW_LAYER_GLOBE)
            self._status("엔진 1.0 자산이 없어 기존 지구본으로 돌아왔습니다")
        elif target.startswith("surface_hub") and getattr(win, "surface_action", None) is not None:
            win.surface_action.trigger()
            self._status("엔진 1.0 자산이 없어 기존 천체 지표를 열었습니다")
        elif target.startswith("giants:") and hasattr(win, "switch_layer"):
            # the giant-planet observation is its own optional package: open its entry view, the user picks there
            win.switch_layer(VIEW_LAYER_SOLAR)
            self._status("엔진 1.0 자산이 없어 태양계 화면으로 돌아왔습니다 · 기존 거대행성 관측은 그 행성 표시를 누르세요")
        else:
            self._status(f"엔진 1.0 자산이 없어 이전 화면으로 돌아왔습니다 ({target or key})")

    def dispose(self) -> None:
        """Close the page and release the satellite kernels, once. Safe to call again and from inside itself."""
        if self.disposed:
            return
        self.disposed = True
        self._closing = False

        def step(name, fn) -> None:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - quitting goes on; the next steps (the kernels) still run
                self.dispose_errors.append(f"{name}: {type(exc).__name__}: {exc}")

        def end_loads() -> None:
            deadline = time.monotonic() + JOIN_S  # one for all of them: each wait gets only what is left of it
            self._poll.stop()
            self.cancel_load(quiet=True)
            loads, self._ending = self._ending, []
            # min: on a machine up for days (t + 0.05) - t can come out a rounding error above 0.05
            left = [x.thread.name for x in loads
                    if not x.join(min(JOIN_S, max(0.0, deadline - time.monotonic())))]
            if left:  # not killed: such a thread still owns its files and closes them itself when its read returns
                raise RuntimeError(f"천체력 확인 작업 {len(loads)}개 중 {len(left)}개가 {JOIN_S:g}초 안에 끝나지 않음: "
                                   + ", ".join(left))

        def release_kernels() -> None:
            if self.source is not None:  # satellite kernels (switch on only): Windows can then replace them
                from .adapters.dated_sky import release_source

                release_source(self.source)

        def drop_page() -> None:  # close() could not finish: the page must still give its GPU resources back
            page, self.page = self.page, None
            if page is not None:
                page.release()

        step("load", end_loads)
        step("page", lambda: self.close(quiet=True))
        step("page", drop_page)
        step("kernels", release_kernels)
        step("window", lambda: self.win.removeEventFilter(self))
        if self._app is not None:
            step("quit", lambda: self._app.aboutToQuit.disconnect(self.dispose))
        step("stack", lambda: self.stack.currentChanged.disconnect(self._on_page_changed))
        if self._loads is not None:
            step("loads", lambda: self._loads.disconnect(self._on_game_loaded))
        step("menu", lambda: self.win.menuBar().removeAction(self.action))
