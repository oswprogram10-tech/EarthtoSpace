"""ModernGL renderer for a RenderFrame. Owns its GL objects; ``release()`` frees them once.

Targets: LIT (RGBA16F) and EMISSIVE (RGBA16F) with a 24-bit depth buffer, composited into the caller's
framebuffer. GPU time per frame is measured with a GL timer query when the driver supports one.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict

import numpy as np

from . import shaders as S
from .frame import RenderFrame

STYLE = {"star": 0, "albedo": 1, "height": 2, "banded": 3, "flat": 4}
SUN_DISC_RAD = math.radians(0.53)
BUMP = 1.0  # slope exaggeration for height-shaded bodies. TODO(balance): presentation
STAR_EMIS_GAIN = 1.4  # a star model's glTF emission x the existing disc's own factor (BODY_FS). TODO(balance)
NO_GL_ERROR = "GL_NO_ERROR"
MODEL_PASSES = 3  # passes of one frame that may draw models; one more without any model is the last resort
GL_ERROR_DRAIN = 16  # most GL errors read in one go. OpenGL keeps one flag per kind of error (a handful), so errors
#                      that do not stop within this many reads mean the context itself keeps failing (lost, reset):
#                      a fault of the frame, never blamed on a model. A safety bound, not a balance number.


class _ContextFault(Exception):
    """GL errors that do not stop: not a model's fault, so no model is marked failed for good."""


class _ModelPassFailed(Exception):
    """A model failed while this pass was drawing: what it already wrote (colour, emission, depth) cannot be taken
    back, so the pass is dropped (never composited) and the frame is drawn again from a clean clear."""


def site_mesh(heights_up: np.ndarray, half: float) -> tuple[np.ndarray, np.ndarray]:
    """Grid mesh (N*N vertices: pos3, normal3, uv2) and triangle indices, ENU metres. heights_up: (N, N) up
    coordinate (height + curvature), row 0 = north edge."""
    n = heights_up.shape[0]
    xs = np.linspace(-half, half, n)
    e, nn = np.meshgrid(xs, xs[::-1])
    up = heights_up.astype(np.float64)
    dx = xs[1] - xs[0]
    ge = np.gradient(up, dx, axis=1)
    gn = -np.gradient(up, dx, axis=0)  # rows run north -> south
    nrm = np.stack([-ge, np.ones_like(up), -gn], -1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
    u, v = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    verts = np.concatenate([np.stack([e, up, nn], -1), nrm, np.stack([u, v], -1)], -1).astype(np.float32).reshape(-1, 8)
    i = np.arange(n * n).reshape(n, n)
    a, b, c, d = i[:-1, :-1], i[:-1, 1:], i[1:, :-1], i[1:, 1:]
    idx = np.stack([a, c, b, b, c, d], -1).astype(np.int32).reshape(-1)
    return verts, idx


def curvature_up(half: float, n: int, radius_m: float) -> np.ndarray:
    xs = np.linspace(-half, half, n)
    e, nn = np.meshgrid(xs, xs)
    rho2 = e * e + nn * nn
    return (np.sqrt(np.maximum(radius_m * radius_m - rho2, 0.0)) - radius_m).astype(np.float64)


def cast_shadow(up: np.ndarray, half: float, sun_enu, max_steps: int | None = None) -> np.ndarray:
    """1 = lit, 0 = shadowed: march from every cell toward the sun over the heightfield (row 0 = north)."""
    n = up.shape[0]
    s = np.asarray(sun_enu, np.float64)
    s /= np.linalg.norm(s)
    if s[1] <= -0.02:
        return np.zeros_like(up, np.float32)
    horiz = math.hypot(s[0], s[2])
    lit = np.ones((n, n), bool)
    if horiz < 1e-6:
        return lit.astype(np.float32)
    dx = 2.0 * half / (n - 1)
    elev = math.atan2(s[1], horiz)
    step_c, step_r = s[0] / horiz, -s[2] / horiz  # columns go east, rows go south
    rr, cc = np.meshgrid(np.arange(n, dtype=np.float64), np.arange(n, dtype=np.float64), indexing="ij")
    steps = max_steps or int(n * 1.5)
    horizon = np.full((n, n), -np.inf)  # steepest terrain angle seen toward the sun (tangent)
    for k in range(1, steps):
        r = rr + step_r * k
        c = cc + step_c * k
        inside = (r >= 0) & (r <= n - 1) & (c >= 0) & (c <= n - 1)
        if not inside.any():
            break
        r0 = np.clip(np.floor(r).astype(np.int64), 0, n - 2)
        c0 = np.clip(np.floor(c).astype(np.int64), 0, n - 2)
        fr, fc = np.clip(r - r0, 0, 1), np.clip(c - c0, 0, 1)
        h = (up[r0, c0] * (1 - fc) + up[r0, c0 + 1] * fc) * (1 - fr) + (up[r0 + 1, c0] * (1 - fc) + up[r0 + 1, c0 + 1] * fc) * fr
        np.maximum(horizon, np.where(inside, (h - up) / (k * dx), -np.inf), out=horizon)
    # the sun is a disc (0.53 deg): the lit fraction ramps across it, so grazing light gives penumbrae, not stripes
    return np.clip((elev - np.arctan(horizon)) / SUN_DISC_RAD + 0.5, 0.0, 1.0).astype(np.float32)


EDGE_FEATHER = 0.12  # outer band of the patch eased to the datum sphere. TODO(balance): presentation


def edge_feather(n: int, band: float = EDGE_FEATHER) -> np.ndarray:
    """1 inside, easing to 0 at the patch edge, so the mesh meets the host sphere (cut away under it) with no gap."""
    xs = np.abs(np.linspace(-1.0, 1.0, n))
    m = np.maximum(xs[None, :], xs[:, None])
    t = np.clip((1.0 - m) / band, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


STAR_GLOW_R = 2.3  # the star glow fades under 0.02 inside sqrt(1 + 4.1) radii (BODY_FS); the bound adds a margin


def bound_radius(style: str, flattening: float, ring_outer: float | None) -> float:
    """Radius (in body radii) of a sphere around everything BODY_FS can draw for one body."""
    rb = 1.0 / max(1.0 - flattening, 1e-6)
    if style == "star":
        rb = max(rb, STAR_GLOW_R)
    if ring_outer is not None:
        rb = max(rb, ring_outer)
    return rb * 1.002


def screen_rect(ro, rb: float, basis, tanv, w: int, h: int):
    """Pixel rectangle (x, y, w, h) holding a sphere of radius rb around the body, seen from ro (eye - centre,
    body radii, render axes); None when it is wholly behind the eye or off screen; (0, 0, w, h) when the eye is
    near or inside it. Exact tangent bounds per screen axis, so drawing only inside it changes no pixel."""
    r, u, f = (np.asarray(a, np.float64) for a in basis)
    c = -np.asarray(ro, np.float64)
    X, Y, Z = float(c @ r), float(c @ u), float(c @ f)
    if Z < -rb:
        return None
    full = (0, 0, w, h)

    def extent(a: float, tan_half: float):
        d = math.hypot(a, Z)
        if d <= rb * 1.0001:
            return None
        th, al = math.atan2(a, Z), math.asin(rb / d)
        lo = -math.inf if th - al <= -math.pi / 2 else math.tan(th - al) / tan_half
        hi = math.inf if th + al >= math.pi / 2 else math.tan(th + al) / tan_half
        return lo, hi

    ex, ey = extent(X, tanv[0]), extent(Y, tanv[1])
    if ex is None or ey is None:
        return full
    if ex[0] > 1.0 or ex[1] < -1.0 or ey[0] > 1.0 or ey[1] < -1.0:
        return None
    x0 = max(0, int(math.floor((max(ex[0], -1.0) + 1.0) * 0.5 * w)) - 1)
    x1 = min(w, int(math.ceil((min(ex[1], 1.0) + 1.0) * 0.5 * w)) + 1)
    y0 = max(0, int(math.floor((max(ey[0], -1.0) + 1.0) * 0.5 * h)) - 1)
    y1 = min(h, int(math.ceil((min(ey[1], 1.0) + 1.0) * 0.5 * h)) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


_BOX = None


def _box() -> tuple[np.ndarray, np.ndarray]:
    global _BOX
    if _BOX is None:
        faces = [((1, 0, 0), [(.5, 0, -.5), (.5, 1, -.5), (.5, 1, .5), (.5, 0, .5)]),
                 ((-1, 0, 0), [(-.5, 0, .5), (-.5, 1, .5), (-.5, 1, -.5), (-.5, 0, -.5)]),
                 ((0, 1, 0), [(-.5, 1, -.5), (-.5, 1, .5), (.5, 1, .5), (.5, 1, -.5)]),
                 ((0, 0, 1), [(.5, 0, .5), (.5, 1, .5), (-.5, 1, .5), (-.5, 0, .5)]),
                 ((0, 0, -1), [(-.5, 0, -.5), (-.5, 1, -.5), (.5, 1, -.5), (.5, 0, -.5)])]
        v, ix = [], []
        for nrm, quad in faces:
            b = len(v)
            for p in quad:
                v.append((*p, *nrm))
            ix += [b, b + 1, b + 2, b, b + 2, b + 3]
        _BOX = (np.asarray(v, np.float32), np.asarray(ix, np.int32))
    return _BOX


class EngineRenderer:
    def __init__(self, ctx, assets, site_radius_m=None):
        import moderngl

        self.mgl = moderngl
        self.ctx = ctx
        self.assets = assets
        self.site_radius_m = site_radius_m or (lambda site_id: 1.0)
        self.frames_drawn = 0
        self.last_cpu_ms = 0.0
        self.last_gpu_ms = None
        self.last_shadow_ms = 0.0
        self.uploads_ms: dict = {}
        self._released = False
        made = []  # everything made so far: released (once, newest first) if the renderer cannot be completed

        def mk(obj):
            made.append(obj)
            return obj

        try:
            quad = np.array([-1, -1, 3, -1, -1, 3], np.float32)
            self.quad = mk(ctx.buffer(quad.tobytes()))
            self.p_body = mk(ctx.program(vertex_shader=S.FULLSCREEN_VS, fragment_shader=S.BODY_FS))
            self.p_sky = mk(ctx.program(vertex_shader=S.FULLSCREEN_VS, fragment_shader=S.SKY_FS))
            self.p_comp = mk(ctx.program(vertex_shader=S.FULLSCREEN_VS, fragment_shader=S.COMPOSITE_FS))
            self.p_line = mk(ctx.program(vertex_shader=S.LINE_VS, fragment_shader=S.LINE_FS))
            self.p_mark = mk(ctx.program(vertex_shader=S.MARKER_VS, fragment_shader=S.MARKER_FS))
            self.p_terr = mk(ctx.program(vertex_shader=S.TERRAIN_VS, fragment_shader=S.TERRAIN_FS))
            self.p_sea = mk(ctx.program(vertex_shader=S.TERRAIN_VS, fragment_shader=S.SEA_FS))
            self.p_prop = mk(ctx.program(vertex_shader=S.PROP_VS, fragment_shader=S.PROP_FS))
            self.v_body = mk(ctx.vertex_array(self.p_body, [(self.quad, "2f", "in_pos")]))
            self.v_sky = mk(ctx.vertex_array(self.p_sky, [(self.quad, "2f", "in_pos")]))
            self.v_comp = mk(ctx.vertex_array(self.p_comp, [(self.quad, "2f", "in_pos")]))
            corners = np.array([-1, -1, 1, -1, -1, 1, 1, -1, 1, 1, -1, 1], np.float32)
            self.corners = mk(ctx.buffer(corners.tobytes()))
            bv, bi = _box()
            self.box_vbo, self.box_ibo = mk(ctx.buffer(bv.tobytes())), mk(ctx.buffer(bi.tobytes()))
            self._query = None
            try:
                self._query = mk(ctx.query(time=True))
            except Exception:  # noqa: BLE001 - no timer queries on this driver
                self._query = None
        except BaseException:
            self._released = True
            for o in reversed(made):
                try:
                    o.release()
                except Exception:  # noqa: BLE001
                    pass
            raise
        self.textures: dict = {}
        self.sites: dict = {}  # (site, level) -> dict of GL objects + shadow state
        self.targets = None
        self._tsize = None
        self._dynamic = []  # per-frame buffers to release
        # the model program is made on the first registered model only (never with the hook off); if it cannot be
        # made, every model is drawn the existing way and the renderer itself goes on
        self.p_model = None
        self.model_program_error = ""
        self.model_gpu: OrderedDict = OrderedDict()  # ModelRef.key -> GL objects of a registered body model
        self.models_drawn: list[str] = []  # bodies drawn with their registered model in the last frame
        self.frame_passes = 0  # passes the last frame needed (more than 1 only after a model failed while drawing)
        self.gl_fault = ""  # the last frame: why models were left out of it (GL errors that never stopped), or ""
        self.gl_stale_errors = 0  # the last frame: GL errors left by earlier work, cleared before a model's own work
        self.gl_faults = 0  # frames (passes) so far where GL errors never stopped
        self.model_failures: dict = {}  # ModelRef.key -> reason (upload or draw failed: the existing way instead)

    # ------------------------------------------------------------------ resources
    def _targets(self, w: int, h: int):
        if self._tsize != (w, h):
            if self.targets is not None:
                for o in self.targets:
                    o.release()
            lit = self.ctx.texture((w, h), 4, dtype="f2")
            emis = self.ctx.texture((w, h), 4, dtype="f2")
            depth = self.ctx.depth_renderbuffer((w, h))
            fbo = self.ctx.framebuffer(color_attachments=[lit, emis], depth_attachment=depth)
            self.targets = (fbo, lit, emis, depth)
            self._tsize = (w, h)
        return self.targets

    def texture(self, key: str, level: int):
        k = (key, level)
        if k not in self.textures:
            t0 = time.perf_counter()
            a = self.assets.get(key, level)
            if a.dtype == np.uint8:
                tex = self.ctx.texture((a.shape[1], a.shape[0]), a.shape[2], np.ascontiguousarray(a).tobytes())
            else:
                tex = self.ctx.texture((a.shape[1], a.shape[0]), 1, np.ascontiguousarray(a, np.float32).tobytes(), dtype="f4")
            tex.repeat_x, tex.repeat_y = True, False
            tex.filter = (self.mgl.LINEAR, self.mgl.LINEAR)
            self.textures[k] = tex
            self.uploads_ms[k] = (time.perf_counter() - t0) * 1000.0
        return self.textures[k]

    def _site(self, sd, frame: RenderFrame):
        k = (sd.id, sd.lod)
        st = self.sites.get(k)
        if st is None:
            t0 = time.perf_counter()
            field = self.assets.get(sd.asset, sd.lod)
            n = field.shape[0]
            half = self._half(sd.id)
            curv = curvature_up(half, n, self.site_radius_m(sd.id))
            if sd.style == "coast":
                land = np.clip((field - 0.5) * 2.0, -1.0, 1.0)
                relief = np.where(land > 0, 70.0 * np.sqrt(np.maximum(land, 0.0)), 30.0 * land)  # land rises, sea floor drops
            else:
                relief = field.astype(np.float64)
            fe = edge_feather(n)
            # land eases to the datum at the edge (meets the host sphere); a sea floor keeps its depth, the
            # water surface (at the datum, up to the edge) covers it, so the two never share a depth
            up = curv + (np.where(relief > 0, relief * fe, relief) if sd.style == "coast" else relief * fe)
            verts, idx = site_mesh(up, half)
            vbo, ibo = self.ctx.buffer(verts.tobytes()), self.ctx.buffer(idx.tobytes())
            vao = self.ctx.vertex_array(self.p_terr, [(vbo, "3f 3f 2f", "in_pos", "in_normal", "in_uv")], ibo)
            ftex = self.ctx.texture((n, n), 1, np.ascontiguousarray(field, np.float32).tobytes(), dtype="f4")
            ftex.filter = (self.mgl.LINEAR, self.mgl.LINEAR)
            ftex.repeat_x = ftex.repeat_y = False
            st = {"vbo": vbo, "ibo": ibo, "vao": vao, "field": ftex, "up": up, "half": half, "shadow": None,
                  "shadow_sun": None, "sea": None, "props": None, "props_key": None}
            if sd.style == "coast":
                flat = curv.copy()
                sv, si = site_mesh(flat, half)
                svbo, sibo = self.ctx.buffer(sv.tobytes()), self.ctx.buffer(si.tobytes())
                st["sea"] = (svbo, sibo, self.ctx.vertex_array(self.p_sea, [(svbo, "3f 3f 2f", "in_pos", "in_normal", "in_uv")], sibo))
            self.sites[k] = st
            self.uploads_ms[k] = (time.perf_counter() - t0) * 1000.0
        sun = np.asarray(sd.sun_enu, np.float64)
        if st["shadow_sun"] is None or float(np.dot(st["shadow_sun"], sun)) < math.cos(math.radians(0.25)):
            t0 = time.perf_counter()
            sh = cast_shadow(st["up"], st["half"], sun)
            if st["shadow"] is None:
                st["shadow"] = self.ctx.texture(sh.shape[::-1], 1, sh.tobytes(), dtype="f4")
                st["shadow"].filter = (self.mgl.LINEAR, self.mgl.LINEAR)
                st["shadow"].repeat_x = st["shadow"].repeat_y = False
            else:
                st["shadow"].write(sh.tobytes())
            st["shadow_sun"] = sun
            st["shadow_lit_fraction"] = float(sh.mean())
            self.last_shadow_ms = (time.perf_counter() - t0) * 1000.0
        return st

    def _half(self, site_id: str) -> float:
        return float(self._halfs.get(site_id, 1.0)) if hasattr(self, "_halfs") else 1.0

    def set_site_sizes(self, halfs: dict) -> None:
        self._halfs = dict(halfs)

    # ------------------------------------------------------------------ registered body models
    def _release_model(self, key) -> None:
        g = self.model_gpu.pop(key, None)
        if g is None:
            return
        for o in g["objs"]:
            try:
                o.release()
            except Exception:  # noqa: BLE001
                pass

    def _prune_models(self, fr: RenderFrame) -> None:
        """Only the models of this frame stay on the GPU (a body that left the frame, changed level, or lost its
        rights is released here)."""
        keep = fr.model_keys if fr.model_keys is not None else frozenset()
        for k in [k for k in self.model_gpu if k not in keep]:
            self._release_model(k)

    def _model_program(self):
        """The model program, made once on first use; None when it cannot be made. Its failure is kept (no model is
        drawn again) only when it is the program's own: when GL errors that never stop come with it, the context is
        at fault (a frame fault) and the program is tried again in a later frame."""
        if self.p_model is None and not self.model_program_error and not self.gl_fault:
            try:
                self.p_model = self.ctx.program(vertex_shader=S.MODEL_VS, fragment_shader=S.MODEL_FS)
            except Exception as exc:  # noqa: BLE001 - no models, the existing picture; nothing is left made
                message = str(exc).strip()  # may be empty: gl.Error(""), blanks only, MemoryError()
                detail = message.splitlines()[0][:200] if message else ""
                why = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
                errs, cleared = self._gl_errors()
                if cleared:
                    self.model_program_error = why
                else:
                    self._fault(f"모델 셰이더를 만드는 중 GL 오류가 멈추지 않음({why})")
        return self.p_model

    def _model_failed(self, fr: RenderFrame, ref, reason: str) -> None:
        """Record once per model level; the source steps to a coarser level or the existing picture."""
        self.model_failures[ref.key] = reason
        if fr.models is not None:
            fr.models.fail(ref, reason)

    def _model(self, fr: RenderFrame, ref, star: bool = False):
        """GL objects of a registered model (made on first use), or None: the body is drawn the existing way."""
        g = self.model_gpu.get(ref.key)
        if g is not None:
            self.model_gpu.move_to_end(ref.key)
            return g
        if ref.key in self.model_failures or fr.models is None:
            return None
        if not self._drain_stale():  # what earlier work left is cleared, so the upload below is not blamed for it
            return None
        mesh = fr.models.get(ref)
        if mesh is None:
            return None
        if star and not mesh.emits:  # a star is light: a model with no glTF emission would draw it black
            self._model_failed(fr, ref, "발광 재질 없음(emissiveFactor 0): 별을 검게 그리지 않고 기존 그림")
            return None
        if self._model_program() is None:
            if self.model_program_error:  # the program's own failure: every model the existing way, for good
                self._model_failed(fr, ref, f"모델 셰이더를 만들 수 없음: {self.model_program_error}")
            return None  # else a frame fault: nothing is held against this model
        objs = []
        try:
            from .body_mesh import BLEND, CLAMP, fit_image

            t0 = time.perf_counter()
            limit = int(self.ctx.info.get("GL_MAX_TEXTURE_SIZE", 4096))
            texs = []
            for im in mesh.images:
                a = fit_image(im.rgba, limit)
                tex = self.ctx.texture((a.shape[1], a.shape[0]), 4, np.ascontiguousarray(a).tobytes(),
                                       internal_format=0x8C43 if im.srgb else None)  # GL_SRGB8_ALPHA8: sampled linear
                objs.append(tex)
                tex.build_mipmaps()
                tex.filter = (self.mgl.LINEAR_MIPMAP_LINEAR, self.mgl.LINEAR)
                texs.append(tex)
            parts = []
            for p in mesh.parts:
                vbo = self.ctx.buffer(np.ascontiguousarray(p.vertices, np.float32).tobytes())
                objs.append(vbo)
                ibo = self.ctx.buffer(np.ascontiguousarray(p.indices, np.uint32).tobytes())
                objs.append(ibo)
                vao = self.ctx.vertex_array(self.p_model, [(vbo, "3f 3f 2f", "in_pos", "in_normal", "in_uv")], ibo,
                                            index_element_size=4)
                objs.append(vao)
                parts.append((vao, p))
            for _vao, p in parts:  # mirrored repeat is drawn as repeat (presentation)
                for im, wrap in ((p.image, p.wrap), (p.emissive_image, p.emissive_wrap)):
                    if im is not None:
                        texs[im].repeat_x = wrap[0] != CLAMP
                        texs[im].repeat_y = wrap[1] != CLAMP
            errs, cleared = self._gl_errors()  # this upload's own errors (refused without an exception: memory, ...)
            if not cleared:
                raise _ContextFault(errs)
            if errs:
                raise RuntimeError(", ".join(errs))
            body = [x.vertices[:, :3] for x in mesh.parts if x.kind == "body"] or [x.vertices[:, :3] for x in mesh.parts]
            g = {"objs": objs, "texs": texs, "opaque": [x for x in parts if x[1].alpha_mode != BLEND],
                 "blend": [x for x in parts if x[1].alpha_mode == BLEND],
                 "occ_r": mesh.body_radius if (mesh.ring is not None or any(x.kind == "shell" for x in mesh.parts)) else 0.0,
                 "eq_r": float(np.hypot(*np.concatenate(body)[:, [0, 2]].astype(np.float64).T).max())}
        except Exception as exc:  # noqa: BLE001 - a model that cannot be uploaded is drawn the existing way
            for o in reversed(objs):  # each object made here is released exactly once, here
                try:
                    o.release()
                except Exception:  # noqa: BLE001
                    pass
            if isinstance(exc, _ContextFault):  # not this model: it may be tried again in a later frame
                self._fault(f"올리기 중 GL 오류가 멈추지 않음({', '.join(exc.args[0][-2:])})")
                return None
            more, cleared = self._gl_errors()  # what came with the exception (an allocation the driver refused, ...)
            if not cleared:  # ... with errors that never stop: the context, not this model
                self._fault(f"올리기 실패와 함께 GL 오류가 멈추지 않음({type(exc).__name__}: {exc})")
                return None
            extra = f" (+{', '.join(more)})" if more else ""
            self._model_failed(fr, ref, f"GPU 올리기 실패: {type(exc).__name__}: {exc}{extra}")
            return None
        self.model_gpu[ref.key] = g
        self.uploads_ms[ref.key] = (time.perf_counter() - t0) * 1000.0
        return g

    def _gl_errors(self) -> tuple[list[str], bool]:
        """Read (and so clear) the pending GL errors, at most GL_ERROR_DRAIN; -> (errors, cleared)."""
        errs = []
        for _ in range(GL_ERROR_DRAIN):
            e = self.ctx.error
            if e == NO_GL_ERROR:
                return errs, True
            errs.append(e)
        return errs, False

    def _fault(self, reason: str) -> None:
        """GL errors that never stop: no more models in this frame (the existing picture); nothing is recorded
        against a model, so the next frame tries the same models again."""
        if not self.gl_fault:
            self.gl_fault = reason
        self.gl_faults += 1

    def _drain_stale(self) -> bool:
        """Clear the errors earlier GL work left, before a model's own work; False (and a frame fault) when they do
        not stop. Within one frame, after a fault, always False: no further reads."""
        if self.gl_fault:
            return False
        stale, cleared = self._gl_errors()
        self.gl_stale_errors += len(stale)
        if not cleared:
            self._fault(f"GL 오류가 멈추지 않음({', '.join(stale[-2:])}): 이 프레임은 모델 없이 기존 그림")
        return cleared

    def _try_model(self, fr: RenderFrame, bd, g, tfbo, size) -> str:
        """Draw one model -> "drawn"; "skip" (nothing of it was drawn: GL errors from before it never stopped, the
        body is drawn the existing way in this pass); "redraw" (it drew, maybe in part, and failed: the caller drops
        this pass and draws the frame again). A failure of the model itself (an exception, or GL errors that appear
        after its stale ones were cleared) is recorded and its GL objects released once; GL errors that never stop
        are a frame fault instead and record nothing against the model. The GL state is set again in every case."""
        ctx, mgl = self.ctx, self.mgl
        if not self._drain_stale():
            return "skip"
        try:
            self._draw_model(fr, bd, g, tfbo)
            errs, cleared = self._gl_errors()
            if not cleared:
                raise _ContextFault(errs)
            if errs:
                raise RuntimeError(", ".join(errs))
            self.models_drawn.append(bd.id)
            return "drawn"
        except _ContextFault as exc:
            self._fault(f"그리기 중 GL 오류가 멈추지 않음({', '.join(exc.args[0][-2:])})")
            return "redraw"
        except Exception as exc:  # noqa: BLE001 - one model failing is one fallback, never a lost frame
            more, cleared = self._gl_errors()  # what the failed draw left behind
            if not cleared:
                self._fault(f"그리기 실패 뒤 GL 오류가 멈추지 않음({type(exc).__name__}: {exc})")
                return "redraw"
            self._release_model(bd.model.key)
            extra = f" (+{', '.join(more)})" if more else ""
            self._model_failed(fr, bd.model, f"그리기 실패: {type(exc).__name__}: {exc}{extra}")
            return "redraw"
        finally:
            tfbo.depth_mask = True
            tfbo.use()
            ctx.viewport = (0, 0, *size)
            ctx.scissor = None
            ctx.enable(mgl.DEPTH_TEST | mgl.BLEND)
            ctx.blend_func = mgl.SRC_ALPHA, mgl.ONE_MINUS_SRC_ALPHA
            ctx.depth_func = "<="

    def _draw_model(self, fr: RenderFrame, bd, g, tfbo) -> None:
        mgl, p = self.mgl, self.p_model
        ref = bd.model
        scale = ref.metres_per_unit * bd.display
        rot = np.asarray(bd.rot, np.float64)
        p["u_rot"].write(np.asarray(bd.rot, np.float32).T.tobytes())
        p["u_center"].value = bd.center
        p["u_scale"].value = float(scale)
        p["u_view"].write(fr.view_rot.T.tobytes())
        p["u_proj"].write(fr.proj.T.tobytes())
        p["u_near"].value, p["u_far"].value = fr.near, fr.far
        sun_b = rot.T @ np.asarray(bd.sun_dir, np.float64)
        p["u_sun_b"].value = tuple((sun_b / max(np.linalg.norm(sun_b), 1e-12)).astype(np.float32))
        p["u_si"].value = bd.sun_intensity
        p["u_ambient"].value = fr.ambient
        p["u_star"].value = 1 if bd.style == "star" else 0
        p["u_occ_r"].value = float(g["occ_r"] * scale)
        p["u_tex"].value = 0
        p["u_emis_tex"].value = 1
        p["u_emis_gain"].value = STAR_EMIS_GAIN if bd.style == "star" else 1.0
        self.ctx.scissor = None
        for group, write_depth in ((g["opaque"], True), (g["blend"], False)):
            if not group:
                continue
            tfbo.depth_mask = write_depth
            for vao, part in group:
                p["u_base"].value = part.base_color
                p["u_alpha_mode"].value = part.alpha_mode
                p["u_cutoff"].value = part.alpha_cutoff
                p["u_ring_part"].value = 1 if part.kind == "ring" else 0
                has = part.image is not None and part.has_uv
                p["u_has_tex"].value = 1 if has else 0
                if has:
                    g["texs"][part.image].use(0)
                p["u_emis"].value = part.emissive
                has_e = part.emissive_image is not None and part.has_uv
                p["u_has_emis_tex"].value = 1 if has_e else 0
                if has_e:
                    g["texs"][part.emissive_image].use(1)
                vao.render(mgl.TRIANGLES)
        tfbo.depth_mask = True

    # ------------------------------------------------------------------ frame
    def render(self, fbo, viewport, frame: RenderFrame) -> None:
        if self._released:
            raise RuntimeError("renderer released")
        t0 = time.perf_counter()
        x, y, w, h = viewport
        if self._query is not None:
            with self._query:
                self._frame(fbo, viewport, frame)
        else:
            self._frame(fbo, viewport, frame)
        self.last_cpu_ms = (time.perf_counter() - t0) * 1000.0
        self.frames_drawn += 1

    def read_depth(self) -> np.ndarray:
        """The depth target of the last frame (float, row 0 at the top); tests compare a fallback with a clean frame."""
        w, h = self._tsize
        fbo = self.ctx.framebuffer(depth_attachment=self.targets[3])  # depth only: reading it from the two-colour
        try:  # target left a GL error on Mesa
            return np.frombuffer(fbo.read(components=1, attachment=-1, dtype="f4"), np.float32).reshape(h, w)[::-1].copy()
        finally:
            fbo.release()

    def read_targets(self) -> tuple[np.ndarray, np.ndarray]:
        """(lit, emissive) RGBA float arrays of the last frame, row 0 at the top (tests: the two never mix)."""
        _, lit, emis, _ = self.targets
        w, h = self._tsize
        rd = lambda t: np.frombuffer(t.read(), np.float16).astype(np.float32).reshape(h, w, 4)[::-1].copy()  # noqa: E731
        return rd(lit), rd(emis)

    def gpu_ms(self) -> float | None:
        if self._query is None:
            return None
        try:
            return self._query.elapsed / 1e6
        except Exception:  # noqa: BLE001
            return None

    def _frame(self, out_fbo, viewport, fr: RenderFrame) -> None:
        """One frame. Normally one pass. A model that fails while drawing ends its pass before anything reaches
        ``out_fbo``; the failure is already recorded (that model is the existing picture from now on), so the next
        pass draws the frame as if that model had never been asked for. At most MODEL_PASSES passes draw models; a
        last pass draws none, so a frame always ends, after at most MODEL_PASSES + 1 passes. GL errors that never stop
        (``gl_fault``) leave every model out of the rest of the frame, recorded against none of them."""
        self.frame_passes = 0
        self.gl_fault, self.gl_stale_errors = "", 0
        for models in [True] * MODEL_PASSES + [False]:
            self.frame_passes += 1
            try:
                self._draw(out_fbo, viewport, fr, models)
                return
            except _ModelPassFailed:
                continue
        raise AssertionError("unreachable: the pass without models cannot fail on a model")  # pragma: no cover

    def _draw(self, out_fbo, viewport, fr: RenderFrame, models: bool = True) -> None:
        ctx, mgl = self.ctx, self.mgl
        _, _, w, h = viewport
        for b in self._dynamic:
            b.release()
        self._dynamic = []
        tfbo, lit, emis, _ = self._targets(w, h)
        tfbo.use()
        ctx.viewport = (0, 0, w, h)
        ctx.scissor = None  # a dropped pass may have stopped anywhere: a full clear, colour and depth
        tfbo.depth_mask = True
        tfbo.clear(0.0, 0.0, 0.0, 0.0, depth=1.0)
        r, u, f = fr.camera.basis()
        cam3 = np.column_stack([r, u, f]).astype(np.float32)
        t = math.tan(math.radians(fr.camera.fov_deg) * 0.5)
        tanv = (t * w / h, t)
        ctx.enable(mgl.DEPTH_TEST | mgl.BLEND)
        ctx.blend_func = mgl.SRC_ALPHA, mgl.ONE_MINUS_SRC_ALPHA
        ctx.depth_func = "<="

        if fr.sky == "air" and fr.site is not None:
            p = self.p_sky
            p["u_cam"].write(cam3.T.tobytes())
            p["u_tan"].value = tanv
            p["u_up"].value = tuple(np.asarray(fr.site.rot, np.float32)[:, 1])
            p["u_sun"].value = fr.site.sun_render
            p["u_si"].value = fr.site.sun_intensity
            ctx.disable(mgl.DEPTH_TEST)
            self.v_sky.render(mgl.TRIANGLES, 3)
            ctx.enable(mgl.DEPTH_TEST)

        if fr.orbit_lines:
            ctx.disable(mgl.DEPTH_TEST)
            self._lines(fr, [(pts, (0.22, 0.3, 0.42, 0.55), 1) for pts in fr.orbit_lines], 0.0)
            ctx.enable(mgl.DEPTH_TEST)

        self.models_drawn = []
        self._prune_models(fr)
        p = self.p_body
        p["u_cam"].write(cam3.T.tobytes())
        p["u_tan"].value = tanv
        p["u_near"].value = fr.near
        p["u_far"].value = fr.far
        p["u_ambient"].value = fr.ambient
        p["u_tex"].value = 0
        self.body_px = 0  # pixels the body passes cover (scissored), for the perf report
        for bd in fr.bodies:
            star = bd.style == "star"
            use = models and not self.gl_fault and bd.model is not None
            g = self._model(fr, bd.model, star) if use else None
            res = self._try_model(fr, bd, g, tfbo, (w, h)) if g is not None else "none"
            if res == "redraw":  # partly drawn, maybe: drop this pass, draw the frame again
                raise _ModelPassFailed(bd.id)
            drawn = res == "drawn"
            if drawn and not star:  # the registered mesh replaces the analytic body (and rings)
                continue
            ro, radius = bd.ro, bd.radius
            if drawn:  # the star's model is its disc: the existing glow only, starting at the model's own limb
                rm = max(g["eq_r"] * bd.model.metres_per_unit * bd.display, 1e-30)
                ro, radius = tuple(float(x) * bd.radius / rm for x in bd.ro), rm
            rect = screen_rect(ro, bound_radius(bd.style, bd.flattening, bd.rings.outer if bd.rings is not None else None),
                               (r, u, f), tanv, w, h)
            if rect is None:
                continue  # nothing of it on screen
            ctx.scissor = rect
            self.body_px += rect[2] * rect[3]
            p["u_glow_only"].value = 1 if drawn else 0
            p["u_ro"].value = ro
            p["u_R"].value = radius
            p["u_rot"].write(np.asarray(bd.rot, np.float32).T.tobytes())
            p["u_sun"].value = bd.sun_dir
            p["u_si"].value = bd.sun_intensity
            p["u_flat"].value = bd.flattening
            p["u_style"].value = STYLE.get(bd.style, 4)
            p["u_color"].value = bd.color
            cut = 0.0
            if fr.site is not None and fr.site.body == bd.id:
                m = np.asarray(bd.rot, np.float64).T @ np.asarray(fr.site.rot, np.float64)  # site ENU -> body-fixed
                p["u_cut_e"].value, p["u_cut_u"].value, p["u_cut_n"].value = (tuple(m[:, i].astype(np.float32)) for i in range(3))
                cut = self._half(fr.site.id) / max(bd.radius_m, 1.0)
                p["u_cut_off"].value = fr.site.cut_off
            p["u_cut_half"].value = cut
            p["u_bump"].value = BUMP / max(bd.radius_m, 1.0)  # metres of height per unit radius
            has = 0
            if bd.asset is not None and bd.lod >= 0:
                tex = self.texture(bd.asset, bd.lod)
                tex.use(0)
                p["u_texel"].value = (1.0 / tex.width, 1.0 / tex.height)
                has = 1
            elif bd.style in ("albedo", "height"):
                p["u_style"].value = 4  # asset missing: flat colour (the page offers the existing view)
            p["u_has_tex"].value = has
            if bd.rings is not None:
                rg = bd.rings
                p["u_ring"].value = (rg.inner, rg.outer, rg.inner_clear_v, rg.opacity)
                p["u_gap"].value = rg.gaps[0] if rg.gaps else (2.0, 2.0)
                p["u_ring_shadow"].value = rg.shadow_on_planet
                p["u_ring_color"].value = rg.color
            else:
                p["u_ring"].value = (0.0, 0.0, 0.0, 0.0)
            self.v_body.render(mgl.TRIANGLES, 3)
        ctx.scissor = None

        if fr.guide_lines:  # after the bodies, depth-tested: hidden where a body is in front
            self._lines(fr, [(g.pts, g.color, g.width) for g in fr.guide_lines], 1.0)

        if fr.site is not None:
            self._draw_site(fr)

        if fr.markers:
            data = np.array([[m.x, m.y, m.radius_px, 1.0 if m.on_screen else 0.0, *m.color] for m in fr.markers], np.float32)
            ibuf = ctx.buffer(data.tobytes())
            vao = ctx.vertex_array(self.p_mark, [(self.corners, "2f", "in_corner"), (ibuf, "4f 3f/i", "in_marker", "in_color")])
            self.p_mark["u_size"].value = (float(w), float(h))
            ctx.disable(mgl.DEPTH_TEST)
            vao.render(mgl.TRIANGLES, 6, instances=len(fr.markers))
            ctx.enable(mgl.DEPTH_TEST)
            self._dynamic += [vao, ibuf]

        # composite into the caller's framebuffer
        out_fbo.use()
        ctx.viewport = viewport
        ctx.disable(mgl.DEPTH_TEST | mgl.BLEND)
        lit.use(0)
        emis.use(1)
        self.p_comp["u_lit"].value = 0
        self.p_comp["u_emis"].value = 1
        self.p_comp["u_exposure"].value = fr.exposure
        self.p_comp["u_emissive_gain"].value = fr.emissive_gain
        self.v_comp.render(mgl.TRIANGLES, 3)

    def _lines(self, fr: RenderFrame, lines, over: float) -> None:
        ctx, p = self.ctx, self.p_line
        p["u_vp"].write((fr.proj @ fr.view_rot).astype(np.float32).T.tobytes())
        p["u_near"].value, p["u_far"].value = fr.near, fr.far
        p["u_over"].value = over
        for pts, color, width in lines:
            if len(pts) < 2:  # P1 R2: no line (moderngl refuses an empty buffer: "the buffer cannot be empty")
                continue
            p["u_color"].value = color
            buf = ctx.buffer(np.ascontiguousarray(pts, np.float32).tobytes())
            vao = ctx.vertex_array(p, [(buf, "3f", "in_pos")])
            for dx, dy in ((0, 0),) if width < 2 else ((0, 0), (1, 0), (0, 1)):
                ctx.viewport = (dx, dy, fr.width, fr.height)
                vao.render(self.mgl.LINE_STRIP)
            self._dynamic += [vao, buf]
        ctx.viewport = (0, 0, fr.width, fr.height)

    def _draw_site(self, fr: RenderFrame) -> None:
        ctx, mgl = self.ctx, self.mgl
        sd = fr.site
        st = self._site(sd, fr)
        view = fr.view_rot.T.tobytes()
        proj = fr.proj.T.tobytes()
        rot = np.asarray(sd.rot, np.float32).T.tobytes()
        p = self.p_terr
        p["u_site_rot"].write(rot)
        p["u_site_off"].value = sd.offset
        p["u_view"].write(view)
        p["u_proj"].write(proj)
        p["u_wave"].value = 0.0
        p["u_time"].value = fr.anim_s
        p["u_near"].value = fr.near
        p["u_far"].value = fr.far
        p["u_sun_enu"].value = sd.sun_enu
        p["u_si"].value = sd.sun_intensity
        p["u_ambient"].value = fr.ambient
        p["u_kind"].value = 1 if sd.style == "coast" else 0
        st["shadow"].use(1)
        st["field"].use(2)
        p["u_shadow"].value = 1
        p["u_field"].value = 2
        ctx.disable(mgl.BLEND)
        st["vao"].render(mgl.TRIANGLES)
        if st["sea"] is not None:
            q = self.p_sea
            q["u_site_rot"].write(rot)
            q["u_site_off"].value = sd.offset
            q["u_view"].write(view)
            q["u_proj"].write(proj)
            q["u_wave"].value = 0.0  # vertical waves: none (sub-metre, they only alias on the 250-500 m mesh)
            q["u_time"].value = fr.anim_s
            q["u_near"].value = fr.near
            q["u_far"].value = fr.far
            q["u_sun_enu"].value = sd.sun_enu
            q["u_si"].value = sd.sun_intensity
            q["u_ambient"].value = fr.ambient
            eye_enu = -(np.asarray(sd.rot, np.float64).T @ np.asarray(sd.offset, np.float64))
            q["u_eye_enu"].value = tuple(eye_enu.astype(np.float32))
            q["u_field"].value = 2
            st["sea"][2].render(mgl.TRIANGLES)
        if sd.props:
            key = tuple(sd.props)
            if st["props_key"] != key:
                if st["props"] is not None:
                    for o in st["props"]:
                        o.release()
                up, half = st["up"], st["half"]
                n = up.shape[0]
                inst = []
                for pr in sd.props:
                    c = int(round((pr.east_m + half) / (2 * half) * (n - 1)))
                    rr = int(round((half - pr.north_m) / (2 * half) * (n - 1)))
                    g = float(up[min(n - 1, max(0, rr)), min(n - 1, max(0, c))])
                    inst.append([pr.east_m, g, pr.north_m, pr.size_m, pr.height_m, *pr.color])
                ib = ctx.buffer(np.asarray(inst, np.float32).tobytes())
                vao = ctx.vertex_array(self.p_prop, [(self.box_vbo, "3f 3f", "in_pos", "in_normal"),
                                                     (ib, "4f 4f/i", "in_inst", "in_inst2")], self.box_ibo)
                st["props"], st["props_key"] = (vao, ib), key
            q = self.p_prop
            q["u_site_rot"].write(rot)
            q["u_site_off"].value = sd.offset
            q["u_view"].write(view)
            q["u_proj"].write(proj)
            q["u_near"].value = fr.near
            q["u_far"].value = fr.far
            q["u_sun_enu"].value = sd.sun_enu
            q["u_si"].value = sd.sun_intensity
            q["u_ambient"].value = fr.ambient
            st["props"][0].render(mgl.TRIANGLES, instances=len(sd.props))
        ctx.enable(mgl.BLEND)

    def site_state(self, site_id: str) -> dict | None:
        for (sid, _lv), st in self.sites.items():
            if sid == site_id:
                return st
        return None

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        objs = [self.quad, self.p_body, self.p_sky, self.p_comp, self.p_line, self.p_mark, self.p_terr, self.p_sea,
                self.p_prop, self.v_body, self.v_sky, self.v_comp, self.corners, self.box_vbo, self.box_ibo]
        objs += list(self.textures.values()) + self._dynamic + ([self.p_model] if self.p_model is not None else [])
        for g in self.model_gpu.values():
            objs += g["objs"]
        self.model_gpu.clear()
        for st in self.sites.values():
            objs += [st["vbo"], st["ibo"], st["vao"], st["field"]]
            if st["shadow"] is not None:
                objs.append(st["shadow"])
            if st["sea"] is not None:
                objs += list(st["sea"])
            if st["props"] is not None:
                objs += list(st["props"])
        if self.targets is not None:
            objs += list(self.targets)
        if self._query is not None:
            objs.append(self._query)
        for o in objs:
            try:
                o.release()
            except Exception:  # noqa: BLE001
                pass
        self.textures.clear()
        self.sites.clear()
        self.targets = None


def render_offscreen(frame: RenderFrame, assets, halfs: dict, radii: dict, ctx=None, renderer=None) -> np.ndarray:
    """(H, W, 3) float RGB, row 0 at the top, rendered in an EGL standalone context (tests, captures, perf)."""
    import moderngl

    own = ctx is None
    if own:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    r = renderer or EngineRenderer(ctx, assets, site_radius_m=lambda sid: radii[sid])
    r.set_site_sizes(halfs)
    try:
        fbo = ctx.simple_framebuffer((frame.width, frame.height), components=4, dtype="f4")
        fbo.clear(0, 0, 0, 1)
        r.render(fbo, (0, 0, frame.width, frame.height), frame)
        img = np.frombuffer(fbo.read(components=3, dtype="f4"), np.float32).reshape(frame.height, frame.width, 3)[::-1].copy()
        for o in (*fbo.color_attachments, fbo.depth_attachment, fbo):  # the framebuffer does not release its own
            if o is not None:
                o.release()
        return img
    finally:
        if renderer is None:
            r.release()
        if own:
            ctx.release()
