"""GLSL 330 for the Engine 1.0 foundation. Two colour outputs everywhere: location 0 = LIT (sunlight),
location 1 = EMISSIVE (screen emission). Depth is logarithmic, written per fragment from the view distance,
so one buffer covers a 1 m terrain detail and a planet 1e12 m away."""

COMMON = """
uniform float u_near;
uniform float u_far;
float log_depth(float z) { return clamp(log(max(z, u_near) / u_near) / log(u_far / u_near), 0.0, 1.0); }
"""

FULLSCREEN_VS = """
#version 330
in vec2 in_pos;
out vec2 v_ndc;
void main() { v_ndc = in_pos; gl_Position = vec4(in_pos, 0.0, 1.0); }
"""

BODY_FS = """
#version 330
in vec2 v_ndc;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
""" + COMMON + """
uniform mat3 u_cam;        // columns: right, up, forward (render axes)
uniform vec2 u_tan;        // tan(fov/2) * aspect, tan(fov/2)
uniform vec3 u_ro;         // (eye - centre) / radius, render axes (computed in float64)
uniform float u_R;         // radius, render units
uniform mat3 u_rot;        // body-fixed -> render axes
uniform vec3 u_sun;        // render axes
uniform float u_si;        // sun intensity (1 = 1 AU)
uniform float u_ambient;
uniform float u_flat;
uniform int u_style;       // 0 star, 1 albedo, 2 height, 3 banded, 4 flat
uniform vec3 u_color;
uniform sampler2D u_tex;
uniform int u_has_tex;
uniform vec2 u_texel;      // 1 / texture size
uniform vec3 u_cut_e, u_cut_n, u_cut_u;  // site patch axes, body-fixed
uniform float u_cut_half;  // patch half-size / radius; <= 0: no cut
uniform vec2 u_cut_off;    // patch centre along (e, n) from the body centre (not 0 on an ellipsoid)
uniform float u_bump;      // slope exaggeration for height style (presentation)
uniform vec4 u_ring;       // inner, outer, inner_clear_v, opacity (0 = no ring)
uniform vec2 u_gap;
uniform float u_ring_shadow;
uniform vec3 u_ring_color;
uniform int u_glow_only;   // star with a registered model: the glow only; the model itself is the disc

const float PI = 3.14159265358979;

float hit_spheroid(vec3 ro, vec3 rd, float q) {
    vec3 o = vec3(ro.x, ro.y * q, ro.z);
    vec3 d = vec3(rd.x, rd.y * q, rd.z);
    float a = dot(d, d), b = dot(o, d), c = dot(o, o) - 1.0;
    float disc = b * b - a * c;
    if (disc < 0.0) return -1.0;
    float s = sqrt(disc);
    float t0 = (-b - s) / a;
    if (t0 > 0.0) return t0;
    float t1 = (-b + s) / a;
    return t1 > 0.0 ? t1 : -1.0;
}

float ring_density(float r) {
    if (u_ring.w <= 0.0 || r < u_ring.x || r > u_ring.y) return 0.0;
    float v = (r - u_ring.x) / (u_ring.y - u_ring.x);
    if (v < u_ring.z) return 0.0;
    if (v > u_gap.x && v < u_gap.y) return 0.05;
    return clamp(0.78 + 0.07 * cos(160.0 * v) + 0.1 * cos(61.0 * v) - 0.27 * step(0.72, v), 0.0, 1.0);
}

vec3 ring_albedo(float r) {
    float v = (r - u_ring.x) / (u_ring.y - u_ring.x);
    return u_ring_color * (0.78 + 0.07 * cos(160.0 * v) + 0.1 * cos(61.0 * v) - 0.27 * step(0.72, v));
}

vec2 latlon_uv(vec3 p) {
    float lat = asin(clamp(p.y, -1.0, 1.0));
    float lon = atan(p.x, p.z);
    return vec2(lon / (2.0 * PI) + 0.5, 0.5 - lat / PI);
}

void main() {
    vec3 rd = normalize(u_cam[2] + u_cam[0] * v_ndc.x * u_tan.x + u_cam[1] * v_ndc.y * u_tan.y);
    mat3 inv = transpose(u_rot);
    vec3 ro_b = inv * u_ro;
    vec3 rd_b = inv * rd;
    vec3 sun_b = normalize(inv * u_sun);
    float q = 1.0 / (1.0 - u_flat);
    float tP = hit_spheroid(ro_b, rd_b, q);
    if (tP > 0.0 && u_cut_half > 0.0) {  // the site's terrain mesh replaces the sphere under its footprint
        vec3 pc = ro_b + rd_b * tP;
        if (dot(pc, u_cut_u) > 0.0 && abs(dot(pc, u_cut_e) - u_cut_off.x) < u_cut_half
            && abs(dot(pc, u_cut_n) - u_cut_off.y) < u_cut_half) tP = -1.0;
    }
    float tR = -1.0;
    float dens = 0.0;
    if (u_ring.w > 0.0 && abs(rd_b.y) > 1e-7) {
        float t = -ro_b.y / rd_b.y;
        if (t > 0.0) {
            vec3 pr = ro_b + rd_b * t;
            dens = ring_density(length(pr.xz));
            if (dens > 0.0) tR = t;
        }
    }
    vec3 lit = vec3(0.0);
    vec3 emis = vec3(0.0);
    float alpha = 0.0;
    float tnear = -1.0;
    if (u_style == 0) {  // star: emission only (disc + glow); never lit
        float b = dot(ro_b, rd_b);
        float d2 = dot(ro_b, ro_b) - b * b;
        float glow = exp(-max(d2 - 1.0, 0.0) * 0.9) * 0.6 + 0.25 / (1.0 + 6.0 * max(d2 - 1.0, 0.0));
        if (tP > 0.0) {
            if (u_glow_only == 1) discard;  // never under the model: a model that emits nothing must show as dark
            vec3 p = ro_b + rd_b * tP;
            float mu = clamp(dot(normalize(p), -rd_b), 0.0, 1.0);
            emis = u_color * (0.55 + 0.45 * mu) * 1.4;
            tnear = tP;
        } else if (b < 0.0 && glow > 0.02) {
            emis = u_color * glow;
            tnear = -b;
        } else {
            discard;
        }
        o_lit = vec4(0.0);
        o_emis = vec4(emis, 1.0);
        gl_FragDepth = log_depth(tnear * u_R * dot(rd, u_cam[2]));
        return;
    }
    if (tP > 0.0) {
        vec3 p = ro_b + rd_b * tP;
        vec3 n = normalize(vec3(p.x, p.y * q * q, p.z));
        vec3 u = normalize(p);
        vec3 alb = u_color;
        float spec = 0.0;
        if (u_style == 1 && u_has_tex == 1) {
            vec4 t = texture(u_tex, latlon_uv(n));  // map latitudes are geodetic: the ellipsoid normal
            alb = t.rgb;
            spec = t.a;
        } else if (u_style == 2 && u_has_tex == 1) {
            vec2 uv = latlon_uv(u);
            float h = texture(u_tex, uv).r;
            float hx = texture(u_tex, uv + vec2(u_texel.x, 0.0)).r - texture(u_tex, uv - vec2(u_texel.x, 0.0)).r;
            float hy = texture(u_tex, uv - vec2(0.0, u_texel.y)).r - texture(u_tex, uv + vec2(0.0, u_texel.y)).r;
            float lat = asin(clamp(u.y, -1.0, 1.0));
            float dlon = 2.0 * PI * u_texel.x * 2.0, dlat = PI * u_texel.y * 2.0;
            vec3 E = normalize(cross(vec3(0.0, 1.0, 0.0), u) + vec3(1e-6, 0.0, 0.0));
            vec3 N = cross(u, E);
            float pole = 1.0 - smoothstep(0.985, 0.9995, abs(u.y));  // equirect rows are coarse at the poles
            float gE = hx / (dlon * max(cos(lat), 0.02)) * u_bump * pole;
            float gN = hy / dlat * u_bump * pole;
            n = normalize(n - (gE * E + gN * N));
            alb = vec3(0.085 + 0.05 * clamp((h + 2000.0) / 6000.0, 0.0, 1.0));
        } else if (u_style == 3) {
            float lat = asin(clamp(u.y, -1.0, 1.0));
            float band = 0.82 + 0.1 * cos(lat * 18.0) + 0.06 * cos(lat * 41.0 + 1.3) - 0.08 * smoothstep(0.9, 1.3, abs(lat));
            alb = u_color * band;
        }
        float ndl = max(dot(n, sun_b), 0.0);
        float vis = 1.0;
        if (u_ring.w > 0.0 && abs(sun_b.y) > 1e-5) {  // ring shadow on the planet, along the sun ray
            float ts = -p.y / sun_b.y;
            if (ts > 0.0) vis -= u_ring_shadow * ring_density(length((p + sun_b * ts).xz));
        }
        lit = alb * (u_ambient + u_si * ndl * vis);
        if (spec > 0.0) {
            vec3 h = normalize(sun_b - rd_b);
            lit += vec3(0.5, 0.6, 0.7) * pow(max(dot(n, h), 0.0), 60.0) * spec * u_si * vis * 0.6;
        }
        if (u_style == 1) {  // thin atmosphere rim, sunlit side only
            float rim = pow(1.0 - max(dot(n, -rd_b), 0.0), 3.0);
            lit += vec3(0.25, 0.42, 0.85) * rim * u_si * smoothstep(-0.2, 0.3, dot(n, sun_b)) * 0.5;
        }
        alpha = 1.0;
        tnear = tP;
    }
    bool ring_front = tR > 0.0 && (tP < 0.0 || tR < tP);
    if (ring_front) {  // ring in front of the planet (or no planet behind): composite over it
        vec3 pr = ro_b + rd_b * tR;
        float sh = hit_spheroid(pr + sun_b * 1e-4, sun_b, q) > 0.0 ? 1.0 : 0.0;  // planet shadow on the ring
        vec3 rc = ring_albedo(length(pr.xz)) * (u_ambient + u_si * (0.25 + 0.75 * abs(sun_b.y)) * (1.0 - 0.82 * sh));
        float a = dens * u_ring.w;
        lit = rc * a + lit * (1.0 - a) * alpha;
        alpha = a + alpha * (1.0 - a);
        if (tnear < 0.0) tnear = tR;
    }
    if (alpha <= 0.0) discard;
    o_lit = vec4(lit / max(alpha, 1e-4), alpha);
    o_emis = vec4(0.0, 0.0, 0.0, 0.0);
    gl_FragDepth = log_depth(tnear * u_R * dot(rd, u_cam[2]));
}
"""

SKY_FS = """
#version 330
in vec2 v_ndc;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
uniform mat3 u_cam;
uniform vec2 u_tan;
uniform vec3 u_up;     // local up, render axes
uniform vec3 u_sun;    // render axes
uniform float u_si;
void main() {
    vec3 rd = normalize(u_cam[2] + u_cam[0] * v_ndc.x * u_tan.x + u_cam[1] * v_ndc.y * u_tan.y);
    float e = dot(rd, u_up);
    float se = dot(u_sun, u_up);
    float day = smoothstep(-0.12, 0.15, se);
    vec3 zen = mix(vec3(0.002, 0.004, 0.01), vec3(0.12, 0.26, 0.6), day);
    vec3 hor = mix(vec3(0.01, 0.012, 0.02), vec3(0.55, 0.65, 0.8), day);
    vec3 c = mix(hor, zen, pow(clamp(e, 0.0, 1.0), 0.45));
    float mie = pow(max(dot(rd, u_sun), 0.0), 24.0) * day;
    o_lit = vec4((c + vec3(1.0, 0.85, 0.6) * mie * 0.6) * u_si, 1.0);
    o_emis = vec4(0.0);
    gl_FragDepth = 1.0;
}
"""

LINE_VS = """
#version 330
in vec3 in_pos;
uniform mat4 u_vp;
out float v_z;
void main() { vec4 v = u_vp * vec4(in_pos, 1.0); v_z = v.w; gl_Position = v; }
"""

LINE_FS = """
#version 330
in float v_z;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
""" + COMMON + """
uniform vec4 u_color;
uniform float u_over;  // 1: also cover the sunlit surface under the line, so it keeps its colour on a bright body
void main() { o_lit = vec4(0.0, 0.0, 0.0, u_color.a * u_over); o_emis = u_color; gl_FragDepth = log_depth(v_z); }
"""

MARKER_VS = """
#version 330
in vec2 in_corner;
in vec4 in_marker;   // x_px, y_px, radius_px, kind
in vec3 in_color;
uniform vec2 u_size;
out vec2 v_uv;
out vec3 v_color;
out float v_kind;
void main() {
    vec2 px = in_marker.xy + in_corner * (in_marker.z + 3.0);
    v_uv = in_corner * (in_marker.z + 3.0) / in_marker.z;
    v_color = in_color;
    v_kind = in_marker.w;
    gl_Position = vec4(px.x / u_size.x * 2.0 - 1.0, 1.0 - px.y / u_size.y * 2.0, 0.0, 1.0);
}
"""

MARKER_FS = """
#version 330
in vec2 v_uv;
in vec3 v_color;
in float v_kind;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
void main() {
    float r = length(v_uv);
    float ring = smoothstep(0.78, 0.9, r) * (1.0 - smoothstep(1.0, 1.12, r));
    float dot_ = 1.0 - smoothstep(0.18, 0.3, r);
    float a = max(ring, dot_ * (v_kind > 0.5 ? 1.0 : 0.0));
    if (a <= 0.01) discard;
    o_lit = vec4(0.0);
    o_emis = vec4(v_color * a, a);
}
"""

TERRAIN_VS = """
#version 330
in vec3 in_pos;     // site ENU metres (east, up, north) incl. curvature
in vec3 in_normal;
in vec2 in_uv;
uniform mat3 u_site_rot;   // ENU -> render axes
uniform vec3 u_site_off;   // site origin - eye, render units
uniform mat4 u_view;
uniform mat4 u_proj;
uniform float u_wave;      // sea: vertical wave amplitude (metres), 0 for land
uniform float u_time;
out vec3 v_n;
out vec2 v_uv;
out float v_z;
out vec3 v_enu;
void main() {
    vec3 p = in_pos;
    if (u_wave > 0.0) {
        p.y += u_wave * (sin(p.x * 0.004 + u_time * 0.9) * 0.6 + sin(p.z * 0.0057 - u_time * 1.3) * 0.4);
    }
    vec3 r = u_site_rot * p + u_site_off;
    vec4 v = u_view * vec4(r, 1.0);
    v_z = -v.z;
    v_n = in_normal;
    v_uv = in_uv;
    v_enu = p;
    gl_Position = u_proj * v;
}
"""

TERRAIN_FS = """
#version 330
in vec3 v_n;
in vec2 v_uv;
in float v_z;
in vec3 v_enu;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
""" + COMMON + """
uniform vec3 u_sun_enu;
uniform float u_si;
uniform float u_ambient;
uniform sampler2D u_shadow;   // 1 = lit, 0 = in a cast shadow
uniform sampler2D u_field;    // relief: heights (m); coast: land fraction
uniform int u_kind;           // 0 relief terrain, 1 coast land
void main() {
    vec3 n = normalize(v_n);
    float sh = texture(u_shadow, v_uv).r;
    vec3 alb;
    if (u_kind == 0) {
        float h = texture(u_field, v_uv).r;
        alb = vec3(0.11 + 0.04 * clamp((h + 3000.0) / 5000.0, 0.0, 1.0));
    } else {
        float f = texture(u_field, v_uv).r;
        float beach = 1.0 - smoothstep(0.5, 0.58, f);
        alb = mix(vec3(0.16, 0.24, 0.11), vec3(0.42, 0.38, 0.28), beach);
        alb = mix(alb, vec3(0.08, 0.09, 0.07), smoothstep(0.5, 0.2, f));  // sea floor (under water)
    }
    float ndl = max(dot(n, normalize(u_sun_enu)), 0.0);
    o_lit = vec4(alb * (u_ambient + u_si * ndl * sh), 1.0);
    o_emis = vec4(0.0);
    gl_FragDepth = log_depth(v_z);
}
"""

SEA_FS = """
#version 330
in vec3 v_n;
in vec2 v_uv;
in float v_z;
in vec3 v_enu;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
""" + COMMON + """
uniform vec3 u_sun_enu;
uniform vec3 u_eye_enu;
uniform float u_si;
uniform float u_ambient;
uniform float u_time;
uniform sampler2D u_field;   // land fraction; water only where < 0.5 (the coastline is the 0.5 contour)
void main() {
    float f = texture(u_field, v_uv).r;
    if (f >= 0.5) discard;
    vec2 p = v_enu.xz;
    // moving normal: sum of travelling waves (presentation)
    float t = u_time;
    vec2 g = vec2(0.0);
    // a wave shorter than ~10 px reads as a regular lattice (or aliases): fade it by its wavelength in screen pixels
    float mpp = max(length(dFdx(p)), length(dFdy(p)));  // metres per pixel here
    #define FADE(k) (1.0 - smoothstep(0.25, 0.6, (k) * mpp))  // TODO(balance): presentation
    // a long diagonal swell (~5 km) keeps the water moving when the short waves have faded far out
    g += 0.8 * vec2(0.00085, 0.00085) * cos(dot(p, vec2(0.00085, 0.00085)) + t * 0.5) * FADE(0.0012);  // TODO(balance): presentation
    g += 0.6 * vec2(0.004, 0.0) * cos(p.x * 0.004 + t * 0.9) * FADE(0.004);
    g += 0.4 * vec2(0.0, 0.0057) * cos(p.y * 0.0057 - t * 1.3) * FADE(0.0057);
    g += 0.25 * vec2(0.021, 0.017) * cos(dot(p, vec2(0.021, 0.017)) - t * 2.1) * FADE(0.027);
    g += 0.15 * vec2(-0.033, 0.041) * cos(dot(p, vec2(-0.033, 0.041)) + t * 2.9) * FADE(0.053);
    vec3 n = normalize(vec3(-g.x * 9.0, 1.0, -g.y * 9.0));
    vec3 s = normalize(u_sun_enu);
    vec3 v = normalize(u_eye_enu - v_enu);
    float fres = 0.04 + 0.96 * pow(1.0 - max(dot(n, v), 0.0), 5.0);
    vec3 deep = vec3(0.01, 0.05, 0.09), shallow = vec3(0.04, 0.16, 0.18);
    vec3 col = mix(deep, shallow, smoothstep(0.0, 0.5, f));
    vec3 sky = vec3(0.35, 0.5, 0.75) * smoothstep(-0.1, 0.2, s.y);
    vec3 h = normalize(s + v);
    float spec = pow(max(dot(n, h), 0.0), 180.0) * 2.5;
    float foam = smoothstep(0.38, 0.5, f) * (0.55 + 0.45 * sin(t * 1.7 + (p.x + p.y) * 0.05) * FADE(0.071));
    vec3 lit = col * (u_ambient + u_si * max(dot(n, s), 0.0)) + sky * fres * u_si + vec3(1.0) * spec * u_si;
    lit = mix(lit, vec3(0.8) * (u_ambient + u_si * max(s.y, 0.0)), foam * 0.6);
    o_lit = vec4(lit, 1.0);
    o_emis = vec4(0.0);
    gl_FragDepth = log_depth(v_z);
}
"""

PROP_VS = """
#version 330
in vec3 in_pos;      // unit box, base at 0
in vec3 in_normal;
in vec4 in_inst;     // east, ground height (incl. curvature), north, size
in vec4 in_inst2;    // height, r, g, b
uniform mat3 u_site_rot;
uniform vec3 u_site_off;
uniform mat4 u_view;
uniform mat4 u_proj;
out vec3 v_n;
out vec3 v_col;
out float v_z;
void main() {
    vec3 p = vec3(in_inst.x + in_pos.x * in_inst.w, in_inst.y + in_pos.y * in_inst2.x, in_inst.z + in_pos.z * in_inst.w);
    vec4 v = u_view * vec4(u_site_rot * p + u_site_off, 1.0);
    v_z = -v.z;
    v_n = in_normal;
    v_col = in_inst2.yzw;
    gl_Position = u_proj * v;
}
"""

PROP_FS = """
#version 330
in vec3 v_n;
in vec3 v_col;
in float v_z;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
""" + COMMON + """
uniform vec3 u_sun_enu;
uniform float u_si;
uniform float u_ambient;
void main() {
    float ndl = max(dot(normalize(v_n), normalize(u_sun_enu)), 0.0);
    o_lit = vec4(v_col * (u_ambient * 2.0 + u_si * ndl), 1.0);
    o_emis = vec4(v_col * 0.04, 1.0);  // window glow: emission channel, never shadowed
    gl_FragDepth = log_depth(v_z);
}
"""

COMPOSITE_FS = """
#version 330
in vec2 v_ndc;
out vec4 o_color;
uniform sampler2D u_lit;
uniform sampler2D u_emis;
uniform float u_exposure;
uniform float u_emissive_gain;
void main() {
    vec2 uv = v_ndc * 0.5 + 0.5;
    vec3 l = max(texture(u_lit, uv).rgb * u_exposure, 0.0);
    vec3 c = pow(l / (1.0 + l), vec3(1.0 / 2.2)) + texture(u_emis, uv).rgb * u_emissive_gain;
    o_color = vec4(clamp(c, 0.0, 1.0), 1.0);
}
"""

# Registered body models (game/engine1/body_models.py, default OFF): a real mesh in the body-fixed frame, scaled
# from model units on the CPU side (u_scale = render units per model unit). Same light rule as BODY_FS: sunlight and
# fill only into LIT; a star model writes EMISSIVE only. Depth is the same logarithmic depth.
MODEL_VS = """
#version 330
in vec3 in_pos;      // model units, body-fixed (+Y north, +Z lon 0, +X lon 90 E)
in vec3 in_normal;
in vec2 in_uv;
uniform mat3 u_rot;      // body-fixed -> render axes
uniform vec3 u_center;   // body centre - eye, render units (float64 on the CPU)
uniform float u_scale;   // render units per model unit
uniform mat4 u_view;
uniform mat4 u_proj;
out vec3 v_nb;
out vec3 v_pb;
out vec2 v_uv;
out float v_z;
void main() {
    vec3 pb = in_pos * u_scale;
    vec4 v = u_view * vec4(u_center + u_rot * pb, 1.0);
    v_z = -v.z;
    v_nb = in_normal;
    v_pb = pb;
    v_uv = in_uv;
    gl_Position = u_proj * v;
}
"""

MODEL_FS = """
#version 330
in vec3 v_nb;
in vec3 v_pb;
in vec2 v_uv;
in float v_z;
layout(location = 0) out vec4 o_lit;
layout(location = 1) out vec4 o_emis;
""" + COMMON + """
uniform vec3 u_sun_b;      // sun direction, body-fixed
uniform float u_si;
uniform float u_ambient;
uniform vec4 u_base;       // baseColorFactor (linear)
uniform sampler2D u_tex;   // base colour (sRGB texture: sampled as linear)
uniform int u_has_tex;
uniform vec3 u_emis;       // emissiveFactor x KHR_materials_emissive_strength (linear)
uniform sampler2D u_emis_tex;  // emission (sRGB texture: sampled as linear)
uniform int u_has_emis_tex;
uniform float u_emis_gain; // the star's emission scale of the existing disc (1 for other bodies)
uniform int u_alpha_mode;  // 0 opaque, 1 mask, 2 blend
uniform float u_cutoff;
uniform int u_star;        // 1: emission only (the star)
uniform float u_occ_r;     // the body's radius (render units): its shadow on rings and shells; 0 = none
uniform int u_ring_part;   // 1: a ring part, lit by the existing ring rule of BODY_FS (thin particle layer)
void main() {
    vec4 c = u_base;
    if (u_has_tex == 1) c *= texture(u_tex, v_uv);
    if (u_alpha_mode == 1 && c.a < u_cutoff) discard;
    float a = u_alpha_mode == 2 ? c.a : 1.0;
    if (a <= 0.002) discard;
    vec3 e = u_emis;
    if (u_has_emis_tex == 1) e *= texture(u_emis_tex, v_uv).rgb;
    e *= u_emis_gain;
    if (u_star == 1) {  // glTF emission only: the base colour of a star model is not light
        o_lit = vec4(0.0);
        o_emis = vec4(e, a);
        gl_FragDepth = log_depth(v_z);
        return;
    }
    vec3 n = normalize(v_nb);
    if (!gl_FrontFacing) n = -n;  // glTF: the back of a double-sided surface uses the reversed normal
    float ndl = max(dot(n, u_sun_b), 0.0);
    float vis = 1.0;
    float lp = length(v_pb);
    if (u_occ_r > 0.0 && lp > u_occ_r * 1.02) {  // the body's shadow on its rings and outer shells
        float t = dot(v_pb, u_sun_b);
        if (t < 0.0 && lp * lp - t * t < u_occ_r * u_occ_r) vis = 0.0;
    }
    if (u_ring_part == 1) {  // same as the analytic rings: lit from either side, darker in the planet's shadow
        o_lit = vec4(c.rgb * (u_ambient + u_si * (0.25 + 0.75 * abs(u_sun_b.y)) * (1.0 - 0.82 * (1.0 - vis))), a);
    } else {
        o_lit = vec4(c.rgb * (u_ambient + u_si * ndl * vis), a);
    }
    o_emis = max(u_emis.r, max(u_emis.g, u_emis.b)) > 0.0 ? vec4(e, a) : vec4(0.0);  // glTF emission adds light
    gl_FragDepth = log_depth(v_z);
}
"""
