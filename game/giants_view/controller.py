"""Wires the giants view into a running MainWindow without changing the window's own code.

Hooks used (all read-only towards the game): win.viewport (zoom/pan via view_transform(), its last painted
node positions, an event filter and one transparent child widget), win._view_stack (one extra page while
observing), win.layer_unlocked(), win.current_diff.render_frame.week and win._lbl_status for messages.
"""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication

from game.renderer.picking import VIEW_LAYER_SOLAR, pick_node

from .overlay import FailureNotice, SolarMarksOverlay, mark_positions, solar_centre_scale
from .spec import load_spec

ROOT = Path(__file__).resolve().parents[2]
MOON_CATALOG = ROOT / "assets" / "maps" / "provinces" / "catalog.json"


def _viewport_layer(vp) -> int:
    # SpaceViewportWidget keeps its active layer privately (set_layer); read here only, never written.
    return int(getattr(vp, "_view_layer", -1))


class GiantsController(QObject):
    def __init__(self, win, mode: str) -> None:
        super().__init__(win)
        self.win, self.mode = win, mode
        self.spec = load_spec()
        self.viewport = win.viewport
        self.stack = getattr(win, "_view_stack", None)
        if self.stack is None or self.stack.indexOf(self.viewport) < 0:
            raise RuntimeError("창에 우주 화면 페이지가 없습니다")
        self.page = None
        self.counters = {"opened": 0, "closed": 0, "failed": 0, "clicks_consumed": 0}
        self.last_error = ""
        self._moons = self._read_moon_titles()
        self.overlay = SolarMarksOverlay(self.viewport, self)
        self.overlay.show()
        self.notice = FailureNotice(self.viewport)
        self.viewport.installEventFilter(self)
        self.stack.currentChanged.connect(self._on_page_changed)

    # ------------------------------------------------------------------ solar view
    def solar_active(self) -> bool:
        w = self.win
        return (self.page is None and w.current_diff is not None and self.stack.currentWidget() is self.viewport
                and _viewport_layer(self.viewport) == VIEW_LAYER_SOLAR and w.layer_unlocked(VIEW_LAYER_SOLAR))

    def centre_scale(self) -> tuple[float, float, float]:
        z, px, py = self.viewport.view_transform()
        return solar_centre_scale(self.viewport.width(), self.viewport.height(), z, px, py)

    def marks(self) -> list[tuple[str, float, float]]:
        d = self.win.current_diff
        week = int(d.render_frame.week) if d is not None else 0
        return mark_positions(self.spec, week, *self.centre_scale())

    def hit(self, x: float, y: float) -> str | None:
        """The giant under (x, y), or None. A game node under the cursor always wins (its click is untouched)."""
        lp = getattr(self.viewport, "last_paint", None)
        if lp is not None and pick_node(list(lp[2]), x, y) is not None:
            return None
        r = float(self.spec["solar_markers"]["hit_radius_px"])
        best, best_d = None, r * r
        for key, mx, my in self.marks():
            d = (mx - x) ** 2 + (my - y) ** 2
            if d <= best_d:
                best, best_d = key, d
        return best

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 - Qt API
        if obj is self.viewport:
            t = ev.type()
            if t == QEvent.Type.Resize:
                self.overlay.setGeometry(self.viewport.rect())
                if self.notice.isVisible():
                    self.notice.place()
            elif t == QEvent.Type.Paint:
                self.overlay.update()
                if self.notice.isVisible() and _viewport_layer(self.viewport) != VIEW_LAYER_SOLAR:
                    self.notice.hide()
            elif t == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton and self.solar_active():
                key = self.hit(ev.position().x(), ev.position().y())
                if key is not None:
                    self.counters["clicks_consumed"] += 1
                    self.open(key)
                    return True
        return False

    # ------------------------------------------------------------------ observation page
    def _read_moon_titles(self) -> dict[str, str]:
        try:
            return {k: r["title"] for k, r in json.loads(MOON_CATALOG.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def existing_info(self, key: str) -> str:
        """What the game already has about this body (read-only): its moons' surface maps. No facilities exist
        around the giants in any scenario, so none are listed or drawn."""
        names = [self._moons[m] for m in self.spec["bodies"][key]["moons_with_surface_maps"] if m in self._moons]
        if not names:
            return "이 천체 주변에 게임 거점·궤도 시설이 없습니다."
        return f"위성 지표 지도(천체 지표 F8): {'·'.join(names)}   ·   이 천체 주변에 게임 거점·궤도 시설이 없습니다."

    def _status(self, text: str) -> None:
        lbl = getattr(self.win, "_lbl_status", None)
        if lbl is not None:
            lbl.setText(text)

    def open(self, key: str) -> bool:
        if self.page is not None:
            self.page.show_body(key)
            return True
        if not self.solar_active():
            self._status("거대행성 관측은 태양계 화면에서만 열 수 있습니다")
            return False
        try:
            from .view import GiantObservePage

            page = GiantObservePage(self.spec, key, self.mode, self.existing_info)
        except Exception as exc:  # noqa: BLE001 - loading failed: stay on the solar view
            self._fail(f"{type(exc).__name__}: {exc}")
            return False
        page.exit_requested.connect(self.close)
        page.body_changed.connect(lambda k, p=page: self._on_body_changed(p, k))
        page.failed.connect(lambda m, p=page: self._on_page_failed(p, m))
        self.page = page
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        self.notice.hide()
        page.setFocus(Qt.FocusReason.OtherFocusReason)
        self.counters["opened"] += 1
        self._status(self._observing_text(key))
        return True

    def _observing_text(self, key: str) -> str:
        return f"{self.spec['bodies'][key]['name_ko']} 확대 관측(시험) — 표시 전용, 게임 데이터 변화 없음"

    def _on_body_changed(self, page, key: str) -> None:
        # R2: the status line follows the body shown now (it kept the first body's name before)
        if page is self.page:
            self._status(self._observing_text(key))

    def _on_page_failed(self, page, message: str) -> None:
        if page is not self.page:
            return
        self._fail(message)

    def _fail(self, message: str) -> None:
        self.counters["failed"] += 1
        self.last_error = message
        self.close(quiet=True)
        # R2: the way back first, short, so a cut status bar still shows it; the wrapped notice holds the rest
        if self.mode == "low":
            self._status("거대행성 관측 실패 · 태양계 화면으로 돌아옴")
            how = "다시 열어 보거나 게임을 다시 실행하세요."
        else:
            self._status("거대행성 관측 실패 · 저사양: EARTHTOSPACE_GIANTS_VIEW=low")
            how = "저사양으로 보기: EARTHTOSPACE_GIANTS_VIEW=low 로 게임을 다시 실행하세요."
        self.notice.show_message(
            "거대행성 관측을 시작하지 못해 태양계 화면으로 돌아왔습니다.\n"
            f"{how}\n"
            "게임 데이터는 바뀌지 않았습니다.\n"
            f"원인: {message[:200]}")

    def close(self, quiet: bool = False) -> None:
        page = self.page
        if page is None:
            return
        self.page = None
        page.release()
        if self.stack.currentWidget() is page:
            self.stack.setCurrentWidget(self.viewport)
        self.stack.removeWidget(page)
        page.deleteLater()
        self.counters["closed"] += 1
        self.overlay.update()
        if not quiet:
            self._status("태양계 화면으로 돌아왔습니다")

    def _on_page_changed(self, _index: int) -> None:
        # a layer button (or anything else) showed another page while observing: leave and free the page
        if self.page is not None and self.stack.currentWidget() is not self.page:
            self.close(quiet=True)

    def dispose(self) -> None:
        self.close(quiet=True)
        self.viewport.removeEventFilter(self)
        self.notice.hide()
        self.notice.deleteLater()
        self.overlay.hide()
        self.overlay.deleteLater()
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
