"""M5-D gas giant atmosphere / orbit-marker preview: an external, offscreen tool (default OFF).

Renders Jupiter, Saturn, Uranus and Neptune from tools/m5d_preview/gas_giants_contract.json as separate
layers (body, atmosphere, rings, orbit markers) and a composite, with ModernGL on a standalone EGL context.
Nothing in game/ imports this file, and it imports nothing from game/.

The atmosphere, lighting and ring formulas are copied from the gfx-prep-10 concept (see the contract's
provenance). The albedo originals live only in the user's gfx_prep_10 ZIP. Pass --texture-dir with the
extracted files to use them: each must match the contract's size and SHA-256 exactly. Without them the body
shows a neutral grey hatch stamped TEXTURE MISSING. The tool never makes a substitute texture.

Orbit markers are drawn in their own layer as dashed, desaturated schematic marks with a
"PREVIEW · 비플레이 표식" watermark, so they cannot be read as play state (no owner fill, no node disc, no
selection or alert border, no logistics line).

  python tools/m5d_gas_giant_preview.py --out DIR [--texture-dir DIR] [--size 640]
"""
from __future__ import annotations

import argparse
import colorsys
import hashlib
import io
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_FILE = ROOT / "tools" / "m5d_preview" / "gas_giants_contract.json"
BACKGROUND = (5, 7, 12)
SUPERSAMPLE = 2
KO_NAMES = {"jupiter": "목성", "saturn": "토성", "uranus": "천왕성", "neptune": "해왕성"}
FONT_CANDIDATES = (
    "C:/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


# ----------------------------------------------------------------------------- contract and textures
def load_contract(path: Path = CONTRACT_FILE) -> dict:
    c = json.loads(path.read_text(encoding="utf-8"))
    if c.get("schema") != "ets.m5d.gas_giant_contract/1":
        raise ValueError("contract: schema ets.m5d.gas_giant_contract/1 expected")
    bodies = c["bodies"]
    if sorted(bodies) != sorted(c["scope"]["bodies"]):
        raise ValueError("contract: bodies and scope.bodies differ")
    for name, b in bodies.items():
        for k in ("flattening", "obliquity_deg", "atmosphere", "orbit_marker", "texture"):
            if k not in b:
                raise ValueError(f"contract {name}: missing {k}")
        if not 0.0 <= b["flattening"] < 0.2:
            raise ValueError(f"contract {name}: flattening out of range")
        t = b["texture"]
        if len(t.get("sha256", "")) != 64 or not t.get("bytes"):
            raise ValueError(f"contract {name}: texture slot needs sha256 and bytes")
    return c


def load_texture(body: str, contract: dict, texture_dir: Path | None) -> tuple[np.ndarray | None, dict]:
    """The albedo original if it is present and exactly the contract's file, else None and why."""
    t = contract["bodies"][body]["texture"]
    status = {"file": t["file"], "expected_sha256": t["sha256"], "expected_bytes": t["bytes"]}
    if texture_dir is None:
        return None, {**status, "status": "missing", "reason": "no --texture-dir given"}
    path = Path(texture_dir) / t["file"]
    if not path.is_file():
        return None, {**status, "status": "missing", "reason": f"{t['file']} not in texture dir"}
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if len(data) != t["bytes"] or sha != t["sha256"]:
        return None, {**status, "status": "rejected", "reason": "size or SHA-256 differs from the contract",
                      "found_sha256": sha, "found_bytes": len(data)}
    img = Image.open(io.BytesIO(data))
    if img.format != "JPEG" or img.size != (2048, 1024) or img.mode != "RGB":
        return None, {**status, "status": "rejected", "reason": f"expected JPEG 2048x1024 RGB, got {img.format} {img.size} {img.mode}"}
    return np.asarray(img, dtype=np.uint8), {**status, "status": "used", "found_sha256": sha}


# ----------------------------------------------------------------------------- geometry
def rot_z(deg: float) -> np.ndarray:
    a = math.radians(deg)
    return np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]])


def rot_y(deg: float) -> np.ndarray:
    a = math.radians(deg)
    return np.array([[math.cos(a), 0.0, math.sin(a)], [0.0, 1.0, 0.0], [-math.sin(a), 0.0, math.cos(a)]])


def view_frames(view: dict, body: dict) -> dict:
    """World: +Y is the orbit normal, camera on the +Z side.

    Physics: the pole is tilted from +Y by the body's obliquity_deg (never changed for the picture).
    Presentation: presentation.pole_azimuth_deg turns that tilt about +Y (0 = toward screen left), i.e. which
    season is shown; presentation.screen_roll_deg rolls the camera. Both only change the picture."""
    pres = body.get("presentation", {})
    e = math.radians(view["camera_elevation_deg"])
    eye_w = view["camera_distance_eq_radii"] * np.array([0.0, math.sin(e), math.cos(e)])
    fwd_w = -eye_w / np.linalg.norm(eye_w)
    right_w = np.cross(fwd_w, [0.0, 1.0, 0.0])
    right_w /= np.linalg.norm(right_w)
    up_w = np.cross(right_w, fwd_w)
    roll = math.radians(pres.get("screen_roll_deg", 0.0))
    right_w, up_w = math.cos(roll) * right_w + math.sin(roll) * up_w, -math.sin(roll) * right_w + math.cos(roll) * up_w
    az, el = math.radians(view["sun_azimuth_deg"]), math.radians(view["sun_elevation_deg"])
    sun_w = np.array([math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)])
    body_to_world = rot_y(pres.get("pole_azimuth_deg", 0.0)) @ rot_z(body["obliquity_deg"])
    w2b = body_to_world.T
    return {"eye": w2b @ eye_w, "fwd": w2b @ fwd_w, "right": w2b @ right_w, "up": w2b @ up_w,
            "sun": w2b @ sun_w, "tan_half": math.tan(math.radians(view["fov_deg"]) / 2)}


def expected_axis_ratio(body: dict, view: dict) -> float:
    """Apparent minor/major axis ratio of the spheroid's outline (orthographic approximation)."""
    fr = view_frames(view, body)
    flattening = body["flattening"]
    v = -fr["fwd"]  # unit line of sight in the body frame, pole is +Y
    b = 1.0 - flattening
    cos_t = v[1]
    sin_t = math.hypot(v[0], v[2])
    return math.sqrt(cos_t * cos_t + (b * sin_t) ** 2)


# ----------------------------------------------------------------------------- GL
VERT = """
#version 330
in vec2 pos; out vec2 uv;
void main(){ uv = pos*0.5+0.5; gl_Position = vec4(pos,0.,1.); }
"""

# Layers: 1 body, 2 atmosphere, 4 rings. Output is premultiplied RGBA.
FRAG = """
#version 330
in vec2 uv; out vec4 color;
uniform vec3 eye, fwd, rightv, upv, sun, tint;
uniform float tanHalf, flat_, spec, expo;
uniform int layers, ringOn, texOn;   // ringOn: 0 none, 1 Saturn concept band, 2 thin ring set
uniform sampler2D albedo;
uniform float rIn, rOut, vClear, gap0, gap1, ringShadow, ringOpacity, minPx;
uniform int bandN;
uniform float bandR[12], bandW[12], bandA[12];
uniform vec3 bandColor;
const float PI = 3.14159265358979;

float ringBand(float r){   // gfx_lab surface.frag, rings from the contract
    float v = (r - rIn) / (rOut - rIn);
    return step(vClear, v) * step(v, 1.) * (1. - step(gap0, v) * step(v, gap1));
}
float thinAlpha(float r, float fw){   // sum of thin bands, each at least minPx pixels wide (presentation)
    float a = 0.;
    for (int i = 0; i < bandN; i++) {
        float half_ = .5 * max(bandW[i], minPx * fw);
        a += bandA[i] * clamp(1. - (abs(r - bandR[i]) - half_) / max(fw, 1e-6), 0., 1.);
    }
    return min(a, 1.);
}
float hitSpheroid(vec3 o, vec3 d){   // x^2 + (y/b)^2 + z^2 = 1, smallest t > 0 or -1
    vec3 s = vec3(1., 1. / (1. - flat_), 1.);
    vec3 os = o * s, ds = d * s;
    float a = dot(ds, ds), b = dot(os, ds), c = dot(os, os) - 1.;
    float h = b * b - a * c;
    if (h < 0.) return -1.;
    float t = (-b - sqrt(h)) / a;
    if (t > 1e-4) return t;
    t = (-b + sqrt(h)) / a;
    return t > 1e-4 ? t : -1.;
}
void main(){
    vec2 ndc = uv * 2. - 1.;
    vec3 dir = normalize(fwd + ndc.x * tanHalf * rightv + ndc.y * tanHalf * upv);
    float tP = hitSpheroid(eye, dir);
    float tR = -1.; float rR = 0.; float tPlane = -1.;
    if (abs(dir.y) > 1e-6) { tPlane = -eye.y / dir.y; rR = length((eye + dir * tPlane).xz); }
    float fw = fwidth(rR);   // uniform control flow: every fragment computes it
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
        float twilight = smoothstep(-.22, .27, light);
        vec3 qs = vec3(q.x, q.y / b, q.z);
        float lon = atan(qs.x, qs.z) / (2. * PI) + .5;
        float lat = .5 - asin(clamp(qs.y, -1., 1.)) / PI;
        vec3 base;
        if (texOn == 1) base = texture(albedo, vec2(lon, lat)).rgb;
        else base = mix(vec3(.40), vec3(.50), step(.5, fract(lon * 48. + lat * 24.)));
        float vis = 1.;
        if (ringOn == 1 && ringShadow > 0. && abs(sun.y) > .001) {
            float a = -q.y / sun.y;
            vis -= ringShadow * ringBand(length((q + sun * a).xz)) * step(0., a);
        }
        float glint = pow(max(0., dot(N, normalize(sun - dir))), expo);
        vec3 lit = base * (.112 + vis * sqrt(max(0., light)) * .99) + spec * glint * twilight;
        vec3 air = tint * (.13 + .64 * twilight) * (rim + .09);
        vec3 rgb = vec3(0.); float alpha = 0.;
        if ((layers & 1) != 0) { rgb += lit; alpha = 1.; }
        if ((layers & 2) != 0) { rgb += air; alpha = max(alpha, clamp(max(air.r, max(air.g, air.b)), 0., 1.)); }
        outc = vec4(rgb, alpha);
    }
    if ((layers & 4) != 0 && ringFront && ringA > 0.) {   // the ring layer alone still hides the part behind the planet
        vec3 p = eye + dir * tR;
        vec3 col = bandColor;
        if (ringOn == 1) {
            float v = (rR - rIn) / (rOut - rIn);
            col = vec3(.92, .8, .62) * (.78 + .07 * cos(160. * v) + .1 * cos(61. * v) - .27 * step(.72, v));
        }
        float shade = hitSpheroid(p, sun) > 0. ? 1. : 0.;
        float light = abs(sun.y);
        vec3 lit = col * (.47 + .66 * light) * (1. - .82 * shade);
        outc = vec4(lit * ringA, ringA) + (1. - ringA) * outc;   // over the planet; ringA = 1 is the concept's opaque ring
    }
    color = outc;
}
"""


class Renderer:
    def __init__(self, size: int):
        import moderngl

        self.ctx = moderngl.create_standalone_context(require=330, backend="egl")
        self.size = size * SUPERSAMPLE
        self.prog = self.ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        quad = np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4")
        self.vao = self.ctx.vertex_array(self.prog, [(self.ctx.buffer(quad.tobytes()), "2f", "pos")])
        self.fbo = self.ctx.simple_framebuffer((self.size, self.size), components=4, dtype="f4")
        self.gl_renderer = self.ctx.info.get("GL_RENDERER", "?")
        self._tex = None

    def release(self) -> None:
        self.ctx.release()

    def render(self, body: dict, view: dict, layers: int, texture: np.ndarray | None) -> np.ndarray:
        fr = view_frames(view, body)
        p = self.prog
        p["eye"].value = tuple(fr["eye"])
        p["fwd"].value = tuple(fr["fwd"])
        p["rightv"].value = tuple(fr["right"])
        p["upv"].value = tuple(fr["up"])
        p["sun"].value = tuple(fr["sun"])
        p["tanHalf"].value = fr["tan_half"]
        p["flat_"].value = float(body["flattening"])
        atm = body["atmosphere"]
        p["tint"].value = tuple(map(float, atm["tint"]))
        p["spec"].value = float(atm["specular"])
        p["expo"].value = float(atm["exponent"])
        rings = body.get("rings")
        pres = body.get("presentation", {})
        kind = (rings or {}).get("kind")
        p["ringOn"].value = {"saturn_concept": 1, "thin_set": 2}.get(kind, 0)
        p["ringOpacity"].value = float(pres.get("ring_opacity", 1.0))
        p["minPx"].value = float(pres.get("ring_min_px", 1.0)) * SUPERSAMPLE
        p["ringShadow"].value = float((rings or {}).get("shadow_on_planet", 0.0))
        p["bandN"].value = 0
        if kind == "saturn_concept":
            p["rIn"].value, p["rOut"].value = rings["inner_eq_radii"], rings["outer_eq_radii"]
            p["vClear"].value = rings["inner_clear_v"]
            p["gap0"].value, p["gap1"].value = rings["gap_v"]
        elif kind == "thin_set":
            bands = rings["bands"][:12]
            pad = lambda v: (lambda x: x + [0.0] * (12 - len(x)))([float(i) for i in v])
            p["bandN"].value = len(bands)
            p["bandR"].value = pad(b["radius_eq_radii"] for b in bands)
            p["bandW"].value = pad(b["width_eq_radii"] for b in bands)
            p["bandA"].value = pad(b["weight"] for b in bands)
            p["bandColor"].value = tuple(map(float, pres.get("ring_colour", (0.6, 0.6, 0.6))))
        p["layers"].value = layers
        if texture is not None:
            if self._tex is not None:
                self._tex.release()
            self._tex = self.ctx.texture((texture.shape[1], texture.shape[0]), 3, np.ascontiguousarray(texture).tobytes())
            self._tex.repeat_x, self._tex.repeat_y = True, False
            self._tex.use(0)
            p["albedo"].value = 0
        p["texOn"].value = 1 if texture is not None else 0
        self.fbo.use()
        self.fbo.clear(0.0, 0.0, 0.0, 0.0)
        self.vao.render(mode=self.ctx.TRIANGLE_STRIP)
        raw = np.frombuffer(self.fbo.read(components=4, dtype="f4"), dtype="f4").reshape(self.size, self.size, 4)
        raw = raw[::-1]  # GL rows start at the bottom
        s = SUPERSAMPLE
        return raw.reshape(self.size // s, s, self.size // s, s, 4).mean(axis=(1, 3))


def to_rgba8(premul: np.ndarray) -> np.ndarray:
    """Premultiplied float RGBA -> straight-alpha 8-bit RGBA."""
    a = np.clip(premul[..., 3:4], 0.0, 1.0)
    rgb = np.where(a > 1e-6, premul[..., :3] / np.maximum(a, 1e-6), 0.0)
    return (np.clip(np.concatenate([rgb, a], axis=-1), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def composite(premul: np.ndarray, markers: Image.Image | None) -> Image.Image:
    bg = np.array(BACKGROUND, dtype=np.float64) / 255.0
    rgb = np.clip(premul[..., :3], 0.0, None) + bg * (1.0 - np.clip(premul[..., 3:4], 0.0, 1.0))
    img = Image.fromarray((np.clip(rgb, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8), "RGB")
    if markers is not None:
        img = Image.alpha_composite(img.convert("RGBA"), markers).convert("RGB")
    return img


# ----------------------------------------------------------------------------- markers (2D, own layer)
def font(size: int) -> tuple[ImageFont.ImageFont, bool]:
    for path in FONT_CANDIDATES:
        if Path(path).is_file():
            try:
                f = ImageFont.truetype(path, size)
                return f, "wqy" in path or "malgun" in path or "CJK" in path
            except OSError:
                continue
    return ImageFont.load_default(), False


def dashed_polyline(draw: ImageDraw.ImageDraw, pts: np.ndarray, fill, width: float, dash: float, gap: float,
                    skip=None) -> None:
    seg = np.diff(pts, axis=0)
    lens = np.hypot(seg[:, 0], seg[:, 1])
    on, left = True, dash
    for (x0, y0), (dx, dy), ln in zip(pts[:-1], seg, lens):
        t = 0.0
        while t < ln - 1e-9:
            step = min(left, ln - t)
            if on:
                a = (x0 + dx * t / ln, y0 + dy * t / ln)
                b = (x0 + dx * (t + step) / ln, y0 + dy * (t + step) / ln)
                if skip is None or not (skip(a) or skip(b)):
                    draw.line([a, b], fill=fill, width=max(1, int(round(width))))
            t += step
            left -= step
            if left <= 1e-9:
                on = not on
                left = dash if on else gap


def body_outline_px(premul: np.ndarray) -> tuple[float, float, float, float]:
    """Centre and half extents (x, y) of the body alpha in pixels."""
    a = premul[..., 3] > 0.5
    ys, xs = np.nonzero(a)
    if xs.size == 0:
        h, w = a.shape
        return w / 2, h / 2, 0.0, 0.0
    return (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2, (xs.max() - xs.min() + 1) / 2, (ys.max() - ys.min() + 1) / 2


def axis_ratio_px(premul: np.ndarray) -> float:
    """Minor / major axis of the body's outline from second moments, so a tilted pole is measured right."""
    a = premul[..., 3]
    ys, xs = np.nonzero(a > 0.5)
    if xs.size < 10:
        return 0.0
    cov = np.cov(np.vstack([xs, ys]).astype(np.float64))
    lo, hi = np.linalg.eigvalsh(cov)
    return float(math.sqrt(lo / hi))


def ring_reach(body: dict) -> float:
    """Outer radius of the drawn rings in equatorial radii (1.0 without rings)."""
    r = body.get("rings") or {}
    if r.get("kind") == "saturn_concept":
        return r["outer_eq_radii"]
    if r.get("kind") == "thin_set":
        return max(b["radius_eq_radii"] for b in r["bands"])
    return 1.0


def marker_layer(name: str, body: dict, contract: dict, size: int, disc: tuple[float, float, float]) -> Image.Image:
    style = contract["markers"]["style"]
    col = tuple(style["colour_rgb"]) + (235,)
    lab = tuple(style["label_colour_rgb"]) + (255,)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy, r = disc
    k = size / 640.0
    # schematic orbit arc through the body centre, sun off screen, TILT as in gfx_lab/orbits.py
    tilt = 0.52
    phase = math.radians(body["orbit_marker"]["phase_deg"])
    R = 2.6 * size
    ox, oy = cx - R * math.cos(phase), cy - R * tilt * math.sin(phase)
    ang = np.linspace(phase - 0.42, phase + 0.42, 721)
    pts = np.column_stack([ox + R * np.cos(ang), oy + R * tilt * np.sin(ang)])
    reach = ring_reach(body) * 1.04  # bracket the whole ring
    keep_out = r * max(body["atmosphere"]["marker_radius_mult"] * 1.22, reach)
    dashed_polyline(d, pts, col, 1.5 * k, 7 * k, 6 * k,
                    skip=lambda p: math.hypot(p[0] - cx, p[1] - cy) < keep_out)
    # open bracket corners around the disc: no fill, no circle, no border ring
    s = keep_out
    arm = max(6.0, 0.28 * s)
    w = max(1, int(round(1.5 * k)))
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = cx + sx * s, cy + sy * s
            d.line([(x, y), (x - sx * arm, y)], fill=col, width=w)
            d.line([(x, y), (x, y - sy * arm)], fill=col, width=w)
    f, hangul = font(int(16 * k))
    label = f"{KO_NAMES[name]} {style['label_suffix']}" if hangul else f"{name.title()} · schematic"
    tw = d.textlength(label, font=f)
    lx = min(cx + s + 8 * k, size - tw - 8 * k)  # stay inside the frame
    ly = cy - s - 26 * k if lx < cx + s else cy - s - 4 * k
    d.text((lx, max(40 * k, ly)), label, font=f, fill=lab)
    fw, hangul_w = font(int(14 * k))
    wm = style["watermark"] if hangul_w else "PREVIEW · NOT PLAY STATE"
    d.text((12 * k, size - 24 * k), wm, font=fw, fill=lab)
    return img


def stamp_missing(img: Image.Image, status: dict) -> Image.Image:
    if status["status"] == "used":
        return img
    out = img.convert("RGBA")
    d = ImageDraw.Draw(out)
    k = img.size[0] / 640.0
    f, _ = font(int(15 * k))
    text = f"TEXTURE MISSING · {status['file']} ({status['status']})"
    d.rectangle([10 * k, 10 * k, 10 * k + d.textlength(text, font=f) + 12 * k, 34 * k], fill=(40, 40, 44, 230))
    d.text((16 * k, 13 * k), text, font=f, fill=(235, 235, 235, 255))
    return out.convert(img.mode)


# ----------------------------------------------------------------------------- checks
def marker_check(markers: Image.Image, contract: dict) -> dict:
    """Marker pixels stay desaturated and away from every play-state colour."""
    a = np.asarray(markers, dtype=np.float64)
    m = a[..., 3] > 32
    rgb = a[m][:, :3] / 255.0
    sat = np.array([colorsys.rgb_to_hsv(*p)[1] for p in rgb]) if rgb.size else np.zeros(0)
    avoid = contract["markers"]["play_state_vocabulary_to_avoid"]
    refs = [np.array(v) / 255.0 for v in avoid["border_rgb"].values()] + [np.array(avoid["logistics_line_rgb"]) / 255.0,
                                                                         np.array(avoid["orbit_ring_rgba"][:3])]
    near = 0
    for ref in refs:
        near += int(np.count_nonzero(np.linalg.norm(rgb - ref, axis=1) < 0.12)) if rgb.size else 0
    return {"pixels": int(m.sum()), "max_saturation": float(sat.max()) if sat.size else 0.0,
            "limit": contract["markers"]["style"]["max_saturation"], "near_play_state_colour": near}


def sha_png(img: Image.Image) -> tuple[bytes, str]:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    data = buf.getvalue()
    return data, hashlib.sha256(np.asarray(img).tobytes()).hexdigest()


# ----------------------------------------------------------------------------- run
def render_body(r: Renderer, name: str, contract: dict, texture_dir: Path | None, size: int) -> dict:
    body = contract["bodies"][name]
    view = contract["view"]
    tex, tex_status = load_texture(name, contract, texture_dir)
    has_rings = bool(body.get("rings"))
    full = r.render(body, view, 1 | 2 | (4 if has_rings else 0), tex)
    layers = {"body": r.render(body, view, 1, tex), "atmosphere": r.render(body, view, 2, tex)}
    if has_rings:
        layers["rings"] = r.render(body, view, 4, tex)
    cx, cy, hx, hy = body_outline_px(layers["body"])
    markers = marker_layer(name, body, contract, size, (cx, cy, max(hx, hy)))
    images = {k: stamp_missing(Image.fromarray(to_rgba8(v), "RGBA"), tex_status) if k == "body" else
              Image.fromarray(to_rgba8(v), "RGBA") for k, v in layers.items()}
    images["markers"] = markers
    images["composite"] = stamp_missing(composite(full, markers), tex_status)
    ratio = axis_ratio_px(layers["body"])
    return {"images": images, "texture": tex_status, "full": full,
            "clean": composite(full, None),
            "rings_in_prior_concept": body.get("rings_in_prior_concept"),  # no markers, no stamp: the only source for overview thumbnails
            "axis_ratio_measured": ratio,
            "axis_ratio_expected": expected_axis_ratio(body, view),
            "disc_px": [cx, cy, hx, hy], "markers_check": marker_check(markers, contract)}


def contract_rings_note(res: dict) -> list[str]:
    prior = res.get("rings_in_prior_concept") or {}
    if prior.get("present") and not prior.get("drawn_here"):
        return [f"{prior.get('appearance', 'faint')} rings in prior concept", "recorded, not drawn (values pending)"]
    return ["no rings"]


def overview_thumb(res: dict, size_px: int, reach: float) -> Image.Image:
    """Square crop around the body from the marker-free composite, scaled to size_px."""
    cx, cy, hx, hy = res["disc_px"]
    crop = int(max(hx, hy) * 1.15 * reach)
    return res["clean"].convert("RGBA").crop((int(cx - crop), int(cy - crop), int(cx + crop), int(cy + crop))).resize(
        (size_px, size_px), Image.LANCZOS)


def contact_sheet(results: dict, size: int) -> Image.Image:
    cols = ["body", "atmosphere", "rings", "markers", "composite"]
    t = size // 2
    head = 26
    sheet = Image.new("RGB", (t * len(cols), (t + head) * len(results) + head), (14, 16, 22))
    d = ImageDraw.Draw(sheet)
    f, _ = font(13)
    for j, c in enumerate(cols):
        d.text((j * t + 6, 6), c + (" (layer)" if c != "composite" else ""), font=f, fill=(220, 220, 220))
    checker = Image.new("RGB", (t, t), (26, 28, 34))
    cd = ImageDraw.Draw(checker)
    for y in range(0, t, 16):
        for x in range(0, t, 16):
            if (x // 16 + y // 16) % 2:
                cd.rectangle([x, y, x + 15, y + 15], fill=(34, 36, 44))
    for i, (name, res) in enumerate(results.items()):
        y = head + i * (t + head)
        d.text((6, y + 4), f"{name}  texture: {res['texture']['status']}  axis ratio {res['axis_ratio_measured']:.3f}"
               f" (expected {res['axis_ratio_expected']:.3f})", font=f, fill=(200, 200, 210))
        for j, c in enumerate(cols):
            im = res["images"].get(c)
            tile = checker.copy()
            if im is None:
                prior = contract_rings_note(res)
                for n_line, line in enumerate(prior):
                    ImageDraw.Draw(tile).text((10, t // 2 - 16 + 16 * n_line), line, font=f, fill=(150, 150, 160))
            else:
                small = im.convert("RGBA").resize((t, t), Image.LANCZOS)
                tile = Image.alpha_composite(tile.convert("RGBA"), small).convert("RGB")
            sheet.paste(tile, (j * t, y + head))
    return sheet


def system_overview(contract: dict, results: dict, w: int = 1280, h: int = 720) -> Image.Image:
    """Schematic positions of the four giants on the gfx_lab diagram (not distances, not sizes)."""
    img = Image.new("RGBA", (w, h), BACKGROUND + (255,))
    d = ImageDraw.Draw(img)
    style = contract["markers"]["style"]
    col = tuple(style["colour_rgb"]) + (220,)
    lab = tuple(style["label_colour_rgb"]) + (255,)
    tilt = 0.52
    cx, cy = w * 0.5, h * 0.5
    scale = min(cx / 1.02, cy / (tilt + 0.05)) * 0.92
    ang = np.linspace(0, 2 * math.pi, 1441)
    f, hangul = font(16)
    for name, body in contract["bodies"].items():
        om = body["orbit_marker"]
        rr = om["diagram_ring"] * scale
        pts = np.column_stack([cx + rr * np.cos(ang), cy + rr * tilt * np.sin(ang)])
        ph = math.radians(om["phase_deg"])
        px, py = cx + rr * math.cos(ph), cy + rr * tilt * math.sin(ph)
        disc = max(om["min_radius_px_720p"] * 1.6, 18)
        dashed_polyline(d, pts, col, 1.5, 7, 6, skip=lambda p, px=px, py=py, s=disc * 1.3: math.hypot(p[0] - px, p[1] - py) < s)
        th = overview_thumb(results[name], int(disc * 2), ring_reach(body))
        img.alpha_composite(th, (int(px - disc), int(py - disc)))
        s = disc * 1.15
        for sx in (-1, 1):
            for sy in (-1, 1):
                x, y = px + sx * s, py + sy * s
                d.line([(x, y), (x - sx * 7, y)], fill=col, width=2)
                d.line([(x, y), (x, y - sy * 7)], fill=col, width=2)
        label = f"{KO_NAMES[name]} {style['label_suffix']}" if hangul else f"{name.title()} · schematic"
        d.text((px + s + 6, py - s), label, font=f, fill=lab)
    d.line([(cx - 8, cy), (cx + 8, cy)], fill=col, width=2)
    d.line([(cx, cy - 8), (cx, cy + 8)], fill=col, width=2)
    note = "거리·크기 비례 아님 · 위상은 고정 도식" if hangul else "not to scale · fixed schematic phases"
    d.text((16, 14), note, font=f, fill=lab)
    d.text((16, h - 30), style["watermark"] if hangul else "PREVIEW · NOT PLAY STATE", font=f, fill=lab)
    missing = [n for n, r in results.items() if r["texture"]["status"] != "used"]
    if missing:
        d.text((16, 38), "TEXTURE MISSING: " + ", ".join(missing), font=f, fill=lab)
    return img.convert("RGB")


def flattening_compare(r: Renderer, contract: dict, texture_dir: Path | None, size: int) -> Image.Image:
    body = dict(contract["bodies"]["saturn"])
    tex, status = load_texture("saturn", contract, texture_dir)
    out = Image.new("RGB", (size * 2, size + 30), (14, 16, 22))
    d = ImageDraw.Draw(out)
    f, _ = font(15)
    for i, (label, fl) in enumerate((("concept: sphere (gfx_lab AXES sphere)", 0.0),
                                     (f"contract: flattening {body['flattening']}", body["flattening"]))):
        b = dict(body, flattening=fl)
        img = stamp_missing(composite(r.render(b, contract["view"], 7, tex), None), status)
        out.paste(img, (i * size, 30))
        d.text((i * size + 8, 7), label, font=f, fill=(220, 220, 220))
    return out


def run(out: Path, texture_dir: Path | None, size: int, contract_path: Path = CONTRACT_FILE) -> dict:
    contract = load_contract(contract_path)
    out.mkdir(parents=True, exist_ok=True)
    r = Renderer(size)
    try:
        results = {name: render_body(r, name, contract, texture_dir, size) for name in contract["scope"]["bodies"]}
        flat = flattening_compare(r, contract, texture_dir, size)
        gl = r.gl_renderer
    finally:
        r.release()
    report = {"tool": "tools/m5d_gas_giant_preview.py", "default": "OFF (external tool)",
              "contract_sha256": hashlib.sha256(contract_path.read_bytes()).hexdigest(),
              "gl_renderer": gl, "size": size, "supersample": SUPERSAMPLE, "bodies": {}, "files": {}}

    def save(name: str, img: Image.Image) -> None:
        data, pix = sha_png(img)
        (out / name).write_bytes(data)
        report["files"][name] = {"pixels_sha256": pix, "size": list(img.size)}

    for name, res in results.items():
        for layer, img in res["images"].items():
            save(f"{name}_{layer}.png", img)
        report["bodies"][name] = {
            "texture": res["texture"],
            "layers": sorted(res["images"]),
            "axis_ratio_measured": round(res["axis_ratio_measured"], 4),
            "axis_ratio_expected": round(res["axis_ratio_expected"], 4),
            "disc_px": [round(v, 1) for v in res["disc_px"]],
            "markers_check": res["markers_check"],
        }
    save("gas_giants_contact.png", contact_sheet(results, size))
    save("saturn_flattening_compare.png", flat)
    save("system_overview.png", system_overview(contract, results))
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--texture-dir", type=Path, default=None,
                    help="folder with the extracted gfx_prep_10 textures (jupiter.jpg ...); checked by SHA-256")
    ap.add_argument("--size", type=int, default=640)
    ap.add_argument("--contract", type=Path, default=CONTRACT_FILE)
    a = ap.parse_args(argv)
    rep = run(a.out, a.texture_dir, a.size, a.contract)
    summary = {n: {"texture": b["texture"]["status"], "axis_ratio": [b["axis_ratio_measured"], b["axis_ratio_expected"]],
                   "marker_max_sat": round(b["markers_check"]["max_saturation"], 3),
                   "near_play_state_colour": b["markers_check"]["near_play_state_colour"]}
               for n, b in rep["bodies"].items()}
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
