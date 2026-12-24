"""Engine 1.0 explore page (Qt). Display only: reads the session, never the simulation.

Click a ring (or a button) to fly there; drag orbits the camera, the wheel moves it, Esc or "뒤로" goes one
level back, the breadcrumb jumps back several levels. The slider and "미리보기" move the display time only (hours
from the game's current week; the game clock, the economy and saves are untouched); the date strip says which real
date is shown, how far the HUD's 52-week label is from it, or why the picture is only a schematic. GL objects follow the M5-D R3 lifecycle (glcontext.GpuObjects): made in
initializeGL, released exactly once in the context that made them.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QMouseEvent, QPainter, QPen, QShortcut, QTextCursor, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSlider, QVBoxLayout, QWidget

from game.ui.elided_label import ElidedLabel

from .camera import OrbitState
from .glcontext import GpuObjects
from .nav import BODY, SITE, SYSTEM, View
from .session import HOUR_RANGE

DRAG_PX = 4.0
PLAY = ((0.0, "▶ 미리보기"), (6.0, "▶ 6시간/초"), (120.0, "▶▶ 5일/초"))  # preview hours per second. TODO(balance)


def device_size(widget) -> tuple[int, int]:
    """Size in device pixels of the framebuffer Qt makes for ``widget``: QSize * ratio rounds, like QOpenGLWidget does.
    (``int(width * ratio)`` cuts the fraction and left the last row/column undrawn at 125% scaling.)"""
    s = widget.size() * widget.devicePixelRatioF()
    return max(1, s.width()), max(1, s.height())


LABEL_GAP = 11  # logical px between a marker's centre and its name
MARK_R = 9.0  # logical px a marker's circle covers around its centre


def place_labels(marks, ascent: float, descent: float, w: float, h: float) -> list[tuple[float, float]]:
    """Text start (left, baseline) for every marker (x, y, text width) of a w x h surface, always inside it.

    A name stands right of its marker. Only where the edge would cut it, it moves: left of the marker, or above/below,
    whichever covers least of the other names and markers."""
    def inside(tx, base, tw):
        return max(0.0, min(tx, w - tw)), max(ascent, min(base, h - descent))

    def box(at, tw):
        return at[0], at[1] - ascent, at[0] + tw, at[1] + descent

    def cover(p, q):
        return max(0.0, min(p[2], q[2]) - max(p[0], q[0])) * max(0.0, min(p[3], q[3]) - max(p[1], q[1]))

    out: list = [None] * len(marks)
    taken = [(x - MARK_R, y - MARK_R, x + MARK_R, y + MARK_R) for x, y, _ in marks]
    moved = []
    for i, (x, y, tw) in enumerate(marks):
        if x + LABEL_GAP + tw <= w:
            out[i] = inside(x + LABEL_GAP, y + 5, tw)
            taken.append(box(out[i], tw))
        else:
            moved.append(i)
    line = ascent + descent
    for i in moved:
        x, y, tw = marks[i]
        left = x - LABEL_GAP - tw
        spots = [inside(tx, base, tw) for tx, base in (
            (left, y + 5), (w - tw, y - MARK_R - descent), (w - tw, y + MARK_R + ascent), (left, y + 5 - line), (left, y + 5 + line))]
        out[i] = min(spots, key=lambda at: sum(cover(box(at, tw), t) for t in taken))  # the first of equals
        taken.append(box(out[i], tw))
    return out


class _Labels(QWidget):
    """Marker names over the GL surface (transparent for the mouse)."""

    def __init__(self, gl: "Engine1GL") -> None:
        super().__init__(gl)
        self.gl = gl
        self.placed: list[tuple[str, float, float]] = []  # (name, left, right) of the last paint, logical px
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        fr = self.gl.last_frame
        if fr is None:
            return
        dpr = self.gl.devicePixelRatioF()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = QFont(self.font())
        f.setPointSizeF(max(8.0, f.pointSizeF()))
        p.setFont(f)
        fm = p.fontMetrics()
        marks = [(m.x / dpr, m.y / dpr, fm.horizontalAdvance(m.label)) for m in fr.markers]
        spots = place_labels(marks, fm.ascent(), fm.descent(), self.width(), self.height())
        self.placed = [(m.label, at[0], at[0] + k[2]) for m, k, at in zip(fr.markers, marks, spots)]
        for m, spot in zip(fr.markers, spots):
            at = QPointF(*spot)
            p.setPen(QPen(QColor(0, 0, 0, 200), 3))
            p.drawText(at, m.label)
            p.setPen(QColor(226, 236, 248))
            p.drawText(at, m.label)
        p.end()


class Engine1GL(QOpenGLWidget):
    gl_failed = Signal(str)
    picked = Signal(object)  # nav.View
    frame_drawn = Signal()

    def __init__(self, session, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.ctx = None
        self._gpu = GpuObjects()
        self.error = ""
        self.last_frame = None
        self.cpu_ms: list[float] = []
        self.gpu_ms: list[float] = []
        self._t0 = time.monotonic()
        self.clock = lambda: time.monotonic() - self._t0  # wall seconds (hops, sea animation)
        self._press = None
        self._drag = False
        self.labels = _Labels(self)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(False)

    @property
    def renderer(self):
        return self._gpu.renderer

    @property
    def gpu_releases(self) -> int:
        return self._gpu.releases

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self.labels.setGeometry(self.rect())

    def initializeGL(self) -> None:  # noqa: N802 - Qt API
        if self.error or self._gpu.renderer is not None:
            return
        try:
            import moderngl

            from .render import EngineRenderer

            self._gpu.adopt(self.context())
            self.ctx = moderngl.create_context(require=330)
            ses = self.session
            r = EngineRenderer(self.ctx, ses.assets, site_radius_m=lambda sid: ses.radii[sid])
            r.set_site_sizes(ses.halfs)
            self._gpu.renderer = r
        except Exception as exc:  # noqa: BLE001 - no GL 3.3: report once, draw nothing
            self._fail("초기화", exc)

    def _fail(self, stage: str, exc: Exception) -> None:
        self.error = f"{stage} 실패 — {type(exc).__name__}: {exc}"
        self.release_gpu()
        self.gl_failed.emit(self.error)

    def paintGL(self) -> None:  # noqa: N802 - Qt API
        r = self.renderer
        if r is None:
            return
        try:
            w, h = device_size(self)
            now = self.clock()
            t0 = time.perf_counter()
            fr = self.session.frame(now, w, h, anim_s=now)
            fbo = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
            r.render(fbo, (0, 0, w, h), fr)
            self.cpu_ms.append((time.perf_counter() - t0) * 1000.0)
            g = r.gpu_ms()
            if g is not None:
                self.gpu_ms.append(g)
            del self.cpu_ms[:-240], self.gpu_ms[:-240]
            self.last_frame = fr
        except Exception as exc:  # noqa: BLE001
            self._fail("그리기", exc)
            return
        self.labels.update()
        self.frame_drawn.emit()

    def release_gpu(self) -> None:
        self.ctx = None
        self._gpu.release()

    # ------------------------------------------------------------------ input (camera of the current view only)
    def orbit_by(self, dx: float, dy: float) -> None:
        nav, t = self.session.nav, self.session.t_s
        if nav.busy():
            return
        st = nav.orbit(nav.current, t)
        nav.set_orbit(OrbitState(st.yaw_deg - dx * 0.3, max(-85.0, min(85.0, st.pitch_deg + dy * 0.25)),
                                 st.distance, st.fov_deg), t)
        self.update()

    def zoom_steps(self, steps: float) -> None:
        nav, t = self.session.nav, self.session.t_s
        if nav.busy():
            return
        st = nav.orbit(nav.current, t)
        nav.set_orbit(OrbitState(st.yaw_deg, st.pitch_deg, st.distance * (0.87 ** steps), st.fov_deg), t)
        self.update()

    def pick_at(self, x: float, y: float):
        fr = self.last_frame
        if fr is None:
            return None
        dpr = self.devicePixelRatioF()
        return fr.pick(x * dpr, y * dpr)

    def mousePressEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton:
            self._press = (ev.position().x(), ev.position().y())
            self._drag = False

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if self._press is None:
            return
        x, y = ev.position().x(), ev.position().y()
        if not self._drag and math.hypot(x - self._press[0], y - self._press[1]) < DRAG_PX:
            return
        self._drag = True
        self.orbit_by(x - self._press[0], y - self._press[1])
        self._press = (x, y)

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton and self._press is not None and not self._drag:
            v = self.pick_at(ev.position().x(), ev.position().y())
            if v is not None:
                self.picked.emit(v)
        self._press = None
        self._drag = False

    def wheelEvent(self, ev: QWheelEvent) -> None:  # noqa: N802
        steps = ev.angleDelta().y() / 120.0
        if steps:
            self.zoom_steps(steps)
        ev.accept()


class Engine1Page(QWidget):
    exit_requested = Signal()
    failed = Signal(str)
    legacy_requested = Signal(str)  # body or site id whose asset is missing: show the existing view instead
    view_changed = Signal(str)  # breadcrumb text once a hop has landed

    def __init__(self, session, min_depth: int = 0, week_fn=None, parent=None, year_fn=None) -> None:
        super().__init__(parent)
        self.setObjectName("Engine1Page")
        self.session = session
        self.min_depth = int(min_depth)
        self.week_fn = week_fn
        self.year_fn = year_fn
        self._play = 0  # index into PLAY
        self._play_at = 0.0
        self._released = False
        self.failure = ""
        self._settled = None
        self._legacy_sent = set()
        self._sky_state = None  # state the open date panel describes
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._make_bar(lay)
        self.gl = Engine1GL(session)
        self.gl.setObjectName("Engine1Surface")
        self.gl.picked.connect(self.open_view)
        # queued: it shows, hides and rebuilds buttons. Doing that inside paintGL can resize the GL surface while Qt
        # still holds its texture for this very paint (crash in QPlatformBackingStore::rhiFlush).
        self.gl.frame_drawn.connect(self._after_frame, Qt.ConnectionType.QueuedConnection)
        self.gl.gl_failed.connect(self._on_gl_failed, Qt.ConnectionType.QueuedConnection)
        lay.addWidget(self.gl, 1)
        self.sky_panel = QPlainTextEdit()
        self.sky_panel.setObjectName("Engine1SkyPanel")
        self.sky_panel.setReadOnly(True)
        self.sky_panel.setUndoRedoEnabled(False)  # the date line is rewritten in place; keep no edit history
        self.sky_panel.setFixedHeight(230)
        self.sky_panel.hide()
        lay.addWidget(self.sky_panel)
        self.lbl_info = ElidedLabel("", min_width=60)
        self.lbl_info.setObjectName("Engine1Info")
        self.lbl_info.setStyleSheet("QLabel { background: rgba(12, 16, 26, 235); color: #B6C9DF; padding: 5px 10px; }")
        lay.addWidget(self.lbl_info)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        sc = QShortcut(QKeySequence("Esc"), self)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(self.go_back)
        self._show_time()
        self._rebuild_bar()

    # ------------------------------------------------------------------ dates (display only)
    def _make_bar(self, lay) -> None:
        """Path / places to go / preview time / date, one row each: side by side they needed 1032 px and pushed the
        game window past a 1920-px screen at 125% scaling (1536 logical px)."""
        bar = QWidget()
        bar.setObjectName("Engine1Bar")
        bar.setStyleSheet("QWidget#Engine1Bar { background: rgba(12, 16, 26, 235); } QLabel { color: #E2E8F0; }")
        rows = QVBoxLayout(bar)
        rows.setContentsMargins(6, 3, 6, 3)
        rows.setSpacing(3)

        def row() -> QHBoxLayout:
            r = QHBoxLayout()
            r.setSpacing(4)
            rows.addLayout(r)
            return r

        def button(r, name: str, text: str, slot, checkable: bool = False, checked: bool = False) -> QPushButton:
            b = QPushButton(text)
            b.setObjectName(name)
            b.setCheckable(checkable)
            # the initial state BEFORE the signal is connected: restoring it must not run the slot while the page is
            # still being built (``_set_spin`` reached ``self.gl`` before it existed on a reopen with spin on)
            b.setChecked(checkable and checked)
            (b.toggled if checkable else b.clicked).connect(slot)
            r.addWidget(b)
            return b

        path = row()
        self.btn_back = button(path, "Engine1Back", "◀ 뒤로  Esc", self.go_back)
        self.crumbs = QHBoxLayout()
        self.crumbs.setSpacing(2)
        path.addLayout(self.crumbs)
        path.addStretch(1)
        self.btn_exit = button(path, "Engine1Exit", "끝내기", self.exit_requested.emit)

        go = row()
        go.addStrut(self.btn_exit.sizeHint().height())  # same height with and without buttons: the picture never jumps
        self.targets = QHBoxLayout()
        self.targets.setSpacing(4)
        go.addLayout(self.targets)
        go.addStretch(1)
        self.btn_spin = button(go, "Engine1Spin", "자전 표시", self._set_spin, checkable=True,
                               checked=bool(self.session.show_spin))
        self.btn_spin.setToolTip("자전축, 본초자오선(경도 0), 도는 방향 화살표")
        self.btn_phase = button(go, "Engine1Phase", "지구에서 본 방향", lambda _=False: self._face_parent())
        self.btn_spin.hide()  # _describe() shows them where they apply
        self.btn_phase.hide()

        clock = row()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName("Engine1Time")
        self.slider.setToolTip("미리보기 시각: 화면의 날짜만 움직이고 게임 시각은 그대로입니다")
        self.slider.setRange(-HOUR_RANGE, HOUR_RANGE)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(24)
        self.slider.setMinimumWidth(80)
        self.slider.setValue(int(round(self.session.hour)))
        self.slider.valueChanged.connect(self.set_hour)
        clock.addWidget(self.slider, 1)
        self.lbl_time = QLabel()
        self.lbl_time.setMinimumWidth(92)
        clock.addWidget(self.lbl_time)
        self.btn_play = button(clock, "Engine1Play", PLAY[0][1],
                               lambda _=False: self.set_play((self._play + 1) % len(PLAY)))
        self.btn_now = button(clock, "Engine1Now", "게임 시각", lambda _=False: self.reset_preview())
        self.btn_sky = button(clock, "Engine1SkyInfo", "날짜 정보", self._toggle_panel, checkable=True)

        self.lbl_date = ElidedLabel("", min_width=120)
        self.lbl_date.setObjectName("Engine1Date")
        rows.addWidget(self.lbl_date)
        lay.addWidget(bar)

    def _set_spin(self, on: bool) -> None:
        self.session.show_spin = bool(on)
        self.gl.update()

    def _face_parent(self) -> None:
        if self.session.face_parent():
            self.gl.update()

    def _toggle_panel(self, on: bool) -> None:
        if on:
            self._fill_panel()
        self.sky_panel.setVisible(bool(on))

    def _fill_panel(self) -> None:
        self._sky_state = self.session.sky_state
        self.sky_panel.setPlainText(self.session.sky_report())

    def _refill_panel_keeping_place(self) -> None:
        """P1 R2 (Pluto switch on only): the report again for the new instant (Charon's distance from Pluto, the
        evidence of the date, which of the two is drawn). Only the lines whose text changed are rewritten in place,
        as ``_set_panel_date`` does, so the reader's place is kept; a report with another number of lines (a body
        drawn or no longer drawn) is set whole. No kernel is hashed or listed again (the report reads the checked
        status)."""
        new = self.session.sky_report().split("\n")
        old = self.sky_panel.toPlainText().split("\n")
        if new == old:
            return
        bar = self.sky_panel.verticalScrollBar()
        keep = bar.value()
        if len(new) != len(old):
            self.sky_panel.setPlainText("\n".join(new))
            bar.setValue(min(keep, bar.maximum()))
            return
        doc = self.sky_panel.document()
        for i, (a, b) in enumerate(zip(old, new)):
            if a != b:
                cur = QTextCursor(doc.findBlockByNumber(i))
                cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                cur.insertText(b)
        bar.setValue(keep)

    def _set_panel_date(self, line: str) -> None:
        """Replace the open panel's first line (``sky_report`` starts with ``date_line``) without rebuilding the
        report: no kernel status or body list is recomputed, and the reader's scroll position is kept."""
        block = self.sky_panel.document().firstBlock()
        if block.text() == line:
            return
        bar = self.sky_panel.verticalScrollBar()
        keep = bar.value()
        cur = QTextCursor(block)
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText(line)
        bar.setValue(keep)

    def set_play(self, index: int) -> None:
        """Preview speed: moves the picture's time only, never the game's."""
        self._play = int(index)
        self._play_at = self.gl.clock()
        self.btn_play.setText(PLAY[self._play][1])

    def reset_preview(self) -> None:
        """Back to the game's own instant (preview 0)."""
        self.set_play(0)
        self.set_hour(0)

    def game_changed(self) -> None:
        """The session was refreshed from another game (a load): show its own instant, names and structures."""
        self.reset_preview()
        self._rebuild_bar(busy=self.session.nav.busy())
        if self.sky_panel.isVisible():
            self._fill_panel()

    # ------------------------------------------------------------------ navigation
    def open_view(self, view) -> bool:
        if self._released:
            return False
        ok = self.session.nav.open(view, self.gl.clock(), self.session.t_s)
        if ok:
            self._rebuild_bar(busy=True)
            self.gl.update()
        return ok

    def open_key(self, level: str, focus: str) -> bool:
        from .nav import View

        return self.open_view(View(level, focus))

    def go_back(self) -> bool:
        nav = self.session.nav
        if self._released or nav.busy():
            return False
        if len(nav.stack) - 1 <= self.min_depth:
            self.exit_requested.emit()
            return False
        ok = nav.back(self.gl.clock(), self.session.t_s)
        if ok:
            self._rebuild_bar(busy=True)
            self.gl.update()
        return ok

    def go_to(self, depth: int) -> bool:
        ok = self.session.nav.go_to(max(depth, self.min_depth), self.gl.clock(), self.session.t_s)
        if ok:
            self._rebuild_bar(busy=True)
            self.gl.update()
        return ok

    def set_hour(self, hours: float) -> None:
        self.session.set_hour(hours)  # kept inside the slider range and the supported dates
        v = int(round(self.session.hour))
        if self.slider.value() != v:
            self.slider.blockSignals(True)
            self.slider.setValue(v)
            self.slider.blockSignals(False)
        self._show_time()
        self.gl.update()

    def _show_time(self) -> None:
        line = self.session.date_line()
        self.lbl_date.setText(line)
        self.lbl_date.setStyleSheet("" if self.session.dated else "QLabel { color: #F6C177; }")
        if self.sky_panel.isVisible():
            if self._sky_state != self.session.sky_state:
                self._fill_panel()  # the picture went from dated to schematic or back while the panel was open
            elif self.session.pluto_switch_on():
                self._refill_panel_keeping_place()  # P1 R2: Pluto/Charon distances and evidence move with the date
            else:
                self._set_panel_date(line)  # same state, new instant: only the date line moves
        h = int(self.session.hour)
        d, r = divmod(abs(h), 24)
        sign = "+" if h >= 0 else "−"
        self.lbl_time.setText(f"{sign}{d}일 {r}시간")

    # ------------------------------------------------------------------ bar
    @staticmethod
    def _clear(layout) -> None:
        while layout.count():
            w = layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()

    def _rebuild_bar(self, busy: bool = False) -> None:
        ses, nav = self.session, self.session.nav
        self._clear(self.crumbs)
        self._clear(self.targets)
        for i, v in enumerate(nav.stack):
            if i < self.min_depth:
                continue
            if i > self.min_depth:
                sep = QLabel("›")
                self.crumbs.addWidget(sep)
            b = QPushButton(ses.label(v))
            b.setObjectName(f"Engine1Crumb_{i}")
            b.setFlat(True)
            b.setEnabled(i < len(nav.stack) - 1 and not busy)
            b.clicked.connect(lambda _=False, d=i: self.go_to(d))
            self.crumbs.addWidget(b)
        if not busy:
            for v in nav.targets(t_s=ses.t_s):  # only bodies placed at this instant (a moon may have no data)
                b = QPushButton(ses.label(v) + (" 상세" if v.level == SITE else ""))
                b.setObjectName(f"Engine1Target_{v.focus}")
                b.clicked.connect(lambda _=False, vv=v: self.open_view(vv))
                self.targets.addWidget(b)

    # ------------------------------------------------------------------ per frame
    def _tick(self) -> None:
        if self._released:
            return
        if self.week_fn is not None:
            try:
                w = int(self.week_fn())
            except Exception:  # noqa: BLE001 - no diff yet: keep the last week
                w = self.session.week
            y = int(self.year_fn() or 0) if self.year_fn is not None else 0
            if w != self.session.week or (y and y != self.session.start_year):
                self.session.refresh(week=w, start_year=y)
                self.set_hour(self.session.hour)
        if self._play:
            now = self.gl.clock()
            want = self.session.hour + PLAY[self._play][0] * min(0.25, now - self._play_at)
            self._play_at = now
            self.set_hour(want)
            if self.session.hour < want:  # the end of the preview range or of the supported dates
                self.set_play(0)
        fr = self.gl.last_frame
        moving = self.session.nav.busy() or (fr is not None and fr.site is not None and fr.site.style == "coast")
        if moving:
            self.gl.update()

    def _after_frame(self) -> None:
        ses, nav, fr = self.session, self.session.nav, self.gl.last_frame
        if self._released or fr is None:
            return
        busy = nav.busy()
        key = (tuple(nav.stack), busy, tuple(nav.targets(t_s=ses.t_s)))
        if key != self._settled:
            self._settled = key
            if not busy:
                self._rebuild_bar()
                self.view_changed.emit(" › ".join(ses.breadcrumb()))
        if not busy and fr.legacy and fr.legacy not in self._legacy_sent:
            self._legacy_sent.add(fr.legacy)
            self.legacy_requested.emit(fr.legacy)
        self._describe(fr, busy)

    def _describe(self, fr, busy: bool) -> None:
        ses, view = self.session, self.session.nav.current
        parts = [ses.label(view) + (" (이동 중)" if busy else "")]
        tech = []  # last: a narrow page cuts the end of the line (the tooltip has all of it)
        if view.level == SYSTEM:
            parts.append("거리·크기는 화면용 압축(로그 축척) · 행성을 눌러 들어가기")
        elif fr.site is not None and view.level == SITE:
            el = ses.sun_elevation_deg(view.focus)
            tech.append(f"지형 단계 {fr.site.lod}")
            parts.append(f"태양 고도 {el:+.2f}°" + (" · 지평선 아래(시간 슬라이더로 낮)" if el < 0 else ""))
        else:
            b = next((b for b in fr.bodies if b.id == view.focus), None)
            if b is not None:
                tech.append(f"표면 단계 {b.lod} · {b.radius_px:.0f}px")
                tech.append(f"햇빛 {b.sun_intensity * 1361.0:,.0f} W/m²")
        parts += ses.facts()
        v = view if not busy else None
        moon = v is not None and v.level == BODY and ses.scene.bodies[v.focus].kind == "satellite"
        if moon:  # the camera turns to look from the moon's own planet (Saturn for Titan, Earth for the Moon)
            self.btn_phase.setText(f"{ses.label(View(BODY, ses.scene.bodies[v.focus].orbit_parent))}에서 본 방향")
        self.btn_phase.setVisible(moon)
        self.btn_spin.setVisible(v is not None and v.level == BODY)
        if self.gl.cpu_ms:
            c = sorted(self.gl.cpu_ms[-60:])[len(self.gl.cpu_ms[-60:]) // 2]
            g = self.gl.gpu_ms[-1] if self.gl.gpu_ms else None
            tech.append(f"CPU {c:.1f} ms" + (f" · GPU {g:.1f} ms" if g is not None else ""))
        parts += [*tech, "표시 전용 · 게임 데이터 변화 없음"]
        self.lbl_info.setText("  ·  ".join(parts))

    def keyPressEvent(self, ev) -> None:  # noqa: N802 - Esc also when the window-level shortcut is not active
        if ev.key() == Qt.Key.Key_Escape:
            self.go_back()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def _on_gl_failed(self, message: str) -> None:
        if self._released or self.failure:
            return
        self.failure = message
        self.failed.emit(message)

    def release(self) -> None:
        self._released = True
        self._play = 0
        self.timer.stop()
        self.gl.release_gpu()
