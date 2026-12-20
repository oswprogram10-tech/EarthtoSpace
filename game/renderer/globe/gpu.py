"""ModernGL (OpenGL 3.3 Core) drawing of the province globe, independent of Qt.

Textures (all read with texelFetch, NEAREST):
- id map: int32 [H, W] dense province index (-1 = none)
- province colour: RGBA32F, 1024 wide, ceil(P/1024) rows — final fill colour of each province
- province info: RGBA32F same layout — (region index, state index, kind, owner group)
A02: the globe surface is the exact unit sphere, not a triangle mesh. One full-screen triangle is drawn
and every fragment casts the same camera ray as game.renderer.globe.camera.ray_from_ndc, intersects it
with the unit sphere and derives lat/lon from the hit point (no UV seam, no facets). So the picture and
CPU picking share one definition of the surface. The fragment then finds the id texel exactly like
game.geo.schema.pixel_of_latlon and draws screen-width borders by sampling the id map half a line width
away (width measured in screen pixels, so lines stay crisp at every zoom).

M4-1-1836-TRIAL: an optional display-only review overlay (int32 code per id-map texel, partition * 16 +
class, see game.geo.review_overlay) tints the normal frame and draws its partition edges. It is read
only in mode 0; modes 1 and 2 (picking, flat colours) never sample it, so picks stay province picks.

Mode 1 encodes (dense+1) as RGB8. GlobeRenderer.pick_pixel draws that mode for a single pixel with the
same arithmetic as the full frame (u_pixel_offset), so a GPU pick returns exactly the province the
visible frame drew at that pixel, edges included. That is the canonical pick; the CPU sphere pick is the
fallback without GL.
"""

from __future__ import annotations

import math

import moderngl
import numpy as np

from game.geo.schema import KIND_CODE, GeoData
from game.renderer.globe.camera import CameraSnapshot, basis, eye_position
from game.themes.style import MapStyle

TEX_W = 1024
MODE_NORMAL, MODE_ID, MODE_FLAT = 0, 1, 2

VERTEX_SHADER = """
#version 330
void main() {
    // one triangle covering the whole viewport
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

GLOBE_COORDS = """
// M42-007: latitude/longitude from +, -, *, / and sqrt only. GLSL leaves asin/atan precision to the
// driver; a software rasteriser (Mesa llvmpipe) answered differently from the CPU pick on whole texels.
// atan on [0, 1]: reduce above tan(pi/12) by atan(a) = pi/6 + atan((a*sqrt3 - 1)/(a + sqrt3)), then an odd
// series to a^9 (truncation <= 4.6e-8 rad). Latitude is atan2(y, |xz|), well conditioned at the poles.
float atan01(float a) {
    bool big = a > 0.26794919;
    float r = big ? (a * 1.7320508 - 1.0) / (a + 1.7320508) : a;
    float z = r * r;
    float p = r * (1.0 + z * (-0.33333333 + z * (0.2 + z * (-0.14285714 + z * 0.11111111))));
    return big ? 0.52359878 + p : p;
}
float atan2_portable(float y, float x) {
    float ax = abs(x), ay = abs(y);
    float mx = max(ax, ay);
    float r = mx > 0.0 ? atan01(min(ax, ay) / mx) : 0.0;
    if (ay > ax) r = 1.5707963 - r;
    if (x < 0.0) r = 3.1415927 - r;
    return y < 0.0 ? -r : r;
}
vec2 lat_lon_deg(vec3 n) {
    return vec2(degrees(atan2_portable(n.y, length(n.xz))), degrees(atan2_portable(n.x, n.z)));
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
uniform vec3 u_right;
uniform vec3 u_up;
uniform vec3 u_fwd;
uniform vec2 u_tan;          // tan(fov/2) * aspect, tan(fov/2)
uniform vec2 u_target_size;  // device pixels of the full frame
uniform vec2 u_pixel_offset; // (0, 0) for a frame; the pixel's corner for a single-pixel pick
uniform vec4 u_background;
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
uniform isampler2D u_overlay;   // review overlay code (M4-1-1836-TRIAL), 1x1 zero when absent
uniform int u_overlay_on;
uniform vec4 u_ov_colors[16];
uniform vec4 u_ov_edge;
uniform usampler2D u_cmask_idx;  // HOLDS-APPLY-01 coast masks: per id texel 0 = none, k = row k-1 of u_cmask_rows
uniform isampler2D u_cmask_rows; // 16 x N: bit x of row y = land at sub-cell (x from west, y from north)
uniform int u_cmask_on;
uniform vec4 u_sea;
uniform int u_r1;
uniform sampler2D u_surface;
uniform int u_mesh;
uniform sampler2D u_r1_world, u_r1_mid, u_r1_fine;
uniform vec3 u_r1_center;
uniform vec2 u_r1_origin;

vec2 offset_deg(vec2 pos, vec2 centre) {
    return vec2(mod(pos.x - centre.x + 180., 360.) - 180., centre.y - pos.y);
}

float r1_light(vec2 pos, float footprint) {
    // Explicit footprints avoid invalid derivatives at longitude wrap or water branches.
    float lod = log2(max(1., footprint * 15.));
    vec2 uv = vec2(pos.x + 180., 90. - pos.y) / vec2(360., 180.);
    float l = textureLod(u_r1_world, uv, lod).r;
    if ((u_r1 & 3) != 0) {
        vec2 delta = abs(offset_deg(pos, u_r1_center.xy));
        // Reach zero inside the overlap before sliding either 3x3 window.
        float fade = 1. - smoothstep(9., 14., max(delta.x, delta.y));
        vec2 local = .5 + offset_deg(pos, u_r1_origin) / 45.;
        if ((u_r1 & 2) != 0) {
            vec2 m = textureLod(u_r1_mid, local, log2(max(1., footprint * 30.))).rg;
            float w = fade * (1. - smoothstep(.3, .65, u_r1_center.z));
            l += w * (m.r - m.g * l);
        }
        if ((u_r1 & 1) != 0) {
            vec2 f = textureLod(u_r1_fine, local, log2(max(1., footprint * 60.))).rg;
            float w = fade * (1. - smoothstep(.14, .33, u_r1_center.z));
            l += w * (f.r - f.g * l);
        }
    }
    return 1. + (l * 255. - 128.) / 212. * (1. - smoothstep(87., 90., abs(pos.y)));
}
out vec4 f_color;

const float PI = 3.14159265358979;

""" + GLOBE_COORDS + """
ivec2 texel_of(vec2 tc) {
    int x = int(floor(tc.x));
    x = ((x % u_map_size.x) + u_map_size.x) % u_map_size.x;
    int y = clamp(int(floor(tc.y)), 0, u_map_size.y - 1);
    return ivec2(x, y);
}
int id_at(vec2 tc) { return texelFetch(u_ids, texel_of(tc), 0).r; }
vec4 fetch_row(sampler2D t, int d) { return texelFetch(t, ivec2(d % 1024, d / 1024), 0); }
int ov_at(vec2 tc) { return texelFetch(u_overlay, texel_of(tc), 0).r; }
// HOLDS-APPLY-01: the part of a masked cell drawn as sea (display only: ids, picking and owners unchanged)
bool cm_water(vec2 tc) {
    uint k = texelFetch(u_cmask_idx, texel_of(tc), 0).r;
    if (k == 0u) return false;
    vec2 f = tc - floor(tc);
    int sx = min(int(f.x * 16.0), 15);
    int sy = min(int(f.y * 16.0), 15);
    int bits = texelFetch(u_cmask_rows, ivec2(sy, int(k) - 1), 0).r;
    return ((bits >> sx) & 1) == 0;
}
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

bool solid(vec3 point) {
    vec2 ll = lat_lon_deg(normalize(point));
    vec2 t = vec2(mod(ll.y + 180.,360.) / 360., (90.-ll.x)/180.) * vec2(u_map_size);
    return info_of(id_at(t)).z == 0. && (u_cmask_on == 0 || !cm_water(t));
}

void main() {
    // camera ray through this pixel centre: same formula as camera.ray_from_ndc / ray_sphere
    vec2 ndc = 2.0 * (gl_FragCoord.xy + u_pixel_offset) / u_target_size - 1.0;
    vec3 dir = normalize(u_fwd + u_right * (ndc.x * u_tan.x) + u_up * (ndc.y * u_tan.y));
    // Stable form (no b*b - c cancellation at the rim): q is the ray point closest to the centre.
    vec3 q = u_eye - dot(u_eye, dir) * dir;
    float disc = 1.0 - dot(q, q);
    bool hit = disc >= 0.0;
    vec3 v_pos = q - sqrt(max(disc, 0.0)) * dir;
    float facet = 1.;
    if (hit && u_mesh != 0) {
        vec4 sample3d = texelFetch(u_surface, ivec2(gl_FragCoord.xy + u_pixel_offset), 0);
        // Preserve all scenario water pixels, including the sub-cell mask.
        if (sample3d.a > 0. && solid(v_pos) && solid(sample3d.xyz)) {
            v_pos = sample3d.xyz;
            facet = sample3d.a;
        }
    }
    if (u_mode == 1 || u_mode == 3) {
        int v = 0;
        if (hit) {
            vec3 hp = v_pos;
            vec3 hn = normalize(hp);
            vec2 hll = lat_lon_deg(hn);
            float hlat = hll.x;
            float hlon = hll.y;
            v = id_at(vec2(mod(hlon + 180.0, 360.0) / 360.0 * float(u_map_size.x), (90.0 - hlat) / 180.0 * float(u_map_size.y))) + 1;
        }
        // Float32 carries the exact dense id and resolved position in one read.
        if (u_mode == 3) { f_color = vec4(v_pos, float(v - 1)); return; }
        f_color = vec4(float(v & 255) / 255.0, float((v >> 8) & 255) / 255.0, float((v >> 16) & 255) / 255.0, 1.0);
        return;
    }
    // Shading uses the hit point (the tangent point just outside the limb, for the anti-aliased rim).
    float cover = clamp(disc / max(fwidth(disc), 1e-12) + 0.5, 0.0, 1.0);
    vec3 n = normalize(v_pos);
    vec2 ll = lat_lon_deg(n);
    float lat = ll.x;
    float lon = ll.y;
    vec2 tc = vec2(mod(lon + 180.0, 360.0) / 360.0 * float(u_map_size.x), (90.0 - lat) / 180.0 * float(u_map_size.y));
    int d0 = id_at(tc);
    vec4 i0 = info_of(d0);
    vec4 col = d0 < 0 ? vec4(1.0, 0.0, 1.0, 1.0) : fetch_row(u_color, d0);
    if (u_mode == 2) { f_color = hit ? vec4(col.rgb, 1.0) : u_background; return; }

    bool cmw = u_cmask_on == 1 && cm_water(tc);
    if (cmw) col = u_sea;
    if (i0.z == 1.0 || cmw) {  // sea: simple latitude gradient towards ocean_deep
        col.rgb = mix(col.rgb, u_ocean_deep.rgb, 0.15 + 0.55 * smoothstep(15.0, 75.0, abs(lat)));
    }
    if (u_has_paper == 1) {
        vec3 paper = texture(u_paper, tc / 512.0).rgb;
        col.rgb *= paper / vec3(0.909, 0.851, 0.714);
    }
    // screen-pixel size in id texels (from the surface derivative, seam free)
    float arc = length(fwidth(v_pos));
    float cl = max(cos(radians(lat)), 0.02);
    col.rgb *= facet;
    if (hit && u_r1 != 0 && !cmw && i0.z == 0.0 && u_overlay_on == 0) {
        col.rgb *= r1_light(vec2(lon, lat), degrees(arc) / sqrt(cl));
    }
    vec2 tpp = vec2(arc / (2.0 * PI * cl / float(u_map_size.x)), arc / (PI / float(u_map_size.y)));
    if (u_overlay_on == 1) {
        int oc = ov_at(tc);
        int ocls = oc & 15;
        int opart = oc >> 4;
        if (ocls > 0) {
            vec4 cc = u_ov_colors[ocls];
            if (opart > 0) {  // neighbouring display partitions get slightly different shades
                uint hsh = uint(opart) * 2654435761u;
                cc.rgb *= 0.82 + 0.36 * float((hsh >> 24) & 255u) / 255.0;
            }
            col.rgb = mix(col.rgb, cc.rgb, cc.a);
            if (u_show_state == 1) {
                vec2 o = tpp * (u_widths.z * 0.5 + 0.25);
                int n0 = ov_at(tc + vec2(o.x, 0.0)), n1 = ov_at(tc - vec2(o.x, 0.0));
                int n2 = ov_at(tc + vec2(0.0, o.y)), n3 = ov_at(tc - vec2(0.0, o.y));
                bool edge = (n0 > 0 && (n0 >> 4) != opart) || (n1 > 0 && (n1 >> 4) != opart)
                         || (n2 > 0 && (n2 >> 4) != opart) || (n3 > 0 && (n3 >> 4) != opart);
                if (edge && opart > 0) col.rgb = mix(col.rgb, u_ov_edge.rgb, u_ov_edge.a);
            }
        }
    }

    int e = cmw ? 0 : edge_within(tc, tpp, u_widths.x * 0.5, d0, i0, 3);
    if (!cmw && u_cmask_on == 1 && e < 4) {  // coast line along a mask's land/sea edge
        vec2 o = tpp * (u_widths.x * 0.5);
        if (cm_water(tc + vec2(o.x, 0.0)) || cm_water(tc - vec2(o.x, 0.0))
            || cm_water(tc + vec2(0.0, o.y)) || cm_water(tc - vec2(0.0, o.y))) e = 4;
    }
    if (cmw) { /* masked sea: no borders */ }
    else if (e == 4) col = mix(col, u_coast, u_coast.a);
    else if (e == 3) col = mix(col, u_country, u_country.a);
    else {
        int es = u_show_state == 1 ? edge_within(tc, tpp, u_widths.y * 0.5, d0, i0, 2) : 0;
        if (es >= 2) col = mix(col, u_state, u_state.a);
        else if (u_show_province == 1 && edge_within(tc, tpp, u_widths.z * 0.5, d0, i0, 1) >= 1) col = mix(col, u_province, u_province.a);
    }
    if (!cmw && u_selected_region >= 0 && int(i0.x) == u_selected_region) col.rgb = mix(col.rgb, u_selection.rgb, 0.35);
    if (!cmw && u_hover_dense >= 0 && d0 == u_hover_dense) col.rgb = mix(col.rgb, u_hover.rgb, u_hover.a * 0.5);

    vec3 to_eye = normalize(u_eye - v_pos);
    vec3 light = normalize(to_eye + vec3(-0.3, 0.4, 0.0));
    float shade = 0.72 + 0.28 * max(dot(n, light), 0.0);
    float rim = pow(1.0 - max(dot(n, to_eye), 0.0), 3.0);
    f_color = vec4(mix(u_background.rgb, col.rgb * shade * (1.0 - 0.25 * rim), cover), 1.0);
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


def province_info(geo: GeoData, province_region_index: np.ndarray, region_owner: np.ndarray,
                  state_ids: np.ndarray | None = None) -> np.ndarray:
    """Per province: region index, state-border id, kind, owner group. A state line is drawn where two land
    provinces of one owner have different state-border ids (SB-REVIEW-FIX-06: the id of the state a click
    opens; without one, the map's own state index)."""
    p = geo.n_provinces
    info = np.zeros((p, 4), dtype=np.float32)
    info[:, 0] = province_region_index if province_region_index.shape[0] == p else -1
    info[:, 1] = geo.province_state_idx if state_ids is None or state_ids.shape[0] != p else state_ids
    info[:, 2] = geo.province_kind
    info[:, 3] = owner_groups(geo, province_region_index, region_owner)
    return info


def decode_id_rgb(rgb: np.ndarray) -> np.ndarray:
    """Inverse of mode 1: uint8 [..., 3] -> dense index (-1 = background/none)."""
    v = rgb[..., 0].astype(np.int64) | (rgb[..., 1].astype(np.int64) << 8) | (rgb[..., 2].astype(np.int64) << 16)
    return v - 1


class GlobeRenderer:
    """Owns every GL object; raises on any compile/allocation failure so the widget can fall back."""

    def __init__(self, ctx: moderngl.Context) -> None:
        self.ctx = ctx
        self.prog = ctx.program(vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER)
        self.vao = ctx.vertex_array(self.prog, [])
        self._pick_fbo: moderngl.Framebuffer | None = None
        self.id_tex: moderngl.Texture | None = None
        self.color_tex: moderngl.Texture | None = None
        self.info_tex: moderngl.Texture | None = None
        self.paper_tex: moderngl.Texture | None = None
        self.overlay_tex: moderngl.Texture | None = None
        self.overlay_key: str = ""  # code sha256 of the uploaded overlay ("" = none)
        self._overlay_dummy = ctx.texture((1, 1), 1, np.zeros(1, np.int32).tobytes(), dtype="i4")
        self._overlay_dummy.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.cmask_idx_tex: moderngl.Texture | None = None  # HOLDS-APPLY-01 coast masks
        self.cmask_rows_tex: moderngl.Texture | None = None
        self._cmask_dummy_idx = ctx.texture((1, 1), 1, np.zeros(1, np.uint8).tobytes(), dtype="u1")
        self._cmask_dummy_rows = ctx.texture((1, 1), 1, np.zeros(1, np.int32).tobytes(), dtype="i4")
        for t_ in (self._cmask_dummy_idx, self._cmask_dummy_rows):
            t_.filter = (moderngl.NEAREST, moderngl.NEAREST)
        from .earth_relief import Relief
        from .earth_mesh import EarthMesh
        self.relief = Relief(ctx)
        self.mesh = EarthMesh(ctx)
        self.hit = self.feedback = None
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
        for t in (self.id_tex, self.color_tex, self.info_tex, self.overlay_tex):
            if t is not None:
                t.release()
        self.hit = None
        self.overlay_tex, self.overlay_key = None, ""  # a new map drops the review overlay; the widget re-uploads it
        self.mesh.frame = None
        for t_ in (self.cmask_idx_tex, self.cmask_rows_tex):
            if t_ is not None:
                t_.release()
        self.cmask_idx_tex = self.cmask_rows_tex = None  # and the coast masks (the widget re-uploads them)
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
            self.mesh.frame = None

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

    def set_coast_masks(self, textures: tuple[np.ndarray, np.ndarray] | None) -> None:
        """HOLDS-APPLY-01: (index map uint8 [H, W], mask table int32 [N, 16]) or None to drop them."""
        self.mesh.frame = None
        for t_ in (self.cmask_idx_tex, self.cmask_rows_tex):
            if t_ is not None:
                t_.release()
        self.cmask_idx_tex = self.cmask_rows_tex = None
        if textures is None:
            return
        idx, table = textures
        if self.id_tex is None or (idx.shape[1], idx.shape[0]) != (self.id_tex.width, self.id_tex.height):
            raise ValueError("coast mask grid differs from the province id map")
        self.cmask_idx_tex = self.ctx.texture((idx.shape[1], idx.shape[0]), 1, np.ascontiguousarray(idx, dtype=np.uint8).tobytes(), dtype="u1")
        self.cmask_rows_tex = self.ctx.texture((table.shape[1], table.shape[0]), 1,
                                               np.ascontiguousarray(table, dtype=np.int32).tobytes(), dtype="i4")
        self.mesh.frame = None
        for t_ in (self.cmask_idx_tex, self.cmask_rows_tex):
            t_.filter = (moderngl.NEAREST, moderngl.NEAREST)

    def set_overlay(self, code: np.ndarray | None, key: str = "") -> None:
        """Upload (or drop, with None) the review overlay code; it must match the id map size."""
        if code is None:
            if self.overlay_tex is not None:
                self.overlay_tex.release()
            self.overlay_tex, self.overlay_key = None, ""
            return
        if key and key == self.overlay_key and self.overlay_tex is not None:
            return
        if self.id_tex is None or (code.shape[1], code.shape[0]) != (self.id_tex.width, self.id_tex.height):
            raise ValueError("review overlay grid differs from the province id map")
        if self.overlay_tex is not None:
            self.overlay_tex.release()
        self.overlay_tex = self.ctx.texture((code.shape[1], code.shape[0]), 1,
                                            np.ascontiguousarray(code, dtype=np.int32).tobytes(), dtype="i4")
        self.overlay_tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.overlay_key = key

    # ------------------------------------------------------------------ draw
    def _set_camera(self, snapshot: CameraSnapshot, target_size: tuple[int, int], pixel_offset: tuple[float, float]) -> None:
        r, u, f = basis(snapshot)
        t = math.tan(math.radians(snapshot.fov_deg) * 0.5)
        aspect = target_size[0] / max(1, target_size[1])
        p = self.prog
        self._set(p, "u_eye", tuple(float(x) for x in eye_position(snapshot)))
        self._set(p, "u_right", tuple(float(x) for x in r))
        self._set(p, "u_up", tuple(float(x) for x in u))
        self._set(p, "u_fwd", tuple(float(x) for x in f))
        self._set(p, "u_tan", (float(t * aspect), float(t)))
        self._set(p, "u_target_size", (float(target_size[0]), float(target_size[1])))
        self._set(p, "u_pixel_offset", (float(pixel_offset[0]), float(pixel_offset[1])))

    def _bind_map(self, mode: int) -> None:
        p = self.prog
        self.id_tex.use(0)
        self.color_tex.use(1)
        self.info_tex.use(2)
        self._set(p, "u_ids", 0)
        self._set(p, "u_color", 1)
        self._set(p, "u_info", 2)
        self._set(p, "u_map_size", (self.id_tex.width, self.id_tex.height))
        self._set(p, "u_mode", int(mode))
        self._set(p, "u_r1", 0)
        for unit, name in enumerate(("u_r1_world", "u_r1_mid", "u_r1_fine"), 7):
            self._set(p, name, unit)

    def render(self, fbo: moderngl.Framebuffer, viewport: tuple[int, int, int, int], snapshot: CameraSnapshot,
               style: MapStyle, lod_level: int, mode: int = MODE_NORMAL, selected_region: int = -1,
               hover_dense: int = -1, overlay_colors: np.ndarray | None = None) -> None:
        """overlay_colors: RGBA [16, 4] per overlay class to show the uploaded review overlay; None hides it."""
        if self.id_tex is None or self.geo is None:
            raise RuntimeError("globe map not set")
        size = (viewport[2], viewport[3])
        self.mesh.draw(self, snapshot, size)
        fbo.use()
        self.ctx.viewport = viewport
        bg = (0.0, 0.0, 0.0, 1.0) if mode == MODE_ID else style.background
        fbo.clear(*bg)
        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE | moderngl.BLEND)
        p = self.prog
        self._bind_map(mode)
        self.mesh.bind(p, snapshot, size)
        if mode == MODE_NORMAL and overlay_colors is None:
            self.relief.bind(p, snapshot)
        self._set_camera(snapshot, (viewport[2], viewport[3]), (0.0, 0.0))
        self._set(p, "u_background", tuple(float(x) for x in bg))
        has_paper = self.paper_tex is not None and mode == MODE_NORMAL
        if has_paper:
            self.paper_tex.use(3)
        self._set(p, "u_paper", 3)
        self._set(p, "u_has_paper", 1 if has_paper else 0)
        self._set(p, "u_show_state", 1 if lod_level >= 1 else 0)
        self._set(p, "u_show_province", 1 if lod_level >= 2 else 0)
        self._set(p, "u_selected_region", int(selected_region))
        self._set(p, "u_hover_dense", int(hover_dense))
        for name, val in (("u_ocean_deep", style.ocean_deep), ("u_coast", style.coast_line), ("u_country", style.country_border),
                          ("u_state", style.state_border), ("u_province", style.province_border),
                          ("u_selection", style.selection), ("u_hover", style.hover)):
            self._set(p, name, tuple(float(x) for x in val))
        self._set(p, "u_widths", (float(style.country_border_px), float(style.state_border_px), float(style.province_border_px)))
        ov_on = mode == MODE_NORMAL and overlay_colors is not None and self.overlay_tex is not None
        (self.overlay_tex if ov_on else self._overlay_dummy).use(4)
        self._set(p, "u_overlay", 4)
        self._set(p, "u_overlay_on", 1 if ov_on else 0)
        if ov_on and "u_ov_colors" in p:
            cols = np.zeros((16, 4), np.float32)
            cols[: min(16, len(overlay_colors))] = np.asarray(overlay_colors, np.float32)[:16]
            p["u_ov_colors"].write(cols.tobytes())
            self._set(p, "u_ov_edge", (0.10, 0.10, 0.12, 0.75))
        cm_on = (mode == MODE_NORMAL or self.mesh.frame is not None) and self.cmask_idx_tex is not None
        (self.cmask_idx_tex if cm_on else self._cmask_dummy_idx).use(5)
        (self.cmask_rows_tex if cm_on else self._cmask_dummy_rows).use(6)
        self._set(p, "u_cmask_idx", 5)
        self._set(p, "u_cmask_rows", 6)
        self._set(p, "u_cmask_on", 1 if cm_on else 0)
        self._set(p, "u_sea", tuple(float(x) for x in style.ocean))
        self.vao.render(moderngl.TRIANGLES, vertices=3)

    def pick_pixel(self, snapshot: CameraSnapshot, target_size: tuple[int, int], px: int, py: int) -> int:
        """Dense province the frame of ``target_size`` device pixels drew at pixel (px, py) (top-left
        origin), or -1. Draws mode 1 for that single pixel with exactly the frame's arithmetic, so the
        answer is the drawn province, edges included (A02). Needs the GL context current."""
        if self.id_tex is None or self.geo is None:
            raise RuntimeError("globe map not set")
        w, h = int(target_size[0]), int(target_size[1])
        if not (0 <= px < w and 0 <= py < h):
            return -1
        self.draw_pick(snapshot, (w, h), px, py)
        sample = np.frombuffer(self._pick_fbo.read(components=4, dtype="f4"), "f4")
        self.hit = self.hit_key(snapshot, target_size, px, py), sample
        return int(sample[3])

    def hit_key(self, snapshot, size, px, py):
        return snapshot, size, px, py, self.mesh.serial, self.mesh.frame, self.id_tex.glo

    def draw_pick(self, snapshot, size, px, py):
        w, h = size
        if self._pick_fbo is None:
            self._pick_fbo = self.ctx.simple_framebuffer((1, 1), components=4, dtype="f4")
        self._pick_fbo.use()
        self.ctx.viewport = (0, 0, 1, 1)
        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE | moderngl.BLEND)
        self._bind_map(3)
        if self.mesh.frame is not None and self.mesh.frame != (snapshot, (w, h)) and snapshot.site:
            raise ValueError("stale site frame")
        self._overlay_dummy.use(4)
        self._set(self.prog, "u_overlay", 4)
        self._set(self.prog, "u_overlay_on", 0)
        use_coast = self.mesh.bind(self.prog, snapshot, (w, h)) and self.cmask_idx_tex is not None
        (self.cmask_idx_tex if use_coast else self._cmask_dummy_idx).use(5)
        (self.cmask_rows_tex if use_coast else self._cmask_dummy_rows).use(6)
        self._set(self.prog, "u_cmask_idx", 5)
        self._set(self.prog, "u_cmask_rows", 6)
        self._set(self.prog, "u_cmask_on", int(use_coast))
        self._set_camera(snapshot, (w, h), (float(px), float(h - 1 - py)))  # GL rows count from the bottom
        self.vao.render(moderngl.TRIANGLES, vertices=3)

    def poll_hover(self, snapshot, size, x, y):
        """Only consume a completed result for this exact visible frame and device pixel."""
        from .surface_feedback import Feedback

        key = self.hit_key(snapshot, size, x, y)
        if self.hit is not None and self.hit[0] == key:
            return int(self.hit[1][3])
        if self.feedback is None:
            self.feedback = Feedback(self.ctx, 1)
        ready = self.feedback.take(key)
        if ready is not None:
            self.hit = key, ready[0]
            return int(ready[0, 3])
        if self.feedback.key is None:
            self.draw_pick(snapshot, size, x, y)
            self.feedback.queue(self._pick_fbo, key)
        return None

    @staticmethod
    def _set(prog: moderngl.Program, name: str, value) -> None:
        if name in prog:  # the compiler may drop uniforms a mode does not use
            prog[name].value = value

    def release(self) -> None:
        if self.feedback is not None:
            self.feedback.release()
            self.feedback = None
        self.mesh.release()
        self.relief.release()
        for o in (self.vao, self.prog, self.id_tex, self.color_tex, self.info_tex, self.paper_tex, self._pick_fbo,
                  self.overlay_tex, self._overlay_dummy, self.cmask_idx_tex, self.cmask_rows_tex,
                  self._cmask_dummy_idx, self._cmask_dummy_rows):
            if o is not None:
                o.release()
