"""Read-only Qt layer for a real EarthtoSpace MainWindow. No Earth selection signals connected."""

import math

import moderngl
import numpy as np
from PySide6.QtGui import QColor, QImage

from game.renderer.globe.camera import (
    OrbitCamera,
    latlon_at_ndc,
    ndc_of_pixel,
    wrap_deg,
)
from game.renderer.globe.widget import GlobeViewport

from .render import STYLE, MoonRenderer, state_arrays


class LunarCamera(OrbitCamera):
    # Same snapshots and ray contract. Allow polar centres and 2 m local terrain.
    def look_at(self, lat, lon, distance=None):
        self.pitch_deg = max(-90, min(90, lat))
        self.yaw_deg = wrap_deg(lon)
        if distance is not None:
            self.distance = max(0.00045, min(6, distance))

    def rotate_by(self, dx_px, dy_px, viewport_h):
        k = math.degrees(2 * math.tan(math.radians(self.fov_deg / 2))) * self.distance / max(1, viewport_h)
        self.look_at(
            self.pitch_deg + dy_px * k,
            self.yaw_deg - dx_px * k / max(0.08, math.cos(math.radians(self.pitch_deg))),
        )

    def zoom_at(self, steps, ndc_x, ndc_y, aspect):
        anchor = latlon_at_ndc(self.snapshot(), ndc_x, ndc_y, aspect)
        self.look_at(self.pitch_deg, self.yaw_deg, self.distance * 0.78 ** max(-12, min(12, steps)))
        if anchor is None:
            return
        for _ in range(6):
            current = latlon_at_ndc(self.snapshot(), ndc_x, ndc_y, aspect)
            if current is None:
                break
            self.look_at(
                self.pitch_deg + anchor[0] - current[0], self.yaw_deg + wrap_deg(anchor[1] - current[1])
            )


class MoonGlobe(GlobeViewport):
    def __init__(self, surface, parent=None):
        super().__init__(parent)
        self.surface = surface
        self.geo = surface.geo
        self.dense_map = surface.dense_map
        self.camera = LunarCamera(0, 0, 2.5)
        self.set_style(STYLE)
        self.last_coord = None
        self.borders = True

    def initializeGL(self):
        try:
            self._ctx = moderngl.create_context(require=330)
            self._renderer = MoonRenderer(self._ctx, self.surface)
            self._renderer.borders = self.borders
            self.gl_renderer_name = self._ctx.info["GL_RENDERER"]
            self.using_gpu = True
            self._geo_dirty = self._state_dirty = True
            self.context().aboutToBeDestroyed.connect(self.dispose)
        except Exception as exc:
            self._disable_gpu("Moon", exc)

    def dispose(self):
        if self._renderer is not None:
            self.makeCurrent()
            try:
                self._renderer.release()
            finally:
                self._renderer = None
                self.using_gpu = False
                self.doneCurrent()

    def _province_arrays(self):
        return state_arrays(self.geo.n_provinces)

    def _paint_labels(self, *args):
        pass

    def _paint_markers(self, *args):
        # The historical point is drawn by the fragment shader, never as a facility.
        pass

    def _paint_fallback(self, painter, w, h):
        # Same plate carrée pixel rule as the inherited software pick.
        if self._fallback_img is None:
            g = self.surface.lola[::2, ::2].astype(np.float32)
            l = np.clip(147 + g * 0.004 + (g - np.roll(g, 1, axis=1)) * 0.065, 22, 242)
            rgb = np.ascontiguousarray(np.stack([l * 0.91, l, l * 1.04], axis=2).astype(np.uint8))
            self._fallback_img = QImage(
                rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format.Format_RGB888
            ).copy()
        painter.fillRect(0, 0, w, h, QColor("#0b131e"))
        painter.drawImage(self._fallback_rect(w, h), self._fallback_img)

    def mouseReleaseEvent(self, ev):
        rec = self._frame_for_pick()
        px, py = ev.position().x(), ev.position().y()
        if self.using_gpu:
            xy = self.device_pixel(rec, px, py)
            self.last_coord = latlon_at_ndc(rec.snapshot, *ndc_of_pixel(*xy, *rec.device_size), rec.aspect)
        else:
            r = self._fallback_rect(self.width(), self.height())
            self.last_coord = (
                (90 - 180 * (py - r.y()) / r.height(), 360 * (px - r.x()) / r.width() - 180)
                if r.contains(ev.position())
                else None
            )
        super().mouseReleaseEvent(ev)
