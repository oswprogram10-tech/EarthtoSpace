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



READONLY_OWNER0 = 1_000_000  # owner ids of read-only countries on the map (never a game country index)
DISPLAY_OWNER0 = 2_000_000  # CLOSURE-04: owner ids of the year's display polities/statuses (never simulated)


class GlobeViewport(QOpenGLWidget):
    region_selected = Signal(int)
    province_hovered = Signal(int)
    province_clicked = Signal(int)  # dense province under the click point itself (-1 = none), before region_selected
    readonly_state_selected = Signal(int)  # JOSEON-BIND-01: permanent region uid of a clicked read-only state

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
        self.parent_dense: np.ndarray | None = None  # WORLD-APPLY-01: shown province -> base province (finer layer)
        self.parent_uid: np.ndarray = np.zeros(0, dtype=np.int64)
        self.geo_variant = "base"  # "base", "world1836", "world1957" or "world2035"
        self.readonly = None  # JOSEON-BIND-01: ReadonlyBinding of the 1836 layer (map + detail only, not simulated)
        self.holds = None  # HOLDS-APPLY-01: HoldsOverlay of the 1836 layer (display/selection only)
        self.world_display = None  # CLOSURE-04: WorldDisplay of the scenario year (map names only)
        self.bindings = None  # SB-05: YearBindings of the scenario year (states for the detail panel only)
        self._coast_dirty = True
        self._ro_selected_uid = -1  # permanent region uid of the selected read-only state (-1 none)
        self._sim_owner_names: dict[int, str] = {}
        self._mapped_frame = None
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
        self._wheel = None
        self._pointer = None
        self._anchor_xy = {}
        self.show_labels = True
        self.debug_id_mode = False  # draw encoded province ids (I03 checks)
        # M4-1-1836-TRIAL display-only review overlay (never touches picking, frame data or the simulation)
        self.review_overlay = None
        self.review_overlay_visible = False
        self._overlay_dirty = False
        self.labels_drawn: list[str] = []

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
    def set_geo(self, geo: GeoData, uid_map: np.ndarray, parent_dense: np.ndarray | None = None,
                parent_uid: np.ndarray | None = None, variant: str = "base",
                dense_map: np.ndarray | None = None) -> None:
        """WORLD-APPLY-01: with parent_dense (layer dense -> base dense, -1 = none) the globe draws a finer
        province layer (the confirmed 1836 world) while the game's frame data stay on the base provinces:
        each layer province shows what its parent province has. parent_uid: base uid of each province."""
        self.geo = geo
        self.dense_map = dense_id_map(uid_map, geo) if dense_map is None else dense_map
        self._geo_dense_map = self.dense_map  # the map's own cells; read-only cell assignments use a copy
        self.parent_dense = None if parent_dense is None else np.asarray(parent_dense, dtype=np.int32)
        self.parent_uid = (np.asarray(geo.province_uid, dtype=np.int64) if parent_uid is None
                           else np.asarray(parent_uid, dtype=np.int64))
        self.geo_variant = variant
        self._wheel = None
        self._mapped_frame = None
        self._publish_hover(-1)
        self.readonly = None  # a binding belongs to one layer; the caller sets it again for the new map
        self.holds = None  # HOLDS-APPLY-01: so does the hold-correction overlay
        self.world_display = None  # CLOSURE-04: and the year's display table
        self.bindings = None  # SB-05: and its state bindings
        self._ro_selected_uid = -1
        self.owner_names = dict(self._sim_owner_names)
        self.labels = LabelIndex(geo)
        self._resolve_homes()
        self._label_cache = None
        self._geo_dirty = self._state_dirty = True
        self._fallback_img = None
        self.update()

    def set_frame_data(self, frame: RendererFrameData) -> None:
        self.frame = frame
        self._mapped_frame = None
        self._state_dirty = True
        self._fallback_img = None
        self.update()

    def set_owner_names(self, names: dict[int, str]) -> None:
        self._sim_owner_names = dict(names)
        self.owner_names = self._all_owner_names()
        self.update()

    def _all_owner_names(self) -> dict[int, str]:
        """Game countries, then read-only countries, then the year's display polities (statuses get no
        country label: they are not countries)."""
        wd = self.world_display
        shown = {} if wd is None else {DISPLAY_OWNER0 + i: e.name for i, e in enumerate(wd.entities) if e.kind == "polity"}
        return {**self._sim_owner_names, **self._readonly_owner_names(), **shown}

    # ------------------------------------------------------------------ JOSEON-BIND-01 read-only polities
    def _readonly_owner_names(self) -> dict[int, str]:
        b = self.readonly
        return {} if b is None else {READONLY_OWNER0 + i: c.name for i, c in enumerate(b.countries)}

    def set_readonly_binding(self, binding) -> None:
        """Read-only countries/states of the 1836 layer (None: none). They are drawn where the game has
        no state, named like any country, and a click reports their permanent region uid."""
        if binding is not None and (self.geo is None or binding.state_of_dense.shape[0] != self.geo.n_provinces):
            raise ValueError("read-only binding does not fit the shown map")
        self.readonly = binding
        self._ro_selected_uid = -1
        self._mapped_frame = None
        self._refresh_display_cells()
        self.owner_names = self._all_owner_names()
        self._resolve_homes()
        self._label_cache = None
        self._state_dirty = True
        self.update()

    def _refresh_display_cells(self) -> None:
        """JOSEON-TUMEN-01 / HOLDS-APPLY-01: single cells shown and picked as another piece (read-only cell
        assignments, approved hold redirects) live in a display copy of the cell -> province map; the
        map's own grid is never changed."""
        base = getattr(self, "_geo_dense_map", self.dense_map)
        cells = []
        if self.readonly is not None:
            cells += [(r_, c_, d) for r_, c_, d, _k in self.readonly.cells]
        if getattr(self, "holds", None) is not None:
            cells += list(self.holds.redirects)
        want = base
        if cells and base is not None:
            want = base.copy()
            for r_, c_, d in cells:
                want[r_, c_] = d
        if want is not self.dense_map:
            self.dense_map = want
            self._geo_dirty = True
            self._fallback_img = None

    def set_holds_overlay(self, overlay) -> None:
        """HOLDS-APPLY-01: approved 1836 hold corrections (None: none): cell redirects and coast masks."""
        if overlay is not None and (self.dense_map is None or getattr(self, "_geo_dense_map", None) is None):
            raise ValueError("hold overlay without a map")
        self.holds = overlay
        self._refresh_display_cells()
        self._coast_dirty = True
        self._fallback_img = None
        self.update()

    def set_world_display(self, display) -> None:
        """CLOSURE-04: the scenario year's table "land piece -> polity or status" (None: none). It fills
        only land that no game state and no read-only state has; clicking it selects nothing."""
        if display is not None and (self.geo is None or display.entity_of_dense.shape[0] != self.geo.n_provinces):
            raise ValueError("year display table does not fit the shown map")
        self.world_display = display
        self._mapped_frame = None
        self.owner_names = self._all_owner_names()
        self._label_cache = None
        self._state_dirty = True
        self._fallback_img = None
        self.update()

    def set_bindings(self, bindings) -> None:
        """SB-05: the year's state bindings (None: none): which state a click on a map-only piece opens, and
        (SB-REVIEW-FIX-06) where the state lines are drawn; colours and game selection are unchanged."""
        if bindings is not None and (self.geo is None or bindings.state_of_dense.shape[0] != self.geo.n_provinces):
            raise ValueError("state bindings do not fit the shown map")
        self.bindings = bindings
        self._state_dirty = True  # state lines follow the bound states (SB-REVIEW-FIX-06)
        self._fallback_img = None
        self.update()

    def bound_state_at(self, dense: int):
        """The bound state/area of a shown piece (None: water, no bindings)."""
        b = self.bindings
        return None if b is None else b.state_at(int(dense))

    def is_game_or_readonly_at(self, dense: int) -> bool:
        """True where a click selects a game state or a read-only (Joseon) state itself."""
        if self.readonly_state_at(dense) is not None:
            return True
        region = region_of_dense(dense, self._frame_arrays()[0])
        return 0 <= region < self._n_game_regions()

    def display_entity_at(self, dense: int):
        """The year's display polity/status shown at a province (None where a game or read-only state is
        shown, on water, or when there is no table)."""
        wd = self.world_display
        if wd is None or self.geo is None or not 0 <= dense < self.geo.n_provinces:
            return None
        pri, _rgba, owner = self._frame_arrays()
        if pri.shape[0] != self.geo.n_provinces:
            return None
        reg = int(pri[dense])
        k = reg - (owner.shape[0] - len(wd.entities))
        return wd.entities[k] if reg >= 0 and 0 <= k < len(wd.entities) else None

    def coast_mask_textures(self):
        from game.geo.holds_overlay import mask_textures

        base = getattr(self, "_geo_dense_map", None)
        return None if base is None else mask_textures(getattr(self, "holds", None), base.shape)

    def readonly_state_at(self, dense: int):
        """The read-only state shown at a province (None when the game has a state there or none at all)."""
        b = self.readonly
        if b is None or self.geo is None or not 0 <= dense < self.geo.n_provinces:
            return None
        pri = self._frame_arrays()[0]
        n = self._n_game_regions()
        if pri.shape[0] != self.geo.n_provinces or not n <= int(pri[dense]) < n + len(b.states):
            return None
        return b.states[int(pri[dense]) - n]

    def _n_game_regions(self) -> int:
        f = self.frame
        return 0 if f is None else int(f.region_owner_id.shape[0])

    def selected_readonly_uid(self) -> int:
        return self._ro_selected_uid

    def _effective_selected(self) -> int:
        if self._ro_selected_uid >= 0 and self.readonly is not None:
            k = self.readonly.state_index_by_uid(self._ro_selected_uid)
            if k >= 0:
                return self._n_game_regions() + k
        return self.selected_region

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
        if self.geo is None or (not uids and self.readonly is None):
            self.country_homes = {}
            return
        keys = sorted(uids)
        self.country_homes = {}
        if self.readonly is not None:  # read-only countries: the piece holding their capital
            for i, d in self.readonly.capital_dense.items():
                self.country_homes[READONLY_OWNER0 + i] = int(d)
        for k in keys:  # capitals are base uids; on a finer layer the largest piece of the capital stands in
            d = self.dense_of_base_uid(int(uids[k]))
            if d >= 0:
                self.country_homes[k] = d

    def dense_of_base_uid(self, uid: int) -> int:
        """Dense index on the shown map of a base province uid (its largest piece on a finer layer)."""
        if self.geo is None:
            return -1
        d = int(self.geo.dense_of([uid])[0])
        if d >= 0 or self.parent_dense is None:
            return d
        kids = np.flatnonzero((self.parent_uid == int(uid)) & (self.parent_dense >= 0))
        return int(kids[np.argmax(self.geo.province_area_km2[kids])]) if kids.size else -1

    def base_uid_of_dense(self, dense: int) -> int:
        """The base (game) province uid a shown province resolves to; -1 for none."""
        if self.geo is None or not 0 <= dense < self.geo.n_provinces:
            return -1
        return int(self.parent_uid[dense])

    def set_review_overlay(self, overlay) -> None:
        """Attach (or with None detach) a game.geo.review_overlay.ReviewOverlay; it starts hidden."""
        if overlay is not None and self.dense_map is not None and overlay.shape != self.dense_map.shape:
            raise ValueError("review overlay grid differs from the province map")
        self.review_overlay = overlay
        self.review_overlay_visible = False if overlay is None else self.review_overlay_visible
        self._overlay_dirty = True
        self._fallback_img = None
        self.update()

    def set_review_overlay_visible(self, on: bool) -> None:
        on = bool(on) and self.review_overlay is not None
        if on != self.review_overlay_visible:
            self.review_overlay_visible = on
            self._fallback_img = None
            self.update()

    def review_info_at(self, px: float, py: float) -> dict | None:
        """Overlay record under a widget point (CPU sphere hit of the last frame's camera), or None."""
        ov = self.review_overlay
        if ov is None:
            return None
        if not self.using_gpu:
            if self.dense_map is None:
                return None
            r = self._fallback_rect(max(1, self.width()), max(1, self.height()))
            if not r.contains(QPointF(px, py)):
                return None
            mh, mw = ov.shape
            x = min(mw - 1, int((px - r.x()) / r.width() * mw))
            y = min(mh - 1, int((py - r.y()) / r.height() * mh))
            return ov.info_at(x, y)
        from game.renderer.globe.picking import surface_hit_at_ndc

        rec = self._frame_for_pick()
        dx, dy = self.device_pixel(rec, px, py)
        hit = surface_hit_at_ndc(rec.snapshot, *ndc_of_pixel(dx, dy, *rec.device_size), rec.aspect)
        return None if hit is None else ov.info_at_latlon(hit.lat, hit.lon)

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
        self._ro_selected_uid = -1
        self.update()

    def select_readonly(self, region_uid: int) -> bool:
        """Highlight a read-only state by its permanent uid; False (and nothing highlighted) when the shown
        map has no such state."""
        b = self.readonly
        ok = b is not None and b.state_by_uid(int(region_uid)) is not None
        self._ro_selected_uid = int(region_uid) if ok else -1
        if ok:
            self.selected_region = -1
        self.update()
        return ok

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
        return province_fill(self.style, self.geo, pri, rgba), province_info(self.geo, pri, owner, self.state_border_ids())

    def state_border_ids(self) -> np.ndarray:
        """SB-REVIEW-FIX-06: one id per shown province, equal exactly where a click opens the same state, so
        the GPU state lines follow what is clicked: the current game state (splits included), then the
        read-only (Joseon) state, then the era's bound state/area; a land piece with none of these keeps
        the map's own state index (negative ids, never equal to the others); water is -1."""
        assert self.geo is not None
        geo = self.geo
        n = geo.n_provinces
        kind = np.asarray(geo.province_kind)
        out = np.full(n, -1.0, dtype=np.float32)
        land = kind == 0
        out[land] = -2.0 - np.asarray(geo.province_state_idx, dtype=np.float32)[land]
        pri, _rgba, owner = self._frame_arrays()
        n_reg = int(owner.shape[0])
        if pri.shape[0] == n:
            n_game = self._n_game_regions()
            n_ro = 0 if self.readonly is None else len(self.readonly.states)
            own = land & (pri >= 0) & (pri < n_game + n_ro)  # a game state or a read-only state
            out[own] = pri[own]
        b = self.bindings
        if b is not None and b.state_of_dense.shape[0] == n:
            done = out >= 0
            m = land & ~done & (b.state_of_dense >= 0)
            out[m] = n_reg + b.state_of_dense[m]
        return out

    def _frame_arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        f = self.frame
        empty = np.zeros(0, dtype=np.int32)
        if f is None or self.geo is None:
            return empty, np.zeros((0, 4), np.float32), empty
        pri = f.province_region_index
        if self.parent_dense is not None:  # finer layer: each piece takes its parent's region
            if self._mapped_frame is None or self._mapped_frame[0] is not f:
                pd_ = self.parent_dense
                ok = (pd_ >= 0) & (pd_ < pri.shape[0])
                mapped = np.full(pd_.shape[0], -1, dtype=np.int32)
                mapped[ok] = pri[pd_[ok]]
                rgba, owner = f.node_owner_rgba, f.region_owner_id
                b = self.readonly
                if b is not None and rgba.shape[0] == owner.shape[0]:
                    # read-only states get region indexes after the game's own; the game's states always win
                    n = owner.shape[0]
                    ro = b.state_of_dense
                    m = (ro >= 0) & (mapped < 0)
                    mapped[m] = n + ro[m]
                    rgba = np.vstack([rgba, np.asarray([b.countries[s.country].rgba for s in b.states], dtype=rgba.dtype)])
                    owner = np.concatenate([owner, np.asarray([READONLY_OWNER0 + s.country for s in b.states], dtype=owner.dtype)])
                wd = self.world_display
                fits = int(pd_.max(initial=-1)) < pri.shape[0]
                if wd is not None and rgba.shape[0] == owner.shape[0]:
                    # CLOSURE-04: the year's display polities/statuses fill every land piece nobody else has
                    if pri.shape[0] == 0:  # a scenario without province geography: only the display is drawn
                        fits = True
                    n = owner.shape[0]
                    e = wd.entity_of_dense
                    m = (e >= 0) & (mapped < 0)
                    mapped[m] = n + e[m]
                    rgba = np.vstack([rgba.reshape(-1, 4), np.asarray([x.rgba for x in wd.entities], dtype=np.float32)]).astype(rgba.dtype)
                    owner = np.concatenate([owner, DISPLAY_OWNER0 + np.arange(len(wd.entities), dtype=owner.dtype)])
                self._mapped_frame = (f, mapped, fits, rgba, owner)
            _f, mapped, fits, rgba, owner = self._mapped_frame
            if not fits:
                return empty, np.zeros((0, 4), np.float32), empty
            return mapped, rgba, owner
        if pri.shape[0] != self.geo.n_provinces:
            return empty, np.zeros((0, 4), np.float32), empty
        return pri, f.node_owner_rgba, f.region_owner_id

    # ------------------------------------------------------------------ GL
    def initializeGL(self) -> None:
        try:
            import moderngl

            from game.renderer.globe.gpu import GlobeRenderer

            self._ctx = moderngl.create_context(require=330)
            self._renderer = GlobeRenderer(self._ctx)
            from PySide6.QtCore import QCoreApplication
            self.context().aboutToBeDestroyed.connect(self._release_feedback)
            QCoreApplication.instance().aboutToQuit.connect(self._release_feedback)
            info = self._ctx.info
            self.gl_renderer_name = f"{info.get('GL_RENDERER', '?')} / GL {info.get('GL_VERSION', '?')}"
            self.using_gpu = True
            self.gpu_error = ""
            self._geo_dirty = self._state_dirty = True
        except Exception as exc:
            self._disable_gpu("초기화", exc)

    def _release_feedback(self):
        if self._renderer is not None and self.isValid():
            self.makeCurrent()
            try:
                r = self._renderer
                if r.feedback is not None:
                    r.feedback.release()
                    r.feedback = None
                if r.mesh.anchors is not None:
                    r.mesh.anchors.release()
                    r.mesh.anchors = None
            finally:
                self.doneCurrent()

    def hideEvent(self, event):
        self._wheel = None
        self._pointer = None
        self._publish_hover(-1)
        self._release_feedback()
        super().hideEvent(event)

    def _disable_gpu(self, stage: str, exc: Exception) -> None:
        self.using_gpu = False
        self._renderer = None
        self.gpu_error = f"{stage} 실패 — {type(exc).__name__}: {exc}"
        log.warning("globe GPU path disabled (%s); using 2D software map", self.gpu_error, exc_info=exc)

    def renderer_status(self) -> dict[str, object]:
        return {"gpu": self.using_gpu, "renderer": self.gl_renderer_name, "error": self.gpu_error,
                "frames_drawn": self.frames_drawn, "last_frame_ms": round(self.last_frame_ms, 3),
                "lod_level": self.lod.level, "frame_serial": self.last_record.serial if self.last_record else 0}

    def paintGL(self) -> None:
        t0 = time.perf_counter()
        w, h = max(1, self.width()), max(1, self.height())
        self.camera.mesh_enabled = bool(self.using_gpu and self._renderer is not None
                                        and self._renderer.mesh.active
                                        and w*h*self.devicePixelRatio()**2 <= 2560*1440)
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
                    self._coast_dirty = True
                if getattr(self, "_coast_dirty", True):
                    self._renderer.set_coast_masks(self.coast_mask_textures())
                    self._coast_dirty = False
                if self._state_dirty:
                    self._renderer.set_province_state(*self._province_arrays())
                    self._renderer.set_paper(self.style.paper_texture)
                    self._state_dirty = False
                ov = self.review_overlay
                want_key = ov.meta.get("code_sha256", "") if ov is not None else ""
                if self._overlay_dirty or (ov is not None and self.review_overlay_visible
                                           and self._renderer.overlay_key != want_key):
                    if ov is None:
                        self._renderer.set_overlay(None)
                    elif self.review_overlay_visible:  # upload lazily, on first show
                        self._renderer.set_overlay(ov.code, want_key)
                    self._overlay_dirty = False
                fbo = self._ctx.detect_framebuffer(self.defaultFramebufferObject())
                if fbo.size[0] > 0 and fbo.size[1] > 0:
                    dev = (int(fbo.size[0]), int(fbo.size[1]))  # Qt's own framebuffer size wins
                r = self._renderer
                if self._pointer is not None and self.hover_dense >= 0:
                    # Suppress even a single frame of stale highlighting while moving.
                    old = self.last_record
                    if (old is None or old.snapshot != snap or old.device_size != dev
                            or old.size != (w, h) or r.mesh.heights.pending is not None
                            or (snap.site and not r.mesh.compare and r.mesh.frame is None)):
                        self._publish_hover(-1)
                self._renderer.render(fbo, (0, 0, dev[0], dev[1]), snap, self.style, level,
                                      mode=MODE_ID if self.debug_id_mode else MODE_NORMAL,
                                      selected_region=self._effective_selected(), hover_dense=self.hover_dense,
                                      overlay_colors=(ov.class_rgba if ov is not None and self.review_overlay_visible
                                                      else None))
                delay = False
                try:
                    delay = self._frame_feedback(snap, dev, w, h)
                except Exception:
                    self._publish_hover(-1)
                    log.exception("Globe feedback unavailable")
                finally:
                    fbo.use()
                    self._ctx.viewport = (0, 0, *dev)
                # Keep the full globe visible while optional local relief streams in.
                if (delay or self._renderer.mesh.heights.pending is not None
                        or (self._renderer.relief.pending is not None and not self.debug_id_mode
                            and not self.review_overlay_visible)):
                    if not hasattr(self, "_relief_timer"):
                        from PySide6.QtCore import QTimer
                        self._relief_timer = QTimer(self)
                        self._relief_timer.setSingleShot(True)
                        self._relief_timer.timeout.connect(self.update)
                    if not self._relief_timer.isActive():
                        self._relief_timer.start(12 if delay else 25)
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
    def map_label_candidates(self) -> list[Label]:
        """LABELS-01: every text the map may draw, whatever the zoom level, map mode or review overlay."""
        return [] if self.labels is None else list(self._map_label_cache()[1])

    def _map_label_cache(self):
        key = (id(self.frame), tuple(sorted(self.owner_names.items())), tuple(sorted(self.country_homes.items())))
        if self._label_cache is None or self._label_cache[0] != key:
            pri, _rgba, owner = self._frame_arrays()
            named = {v for v in self.owner_names.values() if v}  # an owner without a name gets no label (no "#id")
            cands = sorted((lb for lb in self.labels.country_labels(pri, owner, self.owner_names, self.country_homes)
                            if lb.text in named), key=lambda lb: (-lb.weight, lb.text))
            self._label_cache = (key, cands, np.array([c.lat for c in cands]), np.array([c.lon for c in cands]))
        return self._label_cache

    def _paint_labels(self, painter: QPainter, snap: CameraSnapshot, level: int, w: int, h: int, aspect: float) -> None:
        self.labels_drawn = []  # texts actually placed in the last frame (checked by tests and the smoke run)
        if self.labels is None:
            return
        # LABELS-01: the map shows country names only, at every zoom level and in every map mode. State,
        # province and place names appear in the detail panel of a clicked state, never on the map. A
        # country label needs a real current owner (the simulation's region owner); unowned or unbound
        # land gets no name, so a modern adm0 is never presented as a country.
        _key, cands, lat, lon = self._map_label_cache()
        if not cands:
            return
        x, y, vis = self._project("label", snap, lat, lon, aspect)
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
            self.labels_drawn.append(lb.text)
            painter.save()
            painter.translate(float(sx[k]), float(sy[k]))
            painter.strokePath(path, halo_pen)  # paper-coloured outline keeps text readable over border ink
            painter.fillPath(path, ink)
            painter.restore()

    def _paint_markers(self, painter: QPainter, snap: CameraSnapshot, level: int, w: int, h: int, aspect: float) -> None:
        self.markers_drawn = 0
        if not self.marker_kind:
            return
        x, y, vis = self._project("marker", snap, self.marker_lat, self.marker_lon, aspect)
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
            rgbf = np.clip(colors[np.maximum(small, 0), :3], 0, 1)
            ov = self.review_overlay
            if ov is not None and self.review_overlay_visible:
                cl = ov.code[::2, ::2] & 15
                c = ov.class_rgba[cl]
                rgbf = rgbf * (1 - c[..., 3:4]) + c[..., :3] * c[..., 3:4]
            rgb = np.ascontiguousarray((rgbf * 255).astype(np.uint8))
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
                if rec.snapshot.site:
                    log.warning("Mesh pick unavailable; suppressing incorrect sphere pick: %s", exc)
                    return -1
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

    def _publish_hover(self, dense):
        if dense != self.hover_dense:
            self.hover_dense = dense
            self.province_hovered.emit(dense)
            self.update()

    def leaveEvent(self, event):
        self._wheel = None
        self._pointer = None
        self._publish_hover(-1)
        super().leaveEvent(event)

    def _frame_feedback(self, snap, dev, w, h):
        """Called in the GL section after the front surface has been resolved."""
        r = self._renderer
        mesh = r.mesh
        self._anchor_xy = {}
        wait = False
        if mesh.frame is not None and self.show_labels and not self.debug_id_mode:
            from .gpu import VERTEX_SHADER
            from .surface_feedback import AnchorBatch
            from .earth_mesh import SIDE

            coords = []
            for kind in ("marker", "label"):
                if kind == "marker":
                    if not self.marker_kind:
                        continue
                    lat, lon = self.marker_lat, self.marker_lon
                else:
                    if self.labels is None:
                        continue
                    _, cands, lat, lon = self._map_label_cache()
                    if not cands:
                        continue
                x, y, vis = project_latlon(snap, lat, lon, dev[0] / dev[1])
                # Keep a margin for anchors lifted into the view.
                idx = np.flatnonzero(vis & (np.abs(x) < 1.4) & (np.abs(y) < 1.4))
                coords.extend((kind, k, lat[k], lon[k]) for k in idx[:AnchorBatch.LIMIT])
                self._anchor_xy[kind] = x, y, np.zeros_like(vis)
            if coords:
                if mesh.anchors is None:
                    mesh.anchors = AnchorBatch(self._ctx, mesh.vertex, VERTEX_SHADER, SIDE)
                kinds, indices, lat, lon = zip(*coords[:AnchorBatch.LIMIT])
                values = mesh.anchors.update(mesh, np.array(lat), np.array(lon))
                if values is None:
                    wait = True
                else:
                    for kind, k, (x, y, shown, _) in zip(kinds, indices, values):
                        xs, ys, vis = self._anchor_xy[kind]
                        xs[k], ys[k], vis[k] = x, y, bool(shown)
        if self._wheel is not None:
            # A first wheel event can arrive before any mouse move. Use the
            # same nonblocking one-pixel stream and collapse a burst.
            steps, dx, dy, drawn, size = self._wheel
            if (snap, dev) == (drawn, size) and mesh.frame is not None:
                if r.poll_hover(snap, dev, dx, dy) is None:
                    return True
                self._zoom_surface(steps, dx, dy, drawn, size)
            self._wheel = None
        if self._pointer is not None and not self._dragged:
            x, y = self._pointer
            if 0 <= x < w and 0 <= y < h:
                dx, dy = int(x * (dev[0]/w)), int(y * (dev[1]/h))
                current = r.poll_hover(snap, dev, dx, dy)
                wait |= current is None
                self._publish_hover(-1 if current is None else current)
            else:
                self._publish_hover(-1)
        return wait

    def _project(self, kind, snap, lat, lon, aspect):
        if kind in self._anchor_xy:
            return self._anchor_xy[kind]
        return project_latlon(snap, lat, lon, aspect)

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self._wheel = None
            self._press = (ev.position().x(), ev.position().y())
            self._last = self._press
            self._dragged = False

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:
        x, y = ev.position().x(), ev.position().y()
        self._pointer = x, y
        if self._press is not None and ev.buttons() & Qt.MouseButton.LeftButton:
            if abs(x - self._press[0]) + abs(y - self._press[1]) > CLICK_SLOP_PX:
                self._dragged = True
            if self._dragged and self.using_gpu:
                self._publish_hover(-1)
                self.camera.rotate_by(x - self._last[0], y - self._last[1], self.height())
                self.update()
            self._last = (x, y)
            return
        d = self.pick_at(x, y)
        self._publish_hover(d)

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:
        if ev.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        if not self._dragged:
            dense = self.pick_at(ev.position().x(), ev.position().y())
            self._pointer = (ev.position().x(), ev.position().y())
            self._publish_hover(dense)
            self.province_clicked.emit(dense)
            region = region_of_dense(dense, self._frame_arrays()[0])
            ro = self.readonly_state_at(dense)
            if ro is not None:  # a read-only state: reported by its permanent uid, never as a game region
                self.selected_region = -1
                self._ro_selected_uid = ro.region_uid
                self.readonly_state_selected.emit(ro.region_uid)
                self.update()
            elif 0 <= region < self._n_game_regions():  # display polities/statuses select nothing
                self._ro_selected_uid = -1
                self.selected_region = region
                self.region_selected.emit(region)
                self.update()
        if self._dragged:
            self._dragged = False
            self.update()
        self._press = None

    def mouseDoubleClickEvent(self, ev: QMouseEvent) -> None:
        self.reset_view()

    def wheelEvent(self, ev: QWheelEvent) -> None:
        steps = ev.angleDelta().y() / 120.0
        if steps and self.using_gpu:
            w, h = max(1, self.width()), max(1, self.height())
            x, y = self._pointer = ev.position().x(), ev.position().y()
            self._publish_hover(-1)
            rec = self._frame_for_pick()
            r = self._renderer
            if rec.gpu and rec.snapshot.site and r is not None and r.mesh.frame is not None:
                dx, dy = self.device_pixel(rec, x, y)
                key = r.hit_key(rec.snapshot, rec.device_size, dx, dy)
                if self._wheel is not None:
                    steps += self._wheel[0]
                if r.hit is not None and r.hit[0] == key:
                    self._wheel = None
                    self._zoom_surface(steps, dx, dy, rec.snapshot, rec.device_size)
                else:
                    self._wheel = steps, dx, dy, rec.snapshot, rec.device_size
            else:
                self._wheel = None
                self.camera.zoom_at(steps, *ndc_of_pixel(x, y, w, h), w / h)
            self.update()
        ev.accept()

    def _zoom_surface(self, steps, dx, dy, drawn, size):
        r = self._renderer
        sample = r.hit[1]
        surface = sample[:3].astype(float) if sample[3] >= 0 else None
        self.camera.zoom_at(steps, *ndc_of_pixel(dx, dy, *size), size[0] / size[1],
                            surface, drawn)
        if surface is not None:
            r.mesh.zoom_link = self.camera.snapshot()
        self.update()
