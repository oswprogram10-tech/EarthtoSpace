"""Wires the engine 1.0 explore page into a running MainWindow without changing the window's own code.

Hooks used (read-only towards the game): win.menuBar() (one action), win._view_stack (one extra page while
exploring), win.layer_unlocked(), win.current_diff.render_frame.week, win.scenario_meta.start_year,
win.worker.read_snapshot() (labels and built structures of site regions), win.worker.load_finished (another game was
loaded: read all of it again) and win._lbl_status. It never sends a Command and never writes the
simulation, a save or a setting.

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

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer

from game.renderer.picking import VIEW_LAYER_SOLAR

from .nav import BODY, View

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
        act.triggered.connect(self.open)
        self.action = act
        self.stack.currentChanged.connect(self._on_page_changed)
        self.source = None  # dated sky, verified once at the first opening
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

    # ------------------------------------------------------------------ page
    def open(self) -> bool:
        if self.disposed:
            return False
        if self.page is not None:
            self.stack.setCurrentWidget(self.page)
            return True
        if getattr(self.win, "_detail_view", None) is not None:
            self._status("엔진 1.0 탐색은 상세 지도를 닫은 뒤 열 수 있습니다")
            return False
        try:
            from .session import ExploreSession
            from .widget import Engine1Page

            if self.session is None:
                from .adapters.dated_sky import load_source

                self.source = self.source or load_source()
                self.session = ExploreSession(self._snapshot(), self._week(), source=self.source,
                                              start_year=self._start_year())
            else:  # cameras and loaded assets stay; game labels/structures and week are read again
                self.session.refresh(self._snapshot(), self._week(), self._start_year())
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
        self._status("엔진 1.0 탐색(시험) — 표시 전용, 게임 데이터 변화 없음 · 눌러서 이동, Esc 뒤로")
        return True

    def close(self, quiet: bool = False) -> None:
        page = self.page
        if page is None:
            return
        self.page = None
        page.release()
        if self.stack.currentWidget() is page:
            back = self.came_from if (self.came_from is not None and self.stack.indexOf(self.came_from) >= 0) else None
            if back is not None:
                self.stack.setCurrentWidget(back)
            elif self.stack.count() > 1:
                self.stack.setCurrentIndex(0)
        self.stack.removeWidget(page)
        page.deleteLater()
        self.counters["closed"] += 1
        if not quiet:
            self._status("엔진 1.0 탐색을 닫고 이전 화면으로 돌아왔습니다")

    def _on_page_changed(self, _index: int) -> None:
        if self.page is not None and self.stack.currentWidget() is not self.page:
            self.close(quiet=True)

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

        def release_kernels() -> None:
            if self.source is not None:  # satellite kernels (switch on only): Windows can then replace them
                from .adapters.dated_sky import release_source

                release_source(self.source)

        def drop_page() -> None:  # close() could not finish: the page must still give its GPU resources back
            page, self.page = self.page, None
            if page is not None:
                page.release()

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
