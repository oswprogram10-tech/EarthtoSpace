"""Giant planet picture: one ray-cast formula, written twice (GLSL for the GPU, NumPy for the low-spec path).

Lighting, atmosphere rim and ring formulas are the ones of tools/m5d_gas_giant_preview.py (contract R2,
commit 1960e8e). The albedo (bands, spots, cloud streaks) is this runtime's own procedural candidate: it uses
no image, texture or model file and does not stand in for the concept's textures.

Body frame: pole +Y, spheroid x^2 + (y/b)^2 + z^2 = 1 with b = 1 - flattening (equatorial radius 1).
Layers: 1 body, 2 atmosphere, 4 rings, 8 composite on the background (opaque output).
"""

from __future__ import annotations

import math

import numpy as np

from .spec import BODY_INDEX, MAX_BANDS, Camera, frames, ring_params

BACKGROUND = (5 / 255.0, 7 / 255.0, 12 / 255.0)
LAYER_BODY, LAYER_ATMOSPHERE, LAYER_RINGS, LAYER_COMPOSITE = 1, 2, 4, 8
ALL_LAYERS = 15
# quality -> (fbm octaves, supersampling per axis). TODO(balance): presentation only
QUALITY = {"low": (3, 1), "normal": (4, 1), "high": (5, 2)}
FW_MAX = 0.1  # cap of the per-pixel ring radius change (equatorial radii), same constant as in FRAG

VERT = """
#version 330
in vec2 pos; out vec2 uv;
void main(){ uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0., 1.); }
"""

FRAG = """
#version 330
in vec2 uv; out vec4 color;
uniform vec3 eye, fwd, rightv, upv, sun, tint, bandColor, background;
uniform float tanHalf, aspect, flat_, specK, expo;
uniform int bodyId, layers, octaves, ss;
uniform int ringOn, bandN;
uniform float rIn, rOut, vClear, gap0, gap1, ringShadow, ringOpacity, minPx;
uniform float bandR[12], bandW[12], bandA[12];
uniform vec2 pixel;
const float PI = 3.14159265358979;
const float FW_MAX = .1;   // equatorial radii, see main()

float hash13(vec3 p3){ p3 = fract(p3 * .1031); p3 += dot(p3, p3.zyx + 31.32); return fract((p3.x + p3.y) * p3.z); }
float vnoise3(vec3 x){   // not "noise3": that is a GLSL built-in returning vec3 (strict drivers refuse the overload)
    vec3 i = floor(x); vec3 f = x - i; vec3 u = f * f * (3. - 2. * f);
    float a = mix(hash13(i), hash13(i + vec3(1., 0., 0.)), u.x);
    float b = mix(hash13(i + vec3(0., 1., 0.)), hash13(i + vec3(1., 1., 0.)), u.x);
    float c = mix(hash13(i + vec3(0., 0., 1.)), hash13(i + vec3(1., 0., 1.)), u.x);
    float d = mix(hash13(i + vec3(0., 1., 1.)), hash13(i + vec3(1., 1., 1.)), u.x);
    return mix(mix(a, b, u.y), mix(c, d, u.y), u.z);
}
float fbm(vec3 x){
    float a = .5, s = 0., n = 0.;
    for (int i = 0; i < octaves; i++) { s += a * vnoise3(x); n += a; x = x * 2.03 + vec3(1.7, 9.2, 3.1); a *= .5; }
    return s / n;
}
float sstep(float e0, float e1, float x){ float t = clamp((x - e0) / (e1 - e0), 0., 1.); return t * t * (3. - 2. * t); }
float wrapd(float a){ return a - 2. * PI * floor((a + PI) / (2. * PI)); }
float spot(float lat, float lon, float lat0, float lon0, float a, float b){
    float dl = wrapd(lon - lon0) * cos(lat); float dp = lat - lat0; return (dp / b) * (dp / b) + (dl / a) * (dl / a);
}
vec3 albedo(vec3 qs){
    float s = clamp(qs.y, -1., 1.); float lat = asin(s); float lon = atan(qs.x, qs.z);
    vec3 streak = vec3(qs.x * 3., qs.y * 14., qs.z * 3.);
    vec3 col;
    if (bodyId == 0) {            // Jupiter: belts and zones, streaks, Great Red Spot
        float t = s + .045 * (fbm(streak + vec3(7.1, 0., 2.3)) - .5);
        float b = .6 * sin(t * 23.) + .3 * sin(t * 9. + .4) + .25 * sin(t * 37. + 1.3);
        col = mix(vec3(.90, .85, .74), vec3(.78, .62, .46), sstep(-.35, .45, b));
        col = mix(col, vec3(.56, .41, .31), .8 * sstep(.55, .95, b));
        col *= .9 + .2 * fbm(vec3(qs.x * 7., qs.y * 44., qs.z * 7.) + vec3(3.3, 1.1, 8.8));
        col = mix(col, vec3(.58, .55, .52), sstep(.80, .97, abs(s)));
        float d = spot(lat, lon, -.393, .3, .20, .105);
        col = mix(col, vec3(.93, .88, .78), .7 * ((1. - sstep(1.05, 1.5, d)) - (1. - sstep(.85, 1.05, d))));
        col = mix(col, vec3(.78, .40, .27), .85 * (1. - sstep(.45, 1., d)));
    } else if (bodyId == 1) {     // Saturn: soft butterscotch bands
        float t = s + .015 * (fbm(streak * vec3(1., 1.3, 1.) + vec3(2., 4., 1.)) - .5);
        float b = .5 * sin(t * 31. + .3) + .5 * sin(t * 12. + .9);
        col = mix(vec3(.90, .81, .62), vec3(.79, .68, .48), sstep(-.6, .6, b));
        col = mix(col, vec3(.69, .59, .42), .6 * sstep(.65, .95, b));
        col *= .95 + .1 * fbm(vec3(qs.x * 6., qs.y * 50., qs.z * 6.) + vec3(5., 2., 7.));
        col = mix(col, vec3(.62, .63, .58), sstep(.78, .97, s));
    } else if (bodyId == 2) {     // Uranus: pale cyan, almost featureless, brighter pole
        col = vec3(.66, .86, .89) * (.975 + .025 * sin(s * 17. + .5));
        col *= .985 + .03 * fbm(vec3(qs.x * 4., qs.y * 20., qs.z * 4.) + vec3(9., 3., 1.));
        col = mix(col, vec3(.80, .93, .94), .7 * sstep(.55, .95, s));
    } else {                      // Neptune: deep blue bands, dark spot, white companion and cirrus
        float t = s + .03 * (fbm(streak * vec3(1., .8, 1.) + vec3(4., 8., 6.)) - .5);
        float b = .55 * sin(t * 13. + .4) + .45 * sin(t * 29. + 2.);
        col = mix(vec3(.26, .45, .88), vec3(.17, .31, .72), sstep(-.2, .8, b));
        float d = spot(lat, lon, -.35, -.5, .26, .12);
        col = mix(col, vec3(.10, .17, .48), .9 * (1. - sstep(.45, 1., d)));
        float d2 = spot(lat, lon, -.47, -.35, .14, .04);
        col = mix(col, vec3(.88, .92, .98), .8 * (1. - sstep(.3, 1., d2)));
        float c = fbm(vec3(qs.x * 4., qs.y * 32., qs.z * 4.) + vec3(1., 6., 2.));
        col = mix(col, vec3(.90, .94, 1.), .65 * sstep(.62, .80, c) * sstep(.15, .5, abs(s)) * (1. - sstep(.8, .95, abs(s))));
    }
    return col;
}
float ringBand(float r){
    float v = (r - rIn) / (rOut - rIn);
    return step(vClear, v) * step(v, 1.) * (1. - step(gap0, v) * step(v, gap1));
}
float thinAlpha(float r, float fw){
    float a = 0.;
    for (int i = 0; i < bandN; i++) {
        float h = .5 * max(bandW[i], minPx * fw);
        a += bandA[i] * clamp(1. - (abs(r - bandR[i]) - h) / max(fw, 1e-6), 0., 1.);
    }
    return min(a, 1.);
}
float hitSpheroid(vec3 o, vec3 d){
    vec3 sc = vec3(1., 1. / (1. - flat_), 1.);
    vec3 os = o * sc, ds = d * sc;
    float a = dot(ds, ds), b = dot(os, ds), c = dot(os, os) - 1.;
    float h = b * b - a * c;
    if (h < 0.) return -1.;
    float t = (-b - sqrt(h)) / a;
    if (t > 1e-4) return t;
    t = (-b + sqrt(h)) / a;
    return t > 1e-4 ? t : -1.;
}
vec4 shadeRay(vec3 dir, float fw){
    float tP = hitSpheroid(eye, dir);
    float tR = -1., rR = 0., tPlane = -1.;
    if (abs(dir.y) > 1e-6) { tPlane = -eye.y / dir.y; rR = length((eye + dir * tPlane).xz); }
    float ringA = 0.;
    if (ringOn == 1 && tPlane > 0. && ringBand(rR) > .5) { tR = tPlane; ringA = 1.; }
    if (ringOn == 2 && tPlane > 0.) { float a = thinAlpha(rR, fw); if (a > 0.) { tR = tPlane; ringA = a; } }
    ringA *= ringOpacity;
    bool ringFront = tR > 0. && (tP < 0. || tR < tP);
    vec4 outc = vec4(0.);
    if (tP > 0.) {
        vec3 q = eye + dir * tP;
        float b = 1. - flat_;
        vec3 N = normalize(vec3(q.x, q.y / (b * b), q.z));
        float light = dot(N, sun);
        float facing = clamp(dot(N, -dir), 0., 1.);
        float rim = pow(1. - facing, 3.);
        float twilight = sstep(-.22, .27, light);
        vec3 base = albedo(vec3(q.x, q.y / b, q.z));
        float vis = 1.;
        if (ringOn == 1 && ringShadow > 0. && abs(sun.y) > .001) {
            float a = -q.y / sun.y;
            vis -= ringShadow * ringBand(length((q + sun * a).xz)) * step(0., a);
        }
        float glint = pow(max(0., dot(N, normalize(sun - dir))), expo);
        vec3 lit = base * (.112 + vis * sqrt(max(0., light)) * .99) + specK * glint * twilight;
        vec3 air = tint * (.13 + .64 * twilight) * (rim + .09);
        vec3 rgb = vec3(0.); float alpha = 0.;
        if ((layers & 1) != 0) { rgb += lit; alpha = 1.; }
        if ((layers & 2) != 0) { rgb += air; alpha = max(alpha, clamp(max(air.r, max(air.g, air.b)), 0., 1.)); }
        outc = vec4(rgb, alpha);
    }
    if ((layers & 4) != 0 && ringFront && ringA > 0.) {
        vec3 p = eye + dir * tR;
        vec3 col = bandColor;
        if (ringOn == 1) {
            float v = (rR - rIn) / (rOut - rIn);
            col = vec3(.92, .8, .62) * (.78 + .07 * cos(160. * v) + .1 * cos(61. * v) - .27 * step(.72, v));
        }
        float shade = hitSpheroid(p, sun) > 0. ? 1. : 0.;
        vec3 lit = col * (.47 + .66 * abs(sun.y)) * (1. - .82 * shade);
        outc = vec4(lit * ringA, ringA) + (1. - ringA) * outc;
    }
    return outc;
}
vec3 rayAt(vec2 n){ return normalize(fwd + n.x * tanHalf * aspect * rightv + n.y * tanHalf * upv); }
void main(){
    vec2 ndc = uv * 2. - 1.;
    vec3 d0 = rayAt(ndc);
    float r0 = 0.;
    if (abs(d0.y) > 1e-6) r0 = length((eye + d0 * (-eye.y / d0.y)).xz);
    // uniform control flow: every fragment computes it. Capped: where a ray runs almost along the ring plane the
    // plane radius jumps between neighbouring pixels, and an uncapped width would draw the thin rings as a line
    float fw = min(fwidth(r0), FW_MAX);
    vec4 acc = vec4(0.);
    for (int i = 0; i < ss; i++) for (int j = 0; j < ss; j++) {
        vec2 o = (vec2(float(i), float(j)) + .5) / float(ss) - .5;
        acc += shadeRay(rayAt(ndc + o * pixel), fw);
    }
    acc /= float(ss * ss);
    if ((layers & 8) != 0) color = vec4(max(acc.rgb, 0.) + background * (1. - clamp(acc.a, 0., 1.)), 1.);
    else color = acc;
}
"""


def uniforms(spec: dict, key: str, cam: Camera, width: int, height: int, layers: int, quality: str) -> dict:
    """Every uniform of FRAG for one picture (also what the CPU path reads)."""
    fr = frames(spec, key, cam)
    body = spec["bodies"][key]
    atm = body["atmosphere"]
    rp = ring_params(spec, key)
    octaves, ss = QUALITY[quality]
    return {
        "eye": tuple(map(float, fr["eye"])), "fwd": tuple(map(float, fr["fwd"])),
        "rightv": tuple(map(float, fr["right"])), "upv": tuple(map(float, fr["up"])),
        "sun": tuple(map(float, fr["sun"])), "tint": tuple(map(float, atm["tint"])),
        "bandColor": rp["colour"], "background": BACKGROUND,
        "tanHalf": float(fr["tan_half"]), "aspect": float(width) / float(max(1, height)),
        "flat_": float(body["flattening"]), "specK": float(atm["specular"]), "expo": float(atm["exponent"]),
        "bodyId": BODY_INDEX[key], "layers": int(layers), "octaves": int(octaves), "ss": int(ss),
        "ringOn": rp["kind"], "bandN": rp["n"], "rIn": rp["r_in"], "rOut": rp["r_out"], "vClear": rp["v_clear"],
        "gap0": rp["gap0"], "gap1": rp["gap1"], "ringShadow": rp["shadow"], "ringOpacity": rp["opacity"],
        "minPx": rp["min_px"], "bandR": rp["band_r"], "bandW": rp["band_w"], "bandA": rp["band_a"],
        "pixel": (2.0 / max(1, width), 2.0 / max(1, height)),
    }


class GiantRenderer:
    """GPU path: a full-screen quad on a ModernGL context (the observation widget's or a standalone one)."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.released = False
        self.prog = self.vbo = self.vao = None
        try:
            self.prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
            quad = np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4")
            self.vbo = ctx.buffer(quad.tobytes())
            self.vao = ctx.vertex_array(self.prog, [(self.vbo, "2f", "pos")])
        except Exception:
            self.release()  # R3: a half-made renderer leaves nothing behind in the context
            raise
        self.frames_drawn = 0

    def draw(self, fbo, viewport: tuple[int, int, int, int], u: dict) -> None:
        for name, value in u.items():
            if name in self.prog:
                self.prog[name].value = value
        fbo.use()
        self.ctx.viewport = viewport
        self.ctx.disable(self.ctx.DEPTH_TEST | self.ctx.BLEND)
        self.vao.render(mode=self.ctx.TRIANGLE_STRIP)
        self.frames_drawn += 1

    def release(self) -> None:
        """Delete the GL objects (the context that made them must be current). Only the first call acts."""
        if self.released:
            return
        self.released = True
        for obj in (self.vao, self.vbo, self.prog):
            if obj is not None:
                obj.release()


def render_offscreen(spec: dict, key: str, cam: Camera, width: int, height: int, layers: int = ALL_LAYERS,
                     quality: str = "normal", ctx=None) -> np.ndarray:
    """(H, W, 4) float RGBA, row 0 at the top, from a standalone context (tests and captures)."""
    import moderngl

    own = ctx is None
    if own:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    try:
        r = GiantRenderer(ctx)
        fbo = ctx.simple_framebuffer((width, height), components=4, dtype="f4")
        fbo.clear(0.0, 0.0, 0.0, 0.0)
        r.draw(fbo, (0, 0, width, height), uniforms(spec, key, cam, width, height, layers, quality))
        raw = np.frombuffer(fbo.read(components=4, dtype="f4"), dtype="f4").reshape(height, width, 4)[::-1].copy()
        fbo.release()
        r.release()
        return raw
    finally:
        if own:
            ctx.release()


# ----------------------------------------------------------------------------- CPU (NumPy) mirror
def _fract(x):
    return x - np.floor(x)


def _sstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _mix(a, b, t):
    t = np.asarray(t)
    if t.ndim and np.ndim(a) and np.shape(a)[-1:] == (3,):
        t = t[..., None]
    return a * (1.0 - t) + b * t


def _hash13(p):
    p = _fract(p * 0.1031)
    p = p + (p * (p[..., ::-1] + 31.32)).sum(axis=-1, keepdims=True)
    return _fract((p[..., 0] + p[..., 1]) * p[..., 2])


_CORNERS = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)], dtype=np.float64)


def _noise3(x):
    i = np.floor(x)
    f = x - i
    u = f * f * (3.0 - 2.0 * f)
    h = [_hash13(i + c) for c in _CORNERS]  # order: x fastest, then y, then z
    ux, uy, uz = u[..., 0], u[..., 1], u[..., 2]
    a = h[0] + (h[1] - h[0]) * ux
    b = h[2] + (h[3] - h[2]) * ux
    c = h[4] + (h[5] - h[4]) * ux
    d = h[6] + (h[7] - h[6]) * ux
    lo = a + (b - a) * uy
    hi = c + (d - c) * uy
    return lo + (hi - lo) * uz


def _fbm(x, octaves):
    a, s, n = 0.5, 0.0, 0.0
    for _ in range(octaves):
        s = s + a * _noise3(x)
        n += a
        x = x * 2.03 + np.array([1.7, 9.2, 3.1])
        a *= 0.5
    return s / n


def _wrapd(a):
    return a - 2.0 * math.pi * np.floor((a + math.pi) / (2.0 * math.pi))


def _spot(lat, lon, lat0, lon0, a, b):
    dl = _wrapd(lon - lon0) * np.cos(lat)
    dp = lat - lat0
    return (dp / b) ** 2 + (dl / a) ** 2


def _v(*c):
    return np.array(c, dtype=np.float64)


def albedo_cpu(body_id: int, qs: np.ndarray, octaves: int) -> np.ndarray:
    s = np.clip(qs[..., 1], -1.0, 1.0)
    lat = np.arcsin(s)
    lon = np.arctan2(qs[..., 0], qs[..., 2])
    sc = lambda kx, ky: qs * np.array([kx, ky, kx])  # noqa: E731
    streak = sc(3.0, 14.0)
    if body_id == 0:
        t = s + 0.045 * (_fbm(streak + _v(7.1, 0.0, 2.3), octaves) - 0.5)
        b = 0.6 * np.sin(t * 23.0) + 0.3 * np.sin(t * 9.0 + 0.4) + 0.25 * np.sin(t * 37.0 + 1.3)
        col = _mix(_v(.90, .85, .74), _v(.78, .62, .46), _sstep(-.35, .45, b))
        col = _mix(col, _v(.56, .41, .31), .8 * _sstep(.55, .95, b))
        col = col * (.9 + .2 * _fbm(sc(7.0, 44.0) + _v(3.3, 1.1, 8.8), octaves))[..., None]
        col = _mix(col, _v(.58, .55, .52), _sstep(.80, .97, np.abs(s)))
        d = _spot(lat, lon, -.393, .3, .20, .105)
        col = _mix(col, _v(.93, .88, .78), .7 * ((1 - _sstep(1.05, 1.5, d)) - (1 - _sstep(.85, 1.05, d))))
        col = _mix(col, _v(.78, .40, .27), .85 * (1 - _sstep(.45, 1.0, d)))
    elif body_id == 1:
        t = s + 0.015 * (_fbm(streak * _v(1.0, 1.3, 1.0) + _v(2.0, 4.0, 1.0), octaves) - 0.5)
        b = 0.5 * np.sin(t * 31.0 + 0.3) + 0.5 * np.sin(t * 12.0 + 0.9)
        col = _mix(_v(.90, .81, .62), _v(.79, .68, .48), _sstep(-.6, .6, b))
        col = _mix(col, _v(.69, .59, .42), .6 * _sstep(.65, .95, b))
        col = col * (.95 + .1 * _fbm(sc(6.0, 50.0) + _v(5.0, 2.0, 7.0), octaves))[..., None]
        col = _mix(col, _v(.62, .63, .58), _sstep(.78, .97, s))
    elif body_id == 2:
        col = _v(.66, .86, .89) * (.975 + .025 * np.sin(s * 17.0 + .5))[..., None]
        col = col * (.985 + .03 * _fbm(sc(4.0, 20.0) + _v(9.0, 3.0, 1.0), octaves))[..., None]
        col = _mix(col, _v(.80, .93, .94), .7 * _sstep(.55, .95, s))
    else:
        t = s + 0.03 * (_fbm(streak * _v(1.0, 0.8, 1.0) + _v(4.0, 8.0, 6.0), octaves) - 0.5)
        b = 0.55 * np.sin(t * 13.0 + 0.4) + 0.45 * np.sin(t * 29.0 + 2.0)
        col = _mix(_v(.26, .45, .88), _v(.17, .31, .72), _sstep(-.2, .8, b))
        d = _spot(lat, lon, -.35, -.5, .26, .12)
        col = _mix(col, _v(.10, .17, .48), .9 * (1 - _sstep(.45, 1.0, d)))
        d2 = _spot(lat, lon, -.47, -.35, .14, .04)
        col = _mix(col, _v(.88, .92, .98), .8 * (1 - _sstep(.3, 1.0, d2)))
        c = _fbm(sc(4.0, 32.0) + _v(1.0, 6.0, 2.0), octaves)
        w = .65 * _sstep(.62, .80, c) * _sstep(.15, .5, np.abs(s)) * (1 - _sstep(.8, .95, np.abs(s)))
        col = _mix(col, _v(.90, .94, 1.0), w)
    return col


def _hit_spheroid(o, d, flat):
    sc = np.array([1.0, 1.0 / (1.0 - flat), 1.0])
    os_, ds = o * sc, d * sc
    a = (ds * ds).sum(-1)
    b = (os_ * ds).sum(-1)
    c = (os_ * os_).sum(-1) - 1.0
    h = b * b - a * c
    ok = h >= 0.0
    sq = np.sqrt(np.where(ok, h, 0.0))
    t1 = (-b - sq) / a
    t2 = (-b + sq) / a
    t = np.where(t1 > 1e-4, t1, np.where(t2 > 1e-4, t2, -1.0))
    return np.where(ok, t, -1.0)


def _ring_band(r, u):
    v = (r - u["rIn"]) / (u["rOut"] - u["rIn"])
    return (v >= u["vClear"]) & (v <= 1.0) & ~((v >= u["gap0"]) & (v <= u["gap1"]))


def _thin_alpha(r, fw, u):
    a = np.zeros_like(r)
    for i in range(u["bandN"]):
        h = 0.5 * np.maximum(u["bandW"][i], u["minPx"] * fw)
        a = a + u["bandA"][i] * np.clip(1.0 - (np.abs(r - u["bandR"][i]) - h) / np.maximum(fw, 1e-6), 0.0, 1.0)
    return np.minimum(a, 1.0)


def _shade_rays(d, fw, u):
    eye = np.array(u["eye"])
    sun = np.array(u["sun"])
    flat = u["flat_"]
    tP = _hit_spheroid(eye, d, flat)
    dy = d[..., 1]
    has_plane = np.abs(dy) > 1e-6
    t_plane = np.where(has_plane, -eye[1] / np.where(has_plane, dy, 1.0), -1.0)
    p_plane = eye + d * t_plane[..., None]
    rR = np.where(has_plane, np.hypot(p_plane[..., 0], p_plane[..., 2]), 0.0)
    ringA = np.zeros_like(rR)
    if u["ringOn"] == 1:
        ringA = np.where((t_plane > 0) & _ring_band(rR, u), 1.0, 0.0)
    elif u["ringOn"] == 2:
        ringA = np.where(t_plane > 0, _thin_alpha(rR, fw, u), 0.0)
    tR = np.where(ringA > 0, t_plane, -1.0)
    ringA = ringA * u["ringOpacity"]
    ring_front = (tR > 0) & ((tP < 0) | (tR < tP))
    out = np.zeros(d.shape[:-1] + (4,))
    hit = tP > 0
    layers = u["layers"]
    if hit.any():
        dd = d[hit]
        q = eye + dd * tP[hit][:, None]
        b = 1.0 - flat
        N = np.stack([q[:, 0], q[:, 1] / (b * b), q[:, 2]], -1)
        N /= np.linalg.norm(N, axis=-1, keepdims=True)
        light = N @ sun
        facing = np.clip((N * -dd).sum(-1), 0.0, 1.0)
        rim = (1.0 - facing) ** 3
        twilight = _sstep(-.22, .27, light)
        base = albedo_cpu(u["bodyId"], np.stack([q[:, 0], q[:, 1] / b, q[:, 2]], -1), u["octaves"])
        vis = np.ones_like(light)
        if u["ringOn"] == 1 and u["ringShadow"] > 0 and abs(sun[1]) > 0.001:
            a = -q[:, 1] / sun[1]
            ps = q + sun * a[:, None]
            vis = vis - u["ringShadow"] * _ring_band(np.hypot(ps[:, 0], ps[:, 2]), u) * (a >= 0)
        hv = sun - dd
        hv /= np.linalg.norm(hv, axis=-1, keepdims=True)
        glint = np.maximum(0.0, (N * hv).sum(-1)) ** u["expo"]
        lit = base * (.112 + vis * np.sqrt(np.maximum(0.0, light)) * .99)[:, None] + (u["specK"] * glint * twilight)[:, None]
        air = np.array(u["tint"]) * ((.13 + .64 * twilight) * (rim + .09))[:, None]
        rgb = np.zeros_like(lit)
        alpha = np.zeros_like(light)
        if layers & 1:
            rgb += lit
            alpha[:] = 1.0
        if layers & 2:
            rgb += air
            alpha = np.maximum(alpha, np.clip(air.max(-1), 0.0, 1.0))
        out[hit] = np.concatenate([rgb, alpha[:, None]], -1)
    sel = ring_front & (ringA > 0)
    if layers & 4 and sel.any():
        p = eye + d[sel] * tR[sel][:, None]
        rr = rR[sel]
        if u["ringOn"] == 1:
            v = (rr - u["rIn"]) / (u["rOut"] - u["rIn"])
            col = np.array([.92, .8, .62]) * (.78 + .07 * np.cos(160 * v) + .1 * np.cos(61 * v) - .27 * (v >= .72))[:, None]
        else:
            col = np.tile(np.array(u["bandColor"]), (len(rr), 1))
        shade = (_hit_spheroid(p, np.broadcast_to(sun, p.shape), flat) > 0).astype(np.float64)
        lit = col * ((.47 + .66 * abs(sun[1])) * (1 - .82 * shade))[:, None]
        a = ringA[sel][:, None]
        out[sel] = np.concatenate([lit * a, a], -1) + (1 - a) * out[sel]
    return out


def render_cpu(spec: dict, key: str, cam: Camera, width: int, height: int, layers: int = ALL_LAYERS,
               quality: str = "low") -> np.ndarray:
    """(H, W, 4) float RGBA, row 0 at the top: the low-spec path, same formulas as FRAG."""
    u = uniforms(spec, key, cam, width, height, layers, quality)
    fwd, right, up = (np.array(u[k]) for k in ("fwd", "rightv", "upv"))
    th, asp = u["tanHalf"], u["aspect"]
    xs = (np.arange(width) + 0.5) / width * 2.0 - 1.0
    ys = 1.0 - (np.arange(height) + 0.5) / height * 2.0
    nx, ny = np.meshgrid(xs, ys)

    def rays(ax, ay):
        d = fwd + (ax * th * asp)[..., None] * right + (ay * th)[..., None] * up
        return d / np.linalg.norm(d, axis=-1, keepdims=True)

    d0 = rays(nx, ny)
    eye = np.array(u["eye"])
    dy = d0[..., 1]
    has = np.abs(dy) > 1e-6
    p0 = eye + d0 * np.where(has, -eye[1] / np.where(has, dy, 1.0), 0.0)[..., None]
    r0 = np.where(has, np.hypot(p0[..., 0], p0[..., 2]), 0.0)
    gx = np.abs(np.diff(r0, axis=1, append=r0[:, -1:]))
    gy = np.abs(np.diff(r0, axis=0, append=r0[-1:, :]))
    fw = np.minimum(gx + gy, FW_MAX)  # as FRAG: no line where a ray runs almost along the ring plane
    ss = u["ss"]
    acc = np.zeros((height, width, 4))
    px, py = u["pixel"]
    for i in range(ss):
        for j in range(ss):
            ox, oy = (i + 0.5) / ss - 0.5, (j + 0.5) / ss - 0.5
            acc += _shade_rays(rays(nx + ox * px, ny + oy * py), fw, u)
    acc /= ss * ss
    if layers & LAYER_COMPOSITE:
        rgb = np.maximum(acc[..., :3], 0.0) + np.array(BACKGROUND) * (1.0 - np.clip(acc[..., 3:4], 0.0, 1.0))
        acc = np.concatenate([rgb, np.ones((height, width, 1))], -1)
    return acc


def to_rgb8(img: np.ndarray) -> np.ndarray:
    return (np.clip(img[..., :3], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


__all__ = ["GiantRenderer", "render_offscreen", "render_cpu", "uniforms", "to_rgb8", "QUALITY", "MAX_BANDS",
           "ALL_LAYERS", "LAYER_BODY", "LAYER_ATMOSPHERE", "LAYER_RINGS", "LAYER_COMPOSITE"]
