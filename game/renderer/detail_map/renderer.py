"""M5-D detail map: ModernGL drawing of one DetailScene with its own orbit camera.

Works on any moderngl context: the detail view's QOpenGLWidget or a standalone (offscreen) context for
captures. It never touches the globe's camera, renderer or GPU objects.

Per frame: 1 terrain draw (ground colour from slope/height + an overlay texture of fields, roads and water)
and one instanced draw per model and LOD. A model within NEAR_RADIUS_M of the eye uses its near mesh, the
rest the far mesh of the same approved asset (no stand-in shapes).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from .scene import COUNTERS, NEAR_RADIUS_M, DetailScene

SKY = (0.70, 0.78, 0.84)
# TODO(balance): draw-distance rule. A model is not drawn beyond CULL_PX_FACTOR x its size (largest of height and
# footprint radius, after scale): at the 45 deg view and 800 px height that is under ~2 px on screen. Houses are
# always drawn. Also skipped: instances wholly behind the eye.
CULL_PX_FACTOR = 260.0
CULL_MIN_M = 220.0

TERRAIN_VS = """
#version 330
uniform mat4 u_vp;
uniform float u_window;
in vec3 in_pos;
in vec3 in_nrm;
out vec3 v_pos;
out vec3 v_nrm;
out vec2 v_uv;
void main() {
    v_pos = in_pos;
    v_nrm = in_nrm;
    v_uv = vec2(in_pos.x, in_pos.z) / u_window;
    gl_Position = u_vp * vec4(in_pos, 1.0);
}
"""

TERRAIN_FS = """
#version 330
uniform sampler2D u_ground;
uniform vec3 u_sun;
uniform vec3 u_eye;
uniform vec3 u_sky;
uniform float u_fog;
in vec3 v_pos;
in vec3 v_nrm;
in vec2 v_uv;
out vec4 f_color;
void main() {
    vec3 n = normalize(v_nrm);
    float slope = 1.0 - n.y;
    vec3 grass = mix(vec3(0.42, 0.47, 0.30), vec3(0.36, 0.40, 0.26), clamp(v_pos.y / 400.0, 0.0, 1.0));
    vec3 rock = vec3(0.48, 0.45, 0.40);
    vec3 base = mix(grass, rock, smoothstep(0.18, 0.42, slope));
    vec4 o = texture(u_ground, v_uv);
    base = mix(base, o.rgb, o.a);
    float lit = 0.42 + 0.68 * max(dot(n, u_sun), 0.0);
    vec3 c = base * lit;
    float d = length(v_pos - u_eye);
    c = mix(c, u_sky, clamp(1.0 - exp(-d * u_fog), 0.0, 0.75));
    f_color = vec4(c, 1.0);
}
"""

MODEL_VS = """
#version 330
uniform mat4 u_vp;
in vec3 in_pos;
in vec3 in_nrm;
in vec3 in_col;
in vec4 i_pos_scale;
in float i_yaw;
out vec3 v_pos;
out vec3 v_nrm;
out vec3 v_col;
void main() {
    float c = cos(i_yaw), s = sin(i_yaw);
    mat3 r = mat3(c, 0.0, -s,  0.0, 1.0, 0.0,  s, 0.0, c);  // columns: +X -> (c,0,-s), +Z -> (s,0,c)
    vec3 p = r * (in_pos * i_pos_scale.w) + i_pos_scale.xyz;
    v_pos = p;
    v_nrm = r * in_nrm;
    v_col = in_col;
    gl_Position = u_vp * vec4(p, 1.0);
}
"""

MODEL_FS = """
#version 330
uniform vec3 u_sun;
uniform vec3 u_eye;
uniform vec3 u_sky;
uniform float u_fog;
in vec3 v_pos;
in vec3 v_nrm;
in vec3 v_col;
out vec4 f_color;
void main() {
    vec3 n = normalize(v_nrm);
    if (!gl_FrontFacing) n = -n;
    float lit = 0.45 + 0.62 * max(dot(n, u_sun), 0.0);
    vec3 c = v_col * lit;
    float d = length(v_pos - u_eye);
    c = mix(c, u_sky, clamp(1.0 - exp(-d * u_fog), 0.0, 0.75));
    f_color = vec4(c, 1.0);
}
"""


@dataclass
class OrbitCamera:
    """The detail map's own camera (metres). Independent of the globe camera: entering the detail map
    never reads the globe's distance or zoom, and the globe never reads this."""
    tx: float
    ty: float
    tz: float
    yaw_deg: float = 35.0
    pitch_deg: float = 38.0
    distance: float = 520.0
    fov_deg: float = 45.0
    min_distance: float = 18.0
    max_distance: float = 1500.0

    def eye(self) -> np.ndarray:
        yaw, pit = math.radians(self.yaw_deg), math.radians(self.pitch_deg)
        d = np.array([math.cos(pit) * math.sin(yaw), math.sin(pit), math.cos(pit) * math.cos(yaw)])
        return np.array([self.tx, self.ty, self.tz]) + d * self.distance

    def view_proj(self, aspect: float) -> np.ndarray:
        eye, tgt = self.eye(), np.array([self.tx, self.ty, self.tz])
        f = tgt - eye
        f /= np.linalg.norm(f)
        s = np.cross(f, [0.0, 1.0, 0.0])
        s /= max(np.linalg.norm(s), 1e-9)
        u = np.cross(s, f)
        view = np.eye(4)
        view[0, :3], view[1, :3], view[2, :3] = s, u, -f
        view[:3, 3] = -view[:3, :3] @ eye
        near, far = max(0.5, self.distance * 0.01), self.distance * 6.0 + 2000.0
        t = 1.0 / math.tan(math.radians(self.fov_deg) / 2)
        proj = np.zeros((4, 4))
        proj[0, 0], proj[1, 1] = t / aspect, t
        proj[2, 2], proj[2, 3] = (far + near) / (near - far), 2 * far * near / (near - far)
        proj[3, 2] = -1.0
        return proj @ view

    def orbit(self, dx_px: float, dy_px: float) -> None:
        self.yaw_deg = (self.yaw_deg - dx_px * 0.3) % 360.0
        self.pitch_deg = min(85.0, max(8.0, self.pitch_deg + dy_px * 0.25))

    def zoom(self, steps: float) -> None:
        self.distance = min(self.max_distance, max(self.min_distance, self.distance * (0.87 ** steps)))

    def pan(self, dx_px: float, dy_px: float, height_px: int, window_m: float, ground) -> None:
        k = self.distance * 2 * math.tan(math.radians(self.fov_deg) / 2) / max(1, height_px)
        yaw = math.radians(self.yaw_deg)
        right = np.array([math.cos(yaw), -math.sin(yaw)])
        back = np.array([math.sin(yaw), math.cos(yaw)])
        x, z = np.array([self.tx, self.tz]) - right * dx_px * k - back * dy_px * k
        self.tx, self.tz = float(np.clip(x, 0, window_m)), float(np.clip(z, 0, window_m))
        self.ty = float(ground(self.tx, self.tz))


def _terrain_mesh(scene: DetailScene) -> tuple[np.ndarray, np.ndarray]:
    h = scene.heights.astype(np.float32)
    n = h.shape[0]
    s = scene.step_m
    xs = np.arange(n, dtype=np.float32) * s
    X, Z = np.meshgrid(xs, xs)
    gx = np.gradient(h, s, axis=1)
    gz = np.gradient(h, s, axis=0)
    nrm = np.stack([-gx, np.ones_like(h), -gz], axis=-1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
    v = np.concatenate([np.stack([X, h, Z], axis=-1), nrm], axis=-1).reshape(-1, 6).astype(np.float32)
    i = np.arange(n * n, dtype=np.uint32).reshape(n, n)
    a, b, c, d = i[:-1, :-1], i[:-1, 1:], i[1:, :-1], i[1:, 1:]
    idx = np.stack([a, c, b, b, c, d], axis=-1).reshape(-1).astype(np.uint32)
    return v, idx


class DetailRenderer:
    def __init__(self, ctx, scene: DetailScene, frustum_cull: bool = True) -> None:
        self.ctx, self.scene = ctx, scene
        self.frustum_cull = frustum_cull  # R2: skip instances wholly outside the view (no visible change)
        self._objs: list = []
        self.sets: list[dict] = []
        self.released = False
        try:
            self._make_objects(ctx, scene)
        except Exception:  # a half-made renderer reaches nobody: free here what it already made
            self._free_objects()
            raise
        self.last_stats: dict = {}
        COUNTERS["renderers_created"] += 1

    def _make_objects(self, ctx, scene: DetailScene) -> None:
        self.terrain_prog = self._keep(ctx.program(vertex_shader=TERRAIN_VS, fragment_shader=TERRAIN_FS))
        self.model_prog = self._keep(ctx.program(vertex_shader=MODEL_VS, fragment_shader=MODEL_FS))
        v, idx = _terrain_mesh(scene)
        self.terrain_tris = int(idx.size // 3)
        vbo, ibo = self._keep(ctx.buffer(v.tobytes())), self._keep(ctx.buffer(idx.tobytes()))
        self.terrain_vao = self._keep(ctx.vertex_array(self.terrain_prog, [(vbo, "3f 3f", "in_pos", "in_nrm")], ibo,
                                                       index_element_size=4))
        g = scene.ground_rgba
        self.ground = self._keep(ctx.texture((g.shape[1], g.shape[0]), 4, np.ascontiguousarray(g).tobytes()))
        self.ground.build_mipmaps()
        self.ground.anisotropy = 8.0
        for s in scene.instances:
            m = scene.models[s.model]
            size = max(m.height_m, m.radius_m) * s.data[:, 3]
            cull = np.full(s.data.shape[0], np.inf, np.float32) if m.kind == "house" else \
                np.maximum(size * CULL_PX_FACTOR, CULL_MIN_M).astype(np.float32)
            # bounding sphere of each instance (model drawn from y = 0 up): centre half-way up, radius to the corner
            half_h = 0.5 * m.height_m * s.data[:, 3]
            sphere = np.sqrt((m.radius_m * s.data[:, 3]) ** 2 + half_h ** 2).astype(np.float32)
            centre = s.data[:, :3].copy()
            centre[:, 1] += half_h
            entry = {"model": s.model, "data": s.data, "cull": cull, "radius": (m.radius_m * s.data[:, 3]).astype(np.float32),
                     "centre": centre.astype(np.float32), "sphere": sphere,
                     "lods": {}}
            for lod in ("near", "far"):
                mesh = getattr(m, lod)
                vb = self._keep(ctx.buffer(np.hstack([mesh["pos"], mesh["nrm"], mesh["col"]]).astype(np.float32).tobytes()))
                ib = self._keep(ctx.buffer(mesh["idx"].astype(np.uint32).tobytes()))
                inst = self._keep(ctx.buffer(reserve=max(1, s.data.shape[0]) * 20, dynamic=True))
                vao = self._keep(ctx.vertex_array(self.model_prog, [(vb, "3f 3f 3f", "in_pos", "in_nrm", "in_col"),
                                                                    (inst, "4f 1f/i", "i_pos_scale", "i_yaw")],
                                                  ib, index_element_size=4))
                entry["lods"][lod] = {"vao": vao, "inst": inst, "tris": int(mesh["idx"].size // 3)}
            self.sets.append(entry)

    def _keep(self, obj):
        self._objs.append(obj)
        return obj

    def default_camera(self) -> OrbitCamera:
        ax, ay = self.scene.anchor
        return OrbitCamera(ax, self.scene.height_at(ax, ay), ay)

    def render(self, fbo, width: int, height: int, cam: OrbitCamera) -> dict:
        if self.released:
            raise RuntimeError("detail renderer already released")
        t0 = time.perf_counter()
        ctx = self.ctx
        fbo.use()
        ctx.viewport = (0, 0, width, height)
        fbo.clear(*SKY, 1.0, depth=1.0)
        ctx.enable(ctx.DEPTH_TEST)
        ctx.disable(ctx.CULL_FACE)
        vp = cam.view_proj(width / max(1, height)).astype("f4")
        eye = cam.eye().astype("f4")
        sun = np.array([-0.45, 0.78, -0.35], "f4")
        sun /= np.linalg.norm(sun)
        fog = 0.0003
        draws, inst_total, tris = 0, 0, 0
        p = self.terrain_prog
        p["u_vp"].write(vp.T.tobytes())
        p["u_window"].value = float(self.scene.window_m)
        for prog in (p, self.model_prog):
            prog["u_sun"].value = tuple(sun)
            prog["u_eye"].value = tuple(eye)
            prog["u_sky"].value = SKY
            prog["u_fog"].value = fog
        self.ground.use(0)
        p["u_ground"].value = 0
        self.terrain_vao.render()
        draws += 1
        tris += self.terrain_tris
        self.model_prog["u_vp"].write(vp.T.tobytes())
        near_n, far_n, culled = 0, 0, 0
        m = vp.astype(np.float64)  # Gribb-Hartmann planes of the clip volume (left, right, bottom, top, near, far)
        planes = [m[3] + m[0], m[3] - m[0], m[3] + m[1], m[3] - m[1], m[3] + m[2], m[3] - m[2]]
        planes = [pl / np.linalg.norm(pl[:3]) for pl in planes]
        fwd = np.array([cam.tx, cam.ty, cam.tz], "f4") - eye
        fwd /= max(float(np.linalg.norm(fwd)), 1e-6)
        for e in self.sets:
            d = e["data"]
            rel = d[:, :3] - eye
            dist = np.sqrt((rel * rel).sum(axis=1))
            shown = (dist <= e["cull"]) & (rel @ fwd > -e["radius"] - 1.0)
            if self.frustum_cull:
                c = e["centre"]
                inside = np.ones(c.shape[0], bool)
                for pl in planes:  # sphere wholly outside one plane -> not visible
                    inside &= c @ pl[:3] + pl[3] > -e["sphere"]
                shown &= inside
            culled += int((~shown).sum())
            near = dist <= NEAR_RADIUS_M
            for lod, mask in (("near", near & shown), ("far", ~near & shown)):
                k = int(mask.sum())
                if k == 0:
                    continue
                L = e["lods"][lod]
                L["inst"].write(np.ascontiguousarray(d[mask]).tobytes())
                L["vao"].render(instances=k)
                draws += 1
                inst_total += k
                tris += k * L["tris"]
                if lod == "near":
                    near_n += k
                else:
                    far_n += k
        ctx.finish()
        ms = (time.perf_counter() - t0) * 1000.0
        COUNTERS["frames_drawn"] += 1
        COUNTERS["draw_calls"] += draws
        COUNTERS["instances_drawn"] += inst_total
        self.last_stats = {"frame_ms": round(ms, 2), "draw_calls": draws, "instances": inst_total, "near_instances": near_n,
                           "far_instances": far_n, "culled": culled, "triangles": tris}
        return self.last_stats

    def release(self) -> None:
        if self.released:
            return
        self._free_objects()
        self.released = True
        COUNTERS["renderers_released"] += 1

    def _free_objects(self) -> None:
        for o in reversed(self._objs):
            try:
                o.release()
            except Exception:  # pragma: no cover - context already gone
                pass
        self._objs.clear()
        self.sets.clear()
