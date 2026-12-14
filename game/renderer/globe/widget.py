"""GlobeViewport: the 3D province globe as a Qt widget (design v4.1 9.8.2).

Left drag rotates, the wheel zooms towards the cursor, a left click selects, a double click returns to
the home view. Labels are drawn with QPainter over the GL image (front hemisphere only, no overlaps).
If OpenGL 3.3 is missing or drawing fails, a 2D equirectangular software map is drawn instead and the
reason is kept in renderer_status().

I03: every paint records the camera snapshot it used together with a frame serial and its size in
device pixels. capture_frame() grabs the image and returns that same record, so picks checked against
the image use exactly the camera of that frame.

A02: pick_at() asks the GPU which province the last frame drew at the device pixel under the cursor
(GlobeRenderer.pick_pixel), so a click always selects what is on screen, at any display scaling. The CPU
sphere pick is used only when the GL path is off or fails.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QSurfaceFormat,
    QWheelEvent,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from game.core.state_diff import RendererFrameData
from game.geo.schema import GeoData, dense_id_map, latlon_of_pixel
from game.renderer.globe.camera import CameraSnapshot, OrbitCamera, ndc_of_pixel, project_latlon
from game.renderer.globe.lod import Label, LabelIndex, LodTracker
from game.renderer.globe.picking import dense_at_latlon, pick, region_of_dense
from game.themes.style import DEFAULT_STYLE, MapStyle

log = logging.getLogger(__name__)

CLICK_SLOP_PX = 4
MAX_LABELS = 160
LABEL_GAP_PX = 6.0  # empty space kept around each label
LABEL_HALO_PX = 3.0
PORT_MIN_LEVEL = 1  # design 9.8.4 M4-2 markers: capitals at every zoom, ports from the state level in
CAPITAL_MARKER_PX = 6.0
PORT_MARKER_PX = 3.5


@dataclass(frozen=True, slots=True)
class FrameRecord:
    serial: int
    snapshot: CameraSnapshot
    size: tuple[int, int]  # logical widget size of the paint
    lod_level: int
    gpu: bool
    device_size: tuple[int, int] = (0, 0)  # pixels of the drawn image (size x display scaling)
    dpr: float = 1.0

    @property
    def aspect(self) -> float:
        w, h = self.device_size if self.device_size[0] > 0 else self.size
        return w / max(1, h)


def _qcolor(c) -> QColor:
    return QColor.fromRgbF(float(c[0]), float(c[1]), float(c[2]), float(c[3]))


class GlobeViewport(QOpenGLWidget):
    region_selected = Signal(int)
    province_hovered = Signal(int)
    province_clicked = Signal(int)  # dense province under the click point itself (-1 = none), before region_selected

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.setMinimumSize(460, 340)
        self.setMouseTracking(True)

        self.camera = OrbitCamera()
        self.style: MapStyle = DEFAULT_STYLE
        self.lod = LodTracker(self.style.lod)
        self.geo: GeoData | None = None
        self.dense_map: np.ndarray | None = None
        self.labels: LabelIndex | None = None
        self.frame: RendererFrameData | None = None
        self.owner_names: dict[int, str] = {}
        self.marker_kind: list[str] = []  # 'capital' | 'port'
        self.country_homes: dict[int, int] = {}  # owner index -> dense province of its capital (label anchor)
        self.marker_lat = np.zeros(0)
        self.marker_lon = np.zeros(0)
        self.markers_drawn = 0  # markers painted in the last frame (tests)
        self.selected_region = -1
        self.hover_dense = -1
        self.show_labels = True
        self.debug_id_mode = False  # draw encoded province ids (I03 checks)

        self._renderer = None
        self._ctx = None
        self.using_gpu = False
        self.gpu_error = ""
        self.gl_renderer_name = ""
        self._state_dirty = True
        self._geo_dirty = True
        self._fallback_img: QImage | None = None
        self._press: tuple[float, float] | None = None
        self._dragged = False
        self.frames_drawn = 0
        self.last_frame_ms = 0.0
        self.last_record: FrameRecord | None = None
        self._label_cache = None
        self._warm_fonts = None
        self._path_cache: dict[tuple[str, str], tuple[QPainterPath, QRectF]] = {}
        self._label_fonts: dict[str, QFont] = {}

    # ------------------------------------------------------------------ data
    def set_geo(self, geo: GeoData, uid_map: np.ndarray) -> None:
        self.geo = geo
        self.dense_map = dense_id_map(uid_map, geo)
        self.labels = LabelIndex(geo)
        self._resolve_homes()
        self._label_cache = None
        self._geo_dirty = self._state_dirty = True
        self._fallback_img = None
        self.update()

    def set_frame_data(self, frame: RendererFrameData) -> None:
        self.frame = frame
        self._state_dirty = True
        self._fallback_img = None
        self.update()

    def set_owner_names(self, names: dict[int, str]) -> None:
        self.owner_names = dict(names)
        self.update()

    def set_markers(self, markers: list[dict]) -> None:
        """Static map markers from the scenario ("map_markers": kind, lat, lon); unknown kinds are skipped."""
        keep = [m for m in markers if m.get("kind") in ("capital", "port")]
        self.marker_kind = [str(m["kind"]) for m in keep]
        self.marker_lat = np.array([float(m["lat"]) for m in keep], dtype=np.float64)
        self.marker_lon = np.array([float(m["lon"]) for m in keep], dtype=np.float64)
        self.update()

    def set_country_homes(self, capital_uids: dict[int, int]) -> None:
        """Owner index -> province uid of its capital; country labels sit on the block holding it."""
        self._capital_uids = dict(capital_uids)
        self._resolve_homes()
        self._label_cache = None
        self.update()

    def _resolve_homes(self) -> None:
        uids = getattr(self, "_capital_uids", {})
        if self.geo is None or not uids:
            self.country_homes = {}
            return
        keys = sorted(uids)
        dense = self.geo.dense_of(np.array([uids[k] for k in keys], dtype=np.int64))
        self.country_homes = {k: int(d) for k, d in zip(keys, dense.tolist()) if d >= 0}

    def set_style(self, style: MapStyle) -> None:
        self.style = style
        self._path_cache = {}
        self._label_fonts = {}
        self.prewarm_fonts()
        self.lod.set_rules(style.lod)
        self._state_dirty = True
        self._fallback_img = None
        self.update()

    def prewarm_fonts(self) -> None:
        """Load the label fonts and their fallbacks now. The first Hangul/kanji label otherwise stalls one
        frame for ~1 s (Windows font fallback lookup) in the middle of a drag or zoom."""
        st = self.style
        key = (st.font_family, st.font_family_fallback, st.country_label_pt, st.state_label_pt, st.province_label_pt)
        if key == self._warm_fonts:
            return
        t0 = time.perf_counter()
        img = QImage(8, 8, QImage.Format.Format_ARGB32_Premultiplied)
        pa = QPainter(img)
        f = QFont()
        f.setFamilies([st.font_family, st.font_family_fallback])
        for pt in key[2:]:
            for bold in (False, True):
                f.setPointSizeF(float(pt))
                f.setBold(bold)
                pa.setFont(f)
                pa.drawText(0, 6, "가나다 Abc 東京 Ñä")
        pa.end()
        self._warm_fonts = key
        log.info("globe label fonts prewarmed in %.0f ms", (time.perf_counter() - t0) * 1000.0)

    def set_selected_region(self, region: int) -> None:
        self.selected_region = int(region)
        self.update()

    def reset_view(self) -> None:
        self.camera.reset()
        self.update()

    def look_at(self, lat: float, lon: float, distance: float | None = None) -> None:
        self.camera.look_at(lat, lon, distance)
        self.update()

    # ------------------------------------------------------------------ derived arrays
    def _province_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        from game.renderer.globe.gpu import province_fill, province_info

        assert self.geo is not None
        pri, rgba, owner = self._frame_arrays()
        return province_fill(self.style, self.geo, pri, rgba), province_info(self.geo, pri, owner)

    def _frame_arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        f = self.frame
        empty = np.zeros(0, dtype=np.int32)
        if f is None or self.geo is None or f.province_region_index.shape[0] != self.geo.n_provinces:
            return empty, np.zeros((0, 4), np.float32), empty
        return f.province_region_index, f.node_owner_rgba, f.region_owner_id

    # ------------------------------------------------------------------ GL
    def initializeGL(self) -> None:
        try:
            import moderngl

            from game.renderer.globe.gpu import GlobeRenderer

            self._ctx = moderngl.create_context(require=330)
            self._renderer = GlobeRenderer(self._ctx)
            info = self._ctx.info
            self.gl_renderer_name = f"{info.get('GL_RENDERER', '?')} / GL {info.get('GL_VERSION', '?')}"
            self.using_gpu = True
            self.gpu_error = ""
            self._geo_dirty = self._state_dirty = True
        except Exception as exc:
            self._disable_gpu("초기화", exc)

    def _disable_gpu(self, stage: str, exc: Exception) -> None:
        self.using_gpu = False
        self._renderer = None
        self.gpu_error = f"{stage} 실패 — {type(exc).__name__}: {exc}"
        log.warning("globe GPU path disabled (%s); using 2D software map", self.gpu_error, exc_info=exc)

    def release_gpu(self) -> None:
        """Free this globe's GL objects before the widget is discarded (FIX-01: map swap on load)."""
        if self._renderer is not None:
            try:
                self.makeCurrent()
                try:
                    self._renderer.release()
                finally:
                    self.doneCurrent()
            except Exception as exc:  # a lost context frees its objects anyway
                log.warning("globe GPU release failed: %s", exc)
        self._renderer = None
        self.using_gpu = False

    def renderer_status(self) -> dict[str, object]:
        return {"gpu": self.using_gpu, "renderer": self.gl_renderer_name, "error": self.gpu_error,
                "frames_drawn": self.frames_drawn, "last_frame_ms": round(self.last_frame_ms, 3),
                "lod_level": self.lod.level, "frame_serial": self.last_record.serial if self.last_record else 0}

    def paintGL(self) -> None:
        t0 = time.perf_counter()
        w, h = max(1, self.width()), max(1, self.height())
        snap = self.camera.snapshot()
        level = self.lod.update(snap.distance)
        dpr = float(self.devicePixelRatio())
        dev = (max(1, round(w * dpr)), max(1, round(h * dpr)))
        drew_gpu = False
        painter = QPainter(self)
        if self.using_gpu and self._renderer is not None and self.geo is not None:
            # Raw GL between begin/endNativePainting so Qt restores its own GL state for the text after.
            painter.beginNativePainting()
            try:
                from game.renderer.globe.gpu import MODE_ID, MODE_NORMAL

                if self._geo_dirty:
                    self._renderer.set_geo(self.geo, self.dense_map)
                    self._geo_dirty = False
                    self._state_dirty = True
                if self._state_dirty:
                    self._renderer.set_province_state(*self._province_arrays())
                    self._renderer.set_paper(self.style.paper_texture)
                    self._state_dirty = False
                fbo = self._ctx.detect_framebuffer(self.defaultFramebufferObject())
                if fbo.size[0] > 0 and fbo.size[1] > 0:
                    dev = (int(fbo.size[0]), int(fbo.size[1]))  # Qt's own framebuffer size wins
                self._renderer.render(fbo, (0, 0, dev[0], dev[1]), snap, self.style, level,
                                      mode=MODE_ID if self.debug_id_mode else MODE_NORMAL,
                                      selected_region=self.selected_region, hover_dense=self.hover_dense)
                drew_gpu = True
            except Exception as exc:
                self._disable_gpu("그리기", exc)
            finally:
                self._restore_pixel_store()
                painter.endNativePainting()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not drew_gpu:
            self._paint_fallback(painter, w, h)
        elif self.show_labels and not self.debug_id_mode:
            self._paint_markers(painter, snap, level, w, h, dev[0] / dev[1])
            self._paint_labels(painter, snap, level, w, h, dev[0] / dev[1])
        if not self.using_gpu and self.gpu_error:
            painter.setPen(QColor(220, 200, 160))
            painter.drawText(8, h - 8, f"2D 지도 (GPU 꺼짐: {self.gpu_error})")
        painter.end()
        self.frames_drawn += 1
        self.last_record = FrameRecord(self.frames_drawn, snap, (w, h), level, drew_gpu, dev, dpr)
        self.last_frame_ms = (time.perf_counter() - t0) * 1000.0

    def _restore_pixel_store(self) -> None:
        # ModernGL leaves GL_UNPACK/PACK_ALIGNMENT at 1; Qt's glyph cache expects the default 4,
        # otherwise label glyphs upload with the wrong row stride and come out as diagonal noise.
        fns = self.context().functions()
        fns.glPixelStorei(0x0CF5, 4)  # GL_UNPACK_ALIGNMENT
        fns.glPixelStorei(0x0D05, 4)  # GL_PACK_ALIGNMENT

    def capture_frame(self) -> tuple[QImage, FrameRecord]:
        """Grab a freshly painted frame and the record (camera snapshot, serial) of that very paint."""
        img = self.grabFramebuffer()  # runs paintGL synchronously
        assert self.last_record is not None
        return img, self.last_record

    # ------------------------------------------------------------------ labels
    def _paint_labels(self, painter: QPainter, snap: CameraSnapshot, level: int, w: int, h: int, aspect: float) -> None:
        if self.labels is None:
            return
        key = (level, id(self.frame), self.style.lod, tuple(sorted(self.owner_names.items())),
               tuple(sorted(self.country_homes.items())))
        if self._label_cache is None or self._label_cache[0] != key:
            pri, _rgba, owner = self._frame_arrays()
            cands = self.labels.candidates(level, self.style.lod, pri, owner, self.owner_names, self.country_homes)
            self._label_cache = (key, cands, np.array([c.lat for c in cands]), np.array([c.lon for c in cands]))
        _key, cands, lat, lon = self._label_cache
        if not cands:
            return
        x, y, vis = project_latlon(snap, lat, lon, aspect)
        sx, sy = (x + 1.0) * 0.5 * w, (1.0 - y) * 0.5 * h
        on = vis & (sx > 0) & (sx < w) & (sy > 0) & (sy < h)
        st = self.style
        halo_pen = QPen(_qcolor(st.label_halo), LABEL_HALO_PX, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin)
        ink = QBrush(_qcolor(st.label_color))
        placed: list[QRectF] = []
        for k in np.flatnonzero(on):
            if len(placed) >= MAX_LABELS:
                break
            lb: Label = cands[int(k)]
            if not lb.text:
                continue
            path, bounds = self._label_path(lb.kind, lb.text)
            rect = bounds.translated(sx[k], sy[k]).adjusted(-LABEL_GAP_PX, -LABEL_GAP_PX, LABEL_GAP_PX, LABEL_GAP_PX)
            if any(rect.intersects(r) for r in placed):
                continue
            placed.append(rect)
            painter.save()
            painter.translate(float(sx[k]), float(sy[k]))
            painter.strokePath(path, halo_pen)  # paper-coloured outline keeps text readable over border ink
            painter.fillPath(path, ink)
            painter.restore()

    def _paint_markers(self, painter: QPainter, snap: CameraSnapshot, level: int, w: int, h: int, aspect: float) -> None:
        self.markers_drawn = 0
        if not self.marker_kind:
            return
        x, y, vis = project_latlon(snap, self.marker_lat, self.marker_lon, aspect)
        sx, sy = (x + 1.0) * 0.5 * w, (1.0 - y) * 0.5 * h
        on = vis & (sx > 0) & (sx < w) & (sy > 0) & (sy < h)
        st = self.style
        halo = QPen(_qcolor(st.label_halo), 2.0)
        ink = QBrush(_qcolor(st.label_color))
        for k in np.flatnonzero(on):
            kind = self.marker_kind[int(k)]
            cx, cy = float(sx[k]), float(sy[k])
            painter.setPen(halo)
            if kind == "capital":
                r = CAPITAL_MARKER_PX  # diamond, filled
                path = QPainterPath(QPointF(cx, cy - r))
                for px, py in ((cx + r, cy), (cx, cy + r), (cx - r, cy)):
                    path.lineTo(px, py)
                path.closeSubpath()
                painter.setBrush(ink)
                painter.drawPath(path)
            elif level >= PORT_MIN_LEVEL:
                painter.setBrush(Qt.BrushStyle.NoBrush)  # ring
                painter.drawEllipse(QPointF(cx, cy), PORT_MARKER_PX + 1.0, PORT_MARKER_PX + 1.0)
                painter.setPen(QPen(_qcolor(st.label_color), 1.6))
                painter.drawEllipse(QPointF(cx, cy), PORT_MARKER_PX, PORT_MARKER_PX)
            else:
                continue
            self.markers_drawn += 1
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _label_path(self, kind: str, text: str) -> tuple[QPainterPath, QRectF]:
        """Text outline centred on (0, 0), cached per (kind, text) for the current style."""
        st = self.style
        key = (kind, text)
        hit = self._path_cache.get(key)
        if hit is not None:
            return hit
        if kind not in self._label_fonts:
            pts = {"country": st.country_label_pt, "state": st.state_label_pt, "province": st.province_label_pt}
            f = QFont()
            f.setFamilies([st.font_family, st.font_family_fallback])
            f.setPointSizeF(float(pts[kind]))
            if kind == "country":
                f.setBold(True)
                f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 112)
            self._label_fonts[kind] = f
        path = QPainterPath()
        path.addText(0.0, 0.0, self._label_fonts[kind], text)
        br = path.boundingRect()
        path.translate(-br.center().x(), -br.center().y())
        out = (path, path.boundingRect())
        if len(self._path_cache) > 20000:
            self._path_cache.clear()
        self._path_cache[key] = out
        return out

    # ------------------------------------------------------------------ 2D fallback
    def _fallback_rect(self, w: int, h: int) -> QRectF:
        mw = min(w, 2 * h)
        return QRectF((w - mw) / 2, (h - mw / 2) / 2, mw, mw / 2)

    def _paint_fallback(self, painter: QPainter, w: int, h: int) -> None:
        painter.fillRect(0, 0, w, h, _qcolor(self.style.background))
        if self.geo is None or self.dense_map is None:
            return
        if self._fallback_img is None:
            colors, _info = self._province_arrays()
            small = self.dense_map[::2, ::2]
            rgb = np.ascontiguousarray((np.clip(colors[np.maximum(small, 0), :3], 0, 1) * 255).astype(np.uint8))
            hh, ww = rgb.shape[:2]
            self._fallback_img = QImage(rgb.data, ww, hh, ww * 3, QImage.Format.Format_RGB888).copy()
        painter.drawImage(self._fallback_rect(w, h), self._fallback_img)

    def pick_2d(self, px: float, py: float) -> int:
        """Dense province under a point of the 2D software map, or -1."""
        if self.dense_map is None:
            return -1
        r = self._fallback_rect(max(1, self.width()), max(1, self.height()))
        if not r.contains(QPointF(px, py)):
            return -1
        mh, mw = self.dense_map.shape
        x = int((px - r.x()) / r.width() * mw)
        y = int((py - r.y()) / r.height() * mh)
        lat, lon = latlon_of_pixel(np.array([min(x, mw - 1)]), np.array([min(y, mh - 1)]), mw, mh)
        return dense_at_latlon(float(lat[0]), float(lon[0]), self.dense_map)

    # ------------------------------------------------------------------ picking / input
    def _frame_for_pick(self) -> FrameRecord:
        rec = self.last_record
        if rec is not None and rec.device_size[0] > 0:
            return rec
        w, h = max(1, self.width()), max(1, self.height())
        dpr = float(self.devicePixelRatio())
        return FrameRecord(0, self.camera.snapshot(), (w, h), self.lod.level, False,
                           (max(1, round(w * dpr)), max(1, round(h * dpr))), dpr)

    @staticmethod
    def device_pixel(rec: FrameRecord, px: float, py: float) -> tuple[int, int]:
        """Device pixel of the drawn image that contains the widget point (px, py) (logical units)."""
        dw, dh = rec.device_size
        sx, sy = dw / max(1, rec.size[0]), dh / max(1, rec.size[1])
        return min(dw - 1, max(0, math.floor(px * sx))), min(dh - 1, max(0, math.floor(py * sy)))

    def pick_at(self, px: float, py: float) -> int:
        """Dense province drawn under a widget point in the last frame (-1 = none).

        GPU path: the province that frame drew at that device pixel (A02). Without GL: the 2D map."""
        if self.dense_map is None:
            return -1
        if not self.using_gpu:
            return self.pick_2d(px, py)
        rec = self._frame_for_pick()
        if not (0 <= px < rec.size[0] and 0 <= py < rec.size[1]):
            return -1
        if rec.gpu and self._renderer is not None:
            dx, dy = self.device_pixel(rec, px, py)
            try:
                self.makeCurrent()
                try:
                    return self._renderer.pick_pixel(rec.snapshot, rec.device_size, dx, dy)
                finally:
                    self._restore_pixel_store()
                    self.doneCurrent()
            except Exception as exc:  # GPU pick failed: answer from the CPU sphere, keep drawing
                log.warning("globe GPU pick failed, using CPU pick: %s", exc)
        return self.pick_at_cpu(px, py)

    def pick_at_cpu(self, px: float, py: float) -> int:
        """CPU sphere pick of the same device pixel centre (fallback; agrees with the GPU except within
        float32 precision of a map texel edge)."""
        if self.dense_map is None:
            return -1
        rec = self._frame_for_pick()
        dx, dy = self.device_pixel(rec, px, py)
        return pick(rec.snapshot, *ndc_of_pixel(dx, dy, *rec.device_size), rec.aspect, self.dense_map)

    def region_at(self, px: float, py: float) -> int:
        pri = self._frame_arrays()[0]
        return region_of_dense(self.pick_at(px, py), pri)

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self._press = (ev.position().x(), ev.position().y())
            self._last = self._press
            self._dragged = False

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:
        x, y = ev.position().x(), ev.position().y()
        if self._press is not None and ev.buttons() & Qt.MouseButton.LeftButton:
            if abs(x - self._press[0]) + abs(y - self._press[1]) > CLICK_SLOP_PX:
                self._dragged = True
            if self._dragged and self.using_gpu:
                self.camera.rotate_by(x - self._last[0], y - self._last[1], self.height())
                self.update()
            self._last = (x, y)
            return
        d = self.pick_at(x, y)
        if d != self.hover_dense:
            self.hover_dense = d
            self.province_hovered.emit(d)
            self.update()

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:
        if ev.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        if not self._dragged:
            dense = self.pick_at(ev.position().x(), ev.position().y())
            self.province_clicked.emit(dense)
            region = region_of_dense(dense, self._frame_arrays()[0])
            if region >= 0:
                self.selected_region = region
                self.region_selected.emit(region)
                self.update()
        self._press = None

    def mouseDoubleClickEvent(self, ev: QMouseEvent) -> None:
        self.reset_view()

    def wheelEvent(self, ev: QWheelEvent) -> None:
        steps = ev.angleDelta().y() / 120.0
        if steps and self.using_gpu:
            w, h = max(1, self.width()), max(1, self.height())
            self.camera.zoom_at(steps, *ndc_of_pixel(ev.position().x(), ev.position().y(), w, h), w / h)
            self.update()
        ev.accept()
