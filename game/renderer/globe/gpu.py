"""ModernGL (OpenGL 3.3 Core) drawing of the province globe, independent of Qt.

Textures (all read with texelFetch, NEAREST):
- id map: int32 [H, W] dense province index (-1 = none)
- province colour: RGBA32F, 1024 wide, ceil(P/1024) rows — final fill colour of each province
- province info: RGBA32F same layout — (region index, state index, kind, owner group)
The fragment shader derives lat/lon from the interpolated sphere position (no UV seam), finds the id
texel exactly like game.geo.schema.pixel_of_latlon, and draws screen-width borders by sampling the id
map half a line width away (width measured in screen pixels, so lines stay crisp at every zoom).

Mode 1 encodes (dense+1) as RGB8 for exact GPU/CPU picking agreement checks (I03).
"""

from __future__ import annotations

import math

import moderngl
import numpy as np

from game.geo.schema import KIND_CODE, GeoData
from game.renderer.globe.camera import CameraSnapshot, mvp_matrix, eye_position
from game.renderer.globe.mesh import uv_sphere
from game.themes.style import MapStyle

TEX_W = 1024
MODE_NORMAL, MODE_ID, MODE_FLAT = 0, 1, 2

VERTEX_SHADER = """
#version 330
uniform mat4 u_mvp;
in vec3 in_pos;
out vec3 v_pos;
void main() {
    v_pos = in_pos;
    gl_Position = u_mvp * vec4(in_pos, 1.0);
}
"""

FRAGMENT_SHADER = """
#version 330
uniform isampler2D u_ids;
uniform sampler2D u_color;
uniform sampler2D u_info;
uniform sampler2D u_paper;
uniform int u_has_paper;
uniform ivec2 u_map_size;
uniform int u_mode;
uniform vec3 u_eye;
uniform int u_show_state;
uniform int u_show_province;
uniform int u_selected_region;
uniform int u_hover_dense;
uniform vec4 u_ocean_deep;
uniform vec4 u_coast;
uniform vec4 u_country;
uniform vec4 u_state;
uniform vec4 u_province;
uniform vec4 u_selection;
uniform vec4 u_hover;
uniform vec3 u_widths;   // country, state, province (screen px)
in vec3 v_pos;
out vec4 f_color;

const float PI = 3.14159265358979;

ivec2 texel_of(vec2 tc) {
    int x = int(floor(tc.x));
    x = ((x % u_map_size.x) + u_map_size.x) % u_map_size.x;
    int y = clamp(int(floor(tc.y)), 0, u_map_size.y - 1);
    return ivec2(x, y);
}
int id_at(vec2 tc) { return texelFetch(u_ids, texel_of(tc), 0).r; }
vec4 fetch_row(sampler2D t, int d) { return texelFetch(t, ivec2(d % 1024, d / 1024), 0); }
vec4 info_of(int d) { return d < 0 ? vec4(-1.0, -1.0, -1.0, -1.0) : fetch_row(u_info, d); }

// 0 none, 1 province, 2 state, 3 country, 4 coast
int edge_kind(vec4 a, vec4 b, int da, int db) {
    if (da == db) return 0;
    bool wa = a.z != 0.0, wb = b.z != 0.0;   // kind 0 = land
    if (wa != wb) return 4;
    if (wa && wb) return 0;                 // water/water: no line
    if (a.w != b.w) return 3;
    if (a.y != b.y) return 2;
    return 1;
}

int edge_within(vec2 tc, vec2 tpp, float half_px, int d0, vec4 i0, int want) {
    vec2 o = tpp * half_px;
    int best = 0;
    int ds[4];
    ds[0] = id_at(tc + vec2(o.x, 0.0));
    ds[1] = id_at(tc - vec2(o.x, 0.0));
    ds[2] = id_at(tc + vec2(0.0, o.y));
    ds[3] = id_at(tc - vec2(0.0, o.y));
    for (int k = 0; k < 4; ++k) {
        int e = edge_kind(i0, info_of(ds[k]), d0, ds[k]);
        if (e >= want) best = max(best, e);
    }
    return best;
}

void main() {
    vec3 n = normalize(v_pos);
    float lat = degrees(asin(clamp(n.y, -1.0, 1.0)));
    float lon = degrees(atan(n.x, n.z));
    vec2 tc = vec2(mod(lon + 180.0, 360.0) / 360.0 * float(u_map_size.x), (90.0 - lat) / 180.0 * float(u_map_size.y));
    int d0 = id_at(tc);
    if (u_mode == 1) {
        int v = d0 + 1;
        f_color = vec4(float(v & 255) / 255.0, float((v >> 8) & 255) / 255.0, float((v >> 16) & 255) / 255.0, 1.0);
        return;
    }
    vec4 i0 = info_of(d0);
    vec4 col = d0 < 0 ? vec4(1.0, 0.0, 1.0, 1.0) : fetch_row(u_color, d0);
    if (u_mode == 2) { f_color = vec4(col.rgb, 1.0); return; }

    if (i0.z == 1.0) {  // sea: simple latitude gradient towards ocean_deep
        col.rgb = mix(col.rgb, u_ocean_deep.rgb, 0.15 + 0.55 * smoothstep(15.0, 75.0, abs(lat)));
    }
    if (u_has_paper == 1) {
        vec3 paper = texture(u_paper, tc / 512.0).rgb;
        col.rgb *= paper / vec3(0.909, 0.851, 0.714);
    }
    // screen-pixel size in id texels (from the surface derivative, seam free)
    float arc = length(fwidth(v_pos));
    float cl = max(cos(radians(lat)), 0.02);
    vec2 tpp = vec2(arc / (2.0 * PI * cl / float(u_map_size.x)), arc / (PI / float(u_map_size.y)));

    int e = edge_within(tc, tpp, u_widths.x * 0.5, d0, i0, 3);
    if (e == 4) col = mix(col, u_coast, u_coast.a);
    else if (e == 3) col = mix(col, u_country, u_country.a);
    else {
        int es = u_show_state == 1 ? edge_within(tc, tpp, u_widths.y * 0.5, d0, i0, 2) : 0;
        if (es >= 2) col = mix(col, u_state, u_state.a);
        else if (u_show_province == 1 && edge_within(tc, tpp, u_widths.z * 0.5, d0, i0, 1) >= 1) col = mix(col, u_province, u_province.a);
    }
    if (u_selected_region >= 0 && int(i0.x) == u_selected_region) col.rgb = mix(col.rgb, u_selection.rgb, 0.35);
    if (u_hover_dense >= 0 && d0 == u_hover_dense) col.rgb = mix(col.rgb, u_hover.rgb, u_hover.a * 0.5);

    vec3 to_eye = normalize(u_eye - v_pos);
    vec3 light = normalize(to_eye + vec3(-0.3, 0.4, 0.0));
    float shade = 0.72 + 0.28 * max(dot(n, light), 0.0);
    float rim = pow(1.0 - max(dot(n, to_eye), 0.0), 3.0);
    f_color = vec4(col.rgb * shade * (1.0 - 0.25 * rim), 1.0);
}
"""


def rows_for(n: int) -> int:
    return max(1, math.ceil(n / TEX_W))


def pad_rows(arr: np.ndarray) -> np.ndarray:
    n = arr.shape[0]
    out = np.zeros((rows_for(n) * TEX_W, 4), dtype=np.float32)
    out[:n] = arr
    return out


def owner_groups(geo: GeoData, province_region_index: np.ndarray, region_owner: np.ndarray) -> np.ndarray:
    """Owner group per province: the simulation owner when the map is bound, otherwise the modern adm0
    country of the source data (so country borders still show on an unbound map). -1 for water."""
    p = geo.n_provinces
    out = np.full(p, -1.0, dtype=np.float32)
    land = geo.province_kind == KIND_CODE["land"]
    if province_region_index.shape[0] == p and region_owner.size:
        reg = province_region_index
        ok = land & (reg >= 0) & (reg < region_owner.shape[0])
        out[ok] = region_owner[reg[ok]].astype(np.float32)
        return out
    adm = [str(r.get("adm0", "")) for r in geo.raw.get("provinces", [])] if geo.raw else [""] * p
    codes = {c: i for i, c in enumerate(sorted(set(adm)))}
    out[land] = np.array([codes[adm[d]] for d in np.flatnonzero(land)], dtype=np.float32)
    return out


def province_fill(style: MapStyle, geo: GeoData, province_region_index: np.ndarray, region_rgba: np.ndarray) -> np.ndarray:
    """Final fill colour per province [P, 4] (before paper texture, shading and borders)."""
    p = geo.n_provinces
    kind = geo.province_kind
    out = np.tile(np.array(style.unowned_land, dtype=np.float32), (p, 1))
    out[kind == KIND_CODE["sea"]] = style.ocean
    out[kind == KIND_CODE["lake"]] = style.lake
    if province_region_index.shape[0] == p and region_rgba.shape[0]:
        reg = province_region_index
        ok = (kind == KIND_CODE["land"]) & (reg >= 0) & (reg < region_rgba.shape[0])
        paper = np.array(style.paper[:3], dtype=np.float32)
        owner = region_rgba[reg[ok], :3].astype(np.float32)
        t = np.float32(style.owner_tint_strength)
        out[ok, :3] = paper * (1 - t) + owner * t
        out[ok, 3] = 1.0
    return out


def province_info(geo: GeoData, province_region_index: np.ndarray, region_owner: np.ndarray) -> np.ndarray:
    p = geo.n_provinces
    info = np.zeros((p, 4), dtype=np.float32)
    info[:, 0] = province_region_index if province_region_index.shape[0] == p else -1
    info[:, 1] = geo.province_state_idx
    info[:, 2] = geo.province_kind
    info[:, 3] = owner_groups(geo, province_region_index, region_owner)
    return info


def decode_id_rgb(rgb: np.ndarray) -> np.ndarray:
    """Inverse of mode 1: uint8 [..., 3] -> dense index (-1 = background/none)."""
    v = rgb[..., 0].astype(np.int64) | (rgb[..., 1].astype(np.int64) << 8) | (rgb[..., 2].astype(np.int64) << 16)
    return v - 1


class GlobeRenderer:
    """Owns every GL object; raises on any compile/allocation failure so the widget can fall back."""

    def __init__(self, ctx: moderngl.Context, lat_segments: int = 96, lon_segments: int = 192) -> None:
        self.ctx = ctx
        self.prog = ctx.program(vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER)
        verts, idx = uv_sphere(lat_segments, lon_segments)
        self.vbo = ctx.buffer(verts.tobytes())
        self.ibo = ctx.buffer(idx.tobytes())
        self.vao = ctx.vertex_array(self.prog, [(self.vbo, "3f", "in_pos")], self.ibo, index_element_size=4)
        self.id_tex: moderngl.Texture | None = None
        self.color_tex: moderngl.Texture | None = None
        self.info_tex: moderngl.Texture | None = None
        self.paper_tex: moderngl.Texture | None = None
        self._paper_path = ""
        self.geo: GeoData | None = None
        self._color_key: bytes = b""
        self._info_key: bytes = b""
        self.upload_ms: float = 0.0

    # ------------------------------------------------------------------ uploads
    def set_geo(self, geo: GeoData, dense_map: np.ndarray) -> None:
        import time

        t0 = time.perf_counter()
        h, w = dense_map.shape
        for t in (self.id_tex, self.color_tex, self.info_tex):
            if t is not None:
                t.release()
        self.id_tex = self.ctx.texture((w, h), 1, np.ascontiguousarray(dense_map, dtype=np.int32).tobytes(), dtype="i4")
        self.id_tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
        rows = rows_for(geo.n_provinces)
        self.color_tex = self.ctx.texture((TEX_W, rows), 4, dtype="f4")
        self.info_tex = self.ctx.texture((TEX_W, rows), 4, dtype="f4")
        for t in (self.color_tex, self.info_tex):
            t.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.geo = geo
        self._color_key = self._info_key = b""
        self.upload_ms = (time.perf_counter() - t0) * 1000.0

    def set_province_state(self, colors: np.ndarray, info: np.ndarray) -> None:
        """Upload only what changed since the last call."""
        if self.color_tex is None or self.info_tex is None:
            return
        c = pad_rows(colors)
        if c.tobytes() != self._color_key:
            self.color_tex.write(c.tobytes())
            self._color_key = c.tobytes()
        i = pad_rows(info)
        if i.tobytes() != self._info_key:
            self.info_tex.write(i.tobytes())
            self._info_key = i.tobytes()

    def set_paper(self, path: str) -> None:
        if path == self._paper_path:
            return
        if self.paper_tex is not None:
            self.paper_tex.release()
            self.paper_tex = None
        self._paper_path = path
        if not path:
            return
        from PIL import Image

        with Image.open(path) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
        self.paper_tex = self.ctx.texture((rgb.shape[1], rgb.shape[0]), 3, rgb.tobytes())
        self.paper_tex.repeat_x = self.paper_tex.repeat_y = True
        self.paper_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)

    # ------------------------------------------------------------------ draw
    def render(self, fbo: moderngl.Framebuffer, viewport: tuple[int, int, int, int], snapshot: CameraSnapshot,
               style: MapStyle, lod_level: int, mode: int = MODE_NORMAL, selected_region: int = -1,
               hover_dense: int = -1) -> None:
        if self.id_tex is None or self.geo is None:
            raise RuntimeError("globe map not set")
        fbo.use()
        self.ctx.viewport = viewport
        bg = (0.0, 0.0, 0.0, 1.0) if mode == MODE_ID else style.background
        fbo.clear(*bg)
        self.ctx.enable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        self.ctx.front_face = "ccw"
        self.ctx.cull_face = "back"
        aspect = viewport[2] / max(1, viewport[3])
        p = self.prog
        p["u_mvp"].write(mvp_matrix(snapshot, aspect).T.astype("f4").tobytes())
        self.id_tex.use(0)
        self.color_tex.use(1)
        self.info_tex.use(2)
        self._set(p, "u_ids", 0)
        self._set(p, "u_color", 1)
        self._set(p, "u_info", 2)
        has_paper = self.paper_tex is not None and mode == MODE_NORMAL
        if has_paper:
            self.paper_tex.use(3)
        self._set(p, "u_paper", 3)
        self._set(p, "u_has_paper", 1 if has_paper else 0)
        self._set(p, "u_map_size", (self.id_tex.width, self.id_tex.height))
        self._set(p, "u_mode", int(mode))
        self._set(p, "u_eye", tuple(float(x) for x in eye_position(snapshot)))
        self._set(p, "u_show_state", 1 if lod_level >= 1 else 0)
        self._set(p, "u_show_province", 1 if lod_level >= 2 else 0)
        self._set(p, "u_selected_region", int(selected_region))
        self._set(p, "u_hover_dense", int(hover_dense))
        for name, val in (("u_ocean_deep", style.ocean_deep), ("u_coast", style.coast_line), ("u_country", style.country_border),
                          ("u_state", style.state_border), ("u_province", style.province_border),
                          ("u_selection", style.selection), ("u_hover", style.hover)):
            self._set(p, name, tuple(float(x) for x in val))
        self._set(p, "u_widths", (float(style.country_border_px), float(style.state_border_px), float(style.province_border_px)))
        self.vao.render(moderngl.TRIANGLES)
        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)

    @staticmethod
    def _set(prog: moderngl.Program, name: str, value) -> None:
        if name in prog:  # the compiler may drop uniforms a mode does not use
            prog[name].value = value

    def release(self) -> None:
        for o in (self.vao, self.vbo, self.ibo, self.prog, self.id_tex, self.color_tex, self.info_tex, self.paper_tex):
            if o is not None:
                o.release()
